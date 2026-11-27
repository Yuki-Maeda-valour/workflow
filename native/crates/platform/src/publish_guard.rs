//! R4N(#546)専用の OS 部品。旧版 publish-guard.py(本家 CPython 3.10.11)と同じ OS の呼び出しを、1 回ずつ行う。
//!
//! - 単位 1: `os.path.isdir`(リンクを辿る `stat`)と、`shutil.get_terminal_size` が調べる標準出力の端末の幅。
//! - 単位 2 で Python と同じ子の起動(R4G の `python_run` の写し)、単位 5 で本文の読み込みを足す。
//! - 書込みは platform の `check_links::write`(libc の `write` を 1 回)を使い、ここには置かない。
//!   検査入口だけが当てる故障の規則は、cli の側の包みが持つ。

/// `os.path.isdir(path)`(genericpath.py:39-45)。リンクを辿る `stat` が失敗すれば、理由を問わず偽。
/// 旧版の引数は NUL を含まないが、含むときも `os.stat` の `ValueError` と同じく偽になる。
pub fn is_dir(path: &[u8]) -> bool {
    use std::os::unix::ffi::OsStrExt;
    rustix::fs::stat(std::ffi::OsStr::from_bytes(path)).is_ok_and(|stat| {
        rustix::fs::FileType::from_raw_mode(stat.st_mode) == rustix::fs::FileType::Directory
    })
}

/// `os.get_terminal_size(1)`(`ioctl(1, TIOCGWINSZ)`)の列の数。端末でない・取れないときは None。
/// 0 はそのまま返す(本家 3.10.11 の `shutil.get_terminal_size` も 0 のまま使う)。
pub fn stdout_terminal_columns() -> Option<u16> {
    rustix::termios::tcgetwinsize(std::io::stdout())
        .ok()
        .map(|size| size.ws_col)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn is_dir_follows_links_and_treats_every_failure_as_false() {
        let base = std::env::temp_dir().join(format!("r4n-isdir-{}", std::process::id()));
        std::fs::create_dir_all(base.join("d")).unwrap();
        std::fs::write(base.join("f"), b"").unwrap();
        std::os::unix::fs::symlink(base.join("d"), base.join("link")).unwrap();
        std::os::unix::fs::symlink(base.join("none"), base.join("dangling")).unwrap();
        let path = |name: &str| {
            use std::os::unix::ffi::OsStrExt;
            base.join(name).as_os_str().as_bytes().to_vec()
        };
        assert!(is_dir(&path("d")));
        assert!(is_dir(&path("link")));
        assert!(!is_dir(&path("f")));
        assert!(!is_dir(&path("dangling")));
        assert!(!is_dir(&path("none")));
        assert!(!is_dir(b""));
        assert!(!is_dir(b"a\0b"));
        std::fs::remove_dir_all(&base).unwrap();
    }
}
