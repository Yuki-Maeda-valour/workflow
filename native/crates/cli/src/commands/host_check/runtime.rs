//! 旧版の `main()` から終了までの流れ(`host-check.py`:2148-2231 と、Python 3.10 の起動と終わり方)。
//!
//! - 差し込みの取り決め(`Inject`)。部品は、時計・単調な時計・期限の長さ・地点ごとの呼出しを、この 1 つの引数から
//!   受け取る。既定の `Plain` は何もしない(今の時刻・実時間の時計・120 秒・地点で何もしない)。環境変数は読まない
//!   (検査専用の入口だけが決まった名前の環境変数を読んで、自分の `Inject` を渡す)。
//! - 旧版が起動時に読む環境(`COLUMNS`・`LINES`・`TZ`・`TZDIR`)も、入口から値の構造体(`HostEnv`)で受け取る。
//!   `-I` の旧版は `PYTHON*` を読まないので、ここにも無い。
//! - 失敗の変換: `Missing` → 終了 3、捕まえる 7 つの型 → 終了 20 と `ERROR [host-check] …`、使い方の誤り → 2。
//!   捕まえない例外(`KeyboardInterrupt` など)は、呼出履歴の見出しと最後の行を標準エラーへ書き、終了 1
//!   (`KeyboardInterrupt` は、呼出側が信号で終わる)。
//! - 終わりの書き出し: 標準エラー・標準出力の順の `flush_io`(失敗は捨てる)、捕まえない例外の表示、`Py_FinalizeEx` の
//!   書き出し(失敗すれば終了 120)。閉じたパイプ・`/dev/full` への書き出しの 3 通りは、この順と `PyStream` の溜め方で決まる。
use super::args::{ArgEnv, Exit, ExitKind, Parsed, parse_args};
use super::localtime::import_time;
use super::py::one_line;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::PyValue;
use crate::commands::environment_guard::runtime::{PyStream, StreamKind, finalize};
use dev_workflow_platform::environment_guard as os;
use std::time::{Instant, SystemTime, UNIX_EPOCH};

/// 旧版の `MAX_SECONDS`(`identity` の hash の期限)。
pub const MAX_SECONDS: f64 = 120.0;

/// 差し込みの地点(旧版の比較用の起動が包む Python の呼出しと同じ単位)。
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum Site {
    /// `ArgumentParser.parse_args`。
    Parse,
    /// 使い方の誤りの応答を書く所(`ArgumentParser.error`)。
    Usage,
    /// help を書く所(`ArgumentParser.print_help`)。
    Help,
    /// `print(...)`(標準出力と標準エラーの両方)。
    Print,
    /// `os.open`。
    Open,
    /// `os.read`。
    Read,
    /// `os.write`。
    Write,
    /// `os.stat(name, dir_fd=fd, follow_symlinks=False)`。
    Stat,
    /// `os.fstat`。
    Fstat,
    /// `os.fsync`。
    Fsync,
    /// `os.rename`。
    Rename,
    /// `os.mkdir`。
    Mkdir,
    /// `os.lstat`(`realpath` と `lexists`)。
    Lstat,
    /// `os.readlink`(`realpath`)。
    Readlink,
    /// `os.getcwd`(`realpath` の `abspath`)。
    Getcwd,
}

impl Site {
    pub const ALL: [Site; 15] = [
        Site::Parse,
        Site::Usage,
        Site::Help,
        Site::Print,
        Site::Open,
        Site::Read,
        Site::Write,
        Site::Stat,
        Site::Fstat,
        Site::Fsync,
        Site::Rename,
        Site::Mkdir,
        Site::Lstat,
        Site::Readlink,
        Site::Getcwd,
    ];

    /// 差し込みの指定で使う名前。
    pub fn name(self) -> &'static str {
        match self {
            Site::Parse => "parse",
            Site::Usage => "usage",
            Site::Help => "help",
            Site::Print => "print",
            Site::Open => "open",
            Site::Read => "read",
            Site::Write => "write",
            Site::Stat => "stat",
            Site::Fstat => "fstat",
            Site::Fsync => "fsync",
            Site::Rename => "rename",
            Site::Mkdir => "mkdir",
            Site::Lstat => "lstat",
            Site::Readlink => "readlink",
            Site::Getcwd => "getcwd",
        }
    }
}

/// 地点の前か後か。後は、呼出しが成功したときだけ(旧版の包みは、例外の後に後の地点を通らない)。
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub enum Phase {
    Before,
    After,
}

/// 差し込みの取り決め。既定の実装は何もしない。
pub trait Inject {
    /// `time.time()`(`probe.date` の時刻。C の `time(NULL)` と同じく秒で切り捨てる)。
    fn now(&self) -> i64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX))
    }

    /// `time.monotonic()`(秒)。
    fn monotonic(&self) -> f64 {
        static BASE: std::sync::OnceLock<Instant> = std::sync::OnceLock::new();
        BASE.get_or_init(Instant::now).elapsed().as_secs_f64()
    }

    /// `MAX_SECONDS`。
    fn max_seconds(&self) -> f64 {
        MAX_SECONDS
    }

    /// 地点ごとの呼出し(信号を送る・ファイルを変える)。
    fn at(&self, _site: Site, _phase: Phase) {}
}

/// 何もしない差し込み(製品の経路はこれだけを使う)。
pub struct Plain;

impl Inject for Plain {}

/// 旧版が起動時に読む環境の値。
#[derive(Clone, Debug, Default)]
pub struct HostEnv {
    /// `COLUMNS`(UTF-8 と surrogateescape の文字番号)。
    pub columns: Option<Vec<u32>>,
    /// `LINES`。
    pub lines: Option<Vec<u32>>,
    /// 標準出力の端末の幅(端末でなければ 80)。
    pub terminal_columns: usize,
    /// `TZ`(生バイト)。Linux の時刻の写しだけが使う(Mac は libc がプロセスの環境から読む)。
    pub tz: Option<Vec<u8>>,
    /// `TZDIR`(生バイト)。
    pub tzdir: Option<Vec<u8>>,
}

/// 部品が受け取る文脈。
pub struct Cx<'a> {
    pub inject: &'a dyn Inject,
    pub env: &'a HostEnv,
}

/// `KeyboardInterrupt`。
pub fn keyboard_interrupt() -> PyException {
    PyException::new("KeyboardInterrupt", "")
}

/// 旧版は次のバイトコードの境目で、届いた `SIGINT` を `KeyboardInterrupt` にする。その境目に当たる所で呼ぶ。
pub fn check_signals() -> Result<(), PyException> {
    if os::take_sigint() {
        return Err(keyboard_interrupt());
    }
    Ok(())
}

impl Cx<'_> {
    /// 差し込みの地点。差し込みの直後に `SIGINT` の印を見る。
    pub fn site(&self, site: Site, phase: Phase) -> Result<(), PyException> {
        self.inject.at(site, phase);
        check_signals()
    }

    /// `print(text)` または `print(text, file=sys.stderr)`。
    pub fn print(&self, stream: &mut PyStream<'_>, text: &[u32]) -> Result<(), PyException> {
        self.site(Site::Print, Phase::Before)?;
        stream.print(text)?;
        self.site(Site::Print, Phase::After)
    }
}

/// コマンドの本体(旧版の `main` の `try` の中)。成功は `main` の戻り値。
pub type Dispatch<'a> = dyn FnMut(&Parsed, &Cx<'_>, &mut PyStream<'_>, &mut PyStream<'_>) -> Result<i64, PyException>
    + 'a;

/// `main` の `except` が捕まえる型か(`Missing` は別に先に捕まえる)。
pub fn caught_by_main(error: &PyException) -> bool {
    error.is_stop()
        || [
            "OSError",
            "ValueError",
            "KeyError",
            "TypeError",
            "AttributeError",
            "RecursionError",
        ]
        .iter()
        .any(|base| error.is_instance(base))
}

/// `Missing` の型名(`RuntimeError` の子で、`Stop` ではない)。
pub const MISSING: &str = "Missing";

/// 捕まえた例外の、標準エラーの 1 行(改行は `print` が足す)。
pub fn error_line(error: &PyException) -> Result<Vec<u32>, PyException> {
    let mut line = cps("ERROR [host-check] ");
    if error.type_name == MISSING {
        line.extend(cps("証明が無い: "));
        line.extend_from_slice(error.message.as_codepoints());
        return Ok(line);
    }
    if error.is_stop() {
        line.extend_from_slice(error.message.as_codepoints());
        return Ok(line);
    }
    // `f'検査を完了できない({type(exc).__name__}: {one_line(exc, 200)})'`。
    line.extend(cps(&format!("検査を完了できない({}: ", error.type_name)));
    line.extend(one_line(&PyValue::Str(error.message.clone()), 200)?);
    line.push(0x29);
    Ok(line)
}

/// 旧版の 31 行目の `import time` で起きた例外の呼出履歴の行。旧スクリプトのパスは固定名 `host-check.py`
/// (2026-11-11 17:58 の全コマンド共通の決定)。
const IMPORT_TIME_FRAME: &str = "  File \"host-check.py\", line 31, in <module>\n    import time\n";

/// `import time` の例外の、捕まえない例外の報告(呼出履歴の見出し・旧スクリプトの行・最後の行)。
pub fn import_time_report(error: &PyException) -> Vec<u32> {
    let mut out = cps("Traceback (most recent call last):\n");
    out.extend(cps(IMPORT_TIME_FRAME));
    out.extend(cps(&error.type_name));
    if !error.message.as_codepoints().is_empty() {
        out.extend(cps(": "));
        out.extend_from_slice(error.message.as_codepoints());
    }
    out.push(10);
    out
}

/// `python3 -I -B host-check.py <args>` が終了するまで。戻り値は(終了コード, 捕まえない `KeyboardInterrupt` で終わったか)。
///
/// 引数の解析の前に、旧版の `import time`(`init_timezone`)の確かめをする。失敗すれば何も読まず・書かずに、
/// 呼出履歴を標準エラーに出して終了 1(旧版と同じく、どのコマンドでも起動の時点で止まる)。その前に届いていた
/// `SIGINT` は、旧版がそれより前のバイトコードの境目で投げるので、先に `KeyboardInterrupt` にする。
pub fn run_main(
    args: &[Vec<u32>],
    cx: &Cx<'_>,
    stdout: &mut PyStream<'_>,
    stderr: &mut PyStream<'_>,
    dispatch: &mut Dispatch<'_>,
) -> (i32, bool) {
    let mut at_import = false;
    let outcome = check_signals()
        .and_then(|()| import_time(cx.env, Plain.now()).inspect_err(|_| at_import = true));
    let outcome = outcome.and_then(|()| run_body(args, cx, stdout, stderr, dispatch));
    // `main` の後の `flush_io`: 標準エラー、標準出力の順に flush し、失敗は黙って捨てる。
    let _ = stderr.flush();
    let _ = stdout.flush();
    let mut interrupted = false;
    let status = match outcome {
        Ok(code) => (code & 0xff) as i32,
        Err(error) => {
            interrupted = error.type_name == "KeyboardInterrupt";
            let report = if at_import {
                import_time_report(&error)
            } else {
                error.uncaught_report()
            };
            let _ = stderr.write_text(&report);
            1
        }
    };
    (finalize(stdout, stderr).unwrap_or(status), interrupted)
}

fn run_body(
    args: &[Vec<u32>],
    cx: &Cx<'_>,
    stdout: &mut PyStream<'_>,
    stderr: &mut PyStream<'_>,
    dispatch: &mut Dispatch<'_>,
) -> Result<i64, PyException> {
    let env = ArgEnv {
        columns: cx.env.columns.clone(),
        lines: cx.env.lines.clone(),
        terminal_columns: cx.env.terminal_columns,
    };
    cx.site(Site::Parse, Phase::Before)?;
    let parsed = match parse_args(args, &env) {
        Ok(parsed) => parsed,
        Err(exit) => return finish_exit(&exit, cx, stdout, stderr),
    };
    cx.site(Site::Parse, Phase::After)?;
    match dispatch(&parsed, cx, stdout, stderr) {
        Ok(code) => {
            // 旧版は次のバイトコードの境目で `KeyboardInterrupt` を投げる。印が残っていれば、ここで投げる。
            check_signals()?;
            Ok(code)
        }
        Err(error) if error.type_name == MISSING || caught_by_main(&error) => {
            let code = if error.type_name == MISSING { 3 } else { 20 };
            // `print(..., file=sys.stderr)` の失敗は、例外の処理中に起きた例外になる。
            let line = error_line(&error).map_err(|failure| failure.during(error.clone()))?;
            cx.print(stderr, &line)
                .map_err(|failure| failure.during(error))?;
            Ok(code)
        }
        Err(error) => Err(error),
    }
}

/// `parser.exit(...)` までの出力。
fn finish_exit(
    exit: &Exit,
    cx: &Cx<'_>,
    stdout: &mut PyStream<'_>,
    stderr: &mut PyStream<'_>,
) -> Result<i64, PyException> {
    cx.site(
        match exit.kind {
            ExitKind::Help => Site::Help,
            ExitKind::Usage => Site::Usage,
        },
        Phase::Before,
    )?;
    for (kind, text) in &exit.outputs {
        match kind {
            StreamKind::Stdout => stdout.write_text(text)?,
            StreamKind::Stderr => stderr.write_text(text)?,
        }
    }
    Ok(i64::from(exit.code))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;
    use std::io::Write;

    /// 先頭から `capacity` バイトまで受け取り、それ以降は `code` の errno で失敗する書込み先。
    pub(super) struct Sink {
        pub capacity: Option<usize>,
        pub code: i32,
        pub data: Vec<u8>,
    }

    impl Write for Sink {
        fn write(&mut self, chunk: &[u8]) -> std::io::Result<usize> {
            if let Some(capacity) = self.capacity
                && self.data.len() >= capacity
                && !chunk.is_empty()
            {
                return Err(std::io::Error::from_raw_os_error(self.code));
            }
            let count = match self.capacity {
                Some(capacity) => chunk.len().min(capacity - self.data.len()),
                None => chunk.len(),
            };
            self.data.extend_from_slice(&chunk[..count]);
            Ok(count)
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    fn sink(capacity: Option<usize>, code: i32) -> Sink {
        Sink {
            capacity,
            code,
            data: Vec::new(),
        }
    }

    fn run(
        args: &[&str],
        out: &mut Sink,
        err: &mut Sink,
        dispatch: &mut Dispatch<'_>,
    ) -> (i32, bool) {
        let _serial = super::super::fs::tests::serial();
        let env = HostEnv {
            terminal_columns: 80,
            ..HostEnv::default()
        };
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        let args: Vec<Vec<u32>> = args.iter().map(|a| cps(a)).collect();
        let mut stdout = PyStream::new(out, StreamKind::Stdout, false, 4096, false);
        let mut stderr = PyStream::new(err, StreamKind::Stderr, false, 4096, false);
        run_main(&args, &cx, &mut stdout, &mut stderr, dispatch)
    }

    const ID: [&str; 3] = ["identity", "--host", "/x"];

    fn fails_with(
        error: PyException,
    ) -> impl FnMut(&Parsed, &Cx<'_>, &mut PyStream<'_>, &mut PyStream<'_>) -> Result<i64, PyException>
    {
        move |_, _, _, _| Err(error.clone())
    }

    #[test]
    fn caught_failures_become_error_lines() {
        for (error, code, line) in [
            (
                PyException::new(MISSING, "/s/x.json"),
                3,
                "ERROR [host-check] 証明が無い: /s/x.json\n",
            ),
            (
                PyException::stop("理由\n2 行目"),
                20,
                "ERROR [host-check] 理由\n2 行目\n",
            ),
            (
                PyException::new(
                    "FileNotFoundError",
                    "[Errno 2] No such file or directory: 'nonexist'",
                ),
                20,
                "ERROR [host-check] 検査を完了できない(FileNotFoundError: [Errno 2] No such file or directory: 'nonexist')\n",
            ),
            (
                PyException::new(
                    "JSONDecodeError",
                    "Expecting value: line 1 column 1 (char 0)",
                ),
                20,
                "ERROR [host-check] 検査を完了できない(JSONDecodeError: Expecting value: line 1 column 1 (char 0))\n",
            ),
            (
                PyException::new("AttributeError", "'list' object has no attribute 'rstrip'"),
                20,
                "ERROR [host-check] 検査を完了できない(AttributeError: 'list' object has no attribute 'rstrip')\n",
            ),
            (
                PyException::recursion(" while decoding a JSON array from a unicode string"),
                20,
                "ERROR [host-check] 検査を完了できない(RecursionError: maximum recursion depth exceeded while decoding a JSON array from a unicode string)\n",
            ),
            (
                PyException::new("UnicodeEncodeError", "x\ty"),
                20,
                "ERROR [host-check] 検査を完了できない(UnicodeEncodeError: x y)\n",
            ),
        ] {
            let (mut out, mut err) = (sink(None, 0), sink(None, 0));
            let status = run(&ID, &mut out, &mut err, &mut fails_with(error));
            assert_eq!(status, (code, false));
            assert_eq!(String::from_utf8(err.data).unwrap(), line);
            assert!(out.data.is_empty());
        }
    }

    #[test]
    fn the_detail_is_cut_at_200_codepoints_and_closed() {
        let message = "a".repeat(250);
        let (mut out, mut err) = (sink(None, 0), sink(None, 0));
        let status = run(
            &ID,
            &mut out,
            &mut err,
            &mut fails_with(PyException::new("OSError", &message)),
        );
        assert_eq!(status.0, 20);
        assert_eq!(
            String::from_utf8(err.data).unwrap(),
            format!(
                "ERROR [host-check] 検査を完了できない(OSError: {})\n",
                "a".repeat(200)
            )
        );
    }

    #[test]
    fn uncaught_errors_print_the_last_line_and_exit_1() {
        let (mut out, mut err) = (sink(None, 0), sink(None, 0));
        let status = run(
            &ID,
            &mut out,
            &mut err,
            &mut fails_with(keyboard_interrupt()),
        );
        assert_eq!(status, (1, true));
        assert_eq!(
            String::from_utf8(err.data).unwrap(),
            "Traceback (most recent call last):\nKeyboardInterrupt\n"
        );
        let (mut out, mut err) = (sink(None, 0), sink(None, 0));
        let status = run(
            &ID,
            &mut out,
            &mut err,
            &mut fails_with(PyException::new("MemoryError", "")),
        );
        assert_eq!(status, (1, false));
    }

    #[test]
    fn a_broken_stderr_turns_failures_and_usage_errors_into_120() {
        for args in [&ID[..], &["identity"][..]] {
            let (mut out, mut err) = (sink(None, 0), sink(Some(0), 32));
            let status = run(
                args,
                &mut out,
                &mut err,
                &mut fails_with(PyException::stop("x")),
            );
            assert_eq!(status, (120, false), "{args:?}");
            assert!(out.data.is_empty() && err.data.is_empty());
        }
    }

    /// 1 回の印字のバイト数 B(本文と改行)で決まる、閉じたパイプ・`/dev/full` への書き出しの 3 通り。
    #[test]
    fn a_broken_stdout_ends_in_three_ways() {
        for (code, name) in [
            (32, "BrokenPipeError: [Errno 32] Broken pipe"),
            (28, "OSError: [Errno 28] No space left on device"),
        ] {
            for (size, status, stderr) in [
                (
                    4096,
                    120,
                    format!(
                        "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\n{name}\n"
                    ),
                ),
                (4097, 0, String::new()),
                (8191, 0, String::new()),
                (
                    8192,
                    20,
                    format!("ERROR [host-check] 検査を完了できない({})\n", name),
                ),
            ] {
                let (mut out, mut err) = (sink(Some(0), code), sink(None, 0));
                let text = cps(&"x".repeat(size - 1));
                let outcome = run(&ID, &mut out, &mut err, &mut |_, cx, stdout, _| {
                    cx.print(stdout, &text)?;
                    Ok(0)
                });
                assert_eq!(outcome, (status, false), "{size}");
                assert_eq!(String::from_utf8(err.data).unwrap(), stderr, "{size}");
                assert!(out.data.is_empty());
            }
        }
        // help を /dev/full へ出すと、120 と同じ 2 行。
        let (mut out, mut err) = (sink(Some(0), 28), sink(None, 0));
        let outcome = run(
            &["-h"],
            &mut out,
            &mut err,
            &mut |_, _, _, _| unreachable!(),
        );
        assert_eq!(outcome, (120, false));
        assert!(
            to_string(&crate::commands::environment_guard::pystr::decode_fs(
                &err.data
            ))
            .ends_with("OSError: [Errno 28] No space left on device\n")
        );
    }

    #[test]
    fn a_full_nonblocking_stdout_drops_the_output() {
        // 空きの無い待たずに書くパイプ(EAGAIN)。書けるバイトは 0。
        let errno = if cfg!(target_os = "macos") { 35 } else { 11 };
        let (mut out, mut err) = (sink(Some(0), errno), sink(None, 0));
        let outcome = run(&ID, &mut out, &mut err, &mut |_, cx, stdout, _| {
            cx.print(stdout, &cps("{}"))?;
            Ok(0)
        });
        assert!(out.data.is_empty());
        assert_eq!(outcome.0, 120);
        assert_eq!(
            String::from_utf8(err.data).unwrap(),
            format!(
                "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nBlockingIOError: [Errno {errno}] write could not complete without blocking\n"
            )
        );
    }

    #[test]
    fn the_injection_points_raise_keyboard_interrupt_only_when_sigint_arrives() {
        struct Count(std::cell::RefCell<Vec<(Site, Phase)>>);
        impl Inject for Count {
            fn at(&self, site: Site, phase: Phase) {
                self.0.borrow_mut().push((site, phase));
            }
        }
        let _serial = super::super::fs::tests::serial();
        let seen = Count(std::cell::RefCell::new(Vec::new()));
        let env = HostEnv::default();
        let cx = Cx {
            inject: &seen,
            env: &env,
        };
        let mut out = sink(None, 0);
        let mut err = sink(None, 0);
        let args: Vec<Vec<u32>> = ID.iter().map(|a| cps(a)).collect();
        {
            let mut stdout = PyStream::new(&mut out, StreamKind::Stdout, false, 4096, false);
            let mut stderr = PyStream::new(&mut err, StreamKind::Stderr, false, 4096, false);
            let status = run_main(
                &args,
                &cx,
                &mut stdout,
                &mut stderr,
                &mut |_, cx, stdout, _| {
                    cx.print(stdout, &cps("ok"))?;
                    Ok(0)
                },
            );
            assert_eq!(status, (0, false));
        }
        assert_eq!(out.data, b"ok\n");
        assert_eq!(
            *seen.0.borrow(),
            vec![
                (Site::Parse, Phase::Before),
                (Site::Parse, Phase::After),
                (Site::Print, Phase::Before),
                (Site::Print, Phase::After),
            ]
        );
    }
}
