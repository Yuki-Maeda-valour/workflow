//! R4V(#590)専用の OS 部品。`review-guard` の事前検査の子の起動と、フォルダの一覧([`Listing`])を持つ。
//!
//! 事前検査の子の起動: 旧版は `subprocess.run(["bash", …], stdout=PIPE, stderr=PIPE, timeout=120)` で子を動かす。ここでは、呼出元が
//! 控えた自分の実行ファイルを、決めた `argv` で直接の子にする。
//! - 作業場所・標準入力・環境は受け継ぐ。3 番以上の記述子は渡さない。`SIGPIPE`・`SIGXFSZ` は既定へ戻し、
//!   信号の止め方(mask)は親と同じにする。
//! - 実行するのは渡されたパスだけ。`PATH` を探さず、`execvp` のようにシェルへ切り替えることもない。
//! - 時間切れと `SIGINT` の流れは、R4N の `publish_guard::run` と同じ順(旧 `subprocess.run`)。
//! - 子を回収した後は、その番号へ信号を送らない([`Direct::kill`])。回収できない子は、成功にしない。
use rustix::event::{PollFd, PollFlags, Timespec, poll};
use rustix::fs::{Dir, SeekFrom, seek};
use rustix::io::Errno;
use std::ffi::{CString, OsStr};
use std::io;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd, RawFd};
use std::os::raw::c_char;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

/// 旧 `Popen._sigint_wait_secs`。
const SIGINT_WAIT: Duration = Duration::from_millis(250);

/// 終わった子の結果。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Finished {
    /// 終了値。信号で終わった子は負の数(旧 `Popen.returncode`)。
    pub returncode: i32,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

/// 子の結果を得られなかった理由。
#[derive(Debug)]
pub enum Failure {
    /// 起動できなかった。
    Spawn(io::Error),
    /// 上限を過ぎた。直接の子は止めて回収した(孫は止めない)。
    Timeout,
    /// `SIGINT` を受けた。直接の子は、最大 0.25 秒待ってから止めた。
    Interrupted,
    /// 出力の読取りか、子の回収に失敗した。
    Os(io::Error),
}

/// 起動した直接の子。回収したかどうかと、信号の送信を、1 か所で管理する。
struct Direct {
    child: std::process::Child,
    returncode: Option<i32>,
}

impl Direct {
    /// 待たずに回収を試みる。回収できない子(`ECHILD`)は誤りのまま返す。
    fn poll(&mut self) -> io::Result<Option<i32>> {
        if self.returncode.is_none() {
            self.returncode = self.child.try_wait()?.map(|status| {
                status
                    .code()
                    .unwrap_or_else(|| -status.signal().unwrap_or(0))
            });
        }
        Ok(self.returncode)
    }

    /// まだ動いている子だけへ `SIGKILL` を送る。戻り値は、送ったか。
    fn kill(&mut self) -> io::Result<bool> {
        if self.poll()?.is_some() {
            return Ok(false);
        }
        // `poll` が「動いている」と答えた、まだ回収していない自分の子の番号にだけ送る。
        self.child.kill()?;
        Ok(true)
    }

    /// 旧 `Popen._wait(timeout)`。期限が `None` なら終わるまで待つ。
    fn wait(
        &mut self,
        deadline: Option<Instant>,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> io::Result<Waited> {
        let mut delay = Duration::from_micros(500);
        loop {
            if let Some(code) = self.poll()? {
                return Ok(Waited::Done(code));
            }
            let left = deadline.map(|at| at.saturating_duration_since(Instant::now()));
            if left == Some(Duration::ZERO) {
                return Ok(Waited::Timeout);
            }
            delay = (delay * 2).min(Duration::from_millis(50));
            if interrupted() {
                return Ok(Waited::Interrupted);
            }
            sleep(left.map_or(delay, |left| delay.min(left)));
            if interrupted() {
                return Ok(Waited::Interrupted);
            }
        }
    }

    /// `SIGINT` の後: 最大 0.25 秒待つ。`kill` なら、終わっていない子を止める。回収はしない。
    fn after_interrupt(
        &mut self,
        deadline: Option<Instant>,
        kill: bool,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Failure {
        let grace = Instant::now() + SIGINT_WAIT;
        let until = deadline.map_or(grace, |at| at.min(grace));
        let _ = self.wait(Some(until), interrupted);
        if kill {
            let _ = self.kill();
        }
        Failure::Interrupted
    }

    /// 止めて回収する。`failure` は、回収まで済んだときの理由。
    fn stop(&mut self, failure: Failure, interrupted: &mut dyn FnMut() -> bool) -> Failure {
        if let Err(error) = self.kill() {
            return Failure::Os(error);
        }
        match self.wait(None, interrupted) {
            Ok(Waited::Interrupted) => self.after_interrupt(None, false, interrupted),
            Ok(_) => failure,
            Err(error) => Failure::Os(error),
        }
    }
}

enum Waited {
    Done(i32),
    Timeout,
    Interrupted,
}

/// 信号で中断できる眠り。
fn sleep(duration: Duration) {
    let timeout = Timespec::try_from(duration).expect("短い時間");
    let _ = poll(&mut [], Some(&timeout));
}

/// 開いている 3 番以上の記述子。一覧を読めなければ、上限までの全部(旧 Python の `close_fds=True` と同じ考え方)。
fn inherited_descriptors() -> Vec<RawFd> {
    let directory = if cfg!(target_os = "linux") {
        "/proc/self/fd"
    } else {
        "/dev/fd"
    };
    if let Ok(entries) = std::fs::read_dir(directory) {
        let names: Result<Vec<_>, _> = entries.map(|entry| entry.map(|e| e.file_name())).collect();
        if let Ok(names) = names {
            return names
                .iter()
                .filter_map(|name| name.to_str()?.parse().ok())
                .filter(|&fd| fd > 2)
                .collect();
        }
    }
    // SAFETY: 設定値を読むだけである。
    let limit = unsafe { libc::sysconf(libc::_SC_OPEN_MAX) };
    let limit = if limit < 0 { 256 } else { limit };
    (3..RawFd::try_from(limit).unwrap_or(RawFd::MAX)).collect()
}

/// 子の信号の扱いと記述子を整えて、`path` を実行する。戻るのは失敗したときだけ。
///
/// # Safety
///
/// `fork` の後の子の中でだけ呼ぶ。`argv` は NULL で終わる、有効な文字列の並び。
unsafe fn become_child(
    path: &CString,
    argv: &[*const c_char],
    descriptors: &[RawFd],
    mask: &libc::sigset_t,
) -> io::Error {
    for &fd in descriptors {
        // SAFETY: 番号へ「実行のときに閉じる」印を付けるだけ。閉じた番号の失敗は無視してよい。
        unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
    }
    for signal in [libc::SIGPIPE, libc::SIGXFSZ] {
        // SAFETY: 既定の扱いへ戻すだけである。
        unsafe { libc::signal(signal, libc::SIG_DFL) };
    }
    // SAFETY: 親の mask の控えと、NULL で終わる引数を渡す。環境は親のものを使う。
    unsafe {
        if libc::sigprocmask(libc::SIG_SETMASK, mask, std::ptr::null_mut()) == 0 {
            libc::execv(path.as_ptr(), argv.as_ptr());
        }
    }
    io::Error::last_os_error()
}

fn c_string(value: &[u8]) -> io::Result<CString> {
    CString::new(value).map_err(|_| io::Error::from_raw_os_error(libc::EINVAL))
}

/// `argv` は `argv[0]` から始まる。
fn spawn(path: &[u8], argv: &[Vec<u8>]) -> io::Result<std::process::Child> {
    let program = c_string(path)?;
    let strings: Vec<CString> = argv
        .iter()
        .map(|arg| c_string(arg))
        .collect::<Result<_, _>>()?;
    let descriptors = inherited_descriptors();
    // SAFETY: zeroed の sigset_t は、出力先として有効である。
    let mut mask: libc::sigset_t = unsafe { std::mem::zeroed() };
    // SAFETY: 今の mask を読むだけである。
    if unsafe { libc::sigprocmask(libc::SIG_SETMASK, std::ptr::null(), &mut mask) } != 0 {
        return Err(io::Error::last_os_error());
    }
    // `Command` の側の実行(`execvp`)までは進まない。引数は、閉包の中の物を使う。
    let mut command = Command::new(OsStr::from_bytes(path));
    command
        .stdin(Stdio::inherit())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut pointers: Vec<usize> = strings.iter().map(|arg| arg.as_ptr() as usize).collect();
    pointers.push(0);
    let run = move || {
        // SAFETY: `pointers` は、この閉包が持つ `strings` の番地と末尾の 0。`usize` と番地は同じ大きさと並び。
        let argv =
            unsafe { std::slice::from_raw_parts(pointers.as_ptr().cast(), strings.len() + 1) };
        // SAFETY: `pre_exec` の閉包は、`fork` の後の子の中でだけ動く。
        Err(unsafe { become_child(&program, argv, &descriptors, &mask) })
    };
    // SAFETY: 閉包は、確保もロックもせず、async-signal-safe の呼出しだけで進む。
    unsafe { command.pre_exec(run) };
    command.spawn()
}

enum Exchange {
    Done,
    Timeout,
    Interrupted,
    Os(io::Error),
}

/// 2 つの出力を、両方が閉じるまで読む(孫が持っていれば、孫が閉じるまで)。
fn exchange(
    streams: &mut [Option<OwnedFd>; 2],
    outputs: &mut [Vec<u8>; 2],
    deadline: Instant,
    interrupted: &mut dyn FnMut() -> bool,
) -> Exchange {
    while streams.iter().any(Option::is_some) {
        if interrupted() {
            return Exchange::Interrupted;
        }
        let left = deadline.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Exchange::Timeout;
        }
        let timeout = Timespec::try_from(left).unwrap_or(Timespec {
            tv_sec: i64::MAX,
            tv_nsec: 0,
        });
        let mut ready = [false; 2];
        {
            let mut indices = Vec::with_capacity(2);
            let mut fds = Vec::with_capacity(2);
            for (index, stream) in streams.iter().enumerate() {
                if let Some(stream) = stream {
                    indices.push(index);
                    fds.push(PollFd::from_borrowed_fd(stream.as_fd(), PollFlags::IN));
                }
            }
            match poll(&mut fds, Some(&timeout)) {
                Ok(_) => {}
                Err(Errno::INTR) => continue,
                Err(error) => return Exchange::Os(error.into()),
            }
            for (fd, index) in fds.iter().zip(indices) {
                ready[index] = !fd.revents().is_empty();
            }
        }
        for index in 0..2 {
            let Some(stream) = streams[index].as_ref().filter(|_| ready[index]) else {
                continue;
            };
            let mut buffer = [0; 32768];
            match rustix::io::read(stream, &mut buffer) {
                Ok(0) => streams[index] = None,
                Ok(count) => outputs[index].extend_from_slice(&buffer[..count]),
                Err(Errno::INTR) => {}
                Err(error) => return Exchange::Os(error.into()),
            }
        }
    }
    Exchange::Done
}

/// `path` を `argv` で動かし、終わりと両方の出力を待つ。
///
/// `interrupted` は、`SIGINT` を受けた印を読んで消す関数。待つ前と、待ちが中断した後に呼ぶ。
pub fn run(
    path: &[u8],
    argv: &[Vec<u8>],
    timeout: Duration,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Finished, Failure> {
    let mut child = spawn(path, argv).map_err(Failure::Spawn)?;
    let deadline = Instant::now() + timeout;
    let mut streams = [
        child.stdout.take().map(OwnedFd::from),
        child.stderr.take().map(OwnedFd::from),
    ];
    let mut outputs = [Vec::new(), Vec::new()];
    let mut child = Direct {
        child,
        returncode: None,
    };
    match exchange(&mut streams, &mut outputs, deadline, interrupted) {
        Exchange::Done => {}
        Exchange::Timeout => return Err(child.stop(Failure::Timeout, interrupted)),
        Exchange::Interrupted => {
            return Err(child.after_interrupt(Some(deadline), true, interrupted));
        }
        Exchange::Os(error) => return Err(child.stop(Failure::Os(error), interrupted)),
    }
    let [stdout, stderr] = outputs;
    match child.wait(Some(deadline), interrupted) {
        Ok(Waited::Done(returncode)) => Ok(Finished {
            returncode,
            stdout,
            stderr,
        }),
        Ok(Waited::Timeout) => Err(child.stop(Failure::Timeout, interrupted)),
        Ok(Waited::Interrupted) => Err(child.after_interrupt(Some(deadline), true, interrupted)),
        Err(error) => Err(child.stop(Failure::Os(error), interrupted)),
    }
}

fn os_error(code: Errno) -> io::Error {
    io::Error::from_raw_os_error(code.raw_os_error())
}

/// 開いたフォルダの名前の一覧。旧 `os.scandir(fd)` の「開く」と「読む」を分けた形。
///
/// 読み方は S2E の `environment_guard::scan_dir` と同じ(複製した fd で開く・`.` と `..` は渡さない・順序は OS が
/// 返した順・終わったら失敗でも位置を先頭へ戻す)。あちらは開いてすぐ読むので、間に変化を起こす比較に使えない。
/// 同じ関数のまとめ(#615)の対象。
///
/// 中身を読む時点は OS で違う。Linux の [`Listing::open`] は読まない。Mac の `fdopendir` は、最初の一塊を読む。
pub struct Listing<'fd> {
    fd: BorrowedFd<'fd>,
    dir: Option<Dir>,
}

impl<'fd> Listing<'fd> {
    /// fd を複製して `fdopendir` する。
    pub fn open(fd: BorrowedFd<'fd>) -> io::Result<Self> {
        let dir = Some(Self::start(fd)?);
        Ok(Self { fd, dir })
    }

    fn start(fd: BorrowedFd<'_>) -> io::Result<Dir> {
        let duplicate = rustix::io::fcntl_dupfd_cloexec(fd, 0).map_err(os_error)?;
        Dir::new(duplicate).map_err(os_error)
    }

    /// 名前をすべて読む。2 回目からは、開き直して先頭から読む(`EINTR` で呼び直されても、途中までの一覧を
    /// 全部と取り違えない)。
    pub fn read(&mut self) -> io::Result<Vec<Vec<u8>>> {
        if self.dir.is_none() {
            self.dir = Some(Self::start(self.fd)?);
        }
        let result = self.rest();
        self.close();
        result
    }

    fn rest(&mut self) -> io::Result<Vec<Vec<u8>>> {
        let mut names = Vec::new();
        while let Some(entry) = self.dir.as_mut().and_then(Dir::read) {
            let entry = entry.map_err(os_error)?;
            let name = entry.file_name().to_bytes();
            if name != b"." && name != b".." {
                names.push(name.to_vec());
            }
        }
        Ok(names)
    }

    /// 複製した fd は位置を共有する。旧 `ScandirIterator_closedir` の `rewinddir` と同じく、先頭へ戻す
    /// (失敗は旧版も無視する)。
    fn close(&mut self) {
        if self.dir.take().is_some() {
            let _ = seek(self.fd, SeekFrom::Start(0));
        }
    }
}

impl Drop for Listing<'_> {
    fn drop(&mut self) {
        self.close();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_listing_reads_after_the_open_and_always_rewinds() {
        let root = std::env::temp_dir().join(format!("r4v-listing-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        for name in ["a", ".hidden", "c"] {
            std::fs::write(root.join(name), b"").unwrap();
        }
        let held = std::fs::File::open(&root).unwrap();
        let sorted = |listing: &mut Listing<'_>| {
            let mut names = listing.read().unwrap();
            names.sort_unstable();
            names
        };
        let first: [&[u8]; 3] = [b".hidden", b"a", b"c"];
        // 読まずに捨てても、次の一覧は全部を返す。
        drop(Listing::open(held.as_fd()).unwrap());
        let mut listing = Listing::open(held.as_fd()).unwrap();
        assert_eq!(sorted(&mut listing), first);
        // 開いた後に足した名前。Linux は読む時に見え、Mac は開いた時に読み終えているので見えない。
        let mut listing = Listing::open(held.as_fd()).unwrap();
        std::fs::write(root.join("d"), b"").unwrap();
        let late = sorted(&mut listing).contains(&b"d".to_vec());
        assert_eq!(late, !cfg!(target_os = "macos"));
        // 読み直しと、同じ fd からの次の一覧は、途中からでなく全部を返す。
        assert_eq!(sorted(&mut listing).len(), 4);
        assert_eq!(sorted(&mut Listing::open(held.as_fd()).unwrap()).len(), 4);
        // フォルダでない fd は、Mac では開く所、Linux では読む所で失敗する。
        let file = std::fs::File::open(root.join("a")).unwrap();
        let (at_open, error) = match Listing::open(file.as_fd()) {
            Ok(mut listing) => (false, listing.read().unwrap_err()),
            Err(error) => (true, error),
        };
        assert_eq!(at_open, cfg!(target_os = "macos"));
        assert_eq!(error.raw_os_error(), Some(libc::ENOTDIR));
        std::fs::remove_dir_all(&root).unwrap();
    }

    fn shell(script: &str, timeout: Duration) -> Result<Finished, Failure> {
        let argv = ["fixed-name", "-c", script].map(|arg| arg.as_bytes().to_vec());
        run(b"/bin/sh", &argv, timeout, &mut || false)
    }

    const LONG: Duration = Duration::from_secs(60);

    #[test]
    fn the_child_gets_the_given_argv_and_both_outputs_are_kept() {
        let done = shell("echo \"$0\"; echo err >&2; exit 7", LONG).unwrap();
        assert_eq!(
            done,
            Finished {
                returncode: 7,
                stdout: b"fixed-name\n".to_vec(),
                stderr: b"err\n".to_vec(),
            }
        );
        assert_eq!(shell("kill -9 $$", LONG).unwrap().returncode, -9);
    }

    #[test]
    fn a_large_output_does_not_block_and_the_time_limit_stops_the_child() {
        let done = shell(
            "head -c 300000 /dev/zero; head -c 300000 /dev/zero >&2",
            LONG,
        )
        .unwrap();
        assert_eq!((done.stdout.len(), done.stderr.len()), (300_000, 300_000));
        let started = Instant::now();
        let failure = shell("exec sleep 60", Duration::from_millis(200)).unwrap_err();
        assert!(matches!(failure, Failure::Timeout), "{failure:?}");
        // 出力を閉じてから動き続ける子も、上限で止まる。
        let failure = shell("exec sleep 60 >&- 2>&-", Duration::from_millis(200)).unwrap_err();
        assert!(matches!(failure, Failure::Timeout), "{failure:?}");
        assert!(started.elapsed() < Duration::from_secs(30));
    }

    #[test]
    fn a_missing_or_unrunnable_file_is_a_spawn_failure_and_never_a_shell_fallback() {
        let argv = [b"x".to_vec()];
        let failure = run(b"/nonexistent/r4v", &argv, LONG, &mut || false).unwrap_err();
        assert!(matches!(&failure, Failure::Spawn(e) if e.raw_os_error() == Some(libc::ENOENT)));
        // 実行の印があって先頭の行が無いファイルを、シェルで動かさない。
        let path = std::env::temp_dir().join(format!("r4v-no-shebang-{}", std::process::id()));
        // 書き込みは別のプロセスで行う。ここで開くと、並んで走るテストの子が書き込み用の記述子を
        // 一瞬だけ継ぎ、起動が `ETXTBSY` になる。
        let written = std::process::Command::new("/bin/sh")
            .args(["-c", "echo 'echo ran' >\"$1\" && chmod 700 \"$1\"", "sh"])
            .arg(&path)
            .status()
            .unwrap();
        assert!(written.success());
        let failure = run(path.as_os_str().as_bytes(), &argv, LONG, &mut || false).unwrap_err();
        std::fs::remove_file(&path).unwrap();
        assert!(matches!(&failure, Failure::Spawn(e) if e.raw_os_error() == Some(libc::ENOEXEC)));
        let failure = run(b"/bin/sh", &[b"a\0b".to_vec()], LONG, &mut || false).unwrap_err();
        assert!(matches!(failure, Failure::Spawn(_)));
    }

    #[test]
    fn an_interrupt_returns_soon() {
        let started = Instant::now();
        let argv = ["sh", "-c", "exec sleep 60"].map(|arg| arg.as_bytes().to_vec());
        let mut calls = 0;
        let failure = run(b"/bin/sh", &argv, LONG, &mut || {
            calls += 1;
            calls == 1
        })
        .unwrap_err();
        assert!(matches!(failure, Failure::Interrupted));
        assert!(started.elapsed() < Duration::from_secs(30));
    }

    /// 待ちの長さは、旧 `Popen` と同じ 0.25 秒。動き続ける子は、その長さだけ待ってから止める。
    #[test]
    fn a_running_child_is_waited_for_a_quarter_second_after_an_interrupt() {
        assert_eq!(SIGINT_WAIT, Duration::from_millis(250));
        let argv = ["sh", "-c", "exec sleep 60"].map(|arg| arg.as_bytes().to_vec());
        let mut running = Direct {
            child: spawn(b"/bin/sh", &argv).unwrap(),
            returncode: None,
        };
        let started = Instant::now();
        let failure = running.after_interrupt(None, true, &mut || false);
        let waited = started.elapsed();
        assert!(matches!(failure, Failure::Interrupted));
        assert!(waited >= Duration::from_millis(250), "{waited:?}");
        assert!(matches!(
            running.wait(Some(Instant::now() + LONG), &mut || false),
            Ok(Waited::Done(-9))
        ));
    }

    #[test]
    fn no_signal_is_sent_after_the_child_was_reaped() {
        let direct = |script: &str| Direct {
            child: spawn(
                b"/bin/sh",
                &["sh", "-c", script].map(|a| a.as_bytes().to_vec()),
            )
            .unwrap(),
            returncode: None,
        };
        let mut finished = direct("exit 3");
        assert!(matches!(
            finished.wait(Some(Instant::now() + LONG), &mut || false),
            Ok(Waited::Done(3))
        ));
        assert!(!finished.kill().unwrap());
        assert_eq!(finished.poll().unwrap(), Some(3));
        // 動いている子には 1 回だけ送り、回収の後は送らない。
        let mut running = direct("exec sleep 60");
        assert!(running.kill().unwrap());
        assert!(matches!(
            running.wait(Some(Instant::now() + LONG), &mut || false),
            Ok(Waited::Done(-9))
        ));
        assert!(!running.kill().unwrap());
    }

    #[test]
    fn descriptors_above_two_are_not_inherited() {
        use std::os::fd::AsRawFd;
        let file = std::fs::File::open("/dev/null").unwrap();
        // SAFETY: 自分が開いた番号の複製。すぐ下で閉じる。
        let kept = unsafe { libc::fcntl(file.as_raw_fd(), libc::F_DUPFD, 40) };
        assert!(kept >= 40);
        let script = format!("if [ -e /dev/fd/{kept} ]; then echo open; else echo closed; fi");
        let done = shell(&script, LONG).unwrap();
        // SAFETY: 上で作った番号を閉じる。
        unsafe { libc::close(kept) };
        assert_eq!(done.stdout, b"closed\n");
    }
}
