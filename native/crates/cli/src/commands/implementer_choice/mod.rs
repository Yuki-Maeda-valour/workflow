//! R4K(#588)の専用の処理。旧版 do-task/scripts/implementer-choice.py(`status`・`record`・`secret-set`)と同じ結果を返す。
//! 製品 CLI の登録表(commands/mod.rs)には接続しない(未登録・未配布)。検査入口 `examples/implementer_choice_contract.rs`
//! だけが `#[path]` で読み込む。
//!
//! - 入口 `run`: 生の引数を受けて、旧 Python の起動・本処理・終了の処理を同じ順で行い、終了値を返す。
//! - 起動・標準入出力・例外の表示は R4U(#480)と R4N(#546)の部品を `#[path]` で読み込む。旧版ごとに違う段の表と
//!   help の文だけを、ここに持つ(`traceback.rs`・`help.rs`)。
//! - 旧版が起動する Python と bash の補助 2 本は、自分の実行物を子にして動かす。`argv[0]` が `secret-profiles.py` の子の
//!   入口は `helper.rs`、`diff-snapshot.sh` の子の入口は S3D の `diff_snapshot::main_entry` である。
//! - `SIGCHLD` を無視した状態で起動されると、子の終了値を受け取れない。旧版はそれを成功と読み違えるので、入口の最初で
//!   既定の扱いへ戻す(強める側の差。戻せなければ終了 20)。
//! - 検査だけの差し込みは `hooks.rs` の trait で受け取る。環境変数の名前は、ここでは持たない。
#![forbid(unsafe_code)]

pub mod args;
pub mod choice;
pub mod files;
pub mod help;
pub mod helper;
pub mod hooks;
pub mod part;
pub mod repo;
pub mod secret_set;
pub mod store;
pub mod traceback;

// 使い回す部品。使わない関数があるので、この宣言にだけ警告を許す。
#[allow(dead_code)]
#[path = "../publish_guard/display.rs"]
pub mod display;
#[allow(dead_code)]
#[path = "../publish_guard/fault.rs"]
pub mod fault;
#[allow(dead_code)]
#[path = "../publish_guard/locale.rs"]
pub mod locale;
#[allow(dead_code)]
#[path = "../check_links/oserror.rs"]
pub mod oserror;
#[allow(dead_code)]
#[path = "../publish_guard/pyio.rs"]
pub mod pyio;
#[allow(dead_code)]
#[path = "../publish_guard/pyjson.rs"]
pub mod pyjson;
#[allow(dead_code)]
#[path = "../restore_taskmd/realpath.rs"]
mod realpath;
#[allow(dead_code)]
#[path = "../check_links/startup.rs"]
pub mod startup;
#[allow(dead_code)]
#[path = "../publish_guard/text.rs"]
pub mod text;

/// `startup.rs` が読む旧版の説明文。
mod legacy {
    pub use super::help::DOC;
}

use args::{Command, Exit};
use dev_workflow_core::ExitCode;
use dev_workflow_platform::check_links as os;
use dev_workflow_platform::environment_guard::signal_set_default;
use dev_workflow_platform::implement_guard::SIGCHLD;
use dev_workflow_platform::publish_guard::stdout_terminal_columns;
use dev_workflow_platform::r4g::process::PythonEnviron;
use hooks::Hooks;
use pyio::{IoError, Py, Stream, Which};
use pyjson::chars::{self, IntParse};
use std::ffi::OsString;
use std::os::unix::ffi::OsStringExt;
use traceback::{Exception, MAIN_FAILURE, MODULE, Raised};

/// Python 3.10 の repr(str)。引数は surrogateescape で符号化したバイト列(`oserror.rs` が使う)。
pub fn repr(raw: &[u8]) -> String {
    text::to_string(&chars::repr(&chars::from_os_bytes(raw)))
}

/// OS エラーの文。Linux は glibc の固定表(配布物の musl の文を使わない)、Mac は OS の文。
pub fn strerror(errno: i32) -> String {
    if cfg!(target_os = "macos") {
        os::os_strerror(errno)
    } else {
        oserror::glibc_strerror(errno)
    }
}

/// 本処理を止めるもの(旧版の例外)。文は UTF-8 とパスの生のバイト列で持ち、出す直前に符号化する。
#[derive(Debug)]
pub enum Stop {
    /// `Failure(message, code)`。
    Failure { message: Vec<u8>, code: u8 },
    /// `Unusable(message)`(置き場か保存ファイルが安全でない・壊れている。終了 20)。
    Unusable(Vec<u8>),
    /// `OSError`。
    Os(i32),
    /// 標準入出力の書込みの `OSError`。
    Io(IoError),
    /// main が型の名前だけを出す例外(`TypeError`・`ValueError`・`RecursionError`)。
    Named(&'static str),
    /// `KeyboardInterrupt`(main は捕まえない)。
    Interrupt,
}

impl Stop {
    /// 終了 20 の `Failure`。
    pub fn failure(message: impl Into<Vec<u8>>) -> Self {
        Stop::Failure {
            message: message.into(),
            code: 20,
        }
    }

    /// 使い方の誤り(終了 2)。
    pub fn usage(message: impl Into<Vec<u8>>) -> Self {
        Stop::Failure {
            message: message.into(),
            code: 2,
        }
    }

    pub fn unusable(message: impl Into<Vec<u8>>) -> Self {
        Stop::Unusable(message.into())
    }

    /// OS の部品の失敗。番号の無い失敗は `EIO` とみなす。
    pub fn os(error: &std::io::Error) -> Self {
        const EIO: i32 = 5;
        Stop::Os(error.raw_os_error().unwrap_or(EIO))
    }
}

/// バイト列の並びをつなぐ(文の組み立て)。
pub fn joined(parts: &[&[u8]]) -> Vec<u8> {
    parts.concat()
}

/// 本処理が受け取る、起動で決まった値。
pub struct Context<'a> {
    /// `os.environ`(起動の後の環境の写し。検査入口が読んだ名前は入っていない)。
    pub environ: PythonEnviron,
    /// `sys.flags.int_max_str_digits`(0 は上限なし)。
    pub int_max_str_digits: usize,
    /// 自分の実行物のパス(起動した直後に決めた値。決められなければ None)。
    pub executable: Option<Vec<u8>>,
    /// 検査だけの差し込み。
    pub hooks: &'a dyn Hooks,
}

/// 控えの無い呼出しの診断(呼出元の誤り)。
pub const NOT_CAPTURED: &str = "R4K の入口: main の前の控えが無い。\
    呼出元の実行物に dev_workflow_platform::check_links::capture_before_main を main の前に呼ぶ static を置く";

/// `SIGCHLD` を既定の扱いへ戻す。戻せなければ、理由の 1 行を出して偽を返す(呼出元は終了 20 にする)。
pub fn reset_child_signal() -> bool {
    if signal_set_default(SIGCHLD).is_ok() {
        return true;
    }
    use std::io::Write;
    let _ = std::io::stderr().write_all(
        "ERROR [implementer-choice] 子の終了の知らせ(SIGCHLD)を既定の扱いへ戻せない\n".as_bytes(),
    );
    false
}

/// 旧版を `python3 implementer-choice.py <引数…>` で起動したときと同じ動作をして、終了値を返す。
///
/// # Panics
/// main の前の控え(`capture_before_main`)が無いときは、何も書かずに panic する(呼出元の誤り)。
pub fn run(args: &[OsString], hooks: &dyn Hooks) -> ExitCode {
    assert!(os::captured_before_main(), "{NOT_CAPTURED}");
    if !reset_child_signal() {
        return ExitCode::new(20);
    }
    // 子として起動する自分の実行物のパスは、起動した直後(作業場所と環境に触れる前)に決めて持つ。
    let executable = dev_workflow_platform::adopt_candidate::own_executable_path().ok();
    // 旧 Python は SIGPIPE を無視にする前(起動の判定)の診断を、親から受け継いだ扱いのまま書く。
    os::restore_start_sigpipe();
    let config = startup::Config::from_env();
    // 地域設定の強制(PEP 538)は、起動の判定の前に行う。
    let coercion = locale::coerce();
    if !startup::hash_seed_valid(config.hash_seed.as_deref()) {
        display::fatal(
            display::Stage::Preinitialized,
            "config_init_hash_seed",
            "PYTHONHASHSEED must be \"random\" or an integer in range [0; 4294967295]",
            None,
        );
        return ExitCode::RUNTIME;
    }
    if !startup::int_max_str_digits_valid(config.int_max_str_digits.as_deref()) {
        display::fatal(
            display::Stage::Preinitialized,
            "config_init_int_max_str_digits",
            "PYTHONINTMAXSTRDIGITS: invalid limit; must be >= 640 or 0 for unlimited.",
            None,
        );
        return ExitCode::RUNTIME;
    }
    // _PySignal_Init: SIGPIPE と SIGXFSZ を無視にし、SIGINT が既定なら捕まえる。
    os::ignore_sigpipe_and_sigxfsz();
    os::install_sigint();
    // init_sys_streams: 標準入力がディレクトリか → stdout・stderr の順に作る。
    // 起動の時点で閉じていた fd 0〜2 は、Rust の標準の初期化が開いた /dev/null のまま使う(2026-11-12 08:55 の決定)。
    if os::fstat_std(0).is_ok_and(|meta| meta.kind == os::Kind::Directory) {
        display::fatal(
            display::Stage::CoreInitialized,
            "init_sys_streams",
            "<stdin> is a directory, cannot continue",
            None,
        );
        return ExitCode::RUNTIME;
    }
    let unbuffered = config.unbuffered();
    let streams = open_stream(1, unbuffered)
        .and_then(|stdout| open_stream(2, unbuffered).map(|stderr| (stdout, stderr)));
    let (stdout, stderr) = match streams {
        Ok(streams) => streams,
        Err(exception) => {
            display::fatal(
                display::Stage::CoreInitialized,
                "init_sys_streams",
                "can't initialize sys standard streams",
                Some(exception),
            );
            return ExitCode::RUNTIME;
        }
    };
    let mut py = Py {
        stdout: Some(stdout),
        stderr: Some(stderr),
        err: None,
    };
    // init_interp_main の、LC_CTYPE が C のままの警告(sys.stderr へ書く)。
    locale::warn_after_streams(&mut py, &coercion);
    // os.environ(起動の後の環境。地域設定の強制で書き換えた LC_CTYPE を含む)。検査入口が読んだ名前は写しから消す。
    let mut environ = PythonEnviron::from_process();
    for name in hooks.scrub() {
        environ.remove(name.as_bytes());
    }
    let context = Context {
        environ,
        int_max_str_digits: int_max_str_digits(config.int_max_str_digits.as_deref()),
        executable,
        hooks,
    };
    let argv: Vec<Vec<u8>> = args.iter().cloned().map(OsString::into_vec).collect();
    let outcome = if config.doc().is_none() {
        // 旧版の `__doc__.split(…)`。PYTHONOPTIMIZE が 2 以上なら、どのコマンドもここで止まる。
        Err(Raised::no_doc())
    } else {
        main(&mut py, &context, &argv)
    };
    ExitCode::new(finish(&mut py, outcome))
}

/// `sys.flags.int_max_str_digits`(起動の判定を通った値。無ければ既定の 4300、0 は上限なし)。
pub fn int_max_str_digits(value: Option<&[u8]>) -> usize {
    value
        .and_then(startup::str_to_int)
        .and_then(|number| usize::try_from(number).ok())
        .unwrap_or(4300)
}

/// 標準入出力の 1 つを `create_stdio` と同じ順で確かめる。ディレクトリなら起動の失敗の例外を返す。
fn open_stream(fd: i32, unbuffered: bool) -> Result<Stream, Exception> {
    const EISDIR: i32 = 21;
    match os::fstat_std(fd) {
        // FileIO(fd) の EISDIR。ファイル名は fd の番号(int の repr)。
        Ok(meta) if meta.kind == os::Kind::Directory => Err(Exception {
            type_name: oserror::exception_type(EISDIR),
            value: format!("[Errno {EISDIR}] {}: {fd}", strerror(EISDIR)),
        }),
        Ok(meta) => Ok(Stream::new(
            fd,
            unbuffered,
            os::isatty_std(fd),
            meta.blksize,
        )),
        Err(_) => Ok(Stream::new(fd, unbuffered, os::isatty_std(fd), 0)),
    }
}

/// 本処理の後の順(`_PyRun_SimpleFileObject` の flush_io → 呼出履歴 → `Py_FinalizeEx` → `exit_sigint`)。
fn finish(py: &mut Py, outcome: Result<u8, Raised>) -> u8 {
    py.flush_io();
    let (code, interrupted) = match outcome {
        Ok(code) => (code, false),
        Err(raised) => {
            display::display(py, &raised.0);
            (1, raised.is_interrupt())
        }
    };
    let flushed = display::flush_std_files(py);
    os::finish_sigint();
    py.close_all();
    let code = if flushed { code } else { 120 };
    if interrupted {
        return os::exit_by_sigint();
    }
    code
}

/// 旧版の `main()`(implementer-choice.py:803-816)。戻り値は `sys.exit(main())` に渡す値。
fn main(py: &mut Py, context: &Context, argv: &[Vec<u8>]) -> Result<u8, Raised> {
    let stop = match execute(py, context, argv) {
        Ok(()) => return Ok(0),
        Err(stop) => stop,
    };
    let (message, code) = match stop {
        Stop::Failure { message, code } => (message, code),
        Stop::Unusable(message) => (message, 20),
        Stop::Os(errno) => (unfinished(&strerror(errno)), 20),
        Stop::Io(IoError::Os(errno)) => (unfinished(&strerror(errno)), 20),
        Stop::Io(IoError::Blocking(_)) => {
            (unfinished("write could not complete without blocking"), 20)
        }
        Stop::Named(name) => (unfinished(name), 20),
        Stop::Interrupt | Stop::Io(IoError::Interrupt) => {
            return Err(Raised::new(&[MODULE], Exception::keyboard_interrupt()));
        }
    };
    // 理由の 1 行も書けなければ、旧版は捕まえずに終了 1 になる。
    match print_error(py, &message) {
        Ok(()) => Ok(code),
        Err(error) => Err(Raised::new(
            &[MODULE, MAIN_FAILURE],
            display::io_exception(error),
        )),
    }
}

fn unfinished(detail: &str) -> Vec<u8> {
    format!("処理を終えられない({detail})").into_bytes()
}

/// 解析と 3 つのコマンド。
fn execute(py: &mut Py, context: &Context, argv: &[Vec<u8>]) -> Result<(), Stop> {
    let namespace = match args::parse(argv) {
        Ok(namespace) => namespace,
        Err(Exit::Help(command)) => {
            let help = help::help(width(context), command);
            return write_stdout(py, help.as_bytes());
        }
        Err(Exit::Error(message)) => {
            let message =
                chars::to_os_bytes(&message).expect("引数の文は surrogateescape で戻せる");
            return Err(Stop::usage(joined(&[
                "使い方の誤り: ".as_bytes(),
                &message,
            ])));
        }
    };
    let output = match namespace.command {
        Command::Status => choice::status(py, context, &namespace)?,
        Command::Record => choice::record(context, &namespace)?,
        Command::SecretSet => secret_set::secret_set(context, &namespace)?,
    };
    emit(py, &output)
}

/// `emit`(1 行の ASCII の JSON を `sys.stdout.write` で書く)。
fn emit(py: &mut Py, value: &store::PyValue) -> Result<(), Stop> {
    let mut line = store::json_text(value)?;
    line.push('\n');
    write_stdout(py, line.as_bytes())
}

/// `sys.stdout.write(text)`。
fn write_stdout(py: &mut Py, data: &[u8]) -> Result<(), Stop> {
    checkpoint()?;
    match py.stream(Which::Stdout) {
        Some(stream) => stream.write(data).map_err(Stop::Io),
        None => Ok(()),
    }
}

/// `one_line`(CR と LF を字にして、表示の行を偽れないようにする)。
fn one_line(message: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(message.len());
    for &byte in message {
        match byte {
            b'\r' => out.extend_from_slice(b"\\r"),
            b'\n' => out.extend_from_slice(b"\\n"),
            _ => out.push(byte),
        }
    }
    out
}

/// `print(f"ERROR [implementer-choice] {one_line(message)}", file=sys.stderr)`。
pub fn print_error(py: &mut Py, message: &[u8]) -> Result<(), IoError> {
    let mut line = b"ERROR [implementer-choice] ".to_vec();
    line.extend(one_line(message));
    let line = text::encode_stderr(&text::decode_os(&line));
    if !py.write_object(Which::Stderr, &line) || !py.write_string(Which::Stderr, b"\n") {
        return Err(py.err.take().expect("失敗した書込みは例外を残す"));
    }
    py.eval_breaker()
}

/// 届いた SIGINT を見る(旧 Python は、次の命令の境目で `KeyboardInterrupt` になる)。
pub fn checkpoint() -> Result<(), Stop> {
    if os::take_interrupt() {
        Err(Stop::Interrupt)
    } else {
        Ok(())
    }
}

/// `shutil.get_terminal_size().columns - 2`(`HelpFormatter` の幅)。`COLUMNS` が 0 以下か読めなければ、標準出力の
/// 端末の幅。端末でなければ 80(R4N の `legacy.rs` の `width` と同じ)。
fn width(context: &Context) -> i128 {
    let columns = context
        .environ
        .get(b"COLUMNS")
        .map(|value| chars::parse_int(&text::decode_os(value), context.int_max_str_digits))
        .map_or(0, |parsed| match parsed {
            IntParse::Value(value) => value,
            // 桁が多すぎる正の値は、どの比べ方でも同じ結果になる大きさに丸める。
            IntParse::Huge(false) => i128::MAX / 16,
            IntParse::Huge(true) | IntParse::Invalid | IntParse::TooManyDigits => 0,
        });
    let columns = if columns > 0 {
        columns.min(i128::MAX / 16)
    } else {
        stdout_terminal_columns().map_or(80, i128::from)
    };
    columns - 2
}

#[cfg(test)]
mod tests;
