//! 単体テストの補助。この単位の本体を、同じ流れ(`python_main` → `finish`)で、決めた標準入出力の上で動かす。
use super::error::Exc;
use super::marks::{self, Watched};
use super::runtime::{self, Settings};
use super::stream::{PythonStdio, TextStream};
use super::system::{Fd, RealSystem, SysResult, System, TEST_INTERRUPT, take_interrupt};
use crate::r4g_support::MonotonicClock;
use crate::r4g_support::python_io::{Raw, RawError, Stream, StreamConfig};
use dev_workflow_platform::loop_startup::LockOutcome;
use dev_workflow_platform::r4g::fs::Stat;
use dev_workflow_platform::r4g::{Errno, OFlags};
use std::cell::RefCell;
use std::rc::Rc;

/// 書かれたバイトを控える標準出力の代わり。`fail_at` の回数目(1 から)の `write` だけ、指定の番号で失敗させる。
#[derive(Clone, Default)]
pub struct Capture {
    pub bytes: Rc<RefCell<Vec<u8>>>,
    /// `write` の呼出しの回数。
    pub calls: Rc<RefCell<usize>>,
    /// 失敗させる `write` の回数目と、失敗の番号。回数目が 0 なら、いつも失敗。
    pub fail: Option<(usize, i32)>,
    /// 失敗させるとき、先に何バイトを通すか(部分書き込み)。
    pub accept: usize,
    /// `write` の回数目ごとの出来事。1 つの `write` に、失敗と `SIGINT` を重ねられる。
    pub script: Vec<(usize, Fault)>,
    /// `write` ごとの記録(`<大きさ>` か `<大きさ>!<失敗の番号>`)。
    pub log: Rc<RefCell<Vec<String>>>,
}

/// 1 回の `write` に与える出来事。
#[derive(Clone, Copy, Debug)]
pub enum Fault {
    /// 失敗の番号。
    Fail(i32),
    /// 書けて、`SIGINT` が届く。
    Signal,
    /// 失敗し、`SIGINT` も届く。
    FailAndSignal(i32),
}

impl Capture {
    /// `write` の回数目ごとの出来事だけを持つもの。
    pub fn scripted(script: &[(usize, Fault)]) -> Self {
        Self {
            script: script.to_vec(),
            ..Self::default()
        }
    }

    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.bytes.borrow()).into_owned()
    }
}

impl Raw for Capture {
    fn write(&mut self, bytes: &[u8]) -> Result<usize, RawError> {
        *self.calls.borrow_mut() += 1;
        let call = *self.calls.borrow();
        let fault = self.script.iter().find(|(at, _)| *at == call);
        if let Some((_, Fault::Signal | Fault::FailAndSignal(_))) = fault {
            TEST_INTERRUPT.with(|mark| mark.set(true));
        }
        if let Some((_, Fault::Fail(errno) | Fault::FailAndSignal(errno))) = fault {
            self.log
                .borrow_mut()
                .push(format!("{}!{errno}", bytes.len()));
            return Err(RawError::Os(Errno::from_raw_os_error(*errno)));
        }
        self.log.borrow_mut().push(bytes.len().to_string());
        if let Some((at, errno)) = self.fail
            && (at == 0 || at == call)
        {
            if self.accept > 0 {
                let count = self.accept.min(bytes.len());
                self.bytes.borrow_mut().extend_from_slice(&bytes[..count]);
                return Ok(count);
            }
            return Err(RawError::Os(Errno::from_raw_os_error(errno)));
        }
        self.bytes.borrow_mut().extend_from_slice(bytes);
        Ok(bytes.len())
    }

    fn check_signals(&mut self) -> Result<(), RawError> {
        if take_interrupt() {
            Err(RawError::Interrupt)
        } else {
            Ok(())
        }
    }
}

/// 1 回の起動の結果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Output {
    pub code: u8,
    pub interrupted: bool,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

/// 標準入出力の作り方(`PYTHONUNBUFFERED`・`st_blksize`)。
#[derive(Clone, Copy, Debug)]
pub struct Streams {
    pub buffered: bool,
    pub blksize: i128,
}

impl Default for Streams {
    fn default() -> Self {
        Self {
            buffered: true,
            blksize: 4096,
        }
    }
}

pub fn settings() -> Settings {
    Settings {
        max_str_digits: 4300,
        columns: None,
        lines: None,
        optimize: 0,
    }
}

/// 標準入出力の代わりを作る。
pub fn stdio(streams: Streams, out: &Capture, err: &Capture) -> PythonStdio {
    let config = |_stream: Stream| StreamConfig {
        buffered: streams.buffered,
        terminal: false,
        blksize: streams.blksize,
    };
    marks::reset();
    PythonStdio {
        stdout: TextStream::new(
            Stream::Stdout,
            Box::new(Watched(out.clone())),
            config(Stream::Stdout),
        ),
        stderr: TextStream::new(
            Stream::Stderr,
            Box::new(Watched(err.clone())),
            config(Stream::Stderr),
        ),
    }
}

/// 本体を、与えた層の上で動かす。
pub fn run_with(
    args: &[&[u8]],
    settings: &Settings,
    streams: Streams,
    out: Capture,
    err: Capture,
    system: &mut dyn System,
) -> Output {
    let argv: Vec<Vec<u8>> = args.iter().map(|a| a.to_vec()).collect();
    let mut stdio = stdio(streams, &out, &err);
    let mut terminal = || 80usize;
    let result = runtime::python_main(&argv, settings, &mut terminal, system, &mut stdio);
    let end = runtime::finish(result, &mut stdio);
    let (code, interrupted) = match end {
        runtime::End::Exit(code) => (code, false),
        runtime::End::Interrupt => (130, true),
    };
    let stdout = out.bytes.borrow().clone();
    let stderr = err.bytes.borrow().clone();
    Output {
        code,
        interrupted,
        stdout,
        stderr,
    }
}

/// 本物のファイルの上で動かす(標準入出力は控えるだけ)。
pub fn run(args: &[&[u8]]) -> Output {
    run_in(args, None)
}

/// 本物のファイルの上で動かす。`cwd` を与えると、`os.getcwd()` がその値を返す(相対パスの検査用)。
pub fn run_in(args: &[&[u8]], cwd: Option<&[u8]>) -> Output {
    run_case(args, cwd, &[], None)
}

/// 旧 Python の環境(`environ`。`PYTHONUNBUFFERED`・`COLUMNS`・`PYTHONOPTIMIZE`・`PYTHONINTMAXSTRDIGITS` だけを読む)と、
/// 標準出力と標準エラーを通した N 回目の `write` だけを `ENOSPC` で失敗させる指定(`(流れ, N)`。流れは記録用)つきで動かす。
pub fn run_case(
    args: &[&[u8]],
    cwd: Option<&[u8]>,
    environ: &[(Vec<u8>, Vec<u8>)],
    fail: Option<(Stream, usize)>,
) -> Output {
    let config = crate::r4g_support::python_startup::config(environ).expect("起動の設定が正しい");
    let get = |name: &[u8]| {
        environ
            .iter()
            .find(|(key, _)| key == name)
            .map(|(_, value)| value.clone())
            .filter(|value| !value.is_empty())
    };
    let settings = Settings {
        max_str_digits: config.int_max_str_digits,
        columns: get(b"COLUMNS"),
        lines: get(b"LINES"),
        optimize: super::optimize_level(environ),
    };
    // `strace` の注入は、標準出力と標準エラーを通した N 回目の `write` を失敗させる。数えるのも共通にする。
    let (mut out, mut err) = (Capture::default(), Capture::default());
    err.calls = Rc::clone(&out.calls);
    if let Some((_, at)) = fail {
        out.fail = Some((at, 28));
        err.fail = Some((at, 28));
    }
    let real = RealSystem::new(Box::new(MonotonicClock::default()));
    let mut system = Cwd {
        inner: real,
        cwd: cwd.map(<[u8]>::to_vec),
    };
    let streams = Streams {
        buffered: config.buffered,
        blksize: 4096,
    };
    run_with(
        args,
        &settings,
        streams,
        std::mem::take(&mut out),
        std::mem::take(&mut err),
        &mut system,
    )
}

/// `getcwd` だけを差し替える包み。
pub struct Cwd<S: System> {
    pub inner: S,
    pub cwd: Option<Vec<u8>>,
}

impl<S: System> System for Cwd<S> {
    fn open(
        &mut self,
        dir: Option<Fd>,
        path: &[u8],
        flags: OFlags,
        mode: Option<u32>,
    ) -> SysResult<Fd> {
        self.inner.open(dir, path, flags, mode)
    }
    fn stat(&mut self, dir: Option<Fd>, path: &[u8]) -> SysResult<Stat> {
        self.inner.stat(dir, path)
    }
    fn fstat(&mut self, fd: Fd) -> SysResult<Stat> {
        self.inner.fstat(fd)
    }
    fn read(&mut self, fd: Fd, length: usize) -> SysResult<Vec<u8>> {
        self.inner.read(fd, length)
    }
    fn write(&mut self, fd: Fd, data: &[u8]) -> SysResult<usize> {
        self.inner.write(fd, data)
    }
    fn fsync(&mut self, fd: Fd) -> SysResult<()> {
        self.inner.fsync(fd)
    }
    fn close(&mut self, fd: Fd) -> SysResult<()> {
        self.inner.close(fd)
    }
    fn readlink(&mut self, path: &[u8]) -> SysResult<Vec<u8>> {
        self.inner.readlink(path)
    }
    fn getcwd(&mut self) -> SysResult<Vec<u8>> {
        match &self.cwd {
            Some(cwd) => Ok(cwd.clone()),
            None => self.inner.getcwd(),
        }
    }
    fn try_lock(&mut self, fd: Fd) -> SysResult<LockOutcome> {
        self.inner.try_lock(fd)
    }
    fn unlock(&mut self, fd: Fd) -> SysResult<()> {
        self.inner.unlock(fd)
    }
    fn monotonic(&mut self) -> f64 {
        self.inner.monotonic()
    }
}

/// 例外の文面(呼出履歴つき)を、標準エラーへ書いたものにする。
pub fn rendered(exc: &Exc) -> String {
    let err = Capture::default();
    let mut stream = TextStream::new(
        Stream::Stderr,
        Box::new(err.clone()),
        StreamConfig {
            buffered: true,
            terminal: false,
            blksize: 4096,
        },
    );
    super::error::print_exception(&mut stream, exc);
    let text = String::from_utf8_lossy(&err.bytes.borrow()).into_owned();
    text
}

/// 一時フォルダ(`/` から数えた要素の数が少ない場所。`realpath` 済み)。
pub struct Scratch {
    pub root: std::path::PathBuf,
}

impl Scratch {
    pub fn new(tag: &str) -> Self {
        static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
        let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        let root = std::env::temp_dir().join(format!("r4l-{}-{tag}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        Self {
            root: std::fs::canonicalize(&root).unwrap(),
        }
    }

    pub fn path(&self, relative: &str) -> std::path::PathBuf {
        self.root.join(relative)
    }

    pub fn text(&self, relative: &str) -> String {
        self.path(relative).to_str().unwrap().to_owned()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.root);
    }
}
