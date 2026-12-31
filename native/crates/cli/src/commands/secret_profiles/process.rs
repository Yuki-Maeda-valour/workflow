//! 旧 Python 3.10 の起動・標準の出力・子の起動・終わり方。`secret-profiles.py` と `integrate-guard.py` の入口が使う。
//!
//! 差し込みの口([`Inject`])も持つ。製品の経路は [`Plain`](何もしない)で、環境変数は読まない(検査専用の入口だけが読む)。
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pystr::{cps, decode_fs, repr, to_string};
use crate::commands::environment_guard::runtime::{
    Env, INT_MAX_STR_DIGITS_FATAL, PyStream, StreamKind, finalize,
};
use crate::commands::environment_guard::startup;
use crate::commands::environment_guard::subcommand_args::{ArgEnv, Exit};
use crate::commands::host_check::localtime::import_time;
use crate::commands::host_check::runtime::HostEnv;
use dev_workflow_platform::diff_snapshot::fs::{TraceDescriptor, trace_descriptor};
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::loop_startup::{
    block_interrupt_in_this_thread, restore_signal_mask_in_this_thread,
};
use dev_workflow_platform::publish_guard::{
    ChildCommand, Completed, ExecStage, PythonEnviron, RunError, SpawnError, run,
};
use std::io::{IsTerminal, Write};
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::time::Duration;

/// 文字番号の列(旧 Python の `str`)。
pub type Cps = Vec<u32>;

// ---------------------------------------------------------------- 差し込み

/// 地点の前後。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Phase {
    Before,
    After,
}

impl Phase {
    pub fn name(self) -> &'static str {
        match self {
            Phase::Before => "before",
            Phase::After => "after",
        }
    }
}

/// 決まった地点で変化を起こす口。どの関数も、既定では何も変えない。
pub trait Inject {
    /// 地点を通る。`Some(errno)` なら、その呼出しを行わず、その番号の `OSError` にする(`Before` だけ)。
    fn at(&mut self, _site: &'static str, _phase: Phase, _subject: Option<&[u32]>) -> Option<i32> {
        None
    }

    /// 旧版は通るが、ここでは変化を起こせない地点。回数だけを数える。
    fn skip(&mut self, _site: &'static str, _phase: Phase, _subject: Option<&[u32]>) {}
}

/// 差し込みなし。
pub struct Plain;

impl Inject for Plain {}

pub fn interrupt() -> PyException {
    PyException::new("KeyboardInterrupt", "")
}

/// `SIGINT` の印があれば `KeyboardInterrupt`。OS の呼出しの前後と、書く前に呼ぶ。
pub fn check() -> Result<(), PyException> {
    if os::take_sigint() {
        return Err(interrupt());
    }
    Ok(())
}

/// どちらの旧版にもある地点: `print(…, file=sys.stderr)` と、`main` が値を返した直後。
pub const PRINT: &str = "print";
pub const MAIN_RETURN: &str = "main:return";

/// 地点の片側。
pub fn point(
    inject: &mut dyn Inject,
    site: &'static str,
    phase: Phase,
    subject: Option<&[u32]>,
) -> Result<(), PyException> {
    let failure = inject.at(site, phase, subject);
    check()?;
    match failure {
        Some(errno) => Err(from_io(&std::io::Error::from_raw_os_error(errno), None)),
        None => Ok(()),
    }
}

/// 地点 1 つ分の呼出し。
pub fn through<T>(
    inject: &mut dyn Inject,
    site: &'static str,
    subject: Option<&[u32]>,
    call: impl FnOnce() -> Result<T, PyException>,
) -> Result<T, PyException> {
    point(inject, site, Phase::Before, subject)?;
    let value = call()?;
    point(inject, site, Phase::After, subject)?;
    Ok(value)
}

// ---------------------------------------------------------------- 子の起動

/// 子 1 つの起動の指定。旧 `subprocess.run(args, …, env=env, timeout=timeout, check=False)`。
pub struct Launch<'a> {
    pub args: &'a [Vec<u8>],
    pub env: &'a PythonEnviron,
    /// 実行するファイル。`None` は `args[0]` を `PATH` で探す。
    pub executable: Option<&'a [u8]>,
    /// `None` は `/dev/null`。
    pub input: Option<&'a [u8]>,
    pub seconds: f64,
}

/// 子を動かす。失敗は旧版と同じ型の例外(`TimeoutExpired`・`OSError`・`ValueError`)。
pub fn launch(spec: &Launch<'_>) -> Result<Completed, PyException> {
    let command = ChildCommand {
        args: spec.args,
        env: spec.env,
        executable: spec.executable,
        input: spec.input,
    };
    let timeout = Duration::from_secs_f64(spec.seconds);
    let result = run(&command, Some(timeout), &mut os::take_sigint);
    check()?;
    let name = decode_fs(&spec.args[0]);
    result.map_err(|error| match error {
        RunError::Interrupted => interrupt(),
        RunError::Timeout { .. } => {
            let shown: Vec<String> = spec
                .args
                .iter()
                .map(|arg| to_string(&repr(&decode_fs(arg))))
                .collect();
            // 旧版は、入力を渡す `grep` だけを組(`(…)`)で、ほかは一覧(`[…]`)で渡す。
            let (open, close) = if spec.input.is_some() {
                ('(', ')')
            } else {
                ('[', ']')
            };
            PyException::new(
                "TimeoutExpired",
                &format!(
                    "Command '{open}{}{close}' timed out after {} seconds",
                    shown.join(", "),
                    spec.seconds
                ),
            )
        }
        RunError::Spawn(SpawnError::Value(_)) => PyException::value_error("embedded null byte"),
        RunError::Spawn(SpawnError::Child(failure)) => {
            let file = (failure.stage == ExecStage::Exec).then_some(&name[..]);
            from_io(&failure.errno.into(), file)
        }
        RunError::Spawn(SpawnError::DevNull(errno)) => {
            from_io(&errno.into(), Some(&cps("/dev/null")))
        }
        RunError::Spawn(SpawnError::Os(errno)) | RunError::Os(errno) => {
            from_io(&errno.into(), None)
        }
    })
}

/// 旧版が「子を起動して結果を得られない」として捕まえる型(`OSError`・`TimeoutExpired`)。
pub fn is_child_failure(error: &PyException) -> bool {
    error.is_instance("OSError") || error.is_instance("TimeoutExpired")
}

// ---------------------------------------------------------------- 標準の出力

/// 標準出力と標準エラー。起動時に閉じていた口は、旧版の `sys.stdout`・`sys.stderr` が `None` になるのに合わせる。
pub struct Streams {
    stdout: PyStream<'static>,
    stderr: PyStream<'static>,
    /// 標準出力・標準エラーが起動時に閉じていたか。
    closed: [bool; 2],
}

fn none_attribute(name: &str) -> PyException {
    PyException::new(
        "AttributeError",
        &format!("'NoneType' object has no attribute '{name}'"),
    )
}

/// `write(2)` を直接呼ぶ口。大きさは `st_blksize`。閉じていた口は捨てる口にする。
fn stream(
    fd: BorrowedFd<'_>,
    kind: StreamKind,
    unbuffered: bool,
    closed: bool,
) -> std::io::Result<PyStream<'static>> {
    if closed {
        // 旧版と同じく、プロセスが終わるまで持ち続ける 1 個。
        let sink = Box::leak(Box::new(std::io::sink()));
        return Ok(PyStream::new(sink, kind, unbuffered, 0, false));
    }
    let file = std::fs::File::from(fd.try_clone_to_owned()?);
    let size = file
        .metadata()
        .map_or(0, |found| usize::try_from(found.blksize()).unwrap_or(0));
    let tty = kind == StreamKind::Stdout && fd.is_terminal();
    let file = Box::leak(Box::new(file));
    Ok(PyStream::new(file, kind, unbuffered, size, tty))
}

impl Streams {
    fn open(unbuffered: bool) -> std::io::Result<Self> {
        let closed = [1, 2].map(|fd| trace_descriptor(fd) == TraceDescriptor::Closed);
        let (out, err) = (std::io::stdout(), std::io::stderr());
        Ok(Self {
            stdout: stream(out.as_fd(), StreamKind::Stdout, unbuffered, closed[0])?,
            stderr: stream(err.as_fd(), StreamKind::Stderr, unbuffered, closed[1])?,
            closed,
        })
    }

    /// 出力を捨てる口。
    #[cfg(test)]
    pub fn discard(closed: [bool; 2]) -> Self {
        let sink = |kind| {
            let out = Box::leak(Box::new(std::io::sink()));
            PyStream::new(out, kind, false, 4096, false)
        };
        Self {
            stdout: sink(StreamKind::Stdout),
            stderr: sink(StreamKind::Stderr),
            closed,
        }
    }

    /// 標準出力を渡した入れ物へ、書いたらすぐに書き出す口。標準エラーは捨てる。
    #[cfg(test)]
    pub fn capture(out: &'static mut std::fs::File) -> Self {
        let mut streams = Self::discard([false; 2]);
        streams.stdout = PyStream::new(out, StreamKind::Stdout, true, 0, false);
        streams
    }

    /// `sys.stdout.write(text)`。
    pub fn write(&mut self, text: &[u32]) -> Result<(), PyException> {
        if self.closed[0] {
            return Err(none_attribute("write"));
        }
        self.stdout.write_text(text)
    }

    /// `sys.stdout.buffer.write(raw)`。
    pub fn write_buffer(&mut self, raw: &[u8]) -> Result<(), PyException> {
        if self.closed[0] {
            return Err(none_attribute("buffer"));
        }
        self.stdout.write_buffer(raw)
    }

    /// `print(text, file=sys.stderr)`。`file=None` は標準出力へ、それも無ければ何も書かない。
    pub fn print_error(&mut self, text: &[u32]) -> Result<(), PyException> {
        match self.closed {
            [_, false] => self.stderr.print(text),
            [false, true] => self.stdout.print(text),
            [true, true] => Ok(()),
        }
    }

    /// `argparse` の誤りかヘルプの出力。戻り値は終了値。
    pub(crate) fn show_exit(&mut self, exit: &Exit) -> Result<i64, PyException> {
        for (index, (kind, text)) in exit.outputs.iter().enumerate() {
            check()?;
            // 閉じた口の代わり: `print_usage(None)` は標準出力、`_print_message(…, None)` は標準エラー。
            let to_stderr = match kind {
                StreamKind::Stdout => self.closed[0],
                StreamKind::Stderr => !(self.closed[1] && index == 0 && !self.closed[0]),
            };
            match (to_stderr, self.closed[1]) {
                (false, _) => self.stdout.write_text(text)?,
                (true, false) => self.stderr.write_text(text)?,
                (true, true) => return Err(none_attribute("write")),
            }
        }
        Ok(i64::from(exit.code))
    }
}

// ---------------------------------------------------------------- 起動と終わり

/// 旧版が起動時に決める物。
pub struct Startup {
    /// 旧 `os.environ`。
    pub environ: PythonEnviron,
    pub(crate) arg_env: ArgEnv,
    /// `PYTHONINTMAXSTRDIGITS`(0 は無制限)。
    pub max_str_digits: usize,
    /// 旧版の docstring が残る起動か(`PYTHONOPTIMIZE` が 2 以上なら消える)。
    pub docstrings: bool,
    /// Linux で `SIGCHLD` を無視して起動された。旧版は子の終了値を全部 0 と読む(Mac の旧版は本当の値を読む)。
    pub child_status_lost: bool,
    pub arguments: Vec<Cps>,
}

/// 旧版の `import` から `main` の終わりまで。壊れた時刻帯では、引数を読む前に止まる。
pub fn start(
    startup: Startup,
    streams: &mut Streams,
    main: Box<Main<'_>>,
) -> Result<i64, PyException> {
    import_time_of(&startup.environ)?;
    main(startup, streams)
}

/// 旧版の `main`。戻り値は終了値。
pub type Main<'a> = dyn FnOnce(Startup, &mut Streams) -> Result<i64, PyException> + Send + 'a;

/// 本体を動かすスレッドのスタックの大きさ(予約するだけで、使った分だけ確保される)。
const STACK_BYTES: usize = 128 * 1024 * 1024;

/// 旧版を `python3 -B <名前> <arguments>` で起動したときと同じ流れ。戻り値は終了値。
///
/// 旧版の再帰の上限まで入れ子の入力を本物の再帰で読むため、足りないスタックを別スレッドで補う(R4V と同じ形)。
pub fn run_process(name: &str, arguments: &[std::ffi::OsString], main: Box<Main<'_>>) -> u8 {
    // `SIGINT` は本体のスレッドで受け、待っているシステムコールを旧版と同じく `EINTR` で戻す。
    let inherited = block_interrupt_in_this_thread();
    let restore = || {
        if let Some(mask) = &inherited {
            restore_signal_mask_in_this_thread(mask);
        }
    };
    let slot = std::sync::Mutex::new(Some(main));
    let body = || {
        restore();
        let main = slot.lock().ok().and_then(|mut slot| slot.take());
        main.map_or(1, |main| run_inner(arguments, main))
    };
    let code = std::thread::scope(|scope| {
        std::thread::Builder::new()
            .name(name.to_owned())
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

/// 旧 Python の設定の段階の誤り。`SIGPIPE` を無視にする前なので、親から受け継いだ扱いのまま書く。
fn config_fatal(text: &str) -> u8 {
    if os::inherited_sigpipe() != Some(os::Disposition::Ignore) {
        let _ = os::signal_set_default(os::SIGPIPE);
    }
    let _ = std::io::stderr().write_all(text.as_bytes());
    1
}

/// `PYTHONOPTIMIZE` が 2 以上か。`atoi` と同じ読み方で、負の値と数でない値は 1 になる。
fn docstrings_removed(value: Option<&[u8]>) -> bool {
    let text = String::from_utf8_lossy(value.unwrap_or_default());
    let text = text.trim_start_matches([' ', '\t', '\n', '\r', '\x0b', '\x0c']);
    let text = text.strip_prefix('+').unwrap_or(text);
    text.bytes().all(|byte| byte.is_ascii_digit())
        && text
            .trim_start_matches('0')
            .parse::<i32>()
            .is_ok_and(|level| level >= 2)
}

/// 今の時刻(C の `time(NULL)` と同じく、秒で切り捨てる)。
fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |elapsed| {
            i64::try_from(elapsed.as_secs()).unwrap_or(i64::MAX)
        })
}

/// 旧版の `import time`。Mac の部品は、libc がプロセスの環境から読む。
fn import_time_of(environ: &PythonEnviron) -> Result<(), PyException> {
    let value = |name: &[u8]| environ.get(name).map(<[u8]>::to_vec);
    let env = HostEnv {
        tz: value(b"TZ"),
        tzdir: value(b"TZDIR"),
        ..HostEnv::default()
    };
    import_time(&env, now())
}

/// 捕まえない例外の表示の型名(標準ライブラリの型は、モジュールの名前が付く)。
fn qualified(mut error: PyException) -> PyException {
    let module = match error.type_name.as_str() {
        "TimeoutExpired" => "subprocess.",
        "JSONDecodeError" => "json.decoder.",
        _ => "",
    };
    error.type_name.insert_str(0, module);
    error.context = error.context.map(|context| Box::new(qualified(*context)));
    error
}

fn run_inner(arguments: &[std::ffi::OsString], main: Box<Main<'_>>) -> u8 {
    // 無視したままでは子の終わり方を受け取れない。無視されていたことを控えて、最初に既定へ戻す。
    let signal = dev_workflow_platform::implement_guard::SIGCHLD;
    let ignored =
        os::signal_disposition(signal).is_ok_and(|found| found == os::Disposition::Ignore);
    if ignored && os::signal_set_default(signal).is_err() {
        let _ = std::io::stderr().write_all("ERROR: 子の終わりを受け取れない\n".as_bytes());
        return 1;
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
    let is_directory =
        |fd: BorrowedFd<'_>| os::fstat(fd).is_ok_and(|stat| stat.kind() == os::S_IFDIR);
    let directories = [
        is_directory(std::io::stdin().as_fd()),
        is_directory(std::io::stdout().as_fd()),
        is_directory(std::io::stderr().as_fd()),
    ];
    if let Some(diagnostic) = startup::directory_fatal(directories, os::current_thread_id()) {
        let _ = std::io::stderr().write_all(diagnostic.as_bytes());
        return 1;
    }
    let Ok(mut streams) = Streams::open(env.unbuffered) else {
        return 1;
    };
    if locale.legacy_warning {
        let text = os::LEGACY_LOCALE_WARNING;
        if streams.stderr.write_text(&cps(text)).is_err() {
            let _ = std::io::stderr().write_all(text.as_bytes());
        }
    }
    let startup = Startup {
        arg_env: ArgEnv {
            columns: env.columns.clone(),
            terminal_columns: env.terminal_columns,
            max_str_digits: env.max_str_digits,
        },
        max_str_digits: env.max_str_digits,
        docstrings,
        child_status_lost: ignored && cfg!(target_os = "linux"),
        arguments: arguments
            .iter()
            .map(|argument| decode_fs(argument.as_bytes()))
            .collect(),
        environ,
    };
    let mut result = start(startup, &mut streams, main);
    if interruptible && result.is_ok() && os::take_sigint() {
        result = Err(interrupt());
    }
    // 旧 Python の `flush_io`: 標準エラー、標準出力の順。失敗は捨てる。
    let _ = streams.stderr.flush();
    let _ = streams.stdout.flush();
    let interrupted = matches!(&result, Err(error) if error.type_name == "KeyboardInterrupt");
    let status = match result {
        Ok(code) => i32::try_from(code & 0xff).unwrap_or(1),
        Err(error) => {
            let report = qualified(error).uncaught_report();
            let _ = streams.stderr.write_text(&report);
            1
        }
    };
    let status = finalize(&mut streams.stdout, &mut streams.stderr).unwrap_or(status);
    if interrupted {
        // 捕まえない `KeyboardInterrupt` は、旧版と同じく信号で終わる(終われなければ 130)。
        return u8::try_from(os::die_by_sigint()).unwrap_or(130);
    }
    u8::try_from(status).unwrap_or(1)
}

#[cfg(test)]
mod tests {
    use super::*;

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

    #[test]
    fn a_closed_stream_behaves_like_none() {
        let text = cps("x");
        let exit = |kind| Exit {
            outputs: vec![(kind, cps("a")), (StreamKind::Stderr, cps("b"))],
            code: 2,
        };
        let failure = |result: Result<_, PyException>| result.unwrap_err().type_name;
        let mut open = Streams::discard([false; 2]);
        assert_eq!(open.show_exit(&exit(StreamKind::Stderr)), Ok(2));
        let mut held = Streams::discard([true, false]);
        assert_eq!(failure(held.write(&text)), "AttributeError");
        assert_eq!(failure(held.write_buffer(b"x")), "AttributeError");
        held.print_error(&text).unwrap();
        let mut held = Streams::discard([false, true]);
        held.print_error(&text).unwrap();
        let shown = held.show_exit(&exit(StreamKind::Stderr));
        assert_eq!(failure(shown.map(|_| ())), "AttributeError");
        Streams::discard([true; 2]).print_error(&text).unwrap();
    }

    #[test]
    fn library_types_are_shown_with_their_module() {
        let inner = PyException::new("TimeoutExpired", "t");
        let error = qualified(PyException::new("Stop", "s").during(inner));
        assert_eq!(error.type_name, "Stop");
        assert_eq!(
            error.context.unwrap().type_name,
            "subprocess.TimeoutExpired"
        );
    }
}
