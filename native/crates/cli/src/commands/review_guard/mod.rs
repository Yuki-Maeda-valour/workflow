//! `review-guard.py`(レビュー・検証結果・最終 task・commit の集合を照合する保護器)の移植(R4V-1・#590)。
//! 製品の登録表には載せず、検査専用の入口 `examples/review_guard_contract.rs` だけが使う。
//!
//! R4V-1 は土台と `start`・`take`・`seal`、R4V-2(#591)は `verify`・`attest`・`finalize`・`pr-evidence`、
//! R4V-3(#592)は `run-checks`。
pub mod args;
mod attest;
pub mod check;
pub mod child;
mod collect;
mod evidence;
pub mod files;
mod finalize;
pub mod inject;
mod mask;
pub mod paths;
mod precheck;
mod run_checks;
pub mod seal;
pub mod source;
mod start;
pub mod state;
pub mod store;
mod take;
#[cfg(test)]
mod testing;
mod verify;

use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::PyCtx;
use crate::commands::environment_guard::pyops::lit;
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{self, cps, decode_fs};
use crate::commands::environment_guard::runtime::{
    Env, INT_MAX_STR_DIGITS_FATAL, PyStream, StreamKind, finalize as flush_streams,
};
use crate::commands::environment_guard::startup;
use crate::commands::environment_guard::subcommand_args::ArgEnv;
use crate::commands::host_check::localtime::import_time;
use crate::commands::host_check::runtime::HostEnv;
use args::Args;
use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::loop_startup::{
    block_interrupt_in_this_thread, restore_signal_mask_in_this_thread,
};
use dev_workflow_platform::publish_guard::PythonEnviron;
use inject::{Inject, Phase, sites};
pub use precheck::CHILD_NAME;
use std::cell::Cell;
use std::io::{IsTerminal, Write};
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::time::Duration;

/// 文字番号の列(旧 Python の `str`)。
pub type Cps = Vec<u32>;

/// 旧版の `SAFE_GIT`(32 行)。
pub const SAFE_GIT: [&str; 16] = [
    "--no-pager",
    "--no-replace-objects",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.ignoreCase=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.filemode=true",
    "-c",
    "core.symlinks=true",
];
/// 旧版の `TASK_PREFIXES`(38 行)。
pub const TASK_PREFIXES: [&str; 5] = ["進行中_", "完了_", "保留_", "中断_", "候補_"];
/// 旧版の `DEFAULT_EXCLUDE`(39 行)。
pub const DEFAULT_EXCLUDE: &str =
    r"(^|/)\.claude/(reviews(/|$)|grasp\.md$|settings\.local\.json$|\.understand-project-done$)";

/// 旧版の `GuardError` の型名。
pub const GUARD_ERROR: &str = "GuardError";

/// 監督の子の印。入口は、[`check_process_arguments`] が値を返すときだけ [`check_process_child`] へ入る。
pub const CHECK_PROCESS_ARGUMENT: &str = "--review-guard-check-process";

pub fn exception(type_name: &str, message: Cps) -> PyException {
    PyException::with_cps(
        type_name,
        CodepointString::try_from_codepoints(message).expect("文字番号は範囲内"),
    )
}

pub fn guard_error(message: &str) -> PyException {
    PyException::new(GUARD_ERROR, message)
}

/// `raise GuardError(message) from cause`。
pub fn caused(message: &str, cause: PyException) -> PyException {
    let mut error = guard_error(message).during(cause);
    error.explicit_cause = true;
    error
}

pub fn interrupt() -> PyException {
    PyException::new("KeyboardInterrupt", "")
}

/// `main` の `except` が捕まえる型(1495 行)。`RecursionError` などの `RuntimeError` は捕まえない。
fn caught_by_main(error: &PyException) -> bool {
    // `binascii.Error`(base64 の誤り)は `ValueError` の下位の型。共通の型の表には無い。
    [
        GUARD_ERROR,
        "binascii.Error",
        "OSError",
        "SubprocessError",
        "ValueError",
        "KeyError",
        "TypeError",
    ]
    .iter()
    .any(|base| error.is_instance(base))
}

fn lossy(text: &[u32]) -> String {
    crate::commands::environment_guard::error::cps_to_lossy(text)
}

// ---------------------------------------------------------------- 再帰の深さ

thread_local! {
    /// 旧版の今のフレームの深さ(`<module>` が 1)と、整数の桁の上限。
    static CONTEXT: Cell<(usize, usize)> = const { Cell::new((1, PyCtx::DEFAULT_MAX_STR_DIGITS)) };
}

/// 旧版の関数 1 つのフレーム。捨てると、呼んだ側の深さへ戻る。
pub struct Frame;

/// 旧版の関数に入る。JSON を扱う関数へ至る関数だけが呼ぶ(深さは JSON の入れ子の上限にだけ効く)。
pub fn frame() -> Frame {
    CONTEXT.set((CONTEXT.get().0 + 1, CONTEXT.get().1));
    Frame
}

impl Drop for Frame {
    fn drop(&mut self) {
        CONTEXT.set((CONTEXT.get().0 - 1, CONTEXT.get().1));
    }
}

/// 今のフレームから JSON の関数を呼ぶときの状態。
pub fn json_context() -> PyCtx {
    let (depth, max_str_digits) = CONTEXT.get();
    PyCtx {
        depth,
        max_str_digits,
    }
}

// ---------------------------------------------------------------- 1 回の実行の状態

/// 時間の上限。`seconds` は文に出す旧版の書式(`120`)。
#[derive(Clone, Copy, Debug)]
pub struct Limit {
    pub seconds: f64,
}

impl Limit {
    pub const fn new(seconds: f64) -> Self {
        Self { seconds }
    }

    pub fn duration(self) -> Duration {
        Duration::from_secs_f64(self.seconds)
    }
}

impl std::fmt::Display for Limit {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.seconds)
    }
}

/// 旧版の上限の値。短くできるのは、検査専用の入口だけ。
#[derive(Clone, Copy, Debug)]
pub struct Limits {
    /// 旧版の `MAX_FILE_BYTES`(57 行)。
    pub max_file_bytes: i64,
    /// 旧版の `MAX_READ_SECONDS`(58 行)。
    pub max_read_seconds: f64,
    /// 事前検査の子(641 行)。
    pub precheck_timeout: Limit,
    /// `git` と `grep`(224・302 行)。
    pub child_timeout: Limit,
}

impl Limits {
    pub const LEGACY: Self = Self {
        max_file_bytes: 64 * 1024 * 1024,
        max_read_seconds: 15.0,
        precheck_timeout: Limit::new(120.0),
        child_timeout: Limit::new(30.0),
    };
}

/// 1 回の実行の状態。旧版の 2 つの大域変数(`TASK_SOURCE`・`TASK_ROOT`)と、環境・標準の出力・差し込みを持つ。
pub struct Guard<'a> {
    pub inject: Box<dyn Inject + 'a>,
    pub limits: Limits,
    /// 旧 `os.environ`。事前検査が `GIT_CONFIG_*` を足す。
    pub environ: PythonEnviron,
    /// 外部の本文を使うときの `TASK_SOURCE`。`None` は空の辞書。
    pub task_source: Option<source::TaskSource>,
    /// `TASK_ROOT`。`configure_source` が決める。
    pub task_root: Option<PyPath>,
    pub stdout: PyStream<'a>,
    pub stderr: PyStream<'a>,
    /// 起動の直後に控えた、自分の実行ファイル。
    pub executable: &'a precheck::Executable,
    /// git に渡す組の控え(旧 `GIT_ENVS`)。
    pub git_envs: dev_workflow_core::git_env::Held,
    /// 単体検査だけ: 組を作る子を起動しない。
    #[cfg(test)]
    pub without_git_env: bool,
}

impl Guard<'_> {
    /// `SIGINT` の印があれば `KeyboardInterrupt`。OS の呼出しの前後と、書く前に呼ぶ。
    pub fn check(&self) -> Result<(), PyException> {
        if os::take_sigint() {
            return Err(interrupt());
        }
        Ok(())
    }

    fn point(
        &mut self,
        site: &'static str,
        phase: Phase,
        subject: Option<&PyPath>,
    ) -> Result<(), PyException> {
        let subject = match subject {
            Some(path) if self.inject.active() => Some(paths::absolute(path)?.to_cps()),
            _ => None,
        };
        let failure = self.inject.at(site, phase, subject.as_ref());
        self.check()?;
        match failure {
            Some(errno) => Err(from_io(&std::io::Error::from_raw_os_error(errno), None)),
            None => Ok(()),
        }
    }

    /// 地点 1 つ分の呼出し。`subject` は、その呼出しの対象のパス。
    pub fn through<T>(
        &mut self,
        site: &'static str,
        subject: Option<&PyPath>,
        call: impl FnOnce(&mut Self) -> Result<T, PyException>,
    ) -> Result<T, PyException> {
        self.point(site, Phase::Before, subject)?;
        let value = call(self)?;
        self.point(site, Phase::After, subject)?;
        Ok(value)
    }

    /// OS の呼出し 1 つ。`filename` は、旧版の `OSError` に添う名前。
    pub fn os<T>(
        &mut self,
        filename: Option<&[u32]>,
        call: impl FnMut() -> std::io::Result<T>,
    ) -> Result<T, PyException> {
        self.check()?;
        let result = os::retry(call);
        self.check()?;
        result.map_err(|error| from_io(&error, filename))
    }

    /// 地点のある OS の呼出し。
    pub fn call<T>(
        &mut self,
        site: &'static str,
        subject: Option<&PyPath>,
        filename: Option<&[u32]>,
        call: impl FnMut() -> std::io::Result<T>,
    ) -> Result<T, PyException> {
        self.through(site, subject, |guard| guard.os(filename, call))
    }

    /// `print(text)`。
    pub fn print(&mut self, text: &[u32]) -> Result<(), PyException> {
        self.through(sites::PRINT, None, |guard| guard.stdout.print(text))
    }

    /// `print(text, file=sys.stderr)`。
    pub fn print_error(&mut self, text: &[u32]) -> Result<(), PyException> {
        self.through(sites::PRINT, None, |guard| guard.stderr.print(text))
    }
}

// ---------------------------------------------------------------- main

/// コマンドの本体。
pub type Handler = fn(&mut Guard<'_>, &Args) -> Result<i64, PyException>;

/// 検査専用の入口が変える所。製品の経路は [`Hooks::default`]。
pub struct Hooks<'a> {
    pub inject: Box<dyn Inject + Send + 'a>,
    pub limits: Limits,
    /// 解析が成功した後、事前検査の前に、代わりに動かす物。
    pub parsed: Option<Handler>,
}

impl Default for Hooks<'_> {
    fn default() -> Self {
        Self {
            inject: Box::new(inject::Plain),
            limits: Limits::LEGACY,
            parsed: None,
        }
    }
}

fn handler(command: &str) -> Handler {
    match command {
        "start" => start::start,
        "take" => take::take,
        "seal" => seal::seal,
        "verify" => verify::verify,
        "attest" => attest::attest,
        "finalize" => finalize::finalize,
        _ => evidence::pr_evidence,
    }
}

/// 今の時刻(C の `time(NULL)` と同じく、秒で切り捨てる)。
fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |elapsed| {
            i64::try_from(elapsed.as_secs()).unwrap_or(i64::MAX)
        })
}

/// 時刻帯を決める環境。Mac の部品は、libc がプロセスの環境から読む。
fn time_env(guard: &Guard<'_>) -> HostEnv {
    time_env_of(&guard.environ)
}

fn time_env_of(environ: &PythonEnviron) -> HostEnv {
    let value = |name: &[u8]| environ.get(name).map(<[u8]>::to_vec);
    HostEnv {
        tz: value(b"TZ"),
        tzdir: value(b"TZDIR"),
        ..HostEnv::default()
    }
}

/// 旧版 `main`(1488 行)。戻り値は終了値。
fn main(
    guard: &mut Guard<'_>,
    executable: &precheck::Executable,
    arguments: &[Cps],
    env: &Env,
    docstrings: bool,
    parsed: Option<Handler>,
) -> Result<i64, PyException> {
    // 旧版は、壊れた時刻帯では `import time` の所で止まる。引数の解析より前に、捕まえない誤りにする。
    import_time(&time_env(guard), now())?;
    let _frame = frame();
    let arg_env = ArgEnv {
        columns: env.columns.clone(),
        terminal_columns: env.terminal_columns,
        max_str_digits: env.max_str_digits,
    };
    let mut args = match Args::parse(arguments, &arg_env, docstrings) {
        Ok(args) => args,
        Err(exit) => {
            for (kind, text) in &exit.outputs {
                guard.check()?;
                match kind {
                    StreamKind::Stdout => guard.stdout.write_text(text)?,
                    StreamKind::Stderr => guard.stderr.write_text(text)?,
                }
            }
            return Ok(i64::from(exit.code));
        }
    };
    if let Some(parsed) = parsed {
        return parsed(guard, &args);
    }
    let result = precheck::precheck(guard, executable, &args).and_then(|()| {
        args.default_reviewer();
        match args.command() {
            // 監督の子も、控えた自分の実行ファイルから起動する。
            "run-checks" => run_checks::run_checks(guard, executable, &args),
            command => handler(command)(guard, &args),
        }
    });
    let code = match result {
        Err(error) if caught_by_main(&error) => {
            let line = [&lit("ERROR: "), error.message.as_codepoints()].concat();
            guard
                .print_error(&line)
                .map_err(|failure| failure.during(error))?;
            2
        }
        other => other?,
    };
    guard.point(sites::MAIN_RETURN, Phase::Before, None)?;
    Ok(code)
}

/// `write(2)` を直接呼ぶ `File` と、`st_blksize`。
fn raw_sink(fd: impl AsFd) -> std::io::Result<(std::fs::File, usize)> {
    let file = std::fs::File::from(fd.as_fd().try_clone_to_owned()?);
    let blksize = file
        .metadata()
        .map_or(0, |m| usize::try_from(m.blksize()).unwrap_or(0));
    Ok((file, blksize))
}

/// 旧 Python の設定の段階の誤り。`SIGPIPE` を無視にする前なので、親から受け継いだ扱いのまま書く。
fn config_fatal(text: &str) -> u8 {
    if os::inherited_sigpipe() != Some(os::Disposition::Ignore) {
        let _ = os::signal_set_default(os::SIGPIPE);
    }
    let _ = std::io::stderr().write_all(text.as_bytes());
    1
}

/// `PYTHONOPTIMIZE` が 2 以上か(旧版の docstring が消え、`-h` の説明が出ない)。`atoi` と同じ読み方で、負の値と
/// 数でない値は 1 になる。
fn docstrings_removed(value: Option<&[u8]>) -> bool {
    let Some(value) = value.filter(|value| !value.is_empty()) else {
        return false;
    };
    let text = String::from_utf8_lossy(value);
    let text = text.trim_start_matches([' ', '\t', '\n', '\r', '\x0b', '\x0c']);
    let text = text.strip_prefix('+').unwrap_or(text);
    // 途中に数字でない字があれば、旧 Python は読めない値として 1 にする。
    !text.is_empty()
        && text.bytes().all(|byte| byte.is_ascii_digit())
        && text
            .trim_start_matches('0')
            .parse::<i32>()
            .is_ok_and(|level| level >= 2)
}

/// 本体を動かすスレッドのスタックの大きさ(予約するだけで、使った分だけ確保される)。
const STACK_BYTES: usize = 128 * 1024 * 1024;

/// 先頭の引数が監督の子の印に完全に一致するときだけ、残りの引数を返す。
pub fn check_process_arguments(arguments: &[std::ffi::OsString]) -> Option<&[std::ffi::OsString]> {
    let (first, rest) = arguments.split_first()?;
    (first == CHECK_PROCESS_ARGUMENT).then_some(rest)
}

/// 監督の子の入口(旧版は、隣の `check-process.py` を `python3 -B` で起動する)。`arguments` は、印の後ろ。
///
/// 旧 `check-process.py` も、壊れた時刻帯では `import time` の所で止まる。`run` は R4Q の入口。
pub fn check_process_child(
    arguments: &[std::ffi::OsString],
    run: fn(&[std::ffi::OsString]) -> u8,
) -> u8 {
    if let Err(error) = import_time(&time_env_of(&PythonEnviron::from_process()), now()) {
        let report = pystr::encode_backslashreplace(&error.uncaught_report());
        let _ = std::io::stderr().write_all(&report);
        return 1;
    }
    run(arguments)
}

/// 旧版を `python3 -B review-guard.py <arguments>` で起動したときと同じ流れ。戻り値は終了値。
///
/// 旧版の再帰の上限まで入れ子の JSON を本物の再帰で読むには、主スレッドの既定のスタックでは足りない。上限の数え方は
/// 変えず、足りないスタックだけを別スレッドで補う(R4L と同じ形)。
pub fn run_process(arguments: &[std::ffi::OsString], hooks: Hooks<'_>) -> u8 {
    // `SIGINT` は本体のスレッドで受け、待っているシステムコールを旧版と同じく `EINTR` で戻す。
    let inherited = block_interrupt_in_this_thread();
    let restore = || {
        if let Some(mask) = &inherited {
            restore_signal_mask_in_this_thread(mask);
        }
    };
    let slot = std::sync::Mutex::new(Some(hooks));
    let body = || {
        restore();
        let hooks = slot.lock().ok().and_then(|mut slot| slot.take());
        hooks.map_or(1, |hooks| run_process_inner(arguments, hooks))
    };
    let code = std::thread::scope(|scope| {
        std::thread::Builder::new()
            .name("review-guard".to_owned())
            .stack_size(STACK_BYTES)
            .spawn_scoped(scope, body)
            .map(|thread| thread.join().unwrap_or(1))
    });
    // 別スレッドを作れない環境では、今のスレッドで動かす。
    let code = code.unwrap_or_else(|_| body());
    // 本体が終わった後に届いた `SIGINT` は、主スレッドで保留になっている。ここで届かせる。
    restore();
    code
}

fn run_process_inner(arguments: &[std::ffi::OsString], mut hooks: Hooks<'_>) -> u8 {
    // `SIGCHLD` を無視した起動では、子の終わり方を受け取れない。子の失敗を見落とさないよう、最初に既定へ戻す。
    let child_signal = dev_workflow_platform::implement_guard::SIGCHLD;
    if os::signal_disposition(child_signal).is_ok_and(|found| found != os::Disposition::Default)
        && os::signal_set_default(child_signal).is_err()
    {
        let _ = std::io::stderr().write_all("ERROR: 子の終わりを受け取れない\n".as_bytes());
        return 2;
    }
    let locale = os::coerce_c_locale_reading_setting();
    if let Some(warning) = &locale.coercion_warning {
        os::write_before_signal_setup(warning.as_bytes());
    }
    let environ = PythonEnviron::from_process();
    let var = |name: &str| environ.get(name.as_bytes());
    if !startup::hash_seed_is_valid(var("PYTHONHASHSEED")) {
        return config_fatal(startup::HASH_SEED_FATAL);
    }
    let Ok(env) = Env::from_values(
        var("COLUMNS"),
        dev_workflow_platform::r4b_process::stdout_columns(),
        var("PYTHONUNBUFFERED"),
        var("PYTHONINTMAXSTRDIGITS"),
    ) else {
        return config_fatal(INT_MAX_STR_DIGITS_FATAL);
    };
    let docstrings = !docstrings_removed(var("PYTHONOPTIMIZE"));
    let _ = os::ignore_parent_signals();
    let interruptible = os::install_sigint_handler().unwrap_or(false);
    let is_directory = |fd: std::os::fd::BorrowedFd<'_>| {
        os::fstat(fd).is_ok_and(|stat| stat.kind() == os::S_IFDIR)
    };
    let directories = [
        is_directory(std::io::stdin().as_fd()),
        is_directory(std::io::stdout().as_fd()),
        is_directory(std::io::stderr().as_fd()),
    ];
    if let Some(diagnostic) = startup::directory_fatal(directories, os::current_thread_id()) {
        let _ = std::io::stderr().write_all(diagnostic.as_bytes());
        return 1;
    }
    let (Ok((mut out_file, out_block)), Ok((mut err_file, err_block))) =
        (raw_sink(std::io::stdout()), raw_sink(std::io::stderr()))
    else {
        return 1;
    };
    // 自分の実行ファイルのパスと実体を、ほかの何よりも先に控える(作業場所を変える前)。
    let executable = precheck::Executable::capture(hooks.inject.as_mut());
    CONTEXT.set((1, env.max_str_digits));
    let mut guard = Guard {
        inject: hooks.inject,
        limits: hooks.limits,
        environ,
        task_source: None,
        task_root: None,
        stdout: PyStream::new(
            &mut out_file,
            StreamKind::Stdout,
            env.unbuffered,
            out_block,
            std::io::stdout().is_terminal(),
        ),
        stderr: PyStream::new(
            &mut err_file,
            StreamKind::Stderr,
            env.unbuffered,
            err_block,
            false,
        ),
        executable: &executable,
        git_envs: Default::default(),
        #[cfg(test)]
        without_git_env: false,
    };
    if locale.legacy_warning {
        let text = os::LEGACY_LOCALE_WARNING;
        if guard.stderr.write_text(&cps(text)).is_err() {
            let _ = std::io::stderr().write_all(text.as_bytes());
        }
    }
    let arguments: Vec<Cps> = arguments
        .iter()
        .map(|argument| decode_fs(argument.as_bytes()))
        .collect();
    let mut result = main(
        &mut guard,
        &executable,
        &arguments,
        &env,
        docstrings,
        hooks.parsed,
    );
    if interruptible && result.is_ok() && os::take_sigint() {
        result = Err(interrupt());
    }
    // 旧 Python の `flush_io`: 標準エラー、標準出力の順。失敗は捨てる。
    let _ = guard.stderr.flush();
    let _ = guard.stdout.flush();
    let interrupted = matches!(&result, Err(error) if error.type_name == "KeyboardInterrupt");
    let status = match result {
        Ok(code) => i32::try_from(code & 0xff).unwrap_or(1),
        Err(error) => {
            let _ = guard.stderr.write_text(&error.uncaught_report());
            1
        }
    };
    let status = flush_streams(&mut guard.stdout, &mut guard.stderr).unwrap_or(status);
    if interrupted {
        // 捕まえない `KeyboardInterrupt` は、旧版と同じく信号で終わる(終われなければ 130)。
        return u8::try_from(os::die_by_sigint()).unwrap_or(130);
    }
    u8::try_from(status).unwrap_or(1)
}

/// `'…'` の形(`repr(str)`)を UTF-8 の文字列で返す。サロゲートは逆斜線の形になる。
fn shown(text: &[u32]) -> String {
    lossy(&pystr::repr(text))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_legacy_limits_are_unchanged() {
        let limits = Limits::LEGACY;
        assert_eq!(limits.max_file_bytes, 67_108_864);
        assert_eq!(limits.max_read_seconds, 15.0);
        assert_eq!(limits.precheck_timeout.to_string(), "120");
        assert_eq!(limits.precheck_timeout.duration(), Duration::from_secs(120));
        assert_eq!(limits.child_timeout.duration(), Duration::from_secs(30));
        assert_eq!(Limit::new(0.5).to_string(), "0.5");
    }

    #[test]
    fn main_catches_only_the_legacy_types() {
        for name in [
            "GuardError",
            "FileNotFoundError",
            "TimeoutExpired",
            "UnicodeDecodeError",
            "KeyError",
            "TypeError",
            "binascii.Error",
        ] {
            assert!(caught_by_main(&PyException::new(name, "")), "{name}");
        }
        for name in [
            "RuntimeError",
            "RecursionError",
            "AttributeError",
            "IndexError",
            "KeyboardInterrupt",
        ] {
            assert!(!caught_by_main(&PyException::new(name, "")), "{name}");
        }
    }

    // Mac は、libc がプロセスの環境の `TZ` を読む。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_broken_time_zone_stops_every_command_before_its_arguments() {
        let dir = testing::Scratch::new();
        // 版 1 の TZif。型の数・時差・略称の 1 バイト目を変える。
        let zone = |types: u32, offset: i32, letter: u8| {
            let mut raw = b"TZif".to_vec();
            raw.extend([0; 16]);
            for count in [0, 0, 0, 0, types, types * 2] {
                raw.extend(count.to_be_bytes());
            }
            for _ in 0..types {
                raw.extend(offset.to_be_bytes());
                raw.extend([0, 0, letter, 0]);
            }
            raw
        };
        let offset = "invalid GMT offset";
        let letter = "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte";
        let env = Env::from_values(None, 80, None, None).unwrap();
        let mut plain = inject::Plain;
        let executable = precheck::Executable::capture(&mut plain);
        for (raw, kind, reason) in [
            (zone(0, 0, 0), "RuntimeError", offset),
            (zone(1, 172_801, b'A'), "RuntimeError", offset),
            (zone(1, 0, 0xff), "UnicodeDecodeError", letter),
        ] {
            let path = dir.write("zone", &raw);
            for command in args::COMMANDS {
                let mut held = dir.guard();
                held.environ.insert(b"TZ", path.as_os_str().as_bytes());
                let line = [cps(command), cps("--unknown")];
                let error = main(&mut held, &executable, &line, &env, true, None).unwrap_err();
                assert_eq!(error.type_name, kind, "{command}");
                assert_eq!(testing::message::<()>(Err(error)), reason);
                // 壊れていなければ、引数の誤りまで進む。
                held.environ.insert(b"TZ", b"UTC0");
                let code = main(&mut held, &executable, &line, &env, true, None);
                assert_eq!(code.unwrap(), 2);
            }
        }
    }

    #[test]
    fn only_the_exact_first_argument_enters_the_monitor() {
        let enters = |line: &[&str]| {
            let line: Vec<std::ffi::OsString> = line.iter().map(Into::into).collect();
            check_process_arguments(&line).map(<[_]>::len)
        };
        assert_eq!(enters(&[CHECK_PROCESS_ARGUMENT]), Some(0));
        assert_eq!(enters(&[CHECK_PROCESS_ARGUMENT, "--linux", "x"]), Some(2));
        for line in [
            &[][..],
            &["run-checks", CHECK_PROCESS_ARGUMENT],
            &["--review-guard-check-process="],
            &["--review-guard-check-process=x"],
            &["--review-guard-check-process2"],
            &["--review-guard-check-proces"],
            &[" --review-guard-check-process"],
            &["-review-guard-check-process"],
        ] {
            assert_eq!(enters(line), None, "{line:?}");
        }
    }

    #[test]
    fn docstrings_disappear_from_level_two() {
        for value in ["2", "10", " +2", "002"] {
            assert!(docstrings_removed(Some(value.as_bytes())), "{value}");
        }
        for value in ["", "0", "1", "x", "2x", "-2", "99999999999"] {
            assert!(!docstrings_removed(Some(value.as_bytes())), "{value}");
        }
        assert!(!docstrings_removed(None));
    }
}
