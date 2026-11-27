//! 旧版の `read_text`(:277-282)と、旧 `task-digest.py` の `read_path`(:92-105)。
//!
//! - リンクを辿って `stat` し、通常ファイルでなければ `DigestError`(`read_text` が「入力が通常ファイルでない」の
//!   `IssueError` にする)。`O_RDONLY|O_NONBLOCK` で開き、同じ fd で通常ファイルかを確かめてから全部読む。
//!   R4A の `platform::task_digest::RegularPath` と同じ手順。
//! - 読んだバイト列を UTF-8 で厳密に復号する(失敗は `UnicodeDecodeError`)。
//! - パスが `[]`(`--選択肢=--` の値)なら、`os.stat([])` の `TypeError`(捕まえない)。
use super::args::Value;
use super::errors::{PyError, os_exception, utf8_decode_error};
use super::traceback::{Exception, Frame, Raised, frames as f};
use super::values::{PyStr, from_str};
use dev_workflow_platform::task_digest::{ReadError, RegularPath};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

const NOT_REGULAR: &str = "入力パスが通常ファイルでない";
const EINTR: i32 = 4;

/// `read_text(path)`。`outer` は `read_text` を呼んだ段まで(`<module>` から)。
pub fn read_text(path: &Value, outer: &[Frame]) -> Result<PyStr, PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let raw = match path {
        Value::Text(raw) => raw.as_slice(),
        _ => {
            return Err(PyError::uncaught(Raised::single(
                with(&[f::READ_TEXT_READ, f::READ_PATH_STAT]),
                Exception::new(
                    "TypeError",
                    "stat: path should be string, bytes, os.PathLike or integer, not list",
                ),
            )));
        }
    };
    let not_regular = |site: Frame| {
        PyError::issue_from(
            Raised::single(
                vec![f::READ_TEXT_READ, site],
                Exception::new("issue_task_reader.DigestError", NOT_REGULAR),
            ),
            with(&[f::READ_TEXT_RAISE]),
            "入力が通常ファイルでない",
        )
    };
    let os_error = |site: Frame, error: &std::io::Error, filename: bool| {
        let errno = error.raw_os_error().unwrap_or(0);
        PyError {
            chain: Raised::single(
                with(&[f::READ_TEXT_READ, site]),
                os_exception(errno, filename.then_some(raw)),
            ),
            catch: super::errors::Catch::Os,
        }
    };
    let file = match RegularPath::inspect(Path::new(OsStr::from_bytes(raw))) {
        Ok(checked) => checked,
        Err(ReadError::NotRegular) => return Err(not_regular(f::READ_PATH_NOT_REGULAR)),
        Err(ReadError::Io { error, filename }) => {
            return Err(os_error(f::READ_PATH_STAT, &error, filename));
        }
    };
    let mut file = match file.open() {
        Ok(file) => file,
        Err(ReadError::NotRegular) => return Err(not_regular(f::READ_PATH_NOT_REGULAR_FD)),
        Err(ReadError::Io { error, filename }) => {
            let site = if filename {
                f::READ_PATH_OPEN
            } else {
                f::READ_PATH_FSTAT
            };
            return Err(os_error(site, &error, filename));
        }
    };
    let mut data = Vec::new();
    let mut buffer = vec![0u8; 65536];
    loop {
        match file.read_chunk(&mut buffer) {
            Ok(0) => break,
            Ok(count) => data.extend_from_slice(&buffer[..count]),
            Err(error) if error.raw_os_error() == Some(EINTR) => {}
            Err(error) => return Err(os_error(f::READ_PATH_READ, &error, false)),
        }
    }
    match std::str::from_utf8(&data) {
        Ok(text) => Ok(from_str(text)),
        Err(_) => Err(PyError::unicode(
            with(&[f::READ_TEXT_READ]),
            utf8_decode_error(&data).expect("復号に失敗した"),
        )),
    }
}
