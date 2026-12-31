//! R4M(#605)専用の OS の操作。
use rustix::fs::{Mode, OFlags, open};
use std::io;
use std::os::fd::OwnedFd;

/// 最後の名前のリンクもたどってフォルダを開く(`O_RDONLY|O_DIRECTORY|O_CLOEXEC`)。`O_NOFOLLOW` を付ける部品は、
/// 旧版が解決した後のパスの最後がリンクに替わったときの動きが違うので使えない。
pub fn open_directory(path: &[u8]) -> io::Result<OwnedFd> {
    let flags = OFlags::RDONLY | OFlags::DIRECTORY | OFlags::CLOEXEC;
    open(path, flags, Mode::empty()).map_err(io::Error::from)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::ffi::OsStrExt;

    #[test]
    fn a_link_to_a_directory_is_followed_and_a_file_is_refused() {
        let base = std::env::temp_dir().join(format!("r4m-open-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        std::fs::write(base.join("file"), b"").unwrap();
        std::os::unix::fs::symlink(".", base.join("link")).unwrap();
        let try_open = |name: &str| open_directory(base.join(name).as_os_str().as_bytes());
        let (link, file, missing) = (try_open("link"), try_open("file"), try_open("none"));
        std::fs::remove_dir_all(&base).unwrap();
        assert!(link.is_ok());
        assert_eq!(file.unwrap_err().raw_os_error(), Some(20));
        assert_eq!(missing.unwrap_err().raw_os_error(), Some(2));
    }
}
