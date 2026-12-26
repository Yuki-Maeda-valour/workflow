//! 除外の計画の型・出典・追加・実行の直前の指紋・公開(R4D-4)。旧版 `diagnostic-plan.py` と同じ順で処理する。
//!
//! - 計画は JSON の値のまま持つ。旧版は、作った計画にも読んだ計画にも同じ検査を同じ順で当てるので、型の付いた構造体へ直すと、
//!   型の誤りと値の誤りの順が変わる。外へは、検査を通った [`Plan`] だけを出す。
//! - 出典・glob・ERE は「無ければ末尾に足す」だけで、在るものを消さない・並べ替えない。
//! - 計画のファイルは、新しい名前にだけ作る。在るファイルを上書きしない。前の計画のファイルは変えない。
use super::args::{Args, Stop, Word, hex_text, is_text};
use super::budget::{Budget, Failure};
use super::json::{
    self, DecodeError, Dict, EncodeError, Value, b64, digest, encoded, encoded_unicode,
    fingerprint, keys, unb64,
};
use super::matcher::Matcher;
use super::paths::encode_utf8;
use super::private::Private;
use super::profile::{self, PROFILE_PATH, ProfileError};
use super::reader::{
    DEFAULT_OWNER_CODE, DEFAULT_READ_KIND, DEFAULT_READ_LIMIT, ReaderError, basename, dirname,
};
use super::request::{
    SCHEMA, at, distinct_texts, in_range, is_any, is_hex, is_str, number, same, validate_request,
};
use super::runtime::{Runtime, is_within, join, realpath};
use super::state::{Error, State, under};
use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_core::s3d_profile::validate_glob;
use dev_workflow_platform::{diagnostic as os, diagnostic_process};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::os::fd::{AsFd, BorrowedFd};

const PLAN_KEYS: &str = "version state_binding context_id management_binding parent_plan_sha256 \
     prepared_request source_checks policies default_policy";
const POLICY_KEYS: &str = "context_id root_kind root_prefix_b64 history_origin start_kind \
     branch_provenance sources globs eres";
const SOURCE_KEYS: &str = "role commit_oid profile_blob_oid profile_sha256 absent";
const CHECK_KEYS: &str = "context_id root_prefix_b64 current_profile head resolved_refs";
const REQUEST_KEYS: &str = "operation options resolved_revisions";
const ROLES: [&str; 9] = [
    "current",
    "base",
    "start",
    "branch",
    "held-head",
    "extra",
    "observed-current",
    "observed-head",
    "observed-ref",
];
const DEFAULT_POLICY: &str = "snapshot-v1";
/// 計画にいつも入れる glob。
pub const DEFAULT_PATHS: [&str; 3] = [".env", ".env.*", ".dev.vars"];
/// 計画のファイルの大きさの上限(16MiB)。
const MAX_PLAN_BYTES: u64 = 16 * 1024 * 1024;
/// 1 つの式の長さの上限(UTF-8 のバイト数)。
const MAX_EXPRESSION: usize = 65536;
/// 計画の全部の式の量と、出典の数の上限。
const MAX_EXPRESSIONS: usize = 1024 * 1024;
const MAX_SOURCES: usize = 2000;
/// 空の tree の名前を求める Git の標準出力の上限(旧版の `limit=128`)。
const EMPTY_TREE_LIMIT: u64 = 128;
/// 1 回に読み書きする最大のバイト数。
const CHUNK: usize = 65536;

const PLAN_BINDING: Failure = Failure::new("plan-binding", 22);
const PLAN_SOURCES: Failure = Failure::new("plan-sources", 22);
const PLAN_UNPREPARED: Failure = Failure::new("plan-unprepared", 22);
const PLAN_LIMIT: Failure = Failure::new("plan-limit", 20);
const EXPRESSION_LIMIT: Failure = Failure::new("expression-limit", 20);
const INVALID_EXPRESSION: Failure = Failure::new("profile-invalid", 2);
const PROFILE_INVALID: Failure = Failure::new("profile-invalid", 23);
const SOURCE_CHANGED: Failure = Failure::new("source-changed", 20);
const SOURCE_OID: Failure = Failure::new("source-oid", 2);
const OTHER_SOURCE_OID: Failure = Failure::new("source-oid", 22);
const DUPLICATE_CONTEXT: Failure = Failure::new("duplicate-context", 22);
const MISSING_ANCESTOR: Failure = Failure::new("missing-ancestor-policy", 22);
const MISSING_MANAGEMENT: Failure = Failure::new("missing-management-policy", 22);
const CONTEXT_START: Failure = Failure::new("context-start", 2);
const CONTEXT_BINDING: Failure = Failure::new("context-binding", 22);
const PREPARATION_STALE: Failure = Failure::new("preparation-stale", 22);
const OUT_LOCATION: Failure = Failure::new("out-location", 2);
const OUT_PARENT: Failure = Failure::new("out-parent", 2);
const OUT_EXISTS: Failure = Failure::new("out-exists", 2);
const OUT_CHANGED: Failure = Failure::new("out-changed", 20);
const WRITE_FAILED: Failure = Failure::new("write-failed", 20);

impl From<ProfileError> for Stop {
    fn from(error: ProfileError) -> Self {
        match error {
            ProfileError::Invalid => PROFILE_INVALID.into(),
            ProfileError::Other(error) => error.into(),
        }
    }
}

/// 書き出しの失敗(旧版の `ValueError`)。
fn encode_error(_: EncodeError) -> Stop {
    Stop::Error(Error::Value)
}

// ---------------------------------------------------------------- 計画

/// 検査を通った計画。欄を外から書き換える口は無い。作る道は [`load`]・[`prepare_initial`]・[`extend`] だけである。
#[derive(Clone, Debug, PartialEq)]
pub struct Plan(Value);

impl Plan {
    /// 計画の全部の値(読むだけ)。
    pub fn value(&self) -> &Value {
        &self.0
    }

    /// 選んだ context の番号。
    pub fn context_id(&self) -> usize {
        context_of(&self.0)
    }

    /// 方針の並び。
    pub fn policies(&self) -> &[Value] {
        items(at(&self.0, "policies"))
    }

    /// 準備した操作(準備していなければ `None`)。
    pub fn prepared_request(&self) -> Option<&Value> {
        match at(&self.0, "prepared_request") {
            Value::Null => None,
            value => Some(value),
        }
    }
}

fn items(value: &Value) -> &[Value] {
    match value {
        Value::List(items) => items,
        _ => &[],
    }
}

/// 検査を通った値の `context_id`。
pub(super) fn context_of(value: &Value) -> usize {
    match at(value, "context_id") {
        Value::Int(number) => number
            .to_i64()
            .and_then(|number| usize::try_from(number).ok())
            .unwrap_or(usize::MAX),
        _ => usize::MAX,
    }
}

/// 検査を通った方針の、文字列の並びの欄。
pub(super) fn texts<'a>(policy: &'a Value, key: &str) -> impl Iterator<Item = &'a CodepointString> {
    items(at(policy, key)).iter().filter_map(|item| match item {
        Value::Str(text) => Some(text),
        _ => None,
    })
}

fn state_binding(state: &State) -> Value {
    let mut value = Dict::new();
    value.insert_str("manifest_sha256", Value::str(&state.manifest_sha256));
    value.insert_str("snapshot_sha256", Value::str(&state.snapshot_sha256));
    Value::Dict(value)
}

fn is_index(value: &Value, state: &State) -> bool {
    in_range(value, 0, state.contexts().len() as i64 - 1)
}

fn is_null_or_hex(value: &Value, width: usize) -> bool {
    matches!(value, Value::Null) || is_hex(value, width)
}

/// 鍵・型・値の範囲・保護記録との結び付き・出典の数・式の長さ・全体の量を、決まった順に確かめる(旧版の `schema`)。
fn schema(plan: Value, state: &State) -> Result<Plan, Stop> {
    keys(&plan, PLAN_KEYS)?;
    let version = at(&plan, "version");
    let context = at(&plan, "context_id");
    if !in_range(version, 1, 1)
        || !matches!(context, Value::Int(_))
        || !is_str(at(&plan, "default_policy"), DEFAULT_POLICY)
    {
        return Err(SCHEMA.into());
    }
    let binding = at(&plan, "state_binding");
    let management = at(&plan, "management_binding");
    keys(binding, "manifest_sha256 snapshot_sha256")?;
    keys(management, "context_id relative_prefix_b64 identity_chain")?;
    let hashes = ["manifest_sha256", "snapshot_sha256"];
    if hashes.iter().any(|key| !is_hex(at(binding, key), 64)) {
        return Err(SCHEMA.into());
    }
    let Value::List(chain) = at(management, "identity_chain") else {
        return Err(SCHEMA.into());
    };
    if !matches!(at(management, "context_id"), Value::Int(_)) {
        return Err(SCHEMA.into());
    }
    unb64(at(management, "relative_prefix_b64"))?;
    for entry in chain {
        keys(entry, "component_b64 dev ino type")?;
        unb64(at(entry, "component_b64"))?;
        let numbers = ["dev", "ino"];
        if !is_str(at(entry, "type"), "directory")
            || numbers
                .iter()
                .any(|key| !matches!(at(entry, key), Value::Int(_)))
        {
            return Err(SCHEMA.into());
        }
    }
    if !same(binding, &state_binding(state)) || !same(management, &state.management.to_json()) {
        return Err(PLAN_BINDING.into());
    }
    if !is_index(context, state) {
        return Err(PLAN_BINDING.into());
    }
    let (Value::List(policies), Value::List(checks)) =
        (at(&plan, "policies"), at(&plan, "source_checks"))
    else {
        return Err(SCHEMA.into());
    };
    if !is_null_or_hex(at(&plan, "parent_plan_sha256"), 64) {
        return Err(SCHEMA.into());
    }
    let mut seen = HashSet::new();
    let mut total = Total::default();
    for policy in policies {
        check_policy(policy, state, &mut seen, &mut total)?;
    }
    if total.sources > MAX_SOURCES || total.expressions > MAX_EXPRESSIONS {
        return Err(PLAN_LIMIT.into());
    }
    check_preparation(&plan, checks, state)?;
    Ok(Plan(plan))
}

/// 計画の全部の方針の量。
#[derive(Default)]
struct Total {
    sources: usize,
    expressions: usize,
}

/// 1 つの方針を確かめる。`seen` は、前の方針の番号と根。
fn check_policy(
    policy: &Value,
    state: &State,
    seen: &mut HashSet<(usize, Vec<u8>)>,
    total: &mut Total,
) -> Result<(), Stop> {
    keys(policy, POLICY_KEYS)?;
    if !is_index(at(policy, "context_id"), state) {
        return Err(SCHEMA.into());
    }
    let context = context_of(policy);
    let encoded_prefix = at(policy, "root_prefix_b64");
    let prefix = unb64(encoded_prefix)?;
    let rooted = !prefix.is_empty();
    if !seen.insert((context, prefix)) {
        return Err(SCHEMA.into());
    }
    let kind = at(policy, "root_kind");
    if is_str(kind, "worktree") {
        if rooted {
            return Err(PLAN_BINDING.into());
        }
    } else if is_str(kind, "management") {
        if context != 0 || !rooted || !is_str(encoded_prefix, &b64(&state.management.prefix)) {
            return Err(PLAN_BINDING.into());
        }
    } else {
        return Err(SCHEMA.into());
    }
    let origin = at(policy, "history_origin");
    let start = at(policy, "start_kind");
    let from_context = is_str(origin, "context-start");
    let no_start = matches!(start, Value::Null);
    if !(from_context || is_str(origin, "task"))
        || !(no_start || is_any(start, &["new-invocation", "resume-invocation"]))
        || from_context != no_start
    {
        return Err(SCHEMA.into());
    }
    let Value::List(sources) = at(policy, "sources") else {
        return Err(SCHEMA.into());
    };
    let width = state.contexts()[context].format.width();
    let mut counts: HashMap<&str, usize> = HashMap::new();
    let mut unique = HashSet::new();
    for source in sources {
        total.sources += 1;
        let role = check_source(source, width)?;
        *counts.entry(role).or_default() += 1;
        if !unique.insert(encoded(source).map_err(encode_error)?) {
            return Err(SCHEMA.into());
        }
    }
    let count = |role: &str| counts.get(role).copied().unwrap_or(0);
    let mut needed = vec!["current", "held-head"];
    if !from_context {
        needed.extend(["base", "start"]);
    }
    if needed.into_iter().any(|role| count(role) != 1) {
        return Err(PLAN_SOURCES.into());
    }
    let provenance = at(policy, "branch_provenance");
    let recorded = is_str(provenance, "workflow-recorded");
    if !(recorded || is_str(provenance, "not-recorded")) || count("branch") != usize::from(recorded)
    {
        return Err(PLAN_SOURCES.into());
    }
    for key in ["globs", "eres"] {
        for expression in distinct_texts(at(policy, key))? {
            let raw = encode_utf8(expression).map_err(|_| SCHEMA)?;
            if raw.is_empty() || raw.len() > MAX_EXPRESSION {
                return Err(EXPRESSION_LIMIT.into());
            }
            total.expressions += raw.len();
            if key == "globs" {
                validate_glob(expression).map_err(|_| INVALID_EXPRESSION)?;
            }
        }
    }
    if DEFAULT_PATHS
        .iter()
        .any(|path| !texts(policy, "globs").any(|glob| is_text(glob, path)))
    {
        return Err(PLAN_SOURCES.into());
    }
    Ok(())
}

/// 1 つの出典を確かめ、役割を返す。
fn check_source(source: &Value, width: usize) -> Result<&'static str, Stop> {
    keys(source, SOURCE_KEYS)?;
    let role = ROLES
        .iter()
        .find(|role| is_str(at(source, "role"), role))
        .ok_or(SCHEMA)?;
    let Value::Bool(absent) = *at(source, "absent") else {
        return Err(SCHEMA.into());
    };
    let (commit, blob, sha) = (
        at(source, "commit_oid"),
        at(source, "profile_blob_oid"),
        at(source, "profile_sha256"),
    );
    let none = |value: &Value| matches!(value, Value::Null);
    let good = is_null_or_hex(sha, 64)
        && is_null_or_hex(commit, width)
        && is_null_or_hex(blob, width)
        && if absent {
            none(sha) && none(blob)
        } else {
            !none(sha)
        }
        && if ["current", "observed-current"].contains(role) {
            none(commit) && none(blob)
        } else {
            absent || !(none(blob) || none(commit))
        };
    if good { Ok(role) } else { Err(SCHEMA.into()) }
}

/// 準備した操作と指紋の形を確かめる(旧版の `schema_checks`)。
fn check_preparation(plan: &Value, checks: &[Value], state: &State) -> Result<(), Stop> {
    let request = at(plan, "prepared_request");
    if matches!(request, Value::Null) {
        return if checks.is_empty() {
            Ok(())
        } else {
            Err(SCHEMA.into())
        };
    }
    validate_request(request, state.contexts()[context_of(plan)].format.width())?;
    for check in checks {
        keys(check, CHECK_KEYS)?;
        if !is_index(at(check, "context_id"), state) {
            return Err(SCHEMA.into());
        }
        unb64(at(check, "root_prefix_b64"))?;
        let width = state.contexts()[context_of(check)].format.width();
        check_profile_record(at(check, "current_profile"))?;
        let head = at(check, "head");
        keys(head, "symbolic_target_b64 oid")?;
        if !is_null_or_hex(at(head, "oid"), width) {
            return Err(SCHEMA.into());
        }
        let target = at(head, "symbolic_target_b64");
        if !matches!(target, Value::Null) {
            unb64(target)?;
        }
        let Value::List(refs) = at(check, "resolved_refs") else {
            return Err(SCHEMA.into());
        };
        let mut seen = HashSet::new();
        for item in refs {
            keys(item, "name_b64 oid")?;
            let name = unb64(at(item, "name_b64"))?;
            if !is_null_or_hex(at(item, "oid"), width) || !seen.insert(name) {
                return Err(SCHEMA.into());
            }
        }
    }
    Ok(())
}

/// 指紋の中の、今の機密指定の記録の形を確かめる。
fn check_profile_record(record: &Value) -> Result<(), Stop> {
    keys(record, "absent sha256 metadata")?;
    let (sha, metadata) = (at(record, "sha256"), at(record, "metadata"));
    let good = match at(record, "absent") {
        Value::Bool(true) => matches!((sha, metadata), (Value::Null, Value::Null)),
        Value::Bool(false) if is_hex(sha, 64) => {
            keys(metadata, "dev ino type mode size mtime_ns ctime_ns")?;
            let numbers = ["dev", "ino", "mode", "size", "mtime_ns", "ctime_ns"];
            is_str(at(metadata, "type"), "regular")
                && numbers
                    .iter()
                    .all(|key| matches!(at(metadata, key), Value::Int(_)))
        }
        _ => false,
    };
    if good { Ok(()) } else { Err(SCHEMA.into()) }
}

/// 計画が効かせる除外の確認用の値(旧版の `effective`)。方針を根の順に並べ、glob と ERE だけを見る。
pub fn effective(plan: &Plan) -> Result<String, Stop> {
    let mut policies = Vec::new();
    for policy in plan.policies() {
        let mut item = Dict::new();
        for key in [
            "context_id",
            "root_kind",
            "root_prefix_b64",
            "globs",
            "eres",
        ] {
            item.insert_str(key, at(policy, key).clone());
        }
        let place = (context_of(policy), unb64(at(policy, "root_prefix_b64"))?);
        policies.push((place, Value::Dict(item)));
    }
    policies.sort_by(|left, right| left.0.cmp(&right.0));
    let policies = policies.into_iter().map(|(_, item)| item).collect();
    let mut value = Dict::new();
    value.insert_str("policies", Value::List(policies));
    value.insert_str("default_policy", Value::str(DEFAULT_POLICY));
    let raw = encoded_unicode(&Value::Dict(value)).map_err(encode_error)?;
    Ok(digest(&raw))
}

/// 計画のファイルを読む(旧版の `load`)。`expected` は、渡された sha256。
///
/// `depth` は、旧版で `load` を呼ぶフレームも数えた `load` の深さ(入口から直接なら 3、`prepare_initial` か `extend` から
/// なら 4)。深すぎる入れ子が `RecursionError` になる境目を、旧版と同じにする。
pub fn load(
    runtime: &mut Runtime,
    state: &State,
    path: &[u8],
    expected: &str,
    depth: usize,
) -> Result<Plan, Stop> {
    let path = runtime.reader.abspath(path)?;
    let raw = read_plan(runtime, &path).map_err(|error| match error {
        ReaderError::Failure(failure) if failure.code == 20 => Stop::from(failure),
        ReaderError::Nul => Stop::from(error),
        ReaderError::Failure(_) | ReaderError::Os(_) => PLAN_BINDING.into(),
    })?;
    if digest(&raw) != expected {
        return Err(PLAN_BINDING.into());
    }
    let value = json::decode(&raw, depth).map_err(|error| match error {
        DecodeError::Schema => Stop::from(SCHEMA),
        DecodeError::Recursion => Stop::Internal,
    })?;
    schema(value, state)
}

/// 親のフォルダとファイルの所有者を確かめて、読む。
fn read_plan(runtime: &mut Runtime, path: &[u8]) -> Result<Vec<u8>, ReaderError> {
    let Runtime { budget, reader, .. } = runtime;
    reader.owner(budget, dirname(path), None, DEFAULT_OWNER_CODE)?;
    reader.owner(budget, path, None, DEFAULT_OWNER_CODE)?;
    let kind = Some(DEFAULT_READ_KIND);
    reader
        .read(budget, path, DEFAULT_READ_LIMIT, kind, false)?
        .ok_or(ReaderError::Os(os::ENOENT))
}

// ---------------------------------------------------------------- 出典

/// 今の機密指定の中身(無ければ `None`)と、指紋に書く記録。
pub type CurrentProfile = (Option<Vec<u8>>, Value);

/// 方針の根の、今の機密指定を読む(旧版の `current`)。`Reader` の記録とも照らす。
pub fn current(
    runtime: &mut Runtime,
    state: &State,
    policy: &Value,
) -> Result<CurrentProfile, Stop> {
    let context = state
        .contexts()
        .get(context_of(policy))
        .ok_or(CONTEXT_BINDING)?;
    let prefix = unb64(at(policy, "root_prefix_b64"))?;
    let root = if prefix.is_empty() {
        context.wt.clone()
    } else {
        join(&context.wt, &prefix)
    };
    let Runtime { budget, reader, .. } = runtime;
    let folder = reader.directory(budget, &root)?;
    let found = profile::current(folder.as_fd(), budget);
    folder.close()?;
    let found = found?;
    let path = under(&root, PROFILE_PATH);
    let now = reader.lstat(budget, &path, true)?;
    let mut record = Dict::new();
    let Some((raw, held)) = found else {
        if now.is_some() {
            return Err(SOURCE_CHANGED.into());
        }
        record.insert_str("absent", Value::Bool(true));
        record.insert_str("sha256", Value::Null);
        record.insert_str("metadata", Value::Null);
        return Ok((None, Value::Dict(record)));
    };
    let now = now
        .filter(|now| {
            fingerprint(now) == fingerprint(&held)
                && now.is_regular()
                && raw.len() as i64 == now.size
        })
        .ok_or(SOURCE_CHANGED)?;
    let expected = (fingerprint(&now), digest(&raw));
    if reader
        .file_record(&path)
        .is_some_and(|old| *old != expected)
    {
        return Err(SOURCE_CHANGED.into());
    }
    record.insert_str("absent", Value::Bool(false));
    record.insert_str("sha256", Value::str(&expected.1));
    record.insert_str("metadata", json::metadata(&now));
    reader.put_file_record(&path, expected);
    Ok((Some(raw), Value::Dict(record)))
}

/// 並びの欄の末尾に足す。在るものは、消さず、並べ替えない。
fn append(policy: &mut Dict, key: &str, more: Vec<Value>) {
    let held = policy.insert_str(key, Value::Null);
    let mut list = match held {
        Some(Value::List(list)) => list,
        _ => Vec::new(),
    };
    list.extend(more);
    policy.insert_str(key, Value::List(list));
}

/// 文字列の並びの欄に、無い物だけを足す。
fn append_missing(policy: &mut Value, key: &str, values: &[CodepointString]) {
    let mut seen: HashSet<CodepointString> = texts(policy, key).cloned().collect();
    let more = values
        .iter()
        .filter(|value| seen.insert((*value).clone()))
        .map(|value| Value::Str(value.clone()))
        .collect();
    if let Value::Dict(policy) = policy {
        append(policy, key, more);
    }
}

/// 出典と、その中の指定を、無ければ末尾に足す。
fn add_profile(
    policy: &mut Value,
    role: &str,
    commit: Option<&str>,
    blob: Option<&str>,
    raw: Option<&[u8]>,
) -> Result<(), Stop> {
    let optional = |value: Option<&str>| value.map_or(Value::Null, Value::str);
    let mut source = Dict::new();
    source.insert_str("role", Value::str(role));
    source.insert_str("commit_oid", optional(commit));
    source.insert_str("profile_blob_oid", optional(blob));
    source.insert_str("profile_sha256", optional(raw.map(digest).as_deref()));
    source.insert_str("absent", Value::Bool(raw.is_none()));
    let source = Value::Dict(source);
    if !items(at(policy, "sources"))
        .iter()
        .any(|held| same(held, &source))
        && let Value::Dict(policy) = policy
    {
        append(policy, "sources", vec![source]);
    }
    if let Some(raw) = raw {
        append_missing(policy, "globs", &profile::patterns(raw)?);
    }
    Ok(())
}

/// commit の中の機密指定を、出典に足す(旧版の `add_source`)。`oid` が無ければ「無い commit」とする。
fn add_source(
    runtime: &mut Runtime,
    private: &Private,
    policy: &mut Value,
    role: &str,
    oid: Option<&str>,
) -> Result<(), Stop> {
    let mut found = None;
    if let Some(oid) = oid {
        let prefix = unb64(at(policy, "root_prefix_b64"))?;
        let path = if prefix.is_empty() {
            PROFILE_PATH.to_vec()
        } else {
            under(&prefix, PROFILE_PATH)
        };
        found = profile::from_ref(runtime, private, oid, &path)?;
    }
    let (blob, raw) = found.unzip();
    add_profile(policy, role, oid, blob.as_deref(), raw.as_deref())
}

/// 渡された commit の名前を確かめる(旧版の `source_oid`)。空の tree の名前なら、「無い commit」(`None`)とする。
fn source_oid(
    runtime: &mut Runtime,
    private: &mut Private,
    value: &Word,
) -> Result<Option<String>, Stop> {
    // 旧版の `re.fullmatch(…, [])`(`TypeError`)。
    let Word::Text(text) = value else {
        return Err(Stop::Internal);
    };
    let name = hex_text(text, private.width).ok_or(SOURCE_OID)?;
    let args: [&[u8]; 4] = [b"hash-object", b"-t", b"tree", b"--stdin"];
    let empty = private.git(runtime, &args, Some(EMPTY_TREE_LIMIT))?;
    let empty = String::from_utf8(empty).map_err(|_| Error::Unicode)?;
    // `bytes.strip()` は、ASCII の 6 つの空白だけを除く。
    let empty = empty.trim_matches(|c: char| matches!(c, ' ' | '\x09'..='\x0d'));
    if name == empty {
        return Ok(None);
    }
    if private.oid(runtime, text, false)?.as_deref() != Some(name.as_str()) {
        return Err(OTHER_SOURCE_OID.into());
    }
    Ok(Some(name))
}

/// context の番号ごとの、専用の管理領域。最初に使うときに 1 回だけ作り、使い回す。作るのに失敗したものは持たない。
pub struct Privates {
    safe: Vec<Vec<u8>>,
    made: BTreeMap<usize, Private>,
}

impl Privates {
    /// `safe` は、Git の安全用のオプションの並び。
    pub fn new(safe: Vec<Vec<u8>>) -> Self {
        Self {
            safe,
            made: BTreeMap::new(),
        }
    }

    pub fn get(
        &mut self,
        runtime: &mut Runtime,
        state: &State,
        context: usize,
    ) -> Result<&mut Private, Stop> {
        use std::collections::btree_map::Entry;
        match self.made.entry(context) {
            Entry::Occupied(entry) => Ok(entry.into_mut()),
            Entry::Vacant(entry) => {
                let context = state.contexts().get(context).ok_or(CONTEXT_BINDING)?;
                Ok(entry.insert(Private::new(runtime, context, &self.safe)?))
            }
        }
    }
}

// ---------------------------------------------------------------- 計画の追加

/// 渡された番号(保護記録との結び付けで、範囲は確かめてある)。
fn chosen_context(args: &Args, state: &State) -> Result<usize, Stop> {
    args.context_id
        .to_i64()
        .and_then(|number| usize::try_from(number).ok())
        .filter(|&number| number < state.contexts().len())
        .ok_or_else(|| CONTEXT_BINDING.into())
}

/// 最初の計画を作るか、渡された計画に次の context を足す(旧版の `prepare_initial`)。
pub fn prepare_initial(
    runtime: &mut Runtime,
    state: &State,
    privates: &mut Privates,
    args: &Args,
) -> Result<Plan, Stop> {
    let mut plan = Dict::new();
    let mut parent = Value::Null;
    if let Some((path, sha)) = &args.carry_plan {
        if let Value::Dict(held) = load(runtime, state, path, sha, 4)?.0 {
            plan = held;
        }
        parent = Value::str(sha);
    } else {
        plan.insert_str("version", number(1));
        plan.insert_str("state_binding", state_binding(state));
        plan.insert_str("management_binding", state.management.to_json());
        plan.insert_str("policies", Value::List(Vec::new()));
        plan.insert_str("default_policy", Value::str(DEFAULT_POLICY));
    }
    let context = chosen_context(args, state)?;
    let has_policy = |plan: &Dict, context: usize| {
        plan.get_str("policies")
            .map_or(&[][..], items)
            .iter()
            .any(|policy| {
                context_of(policy) == context && is_str(at(policy, "root_prefix_b64"), "")
            })
    };
    if has_policy(&plan, context) {
        return Err(DUPLICATE_CONTEXT.into());
    }
    let ancestors = state.ancestors(context).ok_or(CONTEXT_BINDING)?;
    if ancestors
        .iter()
        .any(|&ancestor| ancestor != context && !has_policy(&plan, ancestor))
    {
        return Err(MISSING_ANCESTOR.into());
    }
    if args.context_start && context == 0 {
        return Err(CONTEXT_START.into());
    }
    privates.get(runtime, state, context)?;
    let management = &state.management.prefix;
    let mut roots = vec![("worktree", Vec::new())];
    if context == 0 && !management.is_empty() {
        roots.push(("management", management.clone()));
    }
    let mut added = Vec::new();
    for (kind, prefix) in roots {
        let private = privates.get(runtime, state, context)?;
        let mut policy = new_policy(args, context, kind, &prefix);
        let (raw, _) = current(runtime, state, &policy)?;
        add_profile(&mut policy, "current", None, None, raw.as_deref())?;
        let held = state.contexts()[context].held.as_deref();
        add_source(runtime, private, &mut policy, "held-head", held)?;
        let mut named: Vec<(&str, &Word)> = Vec::new();
        if !args.context_start {
            for (role, value) in [("base", &args.base_ref), ("start", &args.start_ref)] {
                named.push((role, value.as_ref().ok_or(Stop::Internal)?));
            }
        }
        if let Some(branch) = args.branch_ref.as_ref().filter(|word| word.is_true()) {
            named.push(("branch", branch));
        }
        named.extend(args.profile_ref.iter().map(|value| ("extra", value)));
        for (role, value) in named {
            let oid = source_oid(runtime, private, value)?;
            add_source(runtime, private, &mut policy, role, oid.as_deref())?;
        }
        if takes_exclusions(args, kind, context, !management.is_empty()) {
            append_missing(&mut policy, "globs", &args.exclude_glob);
            append_missing(&mut policy, "eres", &args.exclude);
        }
        added.push(policy);
    }
    append(&mut plan, "policies", added);
    plan.insert_str("context_id", number(context));
    plan.insert_str("parent_plan_sha256", parent);
    plan.insert_str("prepared_request", Value::Null);
    plan.insert_str("source_checks", Value::List(Vec::new()));
    schema(Value::Dict(plan), state)
}

/// 出典の無い方針。glob には、既定の 3 件が入る。
fn new_policy(args: &Args, context: usize, kind: &str, prefix: &[u8]) -> Value {
    let branch = args.branch_ref.as_ref().is_some_and(Word::is_true);
    let start = match &args.start_kind {
        Some(Word::Text(text)) if !args.context_start => Value::Str(text.clone()),
        _ => Value::Null,
    };
    let texts: [(&str, &str); 4] = [
        ("root_kind", kind),
        ("root_prefix_b64", &b64(prefix)),
        (
            "history_origin",
            if args.context_start {
                "context-start"
            } else {
                "task"
            },
        ),
        (
            "branch_provenance",
            if branch {
                "workflow-recorded"
            } else {
                "not-recorded"
            },
        ),
    ];
    let mut policy = Dict::new();
    policy.insert_str("context_id", number(context));
    for (key, text) in texts {
        policy.insert_str(key, Value::str(text));
    }
    policy.insert_str("start_kind", start);
    policy.insert_str("sources", Value::List(Vec::new()));
    let globs = DEFAULT_PATHS.iter().map(|path| Value::str(path)).collect();
    policy.insert_str("globs", Value::List(globs));
    policy.insert_str("eres", Value::List(Vec::new()));
    Value::Dict(policy)
}

/// `--exclude`・`--exclude-glob` の指定を、この方針に足すか。
///
/// `management` の方針を作らないとき(作業場所が作業ツリーの根のとき)は、`--exclude-root management` の指定を
/// `worktree` の方針へ足す。黙って捨てない。
fn takes_exclusions(args: &Args, kind: &str, context: usize, managed: bool) -> bool {
    let Some(Word::Text(root)) = &args.exclude_root else {
        return false;
    };
    let wanted = if kind == "management" {
        "management"
    } else {
        "context"
    };
    is_text(root, wanted)
        || (kind == "worktree" && context == 0 && !managed && is_text(root, "management"))
}

/// 選んだ context で要る方針(その context と先祖。0 番の `management` を含む)の位置(旧版の `necessary`)。
fn necessary(policies: &[Value], state: &State, context: usize) -> Result<Vec<usize>, Stop> {
    let ancestors = state.ancestors(context).ok_or(CONTEXT_BINDING)?;
    let needed: Vec<usize> = (0..policies.len())
        .filter(|&index| ancestors.contains(&context_of(&policies[index])))
        .collect();
    let has = |kind: &str, context: Option<usize>| {
        needed.iter().any(|&index| {
            is_str(at(&policies[index], "root_kind"), kind)
                && context.is_none_or(|context| context_of(&policies[index]) == context)
        })
    };
    if ancestors
        .iter()
        .any(|&ancestor| !has("worktree", Some(ancestor)))
    {
        return Err(MISSING_ANCESTOR.into());
    }
    if !state.management.prefix.is_empty() && !has("management", None) {
        return Err(MISSING_MANAGEMENT.into());
    }
    Ok(needed)
}

/// 操作に合わせて計画を広げ、指紋を取る(旧版の `extend`)。`request` は [`super::request::resolve`] の値。
pub fn extend(
    runtime: &mut Runtime,
    state: &State,
    privates: &mut Privates,
    args: &Args,
    request: &Value,
) -> Result<Plan, Stop> {
    let (Some(path), Some(sha)) = (&args.plan, &args.plan_sha256) else {
        return Err(Stop::Internal);
    };
    let Value::Dict(mut plan) = load(runtime, state, path, sha, 4)?.0 else {
        return Err(SCHEMA.into());
    };
    let context = chosen_context(args, state)?;
    let Some(Value::List(mut policies)) = plan.insert_str("policies", Value::Null) else {
        return Err(SCHEMA.into());
    };
    let head = CodepointString::from("HEAD");
    for index in necessary(&policies, state, context)? {
        let policy = &mut policies[index];
        let private = privates.get(runtime, state, context_of(policy))?;
        let (raw, _) = current(runtime, state, policy)?;
        add_profile(policy, "observed-current", None, None, raw.as_deref())?;
        let oid = private.oid(runtime, &head, true)?;
        add_source(runtime, private, policy, "observed-head", oid.as_deref())?;
        if context_of(policy) == context
            && let Value::Dict(resolved) = at(request, "resolved_revisions")
        {
            for (_, oid) in resolved.iter() {
                if let Value::Str(oid) = oid {
                    let oid = hex_text(oid, private.width).ok_or(Stop::Internal)?;
                    add_source(runtime, private, policy, "observed-ref", Some(&oid))?;
                }
            }
        }
    }
    let mut checks = Vec::new();
    for index in necessary(&policies, state, context)? {
        let policy = &policies[index];
        let private = privates.get(runtime, state, context_of(policy))?;
        let (_, record) = current(runtime, state, policy)?;
        let refs = if context_of(policy) == context {
            reference_records(request)?
        } else {
            Vec::new()
        };
        let mut check = Dict::new();
        check.insert_str("context_id", at(policy, "context_id").clone());
        check.insert_str("root_prefix_b64", at(policy, "root_prefix_b64").clone());
        check.insert_str("current_profile", record);
        check.insert_str("head", private.head(runtime)?.to_json());
        check.insert_str("resolved_refs", Value::List(refs));
        checks.push(Value::Dict(check));
    }
    plan.insert_str("policies", Value::List(policies));
    plan.insert_str("context_id", number(context));
    plan.insert_str("parent_plan_sha256", Value::str(sha));
    plan.insert_str("prepared_request", request.clone());
    plan.insert_str("source_checks", Value::List(checks));
    schema(Value::Dict(plan), state)
}

/// 操作が使う参照の名前と、解決した object の名前(旧版の `requested_refs`)。同じ名前は 1 つにし、値は後の物にする。
/// 並びは、解決の順(`to` → `rev`)と違い、`rev` → `to` である。
pub fn requested_refs(request: &Value) -> Vec<(CodepointString, Value)> {
    let mut found: Vec<(CodepointString, Value)> = Vec::new();
    for key in ["left", "right", "rev", "to"] {
        let value = at(at(request, "options"), key);
        let Value::Str(name) = value else { continue };
        if is_any(value, &["index", "worktree"]) {
            continue;
        }
        let oid = at(at(request, "resolved_revisions"), key).clone();
        match found.iter_mut().find(|(held, _)| held == name) {
            Some((_, held)) => *held = oid,
            None => found.push((name.clone(), oid)),
        }
    }
    found
}

/// 指紋に書く、参照の名前と先の並び。
fn reference_records(request: &Value) -> Result<Vec<Value>, Stop> {
    requested_refs(request)
        .into_iter()
        .map(|(name, oid)| {
            let mut item = Dict::new();
            item.insert_str("name_b64", Value::str(&b64(&encode_utf8(&name)?)));
            item.insert_str("oid", oid);
            Ok(Value::Dict(item))
        })
        .collect()
}

/// 実行の直前に、準備したときと同じ機密指定・`HEAD`・参照であることを確かめ、準備した操作を返す(旧版の
/// `verify_prepared`)。機密指定の YAML は読まず、中身の確認用の値と 6 欄だけを照らす。
pub fn verify_prepared(
    runtime: &mut Runtime,
    state: &State,
    privates: &mut Privates,
    plan: &Plan,
    context: usize,
) -> Result<Value, Stop> {
    let Some(request) = plan
        .prepared_request()
        .filter(|_| plan.context_id() == context)
    else {
        return Err(PLAN_UNPREPARED.into());
    };
    keys(request, REQUEST_KEYS)?;
    let policies = plan.policies();
    let needed = necessary(policies, state, context)?;
    let place = |value: &Value| -> Result<(usize, Vec<u8>), Stop> {
        Ok((context_of(value), unb64(at(value, "root_prefix_b64"))?))
    };
    let mut index = HashMap::new();
    for check in items(at(plan.value(), "source_checks")) {
        keys(check, CHECK_KEYS)?;
        if index.insert(place(check)?, check).is_some() {
            return Err(SCHEMA.into());
        }
    }
    // 計画の方針の番号と根の組は、重ならない(`schema` が確かめてある)。
    let mut pairs = Vec::new();
    for policy in needed.iter().map(|&at| &policies[at]) {
        pairs.push((
            policy,
            index.remove(&place(policy)?).ok_or(PLAN_UNPREPARED)?,
        ));
    }
    if !index.is_empty() {
        return Err(PLAN_UNPREPARED.into());
    }
    let head = CodepointString::from("HEAD");
    for (policy, check) in pairs {
        let private = privates.get(runtime, state, context_of(policy))?;
        let (_, record) = current(runtime, state, policy)?;
        if !same(&record, at(check, "current_profile"))
            || !same(&private.head(runtime)?.to_json(), at(check, "head"))
        {
            return Err(PREPARATION_STALE.into());
        }
        let expected = if context_of(policy) == context {
            reference_records(request)?
        } else {
            Vec::new()
        };
        let refs = at(check, "resolved_refs");
        if !same(refs, &Value::List(expected)) {
            return Err(PLAN_UNPREPARED.into());
        }
        for item in items(refs) {
            let name = unb64(at(item, "name_b64"))?;
            let name = String::from_utf8(name).map_err(|_| Error::Unicode)?;
            let name = CodepointString::from(name.as_str());
            let oid = private.oid(runtime, &name, name == head)?;
            if !same(
                &oid.map_or(Value::Null, |oid| Value::str(&oid)),
                at(item, "oid"),
            ) {
                return Err(PREPARATION_STALE.into());
            }
        }
    }
    Ok(request.clone())
}

// ---------------------------------------------------------------- 公開

/// 式の検査を通った計画を、新しいファイルに書く(旧版の `publish`)。値は、書いた場所と sha256。
///
/// 親は、保護する場所の外の、実行者だけが使える(0700)フォルダに限る。ファイルは 0600 で、在れば書かない。
/// 途中で失敗したファイルは、消さずに残す。
pub fn publish(
    runtime: &mut Runtime,
    state: &State,
    matcher: &Matcher,
    out: &[u8],
) -> Result<(Vec<u8>, String), Stop> {
    let raw = encoded(matcher.plan().value()).map_err(encode_error)?;
    if raw.len() as u64 > MAX_PLAN_BYTES {
        return Err(PLAN_LIMIT.into());
    }
    let path = runtime.reader.abspath(out)?;
    let (parent, name) = (dirname(&path), basename(&path));
    refuse_protected(runtime, state, parent, name)?;
    let Runtime { budget, reader, .. } = runtime;
    let folder = reader.directory(budget, parent)?;
    let mut file = None;
    let result = (|| {
        let info = retry(|| os::fstat(folder.as_fd()))?;
        reader.owner(budget, parent, Some(&info), 2)?;
        if info.mode & 0o7777 != 0o700 {
            return Err(OUT_PARENT.into());
        }
        let created = diagnostic_process::create_new_at(folder.as_fd(), name);
        let target = file.insert(created.map_err(|number| match number {
            diagnostic_process::EEXIST => Stop::from(OUT_EXISTS),
            number => Error::Os(number).into(),
        })?);
        let mut output = Output {
            file: target.as_fd(),
            folder: folder.as_fd(),
            #[cfg(test)]
            faults: Faults::default(),
        };
        write_and_check(budget, &mut output, &raw)
    })();
    // finally: 閉じる失敗が、元の失敗に代わる。
    if let Some(file) = file {
        os::close(file).map_err(ReaderError::from)?;
    }
    folder.close()?;
    result?;
    let sha = digest(&raw);
    Ok((path, sha))
}

/// 出力先が、保護記録と、全部の context(使っていないものも)の作業ツリー・管理の場所の中でないことを確かめる。
fn refuse_protected(
    runtime: &mut Runtime,
    state: &State,
    parent: &[u8],
    name: &[u8],
) -> Result<(), Stop> {
    let physical = join(&realpath(&mut runtime.reader, parent)?, name);
    let places = state
        .contexts()
        .iter()
        .flat_map(|context| [&context.wt, &context.gd, &context.common])
        .filter(|place| place.starts_with(b"/"));
    for place in std::iter::once(&state.path).chain(places) {
        runtime.budget.check()?;
        let root = realpath(&mut runtime.reader, place)?;
        if is_within(&physical, &root) {
            return Err(OUT_LOCATION.into());
        }
    }
    Ok(())
}

/// EINTR で呼び直す。
fn retry<T>(mut call: impl FnMut() -> Result<T, os::DiagError>) -> Result<T, ReaderError> {
    loop {
        match call() {
            Err(os::DiagError::Os(os::EINTR)) => continue,
            other => return Ok(other?),
        }
    }
}

/// 作ったファイルと、その親。
struct Output<'a> {
    file: BorrowedFd<'a>,
    folder: BorrowedFd<'a>,
    #[cfg(test)]
    faults: Faults,
}

impl Output<'_> {
    /// 権限を 0600 にする(umask が引いた分を戻す)。
    fn fix_mode(&mut self) -> Result<(), Error> {
        #[cfg(test)]
        self.faults.on(Step::Mode)?;
        diagnostic_process::fchmod(self.file, 0o600).map_err(Error::Os)
    }

    fn write(&mut self, block: &[u8]) -> Result<usize, Error> {
        #[cfg(test)]
        if self.faults.on(Step::Write)? {
            return Ok(0);
        }
        loop {
            match diagnostic_process::write(self.file, block) {
                Err(diagnostic_process::EINTR) => continue,
                other => return other.map_err(Error::Os),
            }
        }
    }

    fn sync_file(&mut self) -> Result<(), Error> {
        #[cfg(test)]
        self.faults.on(Step::SyncFile)?;
        diagnostic_process::fsync(self.file).map_err(Error::Os)
    }

    fn rewind(&mut self) -> Result<(), Error> {
        #[cfg(test)]
        self.faults.on(Step::Rewind)?;
        diagnostic_process::rewind(self.file).map_err(Error::Os)
    }

    fn read(&mut self) -> Result<Vec<u8>, Error> {
        #[cfg(test)]
        if self.faults.on(Step::Read)? {
            return Ok(Vec::new());
        }
        Ok(retry(|| os::read(self.file, CHUNK))?)
    }

    fn sync_folder(&mut self) -> Result<(), Error> {
        #[cfg(test)]
        self.faults.on(Step::SyncFolder)?;
        diagnostic_process::fsync(self.folder).map_err(Error::Os)
    }
}

/// 権限を直して書き、記憶域へ送ってから、同じ fd で頭から読み直して照らす。最後に親のフォルダを記憶域へ送る。
fn write_and_check(budget: &mut Budget, output: &mut Output<'_>, raw: &[u8]) -> Result<(), Stop> {
    output.fix_mode()?;
    let mut rest = raw;
    while !rest.is_empty() {
        budget.check()?;
        let count = output.write(&rest[..rest.len().min(CHUNK)])?;
        if count == 0 {
            return Err(WRITE_FAILED.into());
        }
        rest = &rest[count..];
    }
    output.sync_file()?;
    output.rewind()?;
    let mut found = Vec::with_capacity(raw.len());
    loop {
        budget.check()?;
        let block = output.read()?;
        if block.is_empty() {
            break;
        }
        found.extend_from_slice(&block);
    }
    if digest(&found) != digest(raw) {
        return Err(OUT_CHANGED.into());
    }
    output.sync_folder()?;
    Ok(())
}

/// 検査のときだけ使う。公開の 1 つの操作。
#[cfg(test)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Step {
    Mode,
    Write,
    SyncFile,
    Rewind,
    Read,
    SyncFolder,
}

/// 検査のときだけ使う。操作の列の記録と、1 つの故障の差し込み。
#[cfg(test)]
#[derive(Default)]
struct Faults {
    log: Vec<Step>,
    /// 失敗させる操作。
    fail: Option<Step>,
    /// 0 バイトで終わらせる操作(`Write` か `Read`)。
    empty: Option<Step>,
}

#[cfg(test)]
impl Faults {
    /// 記録する。値は、0 バイトで終わらせるか。
    fn on(&mut self, step: Step) -> Result<bool, Error> {
        self.log.push(step);
        if self.fail == Some(step) {
            return Err(Error::Os(os::EIO));
        }
        Ok(self.empty == Some(step))
    }
}

// ---------------------------------------------------------------- 応答

fn response(status: &str, state: &State, plan: &Plan, path: &[u8], sha: &str) -> Dict {
    let mut value = Dict::new();
    value.insert_str("version", number(1));
    value.insert_str("status", Value::str(status));
    value.insert_str("plan_path_b64", Value::str(&b64(path)));
    value.insert_str("plan_sha256", Value::str(sha));
    value.insert_str("context_id", number(plan.context_id()));
    value.insert_str("state_binding", state_binding(state));
    value
}

/// `plan` の応答の値。`path` と `sha` は [`publish`] の値。
pub fn created_response(state: &State, plan: &Plan, path: &[u8], sha: &str) -> Value {
    Value::Dict(response("plan-created", state, plan, path, sha))
}

/// `extend-plan` の応答の値。`input_sha` は、広げる前の計画の sha256。
pub fn extended_response(
    state: &State,
    plan: &Plan,
    path: &[u8],
    sha: &str,
    input_sha: &str,
) -> Result<Value, Stop> {
    let mut value = response("plan-extended", state, plan, path, sha);
    value.insert_str("input_plan_sha256", Value::str(input_sha));
    value.insert_str("effective_exclusions_sha256", Value::str(&effective(plan)?));
    Ok(Value::Dict(value))
}

#[cfg(test)]
mod tests {
    use super::super::state::{Backend, Context, HashFormat, Management, Records};
    use super::*;
    use std::path::PathBuf;

    const OID: &str = "0123456789abcdef0123456789abcdef01234567";

    fn value(text: &str) -> Value {
        json::decode(text.as_bytes(), 1).unwrap()
    }

    fn context(id: usize, parent: i64) -> Context {
        Context {
            id,
            parent,
            depth: parent + 1,
            active: true,
            wt: b"/w".to_vec(),
            gd: b"/w/.git".to_vec(),
            common: b"/w/.git".to_vec(),
            format: HashFormat::Sha1,
            backend: Backend::Files,
            held: None,
        }
    }

    fn state(prefix: &[u8]) -> State {
        State {
            path: b"/s".to_vec(),
            cwd: b"/w".to_vec(),
            manifest_sha256: "a".repeat(64),
            snapshot_sha256: "b".repeat(64),
            records: Records {
                cwd: None,
                toplevel: None,
                contexts: vec![context(0, -1), context(1, 0)],
            },
            origin_bytes: Vec::new(),
            management: Management {
                prefix: prefix.to_vec(),
                chain: Vec::new(),
            },
        }
    }

    fn policy() -> Value {
        value(&format!(
            r#"{{"context_id":0,"root_kind":"worktree","root_prefix_b64":"","history_origin":"task",
                "start_kind":"new-invocation","branch_provenance":"not-recorded","globs":[".env",".env.*",".dev.vars"],"eres":[],
                "sources":[
                {{"role":"current","commit_oid":null,"profile_blob_oid":null,"profile_sha256":null,"absent":true}},
                {{"role":"held-head","commit_oid":"{OID}","profile_blob_oid":null,"profile_sha256":null,"absent":true}},
                {{"role":"base","commit_oid":null,"profile_blob_oid":null,"profile_sha256":null,"absent":true}},
                {{"role":"start","commit_oid":null,"profile_blob_oid":null,"profile_sha256":null,"absent":true}}]}}"#
        ))
    }

    fn plan_value(state: &State, policies: Vec<Value>) -> Value {
        let mut plan = Dict::new();
        plan.insert_str("version", number(1));
        plan.insert_str("state_binding", state_binding(state));
        plan.insert_str("context_id", number(0));
        plan.insert_str("management_binding", state.management.to_json());
        plan.insert_str("parent_plan_sha256", Value::Null);
        plan.insert_str("prepared_request", Value::Null);
        plan.insert_str("source_checks", Value::List(Vec::new()));
        plan.insert_str("policies", Value::List(policies));
        plan.insert_str("default_policy", Value::str(DEFAULT_POLICY));
        Value::Dict(plan)
    }

    fn put(target: &mut Value, key: &str, new: Value) {
        let Value::Dict(target) = target else {
            panic!("辞書でない")
        };
        target.insert_str(key, new);
    }

    fn found<T: std::fmt::Debug>(result: Result<T, Stop>) -> (&'static str, u8) {
        match result {
            Ok(_) => ("ok", 0),
            Err(Stop::Error(Error::Failure(failure))) => (failure.reason, failure.code),
            Err(other) => panic!("{other:?}"),
        }
    }

    #[test]
    fn plan_fields_fail_with_the_reasons_of_the_legacy() {
        let state = state(b"");
        let good = plan_value(&state, vec![policy()]);
        assert_eq!(found(schema(good.clone(), &state)), ("ok", 0));
        // 読み直した計画は鍵の並びが違う。それでも通る。
        let again = json::decode(&encoded(&good).unwrap(), 1).unwrap();
        assert_eq!(found(schema(again, &state)), ("ok", 0));
        let schema_error = ("schema", 2);
        let binding = ("plan-binding", 22);
        for (key, new, expected) in [
            ("version", "true", schema_error),
            ("version", "2", schema_error),
            ("context_id", "1.0", schema_error),
            ("context_id", "2", binding),
            ("context_id", "-1", binding),
            ("default_policy", r#""other""#, schema_error),
            ("parent_plan_sha256", r#""a""#, schema_error),
            ("policies", "{}", schema_error),
            ("source_checks", "[1]", schema_error),
            ("prepared_request", "{}", schema_error),
            ("extra", "1", schema_error),
        ] {
            let mut plan = good.clone();
            put(&mut plan, key, value(new));
            assert_eq!(found(schema(plan, &state)), expected, "{key} {new}");
        }
        let mut other = state.clone();
        other.manifest_sha256 = "c".repeat(64);
        assert_eq!(found(schema(good, &other)), binding);
    }

    #[test]
    fn policy_fields_fail_with_the_reasons_of_the_legacy() {
        let state = state(b"in");
        for (key, new, expected) in [
            ("context_id", "2", ("schema", 2)),
            ("root_prefix_b64", r#""aW4=""#, ("plan-binding", 22)),
            ("root_kind", r#""management""#, ("plan-binding", 22)),
            ("root_kind", r#""other""#, ("schema", 2)),
            ("history_origin", r#""context-start""#, ("schema", 2)),
            ("start_kind", "null", ("schema", 2)),
            ("sources", "[]", ("plan-sources", 22)),
            ("sources", "{}", ("schema", 2)),
            (
                "branch_provenance",
                r#""workflow-recorded""#,
                ("plan-sources", 22),
            ),
            ("globs", "[]", ("plan-sources", 22)),
            ("globs", r#"["a","a"]"#, ("schema", 2)),
            ("globs", r#"["a",1]"#, ("schema", 2)),
            ("globs", r#"[""]"#, ("expression-limit", 20)),
            ("eres", r#"["\ud800"]"#, ("schema", 2)),
            ("eres", r#"[""]"#, ("expression-limit", 20)),
        ] {
            let mut policy = policy();
            put(&mut policy, key, value(new));
            let plan = plan_value(&state, vec![policy]);
            assert_eq!(found(schema(plan, &state)), expected, "{key} {new}");
        }
        let plan = plan_value(&state, vec![policy(), policy()]);
        assert_eq!(found(schema(plan, &state)), ("schema", 2));
        for (size, expected) in [
            (MAX_EXPRESSION, "ok"),
            (MAX_EXPRESSION + 1, "expression-limit"),
        ] {
            let mut policy = policy();
            let long = Value::List(vec![Value::str(&"x".repeat(size))]);
            put(&mut policy, "eres", long);
            let plan = plan_value(&state, vec![policy]);
            assert_eq!(found(schema(plan, &state)).0, expected);
        }
    }

    #[test]
    fn effective_exclusions_ignore_the_order_and_the_sources() {
        let state = state(b"in");
        let mut managed = policy();
        put(&mut managed, "root_kind", Value::str("management"));
        put(&mut managed, "root_prefix_b64", Value::str("aW4="));
        let plan = |policies| schema(plan_value(&state, policies), &state).unwrap();
        let first = effective(&plan(vec![policy(), managed.clone()])).unwrap();
        assert_eq!(first.len(), 64);
        let mut renamed = policy();
        put(&mut renamed, "start_kind", Value::str("resume-invocation"));
        assert_eq!(
            effective(&plan(vec![managed.clone(), renamed])),
            Ok(first.clone())
        );
        put(&mut managed, "eres", value(r#"["日本"]"#));
        assert_ne!(effective(&plan(vec![policy(), managed])), Ok(first));
    }

    #[test]
    fn needed_policies_cover_the_ancestors_and_the_management() {
        let missing = ("missing-ancestor-policy", 22);
        let (plain, managed) = (state(b""), state(b"in"));
        let at_context = |id: usize| {
            let mut policy = policy();
            put(&mut policy, "context_id", number(id));
            policy
        };
        let both = [at_context(1), at_context(0)];
        assert_eq!(necessary(&both, &plain, 1), Ok(vec![0, 1]));
        assert_eq!(necessary(&both, &plain, 0), Ok(vec![1]));
        assert_eq!(found(necessary(&both[..1], &plain, 1)), missing);
        assert_eq!(found(necessary(&[], &managed, 0)), missing);
        let expected = ("missing-management-policy", 22);
        assert_eq!(found(necessary(&both, &managed, 1)), expected);
    }

    #[test]
    fn sources_and_globs_are_only_appended_when_missing() {
        let mut policy = policy();
        let before = policy.clone();
        let raw = b"secret_paths: ['.env', 'z', 'a', 'z']\n";
        add_profile(&mut policy, "extra", Some(OID), Some(OID), Some(raw)).unwrap();
        let once = policy.clone();
        add_profile(&mut policy, "extra", Some(OID), Some(OID), Some(raw)).unwrap();
        assert_eq!(policy, once);
        let globs: Vec<_> = texts(&policy, "globs").cloned().collect();
        let expected = [".env", ".env.*", ".dev.vars", "z", "a"];
        assert_eq!(globs, expected.map(CodepointString::from));
        let (held, sources) = (items(at(&before, "sources")), items(at(&policy, "sources")));
        assert_eq!(sources[..held.len()], *held);
        assert_eq!(sources.len(), held.len() + 1);
        // 同じ commit でも、役割が違えば別の出典である。
        add_profile(&mut policy, "base", Some(OID), Some(OID), Some(raw)).unwrap();
        assert_eq!(items(at(&policy, "sources")).len(), held.len() + 2);
        let bad = add_profile(&mut policy, "extra", None, None, Some(b"[]"));
        assert_eq!(found(bad), ("profile-invalid", 23));
    }

    #[test]
    fn requested_refs_keep_the_first_place_and_the_last_value() {
        let request = value(
            r#"{"options":{"left":"HEAD","right":"worktree","to":"refs/b","rev":"HEAD"},
                "resolved_revisions":{"left":"1","to":"2","rev":"3"}}"#,
        );
        assert_eq!(
            requested_refs(&request),
            [
                ("HEAD".into(), Value::str("3")),
                ("refs/b".into(), Value::str("2")),
            ]
        );
    }

    struct Folder(PathBuf);

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    type Written = (Result<(), Stop>, Vec<Step>, Option<Vec<u8>>);

    /// 新しいファイルへ書き、結果・操作の列・残ったファイルの中身を返す。
    fn write_with(name: &str, raw: &[u8], faults: Faults) -> Written {
        let base = std::env::temp_dir().join(format!("r4d4-publish-{}-{name}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        let base = Folder(base);
        let folder = std::fs::File::open(&base.0).unwrap();
        let file = diagnostic_process::create_new_at(folder.as_fd(), b"plan").unwrap();
        let mut output = Output {
            file: file.as_fd(),
            folder: folder.as_fd(),
            faults,
        };
        let result = write_and_check(&mut Budget::new(), &mut output, raw);
        let left = std::fs::read(base.0.join("plan")).ok();
        (result, output.faults.log, left)
    }

    #[test]
    fn a_plan_is_synced_and_read_back_through_the_same_descriptor() {
        let raw = vec![b'x'; CHUNK + 1];
        let (result, log, left) = write_with("order", &raw, Faults::default());
        assert_eq!(result, Ok(()));
        assert_eq!(left, Some(raw));
        use Step::*;
        let expected = [
            Mode, Write, Write, SyncFile, Rewind, Read, Read, Read, SyncFolder,
        ];
        assert_eq!(log, expected);
    }

    #[test]
    fn publication_faults_come_out_and_leave_the_file() {
        let io = Stop::Error(Error::Os(os::EIO));
        for (index, (fail, empty, expected, last)) in [
            (Some(Step::Mode), None, io, Step::Mode),
            (Some(Step::Write), None, io, Step::Write),
            (None, Some(Step::Write), WRITE_FAILED.into(), Step::Write),
            (Some(Step::SyncFile), None, io, Step::SyncFile),
            (Some(Step::Rewind), None, io, Step::Rewind),
            (Some(Step::Read), None, io, Step::Read),
            (None, Some(Step::Read), OUT_CHANGED.into(), Step::Read),
            (Some(Step::SyncFolder), None, io, Step::SyncFolder),
        ]
        .into_iter()
        .enumerate()
        {
            let faults = Faults {
                log: Vec::new(),
                fail,
                empty,
            };
            let (result, log, left) = write_with(&format!("fault-{index}"), b"plan", faults);
            assert_eq!(result, Err(expected), "{index}");
            assert_eq!(log.last(), Some(&last), "{index}");
            // 途中で失敗したファイルを消さない。
            assert!(left.is_some(), "{index}");
        }
    }
}
