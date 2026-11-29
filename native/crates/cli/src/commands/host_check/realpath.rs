//! `os.path.realpath(path)`(Python 3.10 の `posixpath.realpath`。strict でない。文字列の入力だけ)。
//!
//! 手順の正本は 3.10.11 の `Lib/posixpath.py` の `realpath`・`_joinrealpath`・`abspath`・`normpath`。呼出しの順と、
//! 再帰の深さを使う所(Python の関数のフレーム・C の関数の呼出し・比較)は、S2L の `loop_state/realpath.rs` と同じに数える
//! (`identity` の経路で 992 段のリンクまで通り、993 段で `RecursionError: maximum recursion depth exceeded while calling a
//! Python object`)。
//!
//! - 各要素を `os.lstat` し、どの `OSError` もリンクでないとみなして字面のまま進む(`ValueError` は捕まえない)。
//! - リンクの輪は、そこまでの結果に残りを `join` でつないで返す(残りが `/` で始まれば前の部分を捨てる)。
//! - `os.readlink` の失敗は捕まえずに上へ出る(名前は完全なパス)。
//! - 相対の入力は、今のフォルダからリンクを解き、最後の `abspath` が `os.getcwd()` を使う。
use super::runtime::{Cx, Phase, Site};
use crate::commands::environment_guard::depth::{self, Depth};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::fsio::{enc, os_err};
use crate::commands::environment_guard::pystr::decode_fs;
use dev_workflow_platform::environment_guard as os;
use std::collections::HashMap;
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;

const SEP: u32 = 0x2f;
const DOT: u32 = 0x2e;

fn starts_with_sep(value: &[u32]) -> bool {
    value.first() == Some(&SEP)
}

/// `_get_sep(path)`(フレームと `isinstance`)。
fn get_sep(d: Depth) -> Result<(), PyException> {
    let inner = depth::call(d)?;
    depth::native(inner)
}

/// `isabs(s)`。
fn isabs(d: Depth, value: &[u32]) -> Result<bool, PyException> {
    let inner = depth::call(d)?;
    depth::native(inner)?; // os.fspath
    get_sep(inner)?;
    depth::native(inner)?; // s.startswith(sep)
    Ok(starts_with_sep(value))
}

/// `join(a, *p)`。
fn join(d: Depth, base: &[u32], parts: &[&[u32]]) -> Result<Vec<u32>, PyException> {
    let inner = depth::call(d)?;
    depth::native(inner)?; // os.fspath(a)
    get_sep(inner)?;
    let mut out = base.to_vec();
    for part in parts {
        depth::native(inner)?; // map(os.fspath, p) の os.fspath
        depth::native(inner)?; // b.startswith(sep)
        if starts_with_sep(part) {
            out = part.to_vec();
        } else {
            if !out.is_empty() {
                depth::native(inner)?; // path.endswith(sep)
            }
            if !out.is_empty() && out.last() != Some(&SEP) {
                out.push(SEP);
            }
            out.extend_from_slice(part);
        }
    }
    Ok(out)
}

/// `split(p)`。
fn split(d: Depth, value: &[u32]) -> Result<(Vec<u32>, Vec<u32>), PyException> {
    let inner = depth::call(d)?;
    depth::native(inner)?; // os.fspath
    get_sep(inner)?;
    depth::native(inner)?; // p.rfind(sep)
    let at = value.iter().rposition(|c| *c == SEP).map_or(0, |i| i + 1);
    let mut head = value[..at].to_vec();
    let tail = value[at..].to_vec();
    if !head.is_empty() {
        depth::native(inner)?; // len(head)
        depth::compare(inner)?; // head != sep*len(head)
        if !head.iter().all(|c| *c == SEP) {
            depth::native(inner)?; // head.rstrip(sep)
            while head.last() == Some(&SEP) {
                head.pop();
            }
        }
    }
    Ok((head, tail))
}

/// `normpath(path)`(3.10.11)。
fn normpath(path: &[u32]) -> Vec<u32> {
    if path.is_empty() {
        return vec![DOT];
    }
    let mut initial = usize::from(starts_with_sep(path));
    if initial == 1 && path.get(1) == Some(&SEP) && path.get(2) != Some(&SEP) {
        initial = 2;
    }
    let mut comps: Vec<&[u32]> = Vec::new();
    for comp in path.split(|c| *c == SEP) {
        if comp.is_empty() || comp == [DOT] {
            continue;
        }
        if comp != [DOT, DOT]
            || (initial == 0 && comps.is_empty())
            || comps.last().is_some_and(|last| *last == [DOT, DOT])
        {
            comps.push(comp);
        } else if !comps.is_empty() {
            comps.pop();
        }
    }
    let mut out = vec![SEP; initial];
    for (index, comp) in comps.iter().enumerate() {
        if index > 0 {
            out.push(SEP);
        }
        out.extend_from_slice(comp);
    }
    if out.is_empty() { vec![DOT] } else { out }
}

/// `os.lstat(path)` がリンクを返したか。`OSError` はリンクでない(`None`)。符号化の失敗と NUL は `ValueError` で上へ。
fn lstat_is_link(cx: &Cx<'_>, d: Depth, path: &[u32]) -> Result<Option<bool>, PyException> {
    depth::native(d)?; // os.lstat
    cx.site(Site::Lstat, Phase::Before)?;
    let bytes = enc(path)?;
    match os::retry(|| std::fs::symlink_metadata(OsStr::from_bytes(&bytes))) {
        Ok(meta) => {
            cx.site(Site::Lstat, Phase::After)?;
            depth::native(d)?; // stat.S_ISLNK(st.st_mode)
            Ok(Some(meta.file_type().is_symlink()))
        }
        Err(error) if error.raw_os_error() == Some(os::EINTR) && os::take_sigint() => {
            Err(super::runtime::keyboard_interrupt())
        }
        Err(_) => Ok(None),
    }
}

/// `os.readlink(path)`(失敗は `OSError`。名前は完全なパス)。
fn readlink(cx: &Cx<'_>, path: &[u32]) -> Result<Vec<u32>, PyException> {
    cx.site(Site::Readlink, Phase::Before)?;
    let bytes = enc(path)?;
    let target = os::retry(|| std::fs::read_link(OsStr::from_bytes(&bytes)))
        .map_err(|error| os_err(error, Some(path)))?;
    cx.site(Site::Readlink, Phase::After)?;
    Ok(decode_fs(target.as_os_str().as_bytes()))
}

type Seen = HashMap<Vec<u32>, Option<Vec<u32>>>;

/// `_joinrealpath(path, rest, strict=False, seen)`。`d` は呼出し側のフレームの深さ。
fn join_real(
    cx: &Cx<'_>,
    d: Depth,
    mut path: Vec<u32>,
    mut rest: &[u32],
    seen: &mut Seen,
) -> Result<(Vec<u32>, bool), PyException> {
    let calls = depth::call(d)?;
    depth::native(calls)?; // isinstance(path, bytes)
    if isabs(calls, rest)? {
        rest = &rest[1..];
        path = vec![SEP];
    }
    while !rest.is_empty() {
        depth::native(calls)?; // rest.partition(sep)
        let at = rest.iter().position(|c| *c == SEP).unwrap_or(rest.len());
        let name = &rest[..at];
        rest = if at < rest.len() {
            &rest[at + 1..]
        } else {
            &[]
        };
        if !name.is_empty() {
            depth::compare(calls)?; // name == curdir
        }
        if name.is_empty() || name == [DOT] {
            continue;
        }
        depth::compare(calls)?; // name == pardir
        if name == [DOT, DOT] {
            if path.is_empty() {
                path = vec![DOT, DOT];
            } else {
                let (head, tail) = split(calls, &path)?;
                path = head;
                depth::compare(calls)?; // name == pardir
                if tail == [DOT, DOT] {
                    path = join(calls, &path, &[&[DOT, DOT], &[DOT, DOT]])?;
                }
            }
            continue;
        }
        let next = join(calls, &path, &[name])?;
        let is_link = lstat_is_link(cx, calls, &next)?.unwrap_or(false);
        if !is_link {
            path = next;
            continue;
        }
        if let Some(cached) = seen.get(&next) {
            if let Some(value) = cached {
                path = value.clone();
                continue;
            }
            // リンクの輪: そこまでの結果に残りを字面のままつなぐ。
            return Ok((join(calls, &next, &[rest])?, false));
        }
        seen.insert(next.clone(), None);
        depth::native(calls)?; // os.readlink
        let target = readlink(cx, &next)?;
        let (resolved, ok) = join_real(cx, calls, path, &target, seen)?;
        if !ok {
            return Ok((join(calls, &resolved, &[rest])?, false));
        }
        path = resolved;
        seen.insert(next, Some(path.clone()));
    }
    Ok((path, true))
}

/// `abspath(path)`。
fn abspath(cx: &Cx<'_>, d: Depth, mut path: Vec<u32>) -> Result<Vec<u32>, PyException> {
    let calls = depth::call(d)?;
    depth::native(calls)?; // os.fspath
    if !isabs(calls, &path)? {
        depth::native(calls)?; // isinstance(path, bytes)
        depth::native(calls)?; // os.getcwd()
        cx.site(Site::Getcwd, Phase::Before)?;
        let cwd = std::env::current_dir().map_err(|error| os_err(error, None))?;
        cx.site(Site::Getcwd, Phase::After)?;
        path = join(calls, &decode_fs(cwd.as_os_str().as_bytes()), &[&path])?;
    }
    let norm = depth::call(calls)?;
    depth::native(norm)?; // os.fspath
    depth::native(norm)?; // isinstance(path, bytes)
    Ok(normpath(&path))
}

/// `os.path.realpath(value)`。`d` は `realpath` を呼ぶフレームの深さ(`identity` は 3、`same --hash` の `identity` は 4)。
pub fn realpath(cx: &Cx<'_>, value: &[u32], d: usize) -> Result<Vec<u32>, PyException> {
    let calls = depth::call(Some(d))?;
    depth::native(calls)?; // os.fspath(filename)
    let (path, _) = join_real(cx, calls, Vec::new(), value, &mut HashMap::new())?;
    abspath(cx, calls, path)
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{Scratch, plain_env, serial};
    use super::super::runtime::Plain;
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn real(cx: &Cx<'_>, text: &str) -> Result<String, String> {
        realpath(cx, &cps(text), 3)
            .map(|v| to_string(&v))
            .map_err(|e| format!("{}: {}", e.type_name, to_string(e.message.as_codepoints())))
    }

    #[test]
    fn normpath_follows_posixpath() {
        for (input, output) in [
            ("", "."),
            ("/", "/"),
            ("//", "//"),
            ("///", "/"),
            ("//a/../b", "//b"),
            ("/../..//a", "/a"),
            ("a/../..", ".."),
            ("../a/./b/", "../a/b"),
            ("/x/y/", "/x/y"),
        ] {
            assert_eq!(to_string(&normpath(&cps(input))), output, "{input}");
        }
    }

    #[test]
    fn links_loops_and_dots_follow_the_legacy_examples() {
        let _serial = serial();
        let scratch = Scratch::new("realpath");
        let base = scratch.0.to_str().unwrap().to_owned();
        std::fs::create_dir_all(scratch.path("host")).unwrap();
        std::fs::write(scratch.path("host/claude"), b"#!").unwrap();
        std::fs::create_dir(scratch.path("bin")).unwrap();
        std::os::unix::fs::symlink(scratch.path("host/claude"), scratch.path("bin/claude"))
            .unwrap();
        std::os::unix::fs::symlink("loop1", scratch.path("loop1")).unwrap();
        std::os::unix::fs::symlink("loop", scratch.path("loop")).unwrap();
        let env = plain_env();
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        let r = |rel: &str| real(&cx, &format!("{base}{rel}")).unwrap();
        assert_eq!(r("/loop1"), format!("{base}/loop1"));
        assert_eq!(r("/loop1/x"), format!("{base}/loop1/x"));
        assert_eq!(r("/loop1/../host/claude"), format!("{base}/host/claude"));
        assert_eq!(r("/nonexist/../host/claude"), format!("{base}/host/claude"));
        assert_eq!(r("/host/claude/.."), format!("{base}/host"));
        assert_eq!(r("/bin/claude/"), format!("{base}/host/claude"));
        // 輪の後の残りが `/` で始まれば、前の部分を捨てる(`<d>/loop//etc` は `/etc`)。
        assert_eq!(r("/loop//etc"), "/etc");
        assert_eq!(real(&cx, "///x/./y//").unwrap(), "/x/y");
        assert_eq!(real(&cx, "//x").unwrap(), "/x");
    }

    #[test]
    fn the_link_chain_limit_is_992_from_identity() {
        let _serial = serial();
        let scratch = Scratch::new("chain");
        std::fs::write(scratch.path("end"), b"").unwrap();
        for i in 0..993 {
            let target = if i == 0 {
                scratch.path("end")
            } else {
                scratch.path(&format!("l{}", i - 1))
            };
            std::os::unix::fs::symlink(target, scratch.path(&format!("l{i}"))).unwrap();
        }
        let base = scratch.0.to_str().unwrap().to_owned();
        std::thread::Builder::new()
            .stack_size(256 * 1024 * 1024)
            .spawn(move || {
                let env = plain_env();
                let cx = Cx {
                    inject: &Plain,
                    env: &env,
                };
                // l{k-1} は k 段の連なり。
                assert_eq!(
                    real(&cx, &format!("{base}/l991")).unwrap(),
                    format!("{base}/end")
                );
                assert_eq!(
                    real(&cx, &format!("{base}/l992")).unwrap_err(),
                    "RecursionError: maximum recursion depth exceeded while calling a Python object"
                );
                // `same --hash`(same → identity → realpath)は 1 段浅い。
                assert!(realpath(&cx, &cps(&format!("{base}/l990")), 4).is_ok());
                assert!(realpath(&cx, &cps(&format!("{base}/l991")), 4).is_err());
            })
            .unwrap()
            .join()
            .unwrap();
        drop(scratch);
    }
}
