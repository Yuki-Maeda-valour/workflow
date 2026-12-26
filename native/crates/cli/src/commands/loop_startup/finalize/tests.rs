//! 終了の処理の書き出しの単体テスト。期待の `write` の並びは、本家 3.10.11 の実測(`ENOSPC`・`EIO` を続けて入れたもの)。
use super::*;
use crate::loop_startup::test_support::{Capture, Fault, Streams, stdio};
use std::rc::Rc;

const IGNORED: &str =
    "Exception ignored in: <_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>\n";
const HOOK_FAILED: &str =
    "Exception ignored in sys.unraisablehook: <built-in function unraisablehook>\n";
const EIO: &str = "OSError: [Errno 5] Input/output error\n";

/// 溜めた標準出力(816 バイト)を持って終わる。`script` の回数目は、標準出力と標準エラーを通した `write` の番号。
fn run(script: &[(usize, Fault)]) -> (u8, usize, String, Vec<String>) {
    let out = Capture::scripted(script);
    let mut err = Capture::scripted(script);
    err.calls = Rc::clone(&out.calls);
    err.log = Rc::clone(&out.log);
    let mut io = stdio(Streams::default(), &out, &err);
    io.stdout.write(&vec![97; 816]).unwrap();
    let code = finalize(&mut io, 0);
    super::super::system::take_interrupt();
    let written = out.bytes.borrow().len();
    let log = out.log.borrow().clone();
    (code, written, err.text(), log)
}

fn failing(count: usize) -> Vec<(usize, Fault)> {
    (1..=count).map(|at| (at, Fault::Fail(5))).collect()
}

#[test]
fn a_failed_flush_writes_two_separate_lines_and_the_rest_is_tried_again_at_teardown() {
    assert_eq!(run(&[]), (0, 816, String::new(), vec!["816".into()]));
    let (code, written, text, log) = run(&failing(1));
    assert_eq!((code, written), (120, 816));
    assert_eq!(text, format!("{IGNORED}{EIO}"));
    assert_eq!(log, ["816!5", "84", "38", "816"]);
}

#[test]
fn a_failing_hook_is_reported_once_and_the_leftovers_are_tried_twice_more() {
    let (code, written, text, _) = run(&failing(2));
    assert_eq!((code, written), (120, 816));
    assert_eq!(text, format!("{IGNORED}{HOOK_FAILED}{EIO}"));
    // `sys.unraisablehook` の失敗の行も失敗すると、型の行は書かれず、残りが後の書き出しで出る。
    for count in 3..=5 {
        let (code, written, text, _) = run(&failing(count));
        assert_eq!((code, written), (120, 816), "{count}");
        assert_eq!(text, format!("{IGNORED}{HOOK_FAILED}"), "{count}");
    }
    // 標準エラーは 2 回まで。その後に標準出力を 2 回まで試す(2 回目で書ければ、全部出る)。
    let (code, written, text, _) = run(&failing(7));
    assert_eq!((code, written, text.as_str()), (120, 816, ""));
    let (code, written, text, log) = run(&failing(99));
    assert_eq!((code, written, text.as_str()), (120, 0, ""));
    assert_eq!(
        log,
        [
            "816!5", "84!5", "160!5", "160!5", "160!5", "160!5", "816!5", "816!5"
        ]
    );
}

#[test]
fn an_interrupted_flush_is_reported_as_a_keyboard_interrupt_with_a_colon() {
    // 書けた後の確かめが `KeyboardInterrupt` になる。例外の値(空の文)があるので `: ` が付く。
    let (code, written, text, _) = run(&[(1, Fault::Signal)]);
    assert_eq!((code, written), (120, 816));
    assert_eq!(text, format!("{IGNORED}KeyboardInterrupt: \n"));
    // 失敗と重なると、印が `Exception ignored in: ` の前の確かめで見つかる。こちらの例外は値を持たないので `: ` が付かない。
    let (code, written, text, _) = run(&[(1, Fault::FailAndSignal(5))]);
    assert_eq!((code, written), (120, 816));
    assert_eq!(text, format!("{HOOK_FAILED}KeyboardInterrupt\n"));
}
