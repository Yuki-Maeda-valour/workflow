//! 旧 Python が `main` の前に標準エラーへ書く所: `Python runtime initialized with LC_CTYPE=C …` の警告と、
//! 起動するファイルの確かめ(`pymain_get_importer`)・`Py_MakePendingCalls` で見つけた `SIGINT` の後始末。
//!
//! 設定の段階の失敗の診断(`Fatal Python error: …`)の書き出しもここにある。
//!
//! どれも本家 3.10.11 の実測と C のソース(`Python/sysmodule.c`・`Python/pylifecycle.c`・`Modules/main.c`)に合わせる。
use super::error::{Exc, Frame, print_exception};
use super::marks::{self, Phase};
use super::stream::TextStream;
use super::system::take_interrupt;
use crate::r4g_support::text::from_str;
use dev_workflow_platform::r4g::Errno;
use dev_workflow_platform::r4g::fs::WriteError;

/// C の `stderr`(溜めない fd 2)への `fputs`。失敗は表に出ない。
pub type CStderr<'a> = &'a mut dyn FnMut(&[u8]);

/// C の `fprintf(stderr, …)` が、溜めない `stderr` へ 1 度に渡す大きさ。基準の glibc 2.39(2.37 以降)は、`vfprintf` の 128 バイトの
/// 溜め場所がいっぱいになるたびに書き出す(`stdio-common/printf_buffer_to_file.c`)。Mac は 1 回で書くと推測した(未確認)。
/// `fputs` はこの溜め場所を通らず、文を 1 回で渡す。
pub const PRINTF_STAGE: usize = if cfg!(target_os = "linux") {
    128
} else {
    usize::MAX
};

/// C の `fprintf(stderr, …)`。`stage` バイトごとに `put` へ渡し、書き切れなかったら(偽)、残りの段を書かない。
pub fn c_printf(text: &[u8], stage: usize, put: &mut dyn FnMut(&[u8]) -> bool) {
    for piece in text.chunks(stage) {
        if !put(piece) {
            return;
        }
    }
}

/// C の溜めない `stderr` への 1 度の書き出し(glibc の `_IO_new_file_write`)。途中まで書けたら残りを続け、失敗(`write` が `None`)したらやめる。
/// 全部を書けたら真。
pub fn c_write(bytes: &[u8], write: &mut dyn FnMut(&[u8]) -> Option<usize>) -> bool {
    let mut rest = bytes;
    while !rest.is_empty() {
        match write(rest) {
            Some(count) if count > 0 => rest = &rest[count..],
            _ => return false,
        }
    }
    true
}

/// fd 2 への `write` 1 回分。`EINTR` のたびに渡した関数を呼び、偽なら呼び直す(`r4g::fs::write` と同じ約束)。
pub type RawWrite<'a> =
    &'a mut dyn FnMut(&[u8], &mut dyn FnMut() -> bool) -> std::result::Result<usize, WriteError>;

/// `fatal_error` の書き出し。旧版は、文を小片に分けて、小片ごとに 1 回ずつ `write` する(`_Py_write_noraise`)。
/// `EINTR` は呼び直し、ほかの失敗と途中までの書き込みは、その小片の残りだけを捨てて次の小片へ進む。
/// 標準入出力がディレクトリのときの `型: 文` の行だけは、起動の途中の `sys.stderr`(溜めない簡易版)へ例外として書く。
pub fn fatal_error(diagnostic: &[u8], write: RawWrite<'_>) {
    for line in diagnostic.split_inclusive(|byte| *byte == b'\n') {
        if is_exception(line) {
            print_early_exception(line, write);
            continue;
        }
        for piece in fatal_pieces(line) {
            let _ = write(piece, &mut || false);
        }
    }
}

const FATAL: &[u8] = b"Fatal Python error: ";
const STATE: &[u8] = b"Python runtime state: ";
const THREAD: &[u8] = b"Current thread 0x";

fn is_exception(line: &[u8]) -> bool {
    line.starts_with(b"IsADirectoryError: ")
}

/// 診断の 1 行を、旧版の `PUTS`・`_Py_DumpHexadecimal` の区切りで分ける。
fn fatal_pieces(line: &[u8]) -> Vec<&[u8]> {
    let (body, newline) = line.split_at(line.len() - usize::from(line.ends_with(b"\n")));
    let pieces: Vec<&[u8]> = if let Some(rest) = body.strip_prefix(FATAL) {
        // 関数の名前・`: `・文。
        let name = find(rest, b": ").unwrap_or(rest.len());
        let colon = (name + 2).min(rest.len());
        vec![
            FATAL,
            &rest[..name],
            &rest[name..colon],
            &rest[colon..],
            newline,
        ]
    } else if let Some(rest) = body.strip_prefix(STATE) {
        vec![STATE, rest, newline]
    } else if let Some(rest) = line.strip_prefix(THREAD) {
        // 16 進の値と、改行までの残り。
        let digits = find(rest, b" ").unwrap_or(rest.len());
        vec![THREAD, &rest[..digits], &rest[digits..]]
    } else {
        vec![line]
    };
    pieces
        .into_iter()
        .filter(|piece| !piece.is_empty())
        .collect()
}

fn find(text: &[u8], needle: &[u8]) -> Option<usize> {
    text.windows(needle.len())
        .position(|window| window == needle)
}

/// 起動の途中の `sys.stderr`(`stdprinter`)への `PyErr_Display`(呼出履歴なし)。
/// 書く前に、待っている信号を見る(`PyObject_Str`)。`EINTR` でも信号を見て、来ていれば失敗にする。
/// `EAGAIN` は例外にならない(`stdprinter` の `write` が `None` を返す)ので、その小片だけが欠けて、次の小片へ進む。
fn print_early_exception(line: &[u8], write: RawWrite<'_>) {
    let mut put = |text: &[u8]| {
        !take_interrupt()
            && matches!(
                write(text, &mut take_interrupt),
                Ok(_) | Err(WriteError::Os(Errno::AGAIN))
            )
    };
    let body = line.strip_suffix(b"\n").unwrap_or(line);
    let name = find(body, b": ").unwrap_or(body.len());
    if put(&body[..name]) {
        if take_interrupt() {
            let _ = put(b": <exception str() failed>");
        } else if put(b": ") {
            let _ = put(&body[(name + 2).min(body.len())..]);
        }
    }
    // 最後の改行は、途中で失敗してもいつも試す。
    let _ = put(b"\n");
}

/// `pymain_get_importer` が失敗したときの 1 行。
const IMPORTER_FAILED: &str = "Failed checking if argv[0] is an import path entry\n";

/// `zipimport` の中で `KeyboardInterrupt` になる所。凍結したモジュールなので、ソースの行は無い。
const ZIPIMPORT_INIT: Frame = Frame {
    lib: Some("<frozen zipimport>"),
    line: 64,
    function: "__init__",
    source: "",
};

/// `PySys_WriteStderr`・`PySys_FormatStderr`。`sys.stderr` への書き出しが例外(`KeyboardInterrupt` を含む)になったら、
/// 例外を消し、同じ文を C の `stderr` へもう 1 度書く。溜め場所に残ったバイトは、`sys.stderr` の次の書き出しで出る。
/// 書く前の信号の確かめは無い(`PyObject_Str` を通らない)。
pub fn sys_write_stderr(stderr: &mut TextStream, c_stderr: CStderr<'_>, text: &str) {
    if stderr.write(&from_str(text)).is_err() {
        c_stderr(text.as_bytes());
    }
}

/// 警告の後、旧スクリプトを動かす前までに、残った `SIGINT` の印を見る 2 か所。続けるなら `None`、旧スクリプトを動かさずに終わるなら終了コード。
///
/// 1. `pymain_get_importer`: `zipimport` の中で `KeyboardInterrupt` になり、1 行と呼出履歴を書いて続ける。
///    見るのは、警告の `write` と書き直しの `write` の間に立った印だけ([`Phase::Warning`])。
/// 2. `pymain_run_file_obj` の `Py_MakePendingCalls`: 1 の書き出しの間に届いて残った印で `KeyboardInterrupt` になり、
///    呼出履歴の無い例外を書いて終了コード 1 で終わる(信号では終わらない)。
fn check_before_script(stderr: &mut TextStream, c_stderr: CStderr<'_>) -> Option<i32> {
    if !marks::within(Phase::Warning, take_interrupt) {
        return None;
    }
    marks::within(Phase::AfterWarning, || {
        sys_write_stderr(stderr, c_stderr, IMPORTER_FAILED);
        print_exception(stderr, &Exc::keyboard_interrupt().push(ZIPIMPORT_INIT));
        if take_interrupt() {
            print_exception(stderr, &Exc::keyboard_interrupt());
            return Some(1);
        }
        None
    })
}

/// `Python runtime initialized …` の警告(あれば)を書き、残った印の後始末をする。戻りは [`check_before_script`] と同じ。
/// 警告の `write` より前か、書き直しの後に立った印は、消さずに残す(旧スクリプトの先頭の確かめで `KeyboardInterrupt` になる)。
/// 警告を書かない起動では、印に触れない。
pub fn before_script(
    stderr: &mut TextStream,
    c_stderr: CStderr<'_>,
    warning: Option<&str>,
) -> Option<i32> {
    let warning = warning?;
    marks::within(Phase::Warning, || {
        sys_write_stderr(stderr, c_stderr, warning);
    });
    check_before_script(stderr, c_stderr)
}

#[cfg(test)]
mod tests;
