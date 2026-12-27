//! パスの解決と、symlink をたどらない読み書き(旧版の `split_abs`・`open_dir_chain`・`read_at`・`write_new_file`・`under`)。
//!
//! - OS の呼び出しは platform の部品を 1 回ずつ使い、順と文をここに持つ。`EINTR` は、SIGINT が来ていなければ繰り返す
//!   (旧 Python の PEP 475 と同じ)。
//! - 相対パスは、解決した後に今の作業場所をつないで正規化する(旧版の `os.path.realpath` の終わりの `abspath`)。
use super::hooks::{Hooks, Point, guarded};
use super::realpath::{self, Links, RealpathError};
use super::{Stop, checkpoint};
use dev_workflow_platform::check_links as paths;
use dev_workflow_platform::environment_guard::{self as os, Stat};
use dev_workflow_platform::{r4h, restore_taskmd};
use sha2::{Digest, Sha256};
use std::io;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};

pub const S_IFMT: u32 = 0o170000;
pub const S_IFDIR: u32 = 0o040000;
pub const S_IFREG: u32 = 0o100000;
pub const S_IFLNK: u32 = 0o120000;
pub const ENOENT: i32 = 2;
pub const EEXIST: i32 = 17;
const EINTR: i32 = 4;
/// 1 回に読む大きさ(`1 << 20`)。
pub const CHUNK: usize = 1 << 20;

/// 値の 16 進の SHA-256。
pub fn sha256(raw: &[u8]) -> String {
    hex(&Sha256::digest(raw))
}

/// 16 進の小文字。
pub fn hex(digest: &[u8]) -> String {
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// OS の呼び出し 1 回。`EINTR` は、SIGINT が来ていなければ繰り返す。
pub fn call<T>(mut call: impl FnMut() -> io::Result<T>) -> Result<T, Stop> {
    loop {
        match call() {
            Ok(value) => return Ok(value),
            Err(error) if error.raw_os_error() == Some(EINTR) => checkpoint()?,
            Err(error) => return Err(Stop::os(&error)),
        }
    }
}

/// `posixpath.join(a, b)`。
pub fn join(a: &[u8], b: &[u8]) -> Vec<u8> {
    if b.starts_with(b"/") || a.is_empty() {
        return b.to_vec();
    }
    let mut path = a.to_vec();
    if !path.ends_with(b"/") {
        path.push(b'/');
    }
    path.extend_from_slice(b);
    path
}

/// 実際の `lstat` と `readlink`。`readlink` の失敗の番号と、NUL を含むパスを調べたことを控える。
struct System {
    errno: i32,
    nul: bool,
}

impl Links for System {
    fn is_link(&mut self, path: &[u8]) -> bool {
        // 旧版の `os.lstat` は、ここで `ValueError` を投げる(strict でない realpath も捕まえない)。
        self.nul |= path.contains(&0);
        paths::lstat(path).is_ok_and(|meta| meta.kind == paths::Kind::Symlink)
    }

    fn read_link(&mut self, path: &[u8]) -> io::Result<Vec<u8>> {
        paths::readlink(path).map_err(|errno| {
            self.errno = errno;
            io::Error::from_raw_os_error(errno)
        })
    }
}

/// `os.path.realpath(path)`(strict でない)。
pub fn realpath(hooks: &dyn Hooks, path: &[u8]) -> Result<Vec<u8>, Stop> {
    checkpoint()?;
    let resolved = if hooks.realpath_is_abspath() {
        realpath::normpath(path)
    } else {
        let mut links = System {
            errno: 0,
            nul: false,
        };
        let resolved = realpath::realpath(&mut links, path);
        if links.nul {
            return Err(Stop::Named("ValueError"));
        }
        resolved.map_err(|error| match error {
            RealpathError::Os => Stop::Os(links.errno),
            RealpathError::Recursion => Stop::Named("RecursionError"),
        })?
    };
    if resolved.starts_with(b"/") {
        return Ok(resolved);
    }
    // abspath: 相対なら、今の作業場所をつないで正規化する。
    let here = paths::getcwd().map_err(Stop::Os)?;
    Ok(realpath::normpath(&join(&here, &resolved)))
}

/// `path` が `base` と同じか、その下か。
pub fn under(path: &[u8], base: &[u8]) -> bool {
    path == base || base == b"/" || (path.starts_with(base) && path.get(base.len()) == Some(&b'/'))
}

/// 正規化された絶対パスを、段の並びにする。
pub fn split_abs(path: &[u8]) -> Result<Vec<Vec<u8>>, Stop> {
    let Some(rest) = path.strip_prefix(b"/") else {
        return Err(Stop::unusable("絶対パスが要る"));
    };
    if rest.is_empty() {
        return Ok(Vec::new());
    }
    let parts: Vec<Vec<u8>> = rest
        .split(|&byte| byte == b'/')
        .map(<[u8]>::to_vec)
        .collect();
    if parts
        .iter()
        .any(|part| part.is_empty() || part == b"." || part == b"..")
    {
        return Err(Stop::unusable("正規化されていないパス"));
    }
    Ok(parts)
}

/// `/` を開く。
pub fn open_root() -> Result<OwnedFd, Stop> {
    call(os::open_root)
}

/// フォルダを `O_NOFOLLOW` で開く。
pub fn open_dir(dir: BorrowedFd<'_>, name: &[u8]) -> Result<OwnedFd, Stop> {
    call(|| os::open_dir_at(dir, name))
}

/// `/` から 1 段ずつ、symlink をたどらずに開く。
pub fn open_dir_chain(parts: &[Vec<u8>]) -> Result<OwnedFd, Stop> {
    let mut fd = open_root()?;
    for name in parts {
        fd = open_dir(fd.as_fd(), name)?;
    }
    Ok(fd)
}

/// `file_identity`。
fn identity(stat: &Stat) -> (u64, u64, u32, i64, i128, i128) {
    (
        stat.dev,
        stat.ino,
        stat.mode,
        stat.size,
        stat.mtime_ns,
        stat.ctime_ns,
    )
}

pub fn is_regular(stat: &Stat) -> bool {
    stat.mode & S_IFMT == S_IFREG
}

/// 通常のファイルを symlink をたどらずに読み、読む前後で同じ物かを確かめる。
pub fn read_at(
    hooks: &dyn Hooks,
    dir: BorrowedFd<'_>,
    name: &[u8],
    limit: i64,
) -> Result<(Stat, Vec<u8>), Stop> {
    let before = call(|| os::lstat_at(dir, name))?;
    if !is_regular(&before) {
        return Err(Stop::unusable("通常のファイルでない"));
    }
    if before.size > limit {
        return Err(Stop::unusable("大きさの上限を超える"));
    }
    let fd = call(|| os::open_read_at(dir, name))?;
    if identity(&call(|| os::fstat(fd.as_fd()))?) != identity(&before) {
        return Err(Stop::unusable("開く間に変わった"));
    }
    hooks.at(Point::StoreOpened);
    checkpoint()?;
    let mut raw = Vec::new();
    let mut left = usize::try_from(before.size).unwrap_or(0);
    let mut buffer = vec![0_u8; left.clamp(1, CHUNK)];
    while left > 0 {
        let size = left.min(CHUNK);
        let count = call(|| os::read(fd.as_fd(), &mut buffer[..size]))?;
        if count == 0 {
            return Err(Stop::unusable("読む間に短くなった"));
        }
        raw.extend_from_slice(&buffer[..count]);
        left -= count;
    }
    if call(|| os::read(fd.as_fd(), &mut buffer[..1]))? > 0 {
        return Err(Stop::unusable("読む間に大きくなった"));
    }
    hooks.at(Point::StoreRead);
    checkpoint()?;
    if identity(&call(|| os::fstat(fd.as_fd()))?) != identity(&before)
        || identity(&call(|| os::lstat_at(dir, name))?) != identity(&before)
    {
        return Err(Stop::unusable("読む間に変わった"));
    }
    Ok((before, raw))
}

/// 同じフォルダに `O_EXCL`・0600 の一時ファイルを作り、`fsync`・改名・親の `fsync` の順に置き換える。
/// 改名の前に止まれば、どの失敗でも一時ファイルを消す。
pub fn write_new_file(
    hooks: &dyn Hooks,
    dir: BorrowedFd<'_>,
    name: &[u8],
    raw: &[u8],
) -> Result<(), Stop> {
    let mut tmp = b".".to_vec();
    tmp.extend_from_slice(name);
    tmp.extend_from_slice(format!(".{}.tmp", std::process::id()).as_bytes());
    let out = call(|| os::create_excl_at(dir, &tmp, 0o600))?;
    if let Err(stop) = fill_and_rename(hooks, dir, name, &tmp, out, raw) {
        let _ = restore_taskmd::unlink_at(dir, &tmp);
        return Err(stop);
    }
    hooks.at(Point::AfterRename);
    checkpoint()?;
    guarded(hooks, Point::FsyncDir, || call(|| os::fsync(dir)))
}

/// 一時ファイルを書き、保存ファイルの名前へ改名する。
fn fill_and_rename(
    hooks: &dyn Hooks,
    dir: BorrowedFd<'_>,
    name: &[u8],
    tmp: &[u8],
    out: OwnedFd,
    raw: &[u8],
) -> Result<(), Stop> {
    hooks.at(Point::TmpCreated);
    checkpoint()?;
    call(|| os::fchmod(out.as_fd(), 0o600))?;
    // 半分で分けて書くのは、その点で止める差し込みがあるときだけ。
    let (first, second) = raw.split_at(if hooks.splits_write() {
        raw.len() / 2
    } else {
        raw.len()
    });
    guarded(hooks, Point::Write, || write_all(out.as_fd(), first))?;
    if hooks.splits_write() {
        hooks.at(Point::WriteHalf);
        checkpoint()?;
        write_all(out.as_fd(), second)?;
    }
    guarded(hooks, Point::FsyncFile, || call(|| os::fsync(out.as_fd())))?;
    hooks.at(Point::AfterFsync);
    checkpoint()?;
    drop(out);
    guarded(hooks, Point::Rename, || {
        call(|| r4h::renameat(dir, tmp, dir, name))
    })
}

fn write_all(fd: BorrowedFd<'_>, mut data: &[u8]) -> Result<(), Stop> {
    while !data.is_empty() {
        let count = call(|| os::write(fd, data))?;
        data = &data[count..];
    }
    Ok(())
}
