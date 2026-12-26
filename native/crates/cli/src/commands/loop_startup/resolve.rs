//! 起動先の解決と保存(`loop-startup.py` の LS:119-300)。
//!
//! `pointer_path`・`kind`・`lock_is_held`・`binding_path`・`read_binding`・`stamp`・`held_entry`・`resolve`・`bind` を、
//! 旧版と同じ順・同じ OS の操作・同じ刻みで行う。呼出履歴のフレームは、旧版の呼出しの行に合わせて足す。
//! 保存ファイルの読み方は Python の `json.loads(bytes)` と、比べ方は `!=` と同じ(`pyjson`・`pyvalue`)。
use super::error::{Exc, Result};
use super::jsonmap;
use super::observe::{Observation, identity, os_exc, version};
use super::pathops::{self, Calls, abspath, abspath_of_list, join, realpath};
use super::system::{Fd, System};
use crate::environment_guard::pyjson::{self, DumpOptions, Hooks, PyCtx};
use crate::environment_guard::pystr::decode_fs_string;
use crate::environment_guard::pyvalue::{PyDict, PyInt, PyValue};
use dev_workflow_platform::loop_startup::LockOutcome;
use dev_workflow_platform::r4g::OFlags;
use dev_workflow_platform::r4g::fs::Stat;
use sha2::{Digest, Sha256};

/// `--repo`・`--state-base` の値。`--repo=--` のように値が空のリストになった場合は、パスとして使うと `TypeError`。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PathArg {
    Text(Vec<u8>),
    EmptyList,
}

/// `--expect-*` の値(文字列か、空のリスト。空のリストは、どの文字列とも等しくない)。
pub type Expected = PathArg;

/// 管理入口の観察値。ディレクトリは `[dev, ino, mode]`、ほかは 6 個、無ければ `None`。
pub type Stamp = Option<Vec<i128>>;

/// 管理入口の 4 つ(キーの順は `dotgit`・`admin`・`commondir`・`common`)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Management {
    pub dotgit: Stamp,
    pub admin: Stamp,
    pub commondir: Stamp,
    pub common: Stamp,
}

/// 旧版の `resolve` が返す辞書。
#[derive(Clone, Debug)]
pub struct Resolved {
    pub input: Vec<u8>,
    pub top: Vec<u8>,
    pub repo_admin: Vec<u8>,
    pub common: Vec<u8>,
    pub state_id: String,
    pub state_path: Vec<u8>,
    pub state_exists: bool,
    pub inflight: &'static str,
    pub stop_mark: &'static str,
    pub locked: bool,
    pub management: Management,
    pub state_identity: Stamp,
    pub binding_path: Vec<u8>,
    pub bound: bool,
    pub management_sha256: String,
}

/// 保存した起動先の記録(`read_binding` が返す辞書。必要な欄は検証済み)。
struct Held {
    input: Vec<u32>,
    top: Vec<u32>,
    repo_admin: Vec<u32>,
    common: Vec<u32>,
    management: PyDict,
    state_root: Option<PyValue>,
}

/// Python の環境(整数の桁の上限)。`json.loads` に渡す。
#[derive(Clone, Copy, Debug)]
pub struct Env {
    pub max_str_digits: usize,
}

fn hex(digest: &[u8]) -> String {
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn sha256_hex(data: &[u8]) -> String {
    hex(&Sha256::digest(data))
}

fn int(value: i128) -> PyValue {
    PyValue::Int(PyInt::from_decimal(
        value < 0,
        &value.unsigned_abs().to_string(),
    ))
}

fn text(bytes: &[u8]) -> PyValue {
    PyValue::Str(decode_fs_string(bytes))
}

fn stamp_value(stamp: &Stamp) -> PyValue {
    match stamp {
        None => PyValue::None,
        Some(items) => PyValue::List(items.iter().map(|item| int(*item)).collect()),
    }
}

/// `json.dumps` の呼出しの深さ(呼んだ関数のフレームの深さ)から作る文脈。
fn ctx(env: Env, depth: usize) -> PyCtx {
    PyCtx {
        depth,
        max_str_digits: env.max_str_digits,
    }
}

fn dumps(value: &PyValue, options: DumpOptions, env: Env, depth: usize) -> Result<Vec<u32>> {
    pyjson::dumps(value, options, ctx(env, depth)).map_err(|error| {
        // 保存する辞書は文字列・真偽値・整数・リストだけなので、ここへは届かない。
        Exc::value_error(&format!("json.dumps の失敗: {}", error.type_name))
    })
}

/// 旧版の `pointer_path(raw, base, prefix)`(LS:119-128)。
pub fn pointer_path(
    system: &mut dyn System,
    raw: &[u8],
    base: &[u8],
    prefix: &[u8],
) -> Result<Vec<u8>> {
    let mut raw = raw;
    if !prefix.is_empty() {
        if !raw.starts_with(prefix) {
            return Err(Exc::stop("Git 管理先の指定形式を確認できない").at("pointer_path", 122));
        }
        raw = &raw[prefix.len()..];
    }
    let end = raw
        .iter()
        .rposition(|c| *c != b'\r' && *c != b'\n')
        .map_or(0, |at| at + 1);
    let raw = &raw[..end];
    if raw.is_empty() || raw.contains(&0) || raw.contains(&b'\n') || raw.contains(&b'\r') {
        return Err(Exc::stop("Git 管理先の指定形式を確認できない").at("pointer_path", 126));
    }
    let value = if pathops::isabs(raw) {
        raw.to_vec()
    } else {
        join(base, raw)
    };
    abspath(system, &value).map_err(|e| e.at("pointer_path", 128))
}

/// 旧版の `kind(st)`(LS:131-138)。
pub fn kind(st: &Option<Stat>) -> &'static str {
    match st {
        None => "absent",
        Some(st) if st.is_dir() => "directory",
        Some(st) if st.is_regular() => "file",
        Some(_) => "unsafe",
    }
}

/// 旧版の `lock_is_held(parent, item)`(LS:141-157)。
pub fn lock_is_held(system: &mut dyn System, parent: Fd, item: &Option<Stat>) -> Result<bool> {
    let Some(item) = item else {
        return Ok(false);
    };
    if !item.is_regular() {
        return Err(Exc::stop("保存状態のロックが通常ファイルでない").at("lock_is_held", 145));
    }
    let fd = system
        .open(
            Some(parent),
            b"lock",
            OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK,
            None,
        )
        .map_err(|e| os_exc(e, Some(b"lock"), "lock_is_held", 146))?;
    let body = (|| -> Result<bool> {
        let opened = system
            .fstat(fd)
            .map_err(|e| os_exc(e, None, "lock_is_held", 148))?;
        if version(item) != version(&opened) {
            return Err(Exc::stop("保存状態のロックが検査中に変わった").at("lock_is_held", 149));
        }
        match system
            .try_lock(fd)
            .map_err(|e| os_exc(e, None, "lock_is_held", 151))?
        {
            LockOutcome::Contended => return Ok(true),
            LockOutcome::Acquired => {}
        }
        system
            .unlock(fd)
            .map_err(|e| os_exc(e, None, "lock_is_held", 154))?;
        Ok(false)
    })();
    // `finally: os.close(fd)`。
    match (body, system.close(fd)) {
        (Ok(held), Ok(())) => Ok(held),
        (Ok(_), Err(error)) => Err(os_exc(error, None, "lock_is_held", 157)),
        (Err(body), Ok(())) => Err(body),
        (Err(body), Err(error)) => Err(os_exc(error, None, "lock_is_held", 157).during(body)),
    }
}

/// 旧版の `binding_path(input_path, state_base)`(LS:160-161)。
pub fn binding_path(input_path: &[u8], state_base: &[u8]) -> Vec<u8> {
    let mut name = b".repo-bind-".to_vec();
    name.extend_from_slice(sha256_hex(input_path).as_bytes());
    name.extend_from_slice(b".json");
    join(state_base, &name)
}

/// 旧版の `stamp(st)`(LS:183-186)。
pub fn stamp(st: &Option<Stat>) -> Stamp {
    let st = st.as_ref()?;
    if st.is_dir() {
        let (dev, ino, mode) = identity(st);
        Some(vec![dev, ino, i128::from(mode)])
    } else {
        let (dev, ino, mode, size, mtime, ctime) = version(st);
        Some(vec![dev, ino, i128::from(mode), size, mtime, ctime])
    }
}

/// 旧版の `held_entry(held, name, st)`(LS:189-193)。
fn held_entry(held: &Option<Held>, name: &str, st: &Option<Stat>) -> Result<Stamp> {
    let value = stamp(st);
    if let Some(held) = held {
        let same = held
            .management
            .get_str(name)
            .is_some_and(|saved| !saved.py_ne(&stamp_value(&value)));
        if !same {
            return Err(Exc::stop(
                "保存した管理入口が変わった。前の状態と管理先の変更を人が確認する",
            )
            .at("held_entry", 192));
        }
    }
    Ok(value)
}

/// 保存した記録が正しい形か確かめる(LS:175-179)。
fn validate(value: &PyValue) -> Result<Held> {
    let bad =
        || Exc::stop("保存した起動先の対応が不正。前の状態を人が確認する").at("read_binding", 177);
    let Some(dict) = value.as_dict() else {
        return Err(bad());
    };
    // `held.get("schema") != 2`(`2.0` と `True` の扱いも `!=` と同じ)。
    let schema_ok = dict
        .get_str("schema")
        .is_some_and(|schema| !schema.py_ne(&PyValue::from(2i64)));
    if !schema_ok {
        return Err(bad());
    }
    let mut strings = Vec::new();
    for key in ["input", "top", "repo_admin", "common"] {
        match dict.get_str(key).and_then(PyValue::as_str) {
            Some(text) => strings.push(text.as_codepoints().to_vec()),
            None => return Err(bad()),
        }
    }
    let Some(management) = dict.get_str("management").and_then(PyValue::as_dict) else {
        return Err(Exc::stop("保存した管理入口の状態が無い").at("read_binding", 179));
    };
    let mut strings = strings.into_iter();
    Ok(Held {
        input: strings.next().unwrap(),
        top: strings.next().unwrap(),
        repo_admin: strings.next().unwrap(),
        common: strings.next().unwrap(),
        management: management.clone(),
        state_root: dict.get_str("state_root").cloned(),
    })
}

/// 旧版の `read_binding(observation, path)`(LS:164-180)。`depth` は、この関数のフレームの深さ。
fn read_binding(
    system: &mut dyn System,
    observation: &mut Observation,
    path: &[u8],
    env: Env,
    depth: usize,
) -> Result<Option<Held>> {
    let parent = observation
        .directory(system, &pathops::dirname(path), true)
        .map_err(|e| e.at("read_binding", 165))?;
    let Some(parent) = parent else {
        return Ok(None);
    };
    let base = pathops::basename(path);
    let item = observation
        .entry(system, parent, &base)
        .map_err(|e| e.at("read_binding", 168))?;
    let Some(item) = item else {
        return Ok(None);
    };
    let raw = observation
        .pointer(system, parent, &base, &item)
        .map_err(|e| e.at("read_binding", 172))?;
    let value = match pyjson::loads_bytes(&raw, Hooks::None, ctx(env, depth)) {
        Ok(value) => value,
        Err(error) => {
            let cause = jsonmap::exception(&error, &raw).at("read_binding", 172);
            if cause.caught_by_binding_reader() {
                return Err(
                    Exc::stop("保存した起動先の対応を読めない。前の状態を人が確認する")
                        .caused_by(cause)
                        .at("read_binding", 174),
                );
            }
            return Err(cause);
        }
    };
    validate(&value).map(Some)
}

/// 旧版の `resolve(repo, state_base)`(LS:196-266)。`depth` は、この関数のフレームの深さ。
pub fn resolve(
    system: &mut dyn System,
    repo: &PathArg,
    state_base: &PathArg,
    env: Env,
    depth: usize,
) -> Result<Resolved> {
    // 呼出側が選んだ repo 自体のリンクは、従来の `cd -P` と同じく物理化する。
    // その後に読む管理ファイルや親はリンクを辿らない。
    let repo = match repo {
        PathArg::Text(text) => text,
        PathArg::EmptyList => return Err(abspath_of_list().at("resolve", 199)),
    };
    let input_path = abspath(system, repo).map_err(|e| e.at("resolve", 199))?;
    let top = realpath(system, Calls(depth), &input_path).map_err(|e| e.at("resolve", 200))?;
    let state_base = match state_base {
        PathArg::Text(text) => text,
        PathArg::EmptyList => return Err(abspath_of_list().at("resolve", 201)),
    };
    let state_base = abspath(system, state_base).map_err(|e| e.at("resolve", 201))?;
    let state_base =
        realpath(system, Calls(depth), &state_base).map_err(|e| e.at("resolve", 201))?;
    let mut observation = Observation::new(system);
    let body = resolve_body(
        system,
        &mut observation,
        &input_path,
        &top,
        &state_base,
        env,
        depth,
    );
    // `finally: observation.close()`(LS:266)。閉じる失敗は、処理中の例外があればその後ろの文脈になる。
    match (body, observation.close(system)) {
        (Ok(resolved), Ok(())) => Ok(resolved),
        (Ok(_), Err(error)) => Err(error.at("resolve", 266)),
        (Err(body), Ok(())) => Err(body),
        (Err(body), Err(error)) => Err(error.at("resolve", 266).during(body)),
    }
}

#[allow(clippy::too_many_lines)]
fn resolve_body(
    system: &mut dyn System,
    observation: &mut Observation,
    input_path: &[u8],
    top: &[u8],
    state_base: &[u8],
    env: Env,
    depth: usize,
) -> Result<Resolved> {
    let anchor_path = binding_path(input_path, state_base);
    let held = read_binding(system, observation, &anchor_path, env, depth + 1)
        .map_err(|e| e.at("resolve", 205))?;
    if let Some(held) = &held {
        let input_text = decode_fs_string(input_path);
        let top_text = decode_fs_string(top);
        if held.input != input_text.as_codepoints() || held.top != top_text.as_codepoints() {
            return Err(Exc::stop(
                "起動先が保存した対応と違う。前の状態と起動先の変更を人が確認する",
            )
            .at("resolve", 207));
        }
    }
    let root = observation
        .directory(system, top, false)
        .map_err(|e| e.at("resolve", 208))?
        .expect("missing=False は欠けた段で例外にする");
    let dotgit = observation
        .entry(system, root, b".git")
        .map_err(|e| e.at("resolve", 209))?;
    let dotgit_stamp = held_entry(&held, "dotgit", &dotgit).map_err(|e| e.at("resolve", 210))?;
    let Some(dotgit) = dotgit else {
        // 診断だけを選ぶ。bare/subdir でも Git や config 本文は使わない。
        let mut all = true;
        for name in [&b"HEAD"[..], b"objects", b"refs"] {
            let found = observation
                .entry(system, root, name)
                // `all(… for name in …)` の生成器の式は、別のフレーム(`<genexpr>`)になる。
                .map_err(|e| e.at("<genexpr>", 213).at("resolve", 213))?;
            if found.is_none() {
                all = false;
                break;
            }
        }
        if all {
            return Err(Exc::stop("bare: bare リポジトリには使えない").at("resolve", 214));
        }
        let mut ancestor = pathops::dirname(top);
        while ancestor != pathops::dirname(&ancestor) {
            let parent = observation
                .directory(system, &ancestor, false)
                .map_err(|e| e.at("resolve", 217))?
                .expect("missing=False は欠けた段で例外にする");
            let found = observation
                .entry(system, parent, b".git")
                .map_err(|e| e.at("resolve", 218))?;
            if found.is_some() {
                return Err(
                    Exc::stop("not-toplevel: --repo が作業ツリーのトップでない").at("resolve", 219)
                );
            }
            ancestor = pathops::dirname(&ancestor);
        }
        return Err(Exc::stop("not-git: 指定した場所に Git の管理入口が無い").at("resolve", 221));
    };
    let admin = if dotgit.is_dir() {
        join(top, b".git")
    } else {
        let raw = observation
            .pointer(system, root, b".git", &dotgit)
            .map_err(|e| e.at("resolve", 225))?;
        pointer_path(system, &raw, top, b"gitdir: ").map_err(|e| e.at("resolve", 225))?
    };
    if let Some(held) = &held
        && held.repo_admin != decode_fs_string(&admin).as_codepoints()
    {
        return Err(Exc::stop(
            "Git 管理先が保存した対応と違う。前の状態と管理先の変更を人が確認する",
        )
        .at("resolve", 227));
    }
    let admin_fd = observation
        .directory(system, &admin, false)
        .map_err(|e| e.at("resolve", 228))?
        .expect("missing=False は欠けた段で例外にする");
    let admin_stat = system
        .fstat(admin_fd)
        .map_err(|e| os_exc(e, None, "resolve", 229))?;
    let admin_stamp =
        held_entry(&held, "admin", &Some(admin_stat)).map_err(|e| e.at("resolve", 229))?;
    let commondir = observation
        .entry(system, admin_fd, b"commondir")
        .map_err(|e| e.at("resolve", 230))?;
    let commondir_stamp =
        held_entry(&held, "commondir", &commondir).map_err(|e| e.at("resolve", 231))?;
    let common = match &commondir {
        None => admin.clone(),
        Some(item) => {
            let raw = observation
                .pointer(system, admin_fd, b"commondir", item)
                .map_err(|e| e.at("resolve", 232))?;
            pointer_path(system, &raw, &admin, b"").map_err(|e| e.at("resolve", 232))?
        }
    };
    if let Some(held) = &held
        && held.common != decode_fs_string(&common).as_codepoints()
    {
        return Err(Exc::stop(
            "共有管理先が保存した対応と違う。前の状態と管理先の変更を人が確認する",
        )
        .at("resolve", 234));
    }
    let common_fd = observation
        .directory(system, &common, false)
        .map_err(|e| e.at("resolve", 235))?
        .expect("missing=False は欠けた段で例外にする");
    let common_stat = system
        .fstat(common_fd)
        .map_err(|e| os_exc(e, None, "resolve", 236))?;
    let common_stamp =
        held_entry(&held, "common", &Some(common_stat)).map_err(|e| e.at("resolve", 236))?;
    let state_id = sha256_hex(&common)[..16].to_owned();
    let state_path = join(state_base, state_id.as_bytes());
    let state_fd = observation
        .directory(system, &state_path, true)
        .map_err(|e| e.at("resolve", 239))?;
    let state_identity = match state_fd {
        None => None,
        Some(fd) => {
            let st = system
                .fstat(fd)
                .map_err(|e| os_exc(e, None, "resolve", 240))?;
            stamp(&Some(st))
        }
    };
    let state_root = state_root_value(&state_path, &state_identity);
    if let Some(held) = &held {
        // `held.get("state_root") != state_root`(辞書として比べる。欄が無ければ `None` と比べる)。
        let saved = held.state_root.clone().unwrap_or(PyValue::None);
        if saved.py_ne(&state_root) {
            return Err(
                Exc::stop("保存した状態の置き場が変わった。前の状態を人が確認する")
                    .at("resolve", 242),
            );
        }
    }
    let mut inflight = "absent";
    let mut stop_mark = "absent";
    let mut locked = false;
    if let Some(state_fd) = state_fd {
        let lock = observation
            .entry(system, state_fd, b"lock")
            .map_err(|e| e.at("resolve", 246))?;
        locked = lock_is_held(system, state_fd, &lock).map_err(|e| e.at("resolve", 246))?;
        let inflight_stat = observation
            .entry(system, state_fd, b"inflight")
            .map_err(|e| e.at("resolve", 247))?;
        inflight = kind(&inflight_stat);
        let stop_stat = observation
            .entry(system, state_fd, b"stop-mark.md")
            .map_err(|e| e.at("resolve", 248))?;
        stop_mark = kind(&stop_stat);
        for name in [&b"lock"[..], b"last-verified.json"] {
            let st = observation
                .entry(system, state_fd, name)
                .map_err(|e| e.at("resolve", 250))?;
            if !matches!(kind(&st), "absent" | "file") {
                return Err(
                    Exc::stop("保存状態の制御ファイルが通常ファイルでない").at("resolve", 251)
                );
            }
        }
        if inflight == "directory" {
            let inflight_path = join(&state_path, b"inflight");
            let inflight_fd = observation
                .directory(system, &inflight_path, false)
                .map_err(|e| e.at("resolve", 253))?
                .expect("missing=False は欠けた段で例外にする");
            for name in [&b"meta"[..], b"base.json"] {
                let st = observation
                    .entry(system, inflight_fd, name)
                    .map_err(|e| e.at("resolve", 255))?;
                if kind(&st) != "file" {
                    return Err(
                        Exc::stop("イテレーションの途中の印が通常ファイルを持たない")
                            .at("resolve", 256),
                    );
                }
            }
        }
    }
    if !matches!(inflight, "absent" | "directory") || !matches!(stop_mark, "absent" | "file") {
        return Err(Exc::stop("中断印の種類を安全に確認できない").at("resolve", 258));
    }
    observation
        .check(system)
        .map_err(|e| e.at("resolve", 259))?;
    let management = Management {
        dotgit: dotgit_stamp,
        admin: admin_stamp,
        commondir: commondir_stamp,
        common: common_stamp,
    };
    // `management_sha256`: `management` をキーの順に並べた `json.dumps`(既定の区切り)の UTF-8 の SHA-256。
    let encoded = dumps(
        &management_value(&management),
        DumpOptions::SORT_KEY,
        env,
        depth,
    )
    .map_err(|e| e.at("resolve", 264))?;
    let encoded: Vec<u8> = encoded.iter().map(|c| *c as u8).collect();
    Ok(Resolved {
        input: input_path.to_vec(),
        top: top.to_vec(),
        repo_admin: admin,
        common,
        state_id,
        state_path,
        state_exists: state_fd.is_some(),
        inflight,
        stop_mark,
        locked,
        management,
        state_identity,
        binding_path: anchor_path,
        bound: held.is_some(),
        management_sha256: sha256_hex(&encoded),
    })
}

fn state_root_value(path: &[u8], identity: &Stamp) -> PyValue {
    let mut dict = PyDict::new();
    dict.insert_str("path", text(path));
    dict.insert_str("identity", stamp_value(identity));
    PyValue::Dict(dict)
}

fn management_value(management: &Management) -> PyValue {
    let mut dict = PyDict::new();
    dict.insert_str("dotgit", stamp_value(&management.dotgit));
    dict.insert_str("admin", stamp_value(&management.admin));
    dict.insert_str("commondir", stamp_value(&management.commondir));
    dict.insert_str("common", stamp_value(&management.common));
    PyValue::Dict(dict)
}

impl Resolved {
    /// `print(json.dumps(result, ensure_ascii=True))` の中身(改行は `print` が足す)。キーの順は LS:260-264。
    pub fn to_json(&self, env: Env, depth: usize) -> Result<Vec<u32>> {
        let mut dict = PyDict::new();
        dict.insert_str("input", text(&self.input));
        dict.insert_str("top", text(&self.top));
        dict.insert_str("repo_admin", text(&self.repo_admin));
        dict.insert_str("common", text(&self.common));
        dict.insert_str("state_id", PyValue::from(self.state_id.as_str()));
        dict.insert_str("state_path", text(&self.state_path));
        dict.insert_str("state_exists", PyValue::Bool(self.state_exists));
        let mut markers = PyDict::new();
        markers.insert_str("inflight", PyValue::from(self.inflight));
        markers.insert_str("stop_mark", PyValue::from(self.stop_mark));
        dict.insert_str("markers", PyValue::Dict(markers));
        dict.insert_str("locked", PyValue::Bool(self.locked));
        dict.insert_str("management", management_value(&self.management));
        dict.insert_str(
            "state_root",
            state_root_value(&self.state_path, &self.state_identity),
        );
        dict.insert_str("binding_path", text(&self.binding_path));
        dict.insert_str("bound", PyValue::Bool(self.bound));
        dict.insert_str(
            "management_sha256",
            PyValue::from(self.management_sha256.as_str()),
        );
        dumps(&PyValue::Dict(dict), DumpOptions::RECEIPT, env, depth)
    }

    /// 保存ファイルのバイト列(LS:280-281。`json.dumps(…, ensure_ascii=True).encode() + b"\n"`)。
    fn saved_bytes(&self, env: Env, depth: usize) -> Result<Vec<u8>> {
        let mut dict = PyDict::new();
        dict.insert_str("schema", PyValue::from(2i64));
        dict.insert_str("input", text(&self.input));
        dict.insert_str("top", text(&self.top));
        dict.insert_str("repo_admin", text(&self.repo_admin));
        dict.insert_str("common", text(&self.common));
        dict.insert_str("management", management_value(&self.management));
        dict.insert_str(
            "state_root",
            state_root_value(&self.state_path, &self.state_identity),
        );
        let encoded = dumps(&PyValue::Dict(dict), DumpOptions::RECEIPT, env, depth)?;
        let mut bytes: Vec<u8> = encoded.iter().map(|c| *c as u8).collect();
        bytes.push(b'\n');
        Ok(bytes)
    }
}

/// `bind` の `expected`(`--expect-*` の 4 つ。順は top・repo_admin・common・management_sha256)。
pub struct Expectation {
    pub top: Expected,
    pub repo_admin: Expected,
    pub common: Expected,
    pub management_sha256: Expected,
}

impl Expectation {
    fn matches(&self, result: &Resolved) -> bool {
        let same = |expected: &Expected, value: &[u8]| matches!(expected, PathArg::Text(text) if text == value);
        same(&self.top, &result.top)
            && same(&self.repo_admin, &result.repo_admin)
            && same(&self.common, &result.common)
            && same(&self.management_sha256, result.management_sha256.as_bytes())
    }
}

/// 旧版の `bind(repo, state_base, expected)`(LS:269-300)。`depth` は、この関数のフレームの深さ。
pub fn bind(
    system: &mut dyn System,
    repo: &PathArg,
    state_base: &PathArg,
    expected: &Expectation,
    env: Env,
    depth: usize,
) -> Result<Resolved> {
    let mut result =
        resolve(system, repo, state_base, env, depth + 1).map_err(|e| e.at("bind", 271))?;
    if !expected.matches(&result) {
        return Err(Exc::stop("Git 検証後に起動先が変わった").at("bind", 273));
    }
    if result.bound {
        return Ok(result);
    }
    let mut observation = Observation::new(system);
    let body = bind_body(system, &mut observation, &mut result, env, depth);
    match (body, observation.close(system)) {
        (Ok(()), Ok(())) => Ok(result),
        (Ok(()), Err(error)) => Err(error.at("bind", 300)),
        (Err(body), Ok(())) => Err(body),
        (Err(body), Err(error)) => Err(error.at("bind", 300).during(body)),
    }
}

fn bind_body(
    system: &mut dyn System,
    observation: &mut Observation,
    result: &mut Resolved,
    env: Env,
    depth: usize,
) -> Result<()> {
    let parent = observation
        .directory(system, &pathops::dirname(&result.binding_path), false)
        .map_err(|e| e.at("bind", 278))?
        .expect("missing=False は欠けた段で例外にする");
    let name = pathops::basename(&result.binding_path);
    let data = result
        .saved_bytes(env, depth)
        .map_err(|e| e.at("bind", 280))?;
    observation.check(system).map_err(|e| e.at("bind", 282))?;
    let fd = system
        .open(
            Some(parent),
            &name,
            OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW,
            Some(0o600),
        )
        .map_err(|e| os_exc(e, Some(&name), "bind", 283))?;
    let written = (|| -> Result<()> {
        let mut offset = 0usize;
        while offset < data.len() {
            observation.tick(system).map_err(|e| e.at("bind", 287))?;
            let count = system
                .write(fd, &data[offset..])
                .map_err(|e| os_exc(e, None, "bind", 288))?;
            if count == 0 {
                return Err(Exc::stop("起動先の対応を保存できない").at("bind", 290));
            }
            offset += count;
        }
        system.fsync(fd).map_err(|e| os_exc(e, None, "bind", 292))?;
        Ok(())
    })();
    // `finally: os.close(fd)`(LS:294)。
    match (written, system.close(fd)) {
        (Ok(()), Ok(())) => {}
        (Ok(()), Err(error)) => return Err(os_exc(error, None, "bind", 294)),
        (Err(body), Ok(())) => return Err(body),
        (Err(body), Err(error)) => return Err(os_exc(error, None, "bind", 294).during(body)),
    }
    system
        .fsync(parent)
        .map_err(|e| os_exc(e, None, "bind", 295))?;
    observation.check(system).map_err(|e| e.at("bind", 296))?;
    result.bound = true;
    Ok(())
}

#[cfg(test)]
mod tests;
