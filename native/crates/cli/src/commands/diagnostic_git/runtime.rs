//! 子の監督・一時フォルダと道具の確かめ・後始末・応答の送出。旧版 `diagnostic-runtime.py` の `Runtime` と、
//! 手順・予算を確かめる位置・時計を読む回数まで合わせる。
//!
//! - 予算・回収の期限・後始末の期限は、最初に使う時に 1 回だけ決め、工程ごとに作り直さない。
//! - 信号を送るのは、自分が起動し、まだ回収していない直接の子だけである。
//! - OS の操作は `platform::diagnostic_process` と std だけを使う。
//! - 旧版の `check_api` は、OS の機能の有無を Python の属性で調べる。Rust ではコンパイルの時点で決まるので、
//!   対応する処理は無い。
//! - 失敗は [`ReaderError`] で返す。旧版の `Failure` は `Failure`、`OSError` は `Os`、`ValueError`(NUL と、`=` を
//!   含む環境の名前)は `Nul`。文と終了値にするのは、入口を移す R4D-5(#487)。
use super::budget::{Budget, Failure, Kind};
use super::reader::{Reader, ReaderError};
use dev_workflow_platform::diagnostic::{NamesError, names};
use dev_workflow_platform::diagnostic_process::{
    self as os, Child, Command, Environment, Interest, SpawnError, Stdio, StopSignal,
};
use std::collections::HashMap;
use std::collections::hash_map::RandomState;
use std::ffi::OsStr;
use std::hash::BuildHasher;
use std::io::ErrorKind;
use std::os::fd::{AsFd, OwnedFd};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt};
use std::path::Path;
use std::time::Duration;

/// 旧版の既定の `timeout`(秒)。
pub const DEFAULT_TIMEOUT: f64 = 30.0;
/// 1 回に読み書きする最大のバイト数。
const CHUNK: usize = 65536;
/// 1 回の待ちの上限(秒)。
const WAIT: f64 = 0.05;
/// パイプが閉じた後に、子の終わりを確かめる間隔(秒)。
const POLL: f64 = 0.01;
/// 回収の期限(秒)。複数の子と複数回の呼出しで共有する。
const REAP_SECONDS: f64 = 10.0;
/// TERM を送ってから KILL までの時間(秒)。
const TERM_SECONDS: f64 = 5.0;
/// 後始末の期限(秒)。
const CLEANUP_SECONDS: f64 = 5.0;
/// `realpath` の入れ子の上限。Python の再帰の上限と同じ程度で止める(境目は旧版と比べない)。
const LINK_DEPTH: usize = 992;

fn fail(reason: &'static str) -> ReaderError {
    Failure::new(reason, 20).into()
}

fn io_error(error: std::io::Error) -> ReaderError {
    ReaderError::Os(error.raw_os_error().unwrap_or(os::EIO))
}

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

impl From<SpawnError> for ReaderError {
    fn from(error: SpawnError) -> Self {
        match error {
            SpawnError::Os(number) => ReaderError::Os(number),
            SpawnError::Nul | SpawnError::EnvironmentName => ReaderError::Nul,
        }
    }
}

// ---------------------------------------------------------------- 検査のときだけ使う差し込み

/// 検査のときだけ使う。終わり方を決めた子。
#[cfg(test)]
pub(crate) trait Scripted {
    fn poll(&mut self) -> Option<i32>;
    fn signal(&mut self, signal: StopSignal);
}

/// 検査のときだけ使う。送出の結果が決まる前後に起こすこと。
#[cfg(test)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum CommitFault {
    StopBeforeBlock,
    BlockError,
    StopAfterRestore,
    RestoreError,
}

/// 検査のときだけ使う差し込みの口。
#[cfg(test)]
#[derive(Default)]
pub(crate) struct Hooks {
    /// 休みの代わり(差し込んだ時計を進め、長さを記録する)。
    pub sleep: Option<Box<dyn FnMut(f64)>>,
    /// 子へ信号を送った後に呼ぶ(信号の種類と時刻を記録する)。
    pub signalled: Option<Box<dyn FnMut(StopSignal)>>,
    /// `rmdir` の失敗(errno)。
    pub rmdir_error: Option<i32>,
    pub commit: Option<CommitFault>,
    /// `emit` が予算を確かめるたびの、TERM・INT・HUP が止まっているか。
    pub masks: Vec<[bool; 3]>,
}

// ---------------------------------------------------------------- 子

/// 監督する子。
pub enum Supervised {
    Process(Child),
    #[cfg(test)]
    Scripted(Box<dyn Scripted>),
}

impl Supervised {
    /// 終わっていれば終了値(信号なら負の番号)。
    pub fn poll(&mut self) -> Option<i32> {
        match self {
            Supervised::Process(child) => child.poll(),
            #[cfg(test)]
            Supervised::Scripted(child) => child.poll(),
        }
    }

    /// 終わっていなければ信号を送る。値は、送ろうとしたか。
    fn signal(&mut self, signal: StopSignal) -> Result<bool, ReaderError> {
        match self {
            Supervised::Process(child) => child.signal(signal).map_err(ReaderError::Os),
            #[cfg(test)]
            Supervised::Scripted(child) => {
                if child.poll().is_some() {
                    return Ok(false);
                }
                child.signal(signal);
                Ok(true)
            }
        }
    }
}

/// 子の環境の指定(名前と値の並び)。
pub type EnvironmentPairs = [(Vec<u8>, Vec<u8>)];

/// `process` の引数。`new` が旧版の既定の値を入れる。
#[derive(Clone, Copy, Debug)]
pub struct Request<'a> {
    /// 先頭は、`/` を含む実行ファイルのパス。
    pub argv: &'a [Vec<u8>],
    pub input: &'a [u8],
    /// `None` なら、起動した側の環境をそのまま渡す。
    pub env: Option<&'a EnvironmentPairs>,
    /// `None` か空なら、一時フォルダ、起動した側の作業場所の順。
    pub cwd: Option<&'a [u8]>,
    pub timeout: f64,
    /// 標準出力を足す量。
    pub output_kind: Kind,
    /// 標準出力の、この呼出しだけの上限。
    pub output_limit: Option<u64>,
}

impl<'a> Request<'a> {
    pub fn new(argv: &'a [Vec<u8>]) -> Self {
        Self {
            argv,
            input: b"",
            env: None,
            cwd: None,
            timeout: DEFAULT_TIMEOUT,
            output_kind: Kind::GitOutput,
            output_limit: None,
        }
    }
}

// ---------------------------------------------------------------- Runtime

pub struct Runtime {
    pub budget: Budget,
    pub reader: Reader,
    /// 起動した順の子。
    pub children: Vec<Supervised>,
    /// 回収できない子があるか。
    pub unreaped: bool,
    /// 自分で作った一時フォルダ。
    pub temp: Option<Vec<u8>>,
    pub output_started: bool,
    /// 元のデータの場所。この中には一時フォルダを作らない。
    pub protected_roots: Vec<Vec<u8>>,
    /// 道具の `realpath`(`check_runtime` が決める)。
    pub git: Option<Vec<u8>>,
    pub grep: Option<Vec<u8>>,
    reap_deadline: Option<f64>,
    cleanup_deadline: Option<f64>,
    #[cfg(test)]
    pub(crate) hooks: Hooks,
}

impl Runtime {
    /// 作り、TERM・INT・HUP に停止の印を立てる処理を置く(処理はプロセスに 1 つ。後から作った方の印だけが立つ)。
    /// SIGPIPE と SIGXFSZ は、Python の起動時と同じく無視にする。
    pub fn new(budget: Budget) -> Result<Self, ReaderError> {
        os::ignore_write_signals().map_err(ReaderError::Os)?;
        os::install_stop(budget.stop_flag()).map_err(ReaderError::Os)?;
        Ok(Self {
            budget,
            reader: Reader::new(),
            children: Vec::new(),
            unreaped: false,
            temp: None,
            output_started: false,
            protected_roots: Vec::new(),
            git: None,
            grep: None,
            reap_deadline: None,
            cleanup_deadline: None,
            #[cfg(test)]
            hooks: Hooks::default(),
        })
    }

    fn sleep(&mut self, seconds: f64) {
        #[cfg(test)]
        if let Some(sleep) = self.hooks.sleep.as_mut() {
            sleep(seconds);
            return;
        }
        std::thread::sleep(Duration::from_secs_f64(seconds.max(0.0)));
    }

    // ------------------------------------------------------------ 一時フォルダと道具

    /// 一時フォルダを作って確かめ、`git` と `grep` を探し、`grep` が GNU かを確かめる。
    pub fn check_runtime(&mut self) -> Result<(), ReaderError> {
        let mut protected = Vec::new();
        for root in &self.protected_roots {
            protected.push(realpath(&mut self.reader, root)?);
        }
        let mut candidates: Vec<Vec<u8>> = ["TMPDIR", "TEMP", "TMP"]
            .map(|name| std::env::var_os(name).unwrap_or_default().into_vec())
            .to_vec();
        candidates.extend(["/tmp", "/var/tmp", "/usr/tmp"].map(|name| name.as_bytes().to_vec()));
        for candidate in candidates {
            self.budget.check()?;
            if candidate.is_empty() {
                continue;
            }
            let parent = realpath(&mut self.reader, &candidate)?;
            if protected.iter().any(|root| is_within(&parent, root)) {
                continue;
            }
            match self.make_temp(&parent) {
                Ok(temp) => {
                    self.temp = Some(temp);
                    break;
                }
                Err(ReaderError::Os(_)) => continue,
                Err(error) => return Err(error),
            }
        }
        let temp = self
            .temp
            .clone()
            .ok_or_else(|| fail("runtime-unavailable"))?;
        std::fs::set_permissions(path(&temp), std::fs::Permissions::from_mode(0o700))
            .map_err(io_error)?;
        self.probe_temp(&temp)?;
        let (git, grep) = (which(b"git"), which(b"grep"));
        let (Some(git), Some(grep)) = (git, grep) else {
            return Err(fail("runtime-unavailable"));
        };
        self.git = Some(realpath(&mut self.reader, &git)?);
        let grep = realpath(&mut self.reader, &grep)?;
        self.grep = Some(grep.clone());
        // 一時フォルダの中の固定の入力だけで、必要な GNU の照合の機能を確かめる。
        let env = [
            (b"LC_ALL".to_vec(), b"C".to_vec()),
            (b"PATH".to_vec(), b"/bin:/usr/bin".to_vec()),
        ];
        let argv = |options: &[&str]| -> Vec<Vec<u8>> {
            std::iter::once(grep.clone())
                .chain(options.iter().map(|option| option.as_bytes().to_vec()))
                .collect()
        };
        let matching = argv(&["-E", "-z", "-f", "/dev/null"]);
        let (code, _) = self.process(&Request {
            env: Some(&env),
            ..Request::new(&matching)
        })?;
        if code != 0 && code != 1 {
            return Err(fail("runtime-unavailable"));
        }
        // 文書の必要条件(GNU grep)と合わせる。BSD grep は式の意味が違いうるので通さない。
        let version = argv(&["--version"]);
        let (code, out) = self.process(&Request {
            env: Some(&env),
            ..Request::new(&version)
        })?;
        let first = out.split(|byte| *byte == b'\n').next().unwrap_or_default();
        let name = b"(GNU grep)";
        if code != 0 || !first.windows(name.len()).any(|part| part == name) {
            return Err(fail("runtime-unavailable"));
        }
        Ok(())
    }

    /// `parent` を各段で確かめて開き、`tempfile.mkdtemp(prefix='diagnostic-')` と同じ形のフォルダを作る。
    fn make_temp(&mut self, parent: &[u8]) -> Result<Vec<u8>, ReaderError> {
        self.reader.directory(&mut self.budget, parent)?.close()?;
        for _ in 0..os::TMP_MAX {
            let mut temp = join(parent, b"diagnostic-");
            temp.extend_from_slice(&random_name());
            match std::fs::DirBuilder::new().mode(0o700).create(path(&temp)) {
                Ok(()) => return Ok(temp),
                Err(error) if error.kind() == ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(io_error(error)),
            }
        }
        Err(ReaderError::Os(os::EEXIST))
    }

    /// 作る・書く・読み戻す・リンク・一覧・消すが、一時フォルダの中でできるかを確かめる。
    fn probe_temp(&mut self, temp: &[u8]) -> Result<(), ReaderError> {
        let dir = self.reader.directory(&mut self.budget, temp)?;
        let probe = os::create_at(dir.as_fd(), "probe").map_err(ReaderError::Os)?;
        let mut back = [0u8; 2];
        let count = (|| {
            retry(|| os::write(probe.as_fd(), b"ok"))?;
            os::rewind(probe.as_fd())?;
            retry(|| os::read(probe.as_fd(), &mut back))
        })()
        .map_err(ReaderError::Os)?;
        if back[..count] != *b"ok" {
            return Err(fail("runtime-unavailable"));
        }
        drop(probe);
        os::symlink_at("probe", dir.as_fd(), "link").map_err(ReaderError::Os)?;
        if os::readlink_at(dir.as_fd(), "link").map_err(ReaderError::Os)? != b"probe" {
            return Err(fail("runtime-unavailable"));
        }
        names(dir.as_fd(), |_| Ok::<(), i32>(())).map_err(|error| match error {
            NamesError::Os(number) | NamesError::Stopped(number) => ReaderError::Os(number),
        })?;
        os::unlink_at(dir.as_fd(), "link").map_err(ReaderError::Os)?;
        os::unlink_at(dir.as_fd(), "probe").map_err(ReaderError::Os)?;
        dir.close()
    }

    // ------------------------------------------------------------ 子の監督

    /// `index` 番の子を回収する。TERM、KILL の順に送り、期限までに終わらなければ `child-unreaped`。
    pub fn reap(&mut self, index: usize) -> Result<(), ReaderError> {
        if self.children[index].poll().is_some() {
            return Ok(());
        }
        let end = match self.reap_deadline {
            Some(end) => end,
            None => {
                let end = self.budget.time() + REAP_SECONDS;
                self.reap_deadline = Some(end);
                end
            }
        };
        self.send(index, StopSignal::Term)?;
        let term = end.min(self.budget.time() + TERM_SECONDS);
        self.wait_until(index, term);
        if self.children[index].poll().is_none() {
            self.send(index, StopSignal::Kill)?;
        }
        self.wait_until(index, end);
        if self.children[index].poll().is_none() {
            self.unreaped = true;
            return Err(fail("child-unreaped"));
        }
        Ok(())
    }

    fn send(&mut self, index: usize, signal: StopSignal) -> Result<(), ReaderError> {
        let _sent = self.children[index].signal(signal)?;
        #[cfg(test)]
        if _sent && let Some(signalled) = self.hooks.signalled.as_mut() {
            signalled(signal);
        }
        Ok(())
    }

    /// 子が終わるか、時刻 `end` になるまで休む。
    fn wait_until(&mut self, index: usize, end: f64) {
        while self.children[index].poll().is_none() && self.budget.time() < end {
            let left = end - self.budget.time();
            self.sleep(left.clamp(0.0, WAIT));
        }
    }

    /// 子を 1 つ起動し、入力を渡して、標準出力を最後まで読む。値は終了値(信号なら負の番号)と標準出力。
    ///
    /// 失敗のときも、パイプを全部閉じてから回収する。回収の失敗は、元の失敗に代わる。
    pub fn process(&mut self, request: &Request<'_>) -> Result<(i32, Vec<u8>), ReaderError> {
        self.budget.check()?;
        let mut child = os::spawn(&Command {
            args: request.argv,
            env: request.env.map_or(Environment::Inherit, Environment::Exact),
            cwd: request
                .cwd
                .filter(|cwd| !cwd.is_empty())
                .or(self.temp.as_deref()),
            stdio: [Stdio::Pipe; 3],
        })?;
        let mut pipes = [child.stdin.take(), child.stdout.take(), child.stderr.take()];
        let index = self.children.len();
        self.children.push(Supervised::Process(child));
        let end = self
            .budget
            .deadline()
            .min(self.budget.time() + request.timeout);
        let result = self.supervise(index, &mut pipes, request, end);
        drop(pipes);
        self.reap(index)?;
        result
    }

    fn supervise(
        &mut self,
        index: usize,
        pipes: &mut [Option<OwnedFd>; 3],
        request: &Request<'_>,
        end: f64,
    ) -> Result<(i32, Vec<u8>), ReaderError> {
        for pipe in pipes.iter().flatten() {
            os::set_nonblocking(pipe).map_err(ReaderError::Os)?;
        }
        let mut position = 0;
        let mut out = Vec::new();
        let mut buffer = vec![0u8; CHUNK];
        while pipes.iter().any(Option::is_some) {
            self.budget.check()?;
            if self.budget.time() >= end {
                return Err(fail("child-time-limit"));
            }
            let left = end - self.budget.time();
            for slot in ready_pipes(pipes, left.clamp(0.0, WAIT))? {
                let Some(pipe) = pipes[slot].as_ref() else {
                    continue;
                };
                let finished = if slot == 0 {
                    let rest = &request.input[position..];
                    if !rest.is_empty() {
                        match os::write(pipe.as_fd(), &rest[..rest.len().min(CHUNK)]) {
                            Ok(count) => position += count,
                            Err(os::EAGAIN | os::EINTR) => continue,
                            Err(os::EPIPE) => position = request.input.len(),
                            Err(error) => return Err(ReaderError::Os(error)),
                        }
                    }
                    position >= request.input.len()
                } else {
                    match os::read(pipe.as_fd(), &mut buffer) {
                        Ok(count) => {
                            if count > 0 {
                                let kind = if slot == 1 {
                                    request.output_kind
                                } else {
                                    Kind::Stderr
                                };
                                self.budget.charge(kind, count as u64)?;
                            }
                            if slot == 1 {
                                out.extend_from_slice(&buffer[..count]);
                                if request
                                    .output_limit
                                    .is_some_and(|limit| out.len() as u64 > limit)
                                {
                                    return Err(fail("output-limit"));
                                }
                            }
                            count == 0
                        }
                        Err(os::EAGAIN | os::EINTR) => continue,
                        Err(error) => return Err(ReaderError::Os(error)),
                    }
                };
                if finished {
                    pipes[slot] = None;
                }
            }
        }
        loop {
            if let Some(code) = self.children[index].poll() {
                return Ok((code, out));
            }
            self.budget.check()?;
            if self.budget.time() >= end {
                return Err(fail("child-time-limit"));
            }
            self.sleep(POLL);
        }
    }

    // ------------------------------------------------------------ 後始末

    /// 残った子を回収し、一時フォルダを消す。回収できない子があれば、一時フォルダを残す。
    pub fn cleanup(&mut self) -> Result<(), ReaderError> {
        for index in 0..self.children.len() {
            if self.children[index].poll().is_none() {
                self.reap(index)?;
            }
        }
        if self.unreaped {
            return Err(fail("child-unreaped"));
        }
        let Some(temp) = self.temp.clone() else {
            return Ok(());
        };
        let end = match self.cleanup_deadline {
            Some(end) => end,
            None => {
                let end = self.budget.time() + CLEANUP_SECONDS;
                self.cleanup_deadline = Some(end);
                end
            }
        };
        self.remove(path(&temp), end)?;
        self.temp = None;
        Ok(())
    }

    /// フォルダを中身ごと消す。リンクは辿らずに消す。
    fn remove(&mut self, folder: &Path, end: f64) -> Result<(), ReaderError> {
        self.check_cleanup(end)?;
        for entry in std::fs::read_dir(folder).map_err(io_error)? {
            let entry = entry.map_err(io_error)?;
            self.check_cleanup(end)?;
            let is_dir = match entry.file_type() {
                Ok(kind) => kind.is_dir(),
                Err(error) if error.kind() == ErrorKind::NotFound => false,
                Err(error) => return Err(io_error(error)),
            };
            if is_dir {
                self.remove(&entry.path(), end)?;
            } else {
                std::fs::remove_file(entry.path()).map_err(io_error)?;
            }
        }
        #[cfg(test)]
        if let Some(error) = self.hooks.rmdir_error {
            return Err(ReaderError::Os(error));
        }
        std::fs::remove_dir(folder).map_err(io_error)
    }

    fn check_cleanup(&mut self, end: f64) -> Result<(), ReaderError> {
        if self.budget.time() >= end {
            return Err(fail("cleanup-time-limit"));
        }
        Ok(())
    }

    // ------------------------------------------------------------ 応答の送出

    /// 完成した応答を、書く役の子に書かせる。値は終了値で、どの失敗も 20。送出は 1 回だけ。
    ///
    /// `writer` は書く役を起動する引数の列で、最後に `stdout`(`code` が 0)か `stderr` を足す。
    pub fn emit(&mut self, raw: &[u8], code: u8, writer: &[Vec<u8>]) -> u8 {
        if self.output_started {
            return 20;
        }
        self.output_started = true;
        let first = self.children.len();
        if self.deliver(raw, code, writer).is_ok() {
            return code;
        }
        // 起動した子が居れば(1 つだけ)回収する。回収の失敗は無視する。
        if self.children.len() > first {
            let _ = self.reap(first);
        }
        20
    }

    fn deliver(&mut self, raw: &[u8], code: u8, writer: &[Vec<u8>]) -> Result<(), ReaderError> {
        // 旧版と同じく、予算を確かめる前に足す(期限切れでも量に残る)。
        if code != 0
            && self.budget.add_unchecked(Kind::Stderr, raw.len() as u64)
                > self.budget.limit(Kind::Stderr)
        {
            return Err(fail("output-failed"));
        }
        self.check_output()?;
        let mut args = writer.to_vec();
        args.push(if code == 0 { "stdout" } else { "stderr" }.into());
        let mut child = os::spawn(&Command {
            args: &args,
            env: Environment::Inherit,
            cwd: None,
            stdio: [Stdio::Pipe, Stdio::Inherit, Stdio::Inherit],
        })?;
        let stdin = child.stdin.take();
        let index = self.children.len();
        self.children.push(Supervised::Process(child));
        if let Some(stdin) = stdin {
            // 戻る時に閉じる。どの失敗でも、呼出元の回収より前になる。
            self.feed(index, stdin, raw)?;
        }
        let status = loop {
            if let Some(status) = self.children[index].poll() {
                break status;
            }
            self.check_output()?;
            let left = self.budget.remaining();
            self.sleep(left.min(WAIT));
        };
        if status != 0 {
            return Err(fail("output-failed"));
        }
        self.commit()
    }

    fn feed(&mut self, index: usize, stdin: OwnedFd, raw: &[u8]) -> Result<(), ReaderError> {
        os::set_nonblocking(&stdin).map_err(ReaderError::Os)?;
        let mut position = 0;
        while position < raw.len() {
            self.check_output()?;
            if self.children[index].poll().is_some() {
                return Err(fail("output-failed"));
            }
            let left = self.budget.remaining().min(WAIT);
            let ready = os::wait_ready(&[(stdin.as_fd(), Interest::Write)], left)
                .map_err(ReaderError::Os)?;
            if ready.contains(&true) {
                let rest = &raw[position..];
                match os::write(stdin.as_fd(), &rest[..rest.len().min(CHUNK)]) {
                    Ok(count) => position += count,
                    Err(os::EAGAIN | os::EINTR) => continue,
                    Err(error) => return Err(ReaderError::Os(error)),
                }
            }
        }
        Ok(())
    }

    /// TERM・INT・HUP を止めてから予算を確かめ、結果を決める。mask を戻す失敗は、結果を変えない。
    fn commit(&mut self) -> Result<(), ReaderError> {
        #[cfg(test)]
        match self.hooks.commit {
            Some(CommitFault::StopBeforeBlock) => self.budget.request_stop(),
            Some(CommitFault::BlockError) => return Err(ReaderError::Os(os::EINVAL)),
            _ => {}
        }
        let saved = os::block_stop_signals().map_err(ReaderError::Os)?;
        let result = self.check_output();
        let restored = os::restore_mask(&saved);
        #[cfg(test)]
        let restored = match self.hooks.commit {
            Some(CommitFault::StopAfterRestore) => {
                self.budget.request_stop();
                restored
            }
            Some(CommitFault::RestoreError) => Err(os::EINVAL),
            _ => restored,
        };
        // 結果はもう決まっている。
        let _ = restored;
        result
    }

    /// 送出の間の予算の確かめ。
    fn check_output(&mut self) -> Result<(), ReaderError> {
        #[cfg(test)]
        self.hooks.masks.push(os::stop_signals_blocked());
        Ok(self.budget.check()?)
    }
}

/// 準備のできた、開いているパイプの番号。
fn ready_pipes(pipes: &[Option<OwnedFd>; 3], seconds: f64) -> Result<Vec<usize>, ReaderError> {
    let (mut slots, mut fds) = (Vec::new(), Vec::new());
    for (slot, pipe) in pipes.iter().enumerate() {
        if let Some(pipe) = pipe {
            let interest = if slot == 0 {
                Interest::Write
            } else {
                Interest::Read
            };
            slots.push(slot);
            fds.push((pipe.as_fd(), interest));
        }
    }
    let ready = os::wait_ready(&fds, seconds).map_err(ReaderError::Os)?;
    Ok(slots
        .into_iter()
        .zip(ready)
        .filter_map(|(slot, ready)| ready.then_some(slot))
        .collect())
}

/// Python の `os.read`・`os.write` と同じく、EINTR で呼び直す。
fn retry<T>(mut call: impl FnMut() -> Result<T, i32>) -> Result<T, i32> {
    loop {
        match call() {
            Err(os::EINTR) => continue,
            other => return other,
        }
    }
}

/// `tempfile` の名前と同じ 8 文字(小文字・数字・`_`)。std の乱数の鍵を使い、毎回変える。
fn random_name() -> [u8; 8] {
    const LETTERS: &[u8; 37] = b"abcdefghijklmnopqrstuvwxyz0123456789_";
    let mut value = RandomState::new().hash_one(std::process::id());
    [0; 8].map(|_: u8| {
        let letter = LETTERS[(value % 37) as usize];
        value /= 37;
        letter
    })
}

// ---------------------------------------------------------------- パス

/// `os.path.join(a, b)`(2 つの引数)。
pub(super) fn join(a: &[u8], b: &[u8]) -> Vec<u8> {
    if b.starts_with(b"/") {
        return b.to_vec();
    }
    let mut out = a.to_vec();
    if !out.is_empty() && !out.ends_with(b"/") {
        out.push(b'/');
    }
    out.extend_from_slice(b);
    out
}

/// `os.path.realpath(path)`(strict でない)。手順は R4R の `restore_taskmd/realpath.rs` と同じ。
/// `readlink` の失敗と、相対パスのときの作業場所の失敗は、外へ出る。
pub(super) fn realpath(reader: &mut Reader, name: &[u8]) -> Result<Vec<u8>, ReaderError> {
    let (resolved, _) = resolve(Vec::new(), name, &mut HashMap::new(), 1)?;
    reader.abspath(&resolved)
}

/// 解決したリンク(解決の途中は `None`)。
type Seen = HashMap<Vec<u8>, Option<Vec<u8>>>;

/// `posixpath._joinrealpath`。値は、解決したパスと、輪が無かったか。
fn resolve(
    mut base: Vec<u8>,
    mut rest: &[u8],
    seen: &mut Seen,
    depth: usize,
) -> Result<(Vec<u8>, bool), ReaderError> {
    if depth > LINK_DEPTH {
        return Err(ReaderError::Os(os::ELOOP));
    }
    if let Some(tail) = rest.strip_prefix(b"/") {
        rest = tail;
        base = b"/".to_vec();
    }
    while !rest.is_empty() {
        let (name, tail) = match rest.iter().position(|byte| *byte == b'/') {
            Some(at) => (&rest[..at], &rest[at + 1..]),
            None => (rest, &b""[..]),
        };
        rest = tail;
        if name.is_empty() || name == b"." {
            continue;
        }
        if name == b".." {
            if base.is_empty() {
                base = b"..".to_vec();
            } else {
                let last = super::reader::basename(&base).to_vec();
                base = super::reader::dirname(&base).to_vec();
                if last == b".." {
                    base = join(&join(&base, b".."), b"..");
                }
            }
            continue;
        }
        let next = join(&base, name);
        if next.contains(&0) {
            return Err(ReaderError::Nul);
        }
        // lstat の失敗は「リンクでない」と扱う。
        if !std::fs::symlink_metadata(path(&next)).is_ok_and(|info| info.is_symlink()) {
            base = next;
            continue;
        }
        match seen.get(&next) {
            Some(Some(resolved)) => {
                base = resolved.clone();
                continue;
            }
            // 解決の途中のリンクに戻った(輪)。残りをつないで返す。
            Some(None) => return Ok((join(&next, rest), false)),
            None => {}
        }
        seen.insert(next.clone(), None);
        let target = std::fs::read_link(path(&next))
            .map_err(io_error)?
            .into_os_string()
            .into_vec();
        let (resolved, complete) = resolve(base, &target, seen, depth + 1)?;
        if !complete {
            return Ok((join(&resolved, rest), false));
        }
        seen.insert(next, Some(resolved.clone()));
        base = resolved;
    }
    Ok((base, true))
}

/// `os.path.commonpath((path, root)) == root`。どちらも `realpath` の結果。同じ場所か、その下なら真。
pub(super) fn is_within(path: &[u8], root: &[u8]) -> bool {
    let parts = |value: &[u8]| -> Vec<Vec<u8>> {
        value
            .split(|byte| *byte == b'/')
            .filter(|part| !part.is_empty() && *part != b".")
            .map(<[u8]>::to_vec)
            .collect()
    };
    parts(path).starts_with(&parts(root))
}

/// `shutil.which(name)`。`PATH` が無ければ OS の既定、空なら見つからない。空の要素は作業場所からの相対になる。
fn which(name: &[u8]) -> Option<Vec<u8>> {
    let search = match std::env::var_os("PATH") {
        Some(value) => value.into_vec(),
        None => os::default_path()?,
    };
    if search.is_empty() {
        return None;
    }
    let mut seen: Vec<&[u8]> = Vec::new();
    for folder in search.split(|byte| *byte == b':') {
        if seen.contains(&folder) {
            continue;
        }
        seen.push(folder);
        let file = join(folder, name);
        let is_file = std::fs::metadata(path(&file)).is_ok_and(|info| !info.is_dir());
        if is_file && os::access_execute(&file) {
            return Some(file);
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    /// 検査の一時フォルダ(リンクを解いた絶対パス)。
    struct Folder(Vec<u8>);
    impl Folder {
        fn new(name: &str) -> Self {
            let base = std::env::temp_dir().join(format!("r4d2b-{}-{name}", std::process::id()));
            std::fs::create_dir(&base).unwrap();
            Self(base.canonicalize().unwrap().into_os_string().into_vec())
        }
        fn at(&self, name: &str) -> Vec<u8> {
            join(&self.0, name.as_bytes())
        }
        fn link(&self, target: &str, name: &str) {
            symlink(target, path(&self.at(name))).unwrap();
        }
    }
    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(path(&self.0));
        }
    }

    #[test]
    fn requests_start_with_the_legacy_defaults() {
        let argv = [b"/bin/true".to_vec()];
        let request = Request::new(&argv);
        assert_eq!(request.argv, argv);
        assert_eq!((request.input, request.cwd), (&b""[..], None));
        assert!(request.env.is_none());
        assert_eq!(request.timeout, 30.0);
        assert_eq!(request.output_kind, Kind::GitOutput);
        assert_eq!(request.output_limit, None);
    }

    #[test]
    fn realpath_follows_links_and_keeps_loops_and_missing_steps() {
        let folder = Folder::new("realpath");
        std::fs::create_dir_all(path(&folder.at("real/in"))).unwrap();
        folder.link("real", "link");
        folder.link("link/in", "chain");
        folder.link("../real/./in", "real/up");
        folder.link("b", "a");
        folder.link("a", "b");
        let mut reader = Reader::new();
        for (input, expected) in [
            ("link", "real"),
            ("chain", "real/in"),
            ("chain/..", "real"),
            ("link/../link/in/", "real/in"),
            ("real/up/x", "real/in/x"),
            ("missing/../link", "real"),
            ("missing/x", "missing/x"),
            ("link//./in", "real/in"),
            ("a/rest/../more", "a/more"),
            ("link/link2", "real/link2"),
        ] {
            assert_eq!(
                realpath(&mut reader, &folder.at(input)),
                Ok(folder.at(expected)),
                "{input}"
            );
        }
        assert_eq!(realpath(&mut reader, b"/.."), Ok(b"/".to_vec()));
        assert_eq!(
            realpath(&mut reader, &folder.at("x\0y")),
            Err(ReaderError::Nul)
        );
        // 相対パスは、今の作業場所から解く。
        let here = std::env::current_dir().unwrap().canonicalize().unwrap();
        let here = here.into_os_string().into_vec();
        assert_eq!(
            realpath(&mut reader, b"r4d2b-missing/x"),
            Ok(join(&here, b"r4d2b-missing/x"))
        );
        let above = super::super::reader::dirname(&here).to_vec();
        assert_eq!(
            realpath(&mut reader, b"../r4d2b-missing"),
            Ok(join(&above, b"r4d2b-missing"))
        );
    }

    #[test]
    fn protected_roots_cover_themselves_and_below_only() {
        for (path, root, expected) in [
            ("/a/b", "/a/b", true),
            ("/a/b/c", "/a/b", true),
            ("/a/bc", "/a/b", false),
            ("/a", "/a/b", false),
            ("/a", "/", true),
            ("/", "/", true),
            ("/", "/a", false),
        ] {
            assert_eq!(
                is_within(path.as_bytes(), root.as_bytes()),
                expected,
                "{path} {root}"
            );
        }
    }

    #[test]
    fn temporary_names_change_and_use_the_allowed_letters() {
        let names: std::collections::HashSet<_> = (0..200).map(|_| random_name()).collect();
        assert_eq!(names.len(), 200);
        for byte in names.iter().flatten() {
            assert!(byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'_');
        }
    }
}
