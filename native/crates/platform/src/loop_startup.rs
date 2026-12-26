//! R4L専用。`loop-startup.py`が使うOSの操作のうち、R4G・S2E・S2Lのplatformに無いもの。
//!
//! - `flock`(`LOCK_EX|LOCK_NB`と`LOCK_UN`)。旧Pythonの`fcntl.flock`と同じく`EINTR`は(印を確かめて)呼び直し、
//!   `EWOULDBLOCK`(`EAGAIN`)を、ほかの失敗と区別して返す。
//! - 排他の新規作成(`O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW`。旧Pythonが足す`O_CLOEXEC`も付ける)。
//!   R4Gの`open_at`は権限を`0o777`に固定するので、`0o600`を渡せるこの関数を別に置く。
//! - `open`・`openat`(`O_EXCL`)・`fsync`・`flock`の`EINTR`の呼び直し。旧Pythonは呼び直す前に`PyErr_CheckSignals`を呼ぶので、
//!   呼び直しの間に割り込みの印(`interrupted`)を確かめ、真なら`CheckedError::Interrupted`で止める。
//! - 検査用の名前付きパイプ(FIFO)の作成(`make_fifo`)。
//! - 本体のスレッドへ`SIGINT`を届けるための、スレッドごとの`SIGINT`の止めと、受け継いだマスクへの戻し(`block_interrupt_in_this_thread`・`restore_signal_mask_in_this_thread`)。
//! - 起動前に受け継いだ`SIGPIPE`の扱いの控え(`record_startup_sigpipe`と`startup_sigpipe`)。
//! - `EINTR`をそのまま返す`close`(`close_keeping_eintr`)。
//! - 検査専用の、系呼出しの回数をずらす`shift_call_counts`。
//! - 信号の処理(`signal`: 起動時の`SIGXFSZ`の無視と`SIGINT`の処理・届いた`SIGINT`の印を消しながら受け取る・終了の処理で既定へ戻す・`SIGINT`で終わる)。
//!
//! 信号の処理(`signal`モジュール)もR4L専用に持つ。S2Lの`loop_state::signal`は、`SIGINT`の印を一度立てたら消せず、旧Pythonの
//! 「`KeyboardInterrupt`にした時点で印を消し、次の`SIGINT`もまた処理する」を再現できないため。S2Lのファイルは変えない。
//! `unsafe`は、`libc`を直接呼ぶ`make_fifo`・`record_startup_sigpipe`・`block_interrupt_in_this_thread`・`restore_signal_mask_in_this_thread`・`interrupt_is_blocked_in_this_thread`・`close_keeping_eintr`・`shift_call_counts`・`signal`モジュールの`libc`の呼出しと、テストのモジュールの`libc::signal`(子のテスト実行物の中だけで`SIGPIPE`の扱いを決める。`the_startup_record_follows_the_inherited_sigpipe_disposition`)だけにある(理由は各関数・各テストのコメント)。
//! 起動前に呼ばせる登録そのものは、このファイルに置かない。R4L専用の検査入口
//! (`examples/loop_startup_contract.rs`)だけが持つ(製品の実行ファイルは、R4Lの登録を持たない)。
use rustix::fd::{BorrowedFd, OwnedFd};
use rustix::fs::{self as rfs, FlockOperation, Mode, OFlags};
use rustix::io::Errno;
use std::ffi::CStr;

/// 検査専用。straceの回数(スレッドごと)をずらすために、何も変えない系呼出し(小さい領域の`mmap`と`munmap`・`SIGINT`の扱いの読み取り)を`count`回ずつ行う。
/// 記憶域の箱(`malloc`)の状態を変えないように、直接呼ぶ。
#[allow(unsafe_code)]
pub fn shift_call_counts(count: usize) {
    for _ in 0..count {
        // SAFETY: 新しい無名の領域を作り、使わずに、同じ大きさで返すだけ。
        unsafe {
            let area = libc::mmap(
                std::ptr::null_mut(),
                4096,
                libc::PROT_NONE,
                libc::MAP_PRIVATE | libc::MAP_ANON,
                -1,
                0,
            );
            if area != libc::MAP_FAILED {
                libc::munmap(area, 4096);
            }
        }
        let _ = signal::current();
    }
}

/// `flock(fd, LOCK_EX | LOCK_NB)`の結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LockOutcome {
    /// ロックを取れた(取った側が外す)。
    Acquired,
    /// 別の持ち主がいる(`EWOULDBLOCK`)。旧Pythonの`BlockingIOError`。
    Contended,
}

/// 呼び直しの間に割り込みの印を確かめる呼出しの失敗。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CheckedError {
    /// OSの失敗。
    Os(Errno),
    /// `EINTR`の後、呼び直す前の確かめが止めた(旧Pythonの`PyErr_CheckSignals`が`KeyboardInterrupt`を投げた)。
    Interrupted,
}

impl From<Errno> for CheckedError {
    fn from(errno: Errno) -> Self {
        Self::Os(errno)
    }
}

/// `EINTR`で呼び直す前に`interrupted`を呼び、真なら`Interrupted`で止める(`!(async_err = PyErr_CheckSignals())`)。
/// 旧Python 3.10.11の`os.open`・`os.fsync`・`fcntl.flock`・`os.fstat`・`os.read`・`os.write`は、この形で呼び直す
/// (`stat`・`readlink`・`close`は呼び直さない)。R4Gの`fs`の関数は印を確かめずに呼び直すものがあるので、R4Lはここの関数を使う。
fn retry<T>(
    interrupted: &mut dyn FnMut() -> bool,
    mut call: impl FnMut() -> Result<T, Errno>,
) -> Result<T, CheckedError> {
    loop {
        match call() {
            Err(Errno::INTR) => {
                if interrupted() {
                    return Err(CheckedError::Interrupted);
                }
            }
            other => return other.map_err(CheckedError::Os),
        }
    }
}

/// `fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)`。`EINTR`は印を確かめてから呼び直す。
pub fn try_lock_exclusive(
    fd: BorrowedFd<'_>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<LockOutcome, CheckedError> {
    match retry(interrupted, || {
        rfs::flock(fd, FlockOperation::NonBlockingLockExclusive)
    }) {
        Ok(()) => Ok(LockOutcome::Acquired),
        // Linuxでは`EWOULDBLOCK`と`EAGAIN`は同じ値。Macは`EAGAIN`だけを返す。
        Err(CheckedError::Os(error)) if error == Errno::WOULDBLOCK || error == Errno::AGAIN => {
            Ok(LockOutcome::Contended)
        }
        Err(error) => Err(error),
    }
}

/// `fcntl.flock(fd, fcntl.LOCK_UN)`。`EINTR`は印を確かめてから呼び直す。
pub fn unlock(
    fd: BorrowedFd<'_>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<(), CheckedError> {
    retry(interrupted, || rfs::flock(fd, FlockOperation::Unlock))
}

/// `os.open(name, flags, 0o777, dir_fd=dir)`。旧Pythonが足す`O_CLOEXEC`も付ける。`EINTR`は印を確かめてから呼び直す。
pub fn open_at(
    dir: Option<BorrowedFd<'_>>,
    name: &CStr,
    flags: OFlags,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<OwnedFd, CheckedError> {
    let base = dir.unwrap_or(rfs::CWD);
    retry(interrupted, || {
        rfs::openat(
            base,
            name,
            flags | OFlags::CLOEXEC,
            Mode::from_raw_mode(0o777),
        )
    })
}

/// `os.open(name, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, mode, dir_fd=dir)`。
/// `O_CLOEXEC`を足す。`mode`にはumaskが効く。`EINTR`は印を確かめてから呼び直す。
/// R4Gの`open_at`は権限を`0o777`に固定するので、`mode`を渡せるこの関数を別に置く。
pub fn create_exclusive_at(
    dir: BorrowedFd<'_>,
    name: &CStr,
    mode: u32,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<OwnedFd, CheckedError> {
    retry(interrupted, || {
        rfs::openat(
            dir,
            name,
            OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW | OFlags::CLOEXEC,
            Mode::from_raw_mode(mode as rfs::RawMode),
        )
    })
}

/// `os.fsync(fd)`(`fsync(2)`。Macでも`F_FULLFSYNC`にしない)。`EINTR`は印を確かめてから呼び直す。
pub fn fsync(
    fd: BorrowedFd<'_>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<(), CheckedError> {
    retry(interrupted, || rfs::fsync(fd))
}

/// 起動前に控えた`SIGPIPE`の扱い。0は未取得、1は既定、2は無視、3は関数。
static STARTUP_SIGPIPE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

/// `main`より前に、受け継いだ`SIGPIPE`の扱いを`sigaction`で読んで控える。
/// Rustの標準ライブラリは`main`の前に`SIGPIPE`を無視へ変えるので、受け継いだ値はこの時点でしか読めない。
/// 確保・ロック・Rustの入出力を使わない(標準ライブラリの初期化より前に走るため)。
/// 呼ばせる登録は、R4L専用の検査入口だけが持つ。ほかから呼ぶと、変えた後の値(無視)を控えてしまう。
#[allow(unsafe_code)]
pub extern "C" fn record_startup_sigpipe() {
    // SAFETY: sigactionはすべて0で有効な初期値。第2引数がnullなら設定は変えない。
    let mut action: libc::sigaction = unsafe { std::mem::zeroed() };
    // SAFETY: `action`は書き込み可能な有効な領域。
    if unsafe { libc::sigaction(libc::SIGPIPE, std::ptr::null(), &mut action) } != 0 {
        return;
    }
    let code = if action.sa_sigaction == libc::SIG_DFL {
        1
    } else if action.sa_sigaction == libc::SIG_IGN {
        2
    } else {
        3
    };
    STARTUP_SIGPIPE.store(code, std::sync::atomic::Ordering::Relaxed);
}

/// 起動前に控えた、受け継いだ`SIGPIPE`の扱い。控えていなければ`None`(登録の無い実行ファイル)。
pub fn startup_sigpipe() -> Option<crate::environment_guard::Disposition> {
    use crate::environment_guard::Disposition;
    match STARTUP_SIGPIPE.load(std::sync::atomic::Ordering::Relaxed) {
        1 => Some(Disposition::Default),
        2 => Some(Disposition::Ignore),
        3 => Some(Disposition::Handler),
        _ => None,
    }
}

/// スレッドの信号のマスク(止めている信号の集まり)の控え。
#[derive(Clone, Copy)]
pub struct SignalMask(libc::sigset_t);

/// このスレッドで`SIGINT`を止め、止める前のマスクを返す。本体を別スレッドで動かすときに使う。
/// CPython は単一スレッドで、`SIGINT`は本体の待つ系呼出し(パイプへの`write`など)を`EINTR`で戻す。
/// 本体を別スレッドで動かすと、プロセスへ送られた信号が、`join`で待つ主スレッドへ届くことがある。
/// 主スレッドで止め、本体のスレッドを控えたマスクへ戻すと、信号が本体のスレッドへ届く。
/// 失敗したら`None`(マスクは変わっていないので、戻す必要も無い)。
#[allow(unsafe_code)]
pub fn block_interrupt_in_this_thread() -> Option<SignalMask> {
    // SAFETY: 空にした集合に`SIGINT`だけを足し、このスレッドのマスクだけを変える。旧マスクは自分の変数へ受け取る。
    unsafe {
        let mut set: libc::sigset_t = std::mem::zeroed();
        let mut before: libc::sigset_t = std::mem::zeroed();
        libc::sigemptyset(&mut set);
        libc::sigaddset(&mut set, libc::SIGINT);
        (libc::pthread_sigmask(libc::SIG_BLOCK, &set, &mut before) == 0)
            .then_some(SignalMask(before))
    }
}

/// このスレッドのマスクを、控えた形へ戻す。戻した所で、止めている間に届いた信号が届く。
#[allow(unsafe_code)]
pub fn restore_signal_mask_in_this_thread(mask: &SignalMask) {
    // SAFETY: `mask`は`pthread_sigmask`が書いた有効な集合。このスレッドのマスクだけを変える。
    unsafe {
        libc::pthread_sigmask(libc::SIG_SETMASK, &mask.0, std::ptr::null_mut());
    }
}

/// このスレッドが`SIGINT`を止めているか(検査用)。
#[allow(unsafe_code)]
pub fn interrupt_is_blocked_in_this_thread() -> bool {
    // SAFETY: 現在のマスクを書き込み可能な集合へ読むだけ。
    unsafe {
        let mut current: libc::sigset_t = std::mem::zeroed();
        libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut current);
        libc::sigismember(&current, libc::SIGINT) == 1
    }
}

/// `os.close(fd)`。`EINTR`を成功に直さず、そのまま返す(旧版はglibcのCPythonで、`close`の`EINTR`は`OSError`になる)。
/// Rustの標準ライブラリとRustixの`close`は使わない(R4Gの`fs::close`は`libc::close`で、muslでは`EINTR`を0にする)。
/// Linuxは`close`のシステムコールを直接呼び、Macは`libc::close`(Macのlibcは`EINTR`を直さない)。
/// どちらも、`EINTR`でもfdは閉じられた扱い(Linux)なので、所有者から取り出した番号を1回だけ閉じる。
#[allow(unsafe_code)]
pub fn close_keeping_eintr(fd: OwnedFd) -> Result<(), Errno> {
    use std::os::fd::IntoRawFd;
    let raw = fd.into_raw_fd();
    // SAFETY: `OwnedFd`から取り出した、このプロセスだけが持つ番号を1回だけ閉じる。
    #[cfg(target_os = "linux")]
    let status = unsafe { libc::syscall(libc::SYS_close, libc::c_long::from(raw)) };
    // SAFETY: 同上。
    #[cfg(not(target_os = "linux"))]
    let status = unsafe { libc::close(raw) } as libc::c_long;
    if status == 0 {
        Ok(())
    } else {
        Err(Errno::from_raw_os_error(
            std::io::Error::last_os_error()
                .raw_os_error()
                .unwrap_or(libc::EIO),
        ))
    }
}

/// R4L専用の信号の処理。CPythonと同じ流れを、S2Lの部品を使わずに持つ。
pub mod signal {
    use std::sync::atomic::{AtomicBool, Ordering};

    /// 届いて、まだ`KeyboardInterrupt`にしていない`SIGINT`の印(旧Pythonの`is_tripped`)。
    static PENDING: AtomicBool = AtomicBool::new(false);

    /// `SIGINT`を自分の処理へ替えたか(`restore_default`が戻す)。
    static INSTALLED: AtomicBool = AtomicBool::new(false);

    /// 起動時の`SIGINT`の扱い。
    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub enum Interrupt {
        /// 既定だったので、印を立てる処理へ替えた。
        Handled,
        /// 無視を受け継いだので、無視のままにした(届いても印は立たない)。
        Ignored,
        /// 既定でも無視でもない。触らない。
        Other,
    }

    // 信号の処理の中では、原子的な印を立てるだけにする(確保・ロックをしない)。
    extern "C" fn on_interrupt(_signal: libc::c_int) {
        PENDING.store(true, Ordering::SeqCst);
    }

    /// 今の`SIGINT`の扱い(変えずに読む)。
    #[allow(unsafe_code)]
    pub(super) fn current() -> Option<libc::sighandler_t> {
        // SAFETY: `sigaction`は全部0が有効な初期値。第2引数がnullなら設定は変えず、古い設定だけを読む。
        unsafe {
            let mut old: libc::sigaction = std::mem::zeroed();
            if libc::sigaction(libc::SIGINT, std::ptr::null(), &mut old) != 0 {
                return None;
            }
            Some(old.sa_sigaction)
        }
    }

    /// CPythonの起動と同じ順で、`SIGXFSZ`を無視にし、`SIGINT`の扱いを決める(一度だけ呼ぶ)。
    /// 既定の`SIGINT`だけを自分の処理へ替える(`SA_RESTART`を外し、待つ系呼出しが`EINTR`で戻る)。無視を受け継いだら、無視のまま。
    #[allow(unsafe_code)]
    pub fn startup() -> Interrupt {
        // SAFETY: 定数の信号番号と`SIG_IGN`・自分の`extern "C"`の処理。戻り値は使わない。
        unsafe {
            libc::signal(libc::SIGXFSZ, libc::SIG_IGN);
        }
        match current() {
            Some(libc::SIG_DFL) => {
                // SAFETY: 全部0の`sigaction`に、自分の`extern "C"`の処理と空の信号の集まりを入れる。`sa_flags`を0にして`SA_RESTART`を付けず、
                // 待つ系呼出しが`EINTR`で戻る(CPythonの`sa_flags`と同じ)。
                unsafe {
                    let mut action: libc::sigaction = std::mem::zeroed();
                    action.sa_sigaction =
                        on_interrupt as extern "C" fn(libc::c_int) as libc::sighandler_t;
                    libc::sigemptyset(&mut action.sa_mask);
                    action.sa_flags = 0;
                    libc::sigaction(libc::SIGINT, &action, std::ptr::null_mut());
                }
                INSTALLED.store(true, Ordering::SeqCst);
                Interrupt::Handled
            }
            Some(libc::SIG_IGN) => Interrupt::Ignored,
            _ => Interrupt::Other,
        }
    }

    /// 届いた`SIGINT`の印があれば、消して真を返す(旧Pythonの`PyErr_CheckSignals`が`KeyboardInterrupt`にした時点で印を消す)。
    /// 次の`SIGINT`は、また印を立て、また処理される。
    pub fn take_pending() -> bool {
        PENDING.swap(false, Ordering::SeqCst)
    }

    /// 旧Pythonの`_PySignal_Fini`。自分の処理へ替えていた`SIGINT`だけを既定へ戻す(無視を受け継いだものは、無視のまま)。
    /// この後に届いた`SIGINT`は印を立てず、すぐ信号で終わる。立ったまま残っていた印は、もう誰も見ない。
    #[allow(unsafe_code)]
    pub fn restore_default() {
        if INSTALLED.swap(false, Ordering::SeqCst) {
            // SAFETY: 定数の信号番号と`SIG_DFL`。戻り値は使わない。
            unsafe {
                libc::signal(libc::SIGINT, libc::SIG_DFL);
            }
        }
    }

    /// 捕まえない`KeyboardInterrupt`の後のCPythonの終わり方(`exit_sigint`)。`SIGINT`を既定へ戻して自分へ送る。止まらなければ130。
    #[allow(unsafe_code)]
    pub fn exit_by_interrupt() -> u8 {
        // SAFETY: 定数の信号番号。自分のプロセスへだけ送る。
        unsafe {
            if libc::signal(libc::SIGINT, libc::SIG_DFL) != libc::SIG_ERR {
                libc::kill(libc::getpid(), libc::SIGINT);
            }
        }
        130
    }
}

/// 名前付きパイプ(FIFO)を作る(検査専用。`lstat` と `open` の間に、ファイルを FIFO へ差し替える準備に使う)。
/// `rustix` の `mknodat` は Mac に無いので、両方の OS にある `mkfifo` を呼ぶ。
#[allow(unsafe_code)]
pub fn make_fifo(path: &CStr, mode: u32) -> Result<(), Errno> {
    // SAFETY: `path` は NUL で終わる有効な文字列で、呼出しの間だけ使う。`mkfifo` はそれを読むだけで、保持しない。
    let status = unsafe { libc::mkfifo(path.as_ptr(), mode as libc::mode_t) };
    if status == 0 {
        Ok(())
    } else {
        Err(Errno::from_raw_os_error(
            std::io::Error::last_os_error()
                .raw_os_error()
                .unwrap_or(libc::EIO),
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::AsFd;

    fn never() -> impl FnMut() -> bool {
        || false
    }

    fn scratch(tag: &str) -> std::path::PathBuf {
        let path = std::env::temp_dir().join(format!("r4l-platform-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir(&path).unwrap();
        path
    }

    #[test]
    fn a_lock_held_on_another_descriptor_is_contended_and_can_be_released() {
        let dir = scratch("lock");
        let file = dir.join("lock");
        std::fs::write(&file, b"").unwrap();
        let first = std::fs::File::open(&file).unwrap();
        let second = std::fs::File::open(&file).unwrap();
        assert_eq!(
            try_lock_exclusive(first.as_fd(), &mut never()),
            Ok(LockOutcome::Acquired)
        );
        // 別の記述子(別の open)で持ったロックには、同じプロセスからでも取れない。
        assert_eq!(
            try_lock_exclusive(second.as_fd(), &mut never()),
            Ok(LockOutcome::Contended)
        );
        assert_eq!(unlock(first.as_fd(), &mut never()), Ok(()));
        assert_eq!(
            try_lock_exclusive(second.as_fd(), &mut never()),
            Ok(LockOutcome::Acquired)
        );
        assert_eq!(unlock(second.as_fd(), &mut never()), Ok(()));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn exclusive_creation_refuses_an_existing_name_and_applies_the_requested_mode() {
        use std::os::unix::fs::PermissionsExt;
        let dir = scratch("create");
        let handle = std::fs::File::open(&dir).unwrap();
        let created = create_exclusive_at(handle.as_fd(), c"made", 0o600, &mut never()).unwrap();
        assert_eq!(fsync(created.as_fd(), &mut never()), Ok(()));
        let mode = std::fs::metadata(dir.join("made"))
            .unwrap()
            .permissions()
            .mode();
        // umaskは権限を減らすだけなので、0o600を超えない(実行・グループ・その他・特殊の欄は0)。
        assert_eq!(mode & 0o7177, 0);
        assert!(mode & 0o600 != 0);
        assert_eq!(
            create_exclusive_at(handle.as_fd(), c"made", 0o600, &mut never()).unwrap_err(),
            CheckedError::Os(Errno::EXIST)
        );
        std::os::unix::fs::symlink("made", dir.join("link")).unwrap();
        // `O_NOFOLLOW`と`O_EXCL`の組は、既存のリンクにも`EEXIST`を返す。
        assert_eq!(
            create_exclusive_at(handle.as_fd(), c"link", 0o600, &mut never()).unwrap_err(),
            CheckedError::Os(Errno::EXIST)
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_fifo_can_be_made_and_is_not_overwritten() {
        use std::os::unix::fs::FileTypeExt;
        let dir = scratch("fifo");
        let path = std::ffi::CString::new(dir.join("p").as_os_str().as_encoded_bytes()).unwrap();
        make_fifo(&path, 0o600).unwrap();
        assert!(
            std::fs::symlink_metadata(dir.join("p"))
                .unwrap()
                .file_type()
                .is_fifo()
        );
        assert_eq!(make_fifo(&path, 0o600), Err(Errno::EXIST));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn an_interrupted_call_checks_the_flag_before_calling_again() {
        // 印が無ければ呼び直す。印があれば、呼び直さずに止める(旧Pythonは`EINTR`の後に`PyErr_CheckSignals`を呼ぶ)。
        let mut calls = 0;
        let mut checks = 0;
        let result = retry(
            &mut || {
                checks += 1;
                false
            },
            || {
                calls += 1;
                if calls < 3 { Err(Errno::INTR) } else { Ok(7) }
            },
        );
        assert_eq!(result, Ok(7));
        assert_eq!((calls, checks), (3, 2));
        let mut calls = 0;
        let result: Result<(), CheckedError> = retry(&mut || true, || {
            calls += 1;
            Err(Errno::INTR)
        });
        assert_eq!(result, Err(CheckedError::Interrupted));
        assert_eq!(calls, 1);
        // `EINTR`以外の失敗は、印を確かめずに返す。
        let result: Result<(), CheckedError> =
            retry(&mut || panic!("確かめない"), || Err(Errno::IO));
        assert_eq!(result, Err(CheckedError::Os(Errno::IO)));
    }

    const CHILD: &str = "R4L_PLATFORM_SIGPIPE_CHILD";

    /// 子のテスト実行物の中で呼ぶ(`CHILD`が自分の名前のときだけ中身を流す)。外では子を起動して結果を見る。
    fn in_child(name: &str) -> bool {
        if std::env::var(CHILD).as_deref() == Ok(name) {
            return true;
        }
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .env(CHILD, name)
            .args([
                format!("loop_startup::tests::{name}").as_str(),
                "--exact",
                "--nocapture",
                "--test-threads=1",
            ])
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && stdout.contains("CHILD-OK"),
            "子の失敗: {:?}\n{stdout}\n{}",
            output.status,
            String::from_utf8_lossy(&output.stderr)
        );
        false
    }

    #[test]
    fn the_startup_record_follows_the_inherited_sigpipe_disposition() {
        use crate::environment_guard::Disposition;
        if !in_child("the_startup_record_follows_the_inherited_sigpipe_disposition") {
            return;
        }
        assert_eq!(startup_sigpipe(), None);
        // SAFETY: この子のテスト実行物の中だけの設定。
        unsafe {
            libc::signal(libc::SIGPIPE, libc::SIG_DFL);
        }
        record_startup_sigpipe();
        assert_eq!(startup_sigpipe(), Some(Disposition::Default));
        // SAFETY: 同上。
        unsafe {
            libc::signal(libc::SIGPIPE, libc::SIG_IGN);
        }
        record_startup_sigpipe();
        assert_eq!(startup_sigpipe(), Some(Disposition::Ignore));
        println!("CHILD-OK");
    }

    #[test]
    fn the_interrupt_block_is_per_thread_and_the_inherited_mask_comes_back() {
        // 受け継いだマスクが、止めていない形と、止めている形の両方。戻りは、止めた後・作ったスレッドの始め・そこで戻した後・自分で戻した後。
        let run = |inherited: bool| {
            std::thread::spawn(move || {
                if inherited {
                    block_interrupt_in_this_thread().unwrap();
                }
                let mask = block_interrupt_in_this_thread().unwrap();
                let blocked = interrupt_is_blocked_in_this_thread();
                // 止めたスレッドが作ったスレッドは、止めを受け継ぐ(本体のスレッドが、控えた形へ戻す)。
                let (before, after) = std::thread::spawn(move || {
                    let before = interrupt_is_blocked_in_this_thread();
                    restore_signal_mask_in_this_thread(&mask);
                    (before, interrupt_is_blocked_in_this_thread())
                })
                .join()
                .unwrap();
                restore_signal_mask_in_this_thread(&mask);
                let restored = interrupt_is_blocked_in_this_thread();
                (blocked, before, after, restored)
            })
            .join()
            .unwrap()
        };
        assert_eq!(run(false), (true, true, false, false));
        assert_eq!(run(true), (true, true, true, true));
    }

    /// 子のテスト実行物の中で、`SIGINT`の扱いを決めてから`body`を流す(外の`SIGINT`の扱いに依らない)。
    fn in_signal_child(name: &str, ignore: bool) -> bool {
        const CHILD2: &str = "R4L_PLATFORM_SIGNAL_CHILD";
        if std::env::var(CHILD2).as_deref() == Ok(name) {
            // SAFETY: この子のテスト実行物の中だけの設定。
            unsafe {
                libc::signal(
                    libc::SIGINT,
                    if ignore { libc::SIG_IGN } else { libc::SIG_DFL },
                );
            }
            return true;
        }
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .env(CHILD2, name)
            .args([
                format!("loop_startup::tests::{name}").as_str(),
                "--exact",
                "--nocapture",
                "--test-threads=1",
            ])
            .output()
            .unwrap();
        let stdout = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && stdout.contains("CHILD-OK"),
            "子の失敗: {:?}\n{stdout}\n{}",
            output.status,
            String::from_utf8_lossy(&output.stderr)
        );
        false
    }

    #[test]
    fn two_sigints_are_counted_apart_and_each_pending_mark_is_cleared_when_taken() {
        if !in_signal_child(
            "two_sigints_are_counted_apart_and_each_pending_mark_is_cleared_when_taken",
            false,
        ) {
            return;
        }
        assert_eq!(signal::startup(), signal::Interrupt::Handled);
        assert!(!signal::take_pending());
        // SAFETY: 自分のプロセスへ`SIGINT`を送る(子のテスト実行物の中だけ)。
        unsafe {
            libc::raise(libc::SIGINT);
        }
        assert!(signal::take_pending());
        // 取った後は印が無い(S2Lの部品は、一度取った後も真を返し続けた)。
        assert!(!signal::take_pending());
        // 2 回目の`SIGINT`は、また処理される。
        unsafe {
            libc::raise(libc::SIGINT);
        }
        assert!(signal::take_pending());
        assert!(!signal::take_pending());
        // 取る前に 2 回届いても、印は 1 つ(CPython は信号ごとに印を 1 つ持つ)。
        unsafe {
            libc::raise(libc::SIGINT);
            libc::raise(libc::SIGINT);
        }
        assert!(signal::take_pending());
        assert!(!signal::take_pending());
        // 終了の処理で、扱いが既定へ戻る(次の`SIGINT`は、印を立てずにすぐ信号で終わる)。
        assert_ne!(sigint_disposition(), libc::SIG_DFL);
        signal::restore_default();
        assert_eq!(sigint_disposition(), libc::SIG_DFL);
        println!("CHILD-OK");
    }

    #[test]
    fn an_inherited_ignored_sigint_stays_ignored_and_never_leaves_a_mark() {
        if !in_signal_child(
            "an_inherited_ignored_sigint_stays_ignored_and_never_leaves_a_mark",
            true,
        ) {
            return;
        }
        assert_eq!(signal::startup(), signal::Interrupt::Ignored);
        // SAFETY: 自分のプロセスへ`SIGINT`を送る(無視なので何も起きない)。
        unsafe {
            libc::raise(libc::SIGINT);
        }
        assert!(!signal::take_pending());
        // 終了の処理でも、受け継いだ無視は変えない。
        signal::restore_default();
        assert_eq!(sigint_disposition(), libc::SIG_IGN);
        println!("CHILD-OK");
    }

    /// 今の`SIGINT`の扱い(変えずに読む)。
    fn sigint_disposition() -> libc::sighandler_t {
        // SAFETY: 全部0の`sigaction`は有効な初期値。第2引数がnullなら、古い設定だけを読む。
        unsafe {
            let mut old: libc::sigaction = std::mem::zeroed();
            assert_eq!(libc::sigaction(libc::SIGINT, std::ptr::null(), &mut old), 0);
            old.sa_sigaction
        }
    }

    #[test]
    fn close_returns_the_error_of_a_bad_descriptor_and_closes_a_good_one_once() {
        use std::os::fd::{AsRawFd, FromRawFd};
        let file = std::fs::File::open("/dev/null").unwrap();
        let raw = file.as_raw_fd();
        // SAFETY: 複製した番号を、新しい所有者へ渡す(元の`file`とは別の fd)。
        let copy = unsafe { OwnedFd::from_raw_fd(libc::dup(raw)) };
        assert_eq!(close_keeping_eintr(copy), Ok(()));
        // 閉じた番号をもう一度閉じると`EBADF`になる(所有者を作り直す形で確かめる。テストの中だけ)。
        // SAFETY: 閉じ済みの番号を、`EBADF`を確かめるためだけに所有者へ入れる。ほかのスレッドが同じ番号を使わない短い間だけ。
        let bad = unsafe { OwnedFd::from_raw_fd(1_000_000) };
        assert_eq!(close_keeping_eintr(bad), Err(Errno::BADF));
    }
}
