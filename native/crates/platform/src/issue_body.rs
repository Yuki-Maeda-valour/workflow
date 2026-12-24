//! R4J(#498)専用の OS 部品。旧版 issue-body.py(本家 CPython 3.10.11)と同じ OS 呼出しを行う。
//!
//! 単位 1 で置いたもの:
//! - C の標準入出力(`fprintf(stderr, …)`・`fputs(…, stderr)`)と同じ書き方の書込み([`write_c_stderr`])。
//!   旧 Python は、地域設定の書き換えの警告を `fprintf(stderr, …)` で、C のままである警告を書けなかったときの
//!   代わりを `fputs(…, stderr)` で書く。glibc の標準入出力は、libc の中の `__write` を直接呼ぶので、共有ライブラリの
//!   差し込み(`LD_PRELOAD` の `write`)を通らない。Linux は同じく libc を通らない rustix(linux_raw)で書く。
//!   Mac: PR #564 の Mac の CI で、旧版の C の標準入出力(地域設定の警告)は `write` の差し替えを通らないと分かった。
//!   内部で `__write_nocancel` を使うと推測し、同じ関数で書く(実機では未確認)。
//!
//! stdout と stderr への Python の書込み(`sys.stdout`・`sys.stderr`)と信号の印は、R4U の
//! `platform::check_links` の公開関数を使う(印を 1 つにそろえるため)。
//!
//! 単位 3 で置いたもの: 旧 `subprocess.run`(gh・git・`ssh -G`)と同じ子の起動と待ち([`run`])。
//!
//! ## R4G からの写し(Task 3.1a)
//!
//! R4G の `platform::r4g::process` の `python_run` の内部は非公開なので、次の範囲をここへ写した
//! (`r4g/process.rs` は変えない。R4G の `implementation_git`・`reviews_dir` が使う部品のため)。
//!
//! | 写した物 | 元の行(`r4g/process.rs`) | 元との違い |
//! |---|---|---|
//! | `SIGNAL_LIMIT` | 26・28 | 29 行の `assert!`(`super::startup::SIGNAL_SLOTS` を使う)は写さない |
//! | `Child` | 956〜1048 | `flavor`(`Flavor` は写さない)と `core`(旧 bash の `(core dumped)` だけが使う)を除いた。回収できない子(`ECHILD`)は、いつも終了値 0(元の `Flavor::Python` の側)。`core_dumped`・`record_reaped`(旧 bash だけが使う)と、`pid`・`status`(子を外へ返さないので使わない)は写さない。型と関数は非公開にした |
//! | `status_from_raw` | 939(`Status::from_raw`) | `Status` は公開の enum なので、自由な関数にした |
//! | `last_errno` | `r4g/mod.rs:22` | なし |
//! | `Plan`・`ForkError` | 1076〜1089 | `signals`(`SignalPlan`)・`flavor`・`close_inherited` を除いた(旧 Python の値だけを使う) |
//! | テスト専用の切替え・閉じ方の選び方 | 1091〜1187 | `CloseInherited::Keep`(旧 bash だけ)を除いた。テスト専用の `TEST_WRITES`(Task 3.1b の書込みの長さの記録。スレッドごと)を足した |
//! | `errno_value`・`child_fail`・`ChildArgs`・`child_set_signal`・`child_cloexec`・`child_main` | 1189〜1404 | `ChildArgs` の `signals` を除き、`child_main` の信号は `SignalPlan::Python` の枝だけにした。閉じ方の `Keep` の枝を除いた |
//! | `c_strings`・`pointers`・`high`・`fork_exec` | 1406〜1553 | `bash_pipe` は写さない。`Child` の作り方を上の違いに合わせた |
//! | `SIGINT_WAIT_SECONDS`〜`kill_and_reap` | 1616〜1727 | なし |
//! | `popen`(元 `python_popen`) | 1730〜1776 | Task 3.1b の 3 点を足した(下) |
//! | `ReadOutcome`・`communicate`(元 `read_outputs`) | 1778〜1872 | Task 3.1b の 3 点を足した(下) |
//! | [`run`](元 `python_run`) | 1874〜1943 | Task 3.1b の 3 点を足した(下) |
//!
//! 写さずに R4G の公開の物を使う: `Status`・`ExecStage`・`ExecFailure`・`Errno`・`pipe`・`ValueError`・
//! `SpawnError`・`TimeoutStage`・`RunError`・`Completed`・`PythonEnviron`・`python_executable_list`・
//! `environ_entries`・`r4g::fs::open_at`・`r4g::fs::scandir`・`r4g::fs::ScanError`。旧 bash の枝
//! (`SignalPlan::Bash`・`BashSignals`・`bash_spawn` など)は写さない。
//!
//! ## Task 3.1b で足した 3 点
//!
//! 1. 標準入力に本文を渡すパイプ(旧 `run(input=…)`。[`Command::input`])。旧 `_communicate` と同じく、
//!    `select.PIPE_BUF`(Linux 4096・Mac 512。`libc::PIPE_BUF`)バイトずつ、書けると分かった時に書く。
//!    子が標準入力を閉じたときの `EPIPE` は捨てて閉じる。空の本文は、待つ前に閉じる。
//! 2. 時間の上限なし(旧 git の `timeout=None`。[`Command::timeout`] が `None`)。読取りは期限なしの `poll`、
//!    子の終わりは期限なしの `waitpid` で待つ。割込みの後の待ちは 0.25 秒。
//! 3. 生の環境の項目の列(旧 git と ssh の `env=None`。[`Environment::Inherit`])。項目のバイト列をそのまま
//!    `execve` に渡し、元の `python_popen` の名前の確かめ(:1739 の `=` で `illegal environment variable name`)を
//!    しない(旧版の `env=None` は環境の名前を確かめないため)。実行ファイルの探索は、旧版の `os.get_exec_path()`
//!    と同じく、その列から作った `os.environ`(`PythonEnviron::from_entries`)の `PATH` で行う。
//!
//! 足した 3 点は、標準入力が `/dev/null`・上限あり・`Environment::Mapping` の経路(元の `python_run`)の動きを
//! 変えない(元の R4G の単体検査に当たる検査を、その経路で写して流す)。
//!
//! fork の後の子では、確保もパニックもせず、async-signal-safe な libc の呼出しだけで `execve` か `_exit` へ進む。
//! 待ちはスレッドを使わず `poll` で行う(旧 Python は 1 本のスレッドで待ち、信号は待ちを `EINTR` で起こす)。
#![deny(unsafe_op_in_unsafe_fn)]

pub use crate::r4g::process::{
    Completed, ExecFailure, ExecStage, PythonEnviron, RunError, SpawnError, Status, TimeoutStage,
    ValueError, environ_entries, python_executable_list,
};
pub use child::{Command, Environment, run};

/// OS エラーの番号。
pub type Errno = i32;

#[cfg(target_os = "linux")]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    use rustix::fd::BorrowedFd;
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // SAFETY: 0〜2 は実行中ずっと開いている(Rust の起動処理が、閉じていた番号へ /dev/null を開く)。
    // ここでは閉じない。
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    rustix::io::write(borrowed, data).map_err(|error| error.raw_os_error())
}

#[cfg(target_os = "macos")]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // PR #564 の Mac の CI で、旧版の C の標準入出力(fprintf・fputs)は、共有ライブラリの差し込み
    // (DYLD_INSERT_LIBRARIES の write の差し替え)を通らないと分かった。内部で __write_nocancel を使うと推測し、
    // 同じ関数で書く(実機では未確認)。
    unsafe extern "C" {
        fn __write_nocancel(fd: i32, buf: *const libc::c_void, count: usize) -> isize;
    }
    // SAFETY: data は呼出しの間だけ有効な読取り専用の領域で、長さも data から取る。
    let written = unsafe { __write_nocancel(fd, data.as_ptr().cast(), data.len()) };
    if written < 0 {
        Err(std::io::Error::last_os_error().raw_os_error().unwrap_or(0))
    } else {
        Ok(written.unsigned_abs())
    }
}

/// バッファなしの C の標準エラー(`fprintf`・`fputs`)と同じ書き方: 全部を書くまで繰り返し、失敗したら止める
/// (glibc の `_IO_new_file_write`。EINTR も繰り返さない)。失敗は捨てる(旧 Python は戻り値を見ない)。
/// 書けた長さを返す(単体検査のため)。
pub fn write_c_stderr(data: &[u8]) -> usize {
    let mut done = 0;
    while done < data.len() {
        match write_once(2, &data[done..]) {
            Ok(0) | Err(_) => break,
            Ok(count) => done += count,
        }
    }
    done
}

/// 旧 `subprocess.run` と同じ子の起動と待ち(R4G の写しと Task 3.1b の 3 点。モジュールの先頭の表)。
mod child {
    use crate::r4g::process::{
        Completed, ExecFailure, ExecStage, PythonEnviron, RunError, SpawnError, Status,
        TimeoutStage, ValueError, pipe, python_executable_list,
    };
    use rustix::event::{PollFd, PollFlags, Timespec, poll};
    use rustix::fd::{AsFd, AsRawFd, OwnedFd, RawFd};
    use rustix::io::Errno;
    use std::ffi::CString;
    use std::os::raw::{c_char, c_int};
    use std::time::{Duration, Instant};

    // ------------------------------------------------------------ 信号

    /// 信号の数(Linuxは`_NSIG`、Macは`NSIG`)。
    #[cfg(target_os = "linux")]
    const SIGNAL_LIMIT: c_int = 65;
    #[cfg(not(target_os = "linux"))]
    const SIGNAL_LIMIT: c_int = 32;

    /// 直前の失敗のエラー番号を読む。確保をしないので、forkの後の子でも使える(`r4g/mod.rs:22`の写し)。
    fn last_errno() -> Errno {
        Errno::from_raw_os_error(
            std::io::Error::last_os_error()
                .raw_os_error()
                .unwrap_or(libc::EIO),
        )
    }

    // ------------------------------------------------------------ 子の回収

    /// `Status::from_raw`(`r4g/process.rs:939`)の写し。
    fn status_from_raw(raw: c_int) -> Status {
        if libc::WIFSIGNALED(raw) {
            Status::Signaled(libc::WTERMSIG(raw))
        } else {
            Status::Exited(libc::WEXITSTATUS(raw) as u8)
        }
    }

    /// 起動した直接の子1個。`Drop`は回収しない(旧Pythonの割込みの経路と同じく、残りうる)。
    #[derive(Debug)]
    struct Child {
        pid: libc::pid_t,
        status: Option<Status>,
    }

    impl Child {
        fn waitpid(&mut self, options: c_int) -> Result<Option<Status>, Errno> {
            if let Some(status) = self.status {
                return Ok(Some(status));
            }
            let mut raw = 0;
            // SAFETY: 自分が起動した子の番号と、有効な出力先を渡す。
            let result = unsafe { libc::waitpid(self.pid, &mut raw, options) };
            if result == 0 {
                return Ok(None);
            }
            let status = if result < 0 {
                let error = last_errno();
                // 旧`subprocess`は、回収できない子(SIGCHLDを無視した起動など)を終了値0とする。
                if error != Errno::CHILD {
                    return Err(error);
                }
                Status::Exited(0)
            } else {
                status_from_raw(raw)
            };
            self.status = Some(status);
            Ok(Some(status))
        }

        /// `waitpid(pid, WNOHANG)`。
        fn try_wait(&mut self) -> Result<Option<Status>, Errno> {
            self.waitpid(libc::WNOHANG)
        }

        /// `waitpid(pid, 0)`。信号で中断したら`Err(INTR)`を返し、呼出側に信号を確かめさせる。
        fn wait(&mut self) -> Result<Status, Errno> {
            self.waitpid(0)
                .map(|status| status.expect("blocking waitpid"))
        }

        /// 旧`Popen.send_signal`: まず回収を試み、終わっていなければ送る。`ESRCH`は無視する。
        fn send_signal(&mut self, signal: c_int) -> Result<(), Errno> {
            if self.try_wait()?.is_some() {
                return Ok(());
            }
            self.kill(signal)
        }

        /// 回収済みでなければ`kill(pid, signal)`する(回収を試みない)。
        fn kill(&mut self, signal: c_int) -> Result<(), Errno> {
            if self.status.is_some() {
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

    // ------------------------------------------------------------ forkとexec

    struct Plan {
        candidates: Vec<CString>,
        argv: Vec<CString>,
        envp: Vec<CString>,
        targets: [Option<RawFd>; 3],
    }

    enum ForkError {
        Os(Errno),
        Child(ExecFailure),
    }

    /// テスト専用の切替え。`close_range`が使えない経路(1)と、fdの列挙にも失敗する経路(2)を流す。
    /// 製品と検査専用の入口のビルドには無い。
    #[cfg(test)]
    pub(super) static TEST_CLOSE_PATH: std::sync::atomic::AtomicU8 =
        std::sync::atomic::AtomicU8::new(0);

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
    pub(super) static TEST_LAST_CLOSE: std::sync::atomic::AtomicU8 =
        std::sync::atomic::AtomicU8::new(0);

    #[cfg(test)]
    thread_local! {
        /// テスト専用。このスレッドの最後の起動で、標準入力のパイプへ書いた各回の長さ(Task 3.1b の確かめ)。
        pub(super) static TEST_WRITES: std::cell::RefCell<Vec<usize>> =
            const { std::cell::RefCell::new(Vec::new()) };
    }

    /// `close_range(CLOSE_RANGE_CLOEXEC)`が使えるか(Linux 5.11以上)。親で1回だけ確かめる。
    #[cfg(target_os = "linux")]
    fn close_range_cloexec_works() -> bool {
        static WORKS: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
        test_close_path() == 0
            && *WORKS.get_or_init(|| {
                // 開いていない最大の番号だけを範囲にするので、何も変わらない。
                // SAFETY: 引数の型をc_uintにそろえた、可変長の引数のシステムコール。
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

    /// 開いているfdの番号を親で列挙する(Linuxは`/proc/self/fd`、Macは`/dev/fd`)。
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

    /// 旧Pythonの`safe_get_max_fd`: `sysconf(_SC_OPEN_MAX)`、取れなければ256。
    fn max_descriptor() -> RawFd {
        // SAFETY: 設定値を読むだけである。
        let limit = unsafe { libc::sysconf(libc::_SC_OPEN_MAX) };
        if limit < 0 {
            256
        } else {
            RawFd::try_from(limit).unwrap_or(RawFd::MAX)
        }
    }

    /// 子で3以上のfdに`FD_CLOEXEC`を付ける方法(旧Pythonの`close_fds=True`と同じ結果)。
    enum CloseInherited {
        /// `close_range`。失敗したら上限までの総当たりへ切り替える。
        CloseRange { limit: RawFd },
        /// 親で列挙した番号。
        Listed(Vec<RawFd>),
        /// 列挙にも失敗したときの、上限までの総当たり(旧Pythonの`_close_range_brute_force`)。
        UpTo(RawFd),
    }

    fn errno_value() -> c_int {
        last_errno().raw_os_error()
    }

    /// 子の中で、失敗の段階とエラー番号を報告のpipeへ書き、終わる。確保をしない。
    ///
    /// # Safety
    ///
    /// forkの後の子の中でだけ呼ぶ。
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
        // 終了値は使わない(旧Pythonの子と同じ255)。
        // SAFETY: 子を終える。atexitの処理もバッファのflushもしない。
        unsafe { libc::_exit(255) }
    }

    struct ChildArgs<'a> {
        candidates: &'a [*const c_char],
        argv: *const *const c_char,
        envp: *const *const c_char,
        targets: [Option<RawFd>; 3],
        close: &'a CloseInherited,
    }

    /// 子で`sigaction`を1つ設定する。失敗は見ない(旧Pythonの PyOS_setsig と同じ)。
    ///
    /// # Safety
    ///
    /// forkの後の子の中でだけ呼ぶ。
    unsafe fn child_set_signal(signal: c_int, handler: libc::sighandler_t) {
        // SAFETY: zeroedのsigactionへ既定か無視を入れる。
        let mut action: libc::sigaction = unsafe { std::mem::zeroed() };
        action.sa_sigaction = handler;
        // SAFETY: 有効なsigactionを渡す。
        unsafe { libc::sigaction(signal, &action, std::ptr::null_mut()) };
    }

    /// 子で3以上の番号へ`FD_CLOEXEC`を付ける。閉じた番号のEBADFは無視する(旧Pythonと同じ)。
    ///
    /// # Safety
    ///
    /// forkの後の子の中でだけ呼ぶ。
    unsafe fn child_cloexec(fd: RawFd) {
        // SAFETY: 番号の印を付けるだけである。
        unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
    }

    /// forkの後の子。確保・panic・ロックを使わず、libcの呼出しだけで進む。
    ///
    /// # Safety
    ///
    /// forkの直後の子の中でだけ呼ぶ。`args`の指す値は、forkの前に親が作って生かしたもの。
    unsafe fn child_main(args: &ChildArgs<'_>, mask: &libc::sigset_t, report: RawFd) -> ! {
        // 1. 標準入出力。0〜2にある元のfdは、上書きされないよう先に3以上へ移す。
        let mut targets = args.targets;
        for (index, target) in targets.iter_mut().enumerate() {
            if let Some(source) = *target
                && source < 3
                && source != index as RawFd
            {
                // SAFETY: 開いた番号を複製するだけである。
                let moved = unsafe { libc::fcntl(source, libc::F_DUPFD_CLOEXEC, 3) };
                if moved < 0 {
                    // SAFETY: この関数は子の中でだけ動く。
                    unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
                }
                *target = Some(moved);
            }
        }
        for (index, target) in targets.iter().enumerate() {
            let index = index as RawFd;
            match *target {
                None => {}
                Some(source) if source == index => {
                    // dup2が何もしない場合は、旧Pythonと同じくFD_CLOEXECを外す。
                    // SAFETY: 番号の印を読み書きするだけである。
                    let flags = unsafe { libc::fcntl(index, libc::F_GETFD) };
                    if flags < 0
                        || unsafe { libc::fcntl(index, libc::F_SETFD, flags & !libc::FD_CLOEXEC) }
                            < 0
                    {
                        // SAFETY: この関数は子の中でだけ動く。
                        unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
                    }
                }
                // SAFETY: 開いた番号を0〜2へ複製する。
                Some(source) if unsafe { libc::dup2(source, index) } < 0 => {
                    // SAFETY: この関数は子の中でだけ動く。
                    unsafe { child_fail(report, ExecStage::BeforeExec, errno_value()) };
                }
                Some(_) => {}
            }
        }
        // 2. 信号の扱い(旧Python)。
        // SAFETY: 子の中である。
        unsafe {
            child_set_signal(libc::SIGPIPE, libc::SIG_DFL);
            child_set_signal(libc::SIGXFSZ, libc::SIG_DFL);
        }
        // 関数を登録した信号を既定へ戻す(旧Pythonの reset_signal_handlers)。
        // maskで止めたままexecveを越える信号は、カーネルが戻すので触れない。
        for signal in 1..SIGNAL_LIMIT {
            if signal == libc::SIGKILL || signal == libc::SIGSTOP {
                continue;
            }
            // SAFETY: maskは親が渡した有効なsigset_tである。
            if unsafe { libc::sigismember(mask, signal) } == 1 {
                continue;
            }
            // SAFETY: zeroedのsigactionは出力先として有効である。
            let mut old: libc::sigaction = unsafe { std::mem::zeroed() };
            // SAFETY: 読むだけの呼出し。内部用の信号ではEINVALになるので飛ばす。
            if unsafe { libc::sigaction(signal, std::ptr::null(), &mut old) } != 0 {
                continue;
            }
            if old.sa_sigaction == libc::SIG_DFL || old.sa_sigaction == libc::SIG_IGN {
                continue;
            }
            // SAFETY: 子の中である。
            unsafe { child_set_signal(signal, libc::SIG_DFL) };
        }
        // 3. 親が起動の前に持っていたmaskへ戻す。
        // SAFETY: maskは親が渡した有効なsigset_tである。
        let result =
            unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, mask, std::ptr::null_mut()) };
        if result != 0 {
            // SAFETY: この関数は子の中でだけ動く。
            unsafe { child_fail(report, ExecStage::BeforeExec, result) };
        }
        // 4. 3以上のfdにFD_CLOEXECを付ける。
        match args.close {
            CloseInherited::CloseRange { limit } => {
                #[cfg(target_os = "linux")]
                // SAFETY: 引数の型をc_uintにそろえた、可変長の引数のシステムコール。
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
        // 5. 候補へ順にexecveする。報告するのは、ENOENT・ENOTDIRでない最初の失敗か、最後の失敗。
        let mut saved = 0;
        let mut last = libc::ENOENT;
        for candidate in args.candidates {
            // SAFETY: 親が作ったNUL終端の文字列と、nullで終わる並びを渡す。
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

    fn high(fd: OwnedFd) -> Result<OwnedFd, Errno> {
        if fd.as_raw_fd() >= 3 {
            Ok(fd)
        } else {
            rustix::io::fcntl_dupfd_cloexec(&fd, 3)
        }
    }

    fn fork_exec(plan: &Plan, report: (OwnedFd, OwnedFd)) -> Result<Child, ForkError> {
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
        // 子が信号の関数を動かさないよう、forkの前後は全部の信号を止める(旧Pythonのvforkと同じ)。
        // SAFETY: zeroedのsigset_tへsigfillsetで書く。
        let mut all: libc::sigset_t = unsafe { std::mem::zeroed() };
        // SAFETY: zeroedのsigset_tは出力先として有効である。
        let mut old: libc::sigset_t = unsafe { std::mem::zeroed() };
        // SAFETY: 有効なsigset_tを渡す。
        let result = unsafe {
            libc::sigfillset(&mut all);
            libc::pthread_sigmask(libc::SIG_BLOCK, &all, &mut old)
        };
        if result != 0 {
            return Err(ForkError::Os(Errno::from_raw_os_error(result)));
        }
        // SAFETY: 子はchild_mainへ進み、確保もpanicもせずにexecveか_exitで終わる。
        let pid = unsafe { libc::fork() };
        if pid == 0 {
            // SAFETY: forkの直後の子である。
            unsafe { child_main(&args, &old, report_write.as_raw_fd()) };
        }
        let fork_error = (pid < 0).then(last_errno);
        // SAFETY: 起動の前のmaskへ戻す。
        unsafe { libc::pthread_sigmask(libc::SIG_SETMASK, &old, std::ptr::null_mut()) };
        drop(report_write);
        if let Some(error) = fork_error {
            return Err(ForkError::Os(error));
        }
        let mut child = Child { pid, status: None };
        let mut record = [0u8; 5];
        let mut received = 0;
        while received < record.len() {
            match rustix::io::read(&report_read, &mut record[received..]) {
                Ok(0) => break,
                Ok(count) => received += count,
                Err(Errno::INTR) => continue,
                Err(error) => return Err(ForkError::Os(error)),
            }
        }
        if received == 0 {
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

    // ------------------------------------------------------------ 旧Pythonの子

    /// 子の環境(旧`subprocess.run`の`env=`)。
    #[derive(Clone, Copy, Debug)]
    pub enum Environment<'a> {
        /// `env=<辞書>`(旧版の gh)。各項目を`名前=値`にして渡す。名前に`=`があれば
        /// `ValueError: illegal environment variable name`。実行ファイルは、この辞書の`PATH`で探す。
        Mapping(&'a PythonEnviron),
        /// `env=None`(旧版の git と `ssh -G`。Task 3.1b)。項目のバイト列をそのまま渡す(同じ名前の重複と
        /// `=`の無い項目も残し、名前を確かめない)。実行ファイルは、この列から作った`os.environ`の`PATH`で探す。
        Inherit(&'a [Vec<u8>]),
    }

    /// 旧`subprocess.run(args, env=…, input=…, stdout=PIPE, stderr=PIPE, timeout=…)`へ渡す内容。
    #[derive(Clone, Copy, Debug)]
    pub struct Command<'a> {
        /// `args`。先頭が実行するプログラムの名前で、子の`argv[0]`にもなる。
        pub args: &'a [Vec<u8>],
        pub env: Environment<'a>,
        /// `input=`(Task 3.1b)。`None`なら`stdin=DEVNULL`(`/dev/null`を`O_RDWR`で開いたもの)。
        pub input: Option<&'a [u8]>,
        /// `timeout=`(Task 3.1b)。`None`なら上限なし。
        pub timeout: Option<Duration>,
    }

    /// 旧`Popen._sigint_wait_secs`。
    const SIGINT_WAIT_SECONDS: f64 = 0.25;

    fn seconds_until(deadline: Instant) -> f64 {
        let now = Instant::now();
        if now <= deadline {
            (deadline - now).as_secs_f64()
        } else {
            -(now - deadline).as_secs_f64()
        }
    }

    /// 期限までの残り秒数。期限なしは無限大(旧`_remaining_time`の`None`)。
    fn remaining(deadline: Option<Instant>) -> f64 {
        deadline.map_or(f64::INFINITY, seconds_until)
    }

    /// 信号で中断できる眠り(旧`time.sleep`)。中断したら`false`。
    fn sleep_interruptible(seconds: f64) -> bool {
        let duration = Duration::from_secs_f64(seconds.max(0.0));
        let Ok(timeout) = Timespec::try_from(duration) else {
            return true;
        };
        !matches!(poll(&mut [], Some(&timeout)), Err(Errno::INTR))
    }

    enum WaitOutcome {
        Done(Status),
        Timeout,
        /// 割込み。値は、その時点の待ちの期限までの残り秒数。
        Interrupted(f64),
    }

    /// 旧`Popen._wait(timeout)`の、期限付きの待ち。眠る前と、眠りが中断した後に割込みを確かめる。
    fn wait_with_timeout(
        child: &mut Child,
        timeout: f64,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<WaitOutcome, Errno> {
        let started = Instant::now();
        let remaining = |started: Instant| timeout - started.elapsed().as_secs_f64();
        let mut delay = 0.0005_f64;
        loop {
            if let Some(status) = child.try_wait()? {
                return Ok(WaitOutcome::Done(status));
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

    /// 旧`Popen.wait()`(期限なし)。待つ前と、待ちが中断した後に割込みを確かめる。
    fn wait_blocking(
        child: &mut Child,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<WaitOutcome, Errno> {
        loop {
            if interrupted() {
                return Ok(WaitOutcome::Interrupted(f64::INFINITY));
            }
            match child.wait() {
                Ok(status) => return Ok(WaitOutcome::Done(status)),
                Err(Errno::INTR) => {
                    if interrupted() {
                        return Ok(WaitOutcome::Interrupted(f64::INFINITY));
                    }
                }
                Err(error) => return Err(error),
            }
        }
    }

    /// 割込みの後の旧版の流れ。
    ///
    /// 最大0.25秒(待ちの期限の残りが短ければその分)子を待つ。待つ間の新しい割込みで待ちを打ち切る。
    /// `extra_poll`なら、さらに1回だけ回収を試みる(`wait`の中の割込みが`communicate`へ伝わる経路)。
    /// `kill`なら、終わっていない子へ`SIGKILL`を送る。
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

    /// 期限切れか読取りの失敗の後の旧版の流れ: `SIGKILL`を送り(回収済みなら送らない)、回収する。
    /// 回収を待つ間の割込みは、旧版と同じく0.25秒だけ待って、`SIGKILL`を送り直さずに返す。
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

    /// 起動した子と、親の側の端(標準入力のパイプの書く端・標準出力と標準エラーの読む端)。
    struct Spawned {
        child: Child,
        stdin: Option<OwnedFd>,
        stdout: OwnedFd,
        stderr: OwnedFd,
    }

    /// 旧`Popen(args, env=…, stdin=DEVNULL か PIPE, stdout=PIPE, stderr=PIPE)`。
    fn popen(command: &Command<'_>) -> Result<Spawned, SpawnError> {
        // 旧`_get_handles`の順: 標準入力(/dev/null か pipe)・標準出力・標準エラー。
        let (child_stdin, parent_stdin) = match command.input {
            None => {
                let devnull = crate::r4g::fs::open_at(None, c"/dev/null", rustix::fs::OFlags::RDWR)
                    .map_err(SpawnError::DevNull)?;
                (high(devnull).map_err(SpawnError::DevNull)?, None)
            }
            Some(_) => {
                let (reader, writer) = pipe().map_err(SpawnError::Os)?;
                (reader, Some(writer))
            }
        };
        let (out_read, out_write) = pipe().map_err(SpawnError::Os)?;
        let (err_read, err_write) = pipe().map_err(SpawnError::Os)?;
        let report = pipe().map_err(SpawnError::Os)?;
        let (envp, lookup) = match command.env {
            Environment::Mapping(env) => {
                let mut envp = Vec::with_capacity(env.len());
                for (key, value) in env.iter() {
                    if key.contains(&b'=') {
                        return Err(SpawnError::Value(ValueError::IllegalEnvironmentName));
                    }
                    let mut entry = key.to_vec();
                    entry.push(b'=');
                    entry.extend_from_slice(value);
                    envp.push(entry);
                }
                (envp, None)
            }
            Environment::Inherit(entries) => {
                (entries.to_vec(), Some(PythonEnviron::from_entries(entries)))
            }
        };
        let program = command.args.first().map(Vec::as_slice).unwrap_or_default();
        let candidates = match (&command.env, &lookup) {
            (Environment::Mapping(env), _) => python_executable_list(program, env),
            (Environment::Inherit(_), Some(environ)) => python_executable_list(program, environ),
            (Environment::Inherit(_), None) => unreachable!("Inherit は os.environ を作った"),
        };
        let (Some(candidates), Some(argv), Some(envp)) = (
            c_strings(&candidates),
            c_strings(command.args),
            c_strings(&envp),
        ) else {
            return Err(SpawnError::Value(ValueError::EmbeddedNull));
        };
        let plan = Plan {
            candidates,
            argv,
            envp,
            targets: [
                Some(child_stdin.as_raw_fd()),
                Some(out_write.as_raw_fd()),
                Some(err_write.as_raw_fd()),
            ],
        };
        let child = fork_exec(&plan, report).map_err(|error| match error {
            ForkError::Os(error) => SpawnError::Os(error),
            ForkError::Child(failure) => SpawnError::Child(failure),
        })?;
        // 旧版の _close_pipe_fds と同じく、子の側の端を閉じる。
        drop((child_stdin, out_write, err_write));
        Ok(Spawned {
            child,
            stdin: parent_stdin,
            stdout: out_read,
            stderr: err_read,
        })
    }

    enum ReadOutcome {
        Done(Vec<u8>, Vec<u8>),
        Timeout(Vec<u8>, Vec<u8>),
        Interrupted,
        Os(Errno),
    }

    /// 旧`Popen._communicate`の読み書きの段階(PollSelector・本文は`PIPE_BUF`バイトずつの書込み・
    /// 32768バイトずつの読取り)。
    ///
    /// 書き終えたか`EPIPE`の標準入力と、読み終えたpipeだけをここで閉じる。期限切れ・失敗・割込みのときは
    /// 開いたまま返し、呼出側が旧版と同じ時点(回収の前か後)で閉じる。割込みは、待つ前と中断した後に確かめる。
    /// `deadline`が`None`なら期限なし(旧`_remaining_time`の`None`。`poll`に期限を渡さない)。
    fn communicate(
        stdin: &mut Option<OwnedFd>,
        input: &[u8],
        streams: &mut [Option<OwnedFd>; 2],
        deadline: Option<Instant>,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> ReadOutcome {
        // 旧版: `if not input: self.stdin.close()`(本文が空なら、待つ前に閉じる)。
        if input.is_empty() {
            *stdin = None;
        }
        let mut offset = 0;
        let mut outputs = [Vec::new(), Vec::new()];
        #[cfg(test)]
        TEST_WRITES.with_borrow_mut(Vec::clear);
        while stdin.is_some() || streams.iter().any(Option::is_some) {
            let timeout = match deadline {
                None => None,
                Some(deadline) => {
                    let remaining = seconds_until(deadline);
                    if remaining < 0.0 {
                        let [out, err] = outputs;
                        return ReadOutcome::Timeout(out, err);
                    }
                    // 旧版の PollSelector と同じく、ミリ秒へ切り上げる。
                    let milliseconds = (remaining * 1e3).ceil();
                    Some(
                        Timespec::try_from(Duration::from_millis(milliseconds as u64)).unwrap_or(
                            Timespec {
                                tv_sec: i64::MAX,
                                tv_nsec: 0,
                            },
                        ),
                    )
                }
            };
            if interrupted() {
                return ReadOutcome::Interrupted;
            }
            // 並びは旧版の登録の順(標準入力・標準出力・標準エラー)。
            let mut ready = [false; 3];
            {
                let mut fds = Vec::with_capacity(3);
                let mut indices = Vec::with_capacity(3);
                if let Some(stdin) = stdin {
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
                            return ReadOutcome::Interrupted;
                        }
                        continue;
                    }
                    Err(error) => return ReadOutcome::Os(error),
                }
                for (fd, index) in fds.iter().zip(indices) {
                    ready[index] = !fd.revents().is_empty();
                }
            }
            if deadline.is_some_and(|deadline| seconds_until(deadline) < 0.0) {
                let [out, err] = outputs;
                return ReadOutcome::Timeout(out, err);
            }
            if ready[0] {
                let pipe = stdin.as_ref().expect("ready stdin");
                let end = input.len().min(offset + libc::PIPE_BUF);
                let written = loop {
                    match rustix::io::write(pipe, &input[offset..end]) {
                        Ok(count) => break Some(count),
                        // 旧版の BrokenPipeError: 登録を外して閉じる。
                        Err(Errno::PIPE) => break None,
                        Err(Errno::INTR) => {
                            if interrupted() {
                                return ReadOutcome::Interrupted;
                            }
                        }
                        Err(error) => return ReadOutcome::Os(error),
                    }
                };
                match written {
                    None => *stdin = None,
                    Some(count) => {
                        #[cfg(test)]
                        TEST_WRITES.with_borrow_mut(|writes| writes.push(count));
                        offset += count;
                        if offset >= input.len() {
                            *stdin = None;
                        }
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
                                return ReadOutcome::Interrupted;
                            }
                        }
                        Err(error) => return ReadOutcome::Os(error),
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
        ReadOutcome::Done(out, err)
    }

    /// 旧`subprocess.run(args, env=…, input=…, stdout=PIPE, stderr=PIPE, timeout=…)`。
    ///
    /// 期限は起動の後から数える。期限までは孫が持つpipeの終わりも待ち、期限の後は待たない。
    /// 期限なし(`timeout: None`)なら、pipeの終わりと子の終わりを待ち続ける。
    ///
    /// `interrupted`は、旧Pythonの「信号を受けた印」を読む関数。poll・書込み・眠り・回収の待ちの前と、
    /// それらが信号で中断した後に呼ぶ。真を返すときは印を消す(1回の信号で1回だけ真を返す)。
    /// 真なら旧版の`KeyboardInterrupt`の流れへ進み、その後の0.25秒の待ちの間も呼ぶ。
    pub fn run(
        command: &Command<'_>,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<Completed, RunError> {
        let Spawned {
            mut child,
            stdin,
            stdout,
            stderr,
        } = popen(command).map_err(RunError::Spawn)?;
        let deadline = command.timeout.map(|timeout| Instant::now() + timeout);
        let mut stdin = stdin;
        let mut streams = [Some(stdout), Some(stderr)];
        let input = command.input.unwrap_or_default();
        let (out, err) = match communicate(&mut stdin, input, &mut streams, deadline, interrupted) {
            ReadOutcome::Done(out, err) => (out, err),
            ReadOutcome::Timeout(stdout, stderr) => {
                // run の except TimeoutExpired: kill と wait の後に、__exit__ がpipeを閉じる。
                let error = RunError::Timeout {
                    stage: TimeoutStage::Reading,
                    stdout,
                    stderr,
                };
                let error = kill_and_reap(&mut child, interrupted, error);
                drop((streams, stdin));
                return Err(error);
            }
            ReadOutcome::Interrupted => {
                // communicate の except KeyboardInterrupt と run の kill の後に、__exit__ が閉じる。
                let limit = remaining(deadline);
                let error = after_interrupt(&mut child, limit, false, true, interrupted);
                drop((streams, stdin));
                return Err(error);
            }
            ReadOutcome::Os(error) => {
                // run の except: kill の後、__exit__ がpipeを閉じてから wait する。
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
        let waited = match deadline {
            None => wait_blocking(&mut child, interrupted),
            Some(deadline) => {
                let remaining_seconds = seconds_until(deadline);
                match wait_with_timeout(&mut child, remaining_seconds, interrupted) {
                    Ok(WaitOutcome::Timeout) => {
                        let error = RunError::Timeout {
                            stage: TimeoutStage::Waiting { remaining_seconds },
                            stdout: out,
                            stderr: err,
                        };
                        return Err(kill_and_reap(&mut child, interrupted, error));
                    }
                    other => other,
                }
            }
        };
        match waited {
            Ok(WaitOutcome::Done(status)) => Ok(Completed {
                returncode: status.returncode(),
                stdout: out,
                stderr: err,
            }),
            Ok(WaitOutcome::Timeout) => unreachable!("期限の切れは上で扱った"),
            Ok(WaitOutcome::Interrupted(limit)) => {
                Err(after_interrupt(&mut child, limit, true, true, interrupted))
            }
            Err(error) => Err(kill_and_reap(&mut child, interrupted, RunError::Os(error))),
        }
    }
}

#[cfg(test)]
mod tests {
    //! R4G の `python_run` の単体検査(`r4g/process.rs` の `python_run_*`・`interrupts_*`・`scenario_child`)を
    //! 写したもの(上限あり・`/dev/null`・`Environment::Mapping` の経路)と、Task 3.1b の 3 点の検査。
    use super::child::{TEST_CLOSE_PATH, TEST_LAST_CLOSE, TEST_WRITES};
    use super::*;
    use crate::r4g::process::{BashLookup, bash_find_command};
    use crate::r4g::startup::Disposition;
    use std::os::raw::c_int;
    use std::os::unix::ffi::OsStrExt;
    use std::os::unix::fs::PermissionsExt;
    use std::path::{Path, PathBuf};
    use std::process::Command as Std;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::{Duration, Instant};

    struct Tree(PathBuf);
    impl Tree {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4j-process-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir(&path).unwrap();
            Self(path.canonicalize().unwrap())
        }
        fn bytes(&self, name: &str) -> Vec<u8> {
            self.0.join(name).as_os_str().as_bytes().to_vec()
        }
        fn file(&self, name: &str, body: &[u8], mode: u32) {
            let path = self.0.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, body).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
        }
    }
    impl Drop for Tree {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn os(bytes: &[u8]) -> &std::ffi::OsStr {
        std::ffi::OsStr::from_bytes(bytes)
    }

    fn which(name: &str) -> PathBuf {
        let path = std::env::var_os("PATH").unwrap_or_default();
        match bash_find_command(name.as_bytes(), Some(path.as_bytes()), &mut |_| None) {
            BashLookup::Found(found) => PathBuf::from(os(&found)),
            other => panic!("{name}: {other:?}"),
        }
    }

    /// 旧 Python(PATH の python3。CI は比較用の 3.10.11)で script を動かし、標準出力を返す。
    fn python(script: &str, args: &[&[u8]], input: &[u8]) -> Vec<u8> {
        let mut command = Std::new(which("python3"));
        command.arg("-I").arg("-c").arg(script);
        command.args(args.iter().map(|arg| os(arg)));
        command.stdin(std::process::Stdio::piped());
        command.stdout(std::process::Stdio::piped());
        let mut child = command.spawn().unwrap();
        std::io::Write::write_all(&mut child.stdin.take().unwrap(), input).unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success(), "{output:?}");
        output.stdout
    }

    fn never() -> bool {
        false
    }

    fn mapping(pairs: &[(&str, &[u8])]) -> PythonEnviron {
        let mut env = PythonEnviron::default();
        for (key, value) in pairs {
            env.insert(key.as_bytes(), value);
        }
        env
    }

    /// 元の `python_run` の呼び方(標準入力 `/dev/null`・上限あり・辞書の環境)。
    fn python_run(
        args: &[Vec<u8>],
        env: &PythonEnviron,
        timeout: Duration,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<Completed, RunError> {
        run(
            &Command {
                args,
                env: Environment::Mapping(env),
                input: None,
                timeout: Some(timeout),
            },
            interrupted,
        )
    }

    fn words(items: &[&str]) -> Vec<Vec<u8>> {
        items.iter().map(|item| item.as_bytes().to_vec()).collect()
    }

    /// `SigBlk`・`SigIgn`・`SigCgt`の行から、libcの内部用の信号(32〜34)の印を消す(R4G と同じ)。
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

    /// 印字できるASCIIと改行だけを含む bytes の、旧Pythonの repr。
    fn bytes_repr(bytes: &[u8]) -> String {
        let mut text = String::from("b'");
        for byte in bytes {
            match byte {
                b'\n' => text.push_str("\\n"),
                b'\'' => text.push_str("\\'"),
                b'\\' => text.push_str("\\\\"),
                0x20..=0x7e => text.push(char::from(*byte)),
                other => text.push_str(&format!("\\x{other:02x}")),
            }
        }
        text.push('\'');
        text
    }

    const CHILD: &str = "R4J_PROCESS_CHILD";
    const REPORT: &str = "R4J_PROCESS_REPORT";

    /// 自分自身のテスト1件を、旧版の比較元と同じ起動の状態で動かす。
    fn launch_child(launcher: &[&str], action: &str, report: &Path) {
        let exe = std::env::current_exe().unwrap();
        let output = Std::new(which("python3"))
            .args(["-I", "-c", LAUNCHER])
            .args(launcher)
            .arg(&exe)
            .args([
                "--exact",
                "issue_body::tests::scenario_child",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, action)
            .env(REPORT, report)
            .output()
            .unwrap();
        assert!(output.status.success(), "{action}: {output:?}");
    }

    /// 比較元と子のテストを同じ状態で起動する。引数は SIGPIPE・SIGINT・SIGCHLD の扱い、
    /// SIGUSR1 を止めるか、fd 7 を開いて渡すか。その後に exec するコマンドが続く。
    const LAUNCHER: &str = "import os, signal, sys\n\
signal.signal(signal.SIGPIPE, getattr(signal, sys.argv[1]))\n\
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)\n\
signal.signal(signal.SIGINT, getattr(signal, sys.argv[2]))\n\
signal.signal(signal.SIGCHLD, getattr(signal, sys.argv[3]))\n\
if sys.argv[4] == '1':\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})\n\
if sys.argv[5] == '1':\n    fd = os.open('/dev/null', os.O_RDONLY)\n    os.dup2(fd, 7)\n    os.close(fd)\n\
os.execvp(sys.argv[6], sys.argv[6:])\n";

    /// 旧Pythonの比較元。各調べ方を subprocess.run で動かし、終了値・標準出力・標準エラーを書く。
    /// 調べ方の頭が `input:` なら、残りを本文として渡す(Task 3.1b)。`inherit:` なら `env=None`。
    const PYTHON_ORACLE: &str = "import subprocess, sys\n\
out = open(sys.argv[1], 'wb')\n\
env = {'PATH': '/usr/bin:/bin', 'B': '2', 'A': '1', 'LC_ALL': 'C'}\n\
for probe in sys.argv[2:]:\n    args = probe.split('\\x1f')\n    r = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";

    fn probes() -> Vec<Vec<&'static str>> {
        let mut probes = vec![
            vec!["ls", "/dev/fd"],
            vec!["env"],
            vec!["sh", "-c", "echo out; echo err >&2; exit 3"],
            vec!["sh", "-c", "kill -TERM $$"],
        ];
        if cfg!(target_os = "linux") {
            probes.push(vec![
                "grep",
                "-E",
                "^(SigBlk|SigIgn|SigCgt)",
                "/proc/self/status",
            ]);
            probes.push(vec!["cat", "/proc/self/cmdline"]);
        }
        probes
    }

    /// 報告のための子。環境変数が無い通常の実行では何もしない。
    #[test]
    fn scenario_child() {
        let Some(action) = std::env::var_os(CHILD) else {
            return;
        };
        let report = PathBuf::from(std::env::var_os(REPORT).unwrap());
        let action = action.to_str().unwrap();
        if let Some(path) = action.strip_prefix("python-close-") {
            // テスト専用の切替えで、close_range が使えない経路と、列挙にも失敗する経路を流す。
            TEST_CLOSE_PATH.store(path.parse().unwrap(), Ordering::SeqCst);
        }
        // 旧Pythonは起動時に SIGPIPE と SIGXFSZ を無視する。
        crate::r4g::process::set_disposition(libc::SIGXFSZ, Disposition::Ignore).unwrap();
        let env = mapping(&[
            ("PATH", b"/usr/bin:/bin"),
            ("B", b"2"),
            ("A", b"1"),
            ("LC_ALL", b"C"),
        ]);
        let mut text = Vec::new();
        for probe in &probes() {
            let result =
                python_run(&words(probe), &env, Duration::from_secs(30), &mut never).unwrap();
            text.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            text.extend_from_slice(&result.stdout);
            text.push(0);
            text.extend_from_slice(&result.stderr);
            text.push(0);
        }
        std::fs::write(&report, text).unwrap();
        let kind = TEST_LAST_CLOSE.load(Ordering::SeqCst);
        std::fs::write(report.with_extension("close"), kind.to_string()).unwrap();
    }

    #[test]
    fn run_matches_subprocess_for_fds_signals_env_and_argv() {
        let tree = Tree::new("python-scenarios");
        let joined: Vec<String> = probes().iter().map(|probe| probe.join("\x1f")).collect();
        for (launcher, action) in [
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"], "python"),
            (["SIG_IGN", "SIG_IGN", "SIG_DFL", "1", "1"], "python"),
            (["SIG_DFL", "SIG_IGN", "SIG_IGN", "1", "0"], "python"),
            (
                ["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"],
                "python-close-1",
            ),
            (
                ["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"],
                "python-close-2",
            ),
        ] {
            let oracle = tree
                .0
                .join(format!("oracle-{}-{action}", launcher.join("-")));
            let ours = tree.0.join(format!("ours-{}-{action}", launcher.join("-")));
            let output = Std::new(which("python3"))
                .args(["-I", "-c", LAUNCHER])
                .args(launcher)
                .arg(which("python3"))
                .args(["-I", "-c", PYTHON_ORACLE])
                .arg(&oracle)
                .args(&joined)
                .output()
                .unwrap();
            assert!(output.status.success(), "{output:?}");
            launch_child(&launcher, action, &ours);
            let expected =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&oracle).unwrap()));
            let actual =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&ours).unwrap()));
            assert_eq!(actual, expected, "{launcher:?} {action}");
            // 切替えが効いて、意図した閉じ方を通った(Mac は close_range が無く、いつも列挙)。
            let kind = std::fs::read_to_string(ours.with_extension("close")).unwrap();
            let expected_kind = match action {
                "python-close-1" => "2",
                "python-close-2" => "3",
                _ if cfg!(target_os = "linux") => "1",
                _ => "2",
            };
            assert_eq!(kind, expected_kind, "{action}");
            // 調べ方が空振りしていない(fd 7 を渡しても子には無い・環境の順・終了値)。
            let text = actual;
            assert!(text.starts_with("0\0"), "{text}");
            assert!(!text.contains("\n7\n"), "{text}");
            assert!(
                text.contains("PATH=/usr/bin:/bin\nB=2\nA=1\nLC_ALL=C\n"),
                "{text}"
            );
            if launcher[2] == "SIG_DFL" || !cfg!(target_os = "linux") {
                assert!(text.contains("3\0out\n\0err\n\0-15\0\0\0"), "{text}");
            } else {
                assert!(
                    text.contains(concat!("0\0out\n\0err\n\0", "0\0\0\0")),
                    "{text}"
                );
            }
        }
    }

    #[test]
    fn run_reports_the_same_exec_errno_as_subprocess() {
        let tree = Tree::new("exec-errno");
        std::fs::create_dir_all(tree.0.join("d_dir/prog")).unwrap();
        tree.file("d_noexec/prog", b"#!/bin/sh\necho noexec\n", 0o644);
        tree.file("d_exec/prog", b"#!/bin/sh\necho ran\n", 0o755);
        tree.file("d_noshebang/prog", b"\x7fELF\x00garbage", 0o755);
        tree.file("plain", b"", 0o644);
        let dir = |name: &str| String::from_utf8(tree.bytes(name)).unwrap();
        let cases = [
            format!("{}:{}", dir("d_dir"), dir("d_exec")),
            format!("{}:{}", dir("d_noexec"), dir("d_exec")),
            dir("d_noexec"),
            format!("{}:{}", dir("d_dir"), dir("missing")),
            format!("{}:{}", dir("missing"), dir("plain")),
            format!("{}:{}", dir("plain"), dir("missing")),
            dir("d_noshebang"),
            dir("missing"),
        ];
        let script = "import os, subprocess, sys\nfor path in sys.argv[1:]:\n    try:\n        r = subprocess.run(['prog'], env={'PATH': path}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n        sys.stdout.write('ok %d %r\\n' % (r.returncode, r.stdout))\n    except OSError as e:\n        sys.stdout.write('err %d %r\\n' % (e.errno, e.filename))\n";
        let args: Vec<&[u8]> = cases.iter().map(|case| case.as_bytes()).collect();
        let expected = String::from_utf8(python(script, &args, b"")).unwrap();
        let mut ours = String::new();
        for case in &cases {
            let env = mapping(&[("PATH", case.as_bytes())]);
            match python_run(
                &[b"prog".to_vec()],
                &env,
                Duration::from_secs(30),
                &mut never,
            ) {
                Ok(done) => ours.push_str(&format!(
                    "ok {} {}\n",
                    done.returncode,
                    bytes_repr(&done.stdout)
                )),
                Err(RunError::Spawn(SpawnError::Child(failure))) => {
                    assert_eq!(failure.stage, ExecStage::Exec);
                    ours.push_str(&format!("err {} 'prog'\n", failure.errno.raw_os_error()));
                }
                Err(other) => panic!("{other:?}"),
            }
        }
        assert_eq!(ours, expected);
        // 空振りしていない: 成功・EACCES・ENOENT・ENOTDIR・ENOEXEC がそろう。
        for errno in [13, 2, 20, 8] {
            assert!(expected.contains(&format!("err {errno} ")), "{expected}");
        }
        assert!(expected.contains("ok 0 b'ran\\n'"), "{expected}");
    }

    #[test]
    fn run_value_errors_precede_the_fork() {
        let mut env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        assert_eq!(
            python_run(
                &[b"tr\0ue".to_vec()],
                &env,
                Duration::from_secs(5),
                &mut never
            ),
            Err(RunError::Spawn(SpawnError::Value(ValueError::EmbeddedNull)))
        );
        env.insert(b"BAD=NAME", b"1");
        assert_eq!(
            python_run(
                &[b"true".to_vec()],
                &env,
                Duration::from_secs(5),
                &mut never
            ),
            Err(RunError::Spawn(SpawnError::Value(
                ValueError::IllegalEnvironmentName
            )))
        );
        // 生の環境(env=None)は名前を確かめない。引数の NUL は同じく ValueError。
        let entries = [b"PATH=/usr/bin:/bin".to_vec(), b"BAD=NAME=1".to_vec()];
        let inherit = |args: &[Vec<u8>]| {
            run(
                &Command {
                    args,
                    env: Environment::Inherit(&entries),
                    input: None,
                    timeout: None,
                },
                &mut never,
            )
        };
        assert_eq!(inherit(&[b"true".to_vec()]).unwrap().returncode, 0);
        assert_eq!(
            inherit(&[b"true".to_vec(), b"a\0b".to_vec()]),
            Err(RunError::Spawn(SpawnError::Value(ValueError::EmbeddedNull)))
        );
    }

    #[test]
    fn run_timeout_stages_match_subprocess() {
        let cases = [
            "sleep 4",
            "exec >&- 2>&-; sleep 4",
            "sleep 3 & echo started",
        ];
        let script = "import subprocess, sys\nfor case in sys.argv[1:]:\n    try:\n        subprocess.run(['sh', '-c', case], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1.0)\n        print('done')\n    except subprocess.TimeoutExpired as e:\n        print('reading' if e.timeout == 1.0 else 'waiting', repr(e.output))\n";
        let args: Vec<&[u8]> = cases.iter().map(|case| case.as_bytes()).collect();
        let expected = String::from_utf8(python(script, &args, b"")).unwrap();
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        let mut ours = String::new();
        for case in cases {
            let args = words(&["sh", "-c", case]);
            let started = Instant::now();
            let result = python_run(&args, &env, Duration::from_secs(1), &mut never);
            // 期限の後は孫が持つpipeを待たない。
            assert!(started.elapsed() < Duration::from_millis(2000), "{case}");
            match result {
                Err(RunError::Timeout { stage, stdout, .. }) => {
                    let output = if stdout.is_empty() {
                        "None".to_string()
                    } else {
                        format!(
                            "b'{}'",
                            String::from_utf8(stdout).unwrap().replace('\n', "\\n")
                        )
                    };
                    match stage {
                        TimeoutStage::Reading => ours.push_str(&format!("reading {output}\n")),
                        TimeoutStage::Waiting { remaining_seconds } => {
                            assert!(remaining_seconds > 0.0 && remaining_seconds <= 1.0);
                            ours.push_str(&format!("waiting {output}\n"));
                        }
                    }
                }
                other => panic!("{other:?}"),
            }
        }
        assert_eq!(ours, expected);
        assert_eq!(
            expected,
            "reading None\nwaiting None\nreading b'started\\n'\n"
        );
    }

    static INTERRUPTED: AtomicBool = AtomicBool::new(false);

    extern "C" fn record_interrupt(_: c_int) {
        INTERRUPTED.store(true, Ordering::SeqCst);
    }

    /// 待っているスレッドへだけ信号を送り、poll などを EINTR で戻す。信号は SIGURG にする(信号の扱いは
    /// プロセスで 1 つなので、同じ crate の R4G の検査が使う SIGUSR2・SIGUSR1 と重ねない)。
    // pthread_t の整数型は Linux と Mac で違う。
    #[allow(clippy::unnecessary_cast)]
    fn interrupt_later(thread: libc::pthread_t, after: Duration) -> std::thread::JoinHandle<()> {
        let thread = thread as usize;
        std::thread::spawn(move || {
            std::thread::sleep(after);
            // SAFETY: 生きているテストのスレッドへ、関数を登録した信号を送る。
            unsafe { libc::pthread_kill(thread as libc::pthread_t, libc::SIGURG) };
        })
    }

    fn install_record_interrupt() {
        // SAFETY: SA_RESTART を付けず、記録だけをする関数を登録する。
        unsafe {
            let mut action: libc::sigaction = std::mem::zeroed();
            action.sa_sigaction = record_interrupt as extern "C" fn(c_int) as libc::sighandler_t;
            assert_eq!(
                libc::sigaction(libc::SIGURG, &action, std::ptr::null_mut()),
                0
            );
        }
    }

    /// 割込みの検査は SIGURG の印を共有するので、1 本ずつ流す。
    static INTERRUPT_TESTS: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[test]
    fn interrupts_follow_the_keyboard_interrupt_flow_only_when_requested() {
        let _serial = INTERRUPT_TESTS.lock().unwrap_or_else(|e| e.into_inner());
        install_record_interrupt();
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        // SAFETY: 自分のスレッドの識別子を読むだけである。
        let me = unsafe { libc::pthread_self() };
        // 割込みを求めない中断は、読取りを続ける。
        let args = words(&["sh", "-c", "sleep 0.5; echo done"]);
        let sender = interrupt_later(me, Duration::from_millis(100));
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || false);
        sender.join().unwrap();
        assert_eq!(
            result,
            Ok(Completed {
                returncode: 0,
                stdout: b"done\n".to_vec(),
                stderr: Vec::new()
            })
        );
        // 割込みを求める中断は、0.25 秒まで待ってから SIGKILL を送り、回収せずに返す。
        INTERRUPTED.store(false, Ordering::SeqCst);
        let args = words(&["sleep", "5"]);
        let sender = interrupt_later(me, Duration::from_millis(100));
        let started = Instant::now();
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || {
            INTERRUPTED.swap(false, Ordering::SeqCst)
        });
        sender.join().unwrap();
        assert_eq!(result, Err(RunError::Interrupted));
        let elapsed = started.elapsed();
        assert!(
            elapsed >= Duration::from_millis(300) && elapsed < Duration::from_secs(2),
            "{elapsed:?}"
        );
        // poll の前に届いていた信号(印が立っている)も、待つ前の確かめで取りこぼさない。
        // 印は1回だけ真を返して消えるので、その後の0.25秒の待ちは打ち切られない。
        INTERRUPTED.store(true, Ordering::SeqCst);
        let mut calls = 0;
        let started = Instant::now();
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || {
            calls += 1;
            INTERRUPTED.swap(false, Ordering::SeqCst)
        });
        assert_eq!(result, Err(RunError::Interrupted));
        let elapsed = started.elapsed();
        assert!(
            elapsed >= Duration::from_millis(240) && elapsed < Duration::from_secs(2),
            "{elapsed:?}"
        );
        assert!(calls > 1, "{calls}");
    }

    // ------------------------------------------------------------ Task 3.1b の 3 点

    /// 本文のパイプ: 旧 `subprocess.run(input=…)` と同じ結果(全部を読む子・途中で閉じる子・空の本文)。
    /// 書込みは `PIPE_BUF` バイトずつ。
    #[test]
    fn input_pipe_matches_subprocess_and_writes_pipe_buf_chunks() {
        let script = "import subprocess, sys\ndata = sys.stdin.buffer.read()\nfor case in sys.argv[1:]:\n    body = b'' if case.endswith('#empty') else data\n    r = subprocess.run(['sh', '-c', case], input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={'PATH': '/usr/bin:/bin'}, timeout=30)\n    sys.stdout.buffer.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";
        let body: Vec<u8> = (0..100_000u32).map(|i| (i % 251) as u8).collect();
        let cases = [
            "cat",
            "wc -c",
            "exec 0<&-; echo closed",
            "head -c 10",
            "cat #empty",
            "wc -c #empty",
        ];
        let args: Vec<&[u8]> = cases.iter().map(|case| case.as_bytes()).collect();
        let expected = python(script, &args, &body);
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        let mut ours = Vec::new();
        for case in cases {
            let input: &[u8] = if case.ends_with("#empty") { b"" } else { &body };
            let result = run(
                &Command {
                    args: &words(&["sh", "-c", case]),
                    env: Environment::Mapping(&env),
                    input: Some(input),
                    timeout: Some(Duration::from_secs(30)),
                },
                &mut never,
            )
            .unwrap();
            ours.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            ours.extend_from_slice(&result.stdout);
            ours.push(0);
            ours.extend_from_slice(&result.stderr);
            ours.push(0);
            let writes = TEST_WRITES.with_borrow(Vec::clone);
            match case {
                // 全部を読む子: 各回は PIPE_BUF(最後だけ残り)。
                "cat" | "wc -c" => {
                    assert_eq!(writes.iter().sum::<usize>(), body.len(), "{case}");
                    assert!(
                        writes.iter().all(|count| *count <= libc::PIPE_BUF),
                        "{case}"
                    );
                    assert_eq!(writes.len(), body.len().div_ceil(libc::PIPE_BUF), "{case}");
                }
                // 空の本文は書かずに閉じる。
                "cat #empty" | "wc -c #empty" => assert!(writes.is_empty(), "{case}"),
                _ => {}
            }
        }
        assert_eq!(ours, expected);
        // 空振りしていない: 全部が届き、閉じた子でも止まらない。
        let text = String::from_utf8_lossy(&expected);
        assert!(text.contains("100000"), "{text}");
        assert!(text.contains("closed"), "{text}");
    }

    /// 時間の上限なし: 孫が出力を持ち続ける間は待ち続け、割込みでは 0.25 秒待って SIGKILL を送る。
    #[test]
    fn no_timeout_waits_for_grandchildren_and_follows_the_interrupt_flow() {
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        let started = Instant::now();
        let result = run(
            &Command {
                args: &words(&["sh", "-c", "sleep 1.2 & echo started"]),
                env: Environment::Mapping(&env),
                input: None,
                timeout: None,
            },
            &mut never,
        );
        let elapsed = started.elapsed();
        assert_eq!(
            result,
            Ok(Completed {
                returncode: 0,
                stdout: b"started\n".to_vec(),
                stderr: Vec::new()
            })
        );
        assert!(elapsed >= Duration::from_millis(1100), "{elapsed:?}");
        let _serial = INTERRUPT_TESTS.lock().unwrap_or_else(|e| e.into_inner());
        install_record_interrupt();
        // SAFETY: 自分のスレッドの識別子を読むだけである。
        let me = unsafe { libc::pthread_self() };
        for script in ["sleep 5", "exec >&- 2>&-; sleep 5"] {
            INTERRUPTED.store(false, Ordering::SeqCst);
            let sender = interrupt_later(me, Duration::from_millis(100));
            let started = Instant::now();
            let result = run(
                &Command {
                    args: &words(&["sh", "-c", script]),
                    env: Environment::Mapping(&env),
                    input: None,
                    timeout: None,
                },
                &mut || INTERRUPTED.swap(false, Ordering::SeqCst),
            );
            sender.join().unwrap();
            assert_eq!(result, Err(RunError::Interrupted), "{script}");
            let elapsed = started.elapsed();
            assert!(
                elapsed >= Duration::from_millis(300) && elapsed < Duration::from_secs(2),
                "{script}: {elapsed:?}"
            );
        }
    }

    /// 生の環境: 旧 `subprocess.run(env=None)` と同じく、項目をそのまま渡し(重複・`=` の無い項目・
    /// `=` で始まる項目を残す)、実行ファイルは `os.environ` の `PATH`(最初の値)で探す。
    #[test]
    fn inherited_environment_is_passed_as_is() {
        let tree = Tree::new("inherit");
        tree.file("bin1/prog", b"#!/bin/sh\necho one\n", 0o755);
        tree.file("bin2/prog", b"#!/bin/sh\necho two\n", 0o755);
        let path1 = [b"PATH=".as_slice(), &tree.bytes("bin1"), b":/usr/bin:/bin"].concat();
        let path2 = [b"PATH=".as_slice(), &tree.bytes("bin2"), b":/usr/bin:/bin"].concat();
        let entries = vec![
            path1,
            b"A=1".to_vec(),
            b"A=2".to_vec(),
            b"no-equals".to_vec(),
            b"=leading".to_vec(),
            b"C=x=y".to_vec(),
            b"raw\xff=\xfe".to_vec(),
            path2,
        ];
        // 旧 Python を同じ生の環境で起動し(R4G の bash_spawn は生の項目を渡す)、env=None の子の
        // 環境(/proc/self/environ か env の出力)と、選ばれた prog を書かせる。
        let report = tree.0.join("report");
        let python3 = which("python3").as_os_str().as_bytes().to_vec();
        let script = b"import subprocess, sys\nout = open(sys.argv[1], 'wb')\nprobes = [['prog']]\nif sys.platform.startswith('linux'):\n    probes.append([sys.executable, '-I', '-c', 'import os,sys; sys.stdout.buffer.write(os.read(os.open(\"/proc/self/environ\", 0), 1 << 20))'])\nfor args in probes:\n    r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0')\n".to_vec();
        let mut launch_env = entries.clone();
        launch_env.push(b"LC_ALL=C.UTF-8".to_vec());
        let result = run(
            &Command {
                args: &[
                    python3.clone(),
                    b"-I".to_vec(),
                    b"-c".to_vec(),
                    script,
                    report.as_os_str().as_bytes().to_vec(),
                ],
                env: Environment::Inherit(&launch_env),
                input: None,
                timeout: Some(Duration::from_secs(30)),
            },
            &mut never,
        )
        .unwrap();
        assert_eq!(result.returncode, 0, "{result:?}");
        let expected = std::fs::read(&report).unwrap();
        let mut ours = Vec::new();
        let mut probes = vec![words(&["prog"])];
        if cfg!(target_os = "linux") {
            probes.push(vec![
                python3.clone(),
                b"-I".to_vec(),
                b"-c".to_vec(),
                b"import os,sys; sys.stdout.buffer.write(os.read(os.open(\"/proc/self/environ\", 0), 1 << 20))".to_vec(),
            ]);
        }
        for args in &probes {
            let done = run(
                &Command {
                    args,
                    env: Environment::Inherit(&launch_env),
                    input: None,
                    timeout: None,
                },
                &mut never,
            )
            .unwrap();
            ours.extend_from_slice(format!("{}\0", done.returncode).as_bytes());
            ours.extend_from_slice(&done.stdout);
            ours.push(0);
        }
        // 旧 Python の子は、Python が起動の時に足す物(LC_CTYPE の書き換えは LC_ALL があるので無い)を除けば同じ。
        assert_eq!(
            String::from_utf8_lossy(&ours),
            String::from_utf8_lossy(&expected)
        );
        assert!(ours.starts_with(b"0\0one\n\0"), "{ours:?}");
        if cfg!(target_os = "linux") {
            let mut wanted = Vec::new();
            for entry in &launch_env {
                wanted.extend_from_slice(entry);
                wanted.push(0);
            }
            assert!(
                ours.windows(wanted.len()).any(|window| window == wanted),
                "{ours:?}"
            );
        }
    }
}
