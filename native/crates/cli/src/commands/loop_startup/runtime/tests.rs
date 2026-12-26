//! `main` の振り分けと終わりの順の単体テスト。標準入出力の代わり(`Capture`)に故障を与える。
use super::*;
use crate::loop_startup::test_support::{Capture, Streams, stdio};

const NO_SPACE: i32 = 28;

fn text(n: usize) -> Vec<u32> {
    vec![u32::from(b'a'); n]
}

fn text_of(bytes: &[u8]) -> String {
    String::from_utf8_lossy(bytes).into_owned()
}

/// 成功の JSON(長さ T は改行を含む)を、いつも失敗する標準出力へ出したときの終わり方。
/// 境目は、バイトの段の大きさ(4096)と、文字の段の 8192 で決まる。
#[test]
fn the_success_output_to_a_failing_stdout_follows_the_table_of_t() {
    let ignored = "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nOSError: [Errno 28] No space left on device\n";
    for (t, want) in [
        (1usize, "ignored"),
        (4095, "ignored"),
        (4096, "ignored"),
        (4097, "silent"),
        (8191, "silent"),
        (8192, "print"),
        (9000, "print"),
    ] {
        let (out, err) = (
            Capture {
                fail: Some((0, NO_SPACE)),
                ..Capture::default()
            },
            Capture::default(),
        );
        let mut io = stdio(Streams::default(), &out, &err);
        let printed = print(&mut io.stdout, &text(t - 1));
        match want {
            // 4096 以下: バイトの段に溜まり、`flush_io` の失敗は捨てられ、終わりの書き出しで失敗する(終了コード 120)。
            "ignored" => {
                assert!(printed.is_ok(), "{t}");
                let end = finish(Ok(0), &mut io);
                assert_eq!(end, End::Exit(120), "{t}");
                assert_eq!(text_of(&err.bytes.borrow()), ignored, "{t}");
            }
            // 4097〜8191: `flush_io` の書き出しが先に失敗して溜め場所が空になるので、何も出さず終了コード 0。
            "silent" => {
                assert!(printed.is_ok(), "{t}");
                assert_eq!(finish(Ok(0), &mut io), End::Exit(0), "{t}");
                assert!(err.bytes.borrow().is_empty(), "{t}");
            }
            // 8192 以上: `print` の中で失敗する(`main` が捕まえて `ERROR` の行と終了コード 20 にする)。
            _ => assert!(printed.is_err(), "{t}"),
        }
    }
}

#[test]
fn a_closed_pipe_is_a_broken_pipe_error() {
    let (out, err) = (
        Capture {
            fail: Some((0, 32)),
            ..Capture::default()
        },
        Capture::default(),
    );
    let mut io = stdio(Streams::default(), &out, &err);
    print(&mut io.stdout, &text(10)).unwrap();
    assert_eq!(finish(Ok(0), &mut io), End::Exit(120));
    assert_eq!(
        text_of(&err.bytes.borrow()),
        "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\nBrokenPipeError: [Errno 32] Broken pipe\n"
    );
}

#[test]
fn unbuffered_output_fails_inside_print_even_when_short() {
    let (out, err) = (
        Capture {
            fail: Some((0, NO_SPACE)),
            ..Capture::default()
        },
        Capture::default(),
    );
    let mut io = stdio(
        Streams {
            buffered: false,
            blksize: 4096,
        },
        &out,
        &err,
    );
    assert!(print(&mut io.stdout, &text(3)).is_err());
    // バッファのある標準出力なら、同じ短い出力は失敗しない。
    let (out, err) = (
        Capture {
            fail: Some((0, NO_SPACE)),
            ..Capture::default()
        },
        Capture::default(),
    );
    let mut io = stdio(Streams::default(), &out, &err);
    assert!(print(&mut io.stdout, &text(3)).is_ok());
}

#[test]
fn the_error_line_splits_the_reason_prefixes_into_codes() {
    let line = |exc: &Exc| {
        text_of(&crate::r4g_support::text::encode_backslashreplace(
            &error_line(exc),
        ))
    };
    assert_eq!(
        line(&Exc::stop("bare: bare リポジトリには使えない")),
        "ERROR [bare] bare リポジトリには使えない"
    );
    assert_eq!(
        line(&Exc::stop("not-toplevel: x")),
        "ERROR [not-toplevel] x"
    );
    assert_eq!(line(&Exc::stop("not-git: x")), "ERROR [not-git] x");
    // 接頭は `: ` まで込みで見る。ほかの語は、符号にしない。
    assert_eq!(line(&Exc::stop("bare:x")), "ERROR [startup-state] bare:x");
    assert_eq!(line(&Exc::stop("理由")), "ERROR [startup-state] 理由");
    // `OSError` と `ValueError` の理由は固定。
    assert_eq!(
        line(&Exc::os(2, Some(b"x"))),
        "ERROR [startup-state] 管理パスを安全に確認できない"
    );
    assert_eq!(
        line(&Exc::value_error("embedded null byte")),
        "ERROR [startup-state] 管理パスを安全に確認できない"
    );
}

/// 捕まえない例外は、`flush_io` の後に呼出履歴を出し、終了コード 1。`KeyboardInterrupt` は、出力の後に `SIGINT` で終わる。
#[test]
fn an_uncaught_exception_prints_the_traceback_after_the_flush() {
    let (out, err) = (Capture::default(), Capture::default());
    let mut io = stdio(Streams::default(), &out, &err);
    io.stdout.write(&text(3)).unwrap();
    io.stderr
        .write(&crate::r4g_support::text::from_str("before\n"))
        .unwrap();
    let exc = Exc::type_error("boom")
        .at("resolve", 199)
        .at("<module>", MODULE_LINE);
    assert_eq!(finish(Err(exc), &mut io), End::Exit(1));
    assert_eq!(text_of(&out.bytes.borrow()), "aaa");
    assert_eq!(
        text_of(&err.bytes.borrow()),
        "before\nTraceback (most recent call last):\n  File \"loop-startup.py\", line 336, in <module>\n    sys.exit(main())\n  File \"loop-startup.py\", line 199, in resolve\n    input_path = os.path.abspath(repo)\nTypeError: boom\n"
    );
    let (out, err) = (Capture::default(), Capture::default());
    let mut io = stdio(Streams::default(), &out, &err);
    assert_eq!(
        finish(Err(Exc::keyboard_interrupt()), &mut io),
        End::Interrupt
    );
    assert_eq!(text_of(&err.bytes.borrow()), "KeyboardInterrupt\n");
}

/// 書き出しの失敗と `SIGINT` が同じ `write` に重なったとき。受ける `except` がある所だけ、入口で `KeyboardInterrupt` になる。
#[test]
fn a_failure_and_a_signal_in_one_write_follow_the_handlers_of_the_old_script() {
    use crate::loop_startup::test_support::{Fault, run_with, settings};
    use crate::r4g_support::ScriptedClock;
    let run = |args: &[&[u8]], buffered: bool, stdout: bool, at: usize| {
        let fault = Capture::scripted(&[(at, Fault::FailAndSignal(5))]);
        let (out, err) = if stdout {
            (fault, Capture::default())
        } else {
            (Capture::default(), fault)
        };
        let mut system = crate::loop_startup::system::RealSystem::new(Box::new(
            ScriptedClock::new(vec![1.0]).unwrap(),
        ));
        let streams = Streams {
            buffered,
            ..Streams::default()
        };
        run_with(args, &settings(), streams, out, err, &mut system)
    };
    let missing: &[&[u8]] = &[b"--repo", b"/nonexistent-r4l", b"--state-base", b"/x"];
    let unknown: &[&[u8]] = &[b"--repo", b"r", b"--state-base", b"s", b"extra"];
    let text = |bytes: &[u8]| text_of(bytes);
    for buffered in [true, false] {
        // `ERROR` の行(331 行): 元の例外 → `OSError` → `KeyboardInterrupt` の 3 段。溜めた行は連鎖の前に出る。
        let got = run(missing, buffered, false, 1);
        assert!(got.interrupted);
        let shown = text(&got.stderr);
        assert_eq!(shown.matches("During handling").count(), 2, "{shown}");
        assert_eq!(shown.matches("line 331, in main").count(), 2, "{shown}");
        assert_eq!(shown.starts_with("ERROR"), buffered, "{shown}");
        assert!(shown.ends_with("\nKeyboardInterrupt\n"), "{shown}");
        // 必須の欠け(`parse_known_args` の `try` の中): `OSError` → `KeyboardInterrupt`。
        for at in [1, 2] {
            let got = run(&[b"--bogus"], buffered, false, at);
            assert!(got.interrupted);
            let shown = text(&got.stderr);
            assert_eq!(shown.matches("During handling").count(), 1, "{shown}");
            assert_eq!(shown.matches("line 1866, in parse_known_args").count(), 2);
            assert!(shown.ends_with("\nKeyboardInterrupt\n"), "{shown}");
            // 値の欠け(1869 行)と未知の引数(1836 行)は `try` の外なので、信号では終わらない。
            for args in [&[&b"--repo"[..]][..], unknown] {
                let got = run(args, buffered, false, at);
                assert_eq!((got.code, got.interrupted), (1, false));
                assert!(!text(&got.stderr).contains("KeyboardInterrupt"));
            }
        }
    }
    // help(溜めない形): 標準出力の失敗も同じ。
    let got = run(&[b"--help"], false, true, 1);
    assert!(got.interrupted);
    assert!(text(&got.stderr).contains("line 2567, in print_help"));
    // 溜める形の help は、`flush_io` が失敗を捨て、残った印が終了の処理の `KeyboardInterrupt: ` になる。
    let got = run(&[b"--help"], true, true, 1);
    assert_eq!((got.code, got.interrupted), (120, false));
    assert!(text(&got.stderr).ends_with("\nKeyboardInterrupt: \n"));
}

#[test]
fn a_failing_stderr_at_the_end_makes_the_exit_code_120() {
    let (out, err) = (
        Capture::default(),
        Capture {
            fail: Some((0, NO_SPACE)),
            ..Capture::default()
        },
    );
    let mut io = stdio(Streams::default(), &out, &err);
    io.stderr
        .write(&crate::r4g_support::text::from_str("x"))
        .unwrap();
    assert_eq!(finish(Ok(20), &mut io), End::Exit(120));
}

#[test]
fn the_exit_status_is_the_low_byte_of_the_system_exit_code() {
    for (code, want) in [(0, 0), (2, 2), (20, 20), (256, 0), (-1, 255)] {
        let (out, err) = (Capture::default(), Capture::default());
        let mut io = stdio(Streams::default(), &out, &err);
        assert_eq!(finish(Ok(code), &mut io), End::Exit(want));
    }
}

#[test]
fn pythonoptimize_and_the_other_environment_flags_are_read_like_python() {
    let env = |value: &str| vec![(b"PYTHONOPTIMIZE".to_vec(), value.as_bytes().to_vec())];
    for (value, want) in [
        ("", 0),
        ("0", 0),
        ("1", 1),
        ("2", 2),
        ("5", 5),
        ("abc", 1),
        ("-1", 1),
        (" 2", 2),
        ("+2", 2),
        ("2 ", 1),
        ("99999999999", 1),
    ] {
        assert_eq!(super::super::optimize_level(&env(value)), want, "{value:?}");
    }
    assert_eq!(super::super::optimize_level(&[]), 0);
}

/// `PYTHONUNBUFFERED` は `_Py_get_env_flag` と同じに読む(空・未設定・`0`・`00` は効かない。正の整数・整数でない値・負の数は効く)。
#[test]
fn pythonunbuffered_is_read_like_python() {
    use crate::r4g_support::python_startup::config;
    for (value, buffered) in [
        ("", true),
        ("0", true),
        ("00", true),
        ("1", false),
        ("2", false),
        ("abc", false),
        ("-1", false),
        (" 1", false),
        ("1 ", false),
    ] {
        let env = vec![(b"PYTHONUNBUFFERED".to_vec(), value.as_bytes().to_vec())];
        assert_eq!(config(&env).unwrap().buffered, buffered, "{value:?}");
    }
    assert!(config(&[]).unwrap().buffered);
}

/// 端末への問い合わせの回数。`shutil.get_terminal_size()` は、`COLUMNS` と `LINES` の両方が正の整数のときだけ問い合わせない。
/// 旧版の実測: help と使い方の誤りは 10 回(`add_argument` の 9 回と書式の 1 回)、resolve は 9 回。
#[test]
fn the_terminal_is_queried_like_shutil_does_only_unless_columns_and_lines_are_both_positive() {
    use crate::r4g_support::ScriptedClock;
    let queries = |columns: Option<&str>, lines: Option<&str>, args: &[&[u8]]| {
        let settings = Settings {
            max_str_digits: 4300,
            columns: columns.map(|v| v.as_bytes().to_vec()),
            lines: lines.map(|v| v.as_bytes().to_vec()),
            optimize: 0,
        };
        let (out, err) = (Capture::default(), Capture::default());
        let mut io = stdio(Streams::default(), &out, &err);
        let count = std::cell::Cell::new(0usize);
        let mut terminal = || {
            count.set(count.get() + 1);
            100usize
        };
        let mut system = crate::loop_startup::system::RealSystem::new(Box::new(
            ScriptedClock::new(vec![1.0]).unwrap(),
        ));
        let argv: Vec<Vec<u8>> = args.iter().map(|a| a.to_vec()).collect();
        let _ = python_main(&argv, &settings, &mut terminal, &mut system, &mut io);
        count.get()
    };
    for args in [&[&b"--help"[..]][..], &[&b"--bogus"[..]][..]] {
        assert_eq!(queries(None, None, args), 10);
        assert_eq!(queries(Some("100"), None, args), 10);
        assert_eq!(queries(None, Some("30"), args), 10);
        assert_eq!(queries(Some("100"), Some("30"), args), 0);
        // 0 以下・不正は、設定が無いのと同じ(問い合わせる)。
        assert_eq!(queries(Some("100"), Some("0"), args), 10);
        assert_eq!(queries(Some("abc"), Some("30"), args), 10);
        assert_eq!(queries(Some("-5"), Some("30"), args), 10);
    }
    // resolve(引数が正しい)は、`add_argument` の 9 回だけ(書式は使わない)。ここでは実在しない場所を渡すので、本体は失敗するが、問い合わせの回数は同じ。
    let ok: &[&[u8]] = &[
        b"--repo",
        b"/nonexistent-r4l",
        b"--state-base",
        b"/nonexistent-r4l",
    ];
    assert_eq!(queries(None, None, ok), 9);
    assert_eq!(queries(Some("100"), Some("30"), ok), 0);
    assert_eq!(queries(Some("100"), None, ok), 9);
}

fn mark() {
    crate::loop_startup::system::TEST_INTERRUPT.with(|mark| mark.set(true));
}

/// 端末の幅を問い合わせるかどうかの 2 通りの設定。
fn both_settings() -> [Settings; 2] {
    let asked = crate::loop_startup::test_support::settings();
    let mut fixed = asked.clone();
    fixed.columns = Some(b"80".to_vec());
    fixed.lines = Some(b"24".to_vec());
    [asked, fixed]
}

fn main_with(args: &[&[u8]], settings: &Settings, io: &mut PythonStdio) -> Result<i32> {
    let clock = Box::new(crate::r4g_support::ScriptedClock::new(vec![1.0]).unwrap());
    let argv: Vec<Vec<u8>> = args.iter().map(|a| a.to_vec()).collect();
    let mut system = crate::loop_startup::system::RealSystem::new(clock);
    python_main(&argv, settings, &mut || 80, &mut system, io)
}

const MISSING: &[&[u8]] = &[b"--repo", b"/nonexistent-r4l", b"--state-base", b"/x"];
const NO_REQUIRED: &[&[u8]] = &[b"--bogus"];

/// `main` が例外なしで終わった後、`flush_io` の直前に立った印: 出力は全部出て、`SIGINT` で終わる。
#[test]
fn a_mark_just_before_flush_io_prints_everything_and_ends_by_sigint() {
    for settings in both_settings() {
        for buffered in [true, false] {
            for (args, code) in [(&[&b"--help"[..]][..], 0), (MISSING, 20), (NO_REQUIRED, 2)] {
                let show = |marked: bool| {
                    let (out, err) = (Capture::default(), Capture::default());
                    let streams = Streams {
                        buffered,
                        ..Streams::default()
                    };
                    let mut io = stdio(streams, &out, &err);
                    let result = main_with(args, &settings, &mut io);
                    assert_eq!(result.as_ref().ok(), Some(&code));
                    if marked {
                        mark();
                    }
                    (finish(result, &mut io), out.text(), err.text())
                };
                let (end, out, err) = show(false);
                assert_eq!(end, End::Exit(code as u8));
                let (marked, all, shown) = show(true);
                assert_eq!(marked, End::Interrupt, "{args:?}");
                assert_eq!(all, out, "{args:?}");
                assert!(shown.starts_with(&err), "{shown}");
                assert!(shown.ends_with("\nKeyboardInterrupt\n"), "{shown}");
            }
        }
    }
    // 成功の JSON と同じ、`print` で溜めた(溜めない形では書いた)出力。
    for buffered in [true, false] {
        let (out, err) = (Capture::default(), Capture::default());
        let streams = Streams {
            buffered,
            ..Streams::default()
        };
        let mut io = stdio(streams, &out, &err);
        print(&mut io.stdout, &text(815)).unwrap();
        mark();
        assert_eq!(finish(Ok(0), &mut io), End::Interrupt);
        assert_eq!(out.text(), format!("{}\n", "a".repeat(815)));
        assert!(err.text().ends_with("\nKeyboardInterrupt\n"));
    }
}

/// `flush_io` の `write` そのものに届いた `SIGINT` だけは、捨てて終了コード 0。
#[test]
fn a_signal_in_the_flush_io_write_itself_is_dropped() {
    let (out, err) = (
        Capture::scripted(&[(1, crate::loop_startup::test_support::Fault::Signal)]),
        Capture::default(),
    );
    let mut io = stdio(Streams::default(), &out, &err);
    print(&mut io.stdout, &text(815)).unwrap();
    assert_eq!(finish(Ok(0), &mut io), End::Exit(0));
    assert_eq!((out.bytes.borrow().len(), err.text().as_str()), (816, ""));
}

/// 捕まえない例外が出た後の印は、終わり方を変えない(終了コード 1)。溜めない形では、最初の書き出しで効いて改行だけになる。
#[test]
fn a_mark_after_an_uncaught_exception_keeps_exit_code_one() {
    for (buffered, want) in [(true, "\n"), (false, "\n")] {
        let (out, err) = (Capture::default(), Capture::default());
        let streams = Streams {
            buffered,
            ..Streams::default()
        };
        let mut io = stdio(streams, &out, &err);
        let exc = Exc::type_error("boom").at("<module>", MODULE_LINE);
        mark();
        assert_eq!(finish(Err(exc), &mut io), End::Exit(1));
        assert_eq!(err.text(), want);
    }
}

/// 溜める(直接書く)前の印: その出力は出ない。
#[test]
fn a_mark_before_the_output_suppresses_it() {
    for settings in both_settings() {
        for buffered in [true, false] {
            let streams = Streams {
                buffered,
                ..Streams::default()
            };
            for args in [&[&b"--help"[..]][..], MISSING, NO_REQUIRED] {
                let (out, err) = (Capture::default(), Capture::default());
                let mut io = stdio(streams, &out, &err);
                mark();
                let result = main_with(args, &settings, &mut io);
                assert_eq!(finish(result, &mut io), End::Interrupt);
                assert_eq!(out.text(), "");
                assert!(err.text().starts_with("Traceback"), "{}", err.text());
            }
            // 観察の後、`print` の直前(成功の JSON は標準出力、`ERROR` の行は標準エラー)。
            for stdout in [true, false] {
                let (out, err) = (Capture::default(), Capture::default());
                let mut io = stdio(streams, &out, &err);
                mark();
                let stream = if stdout {
                    &mut io.stdout
                } else {
                    &mut io.stderr
                };
                let printed = print(stream, &text(20));
                assert_eq!(printed, Err(python_io::PyError::Interrupt));
                let failed = Err(Exc::keyboard_interrupt());
                assert_eq!(finish(failed, &mut io), End::Interrupt);
                assert_eq!(
                    (out.text(), err.text()),
                    (String::new(), "KeyboardInterrupt\n".into())
                );
            }
            // help と使い方の誤りの、書く直前。
            for args in [&[&b"--help"[..]][..], NO_REQUIRED] {
                let (out, err) = (Capture::default(), Capture::default());
                let mut io = stdio(streams, &out, &err);
                let argv: Vec<Vec<u8>> = args.iter().map(|a| a.to_vec()).collect();
                let exit = args::parse(&argv, 78, true).unwrap_err();
                mark();
                let result = write_exit(&exit, &mut io);
                assert_eq!(finish(result, &mut io), End::Interrupt);
                assert_eq!(out.text(), "");
                assert!(err.text().starts_with("Traceback"), "{}", err.text());
            }
        }
    }
}

/// 最後に印を見た後、fd への `write` の直前までに立った印でも、その `write` はしない。
#[test]
fn a_mark_between_the_last_check_and_the_write_stops_the_write() {
    let err = Capture::default();
    let mut raw = marks::Watched(err.clone());
    let written = marks::output(|| {
        mark();
        raw.write(b"abc")
    });
    assert_eq!((written, *err.calls.borrow()), (Ok(3), 0));
    assert!(take_interrupt());
}
