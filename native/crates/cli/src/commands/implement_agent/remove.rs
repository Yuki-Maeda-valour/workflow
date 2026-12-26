//! 150 行の `rm -rf "$STATE_DIR"` の再現(GNU rm 9.4 の fts の物理の走査。S3I-A の `implement_guard/cleanup.rs` と
//! 同じ規則): リンクを辿らない・フォルダは親の fd から開き、開いた物が調べた物と同じかを確かめてから辿る・中身を
//! 先に全部読み、読んだ順に消す・子を消してから親・消せなかった物の先祖は黙って飛ばす・無い物は成功。
//! 相対のパスは、終わる時点に居るフォルダ(固定したままなら、固定したフォルダ)から探す。
use super::locale::ToolLocale;
use super::shell::{Shell, ToolWrite};
use super::tools;
use dev_workflow_platform::implement_agent::errno;
use dev_workflow_platform::implement_guard as tree;
use std::io;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};

/// 走査で持ち回る値。
struct Rm<'a> {
    shell: &'a mut Shell,
    locale: &'a mut ToolLocale,
}

/// `rm` が文の書き込みで信号を受けて終わった(終了値 128 + 番号)。残りは消さない。
struct Died(i32);

/// 親のフォルダと、その中の名前。
type Spot<'a> = (Option<BorrowedFd<'a>>, &'a [u8]);

/// `rm -rf <target>` の終了値。
pub fn remove(shell: &mut Shell, locale: &mut ToolLocale, target: &[u8]) -> i32 {
    // 走査の間だけ使う、居るフォルダの fd の写し(shell を借り続けないため)。
    let located = shell.world.place.here.at(target).and_then(|(dir, name)| {
        let dir = dir.map(|fd| fd.try_clone_to_owned()).transpose()?;
        Ok((dir, name.into_owned()))
    });
    let Ok((dir, name)) = located else {
        return 1;
    };
    let spot: Spot<'_> = (dir.as_ref().map(AsFd::as_fd), &name);
    let mut rm = Rm { shell, locale };
    match rm.root(spot, target) {
        Ok(true) => 0,
        Ok(false) => 1,
        Err(Died(signal)) => {
            rm.shell.tool_died(signal);
            128 + signal
        }
    }
}

fn number(error: &io::Error) -> i32 {
    error.raw_os_error().unwrap_or(errno::EIO)
}

/// 無い物として黙って成功にする失敗か。GNU rm 9.4 の `-f` は、`nonexistent_file_errno`(ENOENT・ENOTDIR・EINVAL・
/// EILSEQ)のどれでも成功にする。
#[cfg(not(target_os = "macos"))]
fn missing(error: &io::Error) -> bool {
    [errno::ENOENT, errno::ENOTDIR, errno::EINVAL, errno::EILSEQ].contains(&number(error))
}

/// Mac の BSD の rm(Apple の公開ソース `file_cmds` の `rm.c` の `rm_tree`)の `-f` は、ENOENT だけを成功にする。
#[cfg(target_os = "macos")]
fn missing(error: &io::Error) -> bool {
    number(error) == errno::ENOENT
}

/// 開いたフォルダと、その中身(名前と種類)。
type Listing = (OwnedFd, Vec<(Vec<u8>, tree::TreeKind)>);

/// フォルダを開いて中身を全部読む。開いたものが調べた番号と違えば(走査の間に差し替えられた)、無いものとして扱う。
fn open_listing((dir, name): Spot<'_>, expected: tree::TreeStat) -> io::Result<Listing> {
    let fd = tree::tree_open_dir(dir, name)?;
    let opened = tree::tree_fstat(fd.as_fd())?;
    if !opened.directory || (opened.dev, opened.ino) != (expected.dev, expected.ino) {
        return Err(io::Error::from_raw_os_error(errno::ENOENT));
    }
    let names = tree::tree_list(fd.as_fd())?;
    Ok((fd, names))
}

impl Rm<'_> {
    /// `rm: cannot remove '<パス>': <strerror>`。
    fn complain(&mut self, shown: &[u8], errno: i32) -> Result<bool, Died> {
        let pieces = tools::rm_error(self.locale, shown, errno).unwrap_or_else(|_| {
            // 起動が要る地域設定でここに来るのは、Mac で固定したままのときだけ(英語の文で出す)。
            vec![
                b"rm: ".to_vec(),
                [b"cannot remove '", shown, b"'"].concat(),
                format!(": {}", super::strerror(errno)).into_bytes(),
                b"\n".to_vec(),
            ]
        });
        match self.shell.tool_write(2, &pieces) {
            ToolWrite::Signal(signal) => Err(Died(signal)),
            ToolWrite::Done | ToolWrite::Failed(_) => Ok(false),
        }
    }

    fn finish(&mut self, result: io::Result<()>, shown: &[u8]) -> Result<bool, Died> {
        match result {
            Ok(()) => Ok(true),
            Err(error) if missing(&error) => Ok(true),
            Err(error) => self.complain(shown, number(&error)),
        }
    }

    fn root(&mut self, spot: Spot<'_>, shown: &[u8]) -> Result<bool, Died> {
        match tree::tree_lstat(spot.0, spot.1) {
            Err(error) if missing(&error) => Ok(true),
            Err(error) => {
                // FTS_NS: unlinkat を試す。
                match tree::tree_unlink(spot.0, spot.1, false) {
                    Ok(()) => Ok(true),
                    Err(second) if missing(&second) => Ok(true),
                    Err(_) => self.complain(shown, number(&error)),
                }
            }
            Ok(info) if info.directory => self.directory(spot, shown, info),
            Ok(_) => {
                let result = tree::tree_unlink(spot.0, spot.1, false);
                self.finish(result, shown)
            }
        }
    }

    /// フォルダを中から消す。読めないフォルダは、空なら消せ、空でなければ開けなかった番号で文を出す。
    fn directory(
        &mut self,
        spot: Spot<'_>,
        shown: &[u8],
        expected: tree::TreeStat,
    ) -> Result<bool, Died> {
        let (fd, names) = match open_listing(spot, expected) {
            Ok(listing) => listing,
            Err(opening) => {
                return match tree::tree_unlink(spot.0, spot.1, true) {
                    Ok(()) => Ok(true),
                    Err(error) if missing(&error) => Ok(true),
                    Err(error) => {
                        let shadowed = [
                            errno::ENOTEMPTY,
                            errno::EISDIR,
                            errno::ENOTDIR,
                            errno::EEXIST,
                        ]
                        .contains(&number(&error));
                        self.complain(shown, number(if shadowed { &opening } else { &error }))
                    }
                };
            }
        };
        let mut all = true;
        for (child, kind) in names {
            let inside: Spot<'_> = (Some(fd.as_fd()), &child);
            let path = [shown, b"/", &child].concat();
            // fts は種類が DT_DIR か分からない子を lstat する。
            let info = match kind {
                tree::TreeKind::Other => None,
                tree::TreeKind::Directory | tree::TreeKind::Unknown => {
                    match tree::tree_lstat(inside.0, inside.1) {
                        Ok(info) => Some(info),
                        Err(error) if missing(&error) && kind == tree::TreeKind::Directory => {
                            continue;
                        }
                        Err(_) => None,
                    }
                }
            };
            let removed = match info {
                Some(info) if info.directory => self.directory(inside, &path, info)?,
                _ => {
                    let result = tree::tree_unlink(inside.0, inside.1, false);
                    self.finish(result, &path)?
                }
            };
            all &= removed;
        }
        drop(fd);
        if !all {
            return Ok(false);
        }
        let result = tree::tree_unlink(spot.0, spot.1, true);
        self.finish(result, shown)
    }
}
