//! 安全なファイルの読み書き(旧版 53〜169 行)。親をルートから 1 段ずつ、リンクをたどらずに開く。
use super::inject::sites;
use super::paths::{absolute, fs_bytes};
use super::{Guard, exception, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::{concat, lit};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::decode_fs;
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::review_guard::Listing;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};
use std::time::Instant;

/// 旧版 `open_directory`(61 行)。
pub fn open_directory(guard: &mut Guard<'_>, path: &PyPath) -> Result<OwnedFd, PyException> {
    guard.through(sites::OPEN_DIRECTORY, Some(path), |guard| {
        let absolute = absolute(path)?;
        if absolute.has_part(&lit("..")) {
            return Err(guard_error("親移動を含むパスを受け付けない"));
        }
        let site = sites::OPEN_DIRECTORY_OPEN;
        let parts = absolute.parts();
        let mut fd = guard.call(site, Some(&absolute), Some(&parts[0]), os::open_root)?;
        for part in &parts[1..] {
            let name = fs_bytes(part)?;
            fd = guard.call(site, Some(&absolute), Some(part), || {
                os::open_dir_at(fd.as_fd(), &name)
            })?;
        }
        Ok(fd)
    })
}

/// 旧版 `same_directory`(79 行)。
pub fn same_directory(
    guard: &mut Guard<'_>,
    path: &PyPath,
    held: BorrowedFd<'_>,
) -> Result<(), PyException> {
    guard.through(sites::SAME_DIRECTORY, Some(path), |guard| {
        let fresh = open_directory(guard, path)?;
        let site = sites::SAME_DIRECTORY_FSTAT;
        let old = guard.call(site, Some(path), None, || os::fstat(held))?;
        let now = guard.call(site, Some(path), None, || os::fstat(fresh.as_fd()))?;
        if (old.dev, old.ino) != (now.dev, now.ino) {
            return Err(guard_error("親ディレクトリが差し替わった"));
        }
        Ok(())
    })
}

/// 旧版 `safe_lstat`(89 行)。
pub fn safe_lstat(guard: &mut Guard<'_>, path: &PyPath) -> Result<os::Stat, PyException> {
    guard.through(sites::SAFE_LSTAT, Some(path), |guard| {
        let fd = open_directory(guard, &path.parent())?;
        let name = path.name();
        let raw = fs_bytes(&name)?;
        guard.os(Some(&name), || os::lstat_at(fd.as_fd(), &raw))
    })
}

/// 旧版 `safe_readlink`(97 行)。生バイトを返す。
pub fn safe_readlink(guard: &mut Guard<'_>, path: &PyPath) -> Result<Vec<u8>, PyException> {
    guard.through(sites::SAFE_READLINK, Some(path), |guard| {
        let fd = open_directory(guard, &path.parent())?;
        let name = path.name();
        let raw = fs_bytes(&name)?;
        guard.os(Some(&name), || os::readlink_at(fd.as_fd(), &raw))
    })
}

fn not_regular(path: &PyPath, label: &str) -> PyException {
    let head = lit(&format!("{label}が通常ファイルではない: "));
    exception(super::GUARD_ERROR, concat(&[&head, &path.to_cps()]))
}

/// `except OSError as exc: raise GuardError(f"{message}: {exc}") from exc`。
pub fn os_failure(message: &str, error: PyException) -> PyException {
    if !error.is_instance("OSError") {
        return error;
    }
    let shown = concat(&[&lit(&format!("{message}: ")), error.message.as_codepoints()]);
    let mut wrapped = exception(super::GUARD_ERROR, shown).during(error);
    wrapped.explicit_cause = true;
    wrapped
}

/// 旧版 `regular`(105 行)。
pub fn regular(guard: &mut Guard<'_>, path: &PyPath, label: &str) -> Result<(), PyException> {
    let info = safe_lstat(guard, path)
        .map_err(|error| os_failure(&format!("{label}を検査できない"), error))?;
    if info.kind() != os::S_IFREG {
        return Err(not_regular(path, label));
    }
    Ok(())
}

/// 読む間に変わらないことを確かめる値。装置・番号・種類と権限・大きさ・更新時刻・変更時刻。
type Identity = (u64, u64, u32, i64, i128, i128);

fn identity(stat: &os::Stat) -> Identity {
    (
        stat.dev,
        stat.ino,
        stat.mode,
        stat.size,
        stat.mtime_ns,
        stat.ctime_ns,
    )
}

/// 旧版 `read_regular`(114 行)。
pub fn read_regular(
    guard: &mut Guard<'_>,
    path: &PyPath,
    label: &str,
) -> Result<Vec<u8>, PyException> {
    guard.through(sites::READ_REGULAR, Some(path), |guard| {
        read_checked(guard, path, label)
            .map_err(|error| os_failure(&format!("{label}を安全に読めない"), error))
    })
}

fn read_checked(guard: &mut Guard<'_>, path: &PyPath, label: &str) -> Result<Vec<u8>, PyException> {
    let failed = |message: &str| guard_error(&format!("{label}{message}"));
    let subject = Some(path);
    let parent = open_directory(guard, &path.parent())?;
    let name = path.name();
    let raw = fs_bytes(&name)?;
    let initial = guard.call(sites::READ_REGULAR_STAT, subject, Some(&name), || {
        os::lstat_at(parent.as_fd(), &raw)
    })?;
    if initial.kind() != os::S_IFREG {
        return Err(not_regular(path, label));
    }
    let fd = guard.call(sites::READ_REGULAR_OPEN, subject, Some(&name), || {
        os::open_read_at(parent.as_fd(), &raw)
    })?;
    let fstat = sites::READ_REGULAR_FSTAT;
    let before = guard.call(fstat, subject, None, || os::fstat(fd.as_fd()))?;
    if before.kind() != os::S_IFREG || identity(&initial) != identity(&before) {
        return Err(failed("が読取り前に変わった"));
    }
    if before.size > guard.limits.max_file_bytes {
        return Err(failed("が読取上限を超える"));
    }
    let size = usize::try_from(before.size).unwrap_or(0);
    let started = Instant::now();
    let base = guard.inject.clock();
    let mut content = Vec::with_capacity(size);
    loop {
        let elapsed = started.elapsed().as_secs_f64() + guard.inject.clock() - base;
        if elapsed > guard.limits.max_read_seconds {
            return Err(failed("の読取時間上限"));
        }
        // 初めの大きさ + 1 バイトまでだけ読む。伸び続けるファイルでも有限で止まる。
        let mut block = vec![0; (1024 * 1024).min(size - content.len() + 1)];
        let count = guard.call(sites::READ_REGULAR_READ, subject, None, || {
            os::read(fd.as_fd(), &mut block)
        })?;
        if count == 0 {
            break;
        }
        if content.len() + count > size {
            return Err(failed("が読取り中に増大した"));
        }
        content.extend_from_slice(&block[..count]);
    }
    let after = guard.call(fstat, subject, None, || os::fstat(fd.as_fd()))?;
    let named = guard.call(sites::READ_REGULAR_STAT, subject, Some(&name), || {
        os::lstat_at(parent.as_fd(), &raw)
    })?;
    if content.len() != size
        || identity(&after) != identity(&before)
        || identity(&named) != identity(&before)
    {
        return Err(failed("の読取り中に差し替わった"));
    }
    same_directory(guard, &path.parent(), parent.as_fd())?;
    Ok(content)
}

/// 新しいファイル 1 つの書き込みの地点(`create_bytes` と `write_manifest` で名前が違う)。
pub struct WriteSites {
    pub open: &'static str,
    pub write: &'static str,
    pub fsync: &'static str,
}

/// 在れば失敗する開き方で権限 0600 のファイルを作り、書いて `fsync` する。
pub fn write_new(
    guard: &mut Guard<'_>,
    parent: BorrowedFd<'_>,
    name: &[u32],
    raw: &[u8],
    sites: &WriteSites,
    subject: &PyPath,
) -> Result<(), PyException> {
    let file = fs_bytes(name)?;
    let fd = guard.call(sites.open, Some(subject), Some(name), || {
        os::create_excl_at(parent, &file, 0o600)
    })?;
    guard.through(sites.write, Some(subject), |guard| {
        let mut rest = raw;
        while !rest.is_empty() {
            let count = guard.os(None, || os::write(fd.as_fd(), rest))?;
            rest = &rest[count..];
        }
        Ok(())
    })?;
    guard.call(sites.fsync, Some(subject), None, || os::fsync(fd.as_fd()))
}

/// 旧版 `create_bytes`(157 行)。
pub fn create_bytes(guard: &mut Guard<'_>, path: &PyPath, raw: &[u8]) -> Result<(), PyException> {
    guard.through(sites::CREATE_BYTES, Some(path), |guard| {
        if raw.len() as i64 > guard.limits.max_file_bytes {
            return Err(guard_error("出力が読取上限を超える"));
        }
        let parent = open_directory(guard, &path.parent())?;
        let points = WriteSites {
            open: sites::CREATE_BYTES_OPEN,
            write: sites::CREATE_BYTES_WRITE,
            fsync: sites::CREATE_BYTES_FSYNC,
        };
        write_new(guard, parent.as_fd(), &path.name(), raw, &points, path)?;
        same_directory(guard, &path.parent(), parent.as_fd())
    })
}

/// 開いたフォルダの名前の一覧(文字番号の順)。
pub fn sorted_names(
    guard: &mut Guard<'_>,
    site: &'static str,
    path: &PyPath,
) -> Result<Vec<super::Cps>, PyException> {
    let fd = open_directory(guard, path)?;
    // 地点の中は「開く」まで(旧 `os.scandir(fd)`)。Linux は開くだけで、Mac は `fdopendir` が最初の一塊も読む。
    // 残りの名前は、地点の後に読む(旧版の繰り返し)。
    let mut listing = guard.call(site, Some(path), None, || Listing::open(fd.as_fd()))?;
    let found = guard.os(None, || listing.read())?;
    let mut names: Vec<_> = found.iter().map(|name| decode_fs(name)).collect();
    names.sort_unstable();
    Ok(names)
}

#[cfg(test)]
mod tests {
    use super::super::inject::{Inject, Phase};
    use super::super::testing::{Scratch, guard, message};
    use super::super::{Cps, Limits};
    use super::*;

    /// 決まった地点を通るときに 1 回だけ動かす。
    struct Once<F: FnMut()>(&'static str, u32, F);

    impl<F: FnMut()> Inject for Once<F> {
        fn at(&mut self, site: &'static str, phase: Phase, _: Option<&Cps>) -> Option<i32> {
            if site == self.0 && phase == Phase::Before {
                self.1 = self.1.wrapping_sub(1);
                if self.1 == 0 {
                    (self.2)();
                }
            }
            None
        }
    }

    fn read_while(dir: &Scratch, site: &'static str, n: u32, change: impl FnMut()) -> String {
        let mut guard = guard();
        guard.inject = Box::new(Once(site, n, change));
        message(read_regular(&mut guard, &dir.path("d/f"), "札"))
    }

    #[test]
    fn a_change_while_reading_is_never_missed() {
        let dir = Scratch::new();
        let file = dir.write("d/f", b"content");
        assert_eq!(
            read_regular(&mut guard(), &dir.path("d/f"), "札").unwrap(),
            b"content"
        );
        let other = dir.write("other", b"CONTENT");
        let swap = || std::fs::rename(&other, &file).unwrap();
        let found = read_while(&dir, sites::READ_REGULAR_OPEN, 1, swap);
        assert_eq!(found, "札が読取り前に変わった");
        let grow = || std::fs::write(&file, b"content and more").unwrap();
        let found = read_while(&dir, sites::READ_REGULAR_READ, 1, grow);
        assert_eq!(found, "札が読取り中に増大した");
        let shrink = || std::fs::write(&file, b"c").unwrap();
        let found = read_while(&dir, sites::READ_REGULAR_READ, 1, shrink);
        assert_eq!(found, "札の読取り中に差し替わった");
        // 読み終えた後の、同じ大きさの書き換え。
        std::fs::write(&file, b"content").unwrap();
        let rewrite = || {
            std::thread::sleep(std::time::Duration::from_millis(20));
            std::fs::write(&file, b"CONTENT").unwrap();
        };
        let found = read_while(&dir, sites::READ_REGULAR_FSTAT, 2, rewrite);
        assert_eq!(found, "札の読取り中に差し替わった");
        // 親のフォルダの差し替え(中のファイルは同じ実体のまま)。
        let (parent, moved) = (dir.0.join("d"), dir.0.join("moved"));
        let replace = || {
            std::fs::rename(&parent, &moved).unwrap();
            std::fs::create_dir(&parent).unwrap();
        };
        let found = read_while(&dir, sites::SAME_DIRECTORY, 1, replace);
        assert_eq!(found, "親ディレクトリが差し替わった");
    }

    #[test]
    fn links_special_files_and_limits_are_refused() {
        let dir = Scratch::new();
        dir.write("d/f", b"content");
        std::os::unix::fs::symlink("f", dir.0.join("d/link")).unwrap();
        std::os::unix::fs::symlink("d", dir.0.join("to-d")).unwrap();
        let mut held = guard();
        let found = message(read_regular(&mut held, &dir.path("d/link"), "札"));
        assert!(found.starts_with("札が通常ファイルではない: "), "{found}");
        let found = message(read_regular(&mut held, &dir.path("to-d/f"), "札"));
        assert!(found.starts_with("札を安全に読めない: [Errno "), "{found}");
        let found = message(open_directory(&mut held, &dir.path("d/../d")));
        assert_eq!(found, "親移動を含むパスを受け付けない");
        held.limits = Limits {
            max_file_bytes: 6,
            ..Limits::LEGACY
        };
        let found = message(read_regular(&mut held, &dir.path("d/f"), "札"));
        assert_eq!(found, "札が読取上限を超える");
        let found = message(create_bytes(&mut held, &dir.path("new"), b"content"));
        assert_eq!(found, "出力が読取上限を超える");
        assert!(!dir.0.join("new").exists());
    }

    #[test]
    fn a_new_file_is_private_and_never_replaces_or_follows() {
        use std::os::unix::fs::PermissionsExt;
        let dir = Scratch::new();
        let mut held = guard();
        create_bytes(&mut held, &dir.path("new"), b"one").unwrap();
        let mode = std::fs::metadata(dir.0.join("new")).unwrap().permissions();
        assert_eq!(mode.mode() & 0o777, 0o600);
        std::os::unix::fs::symlink("elsewhere", dir.0.join("link")).unwrap();
        for name in ["new", "link"] {
            let error = create_bytes(&mut held, &dir.path(name), b"two").unwrap_err();
            assert_eq!(error.type_name, "FileExistsError", "{name}");
        }
        assert_eq!(std::fs::read(dir.0.join("new")).unwrap(), b"one");
        assert!(!dir.0.join("elsewhere").exists());
    }

    /// 地点の前後で、渡した関数を動かす。
    struct Around<F: FnMut(Phase)>(F);

    impl<F: FnMut(Phase)> Inject for Around<F> {
        fn at(&mut self, site: &'static str, phase: Phase, _: Option<&Cps>) -> Option<i32> {
            if site == sites::WALK_SCANDIR {
                (self.0)(phase);
            }
            None
        }
    }

    #[test]
    fn the_scandir_point_ends_after_the_open_and_before_the_read() {
        let dir = Scratch::new();
        dir.write("d/first", b"");
        let folder = std::fs::canonicalize(dir.0.join("d")).unwrap();
        // このフォルダを指す、自分の記述子の数(Linux だけで数えられる)。
        let held = || {
            let links = std::fs::read_dir("/proc/self/fd").into_iter().flatten();
            links
                .filter_map(|link| std::fs::read_link(link.ok()?.path()).ok())
                .filter(|target| *target == folder)
                .count()
        };
        let mut counts = Vec::new();
        let names = {
            let mut guard = guard();
            guard.inject = Box::new(Around(|phase| {
                counts.push(held());
                let name = match phase {
                    Phase::Before => "before",
                    Phase::After => "late",
                };
                std::fs::write(folder.join(name), b"").unwrap();
            }));
            sorted_names(&mut guard, sites::WALK_SCANDIR, &dir.path("d")).unwrap()
        };
        if cfg!(target_os = "macos") {
            assert_eq!(names, [lit("before"), lit("first")]);
        } else {
            assert_eq!(names, [lit("before"), lit("first"), lit("late")]);
            // 前は `open_directory` の 1 つ、後は一覧のための複製を足した 2 つ。
            assert_eq!(counts, [1, 2]);
        }
    }
}
