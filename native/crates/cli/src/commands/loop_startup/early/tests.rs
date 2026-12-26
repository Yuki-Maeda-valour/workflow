//! 警告の書き直しと、残った `SIGINT` の後始末の単体テスト。期待は、どれも本家 3.10.11 の実測の形。
use super::*;
use crate::loop_startup::test_support::{Capture, Fault, Streams, stdio};

const WARNING: &str = "warning\n";
const FOUR_LINES: &str = "Failed checking if argv[0] is an import path entry\nTraceback (most recent call last):\n  File \"<frozen zipimport>\", line 64, in __init__\nKeyboardInterrupt\n";

/// 警告 → 確かめの順に動かす。C の `stderr` も同じ fd 2(同じ `Capture`)へ書く。戻りは(標準エラー, 終わるときの終了コード)。
fn run(buffered: bool, script: &[(usize, Fault)]) -> (String, Option<i32>) {
    use crate::r4g_support::python_io::Raw;
    let err = Capture::scripted(script);
    let streams = Streams {
        buffered,
        ..Streams::default()
    };
    let mut io = stdio(streams, &Capture::default(), &err);
    let mut direct = crate::loop_startup::marks::Watched(err.clone());
    let mut c_stderr = |bytes: &[u8]| {
        let _ = direct.write(bytes);
    };
    let code = before_script(&mut io.stderr, &mut c_stderr, Some(WARNING));
    let _ = io.stderr.flush();
    assert!(!take_interrupt(), "印が残った: {script:?}");
    (err.text(), code)
}

#[test]
fn a_failed_warning_is_written_again_to_the_c_stderr_and_the_leftover_comes_out_later() {
    let twice = WARNING.repeat(2);
    // 溜める形: 書けても、書いた後の確かめが `KeyboardInterrupt` になる。失敗なら、残ったバイトが次の書き出しで出る。
    assert_eq!(run(true, &[]), (WARNING.to_owned(), None));
    assert_eq!(run(true, &[(1, Fault::Signal)]), (twice.clone(), None));
    assert_eq!(run(true, &[(1, Fault::Fail(28))]), (twice, None));
    // 溜めない形: 失敗した文は残らないので、書き直しの 1 回だけ。
    assert_eq!(
        run(false, &[(1, Fault::Fail(5))]),
        (WARNING.to_owned(), None)
    );
    // 書き直しも失敗したら、溜めない形では何も出ない。
    let both = [(1, Fault::Fail(5)), (2, Fault::Fail(5))];
    assert_eq!(run(false, &both), (String::new(), None));
}

#[test]
fn a_mark_left_after_the_warning_prints_four_lines_and_goes_on() {
    let once = format!("{WARNING}{FOUR_LINES}");
    let twice = format!("{WARNING}{WARNING}{FOUR_LINES}");
    assert_eq!(run(false, &[(1, Fault::Signal)]), (once.clone(), None));
    assert_eq!(run(false, &[(1, Fault::FailAndSignal(5))]), (once, None));
    let both = [(1, Fault::Signal), (2, Fault::Signal)];
    assert_eq!(run(true, &both), (twice.clone(), None));
    assert_eq!(run(true, &[(1, Fault::FailAndSignal(5))]), (twice, None));
}

#[test]
fn a_mark_left_after_the_four_lines_ends_with_code_one_without_running_the_script() {
    // 溜めない形で、4 行の最後の改行(8 回目の `write`。その前は、警告・1 行目・見出し・`File` の行・型・空の文)に届いた印が残る。
    let last = [(1, Fault::Signal), (7, Fault::Signal)];
    let (text, code) = run(false, &last);
    assert_eq!(code, Some(1));
    assert_eq!(text, format!("{WARNING}{FOUR_LINES}KeyboardInterrupt\n"));
}

/// 診断を `script` の故障つきで書く。戻りは(出た文, `write` の回数)。
fn fatal(diagnostic: &str, script: &[(usize, WriteFault)]) -> (String, usize) {
    let (mut out, mut calls) = (Vec::new(), 0usize);
    fatal_error(diagnostic.as_bytes(), &mut |bytes, interrupted| {
        loop {
            calls += 1;
            let fault = script.iter().find(|(at, _)| *at == calls);
            match fault.map(|(_, fault)| *fault) {
                Some(WriteFault::Eintr) if interrupted() => return Err(WriteError::Interrupted),
                Some(WriteFault::Eintr) => {}
                Some(WriteFault::Eio) => {
                    return Err(WriteError::Os(dev_workflow_platform::r4g::Errno::IO));
                }
                Some(WriteFault::Eagain) => {
                    return Err(WriteError::Os(dev_workflow_platform::r4g::Errno::AGAIN));
                }
                None => {
                    out.extend_from_slice(bytes);
                    return Ok(bytes.len());
                }
            }
        }
    });
    assert!(!take_interrupt());
    (String::from_utf8(out).expect("診断は UTF-8"), calls)
}

#[derive(Clone, Copy)]
enum WriteFault {
    Eintr,
    Eio,
    Eagain,
}

const DIRECTORY: &str = "Fatal Python error: init: can't\nPython runtime state: core\nIsADirectoryError: [Errno 21] D: 1\n\nCurrent thread 0x00ab (most recent call first):\n  <no Python frame>\n";

#[test]
fn a_fatal_diagnostic_is_written_piece_by_piece_and_only_the_failed_piece_is_lost() {
    // 小片の数は、本家 3.10.11 の `strace` の並びと同じ 17。
    assert_eq!(fatal(DIRECTORY, &[]), (DIRECTORY.to_owned(), 17));
    for at in 1..=17 {
        // `EINTR` は、どの小片でも呼び直すので全部出る。
        let (text, calls) = fatal(DIRECTORY, &[(at, WriteFault::Eintr)]);
        assert_eq!((text.as_str(), calls), (DIRECTORY, 18), "{at}");
    }
    for (at, lost) in [
        (1, "Fatal Python error: "),
        (4, "can't"),
        (7, "core"),
        (15, "00ab"),
        (17, "  <no Python frame>\n"),
    ] {
        let expected = DIRECTORY.replacen(lost, "", 1);
        assert_eq!(fatal(DIRECTORY, &[(at, WriteFault::Eio)]).0, expected);
    }
    // 例外の行は、型が書けなければ後ろも書かず、最後の改行だけを試す。
    let expected = DIRECTORY.replace("IsADirectoryError: [Errno 21] D: 1", "");
    assert_eq!(fatal(DIRECTORY, &[(9, WriteFault::Eio)]).0, expected);
}

#[test]
fn a_full_nonblocking_pipe_loses_only_the_piece_of_the_early_exception() {
    // `stdprinter` の `write` は `EAGAIN` を例外にしない(`None` を返す)。その小片だけが欠け、後ろの小片は書く。
    for (at, lost) in [
        (9, "IsADirectoryError"),
        (10, ": "),
        (11, "[Errno 21] D: 1"),
    ] {
        let line = "IsADirectoryError: [Errno 21] D: 1";
        let expected = DIRECTORY.replace(line, &line.replacen(lost, "", 1));
        let got = fatal(DIRECTORY, &[(at, WriteFault::Eagain)]);
        assert_eq!(got, (expected, 17), "{at}");
    }
    let all: Vec<_> = (1..=17).map(|at| (at, WriteFault::Eagain)).collect();
    assert_eq!(fatal(DIRECTORY, &all), (String::new(), 17));
}

/// 警告の前か、書き直しの後に立った印は消えずに残り、旧スクリプトの先頭で `SIGINT` での終わりになる。4 行も書かない。
#[test]
fn a_mark_outside_the_warning_writes_is_kept_and_ends_the_script_by_sigint() {
    use crate::loop_startup::runtime::{End, finish, python_main};
    use crate::loop_startup::system::{RealSystem, TEST_INTERRUPT};
    use crate::loop_startup::test_support::settings;
    use crate::r4g_support::ScriptedClock;
    use crate::r4g_support::python_io::Raw;
    let mark = || TEST_INTERRUPT.with(|mark| mark.set(true));
    let twice = WARNING.repeat(2);
    for buffered in [true, false] {
        // (警告を書くか, 印が立つ時, 最初の警告の失敗, 出る警告)
        for (warned, when, script, shown) in [
            (false, "before", vec![], ""),
            (true, "before", vec![], WARNING),
            (true, "after", vec![], WARNING),
            (true, "after", vec![(1, Fault::Fail(28))], twice.as_str()),
        ] {
            let (out, err) = (Capture::default(), Capture::scripted(&script));
            let streams = Streams {
                buffered,
                ..Streams::default()
            };
            let mut io = stdio(streams, &out, &err);
            let mut direct = crate::loop_startup::marks::Watched(err.clone());
            let mut c_stderr = |bytes: &[u8]| {
                let _ = direct.write(bytes);
            };
            if when == "before" {
                mark();
            }
            let warning = warned.then_some(WARNING);
            assert_eq!(before_script(&mut io.stderr, &mut c_stderr, warning), None);
            if when == "after" {
                mark();
            }
            // 端末の幅を問い合わせない形。印を見るのは、本体の先頭だけになる。
            let mut settings = settings();
            settings.columns = Some(b"80".to_vec());
            settings.lines = Some(b"24".to_vec());
            let clock = Box::new(ScriptedClock::new(vec![1.0]).unwrap());
            let result = python_main(
                &[b"--help".to_vec()],
                &settings,
                &mut || 80,
                &mut RealSystem::new(clock),
                &mut io,
            );
            let case = format!("{buffered} {warned} {when} {script:?}");
            assert_eq!(finish(result, &mut io), End::Interrupt, "{case}");
            assert_eq!(out.text(), "", "{case}");
            let text = err.text();
            assert!(!text.contains("Failed checking"), "{case}: {text}");
            let shown = if buffered || script.is_empty() {
                shown
            } else {
                WARNING // 溜めない形では、失敗した文は残らない。
            };
            assert!(
                text.starts_with(&format!("{shown}Traceback (most recent")),
                "{case}: {text}"
            );
            assert!(text.ends_with("\nKeyboardInterrupt\n"), "{case}: {text}");
        }
    }
}

/// `c_printf` と `c_write` をつないで動かす。`script` は `write` の n 回目(1 から)の戻り(無ければ全部を書く)。戻りは渡した大きさの並びと、書けたバイト。
fn print(text: &[u8], stage: usize, script: &[(usize, Option<usize>)]) -> (Vec<usize>, Vec<u8>) {
    let (mut sizes, mut written) = (Vec::new(), Vec::new());
    c_printf(text, stage, &mut |piece| {
        c_write(piece, &mut |rest| {
            sizes.push(rest.len());
            let count = script
                .iter()
                .find(|(at, _)| *at == sizes.len())
                .map_or(Some(rest.len()), |(_, count)| *count)?;
            written.extend_from_slice(&rest[..count]);
            Some(count)
        })
    });
    (sizes, written)
}

#[test]
fn a_formatted_message_is_written_in_stages_and_stops_at_the_first_failure() {
    let text: Vec<u8> = (0..144).collect();
    // 地域設定の置き換えの警告(144 バイト)は、基準の glibc 2.39 で 128 + 16 の 2 回。
    assert_eq!(print(&text, 128, &[]), (vec![128, 16], text.clone()));
    assert_eq!(print(&text[..128], 128, &[]).0, [128]);
    assert_eq!(print(&text[..129], 128, &[]).0, [128, 1]);
    // 失敗したら、残りの段を書かない。
    assert_eq!(print(&text, 128, &[(1, None)]), (vec![128], Vec::new()));
    assert_eq!(
        print(&text, 128, &[(2, None)]),
        (vec![128, 16], text[..128].to_vec())
    );
    // 1 段の中の短い書き込みは、その段の残りだけを続ける(次の段とまとめない)。続きが失敗したら、そこでやめる。
    assert_eq!(
        print(&text, 128, &[(1, Some(100))]),
        (vec![128, 28, 16], text.clone())
    );
    assert_eq!(
        print(&text, 128, &[(1, Some(100)), (2, None)]),
        (vec![128, 28], text[..100].to_vec())
    );
    // 区切りの無い機械(Mac)は 1 回。
    assert_eq!(print(&text, usize::MAX, &[]).0, [144]);
    let expected = if cfg!(target_os = "linux") {
        128
    } else {
        usize::MAX
    };
    assert_eq!(PRINTF_STAGE, expected);
}
