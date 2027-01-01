//! 旧版の `main`(publish-guard.py:368-393)を同じ順で行う。
//!
//! argparse(`args`・`help`)と `--dir` の確かめ(:386-388)の後、`publish`(`publish.rs`)へ進む。
use super::Limits;
use super::args::{self, Exit, Value};
use super::display;
use super::pyio::{IoError, Py, Which};
use super::pyjson::chars::{self, IntParse};
use super::text;
use super::traceback::{Cause, ErrorOrigin, ErrorWrite, Exception, Raised, Site, Traceback};
use dev_workflow_platform::publish_guard as os;
use dev_workflow_platform::r4g::process::PythonEnviron;

/// 旧版の docstring(`description=__doc__`。PYTHONOPTIMIZE が 2 以上なら None)。
pub const DOC: &str = "Publish one reviewed commit to one checked repository and verify its PR.\n\nThe caller keeps the reviewed object ID outside the child worktree.  This helper\ndoes not discover a branch tip: it sends that exact object ID after rechecking\nthe origin decision and the local Git-config digest.  URLs and Git-config\nvalues are intentionally never copied to diagnostics.\n";

/// 本処理が受け取る、起動で決まった値。
pub struct Context {
    /// `os.environ`(起動の後の環境の写し)。
    pub environ: PythonEnviron,
    /// `sys.flags.int_max_str_digits`(0 は上限なし)。
    pub int_max_str_digits: usize,
    /// `__doc__`。
    pub doc: Option<&'static str>,
    /// 子の時間の上限。
    pub limits: Limits,
    /// 確かめの子へ `R4N_TEST_CHILD_LIMITS` で渡す上限(検査入口が `R4N_TEST_LIMITS` を受けたときだけ)。
    pub child_limits: Option<super::helper::ChildLimits>,
    /// 確かめの子として起動する、自分の実行物のパス(起動した直後に決めた値。決められなければ None)。
    pub executable: Option<Vec<u8>>,
    /// git に渡す組の控え(旧 `GIT_ENVS`)。
    pub git_envs: std::cell::RefCell<dev_workflow_core::git_env::Held>,
}

/// 旧版の `main()`。戻り値は `raise SystemExit(main())` に渡す値。
pub fn main(py: &mut Py, context: &Context, argv: &[Vec<u8>]) -> Result<u8, Raised> {
    let argv: Vec<_> = argv.iter().map(|arg| text::decode_os(arg)).collect();
    let namespace = match args::parse(&argv) {
        Ok(namespace) => namespace,
        Err(Exit::Help) => {
            print_help(py, context)?;
            return Ok(0);
        }
        Err(Exit::Error {
            message,
            origin,
            argument,
        }) => {
            report_error(py, context, &message, origin, argument)?;
            return Ok(2);
        }
    };
    let dir = namespace.dir.clone().expect("--dir は必須");
    let is_dir = match &dir {
        Value::Str(dir) => {
            os::is_dir(&chars::to_os_bytes(dir).expect("引数は surrogateescape で戻せる"))
        }
        Value::EmptyList => {
            return Err(Raised::single(
                Site::IsDir,
                Exception {
                    type_name: "TypeError",
                    value: "stat: path should be string, bytes, os.PathLike or integer, not list"
                        .to_owned(),
                },
            ));
        }
    };
    if !is_dir {
        print_stderr(py, Site::DirPrint, "--dir がディレクトリでない".as_bytes())?;
        return Ok(2);
    }
    super::publish::publish(py, context, &namespace)
}

/// `shutil.get_terminal_size().columns - 2`(`HelpFormatter` の幅)。
///
/// `COLUMNS` は `os.environ` の値を `int()` で読み(`PYTHONINTMAXSTRDIGITS` の上限を超える桁や読めない値は 0)、
/// 0 以下なら標準出力の端末の幅にする。端末でなければ 80。端末の幅が 0 のときは 0 のまま(本家 3.10.11 の
/// `shutil.get_terminal_size` は `size.columns` をそのまま使う。`or fallback[0]` は 3.11 から)。
fn width(context: &Context) -> i128 {
    let columns = context
        .environ
        .get(b"COLUMNS")
        .map(|value| chars::parse_int(&text::decode_os(value), context.int_max_str_digits))
        .map_or(0, |parsed| match parsed {
            IntParse::Value(value) => value,
            // 桁が多すぎる正の値は、どの比べ方でも同じ結果になる大きさに丸める。
            IntParse::Huge(false) => i128::MAX / 4,
            IntParse::Huge(true) | IntParse::Invalid | IntParse::TooManyDigits => 0,
        });
    let columns = if columns > 0 {
        columns
    } else {
        os::stdout_terminal_columns().map_or(80, i128::from)
    };
    columns - 2
}

/// `parser.print_help()`(`sys.stdout.write(help)`)。書込みの例外は、その所の呼出履歴にする。
fn print_help(py: &mut Py, context: &Context) -> Result<(), Raised> {
    let help = super::help::help(width(context), context.doc);
    write(py, Which::Stdout, help.as_bytes())
        .map_err(|error| Raised::single(Site::Help, display::io_exception(error)))
}

/// `parser.error(message)`: usage と `prog: error: message` を標準エラーへ別々に書く。
fn report_error(
    py: &mut Py,
    context: &Context,
    message: &[u32],
    origin: ErrorOrigin,
    argument: Option<Cause>,
) -> Result<(), Raised> {
    let raise = |write: ErrorWrite, error: IoError| {
        let exception = display::io_exception(error);
        let site = Site::Error(origin, write);
        match argument {
            Some(cause) => Raised::during(
                Traceback {
                    frames: Site::ArgumentError(cause).frames(),
                    exception: Exception {
                        type_name: "argparse.ArgumentError",
                        value: String::from_utf8(text::encode_stderr(message))
                            .expect("backslashreplace の結果は UTF-8"),
                    },
                },
                site,
                exception,
            ),
            None => Raised::single(site, exception),
        }
    };
    let usage = super::help::usage(width(context));
    write(py, Which::Stderr, usage.as_bytes()).map_err(|error| raise(ErrorWrite::Usage, error))?;
    let mut line = text::lit(&format!("{}: error: ", super::help::PROG));
    line.extend_from_slice(message);
    line.push(u32::from(b'\n'));
    write(py, Which::Stderr, &text::encode_stderr(&line))
        .map_err(|error| raise(ErrorWrite::Message, error))
}

/// Python の `file.write(text)`(TextIOWrapper.write を直接呼ぶ。`text` は符号化した後のバイト列)。
fn write(py: &mut Py, which: Which, data: &[u8]) -> Result<(), IoError> {
    match py.stream(which) {
        Some(stream) => stream.write(data),
        None => Ok(()),
    }
}

/// `print(body, file=sys.stderr)`(本文と改行を別々の書込みで渡し、呼出しの後に印を見る)。
pub fn print_stderr(py: &mut Py, site: Site, body: &[u8]) -> Result<(), Raised> {
    let failed = !py.write_object(Which::Stderr, body) || !py.write_string(Which::Stderr, b"\n");
    let result = if failed {
        Err(py.err.take().expect("失敗した書込みは例外を残す"))
    } else {
        py.eval_breaker()
    };
    result.map_err(|error| Raised::single(site, display::io_exception(error)))
}
