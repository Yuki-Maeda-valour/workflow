//! R4P(loop-permission の移植)専用の OS の部品。安全な関数だけを公開する。
//!
//! - `open_append_at`: 判定の記録のファイルを、親のフォルダから開く。ほかの操作(ルートと親を開く・`fstat`・`write`・信号)は
//!   `environment_guard` の部品を使う。
use rustix::fd::{BorrowedFd, OwnedFd};
use rustix::fs::{self, Mode, OFlags};
use std::io;

/// `os.open(name, O_WRONLY|O_APPEND|O_CREAT|O_NONBLOCK|O_NOFOLLOW, 0o600, dir_fd=dir)`(`EINTR` の再試行は呼び出し側が決める)。
pub fn open_append_at(dir: BorrowedFd<'_>, name: &[u8]) -> io::Result<OwnedFd> {
    fs::openat(
        dir,
        name,
        OFlags::WRONLY
            | OFlags::APPEND
            | OFlags::CREATE
            | OFlags::NONBLOCK
            | OFlags::NOFOLLOW
            | OFlags::CLOEXEC,
        Mode::RUSR | Mode::WUSR,
    )
    .map_err(|error| io::Error::from_raw_os_error(error.raw_os_error()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::os::fd::AsFd;
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn the_record_file_is_created_privately_and_links_are_refused() {
        let folder = std::env::temp_dir().join(format!("r4p-platform-{}", std::process::id()));
        std::fs::create_dir(&folder).unwrap();
        let dir = std::fs::File::open(&folder).unwrap();
        for text in [b"1\n", b"2\n"] {
            let fd = open_append_at(dir.as_fd(), b"log").unwrap();
            std::fs::File::from(fd).write_all(text).unwrap();
        }
        assert_eq!(std::fs::read(folder.join("log")).unwrap(), b"1\n2\n");
        let mode = std::fs::metadata(folder.join("log")).unwrap().permissions();
        assert_eq!(mode.mode() & 0o177, 0);
        std::os::unix::fs::symlink("log", folder.join("link")).unwrap();
        let code = |name: &[u8]| {
            open_append_at(dir.as_fd(), name)
                .unwrap_err()
                .raw_os_error()
        };
        assert_eq!(code(b"link"), Some(libc::ELOOP));
        assert_eq!(code(b""), Some(libc::ENOENT));
        std::fs::create_dir(folder.join("d")).unwrap();
        assert_eq!(code(b"d"), Some(libc::EISDIR));
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
