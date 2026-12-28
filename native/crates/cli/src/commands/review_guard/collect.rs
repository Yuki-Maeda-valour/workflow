//! 対象の集合: 作業ツリー・index・tree・無視の規則・品質入口(旧版 265〜477・615〜622・687〜720 行)。
//!
//! `git` と `grep` を起動する順は、旧版と同じにする(比較器が、順と引数と本文を比べる)。
use super::child::{decode_path, excluded_paths, git, nul_fields, state_paths};
use super::files::{os_failure, read_regular, regular, safe_lstat, safe_readlink, sorted_names};
use super::inject::sites;
use super::paths::{absolute, exists, is_symlink, public_path, rel_path};
use super::state::{guard_error_with, item as value_item, join_value};
use super::{Cps, Guard, TASK_PREFIXES, caused, guard_error};
use crate::commands::environment_guard::dispatch::{NoUsers, PlatformUsers};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{
    as_text, concat, ends_with, lit, sha_hex, starts_with, text, text_of,
};
use crate::commands::environment_guard::pypath::{PyPath, UserLookup, expanduser};
use crate::commands::environment_guard::pystr::{decode_fs, strip};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_platform::environment_guard as os;
use std::collections::{BTreeSet, HashSet};

/// 集合の 1 件。`path` は並べ替えと照合に使い、`fields` は記録に残す辞書(`path` を含む)。
#[derive(Clone, Debug)]
pub struct Entry {
    pub path: Cps,
    pub fields: PyDict,
}

impl Entry {
    fn new(path: Cps) -> Self {
        let mut fields = PyDict::new();
        fields.insert_str("path", text(path.clone()));
        Self { path, fields }
    }

    fn set(&mut self, key: &str, value: Cps) {
        self.fields.insert_str(key, text(value));
    }

    fn is(&self, key: &str, value: &str) -> bool {
        self.fields
            .get_str(key)
            .is_some_and(|found| found.py_eq(&PyValue::from(value)))
    }
}

/// 公開してよい一覧と、機密の指定に当たった一覧。
pub type Split = (Vec<Entry>, Vec<Entry>);

pub fn entries_value(entries: Vec<Entry>) -> PyValue {
    PyValue::List(
        entries
            .into_iter()
            .map(|entry| PyValue::Dict(entry.fields))
            .collect(),
    )
}

fn sort_by_path(entries: &mut [Entry]) {
    entries.sort_by(|a, b| a.path.cmp(&b.path));
}

/// `output.decode().strip()`。
pub fn line(output: &[u8]) -> Result<Cps, PyException> {
    Ok(strip(&decode_utf8(output, false)?).to_vec())
}

/// `git hash-object --stdin`。
fn blob_oid(guard: &mut Guard<'_>, root: &PyPath, body: &[u8]) -> Result<Cps, PyException> {
    line(&git(
        guard,
        root,
        &["hash-object", "--stdin"],
        Some(body),
        false,
    )?)
}

/// 旧版 `entry`(265 行)。`secret` なら、中身を読まない。
fn entry(
    guard: &mut Guard<'_>,
    path: &PyPath,
    root: &PyPath,
    secret: bool,
) -> Result<Entry, PyException> {
    let info = safe_lstat(guard, path)
        .map_err(|error| os_failure("作業ツリーの path を検査できない", error))?;
    let mut found = Entry::new(rel_path(root, path, "作業ツリー")?);
    found.set("mode", lit(&format!("0o{:o}", info.mode & 0o7777)));
    match info.kind() {
        os::S_IFREG => {
            found.set("kind", lit("file"));
            if !secret {
                let body = read_regular(guard, path, "作業ツリーの通常ファイル")?;
                found.set("sha256", lit(&sha_hex(&body)));
                let oid = blob_oid(guard, root, &body)?;
                found.set("oid", oid);
            }
        }
        os::S_IFLNK => {
            found.set("kind", lit("symlink"));
            if !secret {
                let link = safe_readlink(guard, path)
                    .map_err(|error| os_failure("symlink を読めない", error))?;
                found.set("link", decode_fs(&link));
                let oid = blob_oid(guard, root, &link)?;
                found.set("oid", oid);
            }
        }
        os::S_IFDIR => found.set("kind", lit("dir")),
        _ => {
            return Err(guard_error_with(
                "FIFO・device・socket を review 集合に含められない: ",
                &found.path,
            ));
        }
    }
    Ok(found)
}

/// 記録された gitlink(別のリポジトリの commit を指す index の項目)。
struct Gitlink {
    path: Cps,
    /// 機密の指定に当たる物は `None`。
    oid: Option<PyValue>,
}

fn gitlinks(index: &Split) -> Vec<Gitlink> {
    let mut found: Vec<Gitlink> = Vec::new();
    for item in index.0.iter().chain(&index.1) {
        if !item.is("mode", "160000") {
            continue;
        }
        let oid = item.fields.get_str("oid").cloned();
        // 同じパスが 2 度あれば、旧版の辞書と同じく、最初の位置のまま後の値にする。
        match found.iter_mut().find(|link| link.path == item.path) {
            Some(link) => link.oid = oid,
            None => found.push(Gitlink {
                path: item.path.clone(),
                oid,
            }),
        }
    }
    found
}

fn missing_oid() -> PyException {
    PyException::new("KeyError", "'oid'")
}

/// 旧版 `walk`(293 行)。
pub fn walk(guard: &mut Guard<'_>, root: &PyPath, patterns: &[Cps]) -> Result<Split, PyException> {
    guard.through(sites::WALK, None, |guard| {
        let listed_ignored = untracked(guard, root, true)?;
        let ignored: HashSet<Cps> = ignored_from(guard, &listed_ignored)?.into_iter().collect();
        // `<フォルダ>/` の 1 行で出る入れ子のリポジトリ(worktree を含む)。中身はこの commit に入らない。
        let listed = untracked(guard, root, false)?;
        let nested = nested_repositories(guard, &[&listed, &listed_ignored])?;
        let links = gitlinks(&git_index(guard, root, patterns)?);
        let link_paths: HashSet<Cps> = links.iter().map(|link| link.path.clone()).collect();
        let found = visit(guard, root, &nested, &link_paths)?;

        let names: Vec<Cps> = found.iter().map(|(_, rel)| rel.clone()).collect();
        let secrets = excluded_paths(guard, &names, patterns)?;
        let states = state_paths(guard, &names)?;
        let (mut result, mut excluded) = (Vec::new(), Vec::new());
        for (path, rel) in &found {
            // `reviews` などは、この道具自身の記録も置かれる。対象の集合に入れない。
            if states.contains(rel) {
                continue;
            }
            let secret = secrets.contains(rel);
            let name = path.name();
            let hidden =
                ignored.contains(rel) && name != lit(".gitignore") && name != lit(".gitattributes");
            let mut item = entry(guard, path, root, secret || hidden)?;
            if hidden && !secret {
                item.fields.insert_str("ignored", PyValue::from(true));
            }
            if let Some(link) = links.iter().find(|link| link.path == *rel) {
                if !item.is("kind", "dir") {
                    return Err(guard_error("gitlink の作業パスがディレクトリでない"));
                }
                item.set("kind", lit("gitlink"));
                if !secret {
                    let oid = if exists(guard, &path.join(&lit(".git")))? {
                        text(line(&git(
                            guard,
                            path,
                            &["rev-parse", "HEAD"],
                            None,
                            false,
                        )?)?)
                    } else {
                        link.oid.clone().ok_or_else(missing_oid)?
                    };
                    item.fields.insert_str("oid", oid);
                }
            }
            if secret {
                excluded.push(item);
            } else {
                result.push(item);
            }
        }
        let present: HashSet<&Cps> = names.iter().collect();
        for link in links.iter().filter(|link| !present.contains(&link.path)) {
            let secret =
                !excluded_paths(guard, std::slice::from_ref(&link.path), patterns)?.is_empty();
            let mut value = Entry::new(link.path.clone());
            value.set("kind", lit("gitlink"));
            value.set("mode", lit("0o755"));
            if secret {
                excluded.push(value);
            } else {
                let oid = link.oid.clone().ok_or_else(missing_oid)?;
                value.fields.insert_str("oid", oid);
                result.push(value);
            }
        }
        sort_by_path(&mut result);
        sort_by_path(&mut excluded);
        Ok((result, excluded))
    })
}

/// 作業ツリーを上からたどる。戻り値は、見つけた順のパスと、管理ルートからの相対の名前。
fn visit(
    guard: &mut Guard<'_>,
    root: &PyPath,
    nested: &HashSet<Cps>,
    links: &HashSet<Cps>,
) -> Result<Vec<(PyPath, Cps)>, PyException> {
    let mut found = Vec::new();
    let mut stack = vec![root.clone()];
    while let Some(current) = stack.pop() {
        let children = sorted_names(guard, sites::WALK_SCANDIR, &current)
            .map_err(|error| os_failure("作業ツリーを走査できない", error))?;
        for child in children.into_iter().rev() {
            // git は `.git` を含むパスを commit に入れない。どの深さの `.git` も記録せず、中へも入らない。
            if child == lit(".git") {
                continue;
            }
            let path = current.join(&child);
            let info = safe_lstat(guard, &path)?;
            let rel = rel_path(root, &path, "走査")?;
            let enter = info.kind() == os::S_IFDIR && !links.contains(&rel);
            // 入れ子のリポジトリは、記録もしない。
            if enter && nested.contains(&rel) {
                continue;
            }
            found.push((path.clone(), rel.clone()));
            if enter && state_paths(guard, &[concat(&[&rel, &lit("/")])])?.is_empty() {
                stack.push(path);
            }
        }
    }
    Ok(found)
}

/// `raw.split(b"\t", 1)` と `left.split()` の 3 列。形が違えば、旧版の `ValueError` と同じ文の誤り。
fn columns<'a>(raw: &'a [u8], message: &str) -> Result<([&'a [u8]; 3], &'a [u8]), PyException> {
    let failed = |text: &str| caused(message, PyException::value_error(text));
    let Some(tab) = raw.iter().position(|&byte| byte == b'\t') else {
        return Err(failed("not enough values to unpack (expected 2, got 1)"));
    };
    let fields: Vec<&[u8]> = raw[..tab]
        .split(|byte| matches!(byte, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c))
        .filter(|field| !field.is_empty())
        .collect();
    let count = fields.len();
    let fields = <[&[u8]; 3]>::try_from(fields).map_err(|_| {
        failed(&if count < 3 {
            format!("not enough values to unpack (expected 3, got {count})")
        } else {
            "too many values to unpack (expected 3)".to_owned()
        })
    })?;
    Ok((fields, &raw[tab + 1..]))
}

/// index か tree の一覧を読み、機密の指定に当たる物を分ける。`names` は左の 3 列の欄の名前。
fn listed(
    guard: &mut Guard<'_>,
    output: &[u8],
    names: [&str; 3],
    message: &str,
    patterns: &[Cps],
) -> Result<Split, PyException> {
    let mut items = Vec::new();
    for raw in output
        .split(|&byte| byte == 0)
        .filter(|raw| !raw.is_empty())
    {
        let (fields, name) = columns(raw, message)?;
        let mut item = Entry::new(decode_path(name)?);
        for (key, value) in names.iter().zip(fields) {
            item.set(key, decode_utf8(value, false)?);
        }
        items.push(item);
    }
    let paths: Vec<Cps> = items.iter().map(|item| item.path.clone()).collect();
    let secrets = excluded_paths(guard, &paths, patterns)?;
    let (mut entries, mut excluded) = (Vec::new(), Vec::new());
    for item in items {
        if !secrets.contains(&item.path) {
            entries.push(item);
            continue;
        }
        // 中身は読まず、表示にも出さない。Git にすでにある番号だけを、内部の比べのために残す。
        let mut hidden = Entry::new(item.path.clone());
        for key in names {
            let kept = if key == "oid" { "_guard_oid" } else { key };
            let value = item.fields.get_str(key).cloned().unwrap_or(PyValue::None);
            hidden.fields.insert_str(kept, value);
        }
        excluded.push(hidden);
    }
    Ok((entries, excluded))
}

/// 旧版 `git_index`(362 行)。
pub fn git_index(
    guard: &mut Guard<'_>,
    cwd: &PyPath,
    patterns: &[Cps],
) -> Result<Split, PyException> {
    guard.through(sites::GIT_INDEX, None, |guard| {
        let output = git(guard, cwd, &["ls-files", "--stage", "-z"], None, false)?;
        let names = ["mode", "oid", "stage"];
        let mut split = listed(guard, &output, names, "index 出力を読めない", patterns)?;
        let stage = |item: &Entry| {
            item.fields
                .get_str("stage")
                .and_then(as_text)
                .map(<[u32]>::to_vec)
        };
        for part in [&mut split.0, &mut split.1] {
            part.sort_by_cached_key(|item| (item.path.clone(), stage(item)));
        }
        Ok(split)
    })
}

/// 旧版 `tree`(388 行)。
pub fn tree(
    guard: &mut Guard<'_>,
    cwd: &PyPath,
    reference: &str,
    patterns: &[Cps],
) -> Result<Split, PyException> {
    guard.through(sites::TREE, None, |guard| {
        let output = git(guard, cwd, &["ls-tree", "-r", "-z", reference], None, false)?;
        let names = ["mode", "kind", "oid"];
        let mut split = listed(guard, &output, names, "tree 出力を読めない", patterns)?;
        sort_by_path(&mut split.0);
        sort_by_path(&mut split.1);
        Ok(split)
    })
}

/// 旧版 `untracked`(414 行)。中に `.git` を持つ追跡していないフォルダは、末尾が `/` の 1 行で出る。
pub fn untracked(
    guard: &mut Guard<'_>,
    cwd: &PyPath,
    ignored_files: bool,
) -> Result<Vec<Cps>, PyException> {
    let mut args = vec!["ls-files", "-o"];
    if ignored_files {
        args.push("--ignored");
    }
    args.extend(["--exclude-standard", "-z"]);
    let output = git(guard, cwd, &args, None, false)?;
    nul_fields(&output)?.into_iter().map(decode_path).collect()
}

/// 旧版 `ignored_from`(424 行)。
fn ignored_from(guard: &mut Guard<'_>, listed: &[Cps]) -> Result<Vec<Cps>, PyException> {
    // 末尾が `/` の行は入れ子のリポジトリなので、無視されたファイルに数えない。
    let paths: Vec<Cps> = listed
        .iter()
        .filter(|path| !ends_with(path, "/"))
        .cloned()
        .collect();
    let states = state_paths(guard, &paths)?;
    let mut kept: Vec<Cps> = paths
        .into_iter()
        .filter(|path| !states.contains(path))
        .collect();
    kept.sort_unstable();
    Ok(kept)
}

/// 旧版 `ignored`(432 行)。
pub fn ignored(guard: &mut Guard<'_>, cwd: &PyPath) -> Result<Vec<Cps>, PyException> {
    let listed = untracked(guard, cwd, true)?;
    ignored_from(guard, &listed)
}

/// 旧版 `nested_repositories`(436 行)。
fn nested_repositories(
    guard: &mut Guard<'_>,
    listings: &[&[Cps]],
) -> Result<HashSet<Cps>, PyException> {
    let names: BTreeSet<Cps> = listings
        .iter()
        .flat_map(|listed| listed.iter())
        .filter(|path| ends_with(path, "/"))
        .map(|path| path[..path.len() - 1].to_vec())
        .collect();
    let names: Vec<Cps> = names.into_iter().collect();
    let states = state_paths(guard, &names)?;
    Ok(names
        .into_iter()
        .filter(|name| !states.contains(name))
        .collect())
}

/// `path == name or path.endswith("/" + name)`。
fn named(path: &[u32], name: &str) -> bool {
    path == lit(name) || ends_with(path, &format!("/{name}"))
}

/// 旧版 `control_files`(443 行)。
pub fn control_files(worktree: &[Entry], excluded: &[Entry]) -> Result<Vec<Entry>, PyException> {
    if excluded.iter().any(|item| named(&item.path, ".gitignore")) {
        return Err(guard_error(
            "機密除外が .gitignore を隠すため ignore 規則を照合できない",
        ));
    }
    Ok(worktree
        .iter()
        .filter(|item| named(&item.path, ".gitignore") || named(&item.path, ".gitattributes"))
        .cloned()
        .collect())
}

/// 旧版 `task_files`(453 行)。
pub fn task_files(
    guard: &mut Guard<'_>,
    task: &PyPath,
    root: &PyPath,
    patterns: &[Cps],
) -> Result<Vec<Entry>, PyException> {
    guard.through(sites::TASK_FILES, None, |guard| {
        let parent = match guard.task_source.clone() {
            Some(source) if matches!(source.task_dir, PyValue::None) => return Ok(Vec::new()),
            Some(source) => join_value(root, &source.task_dir)?,
            None => task.parent(),
        };
        let label = "状態名 task MD";
        let names = sorted_names(guard, sites::TASK_FILES_SCANDIR, &parent)
            .map_err(|error| os_failure("task_dir を読めない", error))?;
        let mut candidates = Vec::new();
        for name in names {
            let state = TASK_PREFIXES
                .iter()
                .any(|prefix| starts_with(&name, prefix));
            if state && ends_with(&name, ".md") {
                let path = parent.join(&name);
                let rel = rel_path(root, &path, label)?;
                candidates.push((path, rel));
            }
        }
        let rels: Vec<Cps> = candidates.iter().map(|(_, rel)| rel.clone()).collect();
        let secrets = excluded_paths(guard, &rels, patterns)?;
        let mut result = Vec::with_capacity(candidates.len());
        for (path, rel) in candidates {
            if secrets.contains(&rel) {
                return Err(guard_error("機密除外が状態名 task MD を隠す"));
            }
            regular(guard, &path, label)?;
            result.push(entry(guard, &path, root, false)?);
        }
        Ok(result)
    })
}

/// 旧 `Path.home()`。引けなければ、旧版が捕まえない `RuntimeError`。無視の規則が「無い」とみなして進まない。
fn home(guard: &Guard<'_>) -> Result<PyPath, PyException> {
    let users: &dyn UserLookup = if guard.inject.no_passwd() {
        &NoUsers
    } else {
        &PlatformUsers
    };
    let set = guard.environ.get(b"HOME").map(decode_fs);
    let found = expanduser(&lit("~"), set.as_deref(), users)?;
    if starts_with(&found, "~") {
        return Err(PyException::new(
            "RuntimeError",
            "ホームの場所が分からない。`HOME` を設定すれば進める",
        ));
    }
    Ok(PyPath::new(&found))
}

/// 旧版 `external_ignore`(615 行)。
pub fn external_ignore(
    guard: &mut Guard<'_>,
    root: &PyPath,
    patterns: &[Cps],
) -> Result<PyValue, PyException> {
    guard.through(sites::EXTERNAL_IGNORE, None, |guard| {
        let args = ["rev-parse", "--git-path", "info/exclude"];
        let output = git(guard, root, &args, None, false)?;
        // `Path / 絶対パス` は後ろに置き換わる。
        let info = root.join(&path_text(strip(&decode_fs(&output))));
        let args = ["config", "--path", "--get", "core.excludesFile"];
        let output = git(guard, root, &args, None, true)?;
        let configured = strip(&decode_fs(&output)).to_vec();
        // `XDG_CONFIG_HOME` があっても、先にホームを引く。
        let fallback = home(guard)?.join(&lit(".config"));
        let base = guard
            .environ
            .get(b"XDG_CONFIG_HOME")
            .map_or(fallback, |value| PyPath::new(&decode_fs(value)));
        let (kind, global) = if configured.is_empty() {
            ("global-default", base.join(&lit("git/ignore")))
        } else {
            ("core.excludesFile", PyPath::new(&configured))
        };
        let global = root.join(&path_text(&global.to_cps()));
        let mut result = Vec::with_capacity(2);
        for (kind, path) in [("info/exclude", info), (kind, global)] {
            let label = "ignore 規則";
            public_path(guard, root, &path, &patterns[1..], label)?;
            let mut item = PyDict::new();
            item.insert_str("source", text_of(kind));
            item.insert_str("path", text(absolute(&path)?.to_cps()));
            let sum = if exists(guard, &path)? || is_symlink(guard, &path)? {
                text_of(&sha_hex(&read_regular(guard, &path, label)?))
            } else {
                PyValue::None
            };
            item.insert_str("sha256", sum);
            result.push(PyValue::Dict(item));
        }
        Ok(PyValue::List(result))
    })
}

/// `str(Path(value))`。
fn path_text(value: &[u32]) -> Cps {
    PyPath::new(value).to_cps()
}

/// 品質入口とみなすファイルの名前(旧版 689 行)。
const QUALITY_NAMES: [&str; 14] = [
    "package.json",
    "pyproject.toml",
    "Makefile",
    "makefile",
    "tox.ini",
    "pytest.ini",
    "setup.cfg",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Rakefile",
    "Gemfile",
    "project-profile.yml",
];
const QUALITY_PARTS: [&str; 5] = ["test", "tests", "scripts", "__tests__", ".github"];
/// `re.search(r"(test|spec|selftest|validate|check|lint)", name, re.I)` の語。`selftest` は `test` に含まれる。
const QUALITY_WORDS: [&str; 5] = ["test", "spec", "validate", "check", "lint"];

/// 旧 `re.I` で ASCII の小文字と一致する字を、その小文字にする。ASCII の外では 4 字だけが当たる。
fn folded(name: &[u32]) -> String {
    name.iter()
        .map(|&c| match char::from_u32(c) {
            Some('\u{17f}') => 's',
            Some('\u{130}' | '\u{131}') => 'i',
            Some('\u{212a}') => 'k',
            Some(c) => c.to_ascii_lowercase(),
            None => '\u{fffd}',
        })
        .collect()
}

fn is_quality_path(path: &[u32]) -> bool {
    let path = PyPath::new(path);
    let name = path.name();
    let shown = folded(&name);
    QUALITY_NAMES.iter().any(|known| name == lit(known))
        || QUALITY_PARTS.iter().any(|part| path.has_part(&lit(part)))
        || QUALITY_WORDS.iter().any(|word| shown.contains(word))
}

/// 旧版 `quality_inventory`(687 行)。静的な入口の一覧。動的な読み込みの網羅は主張しない。
pub fn quality_inventory(
    guard: &mut Guard<'_>,
    root: &PyPath,
    data: &PyDict,
    explicit: &[Cps],
    patterns: &[Cps],
) -> Result<PyDict, PyException> {
    let worktree = super::state::get(data, "worktree")?
        .as_list()
        .unwrap_or_default();
    let mut selected: BTreeSet<Cps> = BTreeSet::new();
    let mut files = std::collections::HashMap::new();
    for item in worktree {
        let path = as_text(value_item(item, "path")?).unwrap_or_default();
        if is_quality_path(path) && value_item(item, "kind")?.py_ne(&PyValue::from("dir")) {
            selected.insert(path.to_vec());
        }
        files.insert(path, item);
    }
    for value in explicit {
        let path = absolute(&PyPath::new(value))?;
        public_path(guard, root, &path, patterns, "品質入口")?;
        selected.insert(rel_path(root, &path, "品質入口")?);
    }
    let mut result = PyDict::new();
    for name in selected {
        let found = files
            .get(&name[..])
            .map_or(PyValue::None, |item| (*item).clone());
        result.insert(text(name), found)?;
    }
    Ok(result)
}

/// 旧版 `changes`(707 行)。
pub fn changes(before: &PyDict, after: &PyDict) -> Result<PyValue, PyException> {
    let mut names = Vec::with_capacity(before.len() + after.len());
    for key in before.keys().chain(after.keys()) {
        names.push(as_text(key).ok_or_else(|| {
            PyException::type_error("'<' not supported between instances of different types")
        })?);
    }
    names.sort_unstable();
    names.dedup();
    let mut result = Vec::new();
    for name in names {
        let name = text(name.to_vec());
        let value = |data: &PyDict| -> Result<PyValue, PyException> {
            Ok(data.get(&name)?.cloned().unwrap_or(PyValue::None))
        };
        let (old, new) = (value(before)?, value(after)?);
        if old.py_eq(&new) {
            continue;
        }
        let mut item = PyDict::new();
        item.insert_str("path", name);
        item.insert_str("before", old);
        item.insert_str("after", new);
        result.push(PyValue::Dict(item));
    }
    Ok(PyValue::List(result))
}

#[cfg(test)]
mod tests {
    use super::super::child::compile_excludes;
    use super::super::testing::{Scratch, message, pypath};
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn names(entries: &[Entry]) -> Vec<String> {
        entries.iter().map(|entry| to_string(&entry.path)).collect()
    }

    fn shown(entry: &Entry, key: &str) -> Option<String> {
        entry.fields.get_str(key).map(|value| match value {
            PyValue::Bool(value) => value.to_string(),
            value => to_string(as_text(value).unwrap()),
        })
    }

    fn setup(dir: &Scratch, secret: &str) -> (Guard<'static>, PyPath, Vec<Cps>) {
        let mut guard = dir.guard();
        let patterns = compile_excludes(&mut guard, &[text_of(secret)]).unwrap();
        (guard, dir.path("repo"), patterns)
    }

    #[test]
    fn the_worktree_records_contents_but_never_secret_or_ignored_ones() {
        let dir = Scratch::with_repository();
        dir.write("repo/.env", b"SECRET");
        dir.write("repo/x.ign", b"IGNORED");
        dir.write("repo/nested/.git/HEAD", b"");
        dir.write("repo/sub/.git", b"not a repository");
        std::os::unix::fs::symlink("source.txt", dir.0.join("repo/link")).unwrap();
        std::fs::create_dir_all(dir.0.join("repo/other")).unwrap();
        dir.git(&["init", "-q", "other"]);
        let (mut guard, root, patterns) = setup(&dir, r"(^|/)\.env$");
        let (open, hidden) = walk(&mut guard, &root, &patterns).unwrap();
        assert_eq!(
            names(&open),
            [
                ".claude",
                ".gitignore",
                "link",
                "nested",
                "source.txt",
                "sub",
                "tasks",
                "tasks/進行中_t.md",
                "x.ign"
            ]
        );
        assert_eq!(names(&hidden), [".env"]);
        assert_eq!(hidden[0].fields.len(), 3, "{hidden:?}");
        let find = |name: &str| open.iter().find(|e| e.path == cps(name)).unwrap();
        let file = find("source.txt");
        assert_eq!(shown(file, "sha256").unwrap(), sha_hex(b"one\n"));
        // `git hash-object` の、`one` と改行の値。
        assert_eq!(
            shown(file, "oid").unwrap(),
            "5626abf0f72e58d7a153368ba57db4c673c0e171"
        );
        assert_eq!(shown(find("link"), "link").unwrap(), "source.txt");
        let ignored = find("x.ign");
        assert_eq!(shown(ignored, "ignored").unwrap(), "true");
        assert!(ignored.fields.get_str("sha256").is_none());
        // 特別なファイルがあれば止まる。
        dev_workflow_platform::implement_guard::make_fifo(
            dir.0.join("repo/fifo").to_str().unwrap().as_bytes(),
            0o600,
        )
        .unwrap();
        let found = message(walk(&mut guard, &root, &patterns));
        assert_eq!(
            found,
            "FIFO・device・socket を review 集合に含められない: fifo"
        );
    }

    #[test]
    fn a_gitlink_is_recorded_with_its_commit() {
        let dir = Scratch::with_repository();
        let oid = "1234567890123456789012345678901234567890";
        for name in ["missing", "present"] {
            let info = format!("160000,{oid},{name}");
            dir.git(&["update-index", "--add", "--cacheinfo", &info]);
        }
        std::fs::create_dir(dir.0.join("repo/present")).unwrap();
        let (mut guard, root, patterns) = setup(&dir, "nothing-matches");
        let (open, _) = walk(&mut guard, &root, &patterns).unwrap();
        for name in ["missing", "present"] {
            let link = open.iter().find(|e| e.path == cps(name)).unwrap();
            assert_eq!(shown(link, "kind").unwrap(), "gitlink");
            assert_eq!(shown(link, "oid").unwrap(), oid);
        }
        std::fs::remove_dir(dir.0.join("repo/present")).unwrap();
        dir.write("repo/present", b"file");
        assert_eq!(
            message(walk(&mut guard, &root, &patterns)),
            "gitlink の作業パスがディレクトリでない"
        );
    }

    #[test]
    fn the_index_and_the_tree_split_the_secret_paths() {
        let dir = Scratch::with_repository();
        let (mut guard, root, patterns) = setup(&dir, r"^source\.txt$");
        let (open, hidden) = git_index(&mut guard, &root, &patterns).unwrap();
        assert_eq!(names(&open), [".gitignore", "tasks/進行中_t.md"]);
        // 既定の除外に当たる物も、機密の指定と同じく分ける。
        assert_eq!(names(&hidden), [".claude/reviews/input.md", "source.txt"]);
        assert!(shown(&hidden[1], "oid").is_none());
        let kept = shown(&hidden[1], "_guard_oid").unwrap();
        let (open, hidden) = tree(&mut guard, &root, "HEAD", &patterns).unwrap();
        assert_eq!(names(&open), [".gitignore", "tasks/進行中_t.md"]);
        assert_eq!(shown(&hidden[1], "_guard_oid").unwrap(), kept);
        assert_eq!(shown(&open[0], "kind").unwrap(), "blob");
        for (raw, reason) in [
            (&b"100644 a 0"[..], "読めない"),
            (b"100644 a\tx", "読めない"),
            (b"a b c d\tx", "読めない"),
        ] {
            assert_eq!(message(columns(raw, "読めない")), reason);
        }
    }

    #[test]
    fn ignore_rules_must_stay_visible_and_come_from_the_known_places() {
        let dir = Scratch::with_repository();
        let (mut guard, root, patterns) = setup(&dir, r"(^|/)\.gitignore$");
        let (open, hidden) = walk(&mut guard, &root, &patterns).unwrap();
        assert_eq!(
            message(control_files(&open, &hidden)),
            "機密除外が .gitignore を隠すため ignore 規則を照合できない"
        );
        let (mut guard2, _, patterns) = setup(&dir, "nothing-matches");
        let (open, hidden) = walk(&mut guard2, &root, &patterns).unwrap();
        assert_eq!(
            names(&control_files(&open, &hidden).unwrap()),
            [".gitignore"]
        );
        dir.write("home/.config/git/ignore", b"*.x\n");
        guard.environ = {
            let mut held = dir.guard();
            held.environ.insert(
                b"XDG_CONFIG_HOME",
                dir.0.join("none").to_str().unwrap().as_bytes(),
            );
            held.environ
        };
        // `XDG_CONFIG_HOME` は、`HOME` の下より先に使う。無いファイルは `None`。
        let sums = |guard: &mut Guard<'_>| -> Vec<bool> {
            let rules = external_ignore(guard, &root, &patterns).unwrap();
            let rules = rules.as_list().unwrap().to_vec();
            rules
                .iter()
                .map(|rule| value_item(rule, "sha256").unwrap().is_str())
                .collect()
        };
        assert!(!sums(&mut guard)[1]);
        let home = pypath(&dir.0.join("home/.config")).to_cps();
        let home = to_string(&home);
        guard.environ.insert(b"XDG_CONFIG_HOME", home.as_bytes());
        assert!(sums(&mut guard)[1]);
        // ホームが決まらなければ、規則が無いとみなさずに止まる。
        guard.environ.insert(b"HOME", b"~nobody");
        let error = external_ignore(&mut guard, &root, &patterns).unwrap_err();
        assert_eq!(error.type_name, "RuntimeError");
    }

    #[test]
    fn quality_paths_follow_the_unicode_case_rules() {
        for name in [
            "a/package.json",
            "tests/x",
            "a/.github/y",
            "MyTest.py",
            "l\u{131}nt.sh",
            "\u{17f}pec",
            "chec\u{212a}",
            "L\u{130}NT",
            "x.Validate",
        ] {
            assert!(is_quality_path(&cps(name)), "{name}");
        }
        for name in ["package.JSON", "Tests/x", "makeFile", "src/main.rs", "tëst"] {
            assert!(!is_quality_path(&cps(name)), "{name}");
        }
    }

    #[test]
    fn a_quality_path_outside_the_root_is_refused_and_missing_ones_are_kept() {
        let dir = Scratch::with_repository();
        let (mut guard, root, patterns) = setup(&dir, "nothing-matches");
        let (open, _) = walk(&mut guard, &root, &patterns).unwrap();
        let mut data = PyDict::new();
        data.insert_str("worktree", entries_value(open));
        let paths = [dir.path("repo/source.txt"), dir.path("repo/none")].map(|p| p.to_cps());
        let found = quality_inventory(&mut guard, &root, &data, &paths, &patterns).unwrap();
        assert_eq!(found.len(), 2);
        assert!(matches!(found.get_str("none"), Some(PyValue::None)));
        assert!(found.get_str("source.txt").unwrap().as_dict().is_some());
        let paths = [dir.path("home/x").to_cps()];
        let found = quality_inventory(&mut guard, &root, &data, &paths, &patterns);
        assert!(message(found).starts_with("品質入口が管理ルートの外: "));
        // 変わった物だけを、名前の順に並べる。
        let (mut a, mut b) = (PyDict::new(), PyDict::new());
        a.insert_str("same", PyValue::from(1));
        b.insert_str("same", PyValue::from(1));
        a.insert_str("gone", PyValue::from(1));
        b.insert_str("added", PyValue::from(2));
        let found = changes(&a, &b).unwrap();
        let found: Vec<String> = found
            .as_list()
            .unwrap()
            .iter()
            .map(|item| to_string(as_text(value_item(item, "path").unwrap()).unwrap()))
            .collect();
        assert_eq!(found, ["added", "gone"]);
    }
}
