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

use crate::implement_guard;
use std::cell::RefCell;
use std::ffi::CString;
use std::io;
use std::os::fd::{AsFd, AsRawFd, BorrowedFd, FromRawFd, OwnedFd, RawFd};
use std::rc::Rc;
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

/// パスの長さの上限(終わりの NUL を含む。Linux は 4096、Mac は 1024)。
pub const PATH_MAX: usize = libc::PATH_MAX as usize;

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

/// `fd` が、`select` で待てる FIFO か(種類を調べられなければ偽)。
pub(crate) fn is_selectable_fifo(fd: BorrowedFd<'_>) -> bool {
    implement_guard::selectable(fd.as_raw_fd())
        && rustix::fs::fstat(fd).is_ok_and(|stat| {
            rustix::fs::FileType::from_raw_mode(stat.st_mode) == rustix::fs::FileType::Fifo
        })
}

/// 種類の分からない入力の読み口。1 つの入力を、同じ `InputReader` で終わりまで読む。
///
/// FIFO は、読むたびに `select` で待つ(`FifoReader`)。macOS では、`read` の中で待つと、書き手が閉じても戻らないことが
/// ある(#589)。FIFO でない物と、`select` で扱えない番号(1,024 以上)の FIFO は、`read` だけで読む。後の形だけは、macOS
/// でまれに止まりうる。
///
/// macOS では、FIFO の終わりを 1 度読んだら、もう読まない(次の `select` が、来ない書き手を待ち続けるため)。Linux では、
/// `read` だけのときと同じく、終わりの後も読み直す(2 人目の書き手の続きを読める)。
pub struct InputReader<'a> {
    fd: BorrowedFd<'a>,
    fifo: Option<implement_guard::FifoReader>,
}

impl<'a> InputReader<'a> {
    pub fn new(fd: BorrowedFd<'a>) -> Self {
        let fifo = is_selectable_fifo(fd).then(|| implement_guard::FifoReader::new(fd.as_raw_fd()));
        Self { fd, fifo }
    }

    /// 1 回読む(終わりなら 0。`EINTR` も失敗として返す)。
    pub fn read_once(&mut self, data: &mut [u8]) -> io::Result<usize> {
        let Some(fifo) = &mut self.fifo else {
            return read_once(self.fd, data);
        };
        if cfg!(not(target_os = "macos")) {
            // 終わりを覚えた読み口を使い続けない。
            *fifo = implement_guard::FifoReader::new(self.fd.as_raw_fd());
        }
        fifo.read_once(data)
    }
}

impl io::Read for InputReader<'_> {
    fn read(&mut self, data: &mut [u8]) -> io::Result<usize> {
        self.read_once(data)
    }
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
    /// Mac の `getcwd` のための子を作れない。`descend` で作った値にも届く。Linux でも同じ形で止まる。
    Fork,
    /// 次に移る先のフォルダが、差し替えられていたことにする。
    Replaced,
    /// 子を起動する直前の、親の照らしを飛ばす(照らした後に差し替えられたときと同じになる)。
    Late,
}

/// 途中で気付いた、先へ進めない事情。初めの 1 つを覚えて残す(後の操作が成功しても消えない)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Trouble {
    /// 字で持つフォルダが、最初に確かめた物と違うか、確かめられない(値はその字)。
    Replaced(Vec<u8>),
    /// スレッドの cwd を外せなかった。
    Stuck,
}

/// Mac: スレッドの cwd を移さずに持つフォルダ。読み取りで開ければ fd だけで持つ(差し替えの影響を受けない)。
/// 開けないときは、`fd`(無ければプロセスの cwd)から順に入る字と、最初に入ったときの番号で持つ。
#[cfg(any(test, target_os = "macos"))]
#[derive(Debug)]
struct Folder {
    fd: Option<OwnedFd>,
    steps: Vec<CString>,
    id: (u64, u64),
    /// 人に見せる字(操作には使わない)。
    shown: Vec<u8>,
}

#[cfg(any(test, target_os = "macos"))]
impl Folder {
    fn by_text(&self) -> bool {
        !self.steps.is_empty()
    }

    /// スレッドの cwd で入り、入った先の番号を照らす。1 階層ずつ入るので、字の長さの上限には当たらない。
    fn enter(&self) -> io::Result<()> {
        if let Some(fd) = &self.fd {
            thread_cwd::enter_fd(fd.as_raw_fd())?;
        }
        for step in &self.steps {
            thread_cwd::enter(step)?;
        }
        if current_id()? != self.id {
            return Err(io::Error::from_raw_os_error(libc::ESTALE));
        }
        Ok(())
    }
}

/// いま居るフォルダ(スレッドの cwd)の番号。検索の権限も要る。
#[cfg(any(test, target_os = "macos"))]
fn current_id() -> io::Result<(u64, u64)> {
    let stat = rustix::fs::stat(".").map_err(os_error)?;
    let stat = entry_stat(&stat);
    Ok((stat.dev, stat.ino))
}

#[derive(Debug)]
enum Place {
    /// 起動時の cwd(プロセスの cwd)。
    Startup,
    /// Linux: 入ったフォルダの fd。
    #[cfg(not(target_os = "macos"))]
    Held(OwnedFd),
    /// Mac: スレッドの cwd が移っている。
    #[cfg(any(test, target_os = "macos"))]
    Thread,
    /// Mac: 固定していないが、起動時の cwd とは別のフォルダに居る(861 行で戻った先が別物だったときと、`descend` で
    /// 作った値)。
    #[cfg(any(test, target_os = "macos"))]
    Folder(Folder),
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
    /// 検査だけが使う: `Fork` の値を `descend` で受け継いだときの、下った先の字(ふだんは空)。
    fault_name: Vec<u8>,
    /// `descend` で作った値とも分け合う。
    trouble: Rc<RefCell<Option<Trouble>>>,
}

/// 子の始めの cwd。
enum ChildDirectory {
    Inherit,
    #[cfg(not(target_os = "macos"))]
    Fd(RawFd),
    /// 開いた fd と、そこから入る字と、照らす番号(字が無ければ照らさない)。
    #[cfg(any(test, target_os = "macos"))]
    Folder(Option<RawFd>, Vec<CString>, (u64, u64)),
}

/// Mac のスレッドの cwd の関数(無ければ `None`)。
#[cfg(target_os = "macos")]
mod thread_cwd {
    use std::ffi::CStr;
    use std::io;

    std::thread_local! {
        /// このスレッドの cwd を移している間か。
        static MOVED: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
    }

    pub fn moved() -> bool {
        MOVED.get()
    }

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
        MOVED.set(true);
        Ok(())
    }

    /// 開いたフォルダへ入る。
    pub fn enter_fd(fd: libc::c_int) -> io::Result<()> {
        let (_, fchdir) = functions().ok_or_else(|| io::Error::from_raw_os_error(libc::ENOTSUP))?;
        // SAFETY: 開いているフォルダの fd を渡す。変わるのは、このスレッドの cwd だけ。
        if unsafe { fchdir(fd) } != 0 {
            return Err(io::Error::last_os_error());
        }
        MOVED.set(true);
        Ok(())
    }

    /// 外す(プロセスの cwd に戻る)。
    pub fn leave() -> io::Result<()> {
        let (_, fchdir) = functions().ok_or_else(|| io::Error::from_raw_os_error(libc::ENOTSUP))?;
        // SAFETY: -1 は、スレッドの cwd を外す決まりの値。
        if unsafe { fchdir(-1) } != 0 {
            return Err(io::Error::last_os_error());
        }
        MOVED.set(false);
        Ok(())
    }
}

/// Linux の単体テストだけ: 子のテスト実行物のプロセスの cwd で、Mac のスレッドの cwd の代わりをする。
#[cfg(all(test, not(target_os = "macos")))]
mod thread_cwd {
    use super::os_error;
    use std::ffi::CStr;
    use std::io;
    use std::os::fd::{BorrowedFd, OwnedFd};
    use std::sync::Mutex;

    /// 移る前のフォルダ(移している間だけ持つ)。
    static START: Mutex<Option<OwnedFd>> = Mutex::new(None);

    fn remember() -> io::Result<()> {
        let mut start = START.lock().unwrap();
        if start.is_none() {
            let flags = rustix::fs::OFlags::PATH | rustix::fs::OFlags::CLOEXEC;
            let open = rustix::fs::open(".", flags, rustix::fs::Mode::empty());
            *start = Some(open.map_err(os_error)?);
        }
        Ok(())
    }

    pub fn moved() -> bool {
        START.lock().unwrap().is_some()
    }

    pub fn enter(name: &CStr) -> io::Result<()> {
        remember()?;
        rustix::process::chdir(name).map_err(os_error)
    }

    pub fn enter_fd(fd: libc::c_int) -> io::Result<()> {
        remember()?;
        // SAFETY: 呼び出し側が持っている fd を、この呼び出しの間だけ借りる。
        rustix::process::fchdir(unsafe { BorrowedFd::borrow_raw(fd) }).map_err(os_error)
    }

    pub fn leave() -> io::Result<()> {
        match START.lock().unwrap().take() {
            Some(start) => rustix::process::fchdir(start).map_err(os_error),
            None => Ok(()),
        }
    }
}

impl Default for Cwd {
    fn default() -> Self {
        Self::startup()
    }
}

/// プロセスの cwd の `getcwd`。Linux は、長くて kernel が答えないときも、旧版(glibc)と同じく値を出す。
pub fn getcwd() -> io::Result<Vec<u8>> {
    let path = std::env::current_dir();
    #[cfg(not(target_os = "macos"))]
    return or_walk_up(path, rustix::fs::CWD);
    #[cfg(target_os = "macos")]
    path.map(|p| p.into_os_string().into_encoded_bytes())
}

/// kernel は、パスが 4096 バイト以上だと `ENAMETOOLONG` で答えない。そのときだけ、`start` から親をたどって組み立てる。
#[cfg(not(target_os = "macos"))]
fn or_walk_up(path: io::Result<std::path::PathBuf>, start: BorrowedFd<'_>) -> io::Result<Vec<u8>> {
    match path {
        Err(error) if error.raw_os_error() == Some(libc::ENAMETOOLONG) => walk_up(start),
        path => path.map(|p| p.into_os_string().into_encoded_bytes()),
    }
}

/// glibc 2.39 の `generic_getcwd`(`sysdeps/posix/getcwd.c`)と同じ手順。`..` を順に開き、番号が同じフォルダの名前を親の
/// 一覧から探す。親を読めない・検索できないとき、名前が見つからないときの失敗の番号も同じになる。musl の `getcwd` には、
/// この続きが無い。
#[cfg(not(target_os = "macos"))]
fn walk_up(start: BorrowedFd<'_>) -> io::Result<Vec<u8>> {
    use rustix::fs::{AtFlags, Dir, FileType, Mode, OFlags};
    let no_follow = AtFlags::SYMLINK_NOFOLLOW;
    let stat = rustix::fs::statat(start, ".", no_follow).map_err(os_error)?;
    let mut this = (stat.st_dev, stat.st_ino);
    let stat = rustix::fs::lstat("/").map_err(os_error)?;
    let root = (stat.st_dev, stat.st_ino);
    let mut names: Vec<Vec<u8>> = Vec::new();
    let mut below: Option<Dir> = None;
    while this != root {
        let from = match &below {
            Some(dir) => dir.fd().map_err(os_error)?,
            None => start,
        };
        let flags = OFlags::RDONLY | OFlags::CLOEXEC;
        let parent = rustix::fs::openat(from, "..", flags, Mode::empty()).map_err(os_error)?;
        let stat = rustix::fs::fstat(&parent).map_err(os_error)?;
        let above = (stat.st_dev, stat.st_ino);
        let mut dir = Dir::new(parent).map_err(os_error)?;
        // 始めは、一覧の番号が同じ物だけを見る。マウント点では一覧の番号が違うので、全部を見る。それでも見つからなければ、
        // 初めに戻して全部を見る。
        let mut by_listed = true;
        let name = loop {
            let entry = match dir.read() {
                Some(entry) => entry.map_err(os_error)?,
                None if by_listed => {
                    by_listed = false;
                    dir.rewind();
                    continue;
                }
                None => return Err(io::Error::from_raw_os_error(libc::ENOENT)),
            };
            let name = entry.file_name();
            if matches!(name.to_bytes(), b"." | b"..")
                || (by_listed && entry.ino() != this.1 && above.0 == this.0)
            {
                continue;
            }
            // 見られない物は飛ばす(探している物なら、最後まで見つからない)。
            let found = rustix::fs::statat(dir.fd().map_err(os_error)?, name, no_follow);
            if found.is_ok_and(|stat| {
                FileType::from_raw_mode(stat.st_mode) == FileType::Directory
                    && (stat.st_dev, stat.st_ino) == this
            }) {
                break name.to_bytes().to_vec();
            }
        };
        names.push(name);
        this = above;
        below = Some(dir);
    }
    if names.is_empty() {
        return Ok(b"/".to_vec());
    }
    Ok(names
        .iter()
        .rev()
        .flat_map(|name| [b"/".as_slice(), name])
        .collect::<Vec<_>>()
        .concat())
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
            fault_name: Vec::new(),
            trouble: Rc::default(),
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
        self.stuck || *self.trouble.borrow() == Some(Trouble::Stuck)
    }

    /// 覚えた、先へ進めない事情(`descend` で作った値で気付いた物も含む)。
    pub fn trouble(&self) -> Option<Trouble> {
        self.trouble.borrow().clone()
    }

    fn note(&self, found: Trouble) {
        let mut trouble = self.trouble.borrow_mut();
        if trouble.is_none() || found == Trouble::Stuck {
            *trouble = Some(found);
        }
    }

    /// 読めないフォルダを字と番号で持っているか(Mac だけ)。
    pub fn held_by_text(&self) -> bool {
        #[cfg(any(test, target_os = "macos"))]
        if let Place::Folder(folder) = &self.place {
            return folder.by_text();
        }
        false
    }

    /// 字で持つフォルダに入って、番号を照らす(ほかの持ち方なら何もしない)。違えば `trouble` に残る。
    pub fn verify(&self) -> io::Result<()> {
        #[cfg(any(test, target_os = "macos"))]
        if let Place::Folder(folder) = &self.place
            && folder.by_text()
        {
            return self.inside(folder, || Ok(()));
        }
        Ok(())
    }

    /// 固定している間か(Mac では、この間は子を起動しない)。
    pub fn thread_moved(&self) -> bool {
        #[cfg(any(test, target_os = "macos"))]
        if matches!(self.place, Place::Thread) {
            return true;
        }
        false
    }

    /// 相対の名前を操作できるか(外せなかった後は、絶対のパスだけ)。
    pub fn can_touch(&self, name: &[u8]) -> bool {
        !self.is_stuck() || name.first() == Some(&b'/')
    }

    /// OS へ渡す (フォルダ, 名前)。字で持つフォルダからの相対の名前は渡せない(`run` か `enter` を使う)。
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
            #[cfg(any(test, target_os = "macos"))]
            Place::Thread => (None, name.into()),
            #[cfg(any(test, target_os = "macos"))]
            Place::Folder(folder) => {
                if folder.by_text() && name.first() != Some(&b'/') {
                    return Err(io::Error::from_raw_os_error(libc::ESTALE));
                }
                (folder.fd.as_ref().map(AsFd::as_fd), name.into())
            }
        })
    }

    /// `name` に 1 つの操作をする。字で持つフォルダからの相対の名前なら、入って番号を照らしてから操作し、外す。
    fn run<T>(
        &self,
        name: &[u8],
        operate: impl FnOnce(BorrowedFd<'_>, &[u8]) -> io::Result<T>,
    ) -> io::Result<T> {
        #[cfg(any(test, target_os = "macos"))]
        if let Place::Folder(folder) = &self.place
            && folder.by_text()
            && name.first() != Some(&b'/')
        {
            return self.inside(folder, || operate(rustix::fs::CWD, name));
        }
        let (dir, path) = self.at(name)?;
        operate(dir.unwrap_or(rustix::fs::CWD), &path)
    }

    /// Mac: スレッドの cwd を移す 1 つの操作。終わったら必ず外す。すでに移している間は、固定を壊さないように断る。
    #[cfg(any(test, target_os = "macos"))]
    fn moving<T>(&self, text: &[u8], work: impl FnOnce() -> io::Result<T>) -> io::Result<T> {
        if self.is_stuck() {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        if thread_cwd::moved() || !self.can_pin() {
            self.note(Trouble::Replaced(text.to_vec()));
            return Err(io::Error::from_raw_os_error(libc::ENOTSUP));
        }
        let result = work();
        let left = if thread_cwd::moved() {
            thread_cwd::leave()
        } else {
            Ok(())
        };
        if left.is_err() || self.fault == CwdFault::Stuck {
            self.note(Trouble::Stuck);
            return Err(io::Error::from_raw_os_error(libc::EIO));
        }
        result
    }

    /// Mac: 持っているフォルダに入り、番号を照らしてから操作する。入れないか違えば、覚えて失敗する。
    #[cfg(any(test, target_os = "macos"))]
    fn inside<T>(&self, folder: &Folder, work: impl FnOnce() -> io::Result<T>) -> io::Result<T> {
        self.moving(&folder.shown, || {
            self.enter_folder(folder)?;
            work()
        })
    }

    #[cfg(any(test, target_os = "macos"))]
    fn enter_folder(&self, folder: &Folder) -> io::Result<()> {
        folder.enter().inspect_err(|_| {
            self.note(Trouble::Replaced(folder.shown.clone()));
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
            self.enter_thread(name)
        }
    }

    /// Mac の `enter`。
    #[cfg(any(test, target_os = "macos"))]
    fn enter_thread(&mut self, name: &[u8]) -> io::Result<()> {
        if !self.can_touch(name) {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        let path = c_string(name)?;
        let pinned = matches!(self.place, Place::Thread);
        let entered = match &self.place {
            Place::Folder(folder) if name.first() != Some(&b'/') => self.enter_folder(folder),
            _ => Ok(()),
        }
        .and_then(|()| thread_cwd::enter(&path));
        if let Err(error) = entered {
            // 居る所は変えない(持っているフォルダへ入っただけなら、外す)。
            if !pinned && thread_cwd::moved() && thread_cwd::leave().is_err() {
                self.note(Trouble::Stuck);
            }
            return Err(error);
        }
        self.place = Place::Thread;
        // Linux の経路と同じく、入った所の検索の権限を確かめる。
        current_id().map(|_| ())
    }

    /// ここから `name` へ移った別の値を作る(`mkdir -p` の階層と、サブシェルの `cd`。居るフォルダは変えない)。
    /// `follow` が偽なら、名前が symlink のとき失敗する。Mac がスレッドの cwd を移すのは、読めないフォルダに入って
    /// 番号を見る間だけ。
    pub fn descend(&self, name: &[u8], follow: bool) -> io::Result<Self> {
        if self.fault == CwdFault::Replaced {
            self.note(Trouble::Replaced(name.to_vec()));
            return Err(io::Error::from_raw_os_error(libc::ESTALE));
        }
        #[cfg(not(target_os = "macos"))]
        let place = Place::Held(self.open_search(name, follow)?);
        #[cfg(target_os = "macos")]
        let place = Place::Folder(self.hold(name, follow)?);
        let mut moved = self.descended(place);
        if self.fault == CwdFault::Fork {
            moved.fault = CwdFault::Fork;
            moved.fault_name = name.to_vec();
        }
        Ok(moved)
    }

    fn descended(&self, place: Place) -> Self {
        Self {
            place,
            start: None,
            stuck: false,
            fault: CwdFault::None,
            fault_name: Vec::new(),
            trouble: Rc::clone(&self.trouble),
        }
    }

    /// Mac の `descend`: フォルダを開いて fd を持つ(後から上の階層を差し替えられても、下る先は変わらない)。
    /// 読み取り権限が無くて開けないときだけ、字と番号で持つ。
    #[cfg(any(test, target_os = "macos"))]
    fn hold(&self, name: &[u8], follow: bool) -> io::Result<Folder> {
        let mut flags = rustix::fs::OFlags::RDONLY
            | rustix::fs::OFlags::DIRECTORY
            | rustix::fs::OFlags::CLOEXEC;
        if !follow {
            flags |= rustix::fs::OFlags::NOFOLLOW;
        }
        let opened = self.run(name, |dir, name| {
            rustix::fs::openat(dir, name, flags, rustix::fs::Mode::empty()).map_err(os_error)
        });
        match opened {
            Ok(fd) => {
                let stat =
                    rustix::fs::statat(&fd, ".", rustix::fs::AtFlags::empty()).map_err(os_error)?;
                let stat = entry_stat(&stat);
                Ok(Folder {
                    fd: Some(fd),
                    steps: Vec::new(),
                    id: (stat.dev, stat.ino),
                    shown: self.shown(name),
                })
            }
            Err(error) if matches!(error.raw_os_error(), Some(libc::EACCES | libc::EPERM)) => {
                self.hold_by_text(name, follow)
            }
            Err(error) => Err(error),
        }
    }

    /// ここから見た `name` の、人に見せる字。
    #[cfg(any(test, target_os = "macos"))]
    fn shown(&self, name: &[u8]) -> Vec<u8> {
        match &self.place {
            Place::Folder(folder) if name.first() != Some(&b'/') => {
                [folder.shown.as_slice(), b"/", name].concat()
            }
            _ => name.to_vec(),
        }
    }

    /// 読めないフォルダに入って番号を取り、字と一緒に持つ。番号は、入った先の `.` から取る。
    #[cfg(any(test, target_os = "macos"))]
    fn hold_by_text(&self, name: &[u8], follow: bool) -> io::Result<Folder> {
        let step = c_string(name)?;
        let base = match &self.place {
            Place::Folder(folder) if name.first() != Some(&b'/') => Some(folder),
            _ => None,
        };
        let shown = self.shown(name);
        let id = self.moving(&shown, || {
            if let Some(base) = base {
                self.enter_folder(base)?;
            }
            // リンクを辿らないときは、名前そのものの番号と、入った先の番号が同じことを確かめる。
            let named = if follow {
                None
            } else {
                let stat = rustix::fs::lstat(step.as_c_str()).map_err(os_error)?;
                let stat = entry_stat(&stat);
                if stat.kind != EntryKind::Directory {
                    return Err(io::Error::from_raw_os_error(libc::ENOTDIR));
                }
                Some((stat.dev, stat.ino))
            };
            thread_cwd::enter(&step)?;
            let id = current_id()?;
            if named.is_some_and(|named| named != id) {
                self.note(Trouble::Replaced(shown.clone()));
                return Err(io::Error::from_raw_os_error(libc::ESTALE));
            }
            Ok(id)
        })?;
        let mut fd = None;
        let mut steps = Vec::new();
        if let Some(base) = base {
            fd = base.fd.as_ref().map(OwnedFd::try_clone).transpose()?;
            steps.clone_from(&base.steps);
        }
        steps.push(step);
        Ok(Folder {
            fd,
            steps,
            id,
            shown,
        })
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
            self.return_by_thread(name)
        }
    }

    /// Mac の `return_to`: 入った先の番号を見てから外す。起動時と別の物なら、読み取りで開いた fd で持つ。開けない
    /// ときだけ、字と番号で持つ。
    #[cfg(any(test, target_os = "macos"))]
    fn return_by_thread(&mut self, name: &[u8]) -> io::Result<()> {
        if !self.can_pin() {
            // 入って確かめられない(固定もしていない)。起動時のフォルダと同じ物のときだけ成功にする。
            let inside = [name, b"/."].concat();
            let stat = entry_stat(&rustix::fs::stat(inside).map_err(os_error)?);
            self.release()?;
            if self.start == Some((stat.dev, stat.ino)) {
                return Ok(());
            }
            self.note(Trouble::Replaced(name.to_vec()));
            return Err(io::Error::from_raw_os_error(libc::ENOTSUP));
        }
        let step = c_string(name)?;
        self.enter_thread(name)?;
        let id = current_id()?;
        let flags = rustix::fs::OFlags::RDONLY | rustix::fs::OFlags::CLOEXEC;
        let fd = rustix::fs::open(".", flags, rustix::fs::Mode::empty()).ok();
        self.release()?;
        if self.start != Some(id) {
            let steps = if fd.is_some() { Vec::new() } else { vec![step] };
            self.place = Place::Folder(Folder {
                fd,
                steps,
                id,
                shown: name.to_vec(),
            });
        }
        Ok(())
    }

    /// 固定を外す。外せなければ、以後は相対のパスに触れない。
    pub fn release(&mut self) -> io::Result<()> {
        #[cfg(any(test, target_os = "macos"))]
        let left = if matches!(self.place, Place::Thread) {
            thread_cwd::leave()
        } else {
            Ok(())
        };
        #[cfg(not(any(test, target_os = "macos")))]
        let left: io::Result<()> = Ok(());
        let left = match self.fault {
            CwdFault::Stuck => Err(io::Error::from_raw_os_error(libc::EIO)),
            CwdFault::StuckOnce => {
                self.fault = CwdFault::None;
                Err(io::Error::from_raw_os_error(libc::EIO))
            }
            _ => left,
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

    /// `getcwd`。`descend` で作った値では、そのフォルダへ移ったときの値(パスから引き直さないので、親に検索の権限が
    /// 無くても、旧版の `getcwd` と同じ値か同じ失敗になる)。
    pub fn path(&self) -> io::Result<Vec<u8>> {
        if self.is_stuck() {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        match &self.place {
            #[cfg(not(target_os = "macos"))]
            Place::Held(_) if self.fault == CwdFault::Fork => {
                self.note(Trouble::Replaced(self.fault_name.clone()));
                Err(io::Error::from_raw_os_error(libc::ESTALE))
            }
            #[cfg(not(target_os = "macos"))]
            Place::Held(fd) => {
                let stat = rustix::fs::fstat(fd).map_err(os_error)?;
                if stat.st_nlink == 0 {
                    return Err(io::Error::from_raw_os_error(libc::ENOENT));
                }
                let link = std::fs::read_link(format!("/proc/self/fd/{}", fd.as_raw_fd()));
                or_walk_up(link, fd.as_fd())
            }
            #[cfg(any(test, target_os = "macos"))]
            Place::Folder(folder) => self.getcwd_in_child(folder),
            _ => getcwd(),
        }
    }

    /// Mac: 持っているフォルダの `getcwd`。旧版の `$(…)` と同じく、fork した子の中で移って本物を呼ぶ(スレッドの cwd は
    /// 移さない)。移れない・番号が違う・子を作れない・子の答えが欠けた・バッファーの上限を超えたときは、確かめられない物として覚える
    /// (値が無いまま先へ進まず、外へ書かずに止まる)。`Err` で覚えが無いのは、本物の `getcwd` の失敗だけ。
    #[cfg(any(test, target_os = "macos"))]
    fn getcwd_in_child(&self, folder: &Folder) -> io::Result<Vec<u8>> {
        self.getcwd_with(folder, GETCWD_SIZES)
    }

    /// `sizes` は、子へ渡すバッファーの (始めの大きさ, 上限)。足りないとき(`ERANGE`)だけ、倍にしてやり直す。
    #[cfg(any(test, target_os = "macos"))]
    fn getcwd_with(&self, folder: &Folder, sizes: (usize, usize)) -> io::Result<Vec<u8>> {
        let (mut size, limit) = sizes;
        let answer = loop {
            // 固定している間は子を作らない(スレッドの cwd が子へ渡る)。別のスレッドが居るか数えられないときも
            // 作らない(`answer_in_child` の安全の理由)。
            if thread_cwd::moved() || self.fault == CwdFault::Fork || thread_count() != Some(1) {
                break None;
            }
            match ask_child(folder, size) {
                Ok(Some(Err(libc::ERANGE))) if size < limit => {
                    size = size.saturating_mul(2).min(limit);
                }
                Ok(Some(Err(libc::ERANGE))) | Ok(None) | Err(_) => break None,
                Ok(Some(result)) => break Some(result),
            }
        };
        match answer {
            Some(result) => result.map_err(io::Error::from_raw_os_error),
            None => {
                self.note(Trouble::Replaced(folder.shown.clone()));
                Err(io::Error::from_raw_os_error(libc::ESTALE))
            }
        }
    }

    /// `stat`(`follow`)か `lstat`。
    pub fn stat(&self, name: &[u8], follow: bool) -> io::Result<EntryStat> {
        let flags = if follow {
            rustix::fs::AtFlags::empty()
        } else {
            rustix::fs::AtFlags::SYMLINK_NOFOLLOW
        };
        self.run(name, |dir, name| {
            rustix::fs::statat(dir, name, flags)
                .map(|stat| entry_stat(&stat))
                .map_err(os_error)
        })
    }

    /// 実効の uid での可否(`effective_access` と同じ)。
    pub fn access(&self, name: &[u8], mode: Access) -> bool {
        self.run(name, |dir, name| {
            let path = c_string(name)?;
            // SAFETY: 開いているフォルダの fd か AT_FDCWD と、NUL で終わるパスを渡す。
            let code = unsafe {
                libc::faccessat(dir.as_raw_fd(), path.as_ptr(), mode.raw(), libc::AT_EACCESS)
            };
            Ok(code == 0)
        })
        .unwrap_or(false)
    }

    /// `mkdir`(umask が効く)。
    pub fn mkdir(&self, name: &[u8], mode: u32) -> io::Result<()> {
        let mode = rustix::fs::Mode::from_raw_mode(mode as rustix::fs::RawMode);
        self.run(name, |dir, name| {
            rustix::fs::mkdirat(dir, name, mode).map_err(os_error)
        })
    }

    /// `chmod`(リンクを辿る)。
    pub fn chmod(&self, name: &[u8], mode: u32) -> io::Result<()> {
        let mode = rustix::fs::Mode::from_raw_mode(mode as rustix::fs::RawMode);
        self.run(name, |dir, name| {
            rustix::fs::chmodat(dir, name, mode, rustix::fs::AtFlags::empty()).map_err(os_error)
        })
    }

    /// ログを開く(bash の `>` の `open`。`O_TRUNC` は付けない)。1 回だけ呼び、`EINTR` でもやり直さない
    /// (FIFO で読み手を待つ間の信号を、bash と同じに扱うため)。
    pub fn open_log(&self, name: &[u8], exclusive: bool) -> io::Result<OwnedFd> {
        let mut flags =
            rustix::fs::OFlags::WRONLY | rustix::fs::OFlags::CREATE | rustix::fs::OFlags::CLOEXEC;
        if exclusive {
            flags |= rustix::fs::OFlags::EXCL;
        }
        self.run(name, |dir, name| {
            rustix::fs::openat(dir, name, flags, rustix::fs::Mode::from_raw_mode(0o666))
                .map_err(os_error)
        })
    }

    /// `< <パス>` の `open`。
    pub fn open_read(&self, name: &[u8]) -> io::Result<OwnedFd> {
        let flags = rustix::fs::OFlags::RDONLY | rustix::fs::OFlags::CLOEXEC;
        self.run(name, |dir, name| {
            rustix::fs::openat(dir, name, flags, rustix::fs::Mode::empty()).map_err(os_error)
        })
    }

    /// 子の始めの cwd。スレッドの cwd を移している間と、外せなかった後は、起動させない。
    fn child_directory(&self) -> io::Result<ChildDirectory> {
        if self.is_stuck() {
            return Err(io::Error::from_raw_os_error(libc::EPERM));
        }
        if self.fault != CwdFault::Late {
            self.verify()?;
        }
        match &self.place {
            Place::Startup => Ok(ChildDirectory::Inherit),
            #[cfg(not(target_os = "macos"))]
            Place::Held(fd) => Ok(ChildDirectory::Fd(fd.as_raw_fd())),
            #[cfg(any(test, target_os = "macos"))]
            Place::Thread => Err(io::Error::from_raw_os_error(libc::EPERM)),
            #[cfg(any(test, target_os = "macos"))]
            Place::Folder(folder) => Ok(ChildDirectory::Folder(
                folder.fd.as_ref().map(AsRawFd::as_raw_fd),
                folder.steps.clone(),
                folder.id,
            )),
        }
    }
}

#[cfg(any(test, target_os = "macos"))]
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
    // 持っているフォルダへ子が入れたかを知らせるパイプ(入れなければ 1 バイト書く)。fd で持つときも、後から検索の
    // 権限を外されると入れない。
    #[cfg(any(test, target_os = "macos"))]
    let report = match &directory {
        ChildDirectory::Folder(..) => match close_on_exec_pipe() {
            Ok(report) => Some(report),
            Err(error) => {
                close_pipe(pipe_fds);
                return Err(error);
            }
        },
        _ => None,
    };
    // SAFETY: このプロセスはスレッドを 1 つしか持たない。子は下の非同期信号安全な呼出しだけを行い、
    // 確保をしない(引数は fork の前に用意した)。
    let pid = unsafe { libc::fork() };
    if pid < 0 {
        let error = io::Error::last_os_error();
        close_pipe(pipe_fds);
        return Err(error);
    }
    if pid == 0 {
        // SAFETY: fork の後の子。非同期信号安全な呼出しだけを行い、戻らない。
        unsafe {
            let entered = match &directory {
                ChildDirectory::Inherit => 0,
                #[cfg(not(target_os = "macos"))]
                ChildDirectory::Fd(fd) => libc::fchdir(*fd),
                #[cfg(any(test, target_os = "macos"))]
                ChildDirectory::Folder(fd, steps, id) => enter_in_child(*fd, steps, *id),
            };
            if entered != 0 {
                #[cfg(any(test, target_os = "macos"))]
                if let Some((_, write)) = &report {
                    libc::write(write.as_raw_fd(), c"!".as_ptr().cast(), 1);
                }
                libc::_exit(126);
            }
            #[cfg(any(test, target_os = "macos"))]
            if let Some((_, write)) = &report {
                libc::close(write.as_raw_fd());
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
    #[cfg(any(test, target_os = "macos"))]
    if let Some((read, write)) = report {
        drop(write);
        let mut byte = [0u8];
        let failed = loop {
            match read_once(read.as_fd(), &mut byte) {
                Err(error) if error.raw_os_error() == Some(libc::EINTR) => {}
                Ok(0) => break false,
                Ok(_) | Err(_) => break true,
            }
        };
        if failed {
            // 子は何も起動せずに終わる。
            while wait_once(pid).is_err_and(|error| error.raw_os_error() == Some(libc::EINTR)) {}
            if let Some(cwd) = spec.directory
                && let Place::Folder(folder) = &cwd.place
            {
                cwd.note(Trouble::Replaced(folder.shown.clone()));
            }
            return Err(io::Error::from_raw_os_error(libc::ESTALE));
        }
    }
    Ok(Child { pid, stdout })
}

/// `pipe` の 2 つの fd を閉じる(開いていなければ何もしない)。
fn close_pipe(fds: [libc::c_int; 2]) {
    for fd in fds.into_iter().filter(|fd| *fd >= 0) {
        // SAFETY: `spawn` が開いて、まだ誰にも渡していない fd を閉じる。
        unsafe { libc::close(fd) };
    }
}

/// exec で閉じるパイプ(読み口, 書き口)。
#[cfg(any(test, target_os = "macos"))]
fn close_on_exec_pipe() -> io::Result<(OwnedFd, OwnedFd)> {
    let mut fds = [-1 as libc::c_int; 2];
    // SAFETY: 2 つの fd を受ける配列を渡す。成功したら、その 2 つを所有する。
    let (read, write) = unsafe {
        if libc::pipe(fds.as_mut_ptr()) != 0 {
            return Err(io::Error::last_os_error());
        }
        (OwnedFd::from_raw_fd(fds[0]), OwnedFd::from_raw_fd(fds[1]))
    };
    for fd in [&read, &write] {
        rustix::io::fcntl_setfd(fd, rustix::io::FdFlags::CLOEXEC).map_err(os_error)?;
    }
    Ok((read, write))
}

/// fork の後の子が、持っているフォルダへ入る。字で入ったら `.` の番号を照らす。入れなければ 0 以外。
///
/// # Safety
/// fork の後の子だけが呼ぶ。非同期信号安全な呼出しだけを行い、確保をしない。
#[cfg(any(test, target_os = "macos"))]
unsafe fn enter_in_child(fd: Option<RawFd>, steps: &[CString], id: (u64, u64)) -> libc::c_int {
    // SAFETY: 開いている fd と、NUL で終わる字と、有効な受け取り先だけを渡す。
    unsafe {
        if let Some(fd) = fd
            && libc::fchdir(fd) != 0
        {
            return -1;
        }
        for step in steps {
            if libc::chdir(step.as_ptr()) != 0 {
                return -1;
            }
        }
        if steps.is_empty() {
            return 0;
        }
        let mut info: libc::stat = std::mem::zeroed();
        #[allow(clippy::unnecessary_cast)]
        if libc::stat(c".".as_ptr(), &mut info) != 0
            || (info.st_dev as u64, info.st_ino as u64) != id
        {
            return -1;
        }
        0
    }
}

/// `getcwd` の子へ渡すバッファーの (始めの大きさ, 上限)。
#[cfg(any(test, target_os = "macos"))]
const GETCWD_SIZES: (usize, usize) = (64 * 1024, 1024 * 1024);

/// テストだけの口: このスレッドから見える「プロセスのスレッドの数」を差し替える(テストの枠組みは自分のスレッドを
/// 作るため)。release の実行物には無い。製品のソースが使わないことは、cli の単体テスト
/// `thread_count_hook_is_used_only_by_tests` が確かめる。
#[cfg(any(test, debug_assertions))]
pub mod test_threads {
    std::thread_local! {
        static COUNT: std::cell::Cell<Option<Option<i32>>> = const { std::cell::Cell::new(None) };
    }

    /// `Some(n)` は数えた数、`None` は数えられなかったこと。このスレッドだけに効く。
    pub fn pretend(count: Option<i32>) {
        COUNT.set(Some(count));
    }

    /// 本当の数に戻す。
    pub fn restore() {
        COUNT.set(None);
    }

    #[cfg(any(test, target_os = "macos"))]
    pub(super) fn get() -> Option<Option<i32>> {
        COUNT.get()
    }
}

/// このプロセスのスレッドの数(数えられなければ `None`)。
#[cfg(any(test, target_os = "macos"))]
fn thread_count() -> Option<i32> {
    #[cfg(any(test, debug_assertions))]
    if let Some(count) = test_threads::get() {
        return count;
    }
    kernel_thread_count()
}

/// kernel が数えた、今のスレッドの数。`pthread_is_threaded_np` は使わない: `pthread_create` を呼んだことがあるかの
/// 印で、今の数ではなく、kernel が作る作業スレッドを数えるかも決まっていない。数が 1 なら、居るのは数えている自分だけ
/// なので、fork までの間に増えることも無い。
#[cfg(target_os = "macos")]
fn kernel_thread_count() -> Option<i32> {
    let size = libc::c_int::try_from(size_of::<libc::proc_taskinfo>()).ok()?;
    // SAFETY: 0 で埋めた受け取り先と、その大きさを渡す。
    let (got, info) = unsafe {
        let mut info: libc::proc_taskinfo = std::mem::zeroed();
        let got = libc::proc_pidinfo(
            libc::getpid(),
            libc::PROC_PIDTASKINFO,
            0,
            (&raw mut info).cast(),
            size,
        );
        (got, info)
    };
    (got == size).then_some(info.pti_threadnum)
}

/// Linux の単体テストだけ。
#[cfg(all(test, not(target_os = "macos")))]
fn kernel_thread_count() -> Option<i32> {
    i32::try_from(std::fs::read_dir("/proc/self/task").ok()?.count()).ok()
}

/// 子の答え: 移れないか番号が違えば `None`、ほかは `getcwd` の結果(失敗は番号)。
#[cfg(any(test, target_os = "macos"))]
type Answer = Option<Result<Vec<u8>, i32>>;

/// fork した子が、フォルダへ移って番号を照らし、`size` バイトのバッファーで `getcwd` を呼んだ結果。`Err` は、子を
/// 作れないか、答えが欠けたとき。
#[cfg(any(test, target_os = "macos"))]
fn ask_child(folder: &Folder, size: usize) -> io::Result<Answer> {
    // 子の中では確保しないので、置き場は親が用意する。
    let mut space = vec![0u8; size];
    let (start, fd) = (
        space.as_mut_ptr(),
        folder.fd.as_ref().map(AsRawFd::as_raw_fd),
    );
    let answer = run_child(|out| {
        // SAFETY: fork の後の子。fd と置き場は、親が持つ物の複製で、大きさは `size`。
        unsafe { answer_in_child(fd, &folder.steps, folder.id, (start, size), out) }
    })?;
    parse_answer(&answer)
}

/// 子で `work` を呼び、書いた物を全部読んで、子を回収する。`work` は、fork の後に許される処理だけをし、戻るか
/// `_exit` で終わる(戻っても、すぐ `_exit` する)。
#[cfg(any(test, target_os = "macos"))]
fn run_child(work: impl FnOnce(RawFd)) -> io::Result<Vec<u8>> {
    let (read, write) = close_on_exec_pipe()?;
    // 子が信号の記録の処理を動かさないように、fork の間だけ全部の信号を止める。親に届いた信号は、止めを戻した
    // ときに届く(失わない)。子は止めたまま終わる。
    // SAFETY: sigset_t を 0 で埋めてから使い、元の止めを受け取る。
    let before = unsafe {
        let mut all: libc::sigset_t = std::mem::zeroed();
        let mut before: libc::sigset_t = std::mem::zeroed();
        libc::sigfillset(&mut all);
        let code = libc::pthread_sigmask(libc::SIG_SETMASK, &all, &mut before);
        if code != 0 {
            return Err(io::Error::from_raw_os_error(code));
        }
        before
    };
    let (read_fd, write_fd) = (read.as_raw_fd(), write.as_raw_fd());
    // SAFETY: 子は読み口を閉じ、`work` を呼び、必ず `_exit` で終わる(後片付けの Drop も、終わりの処理も通らない)。
    let pid = unsafe { libc::fork() };
    if pid == 0 {
        // SAFETY: 上のとおり。読み口は、この子の中の複製だけを閉じる。
        unsafe {
            libc::close(read_fd);
            work(write_fd);
            libc::_exit(1);
        }
    }
    let failed = (pid < 0).then(io::Error::last_os_error);
    // SAFETY: 上で受け取った止めへ戻す。
    unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &before, std::ptr::null_mut()) };
    if let Some(error) = failed {
        return Err(error);
    }
    drop(write);
    // `read_to_end` は `EINTR` で読み続ける。
    let mut answer = Vec::new();
    let got = io::Read::read_to_end(&mut std::fs::File::from(read), &mut answer);
    // 書き口は閉じたので、子はすぐに終わる。読み取りの成否に関わらず回収する。
    while wait_once(pid).is_err_and(|error| error.raw_os_error() == Some(libc::EINTR)) {}
    got.map(|_| answer)
}

/// `getcwd` の子の答えの種類(続く 8 バイトは、失敗の番号かパスの長さ)。
#[cfg(any(test, target_os = "macos"))]
const CHILD_LOST: u8 = 0;
#[cfg(any(test, target_os = "macos"))]
const CHILD_FAILED: u8 = 1;
#[cfg(any(test, target_os = "macos"))]
const CHILD_PATH: u8 = 2;

/// 子の答え(種類 1 バイト・数 8 バイト・パス)を読む。欠けているか余れば `Err`(子が途中で死んだとき)。
#[cfg(any(test, target_os = "macos"))]
fn parse_answer(answer: &[u8]) -> io::Result<Answer> {
    let broken = || io::Error::from_raw_os_error(libc::EIO);
    let (kind, rest) = answer.split_first().ok_or_else(broken)?;
    let (number, path) = rest.split_first_chunk::<8>().ok_or_else(broken)?;
    let number = u64::from_ne_bytes(*number);
    match *kind {
        CHILD_LOST if number == 0 && path.is_empty() => Ok(None),
        CHILD_FAILED if path.is_empty() => {
            let errno = i32::try_from(number).map_err(|_| broken())?;
            Ok(Some(Err(errno)))
        }
        CHILD_PATH if number == path.len() as u64 && !path.is_empty() => {
            Ok(Some(Ok(path.to_vec())))
        }
        _ => Err(broken()),
    }
}

/// `ask_child` の子: 移って番号を照らし、`space`(置き場と大きさ)で `getcwd` を呼び、結果を `out` へ書いて終わる。
///
/// バッファーを渡しても、NULL を渡す bash の `getcwd(0, 0)` と値も失敗の番号も変わらない。根拠は Apple の公開ソース
/// `Libc-1752.120.2`・`Libc-1507.100.9` の `gen/FreeBSD/getcwd.c`:
/// - 前半(`F_GETPATH`)は、大きさが MAXPATHLEN(1024)以上なら、渡した置き場へそのまま書く。NULL のときも
///   同じ大きさを確保して書くので、同じ道になる。
/// - 続き(親をたどる)は、置き場の後ろから名前を書く。違いは、足りないときだけである。NULL なら広げ、渡した
///   置き場なら `ERANGE` で終わる。だから、`ERANGE` のときは親が大きくしてやり直す。
///
/// # Safety
/// fork の後の子だけが呼ぶ。`getcwd` のほかは非同期信号安全な呼出しだけで、確保・panic・Rust の標準の入出力・Drop を
/// 通らず、必ず `_exit` で終わる。`space` は書ける領域。
/// Mac の `getcwd` は、前半では確保をしない。続きは `fdopendir` で確保とロックを使う。だから、fork の直前に、この
/// プロセスのスレッドが 1 つだけなことを確かめる(`getcwd_with`)。1 つなら、fork のときにほかのスレッドがロックを
/// 持っていることは無い。信号の処理も確保をしない。
#[cfg(any(test, target_os = "macos"))]
unsafe fn answer_in_child(
    fd: Option<RawFd>,
    steps: &[CString],
    id: (u64, u64),
    space: (*mut u8, usize),
    out: libc::c_int,
) -> ! {
    // SAFETY: 開いている fd と、NUL で終わる字と、書ける領域とその大きさだけを渡す。成功した `getcwd` は、領域の中に
    // NUL で終わる字を書く。
    unsafe {
        let mut kind = CHILD_LOST;
        let mut number = 0u64;
        let mut length = 0usize;
        if enter_in_child(fd, steps, id) == 0 {
            if libc::getcwd(space.0.cast(), space.1).is_null() {
                kind = CHILD_FAILED;
                number = errno_value() as u64;
            } else {
                kind = CHILD_PATH;
                length = libc::strlen(space.0.cast());
                number = length as u64;
            }
        }
        write_in_child(out, (&raw const kind).cast(), 1);
        write_in_child(out, (&raw const number).cast(), size_of::<u64>());
        write_in_child(out, space.0.cast(), length);
        libc::_exit(0)
    }
}

/// 子の書き込み。全部を書けなければ終わる(親は、欠けた答えとして扱う)。
///
/// # Safety
/// fork の後の子だけが呼ぶ。`data` から `left` バイトは読める領域。
#[cfg(any(test, target_os = "macos"))]
unsafe fn write_in_child(out: libc::c_int, mut data: *const u8, mut left: usize) {
    // SAFETY: 残りの長さの中だけを渡して進める。あふれの検査(panic)を通らない演算を使う。
    unsafe {
        while left > 0 {
            let wrote = libc::write(out, data.cast(), left);
            if wrote <= 0 {
                libc::_exit(1);
            }
            data = data.wrapping_add(wrote as usize);
            left = left.wrapping_sub(wrote as usize);
        }
    }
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
    pub(crate) fn mbrtowc_l(
        wide: *mut libc::wchar_t,
        bytes: *const libc::c_char,
        length: libc::size_t,
        state: *mut MbState,
        locale: libc::locale_t,
    ) -> libc::size_t;
}

/// Mac の `mbstate_t`(`<sys/_types.h>` の `__mbstate_t`: 128 バイトの共用体で、`long long` の境界に置く)。
#[cfg(target_os = "macos")]
#[repr(C, align(8))]
pub(crate) struct MbState(pub(crate) [u8; 128]);

/// 地域設定の文字コードの名前(`nl_langinfo_l(CODESET)`)。
///
/// `en_US`・`ja_JP` のように文字コードを書かない名前では、中身が UTF-8 でも空が返る(実測。2026-12-27)。空のときだけ、
/// `あ` を 1 字の U+3042 と読めるなら `UTF-8` とする。読めなければ空のまま。
///
/// `en_us.utf-8` のような名前も、大文字と小文字を区別しない置き場では見つかり、旧版は UTF-8 で動く(実測)。返る名前は
/// 渡した字のままと推測されるので、大文字と小文字だけが違う `UTF-8` は `UTF-8` にそろえる。ほかの名前は変えない。
///
/// # Safety
///
/// `locale` は、`newlocale` が返した null でない物で、まだ解放していないこと。
#[cfg(target_os = "macos")]
pub(crate) unsafe fn mac_codeset_of(locale: libc::locale_t) -> Option<Vec<u8>> {
    // SAFETY: 有効な locale を渡す。戻り値はその locale の中の文字列で、locale が有効な間に複製する。
    let name = unsafe {
        let text = nl_langinfo_l(libc::CODESET, locale);
        if text.is_null() {
            return None;
        }
        std::ffi::CStr::from_ptr(text).to_bytes().to_vec()
    };
    if name.eq_ignore_ascii_case(b"UTF-8") {
        return Some(b"UTF-8".to_vec());
    }
    if !name.is_empty() {
        return Some(name);
    }
    let bytes = "\u{3042}".as_bytes();
    let mut wide: libc::wchar_t = 0;
    let mut state = MbState([0; 128]);
    // SAFETY: 読む長さは `bytes` の長さ。`wide` と、全部 0(始めの状態)の `state` は呼出しの間だけ貸す。locale は有効。
    let length = unsafe {
        mbrtowc_l(
            &mut wide,
            bytes.as_ptr().cast(),
            bytes.len(),
            &mut state,
            locale,
        )
    };
    let utf8 = length == bytes.len() && wide == 0x3042;
    Some(if utf8 { b"UTF-8".to_vec() } else { name })
}

/// Mac の `newlocale(LC_CTYPE_MASK, name)` と `mac_codeset_of`。入っていなければ `None`。
#[cfg(target_os = "macos")]
pub fn mac_codeset(name: &[u8]) -> Option<Vec<u8>> {
    let name = CString::new(name).ok()?;
    // SAFETY: NUL で終わる名前と null の基を渡す。結果は下で解放する。
    let locale =
        unsafe { libc::newlocale(libc::LC_CTYPE_MASK, name.as_ptr(), std::ptr::null_mut()) };
    if locale.is_null() {
        return None;
    }
    // SAFETY: 上で確かめた null でない locale を渡し、その後に 1 回だけ解放する。
    unsafe {
        let out = mac_codeset_of(locale);
        libc::freelocale(locale);
        out
    }
}

/// Mac の `newlocale(LC_ALL_MASK, name)` が成り立つか(全部の種類が入っているか)。
#[cfg(target_os = "macos")]
pub fn mac_all_installed(name: &[u8]) -> bool {
    let Ok(name) = CString::new(name) else {
        return false;
    };
    // SAFETY: NUL で終わる名前と null の基を渡す。null でなければ、下で 1 回だけ解放する。
    unsafe {
        let locale = libc::newlocale(libc::LC_ALL_MASK, name.as_ptr(), std::ptr::null_mut());
        if locale.is_null() {
            return false;
        }
        libc::freelocale(locale);
    }
    true
}

#[cfg(test)]
mod tests {
    //! 信号・fd を変える検査は、このテスト実行物を子として起動し、その中だけで行う。
    use super::*;
    use crate::runner_process::tests::{
        FIFO_TURN, fifo_body, fifo_rounds, high_copy, watch_fifo, write_fifo,
    };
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

    /// 開いた入力を、`InputReader` で終わりまで読む。`again` なら、終わりの後にもう一度読む(`select` で扱えない番号の
    /// FIFO では偽にする。終わりを覚えないので、Mac では来ない書き手を待ち続ける)。
    fn read_input(fd: BorrowedFd<'_>, again: bool) -> Vec<u8> {
        let mut input = InputReader::new(fd);
        let mut buffer = vec![0u8; 65536];
        let mut out = Vec::new();
        loop {
            let count = input.read_once(&mut buffer).unwrap();
            if count == 0 {
                if again {
                    // 終わりの後に読んでも、待たずに 0 を返す。
                    assert_eq!(input.read_once(&mut buffer).unwrap(), 0);
                }
                return out;
            }
            out.extend_from_slice(&buffer[..count]);
        }
    }

    fn fifo_dir(label: &str) -> (std::path::PathBuf, std::path::PathBuf) {
        let dir = std::env::temp_dir().join(format!("r4x-input-{label}-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let fifo = dir.join("fifo");
        implement_guard::make_fifo(fifo.as_os_str().as_encoded_bytes(), 0o600).unwrap();
        (dir, fifo)
    }

    /// 書き手(別のスレッド)が閉じる時点をずらしながら、終わりまで読めることを繰り返し確かめる(#599)。
    fn read_many_inputs(name: &str, writes: bool) {
        if !in_child(name) {
            return;
        }
        let rounds = fifo_rounds(20_000);
        let (dir, fifo) = fifo_dir("many");
        let path = fifo.clone();
        let writer = std::thread::spawn(move || {
            for round in 0..rounds {
                write_fifo(&path, round, writes);
                // 読み手がこの回の FIFO を閉じるまで、次を開かない。
                while FIFO_TURN.load(Ordering::SeqCst) <= round {
                    std::thread::yield_now();
                }
            }
        });
        watch_fifo();
        for round in 0..rounds {
            let file = std::fs::File::open(&fifo).unwrap();
            let out = read_input(file.as_fd(), true);
            assert!(
                out == fifo_body(round, writes),
                "{round} 回目: {} バイト",
                out.len()
            );
            drop(file);
            FIFO_TURN.store(round + 1, Ordering::SeqCst);
        }
        writer.join().unwrap();
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn input_reader_ends_when_the_writer_closes_without_writing() {
        read_many_inputs(
            "input_reader_ends_when_the_writer_closes_without_writing",
            false,
        );
    }

    #[test]
    fn input_reader_ends_when_the_writer_closes_after_writing() {
        read_many_inputs(
            "input_reader_ends_when_the_writer_closes_after_writing",
            true,
        );
    }

    /// `select` で扱えない番号の FIFO と通常ファイルも読む。
    #[test]
    fn input_reader_reads_high_numbers() {
        if !in_child("input_reader_reads_high_numbers") {
            return;
        }
        let (dir, fifo) = fifo_dir("high");
        let want = fifo_body(0, true);
        let plain = dir.join("file");
        std::fs::write(&plain, &want).unwrap();
        let file = std::fs::File::open(&plain).unwrap();
        assert_eq!(read_input(high_copy(file.as_fd()).as_fd(), true), want);
        watch_fifo();
        // 書き終えて閉じてから読み始める(Mac では、読む間に閉じると止まりうる)。
        let writer = std::thread::spawn({
            let fifo = fifo.clone();
            move || write_fifo(&fifo, 0, true)
        });
        let file = std::fs::File::open(&fifo).unwrap();
        writer.join().unwrap();
        let high = high_copy(file.as_fd());
        assert!(!is_selectable_fifo(high.as_fd()) && is_selectable_fifo(file.as_fd()));
        drop(file);
        assert_eq!(read_input(high.as_fd(), false), want);
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    /// Linux では、終わりの後に来た 2 人目の書き手の続きも読む(`read` だけのときと同じ)。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn input_reader_reads_again_after_the_end() {
        if !in_child("input_reader_reads_again_after_the_end") {
            return;
        }
        let (dir, fifo) = fifo_dir("again");
        watch_fifo();
        let write = || {
            let fifo = fifo.clone();
            std::thread::spawn(move || write_fifo(&fifo, 0, true))
        };
        let writer = write();
        let file = std::fs::File::open(&fifo).unwrap();
        let mut input = InputReader::new(file.as_fd());
        for (turn, mut writer) in [Some(writer), None].into_iter().enumerate() {
            let writer = writer.take().unwrap_or_else(write);
            writer.join().unwrap();
            let mut buffer = [0u8; 64];
            let count = input.read_once(&mut buffer).unwrap();
            assert_eq!(buffer[..count], fifo_body(0, true), "{turn}");
            assert_eq!(input.read_once(&mut buffer).unwrap(), 0, "{turn}");
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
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

    /// 作業フォルダ。テストの枠組みのスレッドは数えないことにする。
    fn scratch(label: &str) -> std::path::PathBuf {
        test_threads::pretend(Some(1));
        let base = std::env::temp_dir().canonicalize().unwrap();
        let dir = base.join(format!("r4x2-getcwd-{label}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn set_mode(path: &std::path::Path, mode: u32) {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
    }

    fn raw(path: &std::path::Path) -> Vec<u8> {
        path.as_os_str().as_encoded_bytes().to_vec()
    }

    /// Mac の `descend`(Linux でも同じ形で流す)。
    fn held(here: &Cwd, name: &[u8]) -> io::Result<Cwd> {
        Ok(here.descended(Place::Folder(here.hold(name, true)?)))
    }

    /// プロセスの cwd の、本物の getcwd(bash と同じ呼び方。失敗は errno)。
    fn real_getcwd() -> Result<Vec<u8>, i32> {
        // SAFETY: NULL を渡して確保させ、NUL で終わる字を写してから解放する。
        unsafe {
            let path = libc::getcwd(std::ptr::null_mut(), 0);
            if path.is_null() {
                return Err(errno_value());
            }
            let value = std::ffi::CStr::from_ptr(path).to_bytes().to_vec();
            libc::free(path.cast());
            Ok(value)
        }
    }

    /// `path` をプロセスの cwd にして呼んだ、本物の getcwd。
    fn real_at(path: &std::path::Path) -> Result<Vec<u8>, i32> {
        let before = std::env::current_dir().unwrap();
        std::env::set_current_dir(path).unwrap();
        let real = real_getcwd();
        std::env::set_current_dir(before).unwrap();
        real
    }

    /// 移った先の値(失敗は errno)。子で読むので、プロセスの cwd は変わらない。
    fn asked(here: &Cwd) -> Result<Vec<u8>, i32> {
        assert!(matches!(here.place, Place::Folder(_)));
        here.path().map_err(|error| error.raw_os_error().unwrap())
    }

    #[test]
    fn getcwd_in_child_finds_the_real_path() {
        if !in_child("getcwd_in_child_finds_the_real_path") {
            return;
        }
        // 普通のフォルダ・深いフォルダ・リンクを通した先・根・根の直下・マウント点(`/dev`)。
        let dir = scratch("walk");
        let deep = dir.join(vec!["n"; 40].join("/"));
        std::fs::create_dir_all(&deep).unwrap();
        std::os::unix::fs::symlink(&deep, dir.join("link")).unwrap();
        for path in [&dir, &deep, &dir.join("link")]
            .into_iter()
            .map(std::path::PathBuf::as_path)
            .chain(["/", "/usr", "/dev"].map(std::path::Path::new))
        {
            let want = path.canonicalize().unwrap();
            let moved = held(&Cwd::startup(), &raw(path)).unwrap();
            assert_eq!(asked(&moved), Ok(raw(&want)), "{path:?}");
            assert_eq!(asked(&moved), real_at(path), "{path:?}");
        }
        // 861 行で別の物へ戻った後の値も、同じ手順で読む。
        let mut back = Cwd::startup();
        back.return_by_thread(&raw(&deep)).unwrap();
        assert!(!back.held_by_text());
        assert_eq!(asked(&back), Ok(raw(&deep)));
        // 失敗の番号は、本物の getcwd の物になる(消したフォルダ)。差し替えとは扱わない。
        let gone = dir.join("gone");
        std::fs::create_dir(&gone).unwrap();
        let moved = held(&Cwd::startup(), &raw(&gone)).unwrap();
        let before = std::env::current_dir().unwrap();
        std::env::set_current_dir(&gone).unwrap();
        std::fs::remove_dir(&gone).unwrap();
        let real = real_getcwd();
        std::env::set_current_dir(before).unwrap();
        assert!(real.is_err());
        if cfg!(target_os = "macos") {
            // 消したフォルダへ `fchdir` で入れるかは、Mac の実機で確かめていない。入れなければ差し替えの側になる。
            assert!(asked(&moved).is_err());
        } else {
            assert_eq!(asked(&moved), real);
            assert_eq!(moved.trouble(), None);
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn getcwd_in_child_has_the_same_length_limit() {
        // PATH_MAX(Linux 4096・Mac 1024)を超えるパス。同じ所で呼んだ本物の getcwd と同じ結果になる
        // (glibc と libSystem は値を返す。musl は失敗する)。
        if !in_child("getcwd_in_child_has_the_same_length_limit") {
            return;
        }
        let dir = scratch("long");
        let name = "x".repeat(200);
        let before = std::env::current_dir().unwrap();
        let mut want = raw(&dir);
        let mut here = held(&Cwd::startup(), &want).unwrap();
        std::env::set_current_dir(&dir).unwrap();
        for _ in 0..25 {
            here.mkdir(name.as_bytes(), 0o755).unwrap();
            here = held(&here, name.as_bytes()).unwrap();
            std::env::set_current_dir(&name).unwrap();
            want = [want.as_slice(), b"/", name.as_bytes()].concat();
        }
        let real = real_getcwd();
        std::env::set_current_dir(before).unwrap();
        let got = asked(&here);
        std::fs::remove_dir_all(dir).unwrap();
        assert_eq!(got, real);
        assert_eq!(here.trouble(), None);
        if cfg!(not(target_env = "musl")) {
            assert_eq!(got, Ok(want));
        }
        println!("CHILD-OK");
    }

    /// `dir` の下に、PATH_MAX を超える木(200 字 × 25 段)を作り、いちばん下をプロセスの cwd にする。値は、下のフォルダのパス。
    #[cfg(not(target_os = "macos"))]
    fn enter_long_tree(dir: &std::path::Path) -> Vec<u8> {
        let name = "x".repeat(200);
        std::env::set_current_dir(dir).unwrap();
        let mut want = raw(dir);
        for _ in 0..25 {
            std::fs::create_dir(&name).unwrap();
            std::env::set_current_dir(&name).unwrap();
            want = [want.as_slice(), b"/", name.as_bytes()].concat();
        }
        want
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn long_paths_are_built_from_the_parents_like_glibc() {
        if !in_child("long_paths_are_built_from_the_parents_like_glibc") {
            return;
        }
        let glibc = cfg!(not(target_env = "musl"));
        let number = |value: io::Result<Vec<u8>>| value.map_err(|e| e.raw_os_error().unwrap());
        let dir = scratch("parents");
        // 短いパス・根・マウント点でも、組み立てた値は本物と同じになる(製品は、長いときだけ組み立てる)。
        for path in [&*dir, "/".as_ref(), "/dev".as_ref(), "/proc".as_ref()] {
            let fd = rustix::fs::open(path, rustix::fs::OFlags::PATH, rustix::fs::Mode::empty());
            assert_eq!(number(walk_up(fd.unwrap().as_fd())), real_at(path));
        }
        let want = enter_long_tree(&dir);
        assert!(want.len() > PATH_MAX);
        let here = Cwd::startup().descend(b".", true).unwrap();
        assert!(matches!(here.place, Place::Held(_)));
        let same = |label: &str, want: Result<Vec<u8>, i32>| {
            assert_eq!(number(here.path()), want, "Held {label}");
            assert_eq!(number(Cwd::startup().path()), want, "Startup {label}");
            assert_eq!(number(getcwd()), want, "getcwd {label}");
            if glibc {
                assert_eq!(real_getcwd(), want, "glibc {label}");
            }
            assert_eq!(here.trouble(), None);
        };
        same("普通", Ok(want));
        // 親の mode: 読めない・検索できない(一覧は読めるが、stat も次の `..` もできない)・何もできない。cwd そのもの: 検索できない。
        for (place, mode, error) in [
            ("..", 0o311, Err(libc::EACCES)),
            ("..", 0o600, Err(libc::ENOENT)),
            ("..", 0, Err(libc::EACCES)),
            (".", 0o600, Err(libc::EACCES)),
        ] {
            // 権限を外した後は `..` を通れないことがあるので、fd で戻す。
            let flags = rustix::fs::OFlags::RDONLY;
            let fd = rustix::fs::open(place, flags, rustix::fs::Mode::empty()).unwrap();
            let bits = rustix::fs::Mode::from_bits_truncate(mode);
            rustix::fs::fchmod(&fd, bits).unwrap();
            same(&format!("{place} {mode:o}"), error);
            rustix::fs::fchmod(&fd, rustix::fs::Mode::from_bits_truncate(0o755)).unwrap();
        }
        // 消したフォルダは、長さより先に ENOENT になる。
        let name = "x".repeat(200);
        std::fs::remove_dir(format!("../{name}")).unwrap();
        same("消した", Err(libc::ENOENT));
        std::env::set_current_dir("/").unwrap();
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn getcwd_in_child_needs_the_same_permissions() {
        // 値も errno も、同じフォルダを cwd にした本物の getcwd と同じになる。Linux の kernel の getcwd は親の権限に
        // 依らない。Mac の getcwd は、親を読めないか検索できないと失敗する見込み(Apple の公開ソース)。
        if !in_child("getcwd_in_child_needs_the_same_permissions") {
            return;
        }
        let dir = scratch("modes");
        let parent = dir.join("p");
        let work = parent.join("work");
        std::fs::create_dir_all(work.join("sub")).unwrap();
        std::env::set_current_dir(&work).unwrap();
        set_mode(&work, 0o333);
        let mac = cfg!(target_os = "macos");
        // 親の mode: 普通・検索だけ(読めない)・読めるが検索できない・何もできない。
        for mode in [0o755, 0o311, 0o600, 0] {
            let moved = held(&Cwd::startup(), b".").unwrap();
            assert!(moved.held_by_text());
            set_mode(&parent, mode);
            let got = asked(&moved);
            let real = real_getcwd();
            set_mode(&parent, 0o755);
            assert_eq!(got, real, "{mode:o}");
            if mac && mode != 0o755 {
                assert_eq!(got, Err(libc::EACCES), "{mode:o}");
            } else {
                assert_eq!(got, Ok(raw(&work)), "{mode:o}");
            }
            assert_eq!(moved.trouble(), None);
        }
        // 読めないフォルダの中の、読めないフォルダ(Mac は親を読めないので失敗する)。
        set_mode(&work.join("sub"), 0o333);
        let sub = held(&Cwd::startup(), &raw(&work.join("sub"))).unwrap();
        assert!(sub.held_by_text());
        assert_eq!(asked(&sub), real_at(&work.join("sub")));
        assert_eq!(asked(&sub).is_ok(), !mac);
        set_mode(&work.join("sub"), 0o755);
        set_mode(&work, 0o755);
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn getcwd_in_child_leaves_nothing_behind() {
        if !in_child("getcwd_in_child_leaves_nothing_behind") {
            return;
        }
        let dir = scratch("clean");
        let here = held(&Cwd::startup(), &raw(&dir)).unwrap();
        let fds = || std::fs::read_dir("/dev/fd").unwrap().count();
        let (before, mask) = (fds(), current_mask());
        clear_all_pending();
        install_recorder(libc::SIGALRM).unwrap();
        // 1 ミリ秒ごとの信号を受けながら読む。
        let every = libc::timeval {
            tv_sec: 0,
            tv_usec: 1000,
        };
        let timer = |value| {
            let timer = libc::itimerval {
                it_interval: value,
                it_value: value,
            };
            // SAFETY: 有効な値を渡し、古い値は受け取らない。
            assert_eq!(
                unsafe { libc::setitimer(libc::ITIMER_REAL, &timer, std::ptr::null_mut()) },
                0
            );
        };
        timer(every);
        for _ in 0..200 {
            assert_eq!(asked(&here), Ok(raw(&dir)));
        }
        timer(libc::timeval {
            tv_sec: 0,
            tv_usec: 0,
        });
        // 親に届いた信号は、記録に残る。
        assert_eq!(pending(), 1 << libc::SIGALRM);
        assert_eq!((fds(), current_mask()), (before, mask));
        // SAFETY: 回収していない子が無いことを見るだけ。
        let left = unsafe { libc::waitpid(-1, std::ptr::null_mut(), libc::WNOHANG) };
        assert_eq!((left, errno_value()), (-1, libc::ECHILD));
        // 子を作れなければ、値が無いまま進まず、確かめられない物として覚える。
        let mut here = held(&Cwd::startup(), &raw(&dir)).unwrap();
        here.set_fault(CwdFault::Fork);
        assert!(here.path().is_err());
        assert_eq!(here.trouble(), Some(Trouble::Replaced(raw(&dir))));
        // スレッドが 1 つだけと確かめられないとき(テストの枠組みの本当の数・数えられない)も同じ。
        for count in [None, Some(None), Some(Some(0)), Some(Some(2))] {
            match count {
                Some(count) => test_threads::pretend(count),
                None => test_threads::restore(),
            }
            let here = held(&Cwd::startup(), &raw(&dir)).unwrap();
            assert!(count.is_some() || kernel_thread_count().is_some_and(|count| count > 1));
            assert!(here.path().is_err(), "{count:?}");
            assert_eq!(here.trouble(), Some(Trouble::Replaced(raw(&dir))));
        }
        test_threads::pretend(Some(1));
        // 固定している間も、子を作らずに断る(固定は外れない)。
        let here = held(&Cwd::startup(), &raw(&dir)).unwrap();
        let mut pinned = Cwd::startup();
        pinned.enter_thread(&raw(&dir)).unwrap();
        assert!(here.path().is_err() && here.trouble().is_some());
        assert_eq!(std::env::current_dir().unwrap(), dir);
        pinned.release().unwrap();
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn getcwd_in_child_grows_the_buffer_only_when_it_is_too_small() {
        if !in_child("getcwd_in_child_grows_the_buffer_only_when_it_is_too_small") {
            return;
        }
        let dir = scratch("grow");
        let ask = |sizes| {
            let here = held(&Cwd::startup(), &raw(&dir)).unwrap();
            let Place::Folder(folder) = &here.place else {
                panic!("Folder でない")
            };
            let got = here.getcwd_with(folder, sizes);
            (got.ok(), here.trouble())
        };
        let want = raw(&dir);
        let need = want.len() + 1;
        // 2 バイトから倍にしていく・ちょうど足りる上限・始めから足りる。
        for sizes in [(2, 1 << 20), (2, need), (need, need)] {
            assert_eq!(ask(sizes), (Some(want.clone()), None), "{sizes:?}");
        }
        // 上限でも足りなければ、値を作らずに止まる側になる。
        for sizes in [(2, need - 1), (need - 1, need - 1)] {
            let lost = Some(Trouble::Replaced(want.clone()));
            assert_eq!(ask(sizes), (None, lost), "{sizes:?}");
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn broken_answer_of_the_child_is_an_error() {
        let whole = |kind: u8, number: u64, path: &[u8]| {
            [&[kind][..], &number.to_ne_bytes(), path].concat()
        };
        let path = whole(CHILD_PATH, 4, b"/a/b");
        assert_eq!(parse_answer(&path).unwrap(), Some(Ok(b"/a/b".to_vec())));
        let failed = whole(CHILD_FAILED, libc::EACCES as u64, b"");
        assert_eq!(parse_answer(&failed).unwrap(), Some(Err(libc::EACCES)));
        assert_eq!(parse_answer(&whole(CHILD_LOST, 0, b"")).unwrap(), None);
        // 空・種類だけ・数の途中・長さより短い。
        for answer in [&path, &failed] {
            for length in 0..answer.len() {
                assert!(
                    parse_answer(answer.get(..length).unwrap()).is_err(),
                    "{length}"
                );
            }
        }
        // 長さより長い・空のパス・知らない種類・番号に入らない数。
        for answer in [
            whole(CHILD_PATH, 3, b"/a/b"),
            whole(CHILD_PATH, 0, b""),
            whole(CHILD_FAILED, 2, b"x"),
            whole(CHILD_FAILED, u64::MAX, b""),
            whole(CHILD_LOST, 1, b""),
            whole(9, 0, b""),
        ] {
            assert!(parse_answer(&answer).is_err(), "{answer:?}");
        }
    }

    #[test]
    fn child_killed_half_way_is_collected_and_leaves_a_broken_answer() {
        if !in_child("child_killed_half_way_is_collected_and_leaves_a_broken_answer") {
            return;
        }
        let whole = [&[CHILD_PATH][..], &4u64.to_ne_bytes(), b"/a/b"].concat();
        let start = whole.as_ptr();
        for length in [0, 1, 5, 9, 12] {
            let answer = run_child(|out| {
                // SAFETY: 子の中で、残っている領域の始めの `length` バイトを書き、自分を止める。
                unsafe {
                    write_in_child(out, start, length);
                    libc::kill(libc::getpid(), libc::SIGKILL);
                }
            })
            .unwrap();
            assert_eq!(answer.len(), length);
            assert!(parse_answer(&answer).is_err(), "{length}");
            // SAFETY: 回収していない子が無いことを見るだけ。
            let left = unsafe { libc::waitpid(-1, std::ptr::null_mut(), libc::WNOHANG) };
            assert_eq!((left, errno_value()), (-1, libc::ECHILD));
        }
        println!("CHILD-OK");
    }

    #[test]
    fn folder_held_by_fd_stops_when_the_child_cannot_enter() {
        // 開いて持った後に、検索の権限を外された。getcwd の子も道具の子も入れないので、覚えて断る。
        if !in_child("folder_held_by_fd_stops_when_the_child_cannot_enter") {
            return;
        }
        let dir = scratch("closed-later");
        let place = dir.join("place");
        std::fs::create_dir(&place).unwrap();
        for back in [false, true] {
            for action in ["getcwd", "spawn"] {
                let label = format!("{action} back={back}");
                let mut here = Cwd::startup();
                if back {
                    here.return_by_thread(&raw(&place)).unwrap();
                } else {
                    here = held(&here, &raw(&place)).unwrap();
                }
                assert!(!here.held_by_text(), "{label}");
                set_mode(&place, 0o600);
                let done = if action == "getcwd" {
                    here.path()
                } else {
                    run_pwd(&here)
                };
                set_mode(&place, 0o755);
                assert!(done.is_err(), "{label}");
                let want = Some(Trouble::Replaced(raw(&place)));
                assert_eq!(here.trouble(), want, "{label}");
            }
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    fn run_pwd(directory: &Cwd) -> io::Result<Vec<u8>> {
        let child = spawn(&Spawn {
            path: b"/bin/pwd",
            argv: &[b"pwd".to_vec(), b"-P".to_vec()],
            env: &[],
            stdout: ChildOut::Pipe,
            stderr: ChildErr::DevNull,
            stdin: None,
            directory: Some(directory),
        })?;
        let mut text = Vec::new();
        io::Read::read_to_end(&mut std::fs::File::from(child.stdout.unwrap()), &mut text)?;
        wait_once(child.pid)?;
        Ok(text.strip_suffix(b"\n").unwrap_or(&text).to_vec())
    }

    type Operation = fn(&mut Cwd) -> bool;

    /// 相対の名前を使う全部の操作(成功したか)。
    const OPERATIONS: [(&str, Operation); 12] = [
        ("stat", |here| here.stat(b"f", true).is_ok()),
        ("lstat", |here| here.stat(b"f", false).is_ok()),
        ("access", |here| here.access(b"f", Access::Read)),
        ("mkdir", |here| here.mkdir(b"made", 0o755).is_ok()),
        ("chmod", |here| here.chmod(b"f", 0o600).is_ok()),
        ("open_log", |here| here.open_log(b"log", true).is_ok()),
        ("open_read", |here| here.open_read(b"f").is_ok()),
        ("descend", |here| held(here, b"sub").is_ok()),
        ("path", |here| here.path().is_ok()),
        ("spawn", |here| run_pwd(here).is_ok()),
        ("late spawn", |here| {
            here.set_fault(CwdFault::Late);
            run_pwd(here).is_ok()
        }),
        // 後片付けが、消し終わるまで居るとき。
        ("enter", |here| {
            here.enter_thread(b".").is_ok() && here.release().is_ok()
        }),
    ];

    #[test]
    fn folder_held_by_text_is_checked_by_number_on_every_use() {
        // 読めないフォルダ(`descend`)と、読めない別の物へ戻った後(861 行)。使う前に、字は同じで別のフォルダに
        // 差し替えると、どの操作も失敗し、差し替え先には何も起きず、差し替えを覚えて残す。
        if !in_child("folder_held_by_text_is_checked_by_number_on_every_use") {
            return;
        }
        let dir = scratch("swap");
        let before = std::env::current_dir().unwrap();
        let closed = dir.join("top/closed");
        let fill = |mode| {
            std::fs::create_dir_all(closed.join("sub")).unwrap();
            std::fs::write(closed.join("f"), b"x").unwrap();
            set_mode(&closed.join("f"), 0o640);
            set_mode(&closed, mode);
        };
        for back in [false, true] {
            for swapped in [false, true] {
                for (name, operate) in OPERATIONS {
                    let label = format!("{name} back={back} swapped={swapped}");
                    fill(0o333);
                    let startup = Cwd::startup();
                    let mut here = if back {
                        let mut here = Cwd::startup();
                        here.return_by_thread(&raw(&closed)).unwrap();
                        here
                    } else {
                        held(&startup, &raw(&closed)).unwrap()
                    };
                    assert!(here.held_by_text(), "{label}");
                    if swapped {
                        std::fs::rename(dir.join("top"), dir.join("old")).unwrap();
                        fill(0o755);
                    }
                    assert_eq!(operate(&mut here), !swapped, "{label}");
                    assert!(!thread_cwd::moved(), "{label}");
                    assert_eq!(std::env::current_dir().unwrap(), before, "{label}");
                    if swapped {
                        let want = Some(Trouble::Replaced(raw(&closed)));
                        assert_eq!(here.trouble(), want, "{label}");
                        // 元の値からも見える。
                        assert!(back || startup.trouble() == want, "{label}");
                        assert_eq!(std::fs::read_dir(&closed).unwrap().count(), 2, "{label}");
                        assert_eq!(
                            Cwd::startup()
                                .stat(&raw(&closed.join("f")), true)
                                .unwrap()
                                .mode,
                            0o640
                        );
                        // 絶対のパスには、これまでどおり触れる。
                        assert!(here.stat(&raw(&closed.join("f")), true).is_ok());
                        std::fs::remove_dir_all(dir.join("top")).unwrap();
                        std::fs::rename(dir.join("old"), dir.join("top")).unwrap();
                    } else {
                        assert_eq!(here.trouble(), None, "{label}");
                    }
                    set_mode(&closed, 0o755);
                    std::fs::remove_dir_all(dir.join("top")).unwrap();
                }
            }
        }
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn folder_held_by_text_never_breaks_a_pin() {
        if !in_child("folder_held_by_text_never_breaks_a_pin") {
            return;
        }
        let dir = scratch("nested");
        let closed = dir.join("closed");
        std::fs::create_dir(&closed).unwrap();
        set_mode(&closed, 0o333);
        let before = std::env::current_dir().unwrap();
        // 固定している間は断る(固定は外れない)。
        let here = held(&Cwd::startup(), &raw(&closed)).unwrap();
        let mut pinned = Cwd::startup();
        pinned.enter_thread(&raw(&dir)).unwrap();
        assert!(here.mkdir(b"made", 0o755).is_err());
        assert!(here.trouble().is_some());
        assert_eq!(std::env::current_dir().unwrap(), dir);
        pinned.release().unwrap();
        assert_eq!(std::env::current_dir().unwrap(), before);
        // 外せなければ、覚えて、以後は相対の名前にも子にも触れない。
        let mut here = held(&Cwd::startup(), &raw(&closed)).unwrap();
        here.set_fault(CwdFault::Stuck);
        assert!(here.stat(b".", true).is_err());
        assert_eq!(here.trouble(), Some(Trouble::Stuck));
        assert!(here.is_stuck() && !here.can_touch(b"x") && run_pwd(&here).is_err());
        // 固定する関数が無ければ、確かめられないので断る。
        let mut here = Cwd::startup();
        here.set_fault(CwdFault::Missing);
        assert!(held(&here, &raw(&closed)).is_err());
        assert!(matches!(here.trouble(), Some(Trouble::Replaced(_))));
        set_mode(&closed, 0o755);
        std::fs::remove_dir_all(dir).unwrap();
        println!("CHILD-OK");
    }

    #[test]
    fn folder_held_by_text_reaches_the_path_limit() {
        // 確かめのための字を足さないので、OS の上限ちょうどのパスでも、旧版の `cd` と同じく使える。
        if !in_child("folder_held_by_text_reaches_the_path_limit") {
            return;
        }
        let dir = scratch("limit");
        let limit = libc::PATH_MAX as usize - 1;
        let mut place = raw(&dir);
        while limit - place.len() > 255 {
            place = [place.as_slice(), b"/", &[b'x'; 200]].concat();
        }
        let last = vec![b'y'; limit - place.len() - 1];
        place = [place.as_slice(), b"/", &last].concat();
        assert_eq!(place.len(), limit);
        let path: &std::path::Path = std::path::Path::new(std::str::from_utf8(&place).unwrap());
        std::fs::create_dir_all(path).unwrap();
        set_mode(path, 0o333);
        let mut here = held(&Cwd::startup(), &place).unwrap();
        assert!(here.held_by_text());
        assert_eq!(here.path().unwrap(), place);
        assert_eq!(run_pwd(&here).unwrap(), place);
        // 読めないフォルダが続いて、つないだ字が上限を超えても使える。
        for _ in 0..3 {
            here.mkdir(&[b'z'; 200], 0o333).unwrap();
            here = held(&here, &[b'z'; 200]).unwrap();
            assert!(here.held_by_text());
        }
        let mut back = Cwd::startup();
        back.return_by_thread(&place).unwrap();
        assert!(back.held_by_text() && back.stat(&[b'z'; 200], true).is_ok());
        // 片付け。
        let mut open = held(&Cwd::startup(), &place).unwrap();
        set_mode(path, 0o755);
        for _ in 0..3 {
            open.chmod(&[b'z'; 200], 0o755).unwrap();
            open = held(&open, &[b'z'; 200]).unwrap();
        }
        std::fs::remove_dir_all(dir).unwrap();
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
