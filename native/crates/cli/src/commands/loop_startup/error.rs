//! 旧スクリプトの例外と、捕まえない例外の呼出履歴(`Traceback (most recent call last):`)の書き出し。
//!
//! 例外は、型・文・呼出履歴のフレーム(ファイル・行・関数・ソースの行)・連鎖(原因か処理中の例外)を持つ。
//! フレームは、例外が呼出しを遡るたびに `at` で足す(旧版の呼出しの 1 行ずつに対応させる)。
//! 書き出しは、CPython 3.10 の `print_exception_recursive` と `tb_printinternal` と同じ順・同じ区切りの
//! `write` で標準エラーへ出す(失敗した後に残るバイトが旧版と同じになる)。
//!
//! 書き方の型紙: `loop_state/error.rs`(S2L。別の単位の非公開のモジュールなので、この単位の専用にして作り直した)。
//! `r4g_support::traceback::print_exception` の書き出しの規則(`File` の行までの失敗で残りをやめる・最後の改行と
//! flush はいつも試す)を、連鎖と繰り返しのまとめに広げた。
use super::sources;
use super::stream::TextStream;
use super::system::take_interrupt;
use crate::r4g_support::python_io::{PyError, os_error_type};
use crate::r4g_support::strerror;
use crate::r4g_support::text::{PyText, decode, from_str};
use dev_workflow_platform::r4g::Errno;

/// 旧スクリプトの `File` 欄。
pub const SCRIPT: &str = "loop-startup.py";

/// 呼出履歴の 1 段。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    /// 旧スクリプトなら `None`。標準ライブラリならそのファイルの名前(`<CPython3.10>/` の下)。
    pub lib: Option<&'static str>,
    pub line: u32,
    pub function: &'static str,
    pub source: &'static str,
}

impl Frame {
    /// 標準ライブラリのフレーム。固定名 `<CPython3.10>/<file>` で出す(2026-11-11 17:58・21:35 の決定)。
    pub const fn lib(
        file: &'static str,
        function: &'static str,
        line: u32,
        source: &'static str,
    ) -> Self {
        Self {
            lib: Some(file),
            line,
            function,
            source,
        }
    }

    /// 旧スクリプトのフレーム。ソースの行は `sources.rs`(旧スクリプトから機械的にコピーした表)から引く。
    pub fn script(function: &'static str, line: u32) -> Self {
        Self {
            lib: None,
            line,
            function,
            source: sources::script_line(line),
        }
    }

    fn file(&self) -> String {
        match self.lib {
            // 凍結したモジュール(`<frozen zipimport>`)は、ファイルの名前がそのまま出る。
            Some(file) if file.starts_with('<') => file.to_owned(),
            Some(file) => format!("<CPython3.10>/{file}"),
            None => SCRIPT.to_owned(),
        }
    }
}

/// `main` と読み込みの `except` が型で振り分けるための分類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Class {
    Stop,
    /// `OSError` と、その派生。
    Os,
    /// `ValueError` と、その派生(`UnicodeError`・`JSONDecodeError`)。
    Value,
    /// `RecursionError`。
    Recursion,
    Type,
    /// `KeyboardInterrupt`。
    Keyboard,
    /// `argparse.ArgumentError`。
    Argument,
}

/// 旧スクリプトの例外 1 つ。
#[derive(Clone, Debug)]
pub struct Exc {
    pub class: Class,
    /// 型の `__module__`。組込みは `None`(`builtins` は出さない)。
    pub module: Option<&'static str>,
    pub name: String,
    pub message: PyText,
    /// 内側から外側の順(足した順)。
    pub frames: Vec<Frame>,
    /// 原因(`raise … from`)か処理中の例外(`__context__`)。真なら直接の原因。
    pub chain: Option<(Box<Exc>, bool)>,
}

pub type Result<T> = std::result::Result<T, Exc>;

impl Exc {
    fn new(class: Class, module: Option<&'static str>, name: &str, message: PyText) -> Self {
        Self {
            class,
            module,
            name: name.to_owned(),
            message,
            frames: Vec::new(),
            chain: None,
        }
    }

    /// 旧スクリプトの `Stop`(`__main__.Stop`)。
    pub fn stop(reason: &str) -> Self {
        Self::new(Class::Stop, Some("__main__"), "Stop", from_str(reason))
    }

    /// `OSError` の派生。型は `errno` から決まる。ファイル名があれば `: 'name'` を足す(`repr`)。
    pub fn os(errno: i32, filename: Option<&[u8]>) -> Self {
        let name = filename.map(decode);
        Self::new(
            Class::Os,
            None,
            os_error_type(errno),
            strerror::os_error(errno, name.as_deref()),
        )
    }

    pub fn value_error(message: &str) -> Self {
        Self::new(Class::Value, None, "ValueError", from_str(message))
    }

    pub fn type_error(message: &str) -> Self {
        Self::new(Class::Type, None, "TypeError", from_str(message))
    }

    /// `RecursionError`。`reason` は `maximum recursion depth exceeded` の後ろ(` while calling a Python object` など)。
    pub fn recursion(reason: &str) -> Self {
        Self::new(
            Class::Recursion,
            None,
            "RecursionError",
            from_str(&format!("maximum recursion depth exceeded{reason}")),
        )
    }

    pub fn keyboard_interrupt() -> Self {
        Self::new(Class::Keyboard, None, "KeyboardInterrupt", Vec::new())
    }

    /// `argparse.ArgumentError`(`str()` は `argument <名前>: <文>`)。
    pub fn argument_error(message: PyText) -> Self {
        Self::new(Class::Argument, Some("argparse"), "ArgumentError", message)
    }

    /// 標準出力・標準エラーへの書き込みの失敗。
    pub fn from_io(error: &PyError) -> Self {
        match error {
            // 待たずに書くパイプが満杯(`BufferedWriter` の `_set_BlockingIOError`)。
            PyError::Os(errno) if *errno == Errno::AGAIN => {
                let number = errno.raw_os_error();
                Self::new(
                    Class::Os,
                    None,
                    os_error_type(number),
                    from_str(&format!(
                        "[Errno {number}] write could not complete without blocking"
                    )),
                )
            }
            PyError::Os(errno) => Self::os(errno.raw_os_error(), None),
            PyError::InvalidLength {
                returned,
                requested,
            } => Self::new(
                Class::Os,
                None,
                "OSError",
                from_str(&format!(
                    "raw write() returned invalid length {returned} (should have been between 0 and {requested})"
                )),
            ),
            PyError::Encode(error) => Self::new(
                Class::Value,
                None,
                "UnicodeEncodeError",
                from_str(&error.message()),
            ),
            PyError::Interrupt => Self::keyboard_interrupt(),
        }
    }

    /// 呼出しを 1 段遡る(旧スクリプトの関数 `function` の `line` 行目で、呼んだ先から戻らなかった)。
    pub fn at(mut self, function: &'static str, line: u32) -> Self {
        self.frames.push(Frame::script(function, line));
        self
    }

    pub fn push(mut self, frame: Frame) -> Self {
        self.frames.push(frame);
        self
    }

    pub fn extend(mut self, frames: &[Frame]) -> Self {
        self.frames.extend_from_slice(frames);
        self
    }

    /// 別の例外の処理中に起きた例外にする(`__context__`)。
    pub fn during(mut self, original: Exc) -> Self {
        self.chain = Some((Box::new(original), false));
        self
    }

    /// `raise … from cause`。
    pub fn caused_by(mut self, cause: Exc) -> Self {
        self.chain = Some((Box::new(cause), true));
        self
    }

    /// `main` の `except (Stop, OSError, ValueError)` が捕まえるか。
    pub fn caught_by_main(&self) -> bool {
        matches!(self.class, Class::Stop | Class::Os | Class::Value)
    }

    /// `read_binding` の `except (ValueError, UnicodeError, RecursionError)` が捕まえるか。
    pub fn caught_by_binding_reader(&self) -> bool {
        matches!(self.class, Class::Value | Class::Recursion)
    }

    pub fn is_keyboard_interrupt(&self) -> bool {
        self.class == Class::Keyboard
    }

    /// `str(exc)` が `Stop` の理由のときの、その文(`main` が `ERROR` の行に出す)。
    pub fn stop_reason(&self) -> Option<&PyText> {
        (self.class == Class::Stop).then_some(&self.message)
    }
}

const CAUSE: &str = "\nThe above exception was the direct cause of the following exception:\n\n";
const CONTEXT: &str = "\nDuring handling of the above exception, another exception occurred:\n\n";
/// 同じ行が続くとき、先頭から出す段の数(`TB_RECURSIVE_CUTOFF`)。
const REPEAT_CUTOFF: usize = 3;

/// `PyFile_WriteObject`・`PyFile_WriteString`。書く前の `PyObject_Str` が、待っている信号を先に処理する
/// (溜めない書き方では、前の `write` の間に届いた `SIGINT` が、ここで `KeyboardInterrupt` になる)。
pub fn write_object(stream: &mut TextStream, text: &PyText) -> std::result::Result<(), PyError> {
    if take_interrupt() {
        return Err(PyError::Interrupt);
    }
    stream.write(text)
}

fn write(stream: &mut TextStream, text: &str) -> bool {
    write_object(stream, &from_str(text)).is_ok()
}

/// 1 つの例外の呼出履歴と最後の行(`print_exception`)。
/// `ready` が偽なら、直前の区切りの文の書き出しが失敗していて、その例外が立ったまま始まる。旧版の `PyFile_WriteString` は、
/// 例外が立っている間は何も書かずに失敗するので、呼出履歴も型も書かず、最後の改行だけを試す。
fn print_one(stream: &mut TextStream, exc: &Exc, ready: bool) {
    let mut ok = ready;
    if ok && !exc.frames.is_empty() {
        ok = write(stream, "Traceback (most recent call last):\n");
        // 外側から内側の順。同じ行が続けば 3 段までを出し、残りは回数にまとめる(`tb_printinternal`)。
        let frames: Vec<&Frame> = exc.frames.iter().rev().collect();
        let mut last: Option<&Frame> = None;
        let mut count = 0usize;
        for frame in frames {
            if !ok {
                break;
            }
            if last != Some(frame) {
                if count > REPEAT_CUTOFF {
                    ok = repeated(stream, count);
                }
                last = Some(frame);
                count = 0;
            }
            if !ok {
                break;
            }
            count += 1;
            if count <= REPEAT_CUTOFF {
                ok = display(stream, frame);
            }
        }
        if ok && count > REPEAT_CUTOFF {
            ok = repeated(stream, count);
        }
    }
    if ok {
        if let Some(module) = exc.module {
            ok = write(stream, module) && write(stream, ".");
        }
        ok = ok && write(stream, &exc.name);
    }
    if ok {
        if take_interrupt() {
            // `PyObject_Str(value)` が信号で失敗した。
            let _ = write(stream, ": <exception str() failed>");
        } else if exc.message.is_empty() || write(stream, ": ") {
            let _ = write_object(stream, &exc.message);
        }
    }
    // 最後の改行は、途中で失敗してもいつも試す(失敗は表に出さない)。
    let _ = write(stream, "\n");
}

/// `File "…", line N, in f\n` と、ソースの行(`    ` ・本文・`\n`)。ソースの行の失敗は無視する。
fn display(stream: &mut TextStream, frame: &Frame) -> bool {
    let line = format!(
        "  File \"{}\", line {}, in {}\n",
        frame.file(),
        frame.line,
        frame.function
    );
    if !write(stream, &line) {
        return false;
    }
    // ソースの行の表示(`_Py_DisplaySourceLine`)の失敗は捨てる。ソースを読む所で Python の処理(文字の復号の準備)が動くので、
    // `File` の行の間に届いた `SIGINT` はそこで `KeyboardInterrupt` になり、ソースの行ごと捨てられる。
    if !frame.source.is_empty()
        && !take_interrupt()
        && write(stream, "    ")
        && write(stream, frame.source)
    {
        write(stream, "\n");
    }
    // `tb_printinternal` の `PyErr_CheckSignals`。
    !take_interrupt()
}

fn repeated(stream: &mut TextStream, count: usize) -> bool {
    let more = count - REPEAT_CUTOFF;
    write(
        stream,
        &format!(
            "  [Previous line repeated {more} more time{}]\n",
            if more > 1 { "s" } else { "" }
        ),
    )
}

/// `print_exception_recursive`。連鎖は、原因・処理中の例外から先に出す。
fn print_recursive(stream: &mut TextStream, exc: &Exc) {
    let mut ready = true;
    if let Some((inner, direct)) = &exc.chain {
        print_recursive(stream, inner);
        ready = write(stream, if *direct { CAUSE } else { CONTEXT });
    }
    print_one(stream, exc, ready);
}

/// 捕まえなかった例外を、標準エラーへ書く(`PyErr_Print`)。連鎖の全部を書いた後に、1 度だけ flush する(失敗は捨てる)。
pub fn print_exception(stream: &mut TextStream, exc: &Exc) {
    print_recursive(stream, exc);
    let _ = stream.flush();
}

#[cfg(test)]
mod tests;
