//! 参照の名前・参照のファイルの中身・参照の解決・`HEAD`・REV の object の名前(R4D-3)と、専用の管理領域(R4D-3b)。
//! 旧版 `diagnostic-private.py` の `valid_ref`(:13-17)・`Private.oid`(:119-133)・`Private.refs`(:143-173)・
//! `Private.file_refs` の中身の読み取り(:177-183・:191-194)・`Private.head`(:196-212)と同じ順で処理する。
//!
//! ここまでの関数は、ファイルを開かず、子も起動しない。子の起動と参照の解決の結果は trait で受け取る。
//! 予算は呼出元のものを毎回 `&mut Budget` で受け取り、作り直さない。
//!
//! 専用の管理領域は [`Private`] にある(:20-118・:134-142・:174-195・:196-205)。元の `.git` から要る物だけを
//! 一時フォルダの `context-<番号>` へコピーし、Git にはそこだけを読ませる。元の設定は読まない。元のパスを Git に渡すのは
//! `alternates` の中身だけである。失敗しても、作りかけの物は片付けない(片付けるのは `Runtime::cleanup`)。
use super::budget::{Budget, Failure};
use super::json::{Dict, Value, b64};
use super::paths::encode_utf8;
use super::reader::{DEFAULT_NAMES_KIND, DEFAULT_READ_KIND, DEFAULT_READ_LIMIT, basename, dirname};
use super::reftable::{ReadError, Stack, read_stack};
use super::runtime::{Request, Runtime, join, realpath};
use super::state::{
    Backend, Context, Error, HashFormat, cfield, io_error, is_lower_hex, path, under,
};
use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_platform::{diagnostic, diagnostic_process};
use std::collections::{HashMap, HashSet};
use std::ffi::OsStr;
use std::io::{ErrorKind, Read};
use std::os::fd::AsFd;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::DirBuilderExt;

const INVALID_REF: Failure = Failure::new("invalid-ref", 23);
const SYMBOLIC_REF_CYCLE: Failure = Failure::new("symbolic-ref-cycle", 23);
const INCOMPLETE_METADATA: Failure = Failure::new("incomplete-metadata", 23);
const REVISION_UNAVAILABLE: Failure = Failure::new("revision-unavailable", 23);
const GIT_FAILED: Failure = Failure::new("git-failed", 23);
const UNSUPPORTED_ENVIRONMENT: Failure = Failure::new("unsupported-object-environment", 23);
const UNSUPPORTED_FORMAT: Failure = Failure::new("unsupported-format", 23);
const RUNTIME_UNAVAILABLE: Failure = Failure::new("runtime-unavailable", 20);
const WRITE_FAILED: Failure = Failure::new("write-failed", 20);
const DEPTH_LIMIT: Failure = Failure::new("management-depth-limit", 20);

/// `rev-parse` の標準出力の上限(旧版の `limit=4096`)。
pub const REV_PARSE_LIMIT: u64 = 4096;
/// 1 つの参照のファイルと `HEAD` から呼出元が読む頭のバイト数(旧版の `read(4097)`)。
pub const LOOSE_REF_HEAD: usize = 4097;

/// 1 つのファイルをコピーするときの上限(200MiB)。
const COPY_LIMIT: u64 = 200 * 1024 * 1024;
/// 1 回に書く最大のバイト数。
const CHUNK: usize = 65536;
/// フォルダの入れ子と、`alternates` の連なりの深さの上限(先頭が 0)。
const MAX_DEPTH: usize = 40;
/// `git version` の標準出力の上限(旧版の `limit=4096`)。
const VERSION_LIMIT: u64 = 4096;
/// `profile_backend` の標準出力の上限(`cat-file blob` だけ 1MiB)。
const PROFILE_BLOB_LIMIT: u64 = 1024 * 1024;
const PROFILE_LIMIT: u64 = 16 * 1024;

fn contains(raw: &[u8], needle: &[u8]) -> bool {
    raw.windows(needle.len()).any(|window| window == needle)
}

/// 参照の名前の文法(旧版の `valid_ref`)。
pub fn valid_ref(name: &[u8]) -> bool {
    name.starts_with(b"refs/")
        && name.len() <= 1024
        && !name.ends_with(b"/")
        && !name.ends_with(b".")
        && !contains(name, b"..")
        && !contains(name, b"@{")
        && !name
            .iter()
            .any(|&c| c < 32 || c == 127 || b" ~^:?*[\\".contains(&c))
        && name
            .split(|&c| c == b'/')
            .all(|part| !part.is_empty() && !part.starts_with(b".") && !part.ends_with(b".lock"))
}

/// 参照の値(行き着く object の名前か、指す先の参照の名前)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RefValue {
    pub oid: Option<String>,
    pub target: Option<Vec<u8>>,
}

/// 参照の値の列。名前 → 値を入れた順に持つ。同じ名前を入れると、位置を保って値を置き換える(Python の dict と同じ)。
/// 名前から位置の索引を持ち、引く手間を平均で定数にする。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct RefMap {
    index: HashMap<Vec<u8>, usize>,
    entries: Vec<(Vec<u8>, RefValue)>,
}

impl RefMap {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn insert(&mut self, name: Vec<u8>, oid: Option<String>, target: Option<Vec<u8>>) {
        let value = RefValue { oid, target };
        if let Some(&position) = self.index.get(&name) {
            self.entries[position].1 = value;
        } else {
            self.index.insert(name.clone(), self.entries.len());
            self.entries.push((name, value));
        }
    }

    pub fn get(&self, name: &[u8]) -> Option<&RefValue> {
        self.index
            .get(name)
            .map(|&position| &self.entries[position].1)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&[u8], &RefValue)> {
        self.entries
            .iter()
            .map(|(name, value)| (name.as_slice(), value))
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

/// `bytes.splitlines()` と同じ分け方(LF・CR・CRLF だけで分け、末尾の区切りの後に空の要素を作らない)。
fn splitlines(raw: &[u8]) -> Vec<&[u8]> {
    let mut rows = Vec::new();
    let mut start = 0;
    let mut i = 0;
    while i < raw.len() {
        match raw[i] {
            b'\n' => {
                rows.push(&raw[start..i]);
                i += 1;
                start = i;
            }
            b'\r' => {
                rows.push(&raw[start..i]);
                i += if raw.get(i + 1) == Some(&b'\n') { 2 } else { 1 };
                start = i;
            }
            _ => i += 1,
        }
    }
    if start < raw.len() {
        rows.push(&raw[start..]);
    }
    rows
}

/// `bytes.strip()` と `bytes.split()` の空白(空白・TAB・LF・VT・FF・CR。0x1c〜0x1f は空白でない)。
fn is_space(c: u8) -> bool {
    matches!(c, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r')
}

fn strip(raw: &[u8]) -> &[u8] {
    let start = raw.iter().position(|&c| !is_space(c)).unwrap_or(raw.len());
    let end = raw
        .iter()
        .rposition(|&c| !is_space(c))
        .map_or(start, |p| p + 1);
    &raw[start..end]
}

fn split_whitespace(raw: &[u8]) -> Vec<&[u8]> {
    raw.split(|&c| is_space(c))
        .filter(|part| !part.is_empty())
        .collect()
}

fn rstrip_lf(raw: &[u8]) -> &[u8] {
    let end = raw.iter().rposition(|&c| c != b'\n').map_or(0, |p| p + 1);
    &raw[..end]
}

fn ascii_text(raw: &[u8]) -> String {
    raw.iter().map(|&c| char::from(c)).collect()
}

/// 旧版の `read(4097)` と同じく、頭の 4097 バイトだけを見る(呼出元がそれより長く渡しても切る)。
fn loose_head(raw: &[u8]) -> &[u8] {
    &raw[..raw.len().min(LOOSE_REF_HEAD)]
}

/// 形式の幅の小文字 16 進と、あれば LF 1 つだけ(旧版の `[0-9a-f]{width}\n?` の fullmatch)。
fn oid_line(raw: &[u8], width: usize) -> Option<&[u8]> {
    let body = raw.strip_suffix(b"\n").unwrap_or(raw);
    is_lower_hex(body, width).then_some(body)
}

/// `packed-refs` の中身を読み、`into` に入れる(旧版の `file_refs` の :178-183)。各行の先に予算を確かめる。
pub fn parse_packed_refs(
    raw: &[u8],
    width: usize,
    budget: &mut Budget,
    into: &mut RefMap,
) -> Result<(), Failure> {
    for line in splitlines(raw) {
        budget.check()?;
        if line.starts_with(b"#") || line.starts_with(b"^") {
            continue;
        }
        let fields: Vec<&[u8]> = line.split(|&c| c == b' ').collect();
        if fields.len() != 2 || !is_lower_hex(fields[0], width) {
            return Err(INVALID_REF);
        }
        into.insert(fields[1].to_vec(), Some(ascii_text(fields[0])), None);
    }
    Ok(())
}

/// 1 つの参照のファイルの中身を読む(旧版の `file_refs` の :191-194)。`raw` は頭の 4097 バイトだけを見る(長ければ切る)。
/// 戻り値は (object の名前, 指す先)。
pub fn parse_loose_ref(
    raw: &[u8],
    width: usize,
) -> Result<(Option<String>, Option<Vec<u8>>), Failure> {
    let raw = loose_head(raw);
    if let Some(rest) = raw.strip_prefix(b"ref: ") {
        return Ok((None, Some(rstrip_lf(rest).to_vec())));
    }
    match oid_line(raw, width) {
        Some(body) => Ok((Some(ascii_text(body)), None)),
        None => Err(INVALID_REF),
    }
}

/// 子の起動に渡す引数。`Text` は、起動の時に UTF-8 と surrogateescape で bytes にする。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum GitArg {
    Bytes(Vec<u8>),
    Text(CodepointString),
}

impl GitArg {
    /// 引数の bytes(旧版の `subprocess.Popen` と同じく、`Text` は UTF-8 と surrogateescape で変換する)。
    /// U+DC80〜U+DCFF は 0x80〜0xFF の 1 バイトになり、ほかのサロゲートは `Error::Unicode`。
    pub fn to_bytes(&self) -> Result<Vec<u8>, Error> {
        match self {
            GitArg::Bytes(raw) => Ok(raw.clone()),
            GitArg::Text(text) => {
                let mut out = Vec::with_capacity(text.as_codepoints().len());
                let mut buffer = [0_u8; 4];
                for &point in text.as_codepoints() {
                    if (0xdc80..=0xdcff).contains(&point) {
                        out.push((point - 0xdc00) as u8);
                        continue;
                    }
                    let character = char::from_u32(point).ok_or(Error::Unicode)?;
                    out.extend_from_slice(character.encode_utf8(&mut buffer).as_bytes());
                }
                Ok(out)
            }
        }
    }
}

/// 子の起動(git の場所と Git の安全用のオプションの並び `SAFE` は、実装が前に付ける)。
///
/// 契約(本物の実装は [`Private`] の中の `Session`): 旧版の `rt.process` と同じく、最初に `budget.check()` をし、次に `Text` の引数を
/// UTF-8 と surrogateescape で bytes にする(変換できなければ `Error::Unicode`)。起動の失敗は `Error::Os`。
/// `input` は標準入力(無しは空)、`limit` は標準出力の上限(無しは既定)。終了値の許す範囲の確かめは呼ぶ側が行う。
pub trait GitQuery {
    fn run(
        &mut self,
        budget: &mut Budget,
        args: &[GitArg],
        input: Option<&[u8]>,
        limit: Option<u64>,
    ) -> Result<(i32, Vec<u8>), Error>;
}

/// 参照の解決の 1 件(旧版の `ref_records` の 1 項目)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RefRecord {
    pub name: Vec<u8>,
    /// 行き着いた object の名前。
    pub oid: Option<String>,
    /// 指す先(シンボリック参照のとき)。
    pub target: Option<Vec<u8>>,
    /// 旧版の `resolution` が `resolved` か(行き着いた object の名前が空でない文字列)。
    pub resolved: bool,
}

/// 参照の解決の結果。記録は名前の bytes の順。`head` は取り出した `HEAD` の値(旧版の `head_value`)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Resolution {
    pub records: Vec<RefRecord>,
    pub head: Option<RefValue>,
}

fn optional_text(value: Option<&str>) -> Value {
    value.map_or(Value::Null, Value::str)
}

fn optional_b64(value: Option<&[u8]>) -> Value {
    value.map_or(Value::Null, |raw| Value::str(&b64(raw)))
}

impl RefRecord {
    /// 旧版の `ref_records` の 1 項目と同じ辞書(入れた順も同じ)。
    pub fn to_json(&self) -> Value {
        let mut item = Dict::new();
        item.insert_str("name_b64", Value::str(&b64(&self.name)));
        item.insert_str("oid", optional_text(self.oid.as_deref()));
        item.insert_str("symbolic_target_b64", optional_b64(self.target.as_deref()));
        let resolution = if self.resolved {
            "resolved"
        } else {
            "unresolved"
        };
        item.insert_str("resolution", Value::str(resolution));
        Value::Dict(item)
    }
}

impl Resolution {
    /// 旧版の `refs()` の戻り値と同じ値の並び。
    pub fn to_json(&self) -> Value {
        Value::List(self.records.iter().map(RefRecord::to_json).collect())
    }

    /// 記録を前から見て、名前が同じ最初の記録の object の名前(旧版の `next((r['oid'] for r in records if …), None)`)。
    fn oid_of(&self, name: &[u8]) -> Option<String> {
        self.records
            .iter()
            .find(|record| record.name == name)
            .and_then(|record| record.oid.clone())
    }
}

/// 参照の解決の結果を受け取る。本物の実装は、2 回目からは前の結果を返す(旧版の :135)。
pub trait RefSource {
    fn refs(&mut self, budget: &mut Budget) -> Result<Resolution, Error>;
}

/// `HEAD` の値(旧版の `head()` の `symbolic_target_b64` と `oid`)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Head {
    pub target: Option<Vec<u8>>,
    pub oid: Option<String>,
}

impl Head {
    /// 旧版の `head()` の戻り値と同じ辞書(入れた順も同じ)。
    pub fn to_json(&self) -> Value {
        let mut value = Dict::new();
        value.insert_str("symbolic_target_b64", optional_b64(self.target.as_deref()));
        value.insert_str("oid", optional_text(self.oid.as_deref()));
        Value::Dict(value)
    }
}

/// REV の object の名前を求めるときに使う部品(子の起動・参照の解決・`HEAD`)。
pub trait OidSource: GitQuery + RefSource {
    fn head(&mut self, budget: &mut Budget) -> Result<Head, Error>;
}

fn private_name(name: &[u8]) -> bool {
    name.starts_with(b"refs/bisect/")
        || name.starts_with(b"refs/worktree/")
        || name.starts_with(b"refs/rewritten/")
}

/// `[A-Z][A-Z0-9_]*` に全体が合う名前(`FETCH_HEAD` など)。
fn pseudo_ref(name: &[u8]) -> bool {
    matches!(name.first(), Some(b'A'..=b'Z'))
        && name[1..]
            .iter()
            .all(|c| matches!(c, b'A'..=b'Z' | b'0'..=b'9' | b'_'))
}

/// 参照を解決する(旧版の `Private.refs` の :143-173)。`common` は共通の gitdir の値、`local` は gitdir の値、
/// `same_dir` は gitdir と共通の gitdir が同じか。各名前の先に予算を確かめ、行き着いた名前が 1 つ以上あるときだけ
/// `cat-file --batch-check` で種類を確かめる。
pub fn resolve_refs(
    common: &RefMap,
    local: &RefMap,
    same_dir: bool,
    budget: &mut Budget,
    git: &mut impl GitQuery,
) -> Result<Resolution, Error> {
    let mut values = RefMap::new();
    for (name, value) in common.iter().filter(|(name, _)| !private_name(name)) {
        values.insert(name.to_vec(), value.oid.clone(), value.target.clone());
    }
    if same_dir {
        for (name, value) in common.iter() {
            values.insert(name.to_vec(), value.oid.clone(), value.target.clone());
        }
    } else {
        for (name, value) in local
            .iter()
            .filter(|(name, _)| private_name(name) || *name == b"HEAD")
        {
            values.insert(name.to_vec(), value.oid.clone(), value.target.clone());
        }
    }
    let head = values.get(b"HEAD").cloned();
    let entries: Vec<(Vec<u8>, RefValue)> = values
        .entries
        .into_iter()
        .filter(|(name, _)| name != b"HEAD" && !pseudo_ref(name))
        .collect();
    let position: HashMap<&[u8], usize> = entries
        .iter()
        .enumerate()
        .map(|(index, (name, _))| (name.as_slice(), index))
        .collect();
    for (name, value) in &entries {
        if !valid_ref(name)
            || value
                .target
                .as_deref()
                .is_some_and(|target| !valid_ref(target))
        {
            return Err(INVALID_REF.into());
        }
    }
    // 位置ごとの解決の結果。外側の None は「まだ解決していない」、内側は行き着いた object の名前。
    let mut resolved: Vec<Option<Option<String>>> = vec![None; entries.len()];
    for start in 0..entries.len() {
        budget.check()?;
        let mut chain = Vec::new();
        let mut visited = HashSet::new();
        let mut current: &[u8] = &entries[start].0;
        let value = loop {
            let Some(&index) = position.get(current) else {
                break None;
            };
            if let Some(done) = &resolved[index] {
                break done.clone();
            }
            if !visited.insert(index) {
                return Err(SYMBOLIC_REF_CYCLE.into());
            }
            chain.push(index);
            let entry = &entries[index].1;
            match &entry.target {
                None => {
                    resolved[index] = Some(entry.oid.clone());
                    break entry.oid.clone();
                }
                Some(target) => current = target,
            }
        };
        for &index in chain.iter().rev() {
            resolved[index] = Some(value.clone());
        }
    }
    let mut ids: Vec<&str> = resolved
        .iter()
        .filter_map(|value| value.as_ref().and_then(|oid| oid.as_deref()))
        .collect();
    ids.sort_unstable();
    ids.dedup();
    if !ids.is_empty() {
        let mut input = ids.join("\n").into_bytes();
        input.push(b'\n');
        let args = [
            GitArg::Bytes(b"cat-file".to_vec()),
            GitArg::Bytes(b"--batch-check=%(objectname) %(objecttype)".to_vec()),
        ];
        let (rc, checked) = git.run(budget, &args, Some(&input), None)?;
        let rows = splitlines(&checked);
        if rc != 0 || rows.len() != ids.len() {
            return Err(INCOMPLETE_METADATA.into());
        }
        for (oid, row) in ids.iter().zip(rows) {
            let fields = split_whitespace(row);
            if fields.len() != 2
                || fields[0] != oid.as_bytes()
                || !matches!(fields[1], b"blob" | b"tree" | b"commit" | b"tag")
            {
                return Err(INCOMPLETE_METADATA.into());
            }
        }
    }
    let mut order: Vec<usize> = (0..entries.len()).collect();
    order.sort_unstable_by(|&left, &right| entries[left].0.cmp(&entries[right].0));
    let records = order
        .into_iter()
        .map(|index| {
            let oid = resolved[index].clone().flatten();
            RefRecord {
                name: entries[index].0.clone(),
                resolved: oid.as_deref().is_some_and(|text| !text.is_empty()),
                oid,
                target: entries[index].1.target.clone(),
            }
        })
        .collect();
    Ok(Resolution { records, head })
}

/// files の `HEAD`(旧版の `Private.head` の :205-212)。`raw` は頭の 4097 バイトだけを見る(長ければ切る)。
/// `ref: ` の指す先が `valid_ref` を通ったときだけ参照の解決を行う。object の名前の `HEAD` では行わない。
pub fn head_from_file(
    raw: &[u8],
    width: usize,
    budget: &mut Budget,
    refs: &mut impl RefSource,
) -> Result<Head, Error> {
    let raw = loose_head(raw);
    if let Some(rest) = raw.strip_prefix(b"ref: ") {
        let target = rstrip_lf(rest).to_vec();
        if !valid_ref(&target) {
            return Err(INVALID_REF.into());
        }
        let oid = refs.refs(budget)?.oid_of(&target);
        return Ok(Head {
            target: Some(target),
            oid,
        });
    }
    match oid_line(raw, width) {
        Some(body) => Ok(Head {
            target: None,
            oid: Some(ascii_text(body)),
        }),
        None => Err(INVALID_REF.into()),
    }
}

/// reftable の `HEAD`(旧版の `Private.head` の :198-204)。呼出元が先に参照の解決を行う(旧版の :198 と同じ順)。
/// 指す先が無ければ、取り出した `HEAD` の object の名前をそのまま使う(幅も確かめず、解決の結果も引かない)。
pub fn head_from_reftable(resolution: &Resolution) -> Result<Head, Failure> {
    let Some(head) = &resolution.head else {
        return Err(INCOMPLETE_METADATA);
    };
    match &head.target {
        Some(target) => {
            if !valid_ref(target) {
                return Err(INVALID_REF);
            }
            Ok(Head {
                target: Some(target.clone()),
                oid: resolution.oid_of(target),
            })
        }
        None => Ok(Head {
            target: None,
            oid: head.oid.clone(),
        }),
    }
}

fn is_text(value: &CodepointString, text: &str) -> bool {
    value
        .as_codepoints()
        .iter()
        .copied()
        .eq(text.chars().map(u32::from))
}

fn starts_with_text(value: &CodepointString, text: &str) -> bool {
    let points = value.as_codepoints();
    let prefix: Vec<u32> = text.chars().map(u32::from).collect();
    points.starts_with(&prefix)
}

/// REV の object の名前を求める(旧版の `Private.oid` の :119-133)。`HEAD` は `head` の object の名前、
/// `refs/` で始まる値は参照の解決の結果の名前で引き、ほかはそのまま `rev-parse --verify` へ渡す。
pub fn oid(
    value: &CodepointString,
    unborn: bool,
    width: usize,
    budget: &mut Budget,
    source: &mut impl OidSource,
) -> Result<Option<String>, Error> {
    let original_head = is_text(value, "HEAD");
    let replaced = if original_head {
        source
            .head(budget)?
            .oid
            .map(|oid| CodepointString::from(oid.as_str()))
    } else if starts_with_text(value, "refs/") {
        let resolution = source.refs(budget)?;
        // 旧版は最初の記録と比べる所で初めて value.encode() を行う(記録が 0 件なら変換しない)。
        if resolution.records.is_empty() {
            None
        } else {
            let name = encode_utf8(value)?;
            resolution
                .oid_of(&name)
                .map(|oid| CodepointString::from(oid.as_str()))
        }
    } else {
        Some(value.clone())
    };
    let Some(current) = replaced else {
        if unborn && original_head {
            return Ok(None);
        }
        return Err(REVISION_UNAVAILABLE.into());
    };
    let mut points = current.as_codepoints().to_vec();
    points.extend("^{commit}".chars().map(u32::from));
    // 元の値も足す文字も U+10FFFF 以下なので失敗しない(失敗の口は型の都合で残す)。
    let Ok(argument) = CodepointString::try_from_codepoints(points) else {
        return Err(Error::Unicode);
    };
    let args = [
        GitArg::Bytes(b"rev-parse".to_vec()),
        GitArg::Bytes(b"--verify".to_vec()),
        GitArg::Bytes(b"--quiet".to_vec()),
        GitArg::Bytes(b"--end-of-options".to_vec()),
        GitArg::Text(argument),
    ];
    let (rc, raw) = source.run(budget, &args, None, Some(REV_PARSE_LIMIT))?;
    if !matches!(rc, 0 | 1 | 128) {
        return Err(GIT_FAILED.into());
    }
    if rc != 0 {
        // 旧版の :129 を字面どおりに写す(置き換えた後の値が `HEAD` のときだけ `head` を呼ぶ)。
        if unborn && is_text(&current, "HEAD") && source.head(budget)?.oid.is_none() {
            return Ok(None);
        }
        return Err(REVISION_UNAVAILABLE.into());
    }
    let stripped = strip(&raw);
    if !stripped.is_ascii() {
        return Err(Error::Unicode);
    }
    if !is_lower_hex(stripped, width) {
        return Err(REVISION_UNAVAILABLE.into());
    }
    Ok(Some(ascii_text(stripped)))
}

// ---------------------------------------------------------------- 専用の管理領域(R4D-3b)

/// 1 つの context の専用の管理領域(旧版の `Private`)。
///
/// どの関数も、使う予算と `Reader` と子の列は、渡された [`Runtime`] のものである。
pub struct Private {
    pub context: Context,
    /// object の名前の 16 進の桁数。
    pub width: usize,
    /// Git の安全用のオプション(呼出元が渡した並び)。
    pub safe: Vec<Vec<u8>>,
    /// 専用の管理領域の根(`<一時フォルダ>/context-<番号>`)。
    pub path: Vec<u8>,
    pub gd: Vec<u8>,
    pub common: Vec<u8>,
    /// Git を起動する作業場所(空のフォルダ)。
    pub work: Vec<u8>,
    pub home: Vec<u8>,
    /// Git に渡す環境の全部(17 個)。
    pub env: Vec<(Vec<u8>, Vec<u8>)>,
    /// 元の object の置き場。`alternates` をたどった順で、先頭が元の `objects`。
    pub odb: Vec<Vec<u8>>,
    /// 成功した参照の解決の結果(旧版の `ref_records` と `head_value`)。
    resolution: Option<Resolution>,
}

impl Private {
    /// 専用の管理領域を作り、そこで Git が動くことと、object の名前の形式を確かめる(旧版の `Private.__init__`)。
    ///
    /// `runtime` の一時フォルダと `git` は、`check_runtime` が決めた後であること。同じ番号で 2 回呼ぶと `EEXIST` になる。
    pub fn new(runtime: &mut Runtime, context: &Context, safe: &[Vec<u8>]) -> Result<Self, Error> {
        if ["GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"]
            .iter()
            .any(|name| std::env::var_os(name).is_some_and(|value| !value.is_empty()))
        {
            return Err(UNSUPPORTED_ENVIRONMENT.into());
        }
        let (Some(temp), Some(git)) = (runtime.temp.clone(), runtime.git.clone()) else {
            return Err(RUNTIME_UNAVAILABLE.into());
        };
        let root = join(&temp, format!("context-{}", context.id).as_bytes());
        let at = |name: &str| under(&root, name.as_bytes());
        let (gd, common, work, home) = (at("gitdir"), at("common"), at("worktree"), at("home"));
        make_dir(&root, 0o700)?;
        for folder in [&gd, &common, &work, &home] {
            make_dir(folder, 0o700)?;
        }
        let private_objects = under(&common, b"objects");
        for folder in [
            &under(&gd, b"refs"),
            &under(&common, b"refs"),
            &private_objects,
        ] {
            make_dir(folder, 0o700)?;
        }
        write(
            runtime,
            &under(&gd, b"commondir"),
            &[common.as_slice(), b"\n"].concat(),
        )?;
        let copy_named = |runtime: &mut Runtime, from: &[u8], to: &[u8], name: &[u8], missing| {
            copy(runtime, &under(from, name), &under(to, name), missing)
        };
        copy_named(runtime, &context.gd, &gd, b"HEAD", false)?;
        copy_named(runtime, &context.gd, &gd, b"index", true)?;
        // 選んだ作業ツリーの sharedindex だけを、同じ専用の gitdir へ置く。
        for name in
            runtime
                .reader
                .names(&mut runtime.budget, &context.gd, DEFAULT_NAMES_KIND, true)?
        {
            if name.starts_with(b"sharedindex.") {
                copy_named(runtime, &context.gd, &gd, &name, false)?;
            }
        }
        // `gd` と `common` が同じでも 2 回コピーする(旧版と同じ。Git は共有の参照を common から読む)。
        for (source, target) in [(&context.common, &common), (&context.gd, &gd)] {
            for name in [b"refs".as_slice(), b"reftable"] {
                copy_tree(runtime, &under(source, name), &under(target, name), 0)?;
            }
        }
        for name in [b"packed-refs".as_slice(), b"shallow", b"logs/refs/stash"] {
            copy_named(runtime, &context.common, &common, name, true)?;
        }
        write(
            runtime,
            &under(&common, b"config"),
            config_text(context.format, context.backend).as_bytes(),
        )?;
        let objects = realpath(&mut runtime.reader, &under(&context.common, b"objects"))?;
        let mut odb = Vec::new();
        trace_odb(runtime, &objects, &mut odb, &mut HashSet::new(), 0)?;
        // 元の objects は読むだけである。Git が書く object は、専用の objects へ置かせる。
        write(
            runtime,
            &under(&private_objects, b"info/alternates"),
            &alternates_text(&odb, &objects),
        )?;
        let env = [
            ("PATH", dirname(&git)),
            ("HOME", &home),
            ("LC_ALL", b"C"),
            ("GIT_CONFIG_NOSYSTEM", b"1"),
            ("GIT_CONFIG_SYSTEM", b"/dev/null"),
            ("GIT_CONFIG_GLOBAL", b"/dev/null"),
            ("GIT_CONFIG_COUNT", b"0"),
            ("GIT_DIR", &gd),
            ("GIT_COMMON_DIR", &common),
            ("GIT_INDEX_FILE", &under(&gd, b"index")),
            ("GIT_WORK_TREE", &work),
            ("GIT_OBJECT_DIRECTORY", &private_objects),
            ("GIT_OPTIONAL_LOCKS", b"0"),
            ("GIT_NO_LAZY_FETCH", b"1"),
            ("GIT_TERMINAL_PROMPT", b"0"),
            ("GIT_LITERAL_PATHSPECS", b"1"),
            ("GIT_ATTR_NOSYSTEM", b"1"),
        ]
        .map(|(name, value): (&str, &[u8])| (name.as_bytes().to_vec(), value.to_vec()))
        .to_vec();
        let private = Self {
            context: context.clone(),
            width: context.format.width(),
            safe: safe.to_vec(),
            path: root,
            gd,
            common,
            work,
            home,
            env,
            odb,
            resolution: None,
        };
        let (_, version) = private.command(runtime, &[b"version"], &[0], Some(VERSION_LIMIT))?;
        if !is_git_version(&version) {
            return Err(RUNTIME_UNAVAILABLE.into());
        }
        let query: [&[u8]; 2] = [b"rev-parse", b"--show-object-format"];
        let (code, format) = private.command(runtime, &query, &[0, 128], None)?;
        if code != 0 || strip(&format) != context.format.name().as_bytes() {
            return Err(UNSUPPORTED_FORMAT.into());
        }
        Ok(private)
    }

    /// `git <安全用のオプション> <args>` を、専用の管理領域だけを指す環境で起動する。
    fn launch(
        &self,
        runtime: &mut Runtime,
        args: &[Vec<u8>],
        input: &[u8],
        limit: Option<u64>,
    ) -> Result<(i32, Vec<u8>), Error> {
        let git = runtime.git.clone().ok_or(RUNTIME_UNAVAILABLE)?;
        let mut argv = vec![git];
        argv.extend_from_slice(&self.safe);
        argv.extend_from_slice(args);
        Ok(runtime.process(&Request {
            input,
            env: Some(&self.env),
            cwd: Some(&self.work),
            output_limit: limit,
            ..Request::new(&argv)
        })?)
    }

    /// 終了値が `allow` に無ければ `git-failed`。値は終了値と標準出力。`limit` は標準出力の、この呼出しだけの上限。
    pub fn command(
        &self,
        runtime: &mut Runtime,
        args: &[&[u8]],
        allow: &[i32],
        limit: Option<u64>,
    ) -> Result<(i32, Vec<u8>), Error> {
        let args: Vec<Vec<u8>> = args.iter().map(|arg| arg.to_vec()).collect();
        let (code, out) = self.launch(runtime, &args, b"", limit)?;
        if !allow.contains(&code) {
            return Err(GIT_FAILED.into());
        }
        Ok((code, out))
    }

    /// 終了値 0 だけを許し、標準出力を返す。
    pub fn git(
        &self,
        runtime: &mut Runtime,
        args: &[&[u8]],
        limit: Option<u64>,
    ) -> Result<Vec<u8>, Error> {
        Ok(self.command(runtime, args, &[0], limit)?.1)
    }

    /// profile を読むための Git(標準出力の上限は、`cat-file blob` が 1MiB、ほかは 16KiB)。
    pub fn profile_backend(&self, runtime: &mut Runtime, args: &[&[u8]]) -> Result<Vec<u8>, Error> {
        let limit = if args.starts_with(&[b"cat-file", b"blob"]) {
            PROFILE_BLOB_LIMIT
        } else {
            PROFILE_LIMIT
        };
        self.git(runtime, args, Some(limit))
    }

    /// 専用の管理領域の中に、新しいファイルを 0600 で作って書く。在れば失敗する。
    pub fn write(&self, runtime: &mut Runtime, target: &[u8], raw: &[u8]) -> Result<(), Error> {
        write(runtime, target, raw)
    }

    /// 参照を解決する。成功した結果だけを保持し、2 回目からは同じ値を返す。
    pub fn refs(&mut self, runtime: &mut Runtime) -> Result<Resolution, Error> {
        self.with_session(runtime, |session, budget| session.refs(budget))
    }

    /// `HEAD` の値。
    pub fn head(&mut self, runtime: &mut Runtime) -> Result<Head, Error> {
        self.with_session(runtime, |session, budget| session.head(budget))
    }

    /// REV の object の名前([`oid`])。
    pub fn oid(
        &mut self,
        runtime: &mut Runtime,
        value: &CodepointString,
        unborn: bool,
    ) -> Result<Option<String>, Error> {
        let width = self.width;
        self.with_session(runtime, |session, budget| {
            oid(value, unborn, width, budget, session)
        })
    }

    /// trait は予算を別の引数で受けるので、`runtime` の予算を取り出して渡し、終わったら(失敗でも)戻す。
    /// 子を起動する間だけ、[`Session::run`] が取り出した予算を `runtime` へ戻す。
    fn with_session<T>(
        &mut self,
        runtime: &mut Runtime,
        body: impl FnOnce(&mut Session<'_>, &mut Budget) -> Result<T, Error>,
    ) -> Result<T, Error> {
        let mut budget = std::mem::take(&mut runtime.budget);
        let mut session = Session {
            runtime: &mut *runtime,
            private: self,
        };
        let result = body(&mut session, &mut budget);
        runtime.budget = budget;
        result
    }

    fn reftable_refs(&self, directory: &[u8], budget: &mut Budget) -> Result<RefMap, Error> {
        let stack = under(directory, b"reftable");
        let format = self.context.format.name();
        match read_stack(OsStr::from_bytes(&stack), format, budget) {
            Ok(stack) => Ok(ref_map(&stack)),
            Err(ReadError::Reftable(failure) | ReadError::Budget(failure)) => Err(failure.into()),
            // パスに NUL を含むときだけ(旧版の `ValueError`)。
            Err(ReadError::Other(_)) => Err(Error::Value),
        }
    }

    /// `packed-refs` と `refs` の下を読む(旧版の `file_refs`)。同じ名前は後の値になる。
    /// 専用の管理領域の中だけを読むので、`Reader` を通さず、量にも足さない。
    fn file_refs(&self, directory: &[u8], budget: &mut Budget) -> Result<RefMap, Error> {
        let mut values = RefMap::new();
        let packed = under(directory, b"packed-refs");
        // 旧版の `os.path.exists` は、調べる失敗の種類を問わず「無い」とする。
        if std::fs::metadata(path(&packed)).is_ok() {
            let raw = std::fs::read(path(&packed)).map_err(io_error)?;
            parse_packed_refs(&raw, self.width, budget, &mut values)?;
        }
        self.visit_refs(&under(directory, b"refs"), b"refs", budget, &mut values)?;
        Ok(values)
    }

    /// 1 つのフォルダの項目を、一覧の順に読む。項目ごとに予算を確かめる。
    fn visit_refs(
        &self,
        folder: &[u8],
        prefix: &[u8],
        budget: &mut Budget,
        values: &mut RefMap,
    ) -> Result<(), Error> {
        if !std::fs::metadata(path(folder)).is_ok_and(|info| info.is_dir()) {
            return Ok(());
        }
        for entry in std::fs::read_dir(path(folder)).map_err(io_error)? {
            let entry = entry.map_err(io_error)?;
            budget.check()?;
            let own = entry.file_name().into_vec();
            // `item` は旧版の `os.scandir` の `e.path` で、`os.path.join` と同じつなぎ方である。
            let (item, name) = (join(folder, &own), under(prefix, &own));
            let is_dir = match entry.file_type() {
                Ok(kind) => kind.is_dir(),
                Err(error) if error.kind() == ErrorKind::NotFound => false,
                Err(error) => return Err(io_error(error)),
            };
            if is_dir {
                self.visit_refs(&item, &name, budget, values)?;
            } else {
                let (oid, target) = parse_loose_ref(&read_head(&item)?, self.width)?;
                values.insert(name, oid, target);
            }
        }
        Ok(())
    }
}

/// `Runtime` と `Private` を一緒に借りて、3 つの trait を本物の Git とファイルで実装する。
struct Session<'a> {
    runtime: &'a mut Runtime,
    private: &'a mut Private,
}

impl GitQuery for Session<'_> {
    fn run(
        &mut self,
        budget: &mut Budget,
        args: &[GitArg],
        input: Option<&[u8]>,
        limit: Option<u64>,
    ) -> Result<(i32, Vec<u8>), Error> {
        let args: Result<Vec<Vec<u8>>, Error> = args.iter().map(GitArg::to_bytes).collect();
        let args = match args {
            Ok(args) => args,
            // 旧版は、予算を確かめてから引数を変換する。変換できたときは `Runtime::process` が始めに確かめる。
            Err(error) => {
                budget.check()?;
                return Err(error);
            }
        };
        // 停止の印は予算の中の共有の値なので、入れ替えても信号が届く。
        std::mem::swap(budget, &mut self.runtime.budget);
        let result = self
            .private
            .launch(self.runtime, &args, input.unwrap_or_default(), limit);
        std::mem::swap(budget, &mut self.runtime.budget);
        result
    }
}

impl RefSource for Session<'_> {
    fn refs(&mut self, budget: &mut Budget) -> Result<Resolution, Error> {
        if let Some(held) = &self.private.resolution {
            return Ok(held.clone());
        }
        let private = &*self.private;
        let (common, local) = match private.context.backend {
            Backend::Reftable => (
                private.reftable_refs(&private.common, budget)?,
                private.reftable_refs(&private.gd, budget)?,
            ),
            Backend::Files => (
                private.file_refs(&private.common, budget)?,
                private.file_refs(&private.gd, budget)?,
            ),
        };
        let same_dir = private.context.gd == private.context.common;
        let resolution = resolve_refs(&common, &local, same_dir, budget, self)?;
        // 失敗は保持しない。次の呼出しは初めから読み直す。
        self.private.resolution = Some(resolution.clone());
        Ok(resolution)
    }
}

impl OidSource for Session<'_> {
    fn head(&mut self, budget: &mut Budget) -> Result<Head, Error> {
        if self.private.context.backend == Backend::Reftable {
            return Ok(head_from_reftable(&self.refs(budget)?)?);
        }
        let raw = read_head(&under(&self.private.gd, b"HEAD"))?;
        let width = self.private.width;
        head_from_file(&raw, width, budget, self)
    }
}

/// ファイルの頭の 4097 バイト(旧版の `open(path,'rb').read(4097)`)。
fn read_head(name: &[u8]) -> Result<Vec<u8>, Error> {
    let file = std::fs::File::open(path(name)).map_err(io_error)?;
    let mut raw = Vec::new();
    file.take(LOOSE_REF_HEAD as u64)
        .read_to_end(&mut raw)
        .map_err(io_error)?;
    Ok(raw)
}

fn ref_map(stack: &Stack) -> RefMap {
    let mut values = RefMap::new();
    for entry in stack.iter() {
        values.insert(entry.name.clone(), entry.oid.clone(), entry.target.clone());
    }
    values
}

fn make_dir(folder: &[u8], mode: u32) -> Result<(), Error> {
    std::fs::DirBuilder::new()
        .mode(mode)
        .create(path(folder))
        .map_err(io_error)
}

/// `os.makedirs(folder, mode=mode, exist_ok=True)`。途中のフォルダは 0777 から umask を引いた権限になる。
fn make_dirs(folder: &[u8], mode: u32) -> Result<(), Error> {
    let (mut head, mut tail) = (dirname(folder), basename(folder));
    if tail.is_empty() {
        (head, tail) = (dirname(head), basename(head));
    }
    if !head.is_empty() && !tail.is_empty() && std::fs::metadata(path(head)).is_err() {
        match make_dirs(head, 0o777) {
            Err(Error::Os(diagnostic_process::EEXIST)) => {}
            other => other?,
        }
        if tail == b"." {
            return Ok(());
        }
    }
    match make_dir(folder, mode) {
        Err(error) if !std::fs::metadata(path(folder)).is_ok_and(|info| info.is_dir()) => {
            Err(error)
        }
        _ => Ok(()),
    }
}

/// 親のフォルダを作り、新しいファイルを 0600 で作って書く(旧版の `write`)。1 回書くごとに予算を確かめる。
fn write(runtime: &mut Runtime, target: &[u8], raw: &[u8]) -> Result<(), Error> {
    make_dirs(dirname(target), 0o700)?;
    // 旧版の `os.open` は、NUL を含むパスで `ValueError` になる(`create_new` では EINVAL になり、見分けられない)。
    if target.contains(&0) {
        return Err(Error::Value);
    }
    let file = diagnostic_process::create_new(target).map_err(Error::Os)?;
    let result = (|| {
        let mut rest = raw;
        while !rest.is_empty() {
            runtime.budget.check()?;
            let block = &rest[..rest.len().min(CHUNK)];
            let count = loop {
                match diagnostic_process::write(file.as_fd(), block) {
                    Err(diagnostic_process::EINTR) => continue,
                    other => break other.map_err(Error::Os)?,
                }
            };
            if count == 0 {
                return Err(WRITE_FAILED.into());
            }
            rest = &rest[count..];
        }
        Ok(())
    })();
    // finally: 閉じる失敗が、元の失敗に代わる。
    diagnostic::close(file)
        .map_err(|error| Error::from(super::reader::ReaderError::from(error)))?;
    result
}

/// 1 つのファイルをコピーする。`missing` が真なら、無ければ何もしない。
fn copy(runtime: &mut Runtime, source: &[u8], target: &[u8], missing: bool) -> Result<(), Error> {
    let kind = Some(DEFAULT_READ_KIND);
    let raw = runtime
        .reader
        .read(&mut runtime.budget, source, COPY_LIMIT, kind, missing)?;
    match raw {
        Some(raw) => write(runtime, target, &raw),
        None => Ok(()),
    }
}

/// フォルダを中身ごとコピーする。無ければ何もしない。フォルダと通常のファイルのほかが在れば失敗する。
fn copy_tree(
    runtime: &mut Runtime,
    source: &[u8],
    target: &[u8],
    depth: usize,
) -> Result<(), Error> {
    if depth > MAX_DEPTH {
        return Err(DEPTH_LIMIT.into());
    }
    let Some(info) = runtime.reader.lstat(&mut runtime.budget, source, true)? else {
        return Ok(());
    };
    if !info.is_dir() {
        return Err(INCOMPLETE_METADATA.into());
    }
    make_dirs(target, 0o700)?;
    for name in runtime
        .reader
        .names(&mut runtime.budget, source, DEFAULT_NAMES_KIND, true)?
    {
        let (from, to) = (under(source, &name), under(target, &name));
        let info = runtime
            .reader
            .lstat(&mut runtime.budget, &from, false)?
            .ok_or(Error::Os(diagnostic::ENOENT))?;
        if info.is_dir() {
            copy_tree(runtime, &from, &to, depth + 1)?;
        } else if info.is_regular() {
            copy(runtime, &from, &to, false)?;
        } else {
            return Err(INCOMPLETE_METADATA.into());
        }
    }
    Ok(())
}

/// 元の object の置き場から、`info/alternates` を深さ優先でたどる(旧版の `odb`)。`order` は見つけた順の実パス。
fn trace_odb(
    runtime: &mut Runtime,
    start: &[u8],
    order: &mut Vec<Vec<u8>>,
    seen: &mut HashSet<Vec<u8>>,
    depth: usize,
) -> Result<(), Error> {
    if depth > MAX_DEPTH {
        return Err(DEPTH_LIMIT.into());
    }
    let place = realpath(&mut runtime.reader, start)?;
    if !seen.insert(place.clone()) {
        return Ok(());
    }
    order.push(place.clone());
    let Runtime { budget, reader, .. } = &mut *runtime;
    reader.directory(budget, &place)?.close()?;
    let raw = reader.read(
        budget,
        &under(&place, b"info/alternates"),
        DEFAULT_READ_LIMIT,
        Some(DEFAULT_READ_KIND),
        true,
    )?;
    for line in splitlines(&raw.unwrap_or_default()) {
        runtime.budget.check()?;
        if line.is_empty() {
            continue;
        }
        let line = if line.starts_with(b"\"") {
            cfield(line)?
        } else {
            line.to_vec()
        };
        trace_odb(runtime, &join(&place, &line), order, seen, depth + 1)?;
    }
    Ok(())
}

/// 専用の管理領域の `config` の中身。元の設定は写さない。
fn config_text(format: HashFormat, backend: Backend) -> String {
    let (sha256, reftable) = (format == HashFormat::Sha256, backend == Backend::Reftable);
    let mut text = format!(
        "[core]\nrepositoryformatversion = {}\nbare = false\n",
        u8::from(sha256 || reftable)
    );
    if sha256 || reftable {
        text.push_str("[extensions]\n");
    }
    if sha256 {
        text.push_str("objectformat = sha256\n");
    }
    if reftable {
        text.push_str("refstorage = reftable\n");
    }
    text
}

/// 専用の `info/alternates` の中身。たどった置き場を 1 行ずつ書き、Git が読める段数を減らさない。
///
/// たどった順(Git と同じ深さ優先)のまま書き、元の `objects` は最後に書く。先に書いたり名前で並べたりすると、
/// 連なりによっては Git が毎回「nesting too deep」を標準エラーへ出し、子の標準エラーの上限を使う。
fn alternates_text(odb: &[Vec<u8>], objects: &[u8]) -> Vec<u8> {
    let mut text = Vec::new();
    for place in odb
        .iter()
        .map(Vec::as_slice)
        .filter(|place| *place != objects)
        .chain([objects])
    {
        text.push(b'"');
        for &byte in place {
            match byte {
                b'\\' => text.extend_from_slice(b"\\\\"),
                b'"' => text.extend_from_slice(b"\\\""),
                b'\n' => text.extend_from_slice(b"\\n"),
                _ => text.push(byte),
            }
        }
        text.extend_from_slice(b"\"\n");
    }
    text
}

/// 旧版の `re.match(rb'git version ([0-9]+)\.([0-9]+)(?:\.|[ \n])', raw)` が一致するか。
fn is_git_version(raw: &[u8]) -> bool {
    fn digits(raw: &[u8]) -> Option<&[u8]> {
        let count = raw.iter().take_while(|byte| byte.is_ascii_digit()).count();
        (count > 0).then(|| &raw[count..])
    }
    raw.strip_prefix(b"git version ")
        .and_then(digits)
        .and_then(|rest| rest.strip_prefix(b"."))
        .and_then(digits)
        .is_some_and(|rest| matches!(rest.first(), Some(b'.' | b' ' | b'\n')))
}

#[cfg(test)]
mod tests {
    use super::super::budget::Kind;
    use super::*;
    use std::cell::Cell;
    use std::rc::Rc;

    fn fresh() -> (Budget, Rc<Cell<u64>>) {
        let calls = Rc::new(Cell::new(0_u64));
        let counter = Rc::clone(&calls);
        let clock = Box::new(move || {
            counter.set(counter.get() + 1);
            0.0
        });
        (
            Budget::for_test(300.0, clock, Kind::ALL.map(Kind::default_limit)),
            calls,
        )
    }

    fn failure(reason: &'static str, code: u8) -> Error {
        Error::Failure(Failure::new(reason, code))
    }

    const A: &str = "1111111111111111111111111111111111111111";
    const B: &str = "2222222222222222222222222222222222222222";
    const C: &str = "abcdef0123456789abcdef0123456789abcdef01";

    type Response = Result<(i32, Vec<u8>), Error>;
    /// 受けた引数の bytes・標準入力・上限。
    type Call = (Vec<Vec<u8>>, Option<Vec<u8>>, Option<u64>);

    #[derive(Default)]
    struct Fake {
        responses: Vec<Response>,
        calls: Vec<Call>,
        refs: Option<Result<Resolution, Error>>,
        refs_calls: u32,
        head: Option<Result<Head, Error>>,
        head_calls: u32,
    }

    impl GitQuery for Fake {
        fn run(
            &mut self,
            _budget: &mut Budget,
            args: &[GitArg],
            input: Option<&[u8]>,
            limit: Option<u64>,
        ) -> Result<(i32, Vec<u8>), Error> {
            let mut raw = Vec::new();
            for arg in args {
                raw.push(arg.to_bytes()?);
            }
            self.calls.push((raw, input.map(<[u8]>::to_vec), limit));
            if self.responses.is_empty() {
                Ok((0, Vec::new()))
            } else {
                self.responses.remove(0)
            }
        }
    }

    impl RefSource for Fake {
        fn refs(&mut self, _budget: &mut Budget) -> Result<Resolution, Error> {
            self.refs_calls += 1;
            self.refs
                .clone()
                .unwrap_or_else(|| Ok(Resolution::default()))
        }
    }

    impl OidSource for Fake {
        fn head(&mut self, _budget: &mut Budget) -> Result<Head, Error> {
            self.head_calls += 1;
            self.head.clone().unwrap_or_else(|| Ok(Head::default()))
        }
    }

    /// (名前, object の名前, 指す先)。
    type Item<'a> = (&'a [u8], Option<&'a str>, Option<&'a [u8]>);

    fn map(items: &[Item<'_>]) -> RefMap {
        let mut out = RefMap::new();
        for (name, oid, target) in items {
            out.insert(
                name.to_vec(),
                oid.map(str::to_owned),
                target.map(<[u8]>::to_vec),
            );
        }
        out
    }

    #[test]
    fn config_has_an_extension_only_when_it_is_needed() {
        let head = |version| format!("[core]\nrepositoryformatversion = {version}\nbare = false\n");
        for (format, backend, expected) in [
            (HashFormat::Sha1, Backend::Files, head(0)),
            (
                HashFormat::Sha256,
                Backend::Files,
                head(1) + "[extensions]\nobjectformat = sha256\n",
            ),
            (
                HashFormat::Sha1,
                Backend::Reftable,
                head(1) + "[extensions]\nrefstorage = reftable\n",
            ),
            (
                HashFormat::Sha256,
                Backend::Reftable,
                head(1) + "[extensions]\nobjectformat = sha256\nrefstorage = reftable\n",
            ),
        ] {
            assert_eq!(config_text(format, backend), expected);
        }
    }

    #[test]
    fn alternates_are_quoted_and_the_own_objects_come_last() {
        let own = b"/own".to_vec();
        let places = [own.clone(), b"/b".to_vec(), b"/a\\\"\n\t\xff".to_vec()];
        assert_eq!(
            alternates_text(&places, &own),
            b"\"/b\"\n\"/a\\\\\\\"\\n\t\xff\"\n\"/own\"\n"
        );
        assert_eq!(alternates_text(&places[..1], &own), b"\"/own\"\n");
    }

    #[test]
    fn git_versions_match_the_legacy_pattern() {
        for good in [
            &b"git version 2.45.1\n"[..],
            b"git version 2.45\n",
            b"git version 2.39 (Apple Git-154)\n",
            b"git version 10.0.windows.1",
            b"git version 2.45 \xff",
        ] {
            assert!(is_git_version(good), "{good:?}");
        }
        for bad in [
            &b""[..],
            b"git version ",
            b"git version 2\n",
            b"git version 2.\n",
            b"git version .45.1",
            b"git version 2.45",
            b"git version 2.45-rc1\n",
            b"git version 2.45\r\n",
            b" git version 2.45.1\n",
            b"git Version 2.45.1\n",
            b"git version  2.45.1\n",
        ] {
            assert!(!is_git_version(bad), "{bad:?}");
        }
    }

    #[test]
    fn valid_ref_checks_each_rule() {
        assert!(valid_ref(b"refs/heads/main"));
        assert!(valid_ref(
            &[b"refs/".as_slice(), &b"a".repeat(1019)].concat()
        ));
        assert!(!valid_ref(
            &[b"refs/".as_slice(), &b"a".repeat(1020)].concat()
        ));
        for bad in [
            &b"heads/main"[..],
            b"refs/",
            b"refs/a.",
            b"refs/a..b",
            b"refs/a@{",
            b"refs//a",
            b"refs/.a",
            b"refs/a.lock",
            b"refs/a b",
            b"refs/a\x7f",
            b"refs/a\x00",
            b"refs/a\\",
            b"refs/a[",
        ] {
            assert!(!valid_ref(bad), "{bad:?}");
        }
        assert!(valid_ref(b"refs/a\xff"));
    }

    #[test]
    fn ref_map_keeps_dict_order() {
        let mut values = map(&[(b"b", Some(A), None), (b"a", Some(A), None)]);
        values.insert(b"b".to_vec(), Some(B.into()), None);
        let names: Vec<&[u8]> = values.iter().map(|(name, _)| name).collect();
        assert_eq!(names, vec![&b"b"[..], b"a"]);
        assert_eq!(values.get(b"b").unwrap().oid.as_deref(), Some(B));
        assert_eq!(values.len(), 2);
        assert!(!values.is_empty());
    }

    #[test]
    fn python_byte_helpers_match_the_legacy_split_rules() {
        assert_eq!(
            splitlines(b"a\nb\r\nc\rd"),
            vec![&b"a"[..], b"b", b"c", b"d"]
        );
        assert_eq!(splitlines(b"a\n"), vec![&b"a"[..]]);
        assert_eq!(splitlines(b"\n\n"), vec![&b""[..], b""]);
        assert_eq!(splitlines(b"a\r\r\n"), vec![&b"a"[..], b""]);
        assert_eq!(splitlines(b""), Vec::<&[u8]>::new());
        assert_eq!(
            splitlines(b"a\x0bb\x0c\x1cc"),
            vec![&b"a\x0bb\x0c\x1cc"[..]]
        );
        assert_eq!(strip(b" \t\n\x0b\x0c\rab \r"), b"ab");
        assert_eq!(strip(b"\x1cab\x1f"), b"\x1cab\x1f");
        assert_eq!(strip(b"  "), b"");
        assert_eq!(
            split_whitespace(b" a\t\x0bb\x1cc  "),
            vec![&b"a"[..], b"b\x1cc"]
        );
    }

    #[test]
    fn packed_refs_check_each_line_first() {
        let (mut budget, calls) = fresh();
        let mut values = RefMap::new();
        let raw = format!("# pack\n{A} refs/heads/a\n^{B}\r\n{B} refs/heads/b\r{A} refs/heads/a\n");
        assert_eq!(
            parse_packed_refs(raw.as_bytes(), 40, &mut budget, &mut values),
            Ok(())
        );
        assert_eq!(calls.get() - 1, 5);
        let names: Vec<&[u8]> = values.iter().map(|(name, _)| name).collect();
        assert_eq!(names, vec![&b"refs/heads/a"[..], b"refs/heads/b"]);
        let bad: [String; 6] = [
            "\n".into(),
            format!("{C}  refs/x\n"),
            format!("{} refs/x\n", C.to_uppercase()),
            format!("{C}\n"),
            format!("{C} refs/x\n {C} refs/y\n"),
            format!("{} refs/x\n", &C[..39]),
        ];
        for raw in bad {
            let (mut budget, _) = fresh();
            let result = parse_packed_refs(raw.as_bytes(), 40, &mut budget, &mut RefMap::new());
            assert_eq!(result, Err(INVALID_REF), "{raw:?}");
        }
        let (mut budget, _) = fresh();
        assert_eq!(
            parse_packed_refs(
                format!("{C} refs/x\n").as_bytes(),
                64,
                &mut budget,
                &mut RefMap::new()
            ),
            Err(INVALID_REF)
        );
        let (mut budget, _) = fresh();
        budget.request_stop();
        assert_eq!(
            parse_packed_refs(b"# x\n", 40, &mut budget, &mut RefMap::new()),
            Err(Failure::new("interrupted", 20))
        );
    }

    #[test]
    fn loose_refs_read_targets_and_object_names() {
        assert_eq!(
            parse_loose_ref(b"ref: refs/heads/a\n\n", 40),
            Ok((None, Some(b"refs/heads/a".to_vec())))
        );
        assert_eq!(
            parse_loose_ref(b"ref: \n", 40),
            Ok((None, Some(Vec::new())))
        );
        assert_eq!(
            parse_loose_ref(format!("{A}\n").as_bytes(), 40),
            Ok((Some(A.into()), None))
        );
        assert_eq!(
            parse_loose_ref(A.as_bytes(), 40),
            Ok((Some(A.into()), None))
        );
        let bad: [String; 6] = [
            format!("{C}\n\n"),
            format!("{C} "),
            format!(" {C}"),
            C.to_uppercase(),
            format!("{C}\r\n"),
            "ref:x".into(),
        ];
        for raw in bad {
            assert_eq!(
                parse_loose_ref(raw.as_bytes(), 40),
                Err(INVALID_REF),
                "{raw:?}"
            );
        }
        assert_eq!(
            parse_loose_ref(format!("{C}\n").as_bytes(), 64),
            Err(INVALID_REF)
        );
    }

    #[test]
    fn loose_refs_and_head_look_only_at_the_first_4097_bytes() {
        // 旧版の read(4097) と同じく、4097 バイトを超える分は見ない。
        let mut long = b"ref: ".to_vec();
        long.extend(b"a".repeat(4092));
        long.push(b'b');
        assert_eq!(long.len(), LOOSE_REF_HEAD + 1);
        assert_eq!(
            parse_loose_ref(&long, 40),
            Ok((None, Some(b"a".repeat(4092))))
        );
        let mut padded = b"ref: refs/heads/a".to_vec();
        padded.extend(b"\n".repeat(5000));
        padded.extend(b"garbage");
        assert_eq!(
            parse_loose_ref(&padded, 40),
            Ok((None, Some(b"refs/heads/a".to_vec())))
        );
        let mut oid_then_text = format!("{C}\n").into_bytes();
        oid_then_text.extend(b"x".repeat(5000));
        assert_eq!(parse_loose_ref(&oid_then_text, 40), Err(INVALID_REF));
        let (mut budget, _) = fresh();
        let mut refs = Fake {
            refs: Some(Ok(Resolution {
                records: vec![record(b"refs/heads/a", Some(A))],
                head: None,
            })),
            ..Fake::default()
        };
        assert_eq!(
            head_from_file(&padded, 40, &mut budget, &mut refs),
            Ok(Head {
                target: Some(b"refs/heads/a".to_vec()),
                oid: Some(A.into())
            })
        );
        assert_eq!(refs.refs_calls, 1);
        let mut oid_padded = C.as_bytes().to_vec();
        oid_padded.extend(b"\n".repeat(5000));
        assert_eq!(
            head_from_file(&oid_padded, 40, &mut budget, &mut refs),
            Err(INVALID_REF.into())
        );
        assert_eq!(refs.refs_calls, 1);
    }

    #[test]
    fn git_arg_bytes_use_surrogateescape() {
        let text = CodepointString::try_from_codepoints(vec![0x61, 0xdc80, 0xdcff, 0xe9]).unwrap();
        assert_eq!(
            GitArg::Text(text).to_bytes(),
            Ok(vec![0x61, 0x80, 0xff, 0xc3, 0xa9])
        );
        for point in [0xd800, 0xdc7f, 0xdd00, 0xdfff] {
            let text = CodepointString::try_from_codepoints(vec![point]).unwrap();
            assert_eq!(GitArg::Text(text).to_bytes(), Err(Error::Unicode));
        }
        assert_eq!(GitArg::Bytes(vec![0xff]).to_bytes(), Ok(vec![0xff]));
    }

    #[test]
    fn resolve_follows_chains_in_dict_order_and_checks_types() {
        let common = map(&[
            (b"refs/heads/b", Some(B), None),
            (b"refs/heads/a", None, Some(b"refs/heads/b")),
            (b"refs/worktree/x", Some(A), None),
            (b"HEAD", None, Some(b"refs/heads/a")),
            (b"FETCH_HEAD", Some(A), None),
            (b"refs/heads/dangling", None, Some(b"refs/heads/none")),
        ]);
        let local = map(&[
            (b"refs/worktree/y", Some(A), None),
            (b"HEAD", Some(A), None),
            (b"refs/heads/z", Some(A), None),
        ]);
        let mut git = Fake {
            responses: vec![Ok((0, format!("{A} tree\n{B} commit\n").into_bytes()))],
            ..Fake::default()
        };
        let (mut budget, calls) = fresh();
        let resolution = resolve_refs(&common, &local, false, &mut budget, &mut git).unwrap();
        assert_eq!(calls.get() - 1, 4);
        assert_eq!(
            resolution.head,
            Some(RefValue {
                oid: Some(A.into()),
                target: None
            })
        );
        let names: Vec<&[u8]> = resolution
            .records
            .iter()
            .map(|r| r.name.as_slice())
            .collect();
        assert_eq!(
            names,
            vec![
                &b"refs/heads/a"[..],
                b"refs/heads/b",
                b"refs/heads/dangling",
                b"refs/worktree/y"
            ]
        );
        assert_eq!(resolution.records[0].oid.as_deref(), Some(B));
        assert!(resolution.records[0].resolved);
        assert!(!resolution.records[2].resolved);
        assert_eq!(git.calls.len(), 1);
        assert_eq!(
            git.calls[0].1.as_deref(),
            Some(format!("{A}\n{B}\n").as_bytes())
        );
        assert_eq!(git.calls[0].2, None);
        // 同じフォルダなら、共有の値をすべて入れ直す(除いた名前は後ろに付く)。
        let mut git = Fake {
            responses: vec![Ok((0, format!("{A} blob\n{B} tag\n").into_bytes()))],
            ..Fake::default()
        };
        let (mut budget, _) = fresh();
        let resolution = resolve_refs(&common, &local, true, &mut budget, &mut git).unwrap();
        assert_eq!(
            resolution.head,
            Some(RefValue {
                oid: None,
                target: Some(b"refs/heads/a".to_vec())
            })
        );
        assert!(
            resolution
                .records
                .iter()
                .any(|r| r.name == b"refs/worktree/x")
        );
    }

    #[test]
    fn resolve_rejects_names_cycles_and_bad_type_rows() {
        let (mut budget, _) = fresh();
        let bad_name = map(&[(b"refs/heads/a..b", Some(A), None)]);
        assert_eq!(
            resolve_refs(
                &bad_name,
                &RefMap::new(),
                true,
                &mut budget,
                &mut Fake::default()
            ),
            Err(INVALID_REF.into())
        );
        let bad_target = map(&[(b"refs/heads/a", None, Some(b"HEAD"))]);
        assert_eq!(
            resolve_refs(
                &bad_target,
                &RefMap::new(),
                true,
                &mut budget,
                &mut Fake::default()
            ),
            Err(INVALID_REF.into())
        );
        let cycle = map(&[
            (b"refs/a", None, Some(b"refs/b")),
            (b"refs/b", None, Some(b"refs/a")),
        ]);
        let (mut budget, calls) = fresh();
        assert_eq!(
            resolve_refs(
                &cycle,
                &RefMap::new(),
                true,
                &mut budget,
                &mut Fake::default()
            ),
            Err(SYMBOLIC_REF_CYCLE.into())
        );
        assert_eq!(calls.get() - 1, 1);
        // 行き着いた名前が無ければ cat-file を起動しない。
        let mut git = Fake::default();
        let (mut budget, _) = fresh();
        let dangling = map(&[(b"refs/a", None, Some(b"refs/b"))]);
        assert!(resolve_refs(&dangling, &RefMap::new(), true, &mut budget, &mut git).is_ok());
        assert!(git.calls.is_empty());
        let one = map(&[(b"refs/a", Some(A), None)]);
        for (rc, out) in [
            (1, format!("{A} commit\n")),
            (0, String::new()),
            (0, format!("{A} commit\n{A} commit\n")),
            (0, format!("{A} commit x\n")),
            (0, format!("{B} commit\n")),
            (0, format!("{A} object\n")),
            (0, format!("{A}\rcommit\n")),
        ] {
            let mut git = Fake {
                responses: vec![Ok((rc, out.clone().into_bytes()))],
                ..Fake::default()
            };
            let (mut budget, _) = fresh();
            assert_eq!(
                resolve_refs(&one, &RefMap::new(), true, &mut budget, &mut git),
                Err(INCOMPLETE_METADATA.into()),
                "{rc} {out:?}"
            );
        }
        for out in [format!("{A}\tcommit\n"), format!(" {A}  commit \r\n")] {
            let mut git = Fake {
                responses: vec![Ok((0, out.into_bytes()))],
                ..Fake::default()
            };
            let (mut budget, _) = fresh();
            assert!(resolve_refs(&one, &RefMap::new(), true, &mut budget, &mut git).is_ok());
        }
        let mut git = Fake {
            responses: vec![Err(Error::Os(2))],
            ..Fake::default()
        };
        let (mut budget, _) = fresh();
        assert_eq!(
            resolve_refs(&one, &RefMap::new(), true, &mut budget, &mut git),
            Err(Error::Os(2))
        );
    }

    fn record(name: &[u8], oid: Option<&str>) -> RefRecord {
        RefRecord {
            name: name.to_vec(),
            oid: oid.map(str::to_owned),
            target: None,
            resolved: oid.is_some(),
        }
    }

    #[test]
    fn heads_follow_the_legacy_order() {
        let (mut budget, _) = fresh();
        let mut refs = Fake {
            refs: Some(Ok(Resolution {
                records: vec![record(b"refs/heads/a", Some(A))],
                head: None,
            })),
            ..Fake::default()
        };
        assert_eq!(
            head_from_file(b"ref: refs/heads/a\n", 40, &mut budget, &mut refs),
            Ok(Head {
                target: Some(b"refs/heads/a".to_vec()),
                oid: Some(A.into())
            })
        );
        assert_eq!(
            head_from_file(b"ref: refs/heads/x\n", 40, &mut budget, &mut refs),
            Ok(Head {
                target: Some(b"refs/heads/x".to_vec()),
                oid: None
            })
        );
        assert_eq!(refs.refs_calls, 2);
        let mut failing = Fake {
            refs: Some(Err(failure("symbolic-ref-cycle", 23))),
            ..Fake::default()
        };
        assert_eq!(
            head_from_file(format!("{A}\n").as_bytes(), 40, &mut budget, &mut failing),
            Ok(Head {
                target: None,
                oid: Some(A.into())
            })
        );
        assert_eq!(
            head_from_file(b"ref: heads/a\n", 40, &mut budget, &mut failing),
            Err(INVALID_REF.into())
        );
        assert_eq!(
            head_from_file(b"ref: refs/heads/a\n", 40, &mut budget, &mut failing),
            Err(failure("symbolic-ref-cycle", 23))
        );
        assert_eq!(
            head_from_file(format!("{A}\n").as_bytes(), 64, &mut budget, &mut failing),
            Err(INVALID_REF.into())
        );
        assert_eq!(failing.refs_calls, 1);
        assert_eq!(
            head_from_reftable(&Resolution::default()),
            Err(INCOMPLETE_METADATA)
        );
        let symbolic = Resolution {
            records: vec![record(b"refs/heads/a", Some(A))],
            head: Some(RefValue {
                oid: None,
                target: Some(b"refs/heads/a".to_vec()),
            }),
        };
        assert_eq!(
            head_from_reftable(&symbolic),
            Ok(Head {
                target: Some(b"refs/heads/a".to_vec()),
                oid: Some(A.into())
            })
        );
        let direct = Resolution {
            records: Vec::new(),
            head: Some(RefValue {
                oid: Some("x".into()),
                target: None,
            }),
        };
        assert_eq!(
            head_from_reftable(&direct),
            Ok(Head {
                target: None,
                oid: Some("x".into())
            })
        );
        let invalid = Resolution {
            records: Vec::new(),
            head: Some(RefValue {
                oid: None,
                target: Some(b"HEAD".to_vec()),
            }),
        };
        assert_eq!(head_from_reftable(&invalid), Err(INVALID_REF));
    }

    fn text(value: &str) -> CodepointString {
        CodepointString::from(value)
    }

    #[test]
    fn oid_follows_the_legacy_order() {
        let (mut budget, _) = fresh();
        // 生まれていない HEAD。
        let mut source = Fake::default();
        assert_eq!(
            oid(&text("HEAD"), true, 40, &mut budget, &mut source),
            Ok(None)
        );
        assert_eq!(
            oid(&text("HEAD"), false, 40, &mut budget, &mut source),
            Err(REVISION_UNAVAILABLE.into())
        );
        assert!(source.calls.is_empty());
        // refs/ と記録 0 件は、孤立したサロゲートでも変換しない。
        let lone =
            CodepointString::try_from_codepoints(vec![114, 101, 102, 115, 47, 0xd800]).unwrap();
        assert_eq!(
            oid(&lone, false, 40, &mut budget, &mut source),
            Err(REVISION_UNAVAILABLE.into())
        );
        source.refs = Some(Ok(Resolution {
            records: vec![record(b"refs/x", Some(A))],
            head: None,
        }));
        assert_eq!(
            oid(&lone, false, 40, &mut budget, &mut source),
            Err(Error::Unicode)
        );
        // 16 進はそのまま rev-parse へ渡す。
        let mut source = Fake {
            responses: vec![Ok((0, format!(" {A}\n").into_bytes()))],
            ..Fake::default()
        };
        assert_eq!(
            oid(&text(A), false, 40, &mut budget, &mut source),
            Ok(Some(A.into()))
        );
        assert_eq!(
            source.calls[0].0.last().unwrap(),
            &format!("{A}^{{commit}}").into_bytes()
        );
        assert_eq!(source.calls[0].0[0], b"rev-parse");
        assert_eq!(source.calls[0].1, None);
        assert_eq!(source.calls[0].2, Some(4096));
        for (rc, out, expected) in [
            (129, String::new(), failure("git-failed", 23)),
            (1, String::new(), failure("revision-unavailable", 23)),
            (128, String::new(), failure("revision-unavailable", 23)),
            (0, format!("{A}x"), failure("revision-unavailable", 23)),
            (0, "\u{e9}".to_string(), Error::Unicode),
        ] {
            let mut source = Fake {
                responses: vec![Ok((rc, out.into_bytes()))],
                ..Fake::default()
            };
            assert_eq!(
                oid(&text("main"), false, 40, &mut budget, &mut source),
                Err(expected)
            );
        }
        // 置き換えた後の値が HEAD のときだけ、:129 で head を呼ぶ。
        let mut source = Fake {
            responses: vec![Ok((1, Vec::new()))],
            refs: Some(Ok(Resolution {
                records: vec![record(b"refs/x", Some("HEAD"))],
                head: None,
            })),
            ..Fake::default()
        };
        assert_eq!(
            oid(&text("refs/x"), true, 40, &mut budget, &mut source),
            Ok(None)
        );
        assert_eq!(source.head_calls, 1);
        let mut source = Fake {
            responses: vec![Ok((1, Vec::new()))],
            head: Some(Ok(Head {
                target: None,
                oid: Some(A.into()),
            })),
            ..Fake::default()
        };
        assert_eq!(
            oid(&text("HEAD"), true, 40, &mut budget, &mut source),
            Err(REVISION_UNAVAILABLE.into())
        );
        assert_eq!(source.head_calls, 1);
        // rev-parse の値の孤立したサロゲート: U+DC80 は通り、U+D800 は変換で失敗する。
        let escaped = CodepointString::try_from_codepoints(vec![0xdc80]).unwrap();
        let mut source = Fake {
            responses: vec![Ok((0, format!("{A}\n").into_bytes()))],
            ..Fake::default()
        };
        assert_eq!(
            oid(&escaped, false, 40, &mut budget, &mut source),
            Ok(Some(A.into()))
        );
        assert_eq!(source.calls[0].0.last().unwrap(), b"\x80^{commit}");
        let surrogate = CodepointString::try_from_codepoints(vec![0xd800]).unwrap();
        let mut source = Fake::default();
        assert_eq!(
            oid(&surrogate, false, 40, &mut budget, &mut source),
            Err(Error::Unicode)
        );
        assert!(source.calls.is_empty());
    }
}
