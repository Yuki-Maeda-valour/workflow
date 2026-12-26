// CPython 3.10.11 の Lib/posixpath.py の呼出しの順を、この単位の専用に移した(str の入力・strict=False だけ。
// パスは、旧 Python の `str` と同じ振る舞いになるバイト列で持つ)。ライセンスは CPYTHON-LICENSE。Python の処理系は動かさない。
//
// 型紙: `loop_state/realpath.rs` と `loop_state/walk_recursion.rs`(S2L。別の単位の非公開のモジュールなので、
// この単位の `Exc`・`System` に合わせて作り直した)。仮想の呼出しの深さで `RecursionError` の境目を決め、
// Rust 自身のスタックの深さは使わない。
//! `os.path` の再現。`abspath`・`realpath`・`join`・`dirname`・`basename` と、再帰の深さの数え方。
use super::error::{Exc, Frame, Result};
use super::system::{SysErr, System};
use std::collections::HashMap;

/// Python の再帰の上限(`sys.getrecursionlimit()` の既定)。
pub const LIMIT: usize = 1000;

/// 呼出しの深さ(フレームの数)。仮想の呼出し 1 つごとに 1 を足し、上限を超えたら `RecursionError`。
#[derive(Clone, Copy, Debug)]
pub struct Calls(pub usize);

impl Calls {
    fn check(self, reason: &'static str) -> Result<()> {
        if self.0 > LIMIT {
            Err(Exc::recursion(reason))
        } else {
            Ok(())
        }
    }

    /// Python の関数を呼ぶ(新しいフレーム)。
    pub fn enter(self) -> Result<Self> {
        let next = Self(self.0 + 1);
        next.check("")?;
        Ok(next)
    }

    /// 組込みの関数・メソッドを呼ぶ(`isinstance`・`startswith` など)。深さは戻れば元に戻る。
    pub fn builtin(self) -> Result<()> {
        Self(self.0 + 1).check(" while calling a Python object")
    }

    /// 比較(`==`・`!=`)。
    pub fn compare(self) -> Result<()> {
        Self(self.0 + 1).check(" in comparison")
    }
}

fn lib(function: &'static str, line: u32, source: &'static str) -> impl Fn(Exc) -> Exc {
    move |e| e.push(Frame::lib("posixpath.py", function, line, source))
}

/// `os.getcwd()` の失敗や NUL のパスの `ValueError` を `Exc` にする(`filename` は `OSError` の文に出す名前)。
pub fn sys_error(error: SysErr, filename: Option<&[u8]>) -> Exc {
    match error {
        SysErr::Os(errno) => Exc::os(errno.raw_os_error(), filename),
        SysErr::Interrupt => Exc::keyboard_interrupt(),
        SysErr::NulByte => Exc::value_error("embedded null byte"),
    }
}

fn sep(caller: Calls) -> Result<()> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("_get_sep", 42, "if isinstance(path, bytes):"))
}

fn isabs_calls(caller: Calls, value: &[u8]) -> Result<bool> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("isabs", 62, "s = os.fspath(s)"))?;
    sep(calls).map_err(lib("isabs", 63, "sep = _get_sep(s)"))?;
    calls
        .builtin()
        .map_err(lib("isabs", 64, "return s.startswith(sep)"))?;
    Ok(value.starts_with(b"/"))
}

fn join_calls(caller: Calls, base: &[u8], parts: &[&[u8]]) -> Result<Vec<u8>> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("join", 76, "a = os.fspath(a)"))?;
    sep(calls).map_err(lib("join", 77, "sep = _get_sep(a)"))?;
    let mut out = base.to_vec();
    for part in parts {
        calls
            .builtin()
            .map_err(lib("join", 82, "for b in map(os.fspath, p):"))?;
        calls
            .builtin()
            .map_err(lib("join", 83, "if b.startswith(sep):"))?;
        if part.starts_with(b"/") {
            out = part.to_vec();
        } else {
            if !out.is_empty() {
                calls
                    .builtin()
                    .map_err(lib("join", 85, "elif not path or path.endswith(sep):"))?;
            }
            if !out.is_empty() && !out.ends_with(b"/") {
                out.push(b'/');
            }
            out.extend_from_slice(part);
        }
    }
    Ok(out)
}

fn split_calls(caller: Calls, value: &[u8]) -> Result<(Vec<u8>, Vec<u8>)> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("split", 103, "p = os.fspath(p)"))?;
    sep(calls).map_err(lib("split", 104, "sep = _get_sep(p)"))?;
    calls
        .builtin()
        .map_err(lib("split", 105, "i = p.rfind(sep) + 1"))?;
    let at = value.iter().rposition(|c| *c == b'/').map_or(0, |i| i + 1);
    let mut head = value[..at].to_vec();
    let tail = value[at..].to_vec();
    if !head.is_empty() {
        calls.builtin().and_then(|()| calls.compare()).map_err(lib(
            "split",
            107,
            "if head and head != sep*len(head):",
        ))?;
        if !head.iter().all(|c| *c == b'/') {
            calls
                .builtin()
                .map_err(lib("split", 108, "head = head.rstrip(sep)"))?;
            while head.ends_with(b"/") {
                head.pop();
            }
        }
    }
    Ok((head, tail))
}

/// `posixpath.normpath`(字面だけの正規化。先頭の `//` は保ち、3 つ以上の `/` は 1 つにする)。
pub fn normpath(path: &[u8]) -> Vec<u8> {
    if path.is_empty() {
        return b".".to_vec();
    }
    let mut initial = usize::from(path.starts_with(b"/"));
    // POSIX は、ちょうど 2 つの先頭の `/` だけを別の意味として保つ(3 つ以上は 1 つ)。
    if initial == 1 && path.starts_with(b"//") && !path.starts_with(b"///") {
        initial = 2;
    }
    let mut comps: Vec<&[u8]> = Vec::new();
    for comp in path.split(|c| *c == b'/') {
        if comp.is_empty() || comp == b"." {
            continue;
        }
        if comp != b".." || (initial == 0 && comps.is_empty()) || comps.last() == Some(&&b".."[..])
        {
            comps.push(comp);
        } else if !comps.is_empty() {
            comps.pop();
        }
    }
    let mut out = vec![b'/'; initial];
    out.extend(comps.join(&b'/'));
    if out.is_empty() { b".".to_vec() } else { out }
}

/// `os.path.isabs`(深さを数えない)。
pub fn isabs(path: &[u8]) -> bool {
    path.starts_with(b"/")
}

/// `os.path.join(a, b)`(深さを数えない。2 つの引数)。
pub fn join(a: &[u8], b: &[u8]) -> Vec<u8> {
    if b.starts_with(b"/") {
        return b.to_vec();
    }
    let mut out = a.to_vec();
    if !out.is_empty() && !out.ends_with(b"/") {
        out.push(b'/');
    }
    out.extend_from_slice(b);
    out
}

/// `os.path.dirname`。
pub fn dirname(path: &[u8]) -> Vec<u8> {
    let at = path.iter().rposition(|c| *c == b'/').map_or(0, |i| i + 1);
    let mut head = path[..at].to_vec();
    if !head.is_empty() && !head.iter().all(|c| *c == b'/') {
        while head.ends_with(b"/") {
            head.pop();
        }
    }
    head
}

/// `os.path.basename`。
pub fn basename(path: &[u8]) -> Vec<u8> {
    let at = path.iter().rposition(|c| *c == b'/').map_or(0, |i| i + 1);
    path[at..].to_vec()
}

/// `os.path.abspath(path)`。相対のときは `os.getcwd()` を呼ぶ(失敗は `posixpath.py` の 384 行の `OSError`)。
pub fn abspath(system: &mut dyn System, path: &[u8]) -> Result<Vec<u8>> {
    if isabs(path) {
        return Ok(normpath(path));
    }
    let cwd = system.getcwd().map_err(|error| {
        sys_error(error, None).push(Frame::lib(
            "posixpath.py",
            "abspath",
            384,
            "cwd = os.getcwd()",
        ))
    })?;
    Ok(normpath(&join(&cwd, path)))
}

/// `os.path.abspath([])` の `TypeError`(`--repo=--` のように値が空のリストになった場合)。
pub fn abspath_of_list() -> Exc {
    Exc::type_error("expected str, bytes or os.PathLike object, not list").push(Frame::lib(
        "posixpath.py",
        "abspath",
        379,
        "path = os.fspath(path)",
    ))
}

type Seen = HashMap<Vec<u8>, Option<Vec<u8>>>;

fn resolve(
    system: &mut dyn System,
    caller: Calls,
    mut path: Vec<u8>,
    mut rest: &[u8],
    seen: &mut Seen,
) -> Result<(Vec<u8>, bool)> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("_joinrealpath", 402, "if isinstance(path, bytes):"))?;
    if isabs_calls(calls, rest).map_err(lib("_joinrealpath", 411, "if isabs(rest):"))? {
        rest = &rest[1..];
        path = b"/".to_vec();
    }
    while !rest.is_empty() {
        calls.builtin().map_err(lib(
            "_joinrealpath",
            416,
            "name, _, rest = rest.partition(sep)",
        ))?;
        let at = rest.iter().position(|c| *c == b'/').unwrap_or(rest.len());
        let name = &rest[..at];
        rest = if at < rest.len() {
            &rest[at + 1..]
        } else {
            &[]
        };
        if !name.is_empty() {
            calls
                .compare()
                .map_err(lib("_joinrealpath", 417, "if not name or name == curdir:"))?;
        }
        if name.is_empty() || name == b"." {
            continue;
        }
        calls
            .compare()
            .map_err(lib("_joinrealpath", 420, "if name == pardir:"))?;
        if name == b".." {
            if path.is_empty() {
                path = b"..".to_vec();
            } else {
                let (head, tail) = split_calls(calls, &path).map_err(lib(
                    "_joinrealpath",
                    423,
                    "path, name = split(path)",
                ))?;
                path = head;
                calls
                    .compare()
                    .map_err(lib("_joinrealpath", 424, "if name == pardir:"))?;
                if tail == b".." {
                    path = join_calls(calls, &path, &[b"..", b".."]).map_err(lib(
                        "_joinrealpath",
                        425,
                        "path = join(path, pardir, pardir)",
                    ))?;
                }
            }
            continue;
        }
        let next = join_calls(calls, &path, &[name]).map_err(lib(
            "_joinrealpath",
            429,
            "newpath = join(path, name)",
        ))?;
        calls
            .builtin()
            .map_err(lib("_joinrealpath", 431, "st = os.lstat(newpath)"))?;
        let is_link = match system.stat(None, &next) {
            Ok(st) => {
                calls.builtin().map_err(lib(
                    "_joinrealpath",
                    437,
                    "is_link = stat.S_ISLNK(st.st_mode)",
                ))?;
                st.is_symlink()
            }
            // `OSError` だけが飲まれる(`strict=False`)。`ValueError`・割込みは通す。
            Err(SysErr::Os(_)) => false,
            Err(error) => {
                return Err(sys_error(error, Some(&next)).push(Frame::lib(
                    "posixpath.py",
                    "_joinrealpath",
                    431,
                    "st = os.lstat(newpath)",
                )));
            }
        };
        if !is_link {
            path = next;
            continue;
        }
        if let Some(cached) = seen.get(&next) {
            if let Some(value) = cached {
                path = value.clone();
                continue;
            }
            return Ok((
                join_calls(calls, &next, &[rest]).map_err(lib(
                    "_joinrealpath",
                    454,
                    "return join(newpath, rest), False",
                ))?,
                false,
            ));
        }
        seen.insert(next.clone(), None);
        calls.builtin().map_err(lib(
            "_joinrealpath",
            456,
            "path, ok = _joinrealpath(path, os.readlink(newpath), strict, seen)",
        ))?;
        let target = system.readlink(&next).map_err(|error| {
            sys_error(error, Some(&next)).push(Frame::lib(
                "posixpath.py",
                "_joinrealpath",
                456,
                "path, ok = _joinrealpath(path, os.readlink(newpath), strict, seen)",
            ))
        })?;
        let (resolved, ok) = resolve(system, calls, path, &target, seen).map_err(lib(
            "_joinrealpath",
            456,
            "path, ok = _joinrealpath(path, os.readlink(newpath), strict, seen)",
        ))?;
        if !ok {
            return Ok((
                join_calls(calls, &resolved, &[rest]).map_err(lib(
                    "_joinrealpath",
                    458,
                    "return join(path, rest), False",
                ))?,
                false,
            ));
        }
        path = resolved;
        seen.insert(next, Some(path.clone()));
    }
    Ok((path, true))
}

/// `os.path.realpath(path)`(`strict=False`)。`caller` は呼んだフレームの深さ。
pub fn realpath(system: &mut dyn System, caller: Calls, path: &[u8]) -> Result<Vec<u8>> {
    let calls = caller.enter()?;
    calls
        .builtin()
        .map_err(lib("realpath", 395, "filename = os.fspath(filename)"))?;
    let (resolved, _) =
        resolve(system, calls, Vec::new(), path, &mut HashMap::new()).map_err(lib(
            "realpath",
            396,
            "path, ok = _joinrealpath(filename[:0], filename, strict, {})",
        ))?;
    // `abspath` は、リンクのフレームがすべて戻った後に始まる(深さは `realpath` の 1 段下で、上限に届かない)。
    abspath(system, &resolved).map_err(lib("realpath", 397, "return abspath(path)"))
}

#[cfg(test)]
mod tests;
