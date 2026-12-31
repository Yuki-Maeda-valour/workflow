//! 旧 `subprocess.run`(本家 3.10.11)の呼出しと、それが投げる例外の形。
//!
//! - 子の起動と待ちは platform の `issue_body::run`(共通の `r4g::process::subprocess_run` の薄い包み)。
//! - SIGINT の印は R4U の `platform::check_links` の 1 つ(`take_interrupt`)を見る。
//! - 例外は、呼出しの段より下の段([`Failure::below`]。`subprocess.py` の段)と例外の行で返す。呼出側が、
//!   自分までの段をその前に足す(捕まえたら、捕まえた段から並べる)。
//! - `text=True`(旧 git と `ssh -G`)は、子の終わりを待った後に、標準出力・標準エラーの順で UTF-8 で厳密に
//!   復号し(2026-11-11 22:24 の決定。UTF-8 の環境の旧版と同じ)、`\r\n` と `\r` を `\n` にする
//!   (`_translate_newlines`)。
use super::r4a::json::{PyJson, py_repr};
use super::traceback::{Exception, Frame, frames as f};
use super::values::PyStr;
use dev_workflow_platform::check_links::take_interrupt;
use dev_workflow_platform::issue_body as os;
use std::time::Duration;

/// 子の環境(`env=`)。
pub enum Env {
    /// `env=<辞書>`(旧版の gh)。
    Mapping(os::PythonEnviron),
    /// `env=None`(旧版の git と `ssh -G`)。呼んだ時のプロセスの環境の項目をそのまま渡す。
    Inherit,
}

/// 時間の上限(`timeout=`)。[`Timeout::text`] は旧版の数の `str`(`TimeoutExpired` の文に出る)。
#[derive(Clone, Copy, Debug)]
pub struct Timeout {
    pub limit: Duration,
}

impl Timeout {
    /// 旧版の写しの字面(整数の秒は `int`、ほかは `float`)の `str`。秒は小数点以下 3 桁まで
    /// (`R4J_TEST_LIMITS` の形)なので、ミリ秒に丸めてから、10 進の値に最も近い `float` にする
    /// (`float("59.999")` と同じ値。整数 ÷ 1000 は IEEE の正しい丸め)。
    pub fn text(&self) -> String {
        let millis = (self.limit.as_secs_f64() * 1000.0).round();
        if millis % 1000.0 == 0.0 {
            format!("{}", millis / 1000.0)
        } else {
            float_repr(millis / 1000.0)
        }
    }
}

fn float_repr(value: f64) -> String {
    py_repr(&PyJson::Float(value))
        .into_iter()
        .filter_map(char::from_u32)
        .collect()
}

/// 旧 `subprocess.run(args, …)` へ渡す内容。
pub struct Call<'a> {
    /// `args`(各要素は `os.fsencode` したバイト列)。
    pub args: &'a [Vec<u8>],
    pub env: &'a Env,
    /// `input=`(`None` なら `stdin=DEVNULL`)。
    pub input: Option<&'a [u8]>,
    pub timeout: Option<Timeout>,
}

/// 例外の種類(呼出側の `except` の選び方)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// `OSError`(値は errno)。
    Os(i32),
    /// `subprocess.TimeoutExpired`。
    Timeout,
    /// `UnicodeDecodeError`(`text=True` の復号)。
    Unicode,
    /// `ValueError`(引数か環境の名前)。
    Value,
    /// `KeyboardInterrupt`。
    Interrupt,
}

/// `subprocess.run` が投げた例外。`below` は呼出しの段より下の段(`subprocess.py`)。
#[derive(Clone, Debug)]
pub struct Failure {
    pub kind: Kind,
    pub exception: Exception,
    pub below: Vec<Frame>,
}

/// `subprocess.run` の結果(`CompletedProcess`)。
#[derive(Clone, Debug)]
pub struct Done<T> {
    pub returncode: i32,
    pub stdout: T,
    pub stderr: T,
}

/// `str(args)`(文字列の並びの repr)。
fn args_repr(args: &[Vec<u8>]) -> String {
    let items = args
        .iter()
        .map(|arg| PyJson::String(super::code_points(arg)))
        .collect();
    py_repr(&PyJson::Array(items))
        .into_iter()
        .map(|code| char::from_u32(code).unwrap_or('\u{fffd}'))
        .collect()
}

fn timeout_expired(args: &[Vec<u8>], seconds: &str) -> Exception {
    Exception::new(
        "subprocess.TimeoutExpired",
        format!(
            "Command '{}' timed out after {seconds} seconds",
            args_repr(args)
        ),
    )
}

/// 旧 `subprocess.run(args, env=…, input=…, stdout=PIPE, stderr=PIPE, timeout=…)`(バイト列のまま)。
pub fn run(call: &Call<'_>) -> Result<Done<Vec<u8>>, Failure> {
    let entries;
    let env = match call.env {
        Env::Mapping(env) => os::Environment::Mapping(env),
        Env::Inherit => {
            entries = os::environ_entries();
            os::Environment::Inherit(&entries)
        }
    };
    let command = os::Command {
        args: call.args,
        env,
        input: call.input,
        timeout: call.timeout.map(|timeout| timeout.limit),
    };
    let popen = || vec![f::SUBPROCESS_RUN_POPEN, f::POPEN_EXECUTE];
    // 子を待っていない間に届いた SIGINT: 旧版は次の bytecode の境で KeyboardInterrupt にするので、子を起動しない。
    // 呼出履歴は最初と最後の行だけを比べる(2026-11-11 22:31 の決定)。
    if take_interrupt() {
        return Err(Failure {
            kind: Kind::Interrupt,
            exception: Exception::keyboard_interrupt(),
            below: vec![f::SUBPROCESS_RUN_POPEN],
        });
    }
    let communicate = || vec![f::SUBPROCESS_RUN_COMMUNICATE, f::COMMUNICATE];
    match os::run(&command, &mut take_interrupt) {
        Ok(done) => Ok(Done {
            returncode: done.returncode,
            stdout: done.stdout,
            stderr: done.stderr,
        }),
        Err(os::RunError::Spawn(os::SpawnError::Value(value))) => {
            let message = match value {
                os::ValueError::EmbeddedNull => "embedded null byte",
                os::ValueError::IllegalEnvironmentName => "illegal environment variable name",
            };
            let mut below = popen();
            below.push(f::EXECUTE_FORK);
            Err(Failure {
                kind: Kind::Value,
                exception: Exception::new("ValueError", message),
                below,
            })
        }
        Err(os::RunError::Spawn(os::SpawnError::Child(failure))) => {
            // 旧 `_execute_child`: exec の失敗は args[0] を添え、その前の失敗("noexec")は添えない。
            let errno = failure.errno.raw_os_error();
            let filename = match failure.stage {
                os::ExecStage::Exec => call.args.first().map(Vec::as_slice),
                os::ExecStage::BeforeExec => None,
            };
            let mut below = popen();
            below.push(f::EXECUTE_RAISE);
            Err(Failure {
                kind: Kind::Os(errno),
                exception: super::errors::os_exception(errno, filename),
                below,
            })
        }
        // `/dev/null` を開く・pipe を作る・fork の失敗。資源の上限の件は比べない(2026-11-12 00:42 の決定)ので、
        // 段は fork の段で代える(推測。旧版の `_get_handles` の段とは違いうる)。
        Err(os::RunError::Spawn(os::SpawnError::DevNull(errno))) => {
            let errno = errno.raw_os_error();
            let mut below = popen();
            below.push(f::EXECUTE_FORK);
            Err(Failure {
                kind: Kind::Os(errno),
                exception: super::errors::os_exception(errno, Some(b"/dev/null")),
                below,
            })
        }
        Err(os::RunError::Spawn(os::SpawnError::Os(errno))) => {
            let errno = errno.raw_os_error();
            let mut below = popen();
            below.push(f::EXECUTE_FORK);
            Err(Failure {
                kind: Kind::Os(errno),
                exception: super::errors::os_exception(errno, None),
                below,
            })
        }
        Err(os::RunError::Timeout { stage, .. }) => {
            let (seconds, below) = match stage {
                os::TimeoutStage::Reading => {
                    let mut below = communicate();
                    below.extend([f::COMMUNICATE_CHECK_TIMEOUT, f::CHECK_TIMEOUT_RAISE]);
                    (
                        call.timeout
                            .map(|timeout| timeout.text())
                            .unwrap_or_default(),
                        below,
                    )
                }
                os::TimeoutStage::Waiting { remaining_seconds } => {
                    let mut below = communicate();
                    below.extend([f::COMMUNICATE_WAIT, f::WAIT_WAIT, f::WAIT_RAISE]);
                    (float_repr(remaining_seconds), below)
                }
            };
            Err(Failure {
                kind: Kind::Timeout,
                exception: timeout_expired(call.args, &seconds),
                below,
            })
        }
        // 読取りや回収の失敗(起きる経路を比べられない)。段は communicate の段で代える。
        Err(os::RunError::Os(errno)) => {
            let errno = errno.raw_os_error();
            Err(Failure {
                kind: Kind::Os(errno),
                exception: super::errors::os_exception(errno, None),
                below: communicate(),
            })
        }
        // 呼出履歴は最初と最後の行だけを比べる(2026-11-11 22:31 の決定)。段は communicate の段で代える。
        Err(os::RunError::Interrupted) => Err(Failure {
            kind: Kind::Interrupt,
            exception: Exception::keyboard_interrupt(),
            below: communicate(),
        }),
    }
}

/// `_translate_newlines`: UTF-8 で厳密に復号し、`\r\n` と `\r` を `\n` にする。
fn translate(data: &[u8]) -> Result<PyStr, Exception> {
    if let Some(error) = super::errors::utf8_decode_error(data) {
        return Err(error);
    }
    // 届かない: すぐ上の utf8_decode_error が None なら、正しい UTF-8。
    let text = std::str::from_utf8(data).expect("確かめた");
    Ok(super::values::from_str(
        &text.replace("\r\n", "\n").replace('\r', "\n"),
    ))
}

/// 旧 `subprocess.run(…, text=True)`。復号は子の終わりを待った後(標準出力・標準エラーの順)。
pub fn run_text(call: &Call<'_>) -> Result<Done<PyStr>, Failure> {
    let done = run(call)?;
    let decode = |data: &[u8], site: Frame| {
        translate(data).map_err(|exception| Failure {
            kind: Kind::Unicode,
            exception,
            below: vec![
                f::SUBPROCESS_RUN_COMMUNICATE,
                f::COMMUNICATE,
                site,
                f::TRANSLATE_DECODE,
            ],
        })
    };
    let stdout = decode(&done.stdout, f::COMMUNICATE_TRANSLATE_STDOUT)?;
    let stderr = decode(&done.stderr, f::COMMUNICATE_TRANSLATE_STDERR)?;
    Ok(Done {
        returncode: done.returncode,
        stdout,
        stderr,
    })
}
