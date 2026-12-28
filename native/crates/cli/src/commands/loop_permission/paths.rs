//! 拒否の型・パスの判定・判定の文脈(旧版の 107〜294 行)。
//!
//! - `d` は、旧版でその関数が動くフレームの再帰の深さ(`main` を 8 とする。hook の起動の形の値)。`os.path.realpath` の
//!   `RecursionError` の境目を、呼ぶ経路ごとに旧版と合わせるために渡す。
//! - 旧版の `tilde`(引用符の外の `~`)は、字句の読み取りが先に拒否するので、今の経路では常に偽である。
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::fsio::{enc, os_err};
use crate::commands::environment_guard::pyops::{Cps, concat, lit, starts_with};
use crate::commands::environment_guard::pystr::{decode_fs, rstrip_char, truncate};
use crate::commands::host_check::realpath::realpath;
use crate::commands::host_check::runtime::Cx;
use dev_workflow_platform::environment_guard as os;
use std::collections::HashSet;
use std::ffi::{OsStr, OsString};
use std::fs::Metadata;
use std::os::unix::ffi::OsStrExt;

use super::fold::fold;
use super::input::Settings;
use super::transfer::Track;

const SEP: u32 = 0x2f;

/// ホストの保護パス(旧版の 40〜50 行)。
const PROTECTED_DIRS: [&str; 9] = [
    ".git",
    ".vscode",
    ".idea",
    ".husky",
    ".cargo",
    ".devcontainer",
    ".yarn",
    ".mvn",
    ".claude",
];
const PROTECTED_FILES: [&str; 35] = [
    ".gitconfig",
    ".gitmodules",
    ".bashrc",
    ".bash_profile",
    ".bash_login",
    ".bash_aliases",
    ".bash_logout",
    ".zshrc",
    ".zprofile",
    ".zshenv",
    ".zlogin",
    ".zlogout",
    ".profile",
    ".envrc",
    ".npmrc",
    ".yarnrc",
    ".yarnrc.yml",
    ".pnp.cjs",
    ".pnp.loader.mjs",
    ".pnpmfile.cjs",
    "bunfig.toml",
    ".bunfig.toml",
    ".bazelrc",
    ".bazelversion",
    ".bazeliskrc",
    ".pre-commit-config.yaml",
    "lefthook.yml",
    "lefthook.yaml",
    ".lefthook.yml",
    ".lefthook.yaml",
    "gradle-wrapper.properties",
    "maven-wrapper.properties",
    ".devcontainer.json",
    ".ripgreprc",
    "pyrightconfig.json",
];
const PROTECTED_FILES_CLAUDE: [&str; 2] = [".mcp.json", ".claude.json"];

const REVIEWS: &str = ".claude/reviews";
const W_FILES: [&str; 2] = [".claude/grasp.md", ".claude/.understand-project-done"];

/// 文字番号の列と文字列の一致。
pub fn eq(text: &[u32], word: &str) -> bool {
    text.iter().copied().eq(word.chars().map(u32::from))
}

pub fn one_of(text: &[u32], words: &[&str]) -> bool {
    words.iter().any(|word| eq(text, word))
}

/// `text` が、保護の名前のどれかか。
pub fn is_protected_name(text: &[u32]) -> bool {
    let folded = fold(text);
    one_of(&folded, &PROTECTED_DIRS) || is_protected_file(&folded)
}

fn is_protected_file(text: &[u32]) -> bool {
    one_of(text, &PROTECTED_FILES) || one_of(text, &PROTECTED_FILES_CLAUDE)
}

// ---------------------------------------------------------------- 拒否と失敗

/// 拒否の種類。`Protected` は、保護パスへの書き込みだけが理由の拒否。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Kind {
    Other,
    Protected,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Kind::Other => "other",
            Kind::Protected => "protected",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Denied {
    pub kind: Kind,
    pub reason: Cps,
}

/// この単位で判定しない範囲(R4P-2)に届いた地点。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Boundary {
    Git,
    Gh,
    Environment,
}

impl Boundary {
    pub fn name(self) -> &'static str {
        match self {
            Boundary::Git => "git",
            Boundary::Gh => "gh",
            Boundary::Environment => "environment",
        }
    }
}

/// 判定が途中で止まった理由。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Stop {
    /// 旧版の `Denied`。
    Denied(Denied),
    /// 旧版の `decide` が捕まえる例外(`OSError`・`ValueError`)。
    Caught(PyException),
    /// 旧版が捕まえない例外(応答を出さずに落ちる)。
    Crash,
    Boundary(Boundary),
    /// `SIGINT`(旧版の `KeyboardInterrupt`)。
    Interrupt,
}

impl From<PyException> for Stop {
    fn from(error: PyException) -> Self {
        if error.type_name == "KeyboardInterrupt" {
            Stop::Interrupt
        } else if error.is_instance("OSError") || error.is_instance("ValueError") {
            Stop::Caught(error)
        } else {
            Stop::Crash
        }
    }
}

pub type Outcome<T> = Result<T, Stop>;

/// 理由の文の部品。
pub enum Part<'a> {
    Lit(&'a str),
    Text(&'a [u32]),
}

impl<'a> From<&'a str> for Part<'a> {
    fn from(value: &'a str) -> Self {
        Part::Lit(value)
    }
}

impl<'a> From<&'a [u32]> for Part<'a> {
    fn from(value: &'a [u32]) -> Self {
        Part::Text(value)
    }
}

pub fn text<const N: usize>(parts: [Part<'_>; N]) -> Cps {
    let mut out = Vec::new();
    for part in parts {
        match part {
            Part::Lit(value) => out.extend(value.chars().map(u32::from)),
            Part::Text(value) => out.extend_from_slice(value),
        }
    }
    out
}

/// 旧版の `other(reason)`。
pub fn other(reason: Cps) -> Stop {
    Stop::Denied(Denied {
        kind: Kind::Other,
        reason,
    })
}

/// 決まった文だけの `other`。
pub fn refuse(reason: &str) -> Stop {
    other(lit(reason))
}

/// 決まった文の後ろに、値を付ける `other`。
pub fn refuse_with(reason: &str, value: &[u32]) -> Stop {
    other(text([reason.into(), value.into()]))
}

// ---------------------------------------------------------------- os.path

/// `os.path.isabs`。
pub fn isabs(path: &[u32]) -> bool {
    path.first() == Some(&SEP)
}

/// `os.path.join(base, part)`。
pub fn join(base: &[u32], part: &[u32]) -> Cps {
    if isabs(part) {
        return part.to_vec();
    }
    if base.is_empty() || base.last() == Some(&SEP) {
        return concat(&[base, part]);
    }
    concat(&[base, &[SEP], part])
}

/// `os.path.split`。
fn split(path: &[u32]) -> (&[u32], &[u32]) {
    let at = path.iter().rposition(|c| *c == SEP).map_or(0, |i| i + 1);
    let (head, tail) = path.split_at(at);
    if head.iter().all(|c| *c == SEP) {
        (head, tail)
    } else {
        (rstrip_char(head, SEP), tail)
    }
}

/// `os.path.basename`。
pub fn basename(path: &[u32]) -> &[u32] {
    let at = path.iter().rposition(|c| *c == SEP).map_or(0, |i| i + 1);
    &path[at..]
}

/// `path.rstrip('/') or '/'`。
pub fn trim_slashes(path: &[u32]) -> &[u32] {
    match rstrip_char(path, SEP) {
        [] => &[SEP],
        trimmed => trimmed,
    }
}

/// `os.path.normpath`(3.10.11)。
pub fn normpath(path: &[u32]) -> Cps {
    let dot = lit(".");
    let dotdot = lit("..");
    if path.is_empty() {
        return dot;
    }
    let mut initial = usize::from(isabs(path));
    if initial == 1 && path.get(1) == Some(&SEP) && path.get(2) != Some(&SEP) {
        initial = 2;
    }
    let mut parts: Vec<&[u32]> = Vec::new();
    for part in path.split(|c| *c == SEP) {
        if part.is_empty() || part == dot {
            continue;
        }
        if part != dotdot
            || (initial == 0 && parts.is_empty())
            || parts.last().is_some_and(|last| *last == dotdot)
        {
            parts.push(part);
        } else {
            parts.pop();
        }
    }
    let out = concat(&[&vec![SEP; initial], &parts.join(&SEP)]);
    if out.is_empty() { dot } else { out }
}

/// `os.path.abspath`。
pub fn abspath(path: &[u32]) -> Result<Cps, PyException> {
    if isabs(path) {
        return Ok(normpath(path));
    }
    let cwd = std::env::current_dir().map_err(|error| os_err(error, None))?;
    Ok(normpath(&join(
        &decode_fs(cwd.as_os_str().as_bytes()),
        path,
    )))
}

/// `os.path.relpath(path, start)`。渡すのは `realpath` を通した絶対パスだけなので、`abspath` は今のフォルダを読まない。
fn relpath(path: &[u32], start: &[u32]) -> Cps {
    let parts = |value: &[u32]| -> Vec<Cps> {
        normpath(value)
            .split(|c| *c == SEP)
            .filter(|part| !part.is_empty())
            .map(<[u32]>::to_vec)
            .collect()
    };
    let (start, path) = (parts(start), parts(path));
    let common = start.iter().zip(&path).take_while(|(a, b)| a == b).count();
    let mut out = vec![lit(".."); start.len() - common];
    out.extend_from_slice(&path[common..]);
    if out.is_empty() {
        lit(".")
    } else {
        out.join(&SEP)
    }
}

/// `os.lstat(path)`。全体のパスの文字列で呼ぶ(長すぎるパスの失敗を、旧版と同じ所で出すため)。
pub fn lstat(path: &[u32]) -> Result<Metadata, PyException> {
    let bytes = enc(path)?;
    os::retry(|| std::fs::symlink_metadata(OsStr::from_bytes(&bytes)))
        .map_err(|error| os_err(error, Some(path)))
}

/// `os.path.islink`(`OSError` と `ValueError` は偽)。
pub fn islink(path: &[u32]) -> Outcome<bool> {
    match lstat(path) {
        Ok(meta) => Ok(meta.file_type().is_symlink()),
        Err(error) => match Stop::from(error) {
            Stop::Caught(_) => Ok(false),
            stop => Err(stop),
        },
    }
}

/// `os.path.isdir`(`OSError` と `ValueError` は偽)。
pub fn isdir(path: &[u32]) -> Outcome<bool> {
    let found = enc(path).and_then(|bytes| {
        os::retry(|| std::fs::metadata(OsStr::from_bytes(&bytes)))
            .map_err(|error| os_err(error, Some(path)))
    });
    match found {
        Ok(meta) => Ok(meta.is_dir()),
        Err(error) => match Stop::from(error) {
            Stop::Caught(_) => Ok(false),
            stop => Err(stop),
        },
    }
}

/// `os.scandir(directory)` の、全体のパスの並び(OS が返した順)。
pub fn listing(
    directory: &[u32],
) -> Result<impl Iterator<Item = Result<Cps, PyException>>, PyException> {
    let bytes = enc(directory)?;
    let failed = |error| os_err(error, Some(directory));
    let entries = os::retry(|| std::fs::read_dir(OsStr::from_bytes(&bytes))).map_err(failed)?;
    Ok(children(
        directory,
        entries.map(|entry| Ok(entry?.file_name())),
    ))
}

/// `list(os.scandir(directory))` の、全体のパスの列。途中で失敗したら、それまでの分を使わない。
fn scan(directory: &[u32]) -> Result<Vec<Cps>, PyException> {
    listing(directory)?.collect()
}

/// フォルダの一覧の名前を、全体のパスにする。
fn children(
    directory: &[u32],
    names: impl Iterator<Item = std::io::Result<OsString>>,
) -> impl Iterator<Item = Result<Cps, PyException>> {
    names.map(move |name| match name {
        Ok(name) => Ok(join(directory, &decode_fs(name.as_bytes()))),
        Err(error) => Err(os_err(error, Some(directory))),
    })
}

// ---------------------------------------------------------------- 判定

/// 旧版の `inside`(120 行)。
pub fn inside(path: &[u32], root: &[u32]) -> bool {
    path == root
        || path
            .strip_prefix(rstrip_char(root, SEP))
            .is_some_and(|rest| rest.first() == Some(&SEP))
}

/// 旧版の `is_protected`(135 行)。
pub fn is_protected(rel: &[u32]) -> bool {
    let names: Vec<&[u32]> = rel
        .split(|c| *c == SEP)
        .filter(|part| !part.is_empty())
        .collect();
    let parts: Vec<Cps> = names.iter().map(|part| fold(part)).collect();
    for (index, part) in names.iter().enumerate() {
        if one_of(&parts[index], &PROTECTED_DIRS) {
            // 除外は、字面の完全一致だけ。
            let next = |word: &str| names.get(index + 1).is_some_and(|part| eq(part, word));
            if eq(part, ".claude") && next("worktrees") {
                continue;
            }
            return true;
        }
        let part = &parts[index];
        let next = |word: &str| parts.get(index + 1).is_some_and(|part| eq(part, word));
        if eq(part, ".config") && next("git") {
            return true;
        }
    }
    parts.last().is_some_and(|part| is_protected_file(part))
}

/// 旧版の `locate` の戻り値。
pub struct Located {
    /// 親のリンクと `..` を解いた場所。
    pub loc: Cps,
    /// 対象のリンクもたどった実体。
    pub full: Cps,
    /// 対象そのものがリンクか。
    pub link: bool,
}

/// 書き込み先の判定の細目。
#[derive(Clone, Copy, Default)]
pub struct WriteOptions {
    pub mkdir: bool,
    pub allow_devnull: bool,
}

fn cut(value: &[u32]) -> &[u32] {
    truncate(value, 200)
}

/// `str(exc)[:160]` を付けた拒否。`OSError` のほかは、そのまま上へ返す。
pub fn inspect_failure(what: &[u32], tail: &str, error: PyException) -> Stop {
    if !error.is_instance("OSError") {
        return error.into();
    }
    let message = truncate(error.message.as_codepoints(), 160);
    other(text([what.into(), tail.into(), message.into()]))
}

/// 旧版の `Ctx`(147〜294 行)。
pub struct Ctx<'a> {
    pub settings: &'a Settings,
    pub cx: &'a Cx<'a>,
    pub wt: Cps,
    pub pr: Cps,
    pub cwd: Cps,
    protected_hits: Vec<Cps>,
    /// 書き込みでない単語が保護パスの下で W の外を指したもの(場所, 理由)。
    nonwrite_hits: Vec<(Cps, Cps)>,
    write_rels: HashSet<Cps>,
    pub track: Track,
}

impl<'a> Ctx<'a> {
    pub fn new(
        settings: &'a Settings,
        cx: &'a Cx<'a>,
        cwd: &[u32],
        d: usize,
    ) -> Result<Self, PyException> {
        Ok(Self {
            wt: realpath(cx, &settings.worktree, d)?,
            pr: realpath(cx, &settings.plugin_root, d)?,
            cwd: cwd.to_vec(),
            settings,
            cx,
            protected_hits: Vec::new(),
            nonwrite_hits: Vec::new(),
            write_rels: HashSet::new(),
            track: Track::default(),
        })
    }

    /// `os.path.realpath(path)`。`d` は呼ぶフレームの深さ。
    pub fn realpath(&self, d: usize, path: &[u32]) -> Outcome<Cps> {
        Ok(realpath(self.cx, path, d)?)
    }

    /// 旧版の `locate`(124 行)。
    pub fn locate(&self, d: usize, path: &[u32]) -> Outcome<Located> {
        let trimmed = trim_slashes(path);
        let (head, name) = split(trimmed);
        if name.is_empty() || one_of(name, &[".", ".."]) {
            let full = self.realpath(d, trimmed)?;
            return Ok(Located {
                loc: full.clone(),
                full,
                link: false,
            });
        }
        let head = if head.is_empty() { &[SEP] } else { head };
        let loc = join(&self.realpath(d, head)?, name);
        let full = self.realpath(d, &loc)?;
        let link = islink(&loc)?;
        Ok(Located { loc, full, link })
    }

    pub fn rel(&self, loc: &[u32]) -> Cps {
        relpath(loc, &self.wt)
    }

    /// worktree かプラグインルートの中か。
    pub fn readable(&self, path: &[u32]) -> bool {
        inside(path, &self.wt) || inside(path, &self.pr)
    }

    /// W(書いてよい決まった状態ファイル)の中か(旧版の `in_w`、165 行)。
    pub fn in_w(&self, rel: &[u32], mkdir: bool) -> bool {
        under_reviews(rel) || (mkdir && eq(rel, REVIEWS)) || one_of(rel, &W_FILES)
    }

    /// 旧版の `resolve`(174 行)。
    pub fn resolve(&self, word: &[u32], tilde: bool) -> Outcome<Cps> {
        if tilde {
            let home = &self.settings.home;
            if home.is_empty() {
                return Err(refuse("HOME が無いので ~ を解けない"));
            }
            if eq(word, "~") || starts_with(word, "~/") {
                return Ok(concat(&[home, &word[1..]]));
            }
            return Err(refuse_with("~ の形を解けない: ", truncate(word, 100)));
        }
        Ok(join(&self.cwd, word))
    }

    /// 保護パスへの書き込みの拒否を溜める(ほかの理由が無いかを見るため、ここでは止めない)。
    pub fn protected(&mut self, reason: Cps) {
        self.protected_hits.push(reason);
    }

    pub fn has_protected(&self) -> bool {
        !self.protected_hits.is_empty()
    }

    pub fn mark_write(&mut self, loc: &[u32]) {
        if inside(loc, &self.wt) {
            self.write_rels.insert(self.rel(loc));
        }
    }

    /// 書き込み先(旧版の `check_write`、195 行)。
    pub fn check_write(
        &mut self,
        d: usize,
        path: &[u32],
        what: &str,
        options: WriteOptions,
    ) -> Outcome<()> {
        self.steady(d + 1, path)?;
        self.settled(path, what)?;
        let Located { loc, full, link } = self.locate(d + 1, path)?;
        if options.allow_devnull && is_devnull(&loc, &full) {
            return Ok(());
        }
        if !(inside(&loc, &self.wt) && inside(&full, &self.wt)) {
            return Err(outside(what, path));
        }
        self.mark_write(&loc);
        for target in distinct(&loc, &full) {
            let rel = self.rel(target);
            if is_protected(&rel) && (link || !self.in_w(&rel, options.mkdir)) {
                self.protected(text([
                    what.into(),
                    "が保護パスの下で W の外: ".into(),
                    cut(&rel).into(),
                ]));
            }
        }
        Ok(())
    }

    /// 旧版の `remove_allowed`(207 行)。
    pub fn remove_allowed(
        &self,
        loc: &[u32],
        link: bool,
        directory: bool,
        recursive: bool,
    ) -> bool {
        let rel = self.rel(loc);
        if !is_protected(&rel) {
            return true;
        }
        let under = under_reviews(&rel);
        let ok = if link {
            false
        } else if directory {
            under
        } else {
            under || one_of(&rel, &W_FILES)
        };
        ok && (!recursive || under)
    }

    /// 旧版の `check_recursive_descendants`(221 行)。リンクをたどらず、積んだ物を後ろから取り出す。
    fn check_recursive_descendants(&mut self, root: &[u32]) -> Outcome<()> {
        const TAIL: &str = "再帰削除の子孫を検査できない: ";
        let mut stack = vec![root.to_vec()];
        while let Some(directory) = stack.pop() {
            let children = scan(&directory).map_err(|error| inspect_failure(&[], TAIL, error))?;
            for path in children {
                let meta = lstat(&path).map_err(|error| inspect_failure(&[], TAIL, error))?;
                let (link, folder) = (meta.file_type().is_symlink(), meta.is_dir());
                self.track.dropped_link |= link;
                if !self.remove_allowed(&path, link, folder, true) {
                    let rel = self.rel(&path);
                    self.protected(text([
                        "再帰削除の子孫が保護パスの下で W の外: ".into(),
                        cut(&rel).into(),
                    ]));
                }
                if folder {
                    stack.push(path);
                }
            }
        }
        Ok(())
    }

    /// 削除・移動の元(旧版の `check_remove`、247 行)。
    pub fn check_remove(
        &mut self,
        d: usize,
        path: &[u32],
        what: &str,
        recursive: bool,
    ) -> Outcome<()> {
        self.steady(d + 1, path)?;
        self.settled(path, what)?;
        let Located {
            mut loc,
            full,
            mut link,
        } = self.locate(d + 1, path)?;
        // 削除するリンク自体は、末尾の `/` の意味を解く前にも worktree の中でなければならない。
        if !inside(&loc, &self.wt) || (!link && !inside(&full, &self.wt)) {
            return Err(outside(what, path));
        }
        // `rm -r link/` は、リンク自体でなくリンク先を再帰削除する。
        let follows = recursive && path.last() == Some(&SEP) && path.iter().any(|c| *c != SEP);
        if follows && link {
            if !inside(&full, &self.wt) {
                return Err(outside(what, path));
            }
            self.mark_write(&loc);
            loc = full;
            link = false;
        }
        self.mark_write(&loc);
        if recursive && loc == self.wt {
            return Err(other(text([
                what.into(),
                "がイテレーションの worktree 自体: ".into(),
                cut(path).into(),
            ])));
        }
        let directory = if link {
            None
        } else {
            match lstat(&loc) {
                Ok(meta) => Some(meta.is_dir()),
                Err(error) if error.type_name == "FileNotFoundError" => None,
                Err(error) => {
                    return Err(inspect_failure(&lit(what), "の対象を検査できない: ", error));
                }
            }
        }
        .unwrap_or(false);
        if !self.remove_allowed(&loc, link, directory, recursive) {
            let rel = self.rel(&loc);
            self.protected(text([
                what.into(),
                "が保護パスの下で W の外: ".into(),
                cut(&rel).into(),
            ]));
        }
        self.track.dropped_link |= link;
        if recursive && directory {
            self.check_recursive_descendants(&loc)?;
        }
        Ok(())
    }

    /// パスとして解ける単語(旧版の `check_path_word`、279 行)。
    pub fn check_path_word(&mut self, d: usize, path: &[u32]) -> Outcome<()> {
        self.steady(d + 1, path)?;
        let Located { loc, full, link } = self.locate(d + 1, path)?;
        if is_devnull(&loc, &full) {
            return Ok(());
        }
        if !(self.readable(&loc) && self.readable(&full)) {
            return Err(refuse_with(
                "パスがイテレーションの worktree とプラグインルートの外: ",
                cut(path),
            ));
        }
        // 記録する場所は、常に元の `loc`(書き込み先でもある `loc` は `mark_write` で除かれる)。
        let rel = self.rel(&loc);
        for target in distinct(&loc, &full) {
            if inside(target, &self.wt) {
                let target_rel = self.rel(target);
                if is_protected(&target_rel) && (link || !self.in_w(&target_rel, true)) {
                    let reason = text([
                        "パスが保護パスの下で W の外: ".into(),
                        cut(&target_rel).into(),
                    ]);
                    self.nonwrite_hits.push((rel.clone(), reason));
                }
            }
        }
        Ok(())
    }

    /// 書き込みでない単語の印を、次のコマンドの前に消す(旧版の 1503〜1504 行)。
    pub fn clear_command_marks(&mut self) {
        self.nonwrite_hits.clear();
        self.write_rels.clear();
    }

    /// 旧版の `pending_denial`(1272 行)。
    pub fn pending_denial(&self) -> Option<Denied> {
        let mut reasons: Vec<&[u32]> = self
            .nonwrite_hits
            .iter()
            .filter(|(rel, _)| !self.write_rels.contains(rel))
            .map(|(_, reason)| reason.as_slice())
            .collect();
        let kind = if reasons.is_empty() {
            Kind::Protected
        } else {
            Kind::Other
        };
        reasons.extend(self.protected_hits.iter().map(Vec::as_slice));
        if reasons.is_empty() {
            return None;
        }
        let joined = reasons.join(&lit("; ")[..]);
        Some(Denied {
            kind,
            reason: truncate(&joined, 500).to_vec(),
        })
    }

    /// 溜めた拒否があれば、そこで止める。
    pub fn raise_pending(&self) -> Outcome<()> {
        self.pending_denial()
            .map_or(Ok(()), |denied| Err(Stop::Denied(denied)))
    }
}

fn under_reviews(rel: &[u32]) -> bool {
    starts_with(rel, REVIEWS) && rel.get(REVIEWS.len()) == Some(&SEP)
}

pub fn is_devnull(loc: &[u32], full: &[u32]) -> bool {
    eq(loc, "/dev/null") || eq(full, "/dev/null")
}

/// `dict.fromkeys((loc, full))`。
fn distinct<'b>(loc: &'b [u32], full: &'b [u32]) -> impl Iterator<Item = &'b [u32]> {
    std::iter::once(loc).chain((loc != full).then_some(full))
}

fn outside(what: &str, path: &[u32]) -> Stop {
    other(text([
        what.into(),
        "がイテレーションの worktree の外: ".into(),
        cut(path).into(),
    ]))
}

#[cfg(test)]
mod tests {
    use super::super::tests::Scratch;
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    #[test]
    fn path_functions_follow_posixpath() {
        for (path, expected) in [
            ("", "."),
            ("/", "/"),
            ("//", "//"),
            ("///a", "/a"),
            ("a//b/./c", "a/b/c"),
            ("../a/..", ".."),
            ("/../a", "/a"),
            ("a/..", "."),
            ("//a/../..", "//"),
        ] {
            assert_eq!(normpath(&cps(path)), cps(expected), "{path}");
        }
        for (path, start, expected) in [
            ("/a/b", "/a", "b"),
            ("/a", "/a", "."),
            ("/x/y", "/a/b", "../../x/y"),
            ("/a", "/", "a"),
        ] {
            assert_eq!(relpath(&cps(path), &cps(start)), cps(expected));
        }
        for (path, head, tail) in [
            ("a/b", "a", "b"),
            ("/a", "/", "a"),
            ("a", "", "a"),
            ("//a", "//", "a"),
            ("a/", "a", ""),
        ] {
            assert_eq!(split(&cps(path)), (&cps(head)[..], &cps(tail)[..]));
        }
        for (part, expected) in [("b", "/a/b"), ("/c", "/c"), ("", "/a/")] {
            assert_eq!(join(&cps("/a"), &cps(part)), cps(expected));
        }
        assert_eq!(join(&cps("/a/"), &cps("b")), cps("/a/b"));
    }

    #[test]
    fn the_root_and_similar_names_are_told_apart() {
        for (path, root, expected) in [
            ("/a", "/a", true),
            ("/a/b", "/a", true),
            ("/ab", "/a", false),
            ("/a", "/", true),
            ("/", "/a", false),
        ] {
            assert_eq!(inside(&cps(path), &cps(root)), expected, "{path} {root}");
        }
    }

    #[test]
    fn protected_names_match_at_every_depth() {
        for (rel, expected) in [
            (".git", true),
            ("a/.git/b", true),
            (".gitx", false),
            (".claude/worktrees", false),
            (".claude/worktrees/a/.git", true),
            (".claude", true),
            (".config/git/x", true),
            (".config/x", false),
            ("a/.npmrc", true),
            (".npmrc/a", false),
            ("", false),
        ] {
            assert_eq!(is_protected(&cps(rel)), expected, "{rel}");
        }
    }

    #[test]
    fn unusable_paths_are_neither_links_nor_folders() {
        let scratch = Scratch::new("paths");
        std::os::unix::fs::symlink("a", scratch.path("a")).unwrap();
        let looped = cps(scratch.path("a").to_str().unwrap());
        assert!(islink(&looped).unwrap() && !isdir(&looped).unwrap());
        for path in [cps("/a\0b"), vec![0x2f, 0xd800], vec![0x61; 5000]] {
            assert!(!islink(&path).unwrap() && !isdir(&path).unwrap());
        }
    }

    #[test]
    fn a_listing_that_fails_midway_is_an_error_with_the_folder() {
        let names = [
            Ok(OsString::from("x")),
            Err(std::io::Error::from_raw_os_error(5)),
            Ok(OsString::from("y")),
        ];
        let error = children(&cps("/d"), names.into_iter())
            .collect::<Result<Vec<_>, _>>()
            .unwrap_err();
        assert!(error.is_instance("OSError"));
        let Stop::Denied(denied) = inspect_failure(&[], "検査できない: ", error) else {
            panic!("拒否にならない");
        };
        let expected = "検査できない: [Errno 5] Input/output error: '/d'";
        assert_eq!(denied.reason, cps(expected));
        let names = ["b", "a"].map(|name| Ok(OsString::from(name)));
        let found = children(&cps("/d"), names.into_iter())
            .collect::<Result<Vec<_>, _>>()
            .unwrap();
        assert_eq!(found, [cps("/d/b"), cps("/d/a")]);
    }
}
