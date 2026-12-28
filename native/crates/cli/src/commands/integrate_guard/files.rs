//! 作業ツリーと JSON の安全な読み取り・中身の照合(旧版 344〜477 行)。
use super::inject::sites;
use super::readers::{fs_bytes, stripped, tree_entries};
use super::secrets::excluded_paths;
use super::sha1::Sha1;
use super::{Cps, Guard, Result, fail, fail_from, is_lower_hex};
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, decode_utf8, loads_str};
use crate::commands::environment_guard::pyops::{as_text, concat, lit, sha_hex};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{decode_fs, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::realpath::realpath;
use crate::commands::host_check::runtime::{Cx, HostEnv, Plain};
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::integrate_guard::open_directory;
use std::collections::HashSet;
use std::os::fd::{AsFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;

type Py<T> = std::result::Result<T, PyException>;

const ENOENT: &str = "FileNotFoundError";

/// 旧版 `open_parent`(344 行)。`root` の下の親を、リンクをたどらずに 1 段ずつ開く。
fn open_parent(guard: &mut Guard<'_>, parts: &[&[u32]]) -> Result<OwnedFd> {
    let site = sites::OPEN_PARENT_OPEN;
    let root = guard.root.clone();
    let mut fd = guard.call(site, &decode_fs(&root), || open_directory(&root))?;
    for part in &parts[..parts.len() - 1] {
        let name = fs_bytes(part)?;
        fd = guard.call(site, part, || os::open_dir_at(fd.as_fd(), &name))?;
    }
    Ok(fd)
}

/// 読む間に変わらないことを確かめる値(旧版 `identity`〈360 行〉)。
fn identity(stat: &os::Stat) -> (u64, u64, u32, i64, i128, i128) {
    (
        stat.dev,
        stat.ino,
        stat.mode,
        stat.size,
        stat.mtime_ns,
        stat.ctime_ns,
    )
}

/// 作業ツリーのパス 1 つの中身。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Entry {
    Missing,
    /// 読まない種類・途中で変わった物・上限を超える物・読めない物。
    Other,
    Symlink(Vec<u8>),
    Regular {
        mode: &'static str,
        data: Vec<u8>,
    },
}

/// 旧版 `read_entry`(364 行)。リンクをたどらず、変換もしない。
pub fn read_entry(guard: &mut Guard<'_>, rel: &[u32]) -> Result<Entry> {
    let parts: Vec<&[u32]> = rel.split(|&code| code == 0x2f).collect();
    let parent = match open_parent(guard, &parts) {
        Err(super::Failure::Py(error)) if error.type_name == ENOENT => return Ok(Entry::Missing),
        Err(super::Failure::Py(error)) if error.is_instance("OSError") => return Ok(Entry::Other),
        other => other?,
    };
    let name = parts[parts.len() - 1];
    match entry_at(guard, &parent, name, &fs_bytes(name)?) {
        Err(error) if error.is_instance("OSError") => Ok(Entry::Other),
        other => Ok(other?),
    }
}

fn entry_at(guard: &mut Guard<'_>, parent: &OwnedFd, name: &[u32], raw: &[u8]) -> Py<Entry> {
    let stat = sites::READ_ENTRY_STAT;
    let first = match guard.call(stat, name, || os::lstat_at(parent.as_fd(), raw)) {
        Err(error) if error.type_name == ENOENT => return Ok(Entry::Missing),
        other => other?,
    };
    if first.kind() == os::S_IFLNK {
        let site = sites::READ_ENTRY_READLINK;
        let link = guard.call(site, name, || os::readlink_at(parent.as_fd(), raw))?;
        return Ok(Entry::Symlink(link));
    }
    if first.kind() != os::S_IFREG {
        return Ok(Entry::Other);
    }
    let fd = guard.call(sites::READ_ENTRY_OPEN, name, || {
        os::open_read_at(parent.as_fd(), raw)
    })?;
    let fstat = sites::READ_ENTRY_FSTAT;
    let before = guard.call(fstat, name, || os::fstat(fd.as_fd()))?;
    if before.kind() != os::S_IFREG
        || identity(&before) != identity(&first)
        || before.size > guard.limits.file_bytes
    {
        return Ok(Entry::Other);
    }
    let size = length(&before);
    let mut data = Vec::new();
    loop {
        let limit = (1024 * 1024).min(size - data.len() + 1);
        let block = read(guard, sites::READ_ENTRY_READ, name, &fd, limit)?;
        if block.is_empty() {
            break;
        }
        data.extend(block);
        if data.len() > size {
            return Ok(Entry::Other);
        }
    }
    let after = guard.call(fstat, name, || os::fstat(fd.as_fd()))?;
    let named = guard.call(stat, name, || os::lstat_at(parent.as_fd(), raw))?;
    if data.len() != size
        || identity(&after) != identity(&before)
        || identity(&named) != identity(&before)
    {
        return Ok(Entry::Other);
    }
    let mode = if first.mode & 0o100 == 0 {
        "100644"
    } else {
        "100755"
    };
    Ok(Entry::Regular { mode, data })
}

fn length(stat: &os::Stat) -> usize {
    usize::try_from(stat.size).unwrap_or(0)
}

/// `os.read(fd, limit)`。
fn read(
    guard: &mut Guard<'_>,
    site: &'static str,
    name: &[u32],
    fd: &OwnedFd,
    limit: usize,
) -> Py<Vec<u8>> {
    let mut block = vec![0; limit];
    let count = guard.call(site, name, || os::read(fd.as_fd(), &mut block))?;
    block.truncate(count);
    Ok(block)
}

/// `os.path.abspath(path)` の、親の一覧と最後の名前。`..` は字面で畳む。
fn absolute(path: &[u32]) -> Py<(Cps, Cps)> {
    let mut whole = PyPath::new(path);
    if !whole.is_absolute() {
        let cwd = std::env::current_dir().map_err(|error| from_io(&error, None))?;
        whole = PyPath::new(&decode_fs(cwd.as_os_str().as_bytes())).join(path);
    }
    let parts = whole.parts();
    let mut names: Vec<&Cps> = Vec::new();
    for part in &parts[1..] {
        if *part == lit("..") {
            names.pop();
        } else {
            names.push(part);
        }
    }
    let name = names.pop().cloned().unwrap_or_default();
    let mut parent = parts[0].clone();
    for (index, part) in names.into_iter().enumerate() {
        if index > 0 {
            parent.push(0x2f);
        }
        parent.extend(part);
    }
    Ok((parent, name))
}

/// 旧版 `read_json_file`(409 行)。`label` は文に出す名前。
pub fn read_json_file(
    guard: &mut Guard<'_>,
    path: impl FnOnce() -> Py<Cps>,
    expected: &[u32],
    label: &str,
) -> Result<PyDict> {
    if expected.len() != 64 || !is_lower_hex(expected) {
        return Err(fail(&format!("{label}の SHA-256 の形でない")));
    }
    let depth = guard.depth + 1;
    let unreadable = |error: PyException| fail_from(&format!("{label}を読めない"), error);
    let (parent, name) = absolute(&path()?)?;
    let data = match json_bytes(guard, &parent, &name, label, depth) {
        Err(super::Failure::Py(error)) if error.is_instance("OSError") => {
            return Err(unreadable(error));
        }
        other => other?,
    };
    if sha_hex(&data) != to_string(expected) {
        let message = format!("{label}の SHA-256 が保持した値と合わない");
        return Err(fail(&message));
    }
    let context = PyCtx {
        depth,
        max_str_digits: guard.max_str_digits,
    };
    let value = decode_utf8(&data, false)
        .and_then(|text| loads_str(&text, Hooks::None, context))
        .map_err(|error| match error.type_name.as_str() {
            "UnicodeDecodeError" | "JSONDecodeError" => unreadable(error),
            _ => error.into(),
        })?;
    match value {
        PyValue::Dict(value) => Ok(value),
        _ => Err(fail(&format!("{label}の形が不正"))),
    }
}

fn json_bytes(
    guard: &mut Guard<'_>,
    parent: &[u32],
    name: &[u32],
    label: &str,
    depth: usize,
) -> Result<Vec<u8>> {
    let refused = |message: &str| Err(fail(&format!("{label}{message}")));
    let env = HostEnv::default();
    let cx = Cx {
        inject: &Plain,
        env: &env,
    };
    let parent = realpath(&cx, parent, depth)?;
    let site = sites::READ_JSON_OPEN;
    let raw = fs_bytes(&parent)?;
    let parent = guard.call(site, &parent, || open_directory(&raw))?;
    let raw = fs_bytes(name)?;
    let first = guard.call(sites::READ_JSON_STAT, name, || {
        os::lstat_at(parent.as_fd(), &raw)
    })?;
    if first.kind() != os::S_IFREG || first.size > guard.limits.json_bytes {
        return refused("が通常ファイルでない");
    }
    let fd = guard.call(site, name, || os::open_read_at(parent.as_fd(), &raw))?;
    let fstat = sites::READ_JSON_FSTAT;
    let before = guard.call(fstat, name, || os::fstat(fd.as_fd()))?;
    if identity(&before) != identity(&first) {
        return refused("が読取り前に変わった");
    }
    let size = length(&before);
    let mut data = Vec::new();
    if size > 0 {
        let limit = usize::try_from(guard.limits.json_bytes).unwrap_or(0) + 1;
        data = read(guard, sites::READ_JSON_READ, name, &fd, limit)?;
    }
    while data.len() < size {
        let limit = size - data.len() + 1;
        let more = read(guard, sites::READ_JSON_READ, name, &fd, limit)?;
        if more.is_empty() {
            break;
        }
        data.extend(more);
    }
    if data.len() != size
        || identity(&guard.call(fstat, name, || os::fstat(fd.as_fd()))?) != identity(&before)
    {
        return refused("の読取り中に変わった");
    }
    Ok(data)
}

/// 旧版 `str_list`(446 行)。
pub fn str_list(value: &PyDict, key: &str, label: &str) -> Result<Vec<Cps>> {
    let items = value.get_str(key).and_then(PyValue::as_list);
    items
        .and_then(|items| {
            let texts = items.iter().map(|item| as_text(item).map(<[u32]>::to_vec));
            texts.collect::<Option<Vec<Cps>>>()
        })
        .ok_or_else(|| fail(&format!("{label}の {key} の形が不正")))
}

/// git の blob の番号。
fn blob_id(algorithm: &str, data: &[u8]) -> String {
    let header = format!("blob {}\0", data.len());
    if algorithm == "sha1" {
        let mut sum = Sha1::new();
        sum.update(header.as_bytes());
        sum.update(data);
        return sum.finish();
    }
    sha_hex(&[header.as_bytes(), data].concat())
}

/// 旧版 `content_mismatches`(453 行)。作業ツリーのバイト列と HEAD の blob を、git の filter を通さずに比べる。
/// 機密のパス・`skip`・gitlink は開かない。
pub fn content_mismatches(
    guard: &mut Guard<'_>,
    head: &str,
    patterns: &[Cps],
    skip: &HashSet<Cps>,
) -> Result<Vec<Cps>> {
    let entries = tree_entries(guard, head)?;
    let format = super::child::git(guard, &[], &["rev-parse", "--show-object-format"])?;
    let algorithm = stripped(&format)?;
    if !matches!(algorithm.as_str(), "sha1" | "sha256") {
        return Err(fail("object format を確認できない"));
    }
    let secret = excluded_paths(guard, entries.keys().cloned(), patterns)?;
    let mut bad = Vec::new();
    for (path, entry) in entries {
        if secret.contains(&path) || skip.contains(&path) || entry.mode == "160000" {
            continue;
        }
        let same = match read_entry(guard, &path)? {
            Entry::Regular { mode, data } => {
                mode == entry.mode && blob_id(&algorithm, &data) == entry.oid
            }
            Entry::Symlink(data) => {
                entry.mode == "120000" && blob_id(&algorithm, &data) == entry.oid
            }
            Entry::Missing | Entry::Other => false,
        };
        if !same {
            bad.push(path);
        }
    }
    Ok(bad)
}

/// `f"refs/heads/{branch}"`。
pub fn branch_ref(branch: &[u32]) -> Cps {
    concat(&[&lit("refs/heads/"), branch])
}

#[cfg(test)]
mod tests {
    use super::super::inject::Phase;
    use super::super::testing::{Once, Scratch, message, strings, unexpected};
    use super::*;
    use crate::commands::environment_guard::pystr::cps;
    use std::os::unix::fs::{PermissionsExt, symlink};

    fn entry(guard: &mut Guard<'_>, name: &str) -> Entry {
        read_entry(guard, &cps(name)).unwrap()
    }

    #[test]
    fn only_regular_files_and_links_are_read() {
        let dir = Scratch::new();
        let repo = dir.repo();
        std::fs::create_dir(repo.join("d")).unwrap();
        std::fs::write(repo.join("d/f"), b"x\r\n").unwrap();
        std::fs::write(repo.join("run"), b"").unwrap();
        // 実行できるかは、持ち主の印だけで決まる。
        std::fs::set_permissions(repo.join("run"), PermissionsExt::from_mode(0o700)).unwrap();
        std::fs::set_permissions(repo.join("d/f"), PermissionsExt::from_mode(0o611)).unwrap();
        symlink("d", repo.join("link")).unwrap();
        dev_workflow_platform::implement_guard::make_fifo(
            repo.join("fifo").as_os_str().as_bytes(),
            0o600,
        )
        .unwrap();
        let mut guard = dir.guard();
        let regular = |mode, data: &[u8]| Entry::Regular {
            mode,
            data: data.to_vec(),
        };
        for (name, expected) in [
            ("d/f", regular("100644", b"x\r\n")),
            ("run", regular("100755", b"")),
            ("link", Entry::Symlink(b"d".to_vec())),
            // 親がリンクか、通常ファイル。
            ("link/f", Entry::Other),
            ("run/f", Entry::Other),
            ("d", Entry::Other),
            ("fifo", Entry::Other),
            ("none", Entry::Missing),
            ("none/f", Entry::Missing),
        ] {
            assert_eq!(entry(&mut guard, name), expected, "{name}");
        }
        guard.limits.file_bytes = 3;
        assert_eq!(entry(&mut guard, "d/f"), regular("100644", b"x\r\n"));
        guard.limits.file_bytes = 2;
        assert_eq!(entry(&mut guard, "d/f"), Entry::Other);
    }

    /// 古い時刻のファイル。作った直後の書き直しでも、時刻が必ず変わる。
    fn old_file(path: &std::path::Path, data: &[u8]) {
        std::fs::write(path, data).unwrap();
        let file = std::fs::File::options().write(true).open(path).unwrap();
        file.set_modified(std::time::UNIX_EPOCH).unwrap();
    }

    /// `name` を読む途中の地点で `act` を 1 回だけ動かした結果。
    fn changed(site: &'static str, phase: Phase, n: u32, act: fn(&std::path::Path)) -> Entry {
        let dir = Scratch::new();
        let path = dir.repo().join("f");
        old_file(&path, b"abc");
        let mut guard = dir.guard();
        guard.inject = Box::new(Once {
            site,
            phase,
            n,
            act: move || {
                act(&path);
                None
            },
        });
        entry(&mut guard, "f")
    }

    #[test]
    fn a_change_during_the_read_is_not_accepted() {
        use sites::*;
        let grow = |path: &std::path::Path| std::fs::write(path, b"abcd").unwrap();
        let shrink = |path: &std::path::Path| std::fs::write(path, b"a").unwrap();
        let link = |path: &std::path::Path| {
            std::fs::remove_file(path).unwrap();
            symlink("/etc/passwd", path).unwrap();
        };
        let replace = |path: &std::path::Path| {
            let other = path.with_extension("new");
            std::fs::write(&other, b"abc").unwrap();
            std::fs::rename(other, path).unwrap();
        };
        let (before, after) = (Phase::Before, Phase::After);
        for (index, found) in [
            changed(READ_ENTRY_STAT, after, 1, grow),
            changed(READ_ENTRY_STAT, after, 1, link),
            changed(READ_ENTRY_STAT, after, 1, replace),
            changed(READ_ENTRY_FSTAT, after, 1, grow),
            changed(READ_ENTRY_FSTAT, after, 1, shrink),
            changed(READ_ENTRY_READ, after, 2, grow),
            // 同じ大きさのまま書き直した物は、時刻で分かる。
            changed(READ_ENTRY_READ, after, 1, |path| {
                std::fs::write(path, b"xyz").unwrap()
            }),
            changed(READ_ENTRY_FSTAT, after, 2, replace),
            changed(READ_ENTRY_FSTAT, after, 2, link),
        ]
        .into_iter()
        .enumerate()
        {
            assert_eq!(found, Entry::Other, "{index}");
        }
        let gone = |path: &std::path::Path| std::fs::remove_file(path).unwrap();
        assert_eq!(changed(READ_ENTRY_STAT, before, 1, gone), Entry::Missing);
        assert_eq!(changed(READ_ENTRY_STAT, after, 1, gone), Entry::Other);
        assert_eq!(changed(READ_ENTRY_STAT, before, 2, gone), Entry::Other);
    }

    #[test]
    fn paths_are_folded_as_text() {
        let shown = |path: &str| {
            let (parent, name) = absolute(&cps(path)).unwrap();
            (to_string(&parent), to_string(&name))
        };
        let pair = |parent: &str, name: &str| (parent.to_owned(), name.to_owned());
        assert_eq!(shown("/a/b/../c/./d"), pair("/a/c", "d"));
        assert_eq!(shown("/../a"), pair("/", "a"));
        assert_eq!(shown("//a/b"), pair("//a", "b"));
        assert_eq!(shown("/a/.."), pair("/", ""));
        assert_eq!(shown("/a/b/"), pair("/a", "b"));
        let cwd = std::env::current_dir().unwrap().display().to_string();
        assert_eq!(shown("x"), pair(&cwd, "x"));
    }

    fn json(guard: &mut Guard<'_>, path: &std::path::Path, digest: &str) -> Result<PyDict> {
        let path = cps(path.to_str().unwrap());
        read_json_file(guard, || Ok(path), &cps(digest), "x")
    }

    #[test]
    fn a_json_file_must_be_the_expected_regular_file() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        let path = dir.0.join("j");
        let mut read = |raw: &[u8]| {
            std::fs::write(&path, raw).unwrap();
            json(&mut guard, &path, &sha_hex(raw))
        };
        assert_eq!(read(b"{\"a\": 1}").unwrap().len(), 1);
        for raw in [&b""[..], b"{", b"\xff", b"\xef\xbb\xbf{}", b"nan"] {
            assert_eq!(message(read(raw)), "xを読めない", "{raw:?}");
        }
        assert_eq!(message(read(b"[]")), "xの形が不正");
        let digits = format!("{{\"a\": {}}}", "1".repeat(4301));
        assert_eq!(unexpected(read(digits.as_bytes())), "ValueError");

        std::fs::write(&path, b"{}").unwrap();
        let good = sha_hex(b"{}");
        for digest in ["", &good[1..], &good.to_uppercase()] {
            assert_eq!(
                message(json(&mut guard, &path, digest)),
                "xの SHA-256 の形でない"
            );
        }
        let other = message(json(&mut guard, &path, &sha_hex(b"")));
        assert_eq!(other, "xの SHA-256 が保持した値と合わない");
        let link = dir.0.join("link");
        symlink("j", &link).unwrap();
        assert_eq!(
            message(json(&mut guard, &link, &good)),
            "xが通常ファイルでない"
        );
        assert_eq!(
            message(json(&mut guard, &dir.0.join("none"), &good)),
            "xを読めない"
        );
        // 親のリンクはたどる。
        symlink(".", dir.0.join("parent")).unwrap();
        json(&mut guard, &dir.0.join("parent/j"), &good).unwrap();
        guard.limits.json_bytes = 2;
        json(&mut guard, &path, &good).unwrap();
        guard.limits.json_bytes = 1;
        assert_eq!(
            message(json(&mut guard, &path, &good)),
            "xが通常ファイルでない"
        );
    }

    #[test]
    fn deep_json_is_a_recursion_error() {
        // 製品の経路と同じ大きさのスタックで動かす。
        let body = || {
            let dir = Scratch::new();
            let path = dir.0.join("j");
            let read = |depth: usize| {
                let raw = "[".repeat(depth) + &"]".repeat(depth);
                std::fs::write(&path, &raw).unwrap();
                json(&mut dir.guard(), &path, &sha_hex(raw.as_bytes()))
            };
            assert_eq!(message(read(900)), "xの形が不正");
            assert_eq!(unexpected(read(2000)), "RecursionError");
        };
        let thread = std::thread::Builder::new().stack_size(128 * 1024 * 1024);
        thread.spawn(body).unwrap().join().unwrap();
    }

    #[test]
    fn a_json_file_that_changes_during_the_read_is_refused() {
        use sites::{READ_JSON_FSTAT, READ_JSON_READ, READ_JSON_STAT};
        for (site, n, text, expected) in [
            (READ_JSON_STAT, 1, "{ }", "xが読取り前に変わった"),
            (READ_JSON_FSTAT, 1, "{   }", "xの読取り中に変わった"),
            (READ_JSON_FSTAT, 1, "", "xの読取り中に変わった"),
            (READ_JSON_READ, 1, "[]", "xの読取り中に変わった"),
        ] {
            let dir = Scratch::new();
            let path = dir.0.join("j");
            old_file(&path, b"{}");
            let mut guard = dir.guard();
            let changed = path.clone();
            guard.inject = Box::new(Once {
                site,
                phase: Phase::After,
                n,
                act: move || {
                    std::fs::write(&changed, text).unwrap();
                    None
                },
            });
            let found = json(&mut guard, &path, &sha_hex(b"{}"));
            assert_eq!(message(found), expected, "{site} {text:?}");
        }
    }

    #[test]
    fn lists_must_hold_only_strings() {
        let context = PyCtx::new(1);
        let text = r#"{"good": ["a", "\ud800"], "mixed": ["a", 1], "text": "a"}"#;
        let value = loads_str(&cps(text), Hooks::None, context).unwrap();
        let value = value.as_dict().unwrap();
        let good = str_list(value, "good", "x").unwrap();
        assert_eq!(good, [cps("a"), vec![0xd800]]);
        for key in ["mixed", "text", "none"] {
            let found = message(str_list(value, key, "x"));
            assert_eq!(found, format!("xの {key} の形が不正"));
        }
    }

    #[test]
    fn blob_numbers_match_git() {
        let dir = Scratch::with_repository();
        for data in [vec![], b"one\n".to_vec(), vec![b'x'; 70_000]] {
            let found = dir.git_input(&["hash-object", "--stdin"], &data);
            assert_eq!(blob_id("sha1", &data), found);
        }
        let other = Scratch::new();
        other.git(&["init", "-q", "--object-format=sha256"]);
        let found = other.git_input(&["hash-object", "--stdin"], b"one\n");
        assert_eq!(blob_id("sha256", b"one\n"), found);
    }

    #[test]
    fn contents_are_compared_without_opening_the_excluded_paths() {
        let dir = Scratch::with_repository();
        dir.commit(&[
            ("a", "a\n"),
            ("b", "b\n"),
            ("key.secret", "s\n"),
            ("skip", "k\n"),
        ]);
        for name in ["a", "key.secret", "skip"] {
            std::fs::write(dir.repo().join(name), "changed\n").unwrap();
        }
        let mut guard = dir.guard();
        // 開いた回数(`b` と `source.txt` と `a` の 3 回)より多く開けば止まる。
        guard.inject = Box::new(Once {
            site: sites::READ_ENTRY_OPEN,
            phase: Phase::Before,
            n: 4,
            act: || panic!("除いたパスを開いた"),
        });
        let skip = HashSet::from([cps("skip")]);
        let patterns = [cps("secret$")];
        let bad = content_mismatches(&mut guard, "HEAD", &patterns, &skip).unwrap();
        assert_eq!(strings(&bad), ["a"]);
    }
}
