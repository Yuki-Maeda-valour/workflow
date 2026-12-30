//! R4X-5専用。出力の正規化で作るファイルの開き方と、`jq` へ 7・8・9 番の fd を渡す起動を、安全な関数として置く。
//!
//! - 開き方(`open_to_write`・`open_to_read`): 握ったフォルダからの名前だけで開く。リンクをたどらず、待たない。開いた物が
//!   普通のファイルで、名前が 1 つのときだけ、中身を空にして書かせる。開くと同時に空にする指定は使わない。
//! - 7・8・9 番: 旧版は、ログと元の標準エラー・標準出力をこの番号に置いたまま `jq` を起動する。Rust の本体は、起動の間だけ
//!   同じ番号に同じ物を置く(`with_saved`)。本体の fd がこの番号に来ないように、始めに席を取る(`reserve_saved`)。
use crate::implement_agent::{Cwd, EntryKind};
use rustix::fs::{AtFlags, FileType, Mode, OFlags};
use std::io;
use std::os::fd::{AsFd, AsRawFd, BorrowedFd, FromRawFd, OwnedFd, RawFd};

/// 旧版が、ログ・元の標準エラー・元の標準出力に使う番号。
const SAVED: [RawFd; 3] = [7, 8, 9];

// ---- 正規化で作るファイル ----

/// 調べた物。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Seen {
    pub kind: EntryKind,
    /// 名前の数(リンクの数)。
    pub links: u64,
    pub size: u64,
    /// (デバイス番号, i ノード番号)。
    pub id: (u64, u64),
}

impl Seen {
    /// 普通のファイルで、名前が 1 つだけか。
    pub fn is_plain(&self) -> bool {
        self.kind == EntryKind::File && self.links == 1
    }
}

// 欄の型は OS ごとに違う。
#[allow(clippy::unnecessary_cast)]
fn seen(stat: &rustix::fs::Stat) -> Seen {
    Seen {
        kind: match FileType::from_raw_mode(stat.st_mode as rustix::fs::RawMode) {
            FileType::RegularFile => EntryKind::File,
            FileType::Directory => EntryKind::Directory,
            FileType::Symlink => EntryKind::Symlink,
            _ => EntryKind::Other,
        },
        links: stat.st_nlink as u64,
        size: u64::try_from(stat.st_size).unwrap_or(0),
        id: (stat.st_dev as u64, stat.st_ino as u64),
    }
}

fn number(error: &io::Error) -> i32 {
    error.raw_os_error().unwrap_or(libc::EIO)
}

/// リンクをたどらずに調べる。
pub fn look(folder: &Cwd, name: &[u8]) -> io::Result<Seen> {
    let (base, path) = folder.at(name)?;
    let base = base.unwrap_or(rustix::fs::CWD);
    Ok(seen(&rustix::fs::statat(
        base,
        &*path,
        AtFlags::SYMLINK_NOFOLLOW,
    )?))
}

/// 握ったフォルダ自身の (デバイス番号, i ノード番号)。フォルダの権限に依らない。
#[allow(clippy::unnecessary_cast)]
pub fn identity(folder: &Cwd) -> io::Result<(u64, u64)> {
    let (base, _) = folder.at(b".")?;
    let stat = match base {
        Some(base) => rustix::fs::fstat(base)?,
        None => rustix::fs::stat(".")?,
    };
    Ok((stat.st_dev as u64, stat.st_ino as u64))
}

/// 開いた結果。
#[derive(Debug)]
pub enum Opened {
    /// 普通のファイル(名前は 1 つ)。
    Plain(OwnedFd, Seen),
    /// 普通のファイルでないか、名前が 2 つ以上。何も書いていない。
    Strange,
    /// 開けない番号と、そこに在る普通のファイル(在れば)。
    Failed(i32, Option<Seen>),
}

/// 開けた物か、開けなかった名前の物を、種類とリンクの数で分ける。失敗の番号では分けない(OS で違うため)。
fn sorted(folder: &Cwd, name: &[u8], opened: rustix::io::Result<OwnedFd>) -> Opened {
    let checked = opened.and_then(|fd| {
        let stat = rustix::fs::fstat(&fd)?;
        // 待たない指定は、開く間だけ使う。
        let flags = rustix::fs::fcntl_getfl(&fd)?;
        rustix::fs::fcntl_setfl(&fd, flags.difference(OFlags::NONBLOCK))?;
        Ok((fd, seen(&stat)))
    });
    match checked {
        Ok((fd, seen)) if seen.is_plain() => Opened::Plain(fd, seen),
        Ok(_) => Opened::Strange,
        Err(error) => match look(folder, name) {
            Ok(seen) if !seen.is_plain() => Opened::Strange,
            found => Opened::Failed(error.raw_os_error(), found.ok()),
        },
    }
}

fn open(folder: &Cwd, name: &[u8], flags: OFlags) -> rustix::io::Result<OwnedFd> {
    let (base, path) = folder
        .at(name)
        .map_err(|error| rustix::io::Errno::from_raw_os_error(number(&error)))?;
    let flags = flags | OFlags::CLOEXEC | OFlags::NOFOLLOW | OFlags::NONBLOCK;
    let mode = Mode::from_raw_mode(0o666);
    rustix::fs::openat(base.unwrap_or(rustix::fs::CWD), &*path, flags, mode)
}

/// 書くために開く。無ければ作る。`append` でなければ、確かめた後に中身を空にする。
pub fn open_to_write(folder: &Cwd, name: &[u8], append: bool) -> Opened {
    let mut flags = OFlags::WRONLY | OFlags::CREATE;
    if append {
        flags |= OFlags::APPEND;
    }
    let opened = sorted(folder, name, open(folder, name, flags));
    if let Opened::Plain(fd, seen) = &opened
        && !append
        && let Err(error) = rustix::fs::ftruncate(fd, 0)
    {
        return Opened::Failed(error.raw_os_error(), Some(*seen));
    }
    opened
}

/// 読むために開く。
pub fn open_to_read(folder: &Cwd, name: &[u8]) -> Opened {
    sorted(folder, name, open(folder, name, OFlags::RDONLY))
}

// ---- 7・8・9 番 ----

/// 10 番以上への、exec で閉じる複製。
pub fn raise(fd: BorrowedFd<'_>) -> io::Result<OwnedFd> {
    // SAFETY: 有効な fd を渡し、返った新しい fd を所有する。
    unsafe {
        let copy = libc::fcntl(fd.as_raw_fd(), libc::F_DUPFD_CLOEXEC, 10);
        if copy < 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(OwnedFd::from_raw_fd(copy))
    }
}

/// fd の印(`F_GETFD`)。開いていなければ `None`。
fn fd_flags(fd: RawFd) -> Option<libc::c_int> {
    // SAFETY: 整数だけを渡す。開いていなければ失敗が返る。
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFD) };
    (flags >= 0).then_some(flags)
}

fn place(from: RawFd, target: RawFd, flags: libc::c_int) -> io::Result<()> {
    // SAFETY: `from` は開いている fd。`target` は、`reserve_saved` が席を取ったか、起動時から開いている 7〜9 番で、Rust の
    // 値はこの番号を所有していない。
    unsafe {
        if libc::dup2(from, target) < 0 || libc::fcntl(target, libc::F_SETFD, flags) < 0 {
            return Err(io::Error::last_os_error());
        }
    }
    Ok(())
}

/// 空いている 7・8・9 番に、exec で閉じる `/dev/null` を置く。本体が後で開く fd は、この番号に来ない。
pub fn reserve_saved() -> io::Result<()> {
    if SAVED.iter().all(|target| fd_flags(*target).is_some()) {
        return Ok(());
    }
    let null = rustix::fs::open("/dev/null", OFlags::RDONLY | OFlags::CLOEXEC, Mode::empty())?;
    let null = raise(null.as_fd())?;
    for target in SAVED {
        if fd_flags(target).is_none() {
            place(null.as_raw_fd(), target, libc::FD_CLOEXEC)?;
        }
    }
    Ok(())
}

/// 元の 7・8・9 番(抜けるときに戻す)。
struct Restore([Option<(OwnedFd, libc::c_int)>; 3]);

impl Drop for Restore {
    fn drop(&mut self) {
        for (target, before) in SAVED.iter().zip(&self.0) {
            if let Some((fd, flags)) = before {
                // 戻せない理由は無い(どちらの番号も開いている)。
                let _ = place(fd.as_raw_fd(), *target, *flags);
            }
        }
    }
}

/// `work` の間だけ、7・8・9 番に `fds` を置く(exec で閉じない)。`work` は、子の起動だけをする。`fds` と、`work` が使う fd は、
/// 7〜9 番であってはならない(`reserve_saved` の後に開いた物なら、当たらない)。
pub fn with_saved<T>(fds: [BorrowedFd<'_>; 3], work: impl FnOnce() -> T) -> io::Result<T> {
    let mut restore = Restore([None, None, None]);
    for ((target, slot), fd) in SAVED.iter().zip(&mut restore.0).zip(&fds) {
        if SAVED.contains(&fd.as_raw_fd()) {
            return Err(io::Error::from_raw_os_error(libc::EBADF));
        }
        let Some(flags) = fd_flags(*target) else {
            return Err(io::Error::from_raw_os_error(libc::EBADF));
        };
        // SAFETY: 開いていることを、上で確かめた。
        let before = unsafe { BorrowedFd::borrow_raw(*target) };
        *slot = Some((raise(before)?, flags));
    }
    for (target, fd) in SAVED.iter().zip(&fds) {
        place(fd.as_raw_fd(), *target, 0)?;
    }
    let result = work();
    drop(restore);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::os::unix::ffi::OsStrExt;
    use std::path::{Path, PathBuf};

    struct Scratch(PathBuf);

    impl Scratch {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4x5-platform-{name}-{}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn folder(&self) -> Cwd {
            Cwd::startup()
                .descend(self.0.as_os_str().as_bytes(), false)
                .unwrap()
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            // 自分で作ったフォルダだけを消す。
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn fifo(path: &Path) {
        let path = std::ffi::CString::new(path.as_os_str().as_bytes()).unwrap();
        // SAFETY: NUL で終わるパスを渡す。
        assert_eq!(unsafe { libc::mkfifo(path.as_ptr(), 0o600) }, 0);
    }

    #[test]
    fn a_plain_file_is_emptied_and_written_and_read_back() {
        let scratch = Scratch::new("plain");
        let folder = scratch.folder();
        std::fs::write(scratch.0.join("a"), b"old old old").unwrap();
        let Opened::Plain(fd, seen) = open_to_write(&folder, b"a", false) else {
            panic!("開けない");
        };
        std::fs::File::from(fd).write_all(b"new").unwrap();
        assert_eq!(std::fs::read(scratch.0.join("a")).unwrap(), b"new");
        let Opened::Plain(fd, again) = open_to_read(&folder, b"a") else {
            panic!("読めない");
        };
        assert_eq!((again.id, again.size), (seen.id, 3));
        let mut text = Vec::new();
        std::fs::File::from(fd).read_to_end(&mut text).unwrap();
        assert_eq!(text, b"new");
        let Opened::Plain(fd, _) = open_to_write(&folder, b"a", true) else {
            panic!("後ろへ足せない");
        };
        std::fs::File::from(fd).write_all(b"er").unwrap();
        assert_eq!(std::fs::read(scratch.0.join("a")).unwrap(), b"newer");
    }

    #[test]
    fn a_missing_name_is_a_failure_to_read_and_is_created_to_write() {
        let scratch = Scratch::new("missing");
        let folder = scratch.folder();
        assert!(matches!(
            open_to_read(&folder, b"a"),
            Opened::Failed(libc::ENOENT, None)
        ));
        assert!(matches!(
            open_to_write(&folder, b"a", false),
            Opened::Plain(..)
        ));
        assert!(look(&folder, b"a").unwrap().is_plain());
    }

    #[test]
    fn everything_but_a_plain_file_with_one_name_is_refused_and_left_alone() {
        let scratch = Scratch::new("strange");
        let folder = scratch.folder();
        let target = scratch.0.join("target");
        std::fs::write(&target, b"keep").unwrap();
        std::os::unix::fs::symlink(&target, scratch.0.join("link")).unwrap();
        std::os::unix::fs::symlink(scratch.0.join("none"), scratch.0.join("dangling")).unwrap();
        std::os::unix::fs::symlink("/dev/null", scratch.0.join("device")).unwrap();
        std::fs::create_dir(scratch.0.join("folder")).unwrap();
        fifo(&scratch.0.join("fifo"));
        let _socket = std::os::unix::net::UnixListener::bind(scratch.0.join("socket")).unwrap();
        std::fs::write(scratch.0.join("one"), b"keep").unwrap();
        std::fs::hard_link(scratch.0.join("one"), scratch.0.join("two")).unwrap();
        for name in [
            "link", "dangling", "device", "folder", "fifo", "socket", "one", "two",
        ] {
            for append in [false, true] {
                assert!(
                    matches!(
                        open_to_write(&folder, name.as_bytes(), append),
                        Opened::Strange
                    ),
                    "{name}"
                );
            }
            assert!(
                matches!(open_to_read(&folder, name.as_bytes()), Opened::Strange),
                "{name}"
            );
        }
        assert_eq!(std::fs::read(&target).unwrap(), b"keep");
        assert_eq!(std::fs::read(scratch.0.join("one")).unwrap(), b"keep");
        assert!(!scratch.0.join("none").exists());
        // デバイスそのもの。
        let devices = Cwd::startup().descend(b"/dev", false).unwrap();
        assert!(matches!(
            open_to_write(&devices, b"null", false),
            Opened::Strange
        ));
        assert!(matches!(open_to_read(&devices, b"null"), Opened::Strange));
    }

    #[test]
    fn a_forbidden_plain_file_is_an_ordinary_failure() {
        use std::os::unix::fs::PermissionsExt;
        let scratch = Scratch::new("forbidden");
        let folder = scratch.folder();
        let path = scratch.0.join("a");
        std::fs::write(&path, b"old").unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o444)).unwrap();
        // SAFETY: 引数の無い、失敗しない関数。
        if unsafe { libc::geteuid() } == 0 {
            return;
        }
        let Opened::Failed(libc::EACCES, Some(seen)) = open_to_write(&folder, b"a", false) else {
            panic!("普通の失敗にならない");
        };
        assert!(seen.is_plain());
        assert_eq!(std::fs::read(&path).unwrap(), b"old");
    }

    #[test]
    fn the_folder_is_held_even_if_its_path_is_replaced() {
        let scratch = Scratch::new("held");
        let path = scratch.0.join("d");
        std::fs::create_dir(&path).unwrap();
        let folder = Cwd::startup()
            .descend(path.as_os_str().as_bytes(), false)
            .unwrap();
        std::fs::rename(&path, scratch.0.join("moved")).unwrap();
        std::fs::create_dir(&path).unwrap();
        assert!(matches!(
            open_to_write(&folder, b"a", false),
            Opened::Plain(..)
        ));
        assert!(!path.join("a").exists());
        assert!(scratch.0.join("moved/a").exists());
    }

    /// 7〜9 番を使うので、この検査だけを動かす子のプロセスの中で確かめる。
    #[test]
    fn the_saved_numbers_reach_only_the_child_started_inside() {
        const NAME: &str =
            "review_agent::tests::the_saved_numbers_reach_only_the_child_started_inside";
        const MARK: &str = "R4X5_SAVED_NUMBERS";
        if std::env::var_os(MARK).is_none() {
            let status = std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", NAME, "--test-threads=1"])
                .env(MARK, "1")
                .status()
                .unwrap();
            assert!(status.success());
            return;
        }
        let write = |script: &str| {
            std::process::Command::new("/bin/sh")
                .args(["-c", script])
                .stderr(std::process::Stdio::null())
                .status()
                .unwrap()
                .success()
        };
        let scratch = Scratch::new("saved");
        reserve_saved().unwrap();
        let files: Vec<OwnedFd> = ["a", "b", "c"]
            .iter()
            .map(|name| OwnedFd::from(std::fs::File::create(scratch.0.join(name)).unwrap()))
            .collect();
        assert!(files.iter().all(|fd| !SAVED.contains(&fd.as_raw_fd())));
        let [a, b, c] = files.as_slice() else {
            panic!("3 つでない");
        };
        assert!(!write("echo x >&7"));
        assert!(
            with_saved([a.as_fd(), b.as_fd(), c.as_fd()], || write(
                "echo seven >&7; echo eight >&8; echo nine >&9"
            ))
            .unwrap()
        );
        assert!(!write("echo x >&7") && !write("echo x >&8") && !write("echo x >&9"));
        let text = |name: &str| std::fs::read(scratch.0.join(name)).unwrap();
        assert_eq!(
            (text("a"), text("b"), text("c")),
            (b"seven\n".to_vec(), b"eight\n".to_vec(), b"nine\n".to_vec())
        );
        // SAFETY: 席を取った 7 番は、この子の中で開いたまま。
        let seven = unsafe { BorrowedFd::borrow_raw(7) };
        assert!(with_saved([a.as_fd(), seven, c.as_fd()], || ()).is_err());
    }
}
