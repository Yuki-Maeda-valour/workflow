//! 管理パスの観察(`loop-startup.py` の `Observation`。LS:35-116)。
//!
//! `/` から 1 段ずつ、リンクを辿らず待たずに開き、開いた fd を最後まで持つ。各段の `lstat` と開いた後の `fstat` を比べ、
//! 終わりに、記録した全部をもう一度比べる。刻みは 512 回まで、時間は作ってから 5 秒まで。
//! 旧版と同じ OS の操作を、同じ順・同じ引数で行う(`System` の層を通す)。
use super::error::{Exc, Result};
use super::pathops::{abspath, sys_error};
use super::system::{Fd, SysErr, System};
use dev_workflow_platform::r4g::OFlags;
use dev_workflow_platform::r4g::fs::Stat;

/// 管理先を示すファイルの読取りの上限(バイト)。
pub const MAX_POINTER: i128 = 65536;
/// 刻みの上限。
pub const MAX_COMPONENTS: usize = 512;

fn dir_flags() -> OFlags {
    OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::NONBLOCK
}

fn file_flags() -> OFlags {
    OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK
}

/// 旧版の `identity(st)`(LS:27)。
pub fn identity(st: &Stat) -> (i128, i128, u32) {
    (st.dev, st.ino, st.mode)
}

/// 旧版の `version(st)`(LS:31)。
pub fn version(st: &Stat) -> (i128, i128, u32, i128, i128, i128) {
    (st.dev, st.ino, st.mode, st.size, st.mtime_ns, st.ctime_ns)
}

/// 旧版の `os.*` の失敗を、`function` の `line` 行目の例外にする。
pub fn os_exc(error: SysErr, filename: Option<&[u8]>, function: &'static str, line: u32) -> Exc {
    sys_error(error, filename).at(function, line)
}

struct Edge {
    parent: Fd,
    name: Vec<u8>,
    before: Option<Stat>,
    exact: bool,
}

/// 親を保持し、戻る前に経路の各要素の同一性を再確認する。
pub struct Observation {
    fds: Vec<Fd>,
    edges: Vec<Edge>,
    count: usize,
    deadline: f64,
}

impl Observation {
    /// 時計を 1 回読み、期限を `読んだ時刻 + 5.0` にする(LS:37-41)。
    pub fn new(system: &mut dyn System) -> Self {
        Self {
            fds: Vec::new(),
            edges: Vec::new(),
            count: 0,
            deadline: system.monotonic() + 5.0,
        }
    }

    /// 刻み(LS:43-46)。刻みの数の確かめが先で、上限を超えた回は時計を読まない(Python の `or` の短絡)。
    pub fn tick(&mut self, system: &mut dyn System) -> Result<()> {
        self.count += 1;
        if self.count > MAX_COMPONENTS || system.monotonic() > self.deadline {
            return Err(Exc::stop("起動前の管理パス検査が上限を超えた").at("tick", 46));
        }
        Ok(())
    }

    /// 持っている fd を、逆の順に閉じる(LS:48-50)。
    pub fn close(&mut self, system: &mut dyn System) -> Result<()> {
        let fds = std::mem::take(&mut self.fds);
        for fd in fds.into_iter().rev() {
            system.close(fd).map_err(|e| os_exc(e, None, "close", 50))?;
        }
        Ok(())
    }

    /// `/` から 1 段ずつ開く(LS:52-75)。`missing` で、欠けた段は `None` を返す。
    pub fn directory(
        &mut self,
        system: &mut dyn System,
        path: &[u8],
        missing: bool,
    ) -> Result<Option<Fd>> {
        let path = abspath(system, path).map_err(|e| e.at("directory", 53))?;
        let mut fd = system
            .open(None, b"/", dir_flags(), None)
            .map_err(|e| os_exc(e, Some(b"/"), "directory", 54))?;
        self.fds.push(fd);
        for name in path.split(|c| *c == b'/').skip(1) {
            if name.is_empty() {
                continue;
            }
            self.tick(system).map_err(|e| e.at("directory", 59))?;
            let before = match system.stat(Some(fd), name) {
                Ok(stat) => stat,
                // `except FileNotFoundError`(ENOENT だけ)。`raise` で投げ直しても、呼出履歴の行は 61 のまま。
                Err(SysErr::Os(errno)) if errno.raw_os_error() == 2 && missing => {
                    self.edges.push(Edge {
                        parent: fd,
                        name: name.to_vec(),
                        before: None,
                        exact: false,
                    });
                    return Ok(None);
                }
                Err(error) => return Err(os_exc(error, Some(name), "directory", 61)),
            };
            if !before.is_dir() {
                return Err(Exc::stop("管理パスの親が通常ディレクトリでない").at("directory", 68));
            }
            let child = system
                .open(Some(fd), name, dir_flags(), None)
                .map_err(|e| os_exc(e, Some(name), "directory", 69))?;
            self.fds.push(child);
            let opened = system
                .fstat(child)
                .map_err(|e| os_exc(e, None, "directory", 71))?;
            if identity(&before) != identity(&opened) {
                return Err(Exc::stop("管理パスの親が検査中に変わった").at("directory", 72));
            }
            self.edges.push(Edge {
                parent: fd,
                name: name.to_vec(),
                before: Some(before),
                exact: false,
            });
            fd = child;
        }
        Ok(Some(fd))
    }

    /// 親の中の 1 つの名前を観察する(LS:77-84)。無ければ `None`。
    pub fn entry(
        &mut self,
        system: &mut dyn System,
        parent: Fd,
        name: &[u8],
    ) -> Result<Option<Stat>> {
        self.tick(system).map_err(|e| e.at("entry", 78))?;
        let st = match system.stat(Some(parent), name) {
            Ok(stat) => Some(stat),
            Err(SysErr::Os(errno)) if errno.raw_os_error() == 2 => None,
            Err(error) => return Err(os_exc(error, Some(name), "entry", 80)),
        };
        let exact = st.as_ref().is_some_and(|st| !st.is_dir());
        self.edges.push(Edge {
            parent,
            name: name.to_vec(),
            before: st,
            exact,
        });
        Ok(st)
    }

    /// 管理先を示すファイルを、上限つきで読む(LS:86-104)。
    pub fn pointer(
        &mut self,
        system: &mut dyn System,
        parent: Fd,
        name: &[u8],
        before: &Stat,
    ) -> Result<Vec<u8>> {
        if !before.is_regular() || before.size > MAX_POINTER {
            return Err(
                Exc::stop("管理先を示すファイルが通常形式または読取上限を満たさない")
                    .at("pointer", 88),
            );
        }
        let fd = system
            .open(Some(parent), name, file_flags(), None)
            .map_err(|e| os_exc(e, Some(name), "pointer", 89))?;
        let body = self.read_pointer(system, fd, before);
        // `finally: os.close(fd)`。閉じる失敗は、処理中の例外があればその後ろの文脈になる。
        match (body, system.close(fd)) {
            (Ok(data), Ok(())) => Ok(data),
            (Ok(_), Err(error)) => Err(os_exc(error, None, "pointer", 104)),
            (Err(body), Ok(())) => Err(body),
            (Err(body), Err(error)) => Err(os_exc(error, None, "pointer", 104).during(body)),
        }
    }

    fn read_pointer(&mut self, system: &mut dyn System, fd: Fd, before: &Stat) -> Result<Vec<u8>> {
        let opened = system
            .fstat(fd)
            .map_err(|e| os_exc(e, None, "pointer", 91))?;
        if version(before) != version(&opened) {
            return Err(Exc::stop("管理先を示すファイルが検査中に変わった").at("pointer", 92));
        }
        let size = usize::try_from(before.size).unwrap_or(usize::MAX);
        let mut chunks: Vec<u8> = Vec::new();
        while chunks.len() <= size {
            self.tick(system).map_err(|e| e.at("pointer", 95))?;
            let length = 8192.min(size + 1 - chunks.len());
            let part = system
                .read(fd, length)
                .map_err(|e| os_exc(e, None, "pointer", 96))?;
            if part.is_empty() {
                break;
            }
            chunks.extend_from_slice(&part);
        }
        // `len(chunks) != before.st_size or version(...)`: 短絡で、長さが違えば `fstat` を呼ばない。
        if chunks.len() != size {
            return Err(Exc::stop("管理先を示すファイルが読取中に変わった").at("pointer", 101));
        }
        let again = system
            .fstat(fd)
            .map_err(|e| os_exc(e, None, "pointer", 100))?;
        if version(before) != version(&again) {
            return Err(Exc::stop("管理先を示すファイルが読取中に変わった").at("pointer", 101));
        }
        Ok(chunks)
    }

    /// 記録した全部をもう一度比べる(LS:106-116)。
    pub fn check(&mut self, system: &mut dyn System) -> Result<()> {
        for index in 0..self.edges.len() {
            self.tick(system).map_err(|e| e.at("check", 108))?;
            let (parent, name, exact) = {
                let edge = &self.edges[index];
                (edge.parent, edge.name.clone(), edge.exact)
            };
            let after = match system.stat(Some(parent), &name) {
                Ok(stat) => Some(stat),
                Err(SysErr::Os(errno)) if errno.raw_os_error() == 2 => None,
                Err(error) => return Err(os_exc(error, Some(&name), "check", 110)),
            };
            let before = &self.edges[index].before;
            if before.is_none() && after.is_none() {
                continue;
            }
            let changed = match (before, &after) {
                (Some(before), Some(after)) if exact => version(before) != version(after),
                (Some(before), Some(after)) => identity(before) != identity(after),
                _ => true,
            };
            if changed {
                return Err(Exc::stop("起動前の管理パスが検査中に変わった").at("check", 116));
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests;
