//! 例外と呼出履歴の書き出しの単体テスト。
use super::*;
use crate::loop_startup::test_support::{Capture, Streams, rendered, stdio};
use crate::r4g_support::text::from_str;

#[test]
fn a_traceback_lists_frames_from_the_outside_in_with_the_source_lines() {
    let exc = Exc::stop("理由")
        .at("tick", 46)
        .at("directory", 59)
        .at("resolve", 208);
    assert_eq!(
        rendered(&exc),
        concat!(
            "Traceback (most recent call last):\n",
            "  File \"loop-startup.py\", line 208, in resolve\n",
            "    root = observation.directory(top)\n",
            "  File \"loop-startup.py\", line 59, in directory\n",
            "    self.tick()\n",
            "  File \"loop-startup.py\", line 46, in tick\n",
            "    raise Stop(\"起動前の管理パス検査が上限を超えた\")\n",
            "__main__.Stop: 理由\n"
        )
    );
}

#[test]
fn an_exception_without_frames_prints_only_its_line() {
    assert_eq!(rendered(&Exc::keyboard_interrupt()), "KeyboardInterrupt\n");
    assert_eq!(
        rendered(&Exc::os(28, None)),
        "OSError: [Errno 28] No space left on device\n"
    );
    assert_eq!(
        rendered(&Exc::os(2, Some(b"a b"))),
        "FileNotFoundError: [Errno 2] No such file or directory: 'a b'\n"
    );
    assert_eq!(
        rendered(&Exc::os(32, None)),
        "BrokenPipeError: [Errno 32] Broken pipe\n"
    );
    assert_eq!(
        rendered(&Exc::os(17, Some(b"x"))),
        "FileExistsError: [Errno 17] File exists: 'x'\n"
    );
    // `ENOLCK` の番号は機種で違う(Linux は 37、Mac は 77。Mac の 37 は `EALREADY` で、型も文も変わる)。
    let nolck = dev_workflow_platform::r4g::Errno::NOLCK.raw_os_error();
    #[cfg(target_os = "linux")]
    assert_eq!(nolck, 37);
    #[cfg(target_os = "macos")]
    assert_eq!(nolck, 77);
    assert_eq!(
        rendered(&Exc::os(nolck, None)),
        format!("OSError: [Errno {nolck}] No locks available\n")
    );
}

/// 同じ行が 4 回以上続くと、3 回までを出して残りを回数にまとめる(1 回だけ余れば `time`、それ以上は `times`)。
#[test]
fn repeated_frames_are_summarised_after_three() {
    let frame = |count: usize| {
        let mut exc = Exc::stop("x");
        for _ in 0..count {
            exc = exc.at("directory", 61);
        }
        rendered(&exc)
    };
    assert_eq!(frame(3).matches("line 61").count(), 3);
    assert!(!frame(3).contains("Previous line"));
    assert_eq!(frame(4).matches("line 61").count(), 3);
    assert!(frame(4).contains("  [Previous line repeated 1 more time]\n"));
    assert!(frame(5).contains("  [Previous line repeated 2 more times]\n"));
    // 違う行が間に入ると、数え直す。
    let mixed = Exc::stop("x")
        .at("directory", 61)
        .at("directory", 61)
        .at("entry", 80)
        .at("directory", 61)
        .at("directory", 61);
    assert!(!rendered(&mixed).contains("Previous line"));
}

#[test]
fn a_chain_prints_the_cause_first_with_the_right_connecting_sentence() {
    let cause = Exc::value_error("bad").at("read_binding", 172);
    let direct = Exc::stop("読めない")
        .at("read_binding", 174)
        .caused_by(cause.clone());
    let text = rendered(&direct);
    let at = text
        .find("The above exception was the direct cause of the following exception:")
        .unwrap();
    assert!(text[..at].contains("ValueError: bad\n\n"));
    assert!(text[at..].contains("__main__.Stop: 読めない"));
    let context = Exc::os(28, None).at("main", 331).during(Exc::stop("元"));
    let text = rendered(&context);
    assert!(text.contains("__main__.Stop: 元\n\nDuring handling of the above exception, another exception occurred:\n\nTraceback"));
    // 連鎖の途中の例外も、それぞれの呼出履歴を持つ。
    assert_eq!(
        text.matches("Traceback (most recent call last):").count(),
        1
    );
}

/// 書き出しの失敗の後に残るバイトと、失敗した後の書き方(`File` の行までの失敗で残りをやめ、最後の改行と flush はいつも試す)。
#[test]
fn a_failing_stream_stops_the_frames_but_still_tries_the_final_newline() {
    let (out, err) = (Capture::default(), Capture::default());
    let mut io = stdio(Streams::default(), &out, &err);
    // 1 回目の書き出し(見出し。改行を含むので flush される)だけが失敗する。
    let failing = Capture {
        fail: Some((1, 28)),
        ..Capture::default()
    };
    io.stderr = crate::loop_startup::stream::TextStream::new(
        crate::r4g_support::python_io::Stream::Stderr,
        Box::new(failing.clone()),
        crate::r4g_support::python_io::StreamConfig {
            buffered: true,
            terminal: false,
            blksize: 4096,
        },
    );
    io.stderr.write(&from_str("pending\n")).ok();
    print_exception(&mut io.stderr, &Exc::stop("x").at("tick", 46));
    // 先に溜まった行は、後の書き出しで一緒に出る。呼出履歴の本体は、最初の失敗で諦めるので、最後の 1 行(型と文)は出ない。
    let written = String::from_utf8_lossy(&failing.bytes.borrow()).into_owned();
    assert!(written.starts_with("pending\n"), "{written:?}");
}

/// 区切りの文の書き出しだけが失敗すると、外側の例外は呼出履歴も型も書かず、改行だけを試す(本家 3.10.11 の実測)。
#[test]
fn a_failed_separator_leaves_only_the_newline_of_the_outer_exception() {
    use crate::loop_startup::test_support::Fault;
    let run = |chain: &Exc, buffered: bool, at: usize| {
        let err = Capture::scripted(&[(at, Fault::Fail(28))]);
        let streams = Streams {
            buffered,
            ..Streams::default()
        };
        let mut io = stdio(streams, &Capture::default(), &err);
        print_exception(&mut io.stderr, chain);
        err.text()
    };
    let inner = Exc::value_error("bad").at("read_binding", 172);
    for direct in [false, true] {
        let outer = Exc::stop("x").at("read_binding", 174);
        let (chain, sentence) = if direct {
            (outer.caused_by(inner.clone()), CAUSE)
        } else {
            (outer.during(inner.clone()), CONTEXT)
        };
        // 溜める形: 見出し・`File`・ソース・型の 4 回の後、5 回目が区切り。残った区切りは、改行の書き出しで出る。
        assert_eq!(
            run(&chain, true, 5),
            format!("{}{sentence}\n", rendered(&inner))
        );
        // 溜めない形: 見出し・`File`・字下げ・ソース・改行・型・`: `・文・改行の 9 回の後、10 回目が区切り。残らない。
        assert_eq!(run(&chain, false, 10), format!("{}\n", rendered(&inner)));
    }
}

/// 溜めない形では、`write` の間に届いた `SIGINT` を、次に書く前の確かめが拾う。
#[test]
fn a_signal_during_an_unbuffered_traceback_is_found_before_the_next_object() {
    use crate::loop_startup::test_support::Fault;
    let run = |at: usize| {
        let err = Capture::scripted(&[(at, Fault::Signal)]);
        let streams = Streams {
            buffered: false,
            ..Streams::default()
        };
        let mut io = stdio(streams, &Capture::default(), &err);
        print_exception(&mut io.stderr, &Exc::stop("x").at("tick", 46));
        crate::loop_startup::system::take_interrupt();
        err.text()
    };
    const HEAD: &str = "Traceback (most recent call last):\n";
    const FILE: &str = "  File \"loop-startup.py\", line 46, in tick\n";
    // 見出しの間に届くと、改行だけになる。
    assert_eq!(run(1), format!("{HEAD}\n"));
    // `File` の行の間なら、ソースの行だけが消えて続く。
    assert_eq!(run(2), format!("{HEAD}{FILE}__main__.Stop: x\n"));
    // 型の名前の間なら、文を作れない。
    assert_eq!(
        run(8),
        format!("{}: <exception str() failed>\n", {
            let text = rendered(&Exc::stop("x").at("tick", 46));
            text[..text.len() - ": x\n".len()].to_owned()
        })
    );
}

#[test]
fn io_errors_become_the_matching_exceptions() {
    use crate::r4g_support::python_io::PyError;
    use dev_workflow_platform::r4g::Errno;
    assert_eq!(
        rendered(&Exc::from_io(&PyError::Os(Errno::from_raw_os_error(28)))),
        "OSError: [Errno 28] No space left on device\n"
    );
    assert_eq!(
        rendered(&Exc::from_io(&PyError::InvalidLength {
            returned: 9,
            requested: 3
        })),
        "OSError: raw write() returned invalid length 9 (should have been between 0 and 3)\n"
    );
    assert_eq!(
        rendered(&Exc::from_io(&PyError::Interrupt)),
        "KeyboardInterrupt\n"
    );
}

#[test]
fn only_stop_oserror_and_valueerror_are_caught_by_main() {
    assert!(Exc::stop("x").caught_by_main());
    assert!(Exc::os(2, None).caught_by_main());
    assert!(Exc::value_error("x").caught_by_main());
    assert!(!Exc::recursion("").caught_by_main());
    assert!(!Exc::type_error("x").caught_by_main());
    assert!(!Exc::keyboard_interrupt().caught_by_main());
    // 保存ファイルの読み込みは、`ValueError`(派生を含む)と `RecursionError` だけを `Stop` にする。
    assert!(Exc::value_error("x").caught_by_binding_reader());
    assert!(Exc::recursion("").caught_by_binding_reader());
    assert!(!Exc::stop("x").caught_by_binding_reader());
    assert!(!Exc::os(2, None).caught_by_binding_reader());
}
