//! 管理ルートとパスの検査(旧版 242〜289・655〜663 行)と、旧 `pathlib` の OS を呼ぶ関数。
use super::child::{excluded_paths, git};
use super::{Cps, Guard, caused, guard_error};
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{as_text, concat, lit};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{decode_fs, encode_error, encode_fs, strip};
use crate::commands::environment_guard::pyvalue::PyValue;
use dev_workflow_platform::diagnostic::ELOOP;
use std::ffi::OsString;
use std::fs::Metadata;
use std::os::unix::ffi::{OsStrExt, OsStringExt};

// 旧 `Path.resolve()` の部品。`resolve_task_dir/mod.rs` の中では非公開なので、直接取り込む(前例は `task_digest/mod.rs`)。
#[path = "../resolve_task_dir/bytes.rs"]
#[allow(dead_code, unused_imports, clippy::duplicate_mod)]
mod bytes;
#[path = "../resolve_task_dir/paths.rs"]
#[allow(dead_code)]
#[rustfmt::skip]
mod resolver;
#[path = "../resolve_task_dir/unicode.rs"]
#[allow(dead_code, clippy::duplicate_mod)]
mod unicode;

const SLASH: u32 = 0x2f;

/// OS へ渡すバイト列。符号化できない文字と NUL は、旧 Python と同じ `ValueError`。
pub fn fs_bytes(value: &[u32]) -> Result<Vec<u8>, PyException> {
    let bytes = encode_fs(value).map_err(|failure| encode_error(&failure))?;
    if bytes.contains(&0) {
        return Err(PyException::value_error("embedded null byte"));
    }
    Ok(bytes)
}

/// `Path(value)`。文字列でなければ `TypeError`。
pub fn path_of(value: &PyValue) -> Result<PyPath, PyException> {
    as_text(value).map(PyPath::new).ok_or_else(|| {
        PyException::type_error(&format!(
            "expected str, bytes or os.PathLike object, not {}",
            value.type_name()
        ))
    })
}

/// `Path.absolute()`。
pub fn absolute(path: &PyPath) -> Result<PyPath, PyException> {
    if path.is_absolute() {
        return Ok(path.clone());
    }
    let cwd = std::env::current_dir().map_err(|error| from_io(&error, None))?;
    Ok(PyPath::new(&decode_fs(cwd.as_os_str().as_bytes())).join(&path.to_cps()))
}

/// `root in path.parents`。
pub fn is_below(root: &PyPath, path: &PyPath) -> bool {
    let (root, path) = (root.parts(), path.parts());
    path.len() > root.len() && path.starts_with(&root)
}

/// `Path.resolve(strict=strict)`。リンクの輪は `RuntimeError`、ほかは `OSError`。
pub fn resolve(guard: &mut Guard<'_>, path: &PyPath, strict: bool) -> Result<PyPath, PyException> {
    guard.check()?;
    let bytes = fs_bytes(&absolute(path)?.to_cps())?;
    let result = resolver::resolve(&bytes, strict);
    guard.check()?;
    match result {
        Ok(resolved) => Ok(PyPath::new(&decode_fs(&resolved))),
        Err(message) => {
            let Some(name) = message.strip_prefix(b"Symlink loop from ") else {
                return Err(super::exception("OSError", decode_fs(&message)));
            };
            // 旧 `check_eloop` は、`ELOOP` を処理する途中で `RuntimeError` を起こす。
            let looped = from_io(&std::io::Error::from_raw_os_error(ELOOP), None);
            let original = [looped.message.as_codepoints(), &lit(": "), &decode_fs(name)].concat();
            Err(super::exception("RuntimeError", decode_fs(&message))
                .during(super::exception("OSError", original)))
        }
    }
}

/// `path.stat()`・`path.lstat()`。無いこと(ENOENT・ENOTDIR・EBADF・ELOOP)と、OS へ渡せない名前は `None`。
fn metadata(
    guard: &mut Guard<'_>,
    path: &PyPath,
    follow: bool,
) -> Result<Option<Metadata>, PyException> {
    guard.check()?;
    let text = path.to_cps();
    let Ok(bytes) = fs_bytes(&text) else {
        return Ok(None);
    };
    let name = OsString::from_vec(bytes);
    let result = if follow {
        std::fs::metadata(&name)
    } else {
        std::fs::symlink_metadata(&name)
    };
    guard.check()?;
    let eloop = if cfg!(target_os = "macos") { 62 } else { 40 };
    match result {
        Ok(found) => Ok(Some(found)),
        Err(error) => match error.raw_os_error() {
            Some(2 | 9 | 20) => Ok(None),
            Some(number) if number == eloop => Ok(None),
            _ => Err(from_io(&error, Some(&text))),
        },
    }
}

/// `Path.exists()`。
pub fn exists(guard: &mut Guard<'_>, path: &PyPath) -> Result<bool, PyException> {
    Ok(metadata(guard, path, true)?.is_some())
}

/// `Path.is_dir()`。
pub fn is_dir(guard: &mut Guard<'_>, path: &PyPath) -> Result<bool, PyException> {
    Ok(metadata(guard, path, true)?.is_some_and(|found| found.is_dir()))
}

/// `Path.is_symlink()`。
pub fn is_symlink(guard: &mut Guard<'_>, path: &PyPath) -> Result<bool, PyException> {
    Ok(metadata(guard, path, false)?.is_some_and(|found| found.is_symlink()))
}

/// 旧版 242 行。
pub fn repo_root(guard: &mut Guard<'_>, cwd: &PyPath) -> Result<PyPath, PyException> {
    let output = git(guard, cwd, &["rev-parse", "--show-toplevel"], None, false)?;
    let top = PyPath::new(strip(&decode_utf8(&output, false)?));
    let root = resolve(guard, &top, false)?;
    let place = resolve(guard, cwd, false)?;
    if place != root && !is_below(&root, &place) {
        return Err(guard_error("管理ルートが git worktree の外"));
    }
    Ok(root)
}

/// 旧版 249 行。
pub fn rel_path(root: &PyPath, candidate: &PyPath, label: &str) -> Result<Cps, PyException> {
    let path = absolute(candidate)?;
    let (above, parts) = (root.parts(), path.parts());
    if !parts.starts_with(&above) {
        let shown = [
            &lit(&format!("{label}が管理ルートの外: ")),
            &candidate.to_cps()[..],
        ]
        .concat();
        return Err(super::exception(super::GUARD_ERROR, shown));
    }
    let rest = &parts[above.len()..];
    if rest.iter().any(|part| *part == lit("..")) {
        let shown = concat(&[&lit(&format!("{label}のパスが不正: ")), &candidate.to_cps()]);
        return Err(super::exception(super::GUARD_ERROR, shown));
    }
    if rest.is_empty() {
        return Ok(lit("."));
    }
    Ok(rest.join(&SLASH))
}

/// 旧版 259 行。
pub fn real_under_root(
    guard: &mut Guard<'_>,
    root: &PyPath,
    candidate: &PyPath,
    label: &str,
) -> Result<(), PyException> {
    let parent = resolve(guard, &candidate.parent(), true).map_err(|error| {
        if error.is_instance("OSError") {
            caused(&format!("{label}の親を解決できない"), error)
        } else {
            error
        }
    })?;
    if parent != *root && !is_below(root, &parent) {
        return Err(guard_error(&format!("{label}の親が管理ルートの外")));
    }
    Ok(())
}

/// 旧版 655 行。
pub fn public_path(
    guard: &mut Guard<'_>,
    root: &PyPath,
    path: &PyPath,
    patterns: &[Cps],
    label: &str,
) -> Result<(), PyException> {
    let path = absolute(path)?;
    let name = if path == *root || is_below(root, &path) {
        real_under_root(guard, root, &path, label)?;
        rel_path(root, &path, label)?
    } else {
        let text = path.to_cps();
        let start = text.iter().position(|&c| c != SLASH).unwrap_or(text.len());
        text[start..].to_vec()
    };
    if !excluded_paths(guard, &[name], patterns)?.is_empty() {
        return Err(guard_error(&format!("機密除外が {label} を隠す")));
    }
    Ok(())
}
