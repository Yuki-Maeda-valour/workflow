//! 旧版の `read_text`(:277-282)と、旧 `task-digest.py` の `read_path`(:92-105)。
//!
//! - リンクを辿って `stat` し、通常ファイルでなければ `DigestError`(`read_text` が「入力が通常ファイルでない」の
//!   `IssueError` にする)。`O_RDONLY|O_NONBLOCK` で開き、同じ fd で通常ファイルかを確かめてから全部読む。
//!   R4A の `platform::task_digest::RegularPath` と同じ手順。
//! - 読んだバイト列を UTF-8 で厳密に復号する(失敗は `UnicodeDecodeError`)。
//! - パスが `[]`(`--選択肢=--` の値)なら、`os.stat([])` の `TypeError`(捕まえない)。
//!
//! 単位 4 で足したもの(設計の「維持する動作」6):
//! - [`path_is_dir`]: `pathlib` の `Path.is_dir()`(`ENOENT`・`ENOTDIR`・`EBADF`・`ELOOP` だけを偽にし、ほかは投げる)。
//! - [`output_available`]: 旧版の `output_available`(:352-354)。`os.path.lexists` と、字面の親の `is_dir()`。
//! - [`absolute`]: `Path(…).absolute()`(相対パスのときだけ `os.getcwd()` を呼ぶ)。
//! - [`save`]: 旧版の `save`(:357-360)。`O_WRONLY|O_CREAT|O_EXCL`・mode `0o600` で開き、`BufferedWriter`
//!   (大きさはそのファイルの `st_blksize`)と同じ区切りで libc の `write` へ書き、閉じる。失敗しても消さない。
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
            // 届かない: すぐ上の from_utf8 が失敗したので、復号の誤りの位置がある。
            utf8_decode_error(&data).expect("復号に失敗した"),
        )),
    }
}

/// `Path(path).is_dir()`。`path` は `str(Path(…))` の字面。`outer` は `is_dir()` を呼んだ段まで。
pub fn path_is_dir(path: &[u8], outer: &[Frame]) -> Result<bool, PyError> {
    // pathlib の _IGNORED_ERROS: ENOENT・ENOTDIR・EBADF・ELOOP(ELOOP だけ Linux と Mac で番号が違う)。
    const ELOOP: i32 = if cfg!(target_os = "linux") { 40 } else { 62 };
    const IGNORED: [i32; 4] = [2, 20, 9, ELOOP];
    match std::fs::metadata(OsStr::from_bytes(path)) {
        Ok(metadata) => Ok(metadata.is_dir()),
        Err(error) => {
            let errno = error.raw_os_error().unwrap_or(0);
            if IGNORED.contains(&errno) {
                return Ok(false);
            }
            Err(PyError::os(
                [outer, &[f::PATH_IS_DIR, f::PATH_STAT]].concat(),
                errno,
                Some(path),
            ))
        }
    }
}

/// `output_available(path)`(:352-354)。`outer` は `output_available` を呼んだ段まで。通れば、パスの字
/// (`[]` は TypeError で止まるので、通るのは文字列だけ)。
pub fn output_available<'a>(path: &'a Value, outer: &[Frame]) -> Result<&'a [u8], PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let raw = match path {
        Value::Text(raw) => raw.as_slice(),
        // `--選択肢=--` の値 `[]`: `os.path.lexists([])` の `os.lstat` の TypeError(捕まえない)。
        _ => {
            return Err(PyError::uncaught(Raised::single(
                with(&[f::OUTPUT_AVAILABLE, f::LEXISTS]),
                Exception::new(
                    "TypeError",
                    "lstat: path should be string, bytes or os.PathLike, not list",
                ),
            )));
        }
    };
    let exists = dev_workflow_platform::adopt_candidate::lexists(raw);
    if exists
        || !path_is_dir(
            &super::path::PurePath::new(raw).parent().to_bytes(),
            &with(&[f::OUTPUT_AVAILABLE]),
        )?
    {
        return Err(PyError::issue(
            with(&[f::OUTPUT_AVAILABLE_RAISE]),
            "出力先が既にあるか、親ディレクトリがない。新しい出力先を指定してください",
        ));
    }
    Ok(raw)
}

/// `Path(raw).absolute()`。相対パスのときだけ `os.getcwd()` を呼ぶ(失敗は `OSError`)。`outer` は呼んだ段まで。
pub fn absolute(raw: &[u8], outer: &[Frame]) -> Result<super::path::PurePath, PyError> {
    let path = super::path::PurePath::new(raw);
    if raw.starts_with(b"/") {
        return Ok(path);
    }
    match dev_workflow_platform::check_links::getcwd() {
        Ok(cwd) => Ok(super::path::PurePath::new(&cwd).join(raw)),
        Err(errno) => Err(PyError::os(
            [outer, &[f::PATH_ABSOLUTE]].concat(),
            errno,
            None,
        )),
    }
}

/// `save(path, raw)`(:357-360)。`outer` は `save` を呼んだ段まで。
pub fn save(path: &[u8], data: &[u8], outer: &[Frame]) -> Result<(), PyError> {
    use std::io::Write;
    use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
    let with = |more: &[Frame]| [outer, more].concat();
    // os.open(path, O_WRONLY | O_CREAT | O_EXCL, 0o600)(旧 Python は O_CLOEXEC を足す)。
    let mut file = match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(OsStr::from_bytes(path))
    {
        Ok(file) => file,
        Err(error) => {
            return Err(PyError::os(
                with(&[f::SAVE_OPEN]),
                error.raw_os_error().unwrap_or(0),
                Some(path),
            ));
        }
    };
    // os.fdopen(fd, "wb"): BufferedWriter の大きさは st_blksize(1 以下なら 8192)。
    let size = file
        .metadata()
        .ok()
        .map(|meta| meta.blksize())
        .filter(|&size| size > 1)
        .and_then(|size| usize::try_from(size).ok())
        .unwrap_or(8192);
    let failed = |site: Frame, errno: i32| PyError::os(with(&[site]), errno, None);
    let interrupted = |site: Frame| {
        PyError::uncaught(Raised::single(
            with(&[site]),
            Exception::keyboard_interrupt(),
        ))
    };
    // FileIO.write の 1 回(_Py_write は EINTR を繰り返し、そのたびに信号を確かめる)。
    let mut raw_write = |data: &[u8], site: Frame| loop {
        match file.write(data) {
            Ok(count) => return Ok(count),
            Err(error) if error.raw_os_error() == Some(EINTR) => {
                if dev_workflow_platform::check_links::take_interrupt() {
                    return Err(interrupted(site));
                }
            }
            Err(error) => return Err(failed(site, error.raw_os_error().unwrap_or(0))),
        }
    };
    // stream.write(raw): 溜めに入る長さなら溜め、入らなければ溜めより長い間は直接書いて、残りを溜める。
    let mut written = 0;
    if data.len() > size {
        while data.len() - written > size {
            written += raw_write(&data[written..], f::SAVE_WRITE)?;
            if dev_workflow_platform::check_links::take_interrupt() {
                return Err(interrupted(f::SAVE_WRITE));
            }
        }
    }
    // with の終わりの close(): 溜めを書き出してから閉じる(失敗は with の行の OSError)。
    while written < data.len() {
        written += raw_write(&data[written..], f::SAVE_WITH)?;
        if dev_workflow_platform::check_links::take_interrupt() {
            return Err(interrupted(f::SAVE_WITH));
        }
    }
    Ok(())
}
