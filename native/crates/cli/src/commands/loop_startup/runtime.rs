//! 旧スクリプトの `main` と、終了までの流れ(LS:303-336)。
//!
//! `main` の `try`/`except` の振り分け(`Stop`・`OSError`・`ValueError` だけを `ERROR [<符号>] <理由>` と終了コード 20 にする)、
//! 捕まえない例外の呼出履歴、終了の前の `flush_io` と終了の処理の書き出し(`finalize.rs`)を、CPython 3.10 と同じ順に行う。
//! 終わりの順: `main` → `flush_io`(標準エラー → 標準出力の順に書き出し、失敗は捨てる)→ 捕まえない例外の呼出履歴(`PyErr_Print`)
//! → 終了の処理の書き出し(`finalize`)。
use super::args::{self, Arguments, Exit};
use super::error::{Exc, Result};
use super::finalize::finalize;
use super::marks::{self, Phase};
use super::resolve::{self, Env, Expectation, PathArg};
use super::sources as src;
use super::stream::{PythonStdio, TextStream};
use super::system::{System, take_interrupt};
use crate::r4g_support::python_io::{self, Raw, RawError, Stream};
use crate::r4g_support::text::{PyText, from_str};

/// 旧版の呼出履歴の外側の 2 段(`<module>` の 336 行と `main`)。
pub const MODULE_LINE: u32 = 336;

/// 環境から決まる旧 Python の設定。
#[derive(Clone, Debug)]
pub struct Settings {
    /// `sys.get_int_max_str_digits()`(0 は上限なし)。
    pub max_str_digits: u64,
    /// `os.environ["COLUMNS"]`(無ければ `None`)。
    pub columns: Option<Vec<u8>>,
    /// `os.environ["LINES"]`(無ければ `None`)。`shutil.get_terminal_size()` は、`COLUMNS` と `LINES` の両方が正の整数のときだけ、端末へ問い合わせない。
    pub lines: Option<Vec<u8>>,
    /// `sys.flags.optimize`(`PYTHONOPTIMIZE`)。2 以上で `__doc__` が無い。
    pub optimize: i32,
}

impl Settings {
    fn env(&self) -> Env {
        Env {
            max_str_digits: usize::try_from(self.max_str_digits).unwrap_or(usize::MAX),
        }
    }
}

/// C の呼出しが返った後の次の命令で、待っている `SIGINT` を `KeyboardInterrupt` にする(旧 Python の `eval_breaker`)。
fn pending_interrupt() -> std::result::Result<(), python_io::PyError> {
    if take_interrupt() {
        Err(python_io::PyError::Interrupt)
    } else {
        Ok(())
    }
}

/// `main` が書く 1 行(`print`)。書く直前と、`print` の 2 回の `write`(本文と改行)のそれぞれの後に、信号の印を確かめる。
/// 本文を溜めただけで fd へ書いていないときは、間の確かめを省く(旧版ではこの間に系呼出しが無い。見ると、改行の無い行が後で出る)。
fn print(stream: &mut TextStream, text: &[u32]) -> std::result::Result<(), python_io::PyError> {
    pending_interrupt()?;
    let before = marks::writes();
    marks::output(|| stream.write(text))?;
    if marks::writes() != before {
        pending_interrupt()?;
    }
    marks::output(|| stream.write(&[10]))?;
    pending_interrupt()
}

/// 端末の幅の問い合わせ(`shutil.get_terminal_size` の `ioctl`)の回数。旧 argparse は、`add_argument` のたびに `HelpFormatter` を作り
/// (`-h` の 1 回と、`--repo`・`--state-base`・`--bind`・`--reject-inflight`・`--expect-*` の 4 つの 8 回で合わせて 9 回)、
/// help と使い方の誤りの書式にもう 1 回使う。`shutil.get_terminal_size` は、`COLUMNS` と `LINES` の両方が正の整数のときだけ問い合わせない
/// (どちらかが無い・不正・0 以下なら問い合わせる)。そのとき幅は、`COLUMNS` が正の整数ならその値、そうでなければ端末の幅。
const FORMATTER_QUERIES: usize = 9;

/// 書き出しの失敗(`exc`)に argparse のフレームを付ける。`parse_known_args` の `try` の中(1866 行)から書いていて、失敗と同じ `write` の間に
/// `SIGINT` が届いていれば、`except ArgumentError` の入口で `KeyboardInterrupt` になる(失敗の例外の処理中の例外)。
/// `try` の外(未知の引数の 1836 行と、`except` の中の 1869 行)から書いたときは、印が残ったまま呼出履歴の書き出しへ進む。
fn write_failure(trace: &args::Trace, exc: Exc) -> Exc {
    let guarded = trace
        .frames
        .iter()
        .position(|frame| *frame == src::ARG_PARSE_KNOWN_1866);
    if let Some(index) = guarded
        && take_interrupt()
    {
        return Exc::keyboard_interrupt()
            .extend(&trace.frames[index..])
            .during(exc.extend(&trace.frames[..=index]));
    }
    trace.apply(exc)
}

/// `main` の例外の処理の入口。例外と同じ呼出しの間に `SIGINT` が届いていれば、処理の本体へ入る前に `KeyboardInterrupt` になる
/// (`line` は、例外が起きた `main` の行)。
fn enter_handler(exc: Exc, line: u32) -> Exc {
    if take_interrupt() {
        Exc::keyboard_interrupt().at("main", line).during(exc)
    } else {
        exc
    }
}

/// 引数の誤りか help の書き出し(`SystemExit(code)` で終わる)。書き出しの失敗は、argparse のフレーム付きの例外。
fn write_exit(exit: &Exit, stdio: &mut PythonStdio) -> Result<i32> {
    for write in &exit.writes {
        let stream = match write.stream {
            Stream::Stdout => &mut stdio.stdout,
            Stream::Stderr => &mut stdio.stderr,
        };
        let written = pending_interrupt()
            .and_then(|()| marks::output(|| stream.write(&write.text)))
            .and_then(|()| pending_interrupt());
        if let Err(error) = written {
            return Err(write_failure(&write.trace, Exc::from_io(&error))
                .at("main", 311)
                .at("<module>", MODULE_LINE));
        }
    }
    Ok(exit.code)
}

/// `ERROR [<符号>] <理由>` の行の符号と理由(LS:325-330)。
fn error_line(exc: &Exc) -> PyText {
    let mut reason: PyText = match exc.stop_reason() {
        Some(reason) => reason.clone(),
        None => from_str("管理パスを安全に確認できない"),
    };
    let mut code = "startup-state".to_owned();
    for candidate in ["bare", "not-toplevel", "not-git"] {
        let prefix = from_str(&format!("{candidate}: "));
        if reason.starts_with(&prefix) {
            code = candidate.to_owned();
            reason = reason[prefix.len()..].to_vec();
            break;
        }
    }
    let mut line = from_str(&format!("ERROR [{code}] "));
    line.extend(reason);
    line
}

/// `main` の `try` の本体(LS:312-323)。
fn body(
    args: &Arguments,
    settings: &Settings,
    system: &mut dyn System,
    stdout: &mut TextStream,
) -> Result<i32> {
    let env = settings.env();
    // 呼出しの深さ: `<module>` が 1、`main` が 2、`resolve`・`bind` が 3。
    let result = if args.bind {
        let expected = [
            &args.expect_top,
            &args.expect_repo_admin,
            &args.expect_common,
            &args.expect_management_sha256,
        ];
        if expected.iter().any(|value| value.is_none()) {
            return Err(Exc::stop("起動先を固定する前に Git で検証した場所が必要").at("main", 316));
        }
        let take = |value: &Option<PathArg>| value.clone().expect("none でないことを確かめた");
        let expectation = Expectation {
            top: take(&args.expect_top),
            repo_admin: take(&args.expect_repo_admin),
            common: take(&args.expect_common),
            management_sha256: take(&args.expect_management_sha256),
        };
        resolve::bind(system, &args.repo, &args.state_base, &expectation, env, 3)
            .map_err(|e| e.at("main", 317))?
    } else {
        resolve::resolve(system, &args.repo, &args.state_base, env, 3)
            .map_err(|e| e.at("main", 319))?
    };
    if args.reject_inflight && result.inflight != "absent" {
        return Err(Exc::stop(
            "未信頼のイテレーションの途中の印がある。内容を使わず人の確認まで保存する",
        )
        .at("main", 321));
    }
    let text = result.to_json(env, 2).map_err(|e| e.at("main", 322))?;
    print(stdout, &text).map_err(|e| Exc::from_io(&e).at("main", 322))?;
    Ok(0)
}

/// 引数の解析(311 行)までに見つけた `SIGINT`。
fn interrupted_in_main() -> Exc {
    Exc::keyboard_interrupt()
        .at("main", 311)
        .at("<module>", MODULE_LINE)
}

/// `main()`。`SystemExit(code)` の code か、捕まえない例外を返す。`terminal` は端末の幅(必要なときだけ呼ぶ)。
pub fn python_main(
    argv: &[Vec<u8>],
    settings: &Settings,
    terminal: &mut dyn FnMut() -> usize,
    system: &mut dyn System,
    stdio: &mut PythonStdio,
) -> Result<i32> {
    // 旧版が標準ライブラリを読み込む間に当たる、起動から今までの印。
    if take_interrupt() {
        return Err(interrupted_in_main());
    }
    // 端末の幅は、旧版と同じ回数(`FORMATTER_QUERIES`)だけ問い合わせ、そのたびに信号の印を確かめる(`ioctl` の後に `SIGINT` が来ても旧版と同じ所で止まる)。
    let digits = settings.max_str_digits;
    let columns_set = args::configured_dimension(settings.columns.as_deref(), digits).is_some();
    let lines_set = args::configured_dimension(settings.lines.as_deref(), digits).is_some();
    let queried = !(columns_set && lines_set);
    let mut interrupted = false;
    let mut measured = 0;
    if queried {
        for _ in 0..FORMATTER_QUERIES {
            measured = terminal();
            if take_interrupt() {
                interrupted = true;
                break;
            }
        }
    }
    let width = args::layout_width(settings.columns.as_deref(), digits, || measured);
    if interrupted {
        return Err(interrupted_in_main());
    }
    let args = match args::parse(argv, width, settings.optimize < 2) {
        Ok(args) => args,
        Err(exit) => {
            // help と使い方の誤りの書式(`format_help`・`format_usage`)の `HelpFormatter` で、もう 1 回問い合わせる。
            if queried {
                terminal();
                if take_interrupt() {
                    return Err(interrupted_in_main());
                }
            }
            return write_exit(&exit, stdio);
        }
    };
    let result = body(&args, settings, system, &mut stdio.stdout).map_err(|exc| {
        let line = exc.frames.last().map_or(322, |frame| frame.line);
        enter_handler(exc, line)
    });
    match result {
        Ok(code) => Ok(code),
        Err(exc) if exc.caught_by_main() => {
            let line = error_line(&exc);
            match print(&mut stdio.stderr, &line) {
                Ok(()) => Ok(20),
                // 例外の処理中に起きた例外。呼出履歴は `<module>` 336 → `main` 331。`except … as exc` は、抜けるときに `exc` を消す
                // 後始末を持つので、ここでも入口で信号を見る。
                Err(error) => Err(enter_handler(
                    Exc::from_io(&error).at("main", 331).during(exc),
                    331,
                )
                .at("<module>", MODULE_LINE)),
            }
        }
        // 捕まえない例外(`RecursionError`・`TypeError`・`KeyboardInterrupt`)。
        Err(exc) => Err(exc.at("<module>", MODULE_LINE)),
    }
}

/// 終わり方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum End {
    /// 終了コードで終わる。
    Exit(u8),
    /// 捕まえない `KeyboardInterrupt` の後(出力の後に、`SIGINT` で終わる)。
    Interrupt,
}

/// 終わりの順(`flush_io` → 捕まえない例外の呼出履歴 → `finalize`)。
///
/// 例外なしで終わったときだけ、`flush_io` の前に印を見る。立っていれば、溜めた出力を全部書いてから `KeyboardInterrupt` にする。
/// 見た後から `SIGINT` を既定へ戻すまでに、`flush_io` の `write` の外で立った印も同じに扱う。
/// 消して続けるのは、`flush_io` の `write` に届いた `SIGINT` だけ。例外が出ているときの印は残し、呼出履歴の書き出しで効かせる。
pub fn finish(mut result: Result<i32>, stdio: &mut PythonStdio) -> End {
    // `flush_io`: 標準エラー、標準出力の順に書き出し、失敗は捨てる。
    let mut flush = || {
        let _ = stdio.stderr.flush();
        let _ = stdio.stdout.flush();
    };
    if result.is_ok() {
        let before = take_interrupt();
        marks::within(Phase::Flush, flush);
        if marks::take_outside_writes() || before {
            result = Err(Exc::keyboard_interrupt().at("<module>", MODULE_LINE));
        }
    } else {
        flush();
    }
    let completed = result.is_ok();
    let (status, interrupted) = match result {
        Ok(code) => (u8::try_from(code & 0xff).unwrap_or(1), false),
        Err(exc) => {
            super::error::print_exception(&mut stdio.stderr, &exc);
            (1, exc.is_keyboard_interrupt())
        }
    };
    let code = finalize(stdio, status);
    // 既定へ戻す直前に立った印は、もう誰も見ない。例外なしの終わりなら、ここで拾う。
    if interrupted || (completed && marks::take_outside_writes()) {
        End::Interrupt
    } else {
        End::Exit(code)
    }
}

/// 標準出力・標準エラーの本物の fd への書き込み。`EINTR` のたびに `SIGINT` の印を確かめ、立っていれば止める。
pub struct StdRaw {
    pub fd: i32,
}

impl Raw for StdRaw {
    fn write(&mut self, bytes: &[u8]) -> std::result::Result<usize, RawError> {
        use dev_workflow_platform::r4g::fs::{self, WriteError};
        use std::os::fd::AsFd;
        let mut interrupted = take_interrupt;
        let result = if self.fd == 1 {
            fs::write(std::io::stdout().as_fd(), bytes, &mut interrupted)
        } else {
            fs::write(std::io::stderr().as_fd(), bytes, &mut interrupted)
        };
        result.map_err(|error| match error {
            WriteError::Os(errno) => RawError::Os(errno),
            WriteError::Interrupted => RawError::Interrupt,
        })
    }

    fn check_signals(&mut self) -> std::result::Result<(), RawError> {
        if take_interrupt() {
            Err(RawError::Interrupt)
        } else {
            Ok(())
        }
    }
}

#[cfg(test)]
mod tests;
