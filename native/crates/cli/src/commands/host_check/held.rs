//! 控えの読みと、保持した reader の 3 つの呼び出し(`host-check.py`:977-986・:1040-1081・:1135-1201)。
//!
//! 旧版は、控えの隣の `environment-guard.py`(コピー)を読み、SHA-256 を控えの `guard_sha256` と照らしてから、読んだ
//! バイト列を実行して reader の関数を呼ぶ。Rust は、読み取りと照合を同じ順・同じ文でし、コピーは実行せず、S2E の
//! reader を呼ぶ(2026-12-25 の決定)。コピーの中身は SHA-256 の計算にだけ使い、照合を省く入口は無い。
//!
//! 3 つの呼び出しは、`guard_sha256` の形の確かめ方が違うので、前半をまとめない。共通なのは、読み取りと SHA-256 の計算
//! だけ。reader の失敗は、型に関係なく(`KeyboardInterrupt` を除く)、呼び出しごとの対応表で固定の理由へ置き換える
//! (パスや値を含む文を外へ出さない)。
//!
//! `depth` は、この部品を呼ぶフレームの深さ(3 コマンドの `verified_*` は 3 から呼ばれ、自分は 4)。
use super::fs::{MAX_TEXT, read_regular};
use super::manifest::note_codec;
use super::proof::digest_value;
use super::py::{ctx, fullmatch_hex64, is_hex64, sha256_hex};
use super::runtime::{Cx, check_signals};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{Call, Hooks, PyCtx, enter_call, loads_bytes};
use crate::commands::environment_guard::pyops::{as_text, text};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::reader;
use crate::commands::environment_guard::specs::Host;
use dev_workflow_core::loop_state::CodepointString;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;

/// `MAX_STATE`(控えの大きさの上限)。
pub const MAX_STATE: i64 = 64 * 1024 * 1024;

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

/// 部品(控えから読み出した skill・command・agent・plugin のファイル 1 つ分)。旧版の辞書の項目と同じ名前。
#[derive(Clone, Debug)]
pub struct Component {
    pub key: Vec<u32>,
    pub kind: Vec<u32>,
    pub root: Vec<u32>,
    pub relative: Vec<u32>,
    pub path: Vec<u32>,
    pub raw: Rc<[u8]>,
    /// 次の 3 つは、項目に無いとき `None`(旧版は `item.get(…)` で読むので、値が `None` のときと同じになる)。
    pub source: Option<PyValue>,
    pub plugin: Option<PyValue>,
    pub entry: Option<PyValue>,
    /// `held_directories`(控えにあるフォルダの相対パス。鍵が無いときは空)。
    pub held_directories: Rc<[Vec<u32>]>,
    /// `namespace_source`(`component_manifests` が、選んだ marketplace の項目にだけ付ける)。
    pub namespace_source: Option<&'static str>,
}

impl Component {
    /// `item.get('source') == name`。
    pub fn source_is(&self, name: &str) -> bool {
        let source = self.source.as_ref().and_then(as_text);
        source.is_some_and(|source| source == cps(name))
    }
}

/// 旧版の `load_state(path, expected)`。
pub fn load_state(
    cx: &Cx<'_>,
    path: &PyValue,
    expected: &PyValue,
    depth: usize,
) -> Result<PyDict, PyException> {
    enter_call(depth + 1, Call::Frame)?;
    // `re.fullmatch('[0-9a-f]{64}', expected or '')`
    if !expected.truthy() || !fullmatch_hex64(expected)? {
        return Err(stop("環境の控えの保持値が必要"));
    }
    let raw = read_regular(cx, path, MAX_STATE)?;
    if PyValue::from(sha256_hex(&raw).as_str()).py_ne(expected) {
        return Err(stop("環境の控えが保持値と一致しない"));
    }
    // 重複した名前は拒まない(後の値を採る)。
    let value = loads_bytes(&raw, Hooks::None, ctx(depth + 1))?;
    note_codec(&raw);
    match value {
        PyValue::Dict(dict)
            if dict
                .get_str("version")
                .is_some_and(|version| version.py_eq(&PyValue::from(3)))
                && matches!(dict.get_str("entries"), Some(PyValue::Dict(_))) =>
        {
            Ok(dict)
        }
        _ => Err(stop("環境の控えの形式が違う")),
    }
}

/// `Path(state_path).parent / 'environment-guard.py'` を上限 4 MiB まで読み、SHA-256 だけを返す。
/// `state_path` は、`load_state` が正規化された絶対パスだと確かめた後の値。
fn guard_copy_sha256(cx: &Cx<'_>, state_path: &PyValue) -> Result<String, PyException> {
    let state = as_text(state_path).expect("`load_state` が絶対パスの文字列だと確かめた");
    let parent = state
        .iter()
        .rposition(|&c| c == 0x2f)
        .expect("絶対パスには `/` がある");
    let mut path = state[..=parent].to_vec();
    path.extend(cps("environment-guard.py"));
    Ok(sha256_hex(&read_regular(cx, &text(path), MAX_TEXT)?))
}

/// reader へ渡す引数。形は `load_state` が確かめた。
fn reader_args<'a>(state_path: &'a PyValue, expected: &'a PyValue) -> (&'a [u32], &'a [u32]) {
    (
        as_text(state_path).expect("`load_state` が確かめた"),
        as_text(expected).expect("`load_state` が確かめた"),
    )
}

/// reader の失敗を、対応表の固定の理由にする。`except Exception` は `KeyboardInterrupt` を捕まえない。
fn replaced(error: PyException, reason: impl FnOnce(&[u32]) -> &'static str) -> PyException {
    if error.type_name == "KeyboardInterrupt" {
        return error;
    }
    stop(reason(error.message.as_codepoints())).without_context()
}

fn lookup(table: &[(&str, &'static str)], detail: &[u32], fallback: &'static str) -> &'static str {
    table
        .iter()
        .find(|(from, _)| cps(from) == detail)
        .map_or(fallback, |(_, to)| to)
}

/// `verified_host_settings` の対応表。
pub const HOST_SETTINGS_REASONS: [(&str, &str); 18] = [
    (
        "配布物または利用者環境が変わった",
        "配布物または利用者の設定の内容が変わった",
    ),
    (
        "導入リンクが開始時から変わった",
        "導入リンクが控えた時から変わった",
    ),
    (
        "導入リンクの対象が開始時から変わった",
        "導入リンクの対象が控えた時から変わった",
    ),
    (
        "導入リンクが走査中に変わった",
        "導入リンクが控えた時から変わった",
    ),
    (
        "導入リンクの対象が走査中に変わった",
        "導入リンクの対象が控えた時から変わった",
    ),
    (
        "component の親または導入リンクが検査中に変わった",
        "導入リンクが控えた時から変わった",
    ),
    (
        "本文読取前に監視対象が変わった",
        "控えた時から内容が変わった",
    ),
    (
        "本文読取前にリンク対象が変わった",
        "控えた時から内容が変わった",
    ),
    (
        "component 導入リンクが開始時から変わった",
        "導入リンクが控えた時から変わった",
    ),
    (
        "component 導入リンクの対象が開始時から変わった",
        "導入リンクの対象が控えた時から変わった",
    ),
    (
        "component の実体が開始時から変わった",
        "控えた時から component の実体が変わった",
    ),
    (
        "component の導入リンクが検査中に変わった",
        "控えた時から component の実体が変わった",
    ),
    (
        "component が読取中に変わった",
        "控えた時から component の実体が変わった",
    ),
    (
        "component の集合が検査中に変わった",
        "控えた時から component の実体が変わった",
    ),
    ("host-config-path", "host-config-path"),
    ("host-settings", "host-settings"),
    ("host-config-source", "host-config-source"),
    ("hooks-disabled", "hooks-disabled"),
];

/// `read_host_settings` の失敗の文 → 固定の理由。
pub fn host_settings_reason(detail: &[u32]) -> &'static str {
    lookup(
        &HOST_SETTINGS_REASONS,
        detail,
        "host-settings の reader を検査できない",
    )
}

/// `verified_components` の対応表。
pub const COMPONENT_REASONS: [(&str, &str); 3] = [
    (
        "導入リンクが開始時から変わった",
        "導入リンクが控えた時から変わった",
    ),
    (
        "導入リンクの対象が開始時から変わった",
        "導入リンクの対象が控えた時から変わった",
    ),
    (
        "component の本文が控えた時から変わった",
        "component の本文が控えた時から変わった",
    ),
];

/// `read_components` の失敗の文 → 固定の理由。
pub fn components_reason(detail: &[u32]) -> &'static str {
    lookup(
        &COMPONENT_REASONS,
        detail,
        "component の保持 reader を検査できない",
    )
}

/// `component_policy_digest` の失敗の理由(どの文でも 1 つ)。
pub fn component_digest_reason(_detail: &[u32]) -> &'static str {
    "component の digest を検査できない"
}

/// 旧版の `verified_host_settings(state_path, expected)`。戻りは S2E の `read_host_settings` と同じ辞書。
pub fn verified_host_settings(
    cx: &Cx<'_>,
    host: &dyn Host,
    state_path: &PyValue,
    expected: &PyValue,
    depth: usize,
) -> Result<PyDict, PyException> {
    let value = load_state(cx, state_path, expected, depth + 1)?;
    // `re.fullmatch('[0-9a-f]{64}', value.get('guard_sha256', ''))`。文字列でなければ `TypeError`。
    let empty = PyValue::from("");
    let guard = value.get_str("guard_sha256").unwrap_or(&empty);
    if !matches!(value.get_str("host_settings"), Some(PyValue::List(_))) || !fullmatch_hex64(guard)?
    {
        return Err(stop("host-settings の保持記述子が無い"));
    }
    if PyValue::from(guard_copy_sha256(cx, state_path)?.as_str()).py_ne(guard) {
        return Err(stop("host-settings の reader が保持値と違う"));
    }
    let (state, sha) = reader_args(state_path, expected);
    let result = reader::read_host_settings(host, state, sha, PyCtx::new(depth + 1))
        .map_err(|error| replaced(error, host_settings_reason))?;
    check_signals()?;
    Ok(result)
}

/// 旧版の `verified_components(state_path, expected)`。
pub fn verified_components(
    cx: &Cx<'_>,
    host: &dyn Host,
    state_path: &PyValue,
    expected: &PyValue,
    depth: usize,
) -> Result<Vec<Component>, PyException> {
    let value = load_state(cx, state_path, expected, depth + 1)?;
    let guard = match value.get_str("guard_sha256") {
        Some(guard @ PyValue::Str(held)) if is_hex64(held.as_codepoints()) => guard,
        _ => return Err(stop("component の保持 reader が無い")),
    };
    if PyValue::from(guard_copy_sha256(cx, state_path)?.as_str()).py_ne(guard) {
        return Err(stop("component の保持 reader が保持値と違う"));
    }
    let (state, sha) = reader_args(state_path, expected);
    let result = reader::read_components(host, state, sha, PyCtx::new(depth + 1))
        .map_err(|error| replaced(error, components_reason))?;
    check_signals()?;
    let entries = value
        .get_str("entries")
        .and_then(PyValue::as_dict)
        .expect("`load_state` が確かめた");
    checked_components(&PyValue::List(result), entries)
}

const COMPONENT_KINDS: [&str; 8] = [
    "personal-skill",
    "enterprise-skill",
    "personal-command",
    "enterprise-command",
    "personal-agent",
    "enterprise-agent",
    "marketplace-manifest",
    "plugin",
];
const REQUIRED_NAMES: [&str; 6] = ["key", "kind", "root", "relative", "path", "raw"];
const OPTIONAL_NAMES: [&str; 3] = ["source", "plugin", "entry"];

/// `verified_components` の後半: reader の戻りの形を確かめ、控えの `entries` から `held_directories` を足す。
pub fn checked_components(
    result: &PyValue,
    entries: &PyDict,
) -> Result<Vec<Component>, PyException> {
    let bad = || stop("component の保持値の形が違う");
    let mut keys: HashSet<Vec<u32>> = HashSet::new();
    let mut checked = Vec::new();
    let mut directory_cache: HashMap<Vec<u32>, Rc<[Vec<u32>]>> = HashMap::new();
    for item in result.as_list().ok_or_else(bad)? {
        let dict = item.as_dict().ok_or_else(bad)?;
        let known = |key: &PyValue| {
            as_text(key).is_some_and(|key| {
                REQUIRED_NAMES
                    .iter()
                    .chain(&OPTIONAL_NAMES)
                    .any(|name| cps(name) == key)
            })
        };
        if !REQUIRED_NAMES.iter().all(|name| dict.contains_str(name)) || !dict.keys().all(known) {
            return Err(bad());
        }
        let field = |name: &str| dict.get_str(name).and_then(as_text);
        let (Some(key), Some(kind), Some(root), Some(relative), Some(path)) = (
            field("key"),
            field("kind"),
            field("root"),
            field("relative"),
            field("path"),
        ) else {
            return Err(bad());
        };
        let Some(PyValue::Bytes(raw)) = dict.get_str("raw") else {
            return Err(bad());
        };
        if keys.contains(key) || !COMPONENT_KINDS.iter().any(|name| cps(name) == kind) {
            return Err(bad());
        }
        let head = [&cps("component:"), kind, &[0x3a]].concat();
        if !key.starts_with(&head) || root.first() != Some(&0x2f) || path.first() != Some(&0x2f) {
            return Err(bad());
        }
        let optional = |name: &str| dict.get_str(name).cloned();
        if OPTIONAL_NAMES.iter().any(|name| {
            dict.get_str(name).is_some_and(|value| {
                !matches!(
                    value,
                    PyValue::Str(_) | PyValue::Dict(_) | PyValue::List(_) | PyValue::None
                )
            })
        }) {
            return Err(bad());
        }
        keys.insert(key.to_vec());
        let prefix = [head.as_slice(), root].concat();
        let held_directories = directory_cache
            .entry(prefix)
            .or_insert_with_key(|prefix| held_directories(prefix, entries))
            .clone();
        checked.push(Component {
            key: key.to_vec(),
            kind: kind.to_vec(),
            root: root.to_vec(),
            relative: relative.to_vec(),
            path: path.to_vec(),
            raw: raw.as_slice().into(),
            source: optional("source"),
            plugin: optional("plugin"),
            entry: optional("entry"),
            held_directories,
            namespace_source: None,
        });
    }
    Ok(checked)
}

/// 控えの `entries` のうち、`prefix` と、その下のフォルダの相対パス(控えの順)。
fn held_directories(prefix: &[u32], entries: &PyDict) -> Rc<[Vec<u32>]> {
    let directory = PyValue::from("directory");
    entries
        .iter()
        .filter_map(|(key, held)| {
            let rest = as_text(key)?.strip_prefix(prefix)?;
            if !(rest.is_empty() || rest[0] == 0x2f)
                || !held.as_list()?.first()?.eq_in_container(&directory)
            {
                return None;
            }
            let start = rest.iter().position(|&c| c != 0x2f).unwrap_or(rest.len());
            Some(rest[start..].to_vec())
        })
        .collect()
}

/// 旧版の `verified_component_digest(state_path, expected)`。`guard_sha256` の形は確かめず、比べるだけ。
pub fn verified_component_digest(
    cx: &Cx<'_>,
    host: &dyn Host,
    state_path: &PyValue,
    expected: &PyValue,
    depth: usize,
) -> Result<CodepointString, PyException> {
    let value = load_state(cx, state_path, expected, depth + 1)?;
    let copy = PyValue::from(guard_copy_sha256(cx, state_path)?.as_str());
    if !value
        .get_str("guard_sha256")
        .is_some_and(|guard| copy.py_eq(guard))
    {
        return Err(stop("component の保持 reader が保持値と違う"));
    }
    let (state, sha) = reader_args(state_path, expected);
    let result = reader::component_policy_digest(host, state, sha, PyCtx::new(depth + 1))
        .map_err(|error| replaced(error, component_digest_reason))?;
    check_signals()?;
    digest_value(&PyValue::from(result.as_str()), "component_sha256")
}

#[cfg(test)]
pub(super) mod tests {
    use super::super::fs::tests::{Scratch, plain_env, serial};
    use super::super::runtime::Plain;
    use super::*;
    use crate::commands::environment_guard::dispatch::HeldProcessHost;
    use crate::commands::environment_guard::pystr::to_string;
    use std::path::Path;

    /// 相対パスと中身だけを決めた、plugin の部品。
    pub fn plugin(root: &str, relative: &str, raw: &[u8]) -> Component {
        Component {
            key: cps(&format!("component:plugin:{root}/{relative}")),
            kind: cps("plugin"),
            root: cps(root),
            relative: cps(relative),
            path: cps(&format!("{root}/{relative}")),
            raw: raw.into(),
            source: None,
            plugin: None,
            entry: None,
            held_directories: Rc::new([]),
            namespace_source: None,
        }
    }

    fn message(error: &PyException) -> String {
        let text = to_string(error.message.as_codepoints());
        format!("{}: {text}", error.type_name)
    }

    /// `body` を中身に持つ控えを書き、パスとハッシュ値を返す。
    fn write_state(scratch: &Scratch, body: &str) -> (PyValue, PyValue) {
        std::fs::write(scratch.path("environment.json"), body).unwrap();
        let sha = sha256_hex(body.as_bytes());
        (
            scratch.text("environment.json"),
            PyValue::from(sha.as_str()),
        )
    }

    fn all_three(cx: &Cx<'_>, state: &PyValue, sha: &PyValue) -> [String; 3] {
        let host = HeldProcessHost;
        [
            verified_host_settings(cx, &host, state, sha, 3).map(drop),
            verified_components(cx, &host, state, sha, 3).map(drop),
            verified_component_digest(cx, &host, state, sha, 3).map(drop),
        ]
        .map(|result| message(&result.unwrap_err()))
    }

    #[test]
    fn state_is_checked_before_and_after_reading() {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        let scratch = Scratch::new("held-state");
        let load = |state: &PyValue, sha: &PyValue| load_state(&cx, state, sha, 3);
        let missing = scratch.text("none.json");
        for bad in ["", "a", &"A".repeat(64), &("a".repeat(64) + "\n")] {
            let error = load(&missing, &PyValue::from(bad)).unwrap_err();
            assert_eq!(message(&error), "Stop: 環境の控えの保持値が必要");
        }
        let (state, sha) = write_state(&scratch, r#"{"version": 3.0, "entries": {}}"#);
        assert_eq!(load(&state, &sha).unwrap().len(), 2);
        let other = PyValue::from("a".repeat(64).as_str());
        assert_eq!(
            message(&load(&state, &other).unwrap_err()),
            "Stop: 環境の控えが保持値と一致しない"
        );
        for body in [
            "[]",
            r#"{"version": 2, "entries": {}}"#,
            r#"{"version": 3, "entries": []}"#,
            r#"{"entries": {}}"#,
        ] {
            let (state, sha) = write_state(&scratch, body);
            assert_eq!(
                message(&load(&state, &sha).unwrap_err()),
                "Stop: 環境の控えの形式が違う"
            );
        }
    }

    #[test]
    fn the_copy_is_compared_before_the_reader_runs() {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        let scratch = Scratch::new("held-copy");
        let copy: &Path = &scratch.path("environment-guard.py");
        std::fs::write(copy, b"raise SystemExit").unwrap();
        // `guard_sha256` が無い: 前の 2 つは形で止まり、digest は比べて止まる。
        let head = r#"{"version": 3, "entries": {}, "host_settings": []"#;
        let (state, sha) = write_state(&scratch, &format!("{head}}}"));
        assert_eq!(
            all_three(&cx, &state, &sha),
            [
                "Stop: host-settings の保持記述子が無い",
                "Stop: component の保持 reader が無い",
                "Stop: component の保持 reader が保持値と違う",
            ]
        );
        // 文字列でない値は、旧版の `re.fullmatch` だけが `TypeError` にする。
        let (state, sha) = write_state(&scratch, &format!(r#"{head}, "guard_sha256": 1}}"#));
        assert_eq!(
            all_three(&cx, &state, &sha)[0],
            "TypeError: expected string or bytes-like object"
        );
        // コピーが、控えの値と違う。
        let hash = |raw: &[u8]| sha256_hex(raw);
        let with = |value: &str| format!(r#"{head}, "guard_sha256": "{value}"}}"#);
        let (state, sha) = write_state(&scratch, &with(&hash(b"other")));
        assert_eq!(
            all_three(&cx, &state, &sha),
            [
                "Stop: host-settings の reader が保持値と違う",
                "Stop: component の保持 reader が保持値と違う",
                "Stop: component の保持 reader が保持値と違う",
            ]
        );
        // 値がそろえば reader へ進む。reader の失敗の文は、固定の理由に替わる。
        let (state, sha) = write_state(&scratch, &with(&hash(b"raise SystemExit")));
        assert_eq!(
            all_three(&cx, &state, &sha),
            [
                "Stop: host-settings の reader を検査できない",
                "Stop: component の保持 reader を検査できない",
                "Stop: component の digest を検査できない",
            ]
        );
        // 上限を 1 バイト超えるコピーと、無いコピーは、ハッシュ値の前に止まる。
        std::fs::write(copy, vec![b'#'; MAX_TEXT as usize + 1]).unwrap();
        let large = all_three(&cx, &state, &sha);
        std::fs::remove_file(copy).unwrap();
        let missing = all_three(&cx, &state, &sha);
        for (large, missing) in large.iter().zip(&missing) {
            assert!(!large.contains("保持値と違う"), "{large}");
            assert!(missing.starts_with("FileNotFoundError: "), "{missing}");
        }
    }

    #[test]
    fn failures_of_the_reader_become_fixed_reasons() {
        for (detail, reason) in HOST_SETTINGS_REASONS {
            assert_eq!(host_settings_reason(&cps(detail)), reason);
        }
        for (detail, reason) in COMPONENT_REASONS {
            assert_eq!(components_reason(&cps(detail)), reason);
        }
        let secret = cps("[Errno 2] No such file or directory: '/home/x'");
        assert_eq!(
            host_settings_reason(&secret),
            "host-settings の reader を検査できない"
        );
        // 別の呼び出しの表の文は使わない。
        assert_eq!(
            components_reason(&cps("host-settings")),
            "component の保持 reader を検査できない"
        );
        assert_eq!(
            component_digest_reason(&cps("導入リンクが開始時から変わった")),
            "component の digest を検査できない"
        );
        // 型は関係なく替わる。`KeyboardInterrupt` だけは、そのまま外へ出る。
        for name in ["OSError", "RecursionError", "KeyError", "Stop"] {
            let error = replaced(PyException::new(name, "x"), component_digest_reason);
            assert_eq!(message(&error), "Stop: component の digest を検査できない");
        }
        let interrupt = replaced(
            PyException::new("KeyboardInterrupt", ""),
            component_digest_reason,
        );
        assert_eq!(interrupt.type_name, "KeyboardInterrupt");
    }

    #[test]
    fn components_get_the_directories_below_their_root() {
        let state = br#"{"component:plugin:/r": ["directory", 493], "component:plugin:/r/d//": ["directory"],
            "component:plugin:/r/f": ["file"], "component:plugin:/rx": ["directory"], "component:plugin:/r/g": "directory"}"#;
        let entries = loads_bytes(state, Hooks::None, ctx(2)).unwrap();
        let entries = entries.as_dict().unwrap();
        let item = |change: &dyn Fn(&mut PyDict)| {
            let mut item = PyDict::new();
            for (name, value) in [
                ("key", "component:plugin:/r/a"),
                ("kind", "plugin"),
                ("root", "/r"),
                ("relative", "a"),
                ("path", "/r/a"),
            ] {
                item.insert_str(name, PyValue::from(value));
            }
            item.insert_str("raw", PyValue::Bytes(b"x".to_vec()));
            change(&mut item);
            PyValue::Dict(item)
        };
        let good = item(&|_| ());
        let found = checked_components(&PyValue::List(vec![good.clone()]), entries).unwrap();
        assert_eq!(*found[0].held_directories, [cps(""), cps("d//")]);
        let changes: [&dyn Fn(&mut PyDict); 7] = [
            &|item| item.insert_str("raw", PyValue::from("x")),
            &|item| item.insert_str("kind", PyValue::from("other")),
            &|item| item.insert_str("key", PyValue::from("component:plugi:/r/a")),
            &|item| item.insert_str("root", PyValue::from("r")),
            &|item| item.insert_str("path", PyValue::from("")),
            &|item| item.insert_str("source", PyValue::from(1)),
            &|item| item.insert_str("extra", PyValue::None),
        ];
        let mut bad: Vec<_> = changes
            .iter()
            .map(|change| PyValue::List(vec![item(change)]))
            .collect();
        bad.extend([PyValue::None, PyValue::List(vec![good.clone(), good])]);
        for result in bad {
            assert_eq!(
                message(&checked_components(&result, entries).unwrap_err()),
                "Stop: component の保持値の形が違う"
            );
        }
    }
}
