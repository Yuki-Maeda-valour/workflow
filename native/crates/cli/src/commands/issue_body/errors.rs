//! 旧版の処理の中で起きる例外(本処理の `run` が投げ、`main` の `except` が捕まえるか、捕まえずに呼出履歴になる)。
//!
//! - [`PyError`] は、連鎖([`Raised`])と、`main` の `except (IssueError, OSError, UnicodeError)` のどれに当たるか
//!   ([`Catch`])を持つ。
//! - 連鎖の最後の段(投げた例外)の段は `<module>` から並べる。`main` が捕まえたときの表示(「停止:」の書込みが
//!   失敗したとき)は、捕まえた `main` の段から始める([`PyError::caught_chain`])。前の段(`raise … from` の
//!   `__cause__`)の段は、捕まえた段から並べる。
//! - 旧版の `IssueError` の表示の名前は `__main__.IssueError`(本家 3.10.11 の `print_exception` は、`builtins` の
//!   ほかはモジュール名を付ける。旧版を `python3 issue-body.py` で起動すると `__main__` になる)。
use super::traceback::{Exception, Frame, Raised, frames};

/// `main` の `except (IssueError, OSError, UnicodeError)` のどれに当たるか。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Catch {
    /// `IssueError`(値は `str(exc)`)。
    Issue(String),
    /// `ExecutionError`(`IssueError` の下位の型。`main` は、`exc.value` から本文を除いた辞書の
    /// `json.dumps(…, ensure_ascii=False)` を標準出力へ出してから「停止:」を出す。値はその JSON の字)。
    Execution { message: String, printed: String },
    /// `OSError` とその下位の型。
    Os,
    /// `UnicodeError`(`UnicodeDecodeError`・`UnicodeEncodeError`)。
    Unicode,
    /// `ValueError`(`main` は捕まえない。`run_create` の `except`(:443)は捕まえる)。
    Value,
    /// 捕まえない(`TypeError`・`RecursionError`・`KeyboardInterrupt` など)。
    Uncaught,
}

/// 旧版の処理が投げた例外。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PyError {
    pub chain: Raised,
    pub catch: Catch,
}

pub const ISSUE_ERROR: &str = "__main__.IssueError";
pub const EXECUTION_ERROR: &str = "__main__.ExecutionError";

impl PyError {
    /// `raise IssueError(message)`(`frames` は `<module>` から投げた段まで)。
    pub fn issue(frames: Vec<Frame>, message: &str) -> Self {
        Self {
            chain: Raised::single(frames, Exception::new(ISSUE_ERROR, message)),
            catch: Catch::Issue(message.to_owned()),
        }
    }

    /// `raise IssueError(message) from <cause>`。`cause` は捕まえた段から並べた連鎖。
    pub fn issue_from(cause: Raised, frames: Vec<Frame>, message: &str) -> Self {
        Self {
            chain: cause.caused(frames, Exception::new(ISSUE_ERROR, message)),
            catch: Catch::Issue(message.to_owned()),
        }
    }

    /// `raise ExecutionError(str(exc), value) from exc`(:416)。`cause` は捕まえた段から並べた連鎖、
    /// `printed` は `main` が標準出力へ出す JSON の字。
    pub fn execution(cause: Raised, frames: Vec<Frame>, message: &str, printed: String) -> Self {
        Self {
            chain: cause.caused(frames, Exception::new(EXECUTION_ERROR, message)),
            catch: Catch::Execution {
                message: message.to_owned(),
                printed,
            },
        }
    }

    /// `OSError(errno, strerror[, filename])`(種類は errno から選ぶ)。
    pub fn os(frames: Vec<Frame>, errno: i32, filename: Option<&[u8]>) -> Self {
        Self {
            chain: Raised::single(frames, os_exception(errno, filename)),
            catch: Catch::Os,
        }
    }

    /// `UnicodeDecodeError`・`UnicodeEncodeError`。
    pub fn unicode(frames: Vec<Frame>, exception: Exception) -> Self {
        Self {
            chain: Raised::single(frames, exception),
            catch: Catch::Unicode,
        }
    }

    /// `main` が捕まえない例外(最後の例外が `ValueError` なら [`Catch::Value`])。
    pub fn uncaught(chain: Raised) -> Self {
        let value = chain
            .0
            .last()
            .is_some_and(|traceback| traceback.exception.type_name == "ValueError");
        Self {
            chain,
            catch: if value { Catch::Value } else { Catch::Uncaught },
        }
    }

    /// `main` が捕まえたときの連鎖(最後の段から `<module>` の段を除く)。
    pub fn caught_chain(&self) -> Raised {
        let mut chain = self.chain.clone();
        if let Some(last) = chain.0.last_mut()
            && last.frames.first() == Some(&frames::MODULE)
        {
            last.frames.remove(0);
        }
        chain
    }
}

/// 連鎖の最後の段の段を、捕まえた段 `frame` から並べる(`frame` より前の段を除く)。
pub fn caught_at(mut chain: Raised, frame: &Frame) -> Raised {
    if let Some(last) = chain.0.last_mut()
        && let Some(at) = last.frames.iter().position(|item| item == frame)
    {
        last.frames.drain(..at);
    }
    chain
}

/// OSError の例外の行(ファイル名は repr して本文に入れる)。
pub fn os_exception(errno: i32, filename: Option<&[u8]>) -> Exception {
    Exception {
        type_name: super::oserror::exception_type(errno),
        value: super::oserror::os_error_text(errno, &super::strerror(errno), filename),
    }
}

/// `bytes.decode("utf-8")` の `UnicodeDecodeError`。失敗の位置と理由は Python の UTF-8 の復号と同じ
/// (Rust の `Utf8Error` の `valid_up_to`・`error_len` は、同じ「正しい列の最長の前の部分」の規則)。
pub fn utf8_decode_error(bytes: &[u8]) -> Option<Exception> {
    let error = std::str::from_utf8(bytes).err()?;
    let start = error.valid_up_to();
    let (length, reason) = match error.error_len() {
        None => (bytes.len() - start, "unexpected end of data"),
        Some(length) => {
            let first = bytes[start];
            let invalid_start = (0x80..=0xc1).contains(&first) || first >= 0xf5;
            let reason = if invalid_start {
                "invalid start byte"
            } else {
                "invalid continuation byte"
            };
            (length, reason)
        }
    };
    let value = if length == 1 {
        format!(
            "'utf-8' codec can't decode byte 0x{:02x} in position {start}: {reason}",
            bytes[start]
        )
    } else {
        format!(
            "'utf-8' codec can't decode bytes in position {start}-{}: {reason}",
            start + length - 1
        )
    };
    Some(Exception::new("UnicodeDecodeError", value))
}

/// `str.encode("utf-8")` の `UnicodeEncodeError`(`start..end` は続く孤立 surrogate の範囲)。
pub fn utf8_encode_error(text: &[u32], start: usize, end: usize) -> Exception {
    let value = if end == start + 1 {
        let code = text[start];
        let shown = if code < 0x100 {
            format!("\\x{code:02x}")
        } else if code <= 0xffff {
            format!("\\u{code:04x}")
        } else {
            format!("\\U{code:08x}")
        };
        format!(
            "'utf-8' codec can't encode character '{shown}' in position {start}: surrogates not allowed"
        )
    } else {
        format!(
            "'utf-8' codec can't encode characters in position {start}-{}: surrogates not allowed",
            end - 1
        )
    };
    Exception::new("UnicodeEncodeError", value)
}
