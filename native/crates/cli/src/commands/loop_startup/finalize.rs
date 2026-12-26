//! 終了の処理(`Py_FinalizeEx`)のうち、標準出力・標準エラーに触れる所。
//!
//! R4G の `PythonStdio::finalize` は、`Exception ignored in` の 2 行を 1 回で書き、その後の書き直しを持たない。
//! 旧版は行ごとに書き、`sys.unraisablehook` の失敗も書き、処理系の片付けで残りをもう 2 回まで書こうとするので、R4L 専用に持つ。
use super::error::{Exc, write_object};
use super::stream::{PythonStdio, TextStream};
use crate::r4g_support::python_io::PyError;
use crate::r4g_support::text::{PyText, from_str};
use dev_workflow_platform::loop_startup::signal;

/// `repr(sys.unraisablehook)`。
const HOOK: &str = "<built-in function unraisablehook>";

/// `write_unraisable_exc_file`。`value` が偽なら、例外の値が無い(正規化していない `KeyboardInterrupt`)ので `: ` も書かない。
fn write_unraisable_to(
    stderr: &mut TextStream,
    prefix: &[&str],
    object: &str,
    exc: &Exc,
    value: bool,
) -> Result<(), PyError> {
    let mut write = |text: &PyText| write_object(stderr, text);
    for part in prefix {
        write(&from_str(part))?;
    }
    if write(&from_str(object)).is_err() {
        write(&from_str("<object repr() failed>"))?;
    }
    write(&from_str("\n"))?;
    write(&from_str(&exc.name))?;
    if value {
        write(&from_str(": "))?;
        if write(&exc.message).is_err() {
            write(&from_str("<exception str() failed>"))?;
        }
    }
    write(&from_str("\n"))?;
    stderr.flush()
}

/// `PyErr_WriteUnraisable(obj)`。`sys.unraisablehook`(組込み)が失敗したら、その失敗を、同じ書き方で 1 度だけ書く(その失敗は捨てる)。
fn write_unraisable(stderr: &mut TextStream, object: &str, error: &PyError) {
    let exc = Exc::from_io(error);
    if let Err(failure) =
        write_unraisable_to(stderr, &["Exception ignored in: "], object, &exc, true)
    {
        let exc = Exc::from_io(&failure);
        let _ = write_unraisable_to(
            stderr,
            &["Exception ignored in sys.unraisablehook", ": "],
            HOOK,
            &exc,
            !exc.is_keyboard_interrupt(),
        );
    }
}

/// 終了の処理。`code` は書き出しがすべて通ったときの終了コードで、失敗すれば 120。
pub fn finalize(stdio: &mut PythonStdio, code: u8) -> u8 {
    let mut failed = false;
    // `flush_std_files`。
    if let Err(error) = stdio.stdout.flush() {
        failed = true;
        let repr = stdio.stdout.repr();
        write_unraisable(&mut stdio.stderr, &repr, &error);
    }
    failed |= stdio.stderr.flush().is_err();
    // `_PySignal_Fini`。この後の `SIGINT` は、既定の扱い(すぐ信号で終わる)になる。
    signal::restore_default();
    // 処理系の片付けで `TextIOWrapper` が消えるときの `close()`: `flush()` と、内側の `buffer.close()` の 2 回、残りを書こうとする。
    // 失敗は捨て、終了コードも変えない。
    for stream in [&mut stdio.stderr, &mut stdio.stdout] {
        for _ in 0..2 {
            let _ = stream.flush();
        }
    }
    if failed { 120 } else { code }
}

#[cfg(test)]
mod tests;
