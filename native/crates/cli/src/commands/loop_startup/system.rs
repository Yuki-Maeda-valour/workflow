//! 旧スクリプトの `os`・`fcntl`・`time` の呼出し 1 回ずつの層。
//!
//! 観察・解決・保存は、この層の呼出しだけでファイルと時計に触れる。旧版の呼出しと 1 対 1 に対応させ、
//! 呼ぶ順と回数と引数を旧版と同じにする。検査専用の入口(example)は、この型を包んで故障と差し替えを与える
//! (本体の公開の入口からは差し替えられない)。型紙: `pending_implementation/system.rs`。
use crate::r4g_support::Clock;
use dev_workflow_platform::loop_startup::{self as ops, LockOutcome};
use dev_workflow_platform::r4g::fs::{self, Stat};
use dev_workflow_platform::r4g::{Errno, OFlags};
use std::collections::HashMap;
use std::ffi::CString;
use std::os::fd::{AsFd, AsRawFd, BorrowedFd, OwnedFd};

/// 旧版のfd(`int`)。
pub type Fd = i32;

/// 呼出しの失敗。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SysErr {
    /// `OSError`(エラー番号から派生の型が決まる)。
    Os(Errno),
    /// `EINTR` の後(または呼出しの前)に `SIGINT` の印を見つけた(`KeyboardInterrupt`)。
    Interrupt,
    /// パスに NUL を含む(`ValueError: embedded null byte`)。
    NulByte,
}

impl From<Errno> for SysErr {
    fn from(errno: Errno) -> Self {
        Self::Os(errno)
    }
}

impl From<ops::CheckedError> for SysErr {
    fn from(error: ops::CheckedError) -> Self {
        match error {
            ops::CheckedError::Os(errno) => Self::Os(errno),
            ops::CheckedError::Interrupted => Self::Interrupt,
        }
    }
}

pub type SysResult<T> = std::result::Result<T, SysErr>;

/// 旧版の呼出し。`stat` は旧版のとおり、いつも `follow_symlinks=False`。
pub trait System {
    /// `os.open(path, flags, mode, dir_fd=dir)`。旧 Python が `O_CLOEXEC` を足す。`mode` が無ければ `0o777`。
    fn open(
        &mut self,
        dir: Option<Fd>,
        path: &[u8],
        flags: OFlags,
        mode: Option<u32>,
    ) -> SysResult<Fd>;
    /// `os.stat(path, dir_fd=dir, follow_symlinks=False)`(`dir` が無ければ `os.lstat(path)`)。
    fn stat(&mut self, dir: Option<Fd>, path: &[u8]) -> SysResult<Stat>;
    /// `os.fstat(fd)`。
    fn fstat(&mut self, fd: Fd) -> SysResult<Stat>;
    /// `os.read(fd, length)`。
    fn read(&mut self, fd: Fd, length: usize) -> SysResult<Vec<u8>>;
    /// `os.write(fd, data)`。書けたバイト数を返す。
    fn write(&mut self, fd: Fd, data: &[u8]) -> SysResult<usize>;
    /// `os.fsync(fd)`。
    fn fsync(&mut self, fd: Fd) -> SysResult<()>;
    /// `os.close(fd)`。`EINTR` でも呼び直さない。
    fn close(&mut self, fd: Fd) -> SysResult<()>;
    /// `os.readlink(path)`。
    fn readlink(&mut self, path: &[u8]) -> SysResult<Vec<u8>>;
    /// `os.getcwd()`(長いパスでも旧版の libc と同じ結果)。
    fn getcwd(&mut self) -> SysResult<Vec<u8>>;
    /// `fcntl.flock(fd, LOCK_EX | LOCK_NB)`。
    fn try_lock(&mut self, fd: Fd) -> SysResult<LockOutcome>;
    /// `fcntl.flock(fd, LOCK_UN)`。
    fn unlock(&mut self, fd: Fd) -> SysResult<()>;
    /// `time.monotonic()`。
    fn monotonic(&mut self) -> f64;
}

/// `SIGINT` の印があれば、消して真を返す(`KeyboardInterrupt` にした時点で印を消す。次の `SIGINT` はまた処理する)。
/// 印は R4L 専用の信号の処理(`dev_workflow_platform::loop_startup::signal`)が立て、`marks.rs` が、立った時で分けて持つ。
pub fn take_interrupt() -> bool {
    super::marks::take()
}

#[cfg(test)]
thread_local! {
    /// 単体テスト用の `SIGINT` の印。本物の印はプロセスに 1 つなので、並んで流れるほかのテストへ漏れないように、スレッドごとに持つ。
    pub static TEST_INTERRUPT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// 本物のファイルと時計。
pub struct RealSystem {
    fds: HashMap<Fd, OwnedFd>,
    clock: Box<dyn Clock>,
}

impl RealSystem {
    pub fn new(clock: Box<dyn Clock>) -> Self {
        Self {
            fds: HashMap::new(),
            clock,
        }
    }

    fn borrow(&self, fd: Fd) -> SysResult<BorrowedFd<'_>> {
        self.fds
            .get(&fd)
            .map(AsFd::as_fd)
            .ok_or(SysErr::Os(Errno::BADF))
    }

    /// 旧 Python の評価の合間の信号の確かめ。`SIGINT` の印があれば `KeyboardInterrupt` にする。
    fn check_interrupt() -> SysResult<()> {
        if take_interrupt() {
            Err(SysErr::Interrupt)
        } else {
            Ok(())
        }
    }
}

/// 旧 Python のパスの変換。NUL を含むと `ValueError: embedded null byte`。
fn c_path(path: &[u8]) -> SysResult<CString> {
    CString::new(path).map_err(|_| SysErr::NulByte)
}

impl RealSystem {
    /// 旧 Python は、C の呼出しが返った後の次の命令で、待っている信号を処理する(`eval_breaker`)。成功でも失敗でも、
    /// 呼出しの後に `SIGINT` の印があれば `KeyboardInterrupt`(呼出しの結果は捨てる)にする。
    /// `time.monotonic()` はシステムコールでなく結果が値なので、この確かめを持たない(次の呼出しの前の確かめが拾う)。
    fn after<T>(result: SysResult<T>) -> SysResult<T> {
        if take_interrupt() {
            Err(SysErr::Interrupt)
        } else {
            result
        }
    }
}

impl System for RealSystem {
    fn open(
        &mut self,
        dir: Option<Fd>,
        path: &[u8],
        flags: OFlags,
        mode: Option<u32>,
    ) -> SysResult<Fd> {
        Self::check_interrupt()?;
        let result = (|| {
            let path = c_path(path)?;
            let base = dir.map(|fd| self.borrow(fd)).transpose()?;
            let mut interrupted = || Self::check_interrupt().is_err();
            // `EINTR` の呼び直しの前に信号の印を確かめる(旧 `os.open` は呼び直す前に `PyErr_CheckSignals` を呼ぶ)。
            let owned = match (mode, base) {
                (Some(mode), Some(base)) => {
                    // 新規作成。旧 Python の `os.open` と同じく `O_CLOEXEC` を足す(関数が足す)。
                    debug_assert!(flags.contains(OFlags::CREATE));
                    ops::create_exclusive_at(base, &path, mode, &mut interrupted)?
                }
                (Some(_), None) => unreachable!("新規作成は親の fd を基準にする"),
                (None, base) => ops::open_at(base, &path, flags, &mut interrupted)?,
            };
            Ok(owned)
        })();
        let result = result.map(|owned: OwnedFd| {
            let raw = owned.as_raw_fd();
            self.fds.insert(raw, owned);
            raw
        });
        Self::after(result)
    }

    fn stat(&mut self, dir: Option<Fd>, path: &[u8]) -> SysResult<Stat> {
        Self::check_interrupt()?;
        let result = (|| {
            let path = c_path(path)?;
            let base = dir.map(|fd| self.borrow(fd)).transpose()?;
            Ok(fs::stat_at(base, &path, false)?)
        })();
        Self::after(result)
    }

    fn fstat(&mut self, fd: Fd) -> SysResult<Stat> {
        Self::check_interrupt()?;
        let result = (|| loop {
            match fs::fstat(self.borrow(fd)?) {
                Err(Errno::INTR) => Self::check_interrupt()?,
                other => return Ok(other?),
            }
        })();
        Self::after(result)
    }

    fn read(&mut self, fd: Fd, length: usize) -> SysResult<Vec<u8>> {
        Self::check_interrupt()?;
        let result = (|| {
            let borrowed = self.borrow(fd)?;
            let mut interrupted = || Self::check_interrupt().is_err();
            match fs::read_checked(borrowed, length, &mut interrupted) {
                Ok(data) => Ok(data),
                Err(fs::WriteError::Os(errno)) => Err(SysErr::Os(errno)),
                Err(fs::WriteError::Interrupted) => Err(SysErr::Interrupt),
            }
        })();
        Self::after(result)
    }

    fn write(&mut self, fd: Fd, data: &[u8]) -> SysResult<usize> {
        Self::check_interrupt()?;
        let result = (|| {
            let borrowed = self.borrow(fd)?;
            let mut interrupted = || Self::check_interrupt().is_err();
            match fs::write(borrowed, data, &mut interrupted) {
                Ok(count) => Ok(count),
                Err(fs::WriteError::Os(errno)) => Err(SysErr::Os(errno)),
                Err(fs::WriteError::Interrupted) => Err(SysErr::Interrupt),
            }
        })();
        Self::after(result)
    }

    fn fsync(&mut self, fd: Fd) -> SysResult<()> {
        Self::check_interrupt()?;
        let result = (|| {
            let mut interrupted = || Self::check_interrupt().is_err();
            Ok(ops::fsync(self.borrow(fd)?, &mut interrupted)?)
        })();
        Self::after(result)
    }

    fn close(&mut self, fd: Fd) -> SysResult<()> {
        Self::check_interrupt()?;
        let result = (|| {
            let owned = self.fds.remove(&fd).ok_or(SysErr::Os(Errno::BADF))?;
            // `EINTR` を成功に直さない(R4G の `fs::close` は libc の `close`で、musl は `EINTR` を 0 にする。旧版は glibc で `OSError`)。
            Ok(ops::close_keeping_eintr(owned)?)
        })();
        Self::after(result)
    }

    fn readlink(&mut self, path: &[u8]) -> SysResult<Vec<u8>> {
        Self::check_interrupt()?;
        let result = (|| {
            let path = c_path(path)?;
            Ok(fs::read_link(None, &path)?)
        })();
        Self::after(result)
    }

    fn getcwd(&mut self) -> SysResult<Vec<u8>> {
        Self::check_interrupt()?;
        Self::after(fs::getcwd().map_err(SysErr::from))
    }

    fn try_lock(&mut self, fd: Fd) -> SysResult<LockOutcome> {
        Self::check_interrupt()?;
        let result = (|| {
            let mut interrupted = || Self::check_interrupt().is_err();
            Ok(ops::try_lock_exclusive(self.borrow(fd)?, &mut interrupted)?)
        })();
        Self::after(result)
    }

    fn unlock(&mut self, fd: Fd) -> SysResult<()> {
        Self::check_interrupt()?;
        let result = (|| {
            let mut interrupted = || Self::check_interrupt().is_err();
            Ok(ops::unlock(self.borrow(fd)?, &mut interrupted)?)
        })();
        Self::after(result)
    }

    fn monotonic(&mut self) -> f64 {
        self.clock.now()
    }
}

impl Drop for RealSystem {
    fn drop(&mut self) {
        // 旧版は観察の後にすべて閉じる。途中の失敗で残った fd も、ここで閉じる。
        self.fds.clear();
    }
}
