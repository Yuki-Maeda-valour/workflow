//! 旧版の `read_body(directory, path)`(publish-guard.py:174-216)。
//!
//! 送った後に読む PR の本文を、`--dir` から symlink を辿らずに 1 段ずつ開いて読む。OS の呼び出しは platform の
//! `publish_guard`(1 回ずつ)にあり、本文の `read` と `fstat` は検査入口の故障の規則の包み(`fault`)を通す。
//! - 開く所の `OSError` は `PR 本文を読めない`。開いた後の `os.fstat`・`os.read` の `OSError` は、旧版も捕まえない(呼出履歴)。
//! - 返すのは読んだバイト列。旧版は厳密な UTF-8 で読んだ文字列を、`gh` の標準入力へ同じ UTF-8 で書くので、同じバイト列になる。
use super::child::Stop;
use super::fault;
use super::traceback::{BodyCall, Exception, Raised, Site};
use dev_workflow_platform::check_links as signals;
use dev_workflow_platform::publish_guard::{self as os, Errno};
use std::os::fd::OwnedFd;

/// 旧版の `BODY_LIMIT`(1 MiB)。
const BODY_LIMIT: usize = 1024 * 1024;
/// 1 回の `os.read` の大きさ。
const PIECE: usize = 65536;

const NOT_A_REVIEW_FILE: &str = "PR 本文は worktree の .claude/reviews/ 下の通常ファイルでない";
const UNREADABLE: &str = "PR 本文を読めない";
const NOT_REGULAR: &str = "PR 本文が通常ファイルでない";
const TOO_LARGE: &str = "PR 本文が上限を超える";
const NOT_UTF8: &str = "PR 本文が UTF-8 でない";

/// `path.split("/")` の部分。形が違えば None(:176-179)。
fn parts(path: &[u8]) -> Option<Vec<&[u8]>> {
    // `os.path.isabs(path)` の形は、最初の部分が空になるので、下の比べ方で同じ文になる。
    let parts: Vec<&[u8]> = path.split(|&byte| byte == b'/').collect();
    let good = parts.len() >= 3
        && parts[0] == b".claude"
        && parts[1] == b"reviews"
        && !parts
            .iter()
            .any(|part| part.is_empty() || *part == b"." || *part == b"..");
    good.then_some(parts)
}

fn interrupted() -> Stop {
    Stop::Raised(Raised::single(
        Site::Body(BodyCall::Interrupt),
        Exception::keyboard_interrupt(),
    ))
}

/// Python の `os.open`・`os.read` の EINTR の扱い(印があれば `KeyboardInterrupt`、無ければ呼び直す)。
fn retry<T>(mut call: impl FnMut() -> Result<T, Errno>) -> Result<Result<T, Errno>, Stop> {
    loop {
        let result = call();
        if signals::take_interrupt() {
            return Err(interrupted());
        }
        match result {
            Err(Errno::INTR) => {}
            result => return Ok(result),
        }
    }
}

/// 本文のファイルを開く(:180-193)。
fn open(directory: &[u8], parts: &[&[u8]]) -> Result<OwnedFd, Stop> {
    let unreadable = |_| Stop::Failed(UNREADABLE);
    let (leaf, folders) = parts.split_last().expect("部分は 3 つ以上");
    let mut fd = retry(|| os::open_body_root(directory))?.map_err(unreadable)?;
    for part in folders {
        fd = retry(|| os::open_body_directory(&fd, part))?.map_err(unreadable)?;
    }
    retry(|| os::open_body_file(&fd, leaf))?.map_err(unreadable)
}

/// 開いた後の `os.fstat`・`os.read` の `OSError`(捕まえない例外)。
fn os_error(call: BodyCall) -> impl Fn(Errno) -> Stop {
    move |errno| {
        let errno = errno.raw_os_error();
        Stop::Raised(Raised::single(
            Site::Body(call),
            Exception::os(errno, &super::strerror(errno), None),
        ))
    }
}

/// 旧版の `read_body`。`directory` は `--dir`、`path` は `--body-file` のバイト列。
pub fn read_body(directory: &[u8], path: &[u8]) -> Result<Vec<u8>, Stop> {
    let Some(parts) = parts(path) else {
        return Err(Stop::Failed(NOT_A_REVIEW_FILE));
    };
    let leaf = open(directory, &parts)?;
    let found = fault::fstat_body(&leaf).map_err(os_error(BodyCall::FirstFstat))?;
    if !found.regular || found.size > BODY_LIMIT as i128 {
        return Err(Stop::Failed(NOT_REGULAR));
    }
    let mut raw = Vec::new();
    let mut remaining = BODY_LIMIT + 1;
    let mut buffer = vec![0_u8; PIECE];
    while remaining > 0 {
        let size = PIECE.min(remaining);
        let count = retry(|| fault::read_body(&leaf, &mut buffer[..size]))?
            .map_err(os_error(BodyCall::Read))?;
        if count == 0 {
            break;
        }
        raw.extend_from_slice(&buffer[..count]);
        remaining -= count;
    }
    let after = fault::fstat_body(&leaf).map_err(os_error(BodyCall::LastFstat))?;
    if raw.len() > BODY_LIMIT
        || after.size != found.size
        || after.mtime_ns != found.mtime_ns
        || after.ctime_ns != found.ctime_ns
    {
        return Err(Stop::Failed(TOO_LARGE));
    }
    if std::str::from_utf8(&raw).is_err() {
        return Err(Stop::Failed(NOT_UTF8));
    }
    Ok(raw)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::ffi::OsStrExt;
    use std::path::PathBuf;

    /// 作業ツリーの形の一時フォルダ(成功でも失敗でも消す)。
    struct Folder(PathBuf);

    impl Folder {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4n-read-body-{name}-{}", std::process::id()));
            std::fs::create_dir_all(path.join(".claude/reviews")).unwrap();
            Self(path)
        }

        fn write(&self, name: &str, data: &[u8]) {
            std::fs::write(self.0.join(".claude/reviews").join(name), data).unwrap();
        }

        fn read(&self, name: &str) -> Result<Vec<u8>, &'static str> {
            let path = format!(".claude/reviews/{name}");
            read_body(self.0.as_os_str().as_bytes(), path.as_bytes()).map_err(|stop| match stop {
                Stop::Failed(message) => message,
                other => panic!("{other:?}"),
            })
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn path_forms_follow_the_legacy() {
        for good in [
            ".claude/reviews/b.md",
            ".claude/reviews/a/b",
            ".claude/reviews/...",
        ] {
            assert!(parts(good.as_bytes()).is_some(), "{good:?}");
        }
        for bad in [
            "",
            "b.md",
            ".claude/reviews",
            ".claude/reviews/",
            ".claude/reviews/../x",
            ".claude/reviews/./x",
            ".claude/reviews//x",
            ".claude/reviews/x/",
            "/.claude/reviews/x",
            "./.claude/reviews/x",
            ".claude/review/x",
            "claude/reviews/x",
        ] {
            assert!(parts(bad.as_bytes()).is_none(), "{bad:?}");
        }
    }

    #[test]
    fn contents_and_sizes_follow_the_legacy() {
        let folder = Folder::new("contents");
        for data in [
            b"".as_slice(),
            "\u{feff}本文\r\n".as_bytes(),
            &[b'x'; PIECE],
            &vec![b'x'; BODY_LIMIT],
        ] {
            folder.write("b", data);
            assert_eq!(folder.read("b").unwrap(), data);
        }
        folder.write("b", &vec![b'x'; BODY_LIMIT + 1]);
        assert_eq!(folder.read("b"), Err(NOT_REGULAR));
        folder.write("b", b"\xed\xa0\x80");
        assert_eq!(folder.read("b"), Err(NOT_UTF8));
        assert_eq!(folder.read("missing"), Err(UNREADABLE));
        std::fs::create_dir(folder.0.join(".claude/reviews/folder")).unwrap();
        assert_eq!(folder.read("folder"), Err(NOT_REGULAR));
        std::os::unix::fs::symlink("b", folder.0.join(".claude/reviews/link")).unwrap();
        assert_eq!(folder.read("link"), Err(UNREADABLE));
        std::os::unix::fs::symlink("folder", folder.0.join(".claude/reviews/way")).unwrap();
        assert_eq!(folder.read("way/x"), Err(UNREADABLE));
    }
}
