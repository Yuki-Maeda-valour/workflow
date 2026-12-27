//! 7 つの操作の観測(R4D-5)。旧版 `diagnostic-views.py` と同じ順で処理する。
//!
//! - 除外の判定を通った名前だけ、本文を読む。object の本文は [`Observer::object`]、作業ツリーの本文は
//!   [`Observer::worktree`] だけが読む。
//! - 観測は、[`verify`] が作る [`Verified`] を受け取らないと始められない。
//! - 書くのは、一時フォルダの `patch-<子の数>` だけである。子は [`Runtime::process`] だけで起動する。
use super::args::{Stop, is_text};
use super::budget::{Failure, Kind};
use super::json::{Dict, Fingerprint, Int, MAX_STR_DIGITS, Value, b64, digest, fingerprint, keys};
use super::matcher::Matcher;
use super::paths::literal;
use super::plan::{self, Plan, Privates};
use super::private::Private;
use super::reader::{ReaderError, basename, dirname};
use super::request::{at, is_str, resolve, same, validate_options};
use super::runtime::{Request, Runtime, join};
use super::selection::{Scopes, excluded, is_below, selected};
use super::state::{Backend, Error, State, io_error, path, under};
use dev_workflow_platform::diagnostic::{Stat, stat_at};
use dev_workflow_platform::environment_guard::readlink_at;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::os::unix::ffi::OsStringExt;
use std::os::unix::fs::DirBuilderExt;
use std::rc::Rc;

const INDEX_FORMAT: Failure = Failure::new("index-format", 23);
const TREE_FORMAT: Failure = Failure::new("tree-format", 23);
const OBJECT_TYPE: Failure = Failure::new("object-type", 23);
const OBJECT_SIZE: Failure = Failure::new("object-size", 23);
const BODY_LIMIT: Failure = Failure::new("body-limit", 20);
const SYMLINK_PARENT: Failure = Failure::new("symlink-parent", 23);
const DEPTH_LIMIT: Failure = Failure::new("worktree-depth-limit", 20);
const DIRECTORY_SELECTION: Failure = Failure::new("directory-selection", 23);
const SPECIAL_FILE: Failure = Failure::new("special-file", 23);
const SOURCE_CHANGED: Failure = Failure::new("source-changed", 20);
const PATCH_FAILED: Failure = Failure::new("patch-failed", 23);
const EXCLUDED_SELECTION: Failure = Failure::new("excluded-selection", 23);
const PATH_UNAVAILABLE: Failure = Failure::new("path-unavailable", 23);
const BLOB_SELECTION: Failure = Failure::new("blob-selection", 23);
const UNMERGED_INDEX: Failure = Failure::new("unmerged-index", 23);
const HISTORY_FORMAT: Failure = Failure::new("history-format", 23);
const INCOMPLETE_METADATA: Failure = Failure::new("incomplete-metadata", 23);
const PLAN_UNPREPARED: Failure = Failure::new("plan-unprepared", 22);
const PREPARATION_STALE: Failure = Failure::new("preparation-stale", 22);

const GITLINK: &str = "160000";
const SYMLINK: &str = "120000";
const EXECUTABLE: &str = "100755";
const REGULAR: &str = "100644";
const DIRECTORY: &str = "040000";
const S_IFLNK: u32 = 0o120000;
const S_IFIFO: u32 = 0o010000;
const S_IFSOCK: u32 = 0o140000;
const S_IXUSR: u32 = 0o100;

/// 短い答え(object の大きさと名前)の標準出力の上限。
const SHORT_LIMIT: u64 = 128;
/// フォルダをたどる深さの上限。
const MAX_DEPTH: usize = 128;
/// `git log` に、いつも付ける引数。
const LOG: [&str; 6] = [
    "log",
    "--no-show-signature",
    "--no-decorate",
    "--no-notes",
    "--no-patch",
    "--no-color",
];

/// どの応答にも付ける警告。
pub const SETTINGS_NOT_APPLIED: &str = "settings-not-applied";

/// 観測の結果。応答の `data` と、警告の集合。
pub type Observation = (Value, BTreeSet<&'static str>);

// ---------------------------------------------------------------- 照合を通った依頼

/// 準備した計画の操作のうち、今の repo との照合を通ったもの。[`verify`] だけが作る。
#[derive(Debug)]
pub struct Verified {
    context: usize,
    operation: &'static str,
    request: Value,
    scopes: Scopes,
}

impl Verified {
    pub fn operation(&self) -> &'static str {
        self.operation
    }

    /// 操作の指定(確かめた値)。
    pub fn options(&self) -> &Value {
        at(&self.request, "options")
    }
}

/// 準備の有無 → 鍵と操作の検査 → 指紋の照合 → 操作の解決のやり直しの照合の順に確かめる(旧版の `main` の `run`)。
pub fn verify(
    runtime: &mut Runtime,
    state: &State,
    privates: &mut Privates,
    plan: &Plan,
    context: usize,
) -> Result<Verified, Stop> {
    const OPERATIONS: [&str; 7] = ["status", "files", "diff", "show", "log", "refs", "stashes"];
    let request = plan.prepared_request().ok_or(PLAN_UNPREPARED)?;
    keys(request, "operation options resolved_revisions")?;
    let options = at(request, "options");
    let Value::Str(name) = at(request, "operation") else {
        return Err(Stop::Internal);
    };
    validate_options(name, options)?;
    let operation = OPERATIONS
        .into_iter()
        .find(|operation| is_text(name, operation))
        .ok_or(Stop::Internal)?;
    plan::verify_prepared(runtime, state, privates, plan, context)?;
    let private = privates.get(runtime, state, context)?;
    let now = resolve(runtime, private, operation, options.clone())?;
    if !same(&now, request) {
        return Err(PREPARATION_STALE.into());
    }
    Ok(Verified {
        context,
        operation,
        scopes: Scopes::new(options)?,
        request: request.clone(),
    })
}

/// 観測する(旧版の `observe`)。`private` は、照合した context の専用の管理領域であること。
pub fn observe(
    runtime: &mut Runtime,
    private: &mut Private,
    matcher: &mut Matcher,
    verified: &Verified,
) -> Result<Observation, Stop> {
    if private.context.id != verified.context {
        return Err(Stop::Internal);
    }
    let mut observer = Observer {
        root: private.context.wt.clone(),
        runtime,
        private,
        matcher,
        verified,
        index: Ordered::default(),
        flags: HashMap::new(),
        trees: HashMap::new(),
        blobs: HashMap::new(),
        work: HashMap::new(),
        stats: Ordered::default(),
        links: Ordered::default(),
        boundaries: BTreeMap::new(),
        warnings: BTreeSet::from([SETTINGS_NOT_APPLIED]),
        excluded: BTreeSet::new(),
    };
    let data = match verified.operation {
        "refs" => {
            let records = observer.private.refs(observer.runtime)?.to_json();
            dict([("variant", Value::str("refs-v1")), ("records", records)])
        }
        "stashes" => observer.stashes()?,
        "log" => observer.log()?,
        "status" | "files" => observer.current()?,
        _ => observer.changes()?,
    };
    Ok((data, observer.warnings))
}

// ---------------------------------------------------------------- 値

/// 入れた順を保つ鍵と値(Python の dict)。同じ鍵に入れ直すと、位置を保って値を置き換える。
#[derive(Clone, Debug)]
struct Ordered<V> {
    entries: Vec<(Vec<u8>, V)>,
    index: HashMap<Vec<u8>, usize>,
}

impl<V> Default for Ordered<V> {
    fn default() -> Self {
        Self {
            entries: Vec::new(),
            index: HashMap::new(),
        }
    }
}

impl<V> Ordered<V> {
    fn get(&self, key: &[u8]) -> Option<&V> {
        self.index.get(key).map(|&slot| &self.entries[slot].1)
    }

    fn contains(&self, key: &[u8]) -> bool {
        self.index.contains_key(key)
    }

    /// 値の置き場。無ければ `make` の値を最後に足す。
    fn slot(&mut self, key: &[u8], make: impl FnOnce() -> V) -> &mut V {
        let slot = match self.index.get(key) {
            Some(&slot) => slot,
            None => {
                self.index.insert(key.to_vec(), self.entries.len());
                self.entries.push((key.to_vec(), make()));
                self.entries.len() - 1
            }
        };
        &mut self.entries[slot].1
    }

    fn insert(&mut self, key: &[u8], value: V) {
        match self.index.get(key) {
            Some(&slot) => self.entries[slot].1 = value,
            None => {
                self.index.insert(key.to_vec(), self.entries.len());
                self.entries.push((key.to_vec(), value));
            }
        }
    }

    fn iter(&self) -> impl Iterator<Item = (&[u8], &V)> {
        self.entries.iter().map(|(key, value)| (&**key, value))
    }

    fn names(&self) -> Vec<Vec<u8>> {
        self.entries.iter().map(|(key, _)| key.clone()).collect()
    }
}

/// object のモードと名前。
#[derive(Clone, Debug, PartialEq, Eq)]
struct Object {
    mode: String,
    oid: String,
}

/// 索引の 1 つの段。
#[derive(Clone, Debug, PartialEq, Eq)]
struct Stage {
    stage: Int,
    object: Object,
}

impl Stage {
    fn is_unmerged(&self) -> bool {
        self.stage.as_str() != "0"
    }

    fn to_json(&self) -> Value {
        dict([
            ("stage", Value::Int(self.stage.clone())),
            ("mode", Value::str(&self.object.mode)),
            ("oid", Value::str(&self.object.oid)),
        ])
    }
}

type Tree = Ordered<Object>;
/// object か作業ツリーのファイルの、端点と本文(本文が無いか、読まなければ `None`)。
type Observed = (Endpoint, Option<Rc<Vec<u8>>>);

/// 比べる 1 つの側の値。
#[derive(Clone, Debug, PartialEq, Eq)]
struct Endpoint {
    kind: &'static str,
    git_mode: Option<String>,
    os_mode: Option<u32>,
    size: Option<u64>,
    sha256: Option<String>,
    oid: Option<String>,
}

impl Endpoint {
    fn new(kind: &'static str) -> Self {
        Self {
            kind,
            git_mode: None,
            os_mode: None,
            size: None,
            sha256: None,
            oid: None,
        }
    }

    fn absent() -> Self {
        Self {
            size: Some(0),
            ..Self::new("absent")
        }
    }

    fn is_absent(&self) -> bool {
        self.kind == "absent"
    }

    fn to_json(&self) -> Value {
        let number = |value: Option<u64>| value.map_or(Value::Null, |n| Value::Int(Int::from(n)));
        dict([
            ("kind", Value::str(self.kind)),
            ("git_mode", optional(self.git_mode.as_deref())),
            ("os_mode", number(self.os_mode.map(u64::from))),
            ("size", number(self.size)),
            ("sha256", optional(self.sha256.as_deref())),
            ("oid", optional(self.oid.as_deref())),
        ])
    }
}

/// 2 つの端点の違い。submodule は object の名前で、ほかは中身の確認用の値で比べる。
fn compare(left: &Endpoint, right: &Endpoint) -> &'static str {
    let content = |side: &Endpoint| {
        if side.kind == "gitlink" {
            side.oid.clone()
        } else {
            side.sha256.clone()
        }
    };
    if left.is_absent() && right.is_absent() {
        "same"
    } else if left.is_absent() {
        "added"
    } else if right.is_absent() {
        "deleted"
    } else if left.kind != right.kind {
        "type-changed"
    } else if left.git_mode == right.git_mode && content(left) == content(right) {
        "same"
    } else {
        "modified"
    }
}

/// 中を見ない場所の理由。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Boundary {
    Submodule,
    Nested,
    Special,
}

impl Boundary {
    fn name(self) -> &'static str {
        match self {
            Boundary::Submodule => "submodule",
            Boundary::Nested => "nested-repository",
            Boundary::Special => "special-file",
        }
    }
}

fn dict<const N: usize>(rows: [(&str, Value); N]) -> Value {
    let mut out = Dict::new();
    for (key, value) in rows {
        out.insert_str(key, value);
    }
    Value::Dict(out)
}

fn optional(value: Option<&str>) -> Value {
    value.map_or(Value::Null, Value::str)
}

fn count(value: usize) -> Value {
    Value::Int(Int::from(value as u64))
}

fn texts(values: &[&str]) -> Value {
    Value::List(values.iter().map(|value| Value::str(value)).collect())
}

fn text(value: &Value) -> Option<String> {
    match value {
        Value::Str(text) => text
            .as_codepoints()
            .iter()
            .map(|&point| char::from_u32(point))
            .collect(),
        _ => None,
    }
}

// ---------------------------------------------------------------- Git の答えの読み方

/// `bytes.split()` と `bytes.strip()` の空白。
fn is_space(byte: &u8) -> bool {
    matches!(byte, b' ' | 0x09..=0x0d)
}

fn fields(raw: &[u8]) -> Vec<&[u8]> {
    raw.split(is_space)
        .filter(|part| !part.is_empty())
        .collect()
}

fn strip(raw: &[u8]) -> &[u8] {
    let start = raw.iter().position(|byte| !is_space(byte));
    let end = raw.iter().rposition(|byte| !is_space(byte));
    match (start, end) {
        (Some(start), Some(end)) => &raw[start..=end],
        _ => b"",
    }
}

/// `bytes.splitlines()`(LF・CR・CRLF で分け、最後の区切りの後に空の行を作らない)。
fn lines(raw: &[u8]) -> Vec<&[u8]> {
    let mut rows = Vec::new();
    let mut rest = raw;
    while let Some(end) = rest.iter().position(|byte| matches!(byte, b'\n' | b'\r')) {
        rows.push(&rest[..end]);
        let width = if rest[end..].starts_with(b"\r\n") {
            2
        } else {
            1
        };
        rest = &rest[end + width..];
    }
    if !rest.is_empty() {
        rows.push(rest);
    }
    rows
}

/// NUL で終わる行(旧版の `split(b'\0')[:-1]`)。最後の NUL の後は、何があっても捨てる。
fn rows(raw: &[u8]) -> impl Iterator<Item = &[u8]> {
    let end = raw.iter().rposition(|&byte| byte == 0);
    let body = end.map(|end| &raw[..end]);
    body.into_iter()
        .flat_map(|body| body.split(|&byte| byte == 0))
}

/// 小文字の 16 進でちょうど `width` 桁か。
fn is_oid(raw: &[u8], width: usize) -> bool {
    raw.len() == width
        && raw
            .iter()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// `bytes.decode()`。
fn decode(raw: &[u8]) -> Result<String, Error> {
    String::from_utf8(raw.to_vec()).map_err(|_| Error::Unicode)
}

/// `int(bytes)`。符号と、数字の間の 1 つの `_` を受ける。桁の上限を超えるものは受けない。
fn integer(raw: &[u8]) -> Result<Int, Error> {
    let raw = strip(raw);
    let (negative, digits) = match raw.split_first() {
        Some((b'-', rest)) => (true, rest),
        Some((b'+', rest)) => (false, rest),
        _ => (false, raw),
    };
    let parts: Vec<&[u8]> = digits.split(|&byte| byte == b'_').collect();
    if parts
        .iter()
        .any(|part| part.is_empty() || !part.iter().all(u8::is_ascii_digit))
    {
        return Err(Error::Value);
    }
    let digits = parts.concat();
    if digits.len() > MAX_STR_DIGITS {
        return Err(Error::Value);
    }
    let body = decode(&digits)?;
    let body = body.trim_start_matches('0');
    let text = match body {
        "" => "0".to_owned(),
        body if negative => format!("-{body}"),
        body => body.to_owned(),
    };
    Int::parse(&text).ok_or(Error::Value)
}

/// `<3 つの欄>TAB<名前>` の行を分ける。`name` 番目の欄が object の名前でなければ `failure`、名前が決まりに反すれば `path`。
fn split_row(
    row: &[u8],
    name: usize,
    width: usize,
    failure: Failure,
) -> Result<([&[u8]; 3], &[u8]), Stop> {
    let tab = row.iter().position(|&byte| byte == b'\t').ok_or(failure)?;
    let parts: [&[u8]; 3] = fields(&row[..tab]).try_into().map_err(|_| failure)?;
    if !is_oid(parts[name], width) {
        return Err(failure.into());
    }
    let path = &row[tab + 1..];
    literal(path, false)?;
    Ok((parts, path))
}

/// `ls-files --stage` の 1 行。
fn index_row(row: &[u8], width: usize) -> Result<(&[u8], Stage), Stop> {
    let ([mode, oid, stage], path) = split_row(row, 1, width, INDEX_FORMAT)?;
    let mode = decode(mode)?;
    let stage = integer(stage)?;
    let oid = decode(oid)?;
    let object = Object { mode, oid };
    Ok((path, Stage { stage, object }))
}

/// `ls-tree -r` の 1 行。
fn tree_row(row: &[u8], width: usize) -> Result<(&[u8], Object), Stop> {
    let ([mode, _, oid], path) = split_row(row, 2, width, TREE_FORMAT)?;
    let (mode, oid) = (decode(mode)?, decode(oid)?);
    Ok((path, Object { mode, oid }))
}

/// `ls-files -v` の 1 行の名前と旗。
fn flag_row(row: &[u8]) -> Result<(&[u8], Vec<&'static str>), Stop> {
    if row.len() < 3 || row[1] != b' ' {
        return Err(INDEX_FORMAT.into());
    }
    let mut flags = Vec::new();
    if row[0].eq_ignore_ascii_case(&b'S') {
        flags.push("skip-worktree");
    }
    if row[0].is_ascii_lowercase() {
        flags.push("assume-unchanged");
    }
    Ok((&row[2..], flags))
}

// ---------------------------------------------------------------- 照らし直し

/// `os.path.lexists`。失敗は「無い」とする。
fn exists(name: &[u8]) -> bool {
    std::fs::symlink_metadata(path(name)).is_ok()
}

/// 観測した名前の 6 欄と、リンクの指す先が変わっていないかを照らす(旧版の `postcheck`)。
fn postcheck(
    runtime: &mut Runtime,
    root: &[u8],
    stats: &Ordered<Fingerprint>,
    links: &Ordered<Vec<u8>>,
) -> Result<(), Stop> {
    let Runtime { budget, reader, .. } = runtime;
    for (name, expected) in stats.iter() {
        let now = reader.lstat(budget, &under(root, name), true)?;
        if now.is_none_or(|now| fingerprint(&now) != *expected) {
            return Err(SOURCE_CHANGED.into());
        }
    }
    for (name, target) in links.iter() {
        let now = std::fs::read_link(path(&under(root, name))).map_err(io_error)?;
        if now.into_os_string().into_vec() != *target {
            return Err(SOURCE_CHANGED.into());
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- 観測

struct Observer<'a> {
    runtime: &'a mut Runtime,
    private: &'a mut Private,
    matcher: &'a mut Matcher,
    verified: &'a Verified,
    root: Vec<u8>,
    index: Ordered<Vec<Stage>>,
    flags: HashMap<Vec<u8>, Vec<&'static str>>,
    trees: HashMap<String, Rc<Tree>>,
    blobs: HashMap<String, Rc<Vec<u8>>>,
    /// 作業ツリーで調べた名前(`None` は無かった名前)。
    work: HashMap<Vec<u8>, Option<Stat>>,
    /// 最後に照らし直す 6 欄。照らす順は、足した順。
    stats: Ordered<Fingerprint>,
    /// 最後に照らし直すリンクの指す先。
    links: Ordered<Vec<u8>>,
    boundaries: BTreeMap<Vec<u8>, Boundary>,
    warnings: BTreeSet<&'static str>,
    excluded: BTreeSet<Vec<u8>>,
}

impl Observer<'_> {
    // ------------------------------------------------------------ 指定

    fn option(&self, key: &str) -> &Value {
        at(self.verified.options(), key)
    }

    /// 解決した REV の object の名前(無ければ `None`)。
    fn revision(&self, key: &str) -> Option<String> {
        text(at(at(&self.verified.request, "resolved_revisions"), key))
    }

    /// 検査を通った整数の指定。
    fn number(&self, key: &str) -> Option<i64> {
        match self.option(key) {
            Value::Int(value) => value.to_i64(),
            _ => None,
        }
    }

    // ------------------------------------------------------------ Git

    fn git(&mut self, args: &[&[u8]], limit: Option<u64>) -> Result<Vec<u8>, Stop> {
        Ok(self.private.git(self.runtime, args, limit)?)
    }

    /// 除外に当たる名前。結果は [`Observer::excluded`] にも足す。
    fn exclude(&mut self, names: &[Vec<u8>]) -> Result<BTreeSet<Vec<u8>>, Stop> {
        let found = excluded(self.matcher, self.runtime, names)?;
        self.excluded.extend(found.iter().cloned());
        Ok(found)
    }

    fn read_index(&mut self) -> Result<(), Stop> {
        let width = self.private.width;
        let raw = self.git(&[b"ls-files", b"--stage", b"-z"], None)?;
        for row in rows(&raw) {
            self.runtime.budget.check()?;
            let (path, stage) = index_row(row, width)?;
            if stage.object.mode == DIRECTORY {
                // Git が展開しなかった sparse index の木。
                for (child, object) in self.tree(Some(&stage.object.oid))?.iter() {
                    let one = Stage {
                        stage: stage.stage.clone(),
                        object: object.clone(),
                    };
                    self.index.insert(&under(path, child), vec![one]);
                }
            } else {
                self.index.slot(path, Vec::new).push(stage);
            }
        }
        for row in rows(&self.git(&[b"ls-files", b"-v", b"-z"], None)?) {
            let (path, flags) = flag_row(row)?;
            if path.ends_with(b"/") {
                for (name, _) in self.index.iter().filter(|(name, _)| name.starts_with(path)) {
                    self.flags.insert(name.to_vec(), flags.clone());
                }
            } else {
                self.flags.insert(path.to_vec(), flags);
            }
        }
        Ok(())
    }

    /// 木の中のファイル。object の名前ごとに 1 回だけ読む。
    fn tree(&mut self, oid: Option<&str>) -> Result<Rc<Tree>, Stop> {
        let Some(oid) = oid else {
            return Ok(Rc::default());
        };
        if let Some(tree) = self.trees.get(oid) {
            return Ok(Rc::clone(tree));
        }
        let raw = self.git(&[b"ls-tree", b"-r", b"-z", oid.as_bytes()], None)?;
        let mut tree = Tree::default();
        for row in rows(&raw) {
            self.runtime.budget.check()?;
            let (path, object) = tree_row(row, self.private.width)?;
            tree.insert(path, object);
        }
        let tree = Rc::new(tree);
        self.trees.insert(oid.to_owned(), Rc::clone(&tree));
        Ok(tree)
    }

    /// object の端点と本文。大きさと残りの量は、同じ object でも毎回確かめる。
    ///
    /// object の本文を読むのは、ここだけである。除外の判定を通った名前の object だけを渡す。
    fn object(&mut self, object: Option<&Object>) -> Result<Observed, Stop> {
        let Some(Object { mode, oid }) = object else {
            return Ok((Endpoint::absent(), None));
        };
        let kind = match mode.as_str() {
            GITLINK => "gitlink",
            SYMLINK => "symlink",
            REGULAR | EXECUTABLE => "regular",
            _ => return Err(OBJECT_TYPE.into()),
        };
        let mut endpoint = Endpoint {
            git_mode: Some(mode.clone()),
            oid: Some(oid.clone()),
            ..Endpoint::new(kind)
        };
        if kind == "gitlink" {
            return Ok((endpoint, None));
        }
        let raw = self.git(&[b"cat-file", b"-s", oid.as_bytes()], Some(SHORT_LIMIT))?;
        let digits = strip(&raw);
        if digits.is_empty() || !digits.iter().all(u8::is_ascii_digit) {
            return Err(OBJECT_SIZE.into());
        }
        // `u64` に収まらない大きさは、どの上限も超える。
        let size = decode(digits)?.parse().unwrap_or(u64::MAX);
        let budget = &self.runtime.budget;
        if size
            > budget
                .limit(Kind::Body)
                .saturating_sub(budget.used(Kind::Body))
        {
            return Err(BODY_LIMIT.into());
        }
        let body = match self.blobs.get(oid) {
            Some(body) => Rc::clone(body),
            None => {
                let raw = self.git(&[b"cat-file", b"blob", oid.as_bytes()], Some(size))?;
                if raw.len() as u64 != size {
                    return Err(OBJECT_SIZE.into());
                }
                self.runtime.budget.charge(Kind::Body, size)?;
                let body = Rc::new(raw);
                self.blobs.insert(oid.clone(), Rc::clone(&body));
                body
            }
        };
        endpoint.size = Some(size);
        endpoint.sha256 = Some(digest(&body));
        Ok((endpoint, Some(body)))
    }

    // ------------------------------------------------------------ 作業ツリー

    fn lstat(&mut self, name: &[u8], missing: bool) -> Result<Option<Stat>, Stop> {
        let Runtime { budget, reader, .. } = &mut *self.runtime;
        Ok(reader.lstat(budget, name, missing)?)
    }

    fn gitlink(&self, path: &[u8]) -> bool {
        self.index
            .get(path)
            .is_some_and(|stages| stages.iter().any(|stage| stage.object.mode == GITLINK))
    }

    /// フォルダ `path` の中を見ないなら、その理由。索引の submodule は、`.git` の有無に依らない。
    fn boundary(&self, path: &[u8]) -> Option<Boundary> {
        if self.gitlink(path) {
            Some(Boundary::Submodule)
        } else if exists(&under(&under(&self.root, path), b".git")) {
            Some(Boundary::Nested)
        } else {
            None
        }
    }

    /// 親を根から順に調べる。値は、親が全部フォルダなら `path`、境界の中なら境界の名前、親が無いか
    /// フォルダでなければ `None`。
    fn parents(&mut self, path: &[u8]) -> Result<Option<Vec<u8>>, Stop> {
        for (end, _) in path.iter().enumerate().filter(|(_, byte)| **byte == b'/') {
            let prefix = &path[..end];
            if self.gitlink(prefix) {
                self.boundaries.insert(prefix.to_vec(), Boundary::Submodule);
                return Ok(Some(prefix.to_vec()));
            }
            let Some(info) = self.lstat(&under(&self.root, prefix), true)? else {
                return Ok(None);
            };
            if info.format() == S_IFLNK {
                return Err(SYMLINK_PARENT.into());
            }
            if !info.is_dir() {
                return Ok(None);
            }
            if let Some(boundary) = self.boundary(prefix) {
                self.boundaries.insert(prefix.to_vec(), boundary);
                return Ok(Some(prefix.to_vec()));
            }
        }
        Ok(Some(path.to_vec()))
    }

    /// フォルダ `prefix`(空なら根)の下をたどる。除外に当たる名前は、`lstat` もしない。
    fn walk(&mut self, prefix: &[u8], depth: usize) -> Result<(), Stop> {
        if depth > MAX_DEPTH {
            return Err(DEPTH_LIMIT.into());
        }
        let folder = self.below_root(prefix);
        let Runtime { budget, reader, .. } = &mut *self.runtime;
        let mut paths = reader.names(budget, &folder, Kind::WorktreeEntries, true)?;
        if !prefix.is_empty() {
            for name in &mut paths {
                *name = under(prefix, name);
            }
        }
        let hidden = self.exclude(&paths)?;
        for path in paths {
            if hidden.contains(&path) {
                continue;
            }
            let info = self
                .lstat(&under(&self.root, &path), false)?
                .ok_or(Stop::Internal)?;
            self.stats.insert(&path, fingerprint(&info));
            if info.is_dir() {
                if let Some(boundary) = self.boundary(&path) {
                    self.boundaries.insert(path.clone(), boundary);
                    self.work.insert(path, Some(info));
                } else {
                    if self.index.contains(&path) {
                        self.work.insert(path.clone(), Some(info));
                    }
                    self.walk(&path, depth + 1)?;
                }
            } else {
                self.work.insert(path, Some(info));
            }
        }
        Ok(())
    }

    /// `prefix` の絶対パス(空なら根)。
    fn below_root(&self, prefix: &[u8]) -> Vec<u8> {
        if prefix.is_empty() {
            self.root.clone()
        } else {
            under(&self.root, prefix)
        }
    }

    /// 結果に出す名前(並べ替えた物)。`maps` は、比べる object の名前の並び。
    fn candidates(&mut self, maps: &[Vec<Vec<u8>>], worktree: bool) -> Result<Vec<Vec<u8>>, Stop> {
        let scopes = &self.verified.scopes;
        let mut names: BTreeSet<Vec<u8>> = maps
            .iter()
            .flatten()
            .filter(|name| selected(name, scopes))
            .cloned()
            .collect();
        names.extend(scopes.path.iter().cloned());
        if !worktree {
            let is_folder = |path: &Vec<u8>| maps.iter().flatten().any(|name| is_below(name, path));
            if scopes.path.iter().any(is_folder) {
                return Err(DIRECTORY_SELECTION.into());
            }
        }
        self.exclude(&sorted(&names))?;
        if worktree {
            self.warnings.insert("ignore-not-applied");
            self.requested(&mut names)?;
        }
        self.exclude(&sorted(&names))?;
        // 除外に当たる境界の下も外してから、その境界を外す。
        names.retain(|name| {
            let mut ends = name.iter().enumerate().filter(|(_, byte)| **byte == b'/');
            !ends.any(|(end, _)| self.boundaries.contains_key(&name[..end]))
        });
        self.boundaries
            .retain(|name, _| !self.excluded.contains(name));
        names.retain(|name| !self.excluded.contains(name));
        Ok(names.into_iter().collect())
    }

    /// 作業ツリーで、索引の submodule・`--path`・`--under` の順に調べ、`names` に足し引きする。
    fn requested(&mut self, names: &mut BTreeSet<Vec<u8>>) -> Result<(), Stop> {
        let scopes = &self.verified.scopes;
        // `.git` の有無や、下の repo の中身の有無に依らず、索引の submodule で止める。
        for (path, stages) in self.index.iter() {
            self.runtime.budget.check()?;
            let asked = || {
                selected(path, scopes)
                    || (scopes.path.iter().chain(&scopes.under))
                        .any(|name| name == path || is_below(name, path))
            };
            if stages.iter().any(|stage| stage.object.mode == GITLINK) && asked() {
                self.boundaries.insert(path.to_vec(), Boundary::Submodule);
                names.insert(path.to_vec());
            }
        }
        for path in &scopes.path {
            if self.excluded.contains(path) {
                continue;
            }
            let bound = self.parents(path)?;
            if bound.as_ref() != Some(path) {
                names.extend(bound);
                names.remove(path);
                continue;
            }
            let Some(info) = self.lstat(&under(&self.root, path), true)? else {
                continue;
            };
            self.stats.insert(path, fingerprint(&info));
            self.work.insert(path.clone(), Some(info));
            if info.is_dir() {
                if let Some(boundary) = self.boundary(path) {
                    self.boundaries.insert(path.clone(), boundary);
                } else if self.verified.operation != "files" {
                    return Err(DIRECTORY_SELECTION.into());
                }
            }
        }
        for folder in &scopes.under {
            let prefix: &[u8] = if folder == b"." { b"" } else { folder };
            if !prefix.is_empty() {
                if !self.exclude(std::slice::from_ref(folder))?.is_empty() {
                    continue;
                }
                let probe = under(prefix, b"probe");
                let bound = self.parents(&probe)?;
                if bound.as_ref() != Some(&probe) {
                    names.extend(bound);
                    continue;
                }
            }
            match self.lstat(&self.below_root(prefix), true)? {
                Some(info) if info.is_dir() => self.walk(prefix, 0)?,
                Some(_) => return Err(DIRECTORY_SELECTION.into()),
                None => {}
            }
        }
        names.extend(self.work.keys().cloned());
        names.extend(self.boundaries.keys().cloned());
        Ok(())
    }

    /// 作業ツリーの端点と本文。`body` が偽なら、本文もリンクの指す先も読まない。
    fn worktree(&mut self, path: &[u8], body: bool) -> Result<Observed, Stop> {
        let absolute = under(&self.root, path);
        let info = match self.work.get(path) {
            Some(info) => *info,
            None => {
                if self.parents(path)?.as_deref() != Some(path) {
                    return Ok((Endpoint::absent(), None));
                }
                let info = self.lstat(&absolute, true)?;
                self.work.insert(path.to_vec(), info);
                info
            }
        };
        let Some(info) = info else {
            return Ok((Endpoint::absent(), None));
        };
        self.stats.insert(path, fingerprint(&info));
        let endpoint = |kind| Endpoint {
            os_mode: Some(info.mode & 0o7777),
            ..Endpoint::new(kind)
        };
        if self.boundaries.get(path) == Some(&Boundary::Submodule) {
            let mut stages = self.index.get(path).into_iter().flatten();
            let entry = stages.find(|stage| stage.object.mode == GITLINK);
            let endpoint = Endpoint {
                git_mode: Some(GITLINK.to_owned()),
                oid: entry.map(|stage| stage.object.oid.clone()),
                ..endpoint("gitlink")
            };
            return Ok((endpoint, None));
        }
        if info.is_dir() {
            return Ok((endpoint("directory"), None));
        }
        let size = Some(info.size as u64);
        if info.is_regular() {
            let mode = if info.mode & S_IXUSR != 0 {
                EXECUTABLE
            } else {
                REGULAR
            };
            let raw = if body {
                let Runtime { budget, reader, .. } = &mut *self.runtime;
                let limit = budget.limit(Kind::Body);
                reader.read(budget, &absolute, limit, Some(Kind::Body), false)?
            } else {
                None
            };
            let endpoint = Endpoint {
                git_mode: Some(mode.to_owned()),
                size,
                sha256: raw.as_deref().map(digest),
                ..endpoint("regular")
            };
            return Ok((endpoint, raw.map(Rc::new)));
        }
        if info.format() == S_IFLNK {
            let raw = if body {
                Some(self.read_link(path, &absolute, &info)?)
            } else {
                None
            };
            let endpoint = Endpoint {
                git_mode: Some(SYMLINK.to_owned()),
                size,
                sha256: raw.as_deref().map(digest),
                ..endpoint("symlink")
            };
            return Ok((endpoint, raw.map(Rc::new)));
        }
        if self.verified.operation != "files" {
            return Err(SPECIAL_FILE.into());
        }
        self.boundaries.insert(path.to_vec(), Boundary::Special);
        let kind = match info.format() {
            S_IFIFO => "fifo",
            S_IFSOCK => "socket",
            _ => "device",
        };
        let endpoint = Endpoint {
            size,
            ..endpoint(kind)
        };
        Ok((endpoint, None))
    }

    /// リンクの指す先を、開いた親から読み、読んだ直後に照らす。
    fn read_link(&mut self, path: &[u8], absolute: &[u8], info: &Stat) -> Result<Vec<u8>, Stop> {
        let Runtime { budget, reader, .. } = &mut *self.runtime;
        let folder = reader.directory(budget, dirname(absolute))?;
        let name = basename(absolute);
        let result = (|| {
            let raw = readlink_at(folder.as_fd(), name).map_err(io_error)?;
            let now = stat_at(folder.as_fd(), name).map_err(ReaderError::from)?;
            if fingerprint(&now) != fingerprint(info) {
                return Err(Stop::from(SOURCE_CHANGED));
            }
            Ok(raw)
        })();
        // finally: 閉じる失敗が、元の失敗に代わる。
        folder.close()?;
        let raw = result?;
        budget.charge(Kind::Body, raw.len() as u64)?;
        self.links.insert(path, raw.clone());
        Ok(raw)
    }

    fn postcheck(&mut self) -> Result<(), Stop> {
        postcheck(self.runtime, &self.root, &self.stats, &self.links)
    }

    fn boundaries_json(&mut self) -> Value {
        if self
            .boundaries
            .values()
            .any(|reason| *reason != Boundary::Special)
        {
            self.warnings.insert("nested-content-not-observed");
        }
        let rows = self.boundaries.iter().map(|(name, reason)| {
            dict([
                ("path_b64", Value::str(&b64(name))),
                ("reason", Value::str(reason.name())),
            ])
        });
        Value::List(rows.collect())
    }

    // ------------------------------------------------------------ status と files

    fn stages(&self, path: &[u8]) -> Vec<Stage> {
        self.index.get(path).cloned().unwrap_or_default()
    }

    fn flags_of(&self, path: &[u8]) -> Vec<&'static str> {
        self.flags.get(path).cloned().unwrap_or_default()
    }

    /// 除外した名前があれば警告を足し、読んだ物を照らし直す。
    fn finish(&mut self) -> Result<(), Stop> {
        self.warn_excluded();
        self.postcheck()
    }

    fn warn_excluded(&mut self) {
        if !self.excluded.is_empty() {
            self.warnings.insert("paths-excluded");
        }
    }

    fn current(&mut self) -> Result<Value, Stop> {
        self.read_index()?;
        let head = self.tree(self.revision("head").as_deref())?;
        let names = self.candidates(&[head.names(), self.index.names()], true)?;
        let status = self.verified.operation == "status";
        let mut records = Vec::new();
        for path in &names {
            let row = if status {
                self.status_row(path, head.get(path))?
            } else {
                self.files_row(path)?
            };
            records.extend(row);
        }
        let boundaries = self.boundaries_json();
        let data = dict([
            (
                "variant",
                Value::str(if status { "status-v1" } else { "files-v1" }),
            ),
            ("records", Value::List(records)),
            ("excluded_count", count(self.excluded.len())),
            ("boundaries", boundaries),
        ]);
        self.finish()?;
        Ok(data)
    }

    fn files_row(&mut self, path: &[u8]) -> Result<Option<Value>, Stop> {
        let tracked = self.index.contains(path);
        let kind = self.option("kind");
        if (is_str(kind, "tracked") && !tracked) || (is_str(kind, "untracked") && tracked) {
            return Ok(None);
        }
        let (stages, flags) = (self.stages(path), self.flags_of(path));
        let (endpoint, _) = self.worktree(path, false)?;
        if endpoint.is_absent() && flags.contains(&"skip-worktree") {
            self.warnings.insert("sparse-not-materialized");
        }
        Ok(Some(dict([
            ("path_b64", Value::str(&b64(path))),
            ("tracked", Value::Bool(tracked)),
            ("endpoint", endpoint.to_json()),
            ("index_flags", texts(&flags)),
            (
                "stages",
                Value::List(stages.iter().map(Stage::to_json).collect()),
            ),
        ])))
    }

    fn status_row(&mut self, path: &[u8], head: Option<&Object>) -> Result<Option<Value>, Stop> {
        let (stages, flags) = (self.stages(path), self.flags_of(path));
        let known = self.index.contains(path) || head.is_some();
        if !known && is_str(self.option("untracked"), "no") {
            return Ok(None);
        }
        let (head, _) = self.object(head)?;
        let unmerged = stages.iter().any(Stage::is_unmerged);
        let index = if unmerged {
            None
        } else {
            Some(self.object(stages.first().map(|stage| &stage.object))?.0)
        };
        // 追跡していないファイルの本文は読まない。
        let (worktree, _) = self.worktree(path, known)?;
        let hidden = matches!(
            self.boundaries.get(path),
            Some(Boundary::Submodule | Boundary::Nested)
        );
        let compared = match &index {
            _ if hidden => "not-observed",
            None => "unmerged",
            Some(_) if !known => "untracked",
            Some(_) if worktree.is_absent() && flags.contains(&"skip-worktree") => {
                self.warnings.insert("sparse-not-materialized");
                "not-materialized"
            }
            Some(index) => compare(index, &worktree),
        };
        let staged = index
            .as_ref()
            .map_or("unmerged", |index| compare(&head, index));
        Ok(Some(dict([
            ("path_b64", Value::str(&b64(path))),
            ("head", head.to_json()),
            (
                "index",
                index.as_ref().map_or(Value::Null, Endpoint::to_json),
            ),
            ("worktree", worktree.to_json()),
            ("index_flags", texts(&flags)),
            (
                "stages",
                Value::List(stages.iter().map(Stage::to_json).collect()),
            ),
            ("staged_comparison", Value::str(staged)),
            ("worktree_comparison", Value::str(compared)),
        ])))
    }

    // ------------------------------------------------------------ diff と show

    fn changes(&mut self) -> Result<Value, Stop> {
        self.read_index()?;
        let sides: [(String, Option<String>); 2] = if self.verified.operation == "show" {
            ["parent", "rev"].map(|key| ("commit".to_owned(), self.revision(key)))
        } else {
            ["left", "right"].map(|key| {
                let name = text(self.option(key)).unwrap_or_default();
                (name, self.revision(key))
            })
        };
        let left = self.mapping(&sides[0])?;
        let right = self.mapping(&sides[1])?;
        let from_worktree = sides[1].0 == "worktree";
        let mut maps = vec![left.names(), right.names()];
        if from_worktree {
            maps.push(self.index.names());
        }
        let names = self.candidates(&maps, from_worktree)?;
        drop(maps);
        let data = if self.verified.operation == "show" && is_str(self.option("format"), "blob") {
            self.blob(&right)?
        } else {
            let from_index = sides.iter().any(|(name, _)| name == "index");
            let mut records = Vec::new();
            for path in &names {
                if from_index && self.stages(path).iter().any(Stage::is_unmerged) {
                    return Err(UNMERGED_INDEX.into());
                }
                let object = right.get(path);
                records.extend(self.change_row(path, left.get(path), object, from_worktree)?);
            }
            let left = self.label(&sides[0])?;
            let right = self.label(&sides[1])?;
            let boundaries = self.boundaries_json();
            dict([
                ("variant", Value::str("diff-v1")),
                ("left", Value::str(&left)),
                ("right", Value::str(&right)),
                ("records", Value::List(records)),
                ("excluded_count", count(self.excluded.len())),
                ("boundaries", boundaries),
            ])
        };
        self.finish()?;
        Ok(data)
    }

    /// 1 つの側の、名前と object。作業ツリーの側は空。
    fn mapping(&mut self, (side, oid): &(String, Option<String>)) -> Result<Rc<Tree>, Stop> {
        match side.as_str() {
            "index" => {
                let mut tree = Tree::default();
                for (path, stages) in self.index.iter() {
                    let first = stages.first().ok_or(Stop::Internal)?;
                    tree.insert(path, first.object.clone());
                }
                Ok(Rc::new(tree))
            }
            "worktree" => Ok(Rc::default()),
            _ => self.tree(oid.as_deref()),
        }
    }

    /// 応答に書く側の名前。コミットの無い側は、空の木の名前。
    fn label(&mut self, (side, oid): &(String, Option<String>)) -> Result<String, Stop> {
        if ["index", "worktree"].contains(&side.as_str()) {
            return Ok(side.clone());
        }
        if let Some(oid) = oid {
            return Ok(format!("commit:{oid}"));
        }
        let query: [&[u8]; 4] = [b"hash-object", b"-t", b"tree", b"--stdin"];
        let raw = self.git(&query, Some(SHORT_LIMIT))?;
        Ok(format!("empty-tree:{}", decode(strip(&raw))?))
    }

    fn blob(&mut self, tree: &Tree) -> Result<Value, Stop> {
        let path = self.verified.scopes.path.first().ok_or(Stop::Internal)?;
        if self.excluded.contains(path) {
            return Err(EXCLUDED_SELECTION.into());
        }
        let object = tree.get(path).ok_or(PATH_UNAVAILABLE)?;
        let (endpoint, body) = self.object(Some(object))?;
        let body = body.ok_or(BLOB_SELECTION)?;
        Ok(dict([
            ("variant", Value::str("blob-v1")),
            ("path_b64", Value::str(&b64(path))),
            ("endpoint", endpoint.to_json()),
            ("bytes_b64", Value::str(&b64(&body))),
            ("excluded_count", count(0)),
        ]))
    }

    /// 違いのある名前の 1 行。違いが無いか、入れ子の repo なら `None`。
    fn change_row(
        &mut self,
        path: &[u8],
        left: Option<&Object>,
        right: Option<&Object>,
        from_worktree: bool,
    ) -> Result<Option<Value>, Stop> {
        let (left, left_body) = self.object(left)?;
        let (right, right_body) = if from_worktree {
            self.worktree(path, true)?
        } else {
            self.object(right)?
        };
        if self.boundaries.get(path) == Some(&Boundary::Nested) {
            return Ok(None);
        }
        let missing =
            from_worktree && right.is_absent() && self.flags_of(path).contains(&"skip-worktree");
        let compared = if missing {
            self.warnings.insert("sparse-not-materialized");
            "not-materialized"
        } else {
            compare(&left, &right)
        };
        if compared == "same" {
            return Ok(None);
        }
        let patch = if is_str(self.option("format"), "patch") && !missing {
            self.patch(
                left_body.as_ref().map(|body| body.as_slice()),
                right_body.as_ref().map(|body| body.as_slice()),
            )?
        } else {
            None
        };
        Ok(Some(dict([
            ("path_b64", Value::str(&b64(path))),
            ("left", left.to_json()),
            ("right", right.to_json()),
            ("comparison", Value::str(compared)),
            ("patch_b64", optional(patch.as_deref())),
        ])))
    }

    /// 2 つの本文の差を Git に作らせる。元のパスと設定から切り離した、2 つの通常のファイルだけを渡す。
    fn patch(&mut self, left: Option<&[u8]>, right: Option<&[u8]>) -> Result<Option<String>, Stop> {
        if left.is_none() && right.is_none() {
            return Ok(None);
        }
        let (a, b) = (left.unwrap_or_default(), right.unwrap_or_default());
        self.runtime
            .budget
            .charge(Kind::PatchCopy, (a.len() + b.len()) as u64)?;
        let (Some(temp), Some(git)) = (self.runtime.temp.clone(), self.runtime.git.clone()) else {
            return Err(Stop::Internal);
        };
        let name = format!("patch-{}", self.runtime.children.len());
        let folder = join(&temp, name.as_bytes());
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(path(&folder))
            .map_err(io_error)?;
        self.private.write(self.runtime, &under(&folder, b"a"), a)?;
        self.private.write(self.runtime, &under(&folder, b"b"), b)?;
        let context = format!("--unified={}", self.number("context").unwrap_or(3));
        let mut argv = vec![git];
        argv.extend_from_slice(&self.private.safe);
        argv.extend(
            [
                "diff",
                "--no-index",
                "--no-ext-diff",
                "--no-textconv",
                "--no-color",
                "--no-renames",
                &context,
                "--",
                "a",
                "b",
            ]
            .map(|arg| arg.as_bytes().to_vec()),
        );
        let (code, raw) = self.runtime.process(&Request {
            env: Some(&self.private.env),
            cwd: Some(&folder),
            ..Request::new(&argv)
        })?;
        if code != 0 && code != 1 {
            return Err(PATCH_FAILED.into());
        }
        Ok(Some(b64(&raw)))
    }

    // ------------------------------------------------------------ 履歴と stash

    /// `git log` を、いつもの引数と `args` で起動する。
    fn git_log(&mut self, args: &[&[u8]]) -> Result<Vec<u8>, Stop> {
        let all: Vec<&[u8]> = (LOG.iter().map(|arg| arg.as_bytes()))
            .chain(args.iter().copied())
            .collect();
        self.git(&all, None)
    }

    /// commit の名前の並びだけの答えを読む。
    fn commit(&mut self, raw: &[u8]) -> Result<String, Stop> {
        self.runtime.budget.check()?;
        if !is_oid(raw, self.private.width) {
            return Err(HISTORY_FORMAT.into());
        }
        Ok(decode(raw)?)
    }

    fn log(&mut self) -> Result<Value, Stop> {
        let tip = self.revision("to");
        let limit = self.number("limit").ok_or(Stop::Internal)?;
        let name = text(self.option("format")).ok_or(Stop::Internal)?;
        let format = format!("--format={name}");
        let raw = match &tip {
            None => Vec::new(),
            Some(tip) if self.verified.scopes.is_empty() => {
                let most = format!("--max-count={limit}");
                self.git_log(&[format.as_bytes(), most.as_bytes(), tip.as_bytes()])?
            }
            Some(tip) => {
                let commits = self.commits(tip, limit)?;
                if commits.is_empty() {
                    Vec::new()
                } else {
                    let mut args: Vec<&[u8]> = vec![b"--no-walk=unsorted", format.as_bytes()];
                    args.extend(commits.iter().map(|commit| commit.as_bytes()));
                    self.git_log(&args)?
                }
            }
        };
        self.warn_excluded();
        Ok(dict([
            ("variant", Value::str("history-v1")),
            ("format", Value::str(&name)),
            ("bytes_b64", Value::str(&b64(&raw))),
            ("limit", Value::Int(Int::from(limit))),
            ("unborn", Value::Bool(tip.is_none())),
            ("excluded_count", count(self.excluded.len())),
        ]))
    }

    /// 頼まれた範囲の、除外でない名前を変えた commit(新しい順に `limit` 個まで)。
    fn commits(&mut self, tip: &str, limit: i64) -> Result<Vec<String>, Stop> {
        let scopes = &self.verified.scopes;
        let mut names: BTreeSet<Vec<u8>> = scopes.path.iter().cloned().collect();
        if !scopes.under.is_empty() {
            for row in lines(&self.git(&[b"rev-list", tip.as_bytes()], None)?) {
                let commit = self.commit(row)?;
                let tree = self.tree(Some(&commit))?;
                let found = tree.iter().filter(|(name, _)| selected(name, scopes));
                names.extend(found.map(|(name, _)| name.to_vec()));
            }
        }
        self.exclude(&sorted(&names))?;
        names.retain(|name| !self.excluded.contains(name));
        if names.is_empty() {
            return Ok(Vec::new());
        }
        // Git のパスの引数は、フォルダの中も拾う。順序と merge の簡略化は Git に任せ、名前の完全な一致を
        // 確かめてから、`limit` を当てる。
        let mut args: Vec<&[u8]> = vec![b"--format=%H", tip.as_bytes(), b"--"];
        args.extend(names.iter().map(Vec::as_slice));
        let raw = self.git_log(&args)?;
        let mut commits = Vec::new();
        for row in lines(&raw) {
            let commit = self.commit(row)?;
            if self.changed_from_all(&commit, &names)? {
                commits.push(commit);
                if commits.len() as i64 == limit {
                    break;
                }
            }
        }
        Ok(commits)
    }

    /// どの親との違いにも、`wanted` のうち除外でない名前が 1 つ以上あるか。
    ///
    /// 同じ名前が全部の親で変わる必要はない。だから、親をまとめた差の共通の名前では決めない。
    fn changed_from_all(&mut self, commit: &str, wanted: &BTreeSet<Vec<u8>>) -> Result<bool, Stop> {
        let query: [&[u8]; 4] = [
            b"rev-list",
            b"--parents",
            b"--max-count=1",
            commit.as_bytes(),
        ];
        let raw = self.git(&query, None)?;
        let lineage = fields(&raw);
        if lineage.first() != Some(&commit.as_bytes())
            || !lineage.iter().all(|name| is_oid(name, self.private.width))
        {
            return Err(HISTORY_FORMAT.into());
        }
        // 親の無い commit は、空の木と比べる。
        let parents: Vec<Option<&[u8]>> = match &lineage[1..] {
            [] => vec![None],
            parents => parents.iter().copied().map(Some).collect(),
        };
        for parent in parents {
            self.runtime.budget.check()?;
            let mut args: Vec<&[u8]> = vec![
                b"diff-tree",
                b"--root",
                b"--no-commit-id",
                b"-r",
                b"--name-only",
                b"--no-renames",
                b"--no-ext-diff",
                b"--no-textconv",
                b"-z",
            ];
            args.extend(parent);
            args.push(commit.as_bytes());
            let changed = self.git(&args, None)?;
            if !changed.is_empty() && !changed.ends_with(b"\0") {
                return Err(HISTORY_FORMAT.into());
            }
            let exact: BTreeSet<Vec<u8>> = rows(&changed)
                .filter(|name| wanted.contains(*name))
                .map(<[u8]>::to_vec)
                .collect();
            let hidden = self.exclude(&sorted(&exact))?;
            if exact.is_subset(&hidden) {
                return Ok(false);
            }
        }
        Ok(true)
    }

    fn stashes(&mut self) -> Result<Value, Stop> {
        let limit = self.number("limit").ok_or(Stop::Internal)?;
        let records = self.private.refs(self.runtime)?.records;
        let known = records.iter().any(|record| record.name == b"refs/stash");
        if self.private.context.backend == Backend::Files {
            let log = under(&self.private.common, b"logs/refs/stash");
            if known != std::fs::metadata(path(&log)).is_ok() {
                return Err(INCOMPLETE_METADATA.into());
            }
        }
        let raw = if known {
            let most = format!("--max-count={limit}");
            let args: [&[u8]; 7] = [
                b"reflog",
                b"show",
                b"--format=oneline",
                b"--no-decorate",
                b"--no-abbrev",
                most.as_bytes(),
                b"refs/stash",
            ];
            let raw = self.git(&args, None)?;
            if raw.is_empty() {
                return Err(INCOMPLETE_METADATA.into());
            }
            raw
        } else {
            Vec::new()
        };
        Ok(dict([
            ("variant", Value::str("stashes-v1")),
            ("bytes_b64", Value::str(&b64(&raw))),
            ("limit", Value::Int(Int::from(limit))),
        ]))
    }
}

/// 並べ替えた名前(`grep` へ渡す順)。
fn sorted(names: &BTreeSet<Vec<u8>>) -> Vec<Vec<u8>> {
    names.iter().cloned().collect()
}

#[cfg(test)]
mod tests {
    use super::super::budget::Budget;
    use super::*;
    use std::os::unix::ffi::OsStrExt;

    const OID: &str = "0123456789abcdef0123456789abcdef01234567";

    fn endpoint(kind: &'static str, mode: &str, sha: &str, oid: &str) -> Endpoint {
        let some = |value: &str| (!value.is_empty()).then(|| value.to_owned());
        Endpoint {
            git_mode: some(mode),
            sha256: some(sha),
            oid: some(oid),
            ..Endpoint::new(kind)
        }
    }

    #[test]
    fn endpoints_are_compared_by_kind_then_mode_and_content() {
        let absent = Endpoint::absent;
        let file = |mode, sha| endpoint("regular", mode, sha, "x");
        let link = |oid| endpoint("gitlink", GITLINK, "", oid);
        for (left, right, expected) in [
            (absent(), absent(), "same"),
            (absent(), file(REGULAR, "a"), "added"),
            (file(REGULAR, "a"), absent(), "deleted"),
            (
                file(REGULAR, "a"),
                endpoint("symlink", SYMLINK, "a", ""),
                "type-changed",
            ),
            (file(REGULAR, "a"), file(REGULAR, "a"), "same"),
            (file(REGULAR, "a"), file(EXECUTABLE, "a"), "modified"),
            (file(REGULAR, "a"), file(REGULAR, "b"), "modified"),
            // 通常のファイルの object の名前は見ない。
            (
                file(REGULAR, "a"),
                endpoint("regular", REGULAR, "a", "y"),
                "same",
            ),
            (link("a"), link("a"), "same"),
            (link("a"), link("b"), "modified"),
        ] {
            assert_eq!(compare(&left, &right), expected, "{left:?} {right:?}");
        }
    }

    #[test]
    fn index_rows_check_the_form_then_the_name_then_the_values() {
        let row = |text: &str| index_row(text.replace("OID", OID).as_bytes(), 40).map(|_| ());
        assert_eq!(row("100644 OID 0\ta/b"), Ok(()));
        for bad in [
            "",
            "100644 OID 0 a",
            "100644 OID\ta",
            "100644 OID 0 x\ta",
            "100644 OIDa 0\ta",
            "100644 0123 0\t/a",
        ] {
            assert_eq!(row(bad), Err(INDEX_FORMAT.into()), "{bad:?}");
        }
        // 段の番号が数字でなくても、名前の決まりが先に止める。
        for bad in ["100644 OID x\t/a", "040000 OID 0\ta/", "100644 OID 0\t"] {
            assert_eq!(row(bad), Err(Failure::new("path", 2).into()), "{bad:?}");
        }
        assert_eq!(row("100644 OID x\ta"), Err(Error::Value.into()));
        let raw = [b"\xff ".as_slice(), OID.as_bytes(), b" x\ta"].concat();
        assert_eq!(index_row(&raw, 40).unwrap_err(), Error::Unicode.into());
        let tree = |text: &str| tree_row(text.replace("OID", OID).as_bytes(), 40).map(|_| ());
        assert_eq!(tree("100644 blob OID\ta"), Ok(()));
        assert_eq!(tree("100644 OID blob\ta"), Err(TREE_FORMAT.into()));
    }

    #[test]
    fn flags_come_from_the_letter() {
        for (row, expected) in [
            ("H a", &[][..]),
            ("S a", &["skip-worktree"]),
            ("h a", &["assume-unchanged"]),
            ("s a", &["skip-worktree", "assume-unchanged"]),
        ] {
            let (name, flags) = flag_row(row.as_bytes()).unwrap();
            assert_eq!((name, &flags[..]), (&b"a"[..], expected));
        }
        for bad in ["", "H", "H ", "Ha b"] {
            assert_eq!(flag_row(bad.as_bytes()), Err(INDEX_FORMAT.into()));
        }
    }

    #[test]
    fn numbers_are_read_like_python() {
        for (raw, expected) in [
            ("0", "0"),
            ("-0", "0"),
            ("+3", "3"),
            ("007", "7"),
            ("-12", "-12"),
            ("1_000", "1000"),
        ] {
            assert_eq!(integer(raw.as_bytes()).unwrap().as_str(), expected);
        }
        for bad in ["", "-", "+-1", "_1", "1_", "1__0", "1.0", "0x1", "\u{ff11}"] {
            assert_eq!(integer(bad.as_bytes()), Err(Error::Value), "{bad:?}");
        }
        assert!(integer(&b"1".repeat(MAX_STR_DIGITS)).is_ok());
        assert_eq!(integer(&b"0".repeat(MAX_STR_DIGITS + 1)), Err(Error::Value));
    }

    #[test]
    fn rows_and_lines_are_split_like_python() {
        let rows = |raw: &'static [u8]| rows(raw).collect::<Vec<_>>();
        assert!(rows(b"").is_empty());
        assert!(rows(b"cut").is_empty());
        assert_eq!(rows(b"\0"), [b""]);
        assert_eq!(rows(b"a\0b\0"), [b"a", b"b"]);
        assert_eq!(rows(b"a\0cut"), [b"a"]);
        assert_eq!(rows(b"a\0\0"), [&b"a"[..], b""]);
        assert!(lines(b"").is_empty());
        assert_eq!(lines(b"a\nb"), [b"a", b"b"]);
        assert_eq!(lines(b"a\r\n\rb\n"), [&b"a"[..], b"", b"b"]);
        assert_eq!(lines(b"a\x0bb\n"), [b"a\x0bb"]);
        assert_eq!(strip(b" \t1\x0b\n"), b"1");
        assert_eq!(strip(b" \n"), b"");
        assert_eq!(fields(b" a\x1cb\x0cc "), [&b"a\x1cb"[..], b"c"]);
    }

    /// 6 欄が同じままで、控えた指す先とだけ違うリンクは、本物のファイルの変化では作れない。
    #[test]
    fn a_link_is_checked_again_by_its_target() {
        let parent = std::env::temp_dir().canonicalize().unwrap();
        let root = parent.join(format!("r4d5-views-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        std::os::unix::fs::symlink("target", root.join("link")).unwrap();
        let folder = root.as_os_str().as_bytes();
        let mut runtime = Runtime::new(Budget::new()).unwrap();
        let mut stats = Ordered::default();
        let Runtime { budget, reader, .. } = &mut runtime;
        let info = reader.lstat(budget, &under(folder, b"link"), false);
        stats.insert(b"link", fingerprint(&info.unwrap().unwrap()));
        let mut check = |target: &[u8]| {
            let mut links = Ordered::default();
            links.insert(b"link", target.to_vec());
            postcheck(&mut runtime, folder, &stats, &links)
        };
        let results = [check(b"target"), check(b"tarGet")];
        std::fs::remove_file(root.join("link")).unwrap();
        std::fs::remove_dir(&root).unwrap();
        assert_eq!(results, [Ok(()), Err(SOURCE_CHANGED.into())]);
    }
}
