//! 名前空間から求める固定の設定と、方針の確認用の値(`host-check.py`:1205・:1562-1631・:1887-1896)。
use super::proof::{RESOLVER_VERSION, digest_value};
use super::py::{ctx, sha256_hex};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{
    as_text, dict, get_attr_dict, list, text, text_of,
};
use crate::commands::environment_guard::pystr::{cps, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_core::loop_state::CodepointString;
use std::collections::HashSet;

/// `NATIVE_RESERVED`(名前の順。旧版は、出す所で並べ替える)。
pub const NATIVE_RESERVED: [&str; 4] = ["checkup", "design", "doctor", "plugin-authoring"];

/// 値を固定する 3 つの設定の名前と値(旧版が確かめる順)。
const FIXED_FLAGS: [(&str, bool); 3] = [
    ("disableBundledSkills", true),
    ("syncClaudeAiSkills", false),
    ("syncClaudeAiPlugins", false),
];

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

/// 名前空間の定義 1 つ(旧版の `definitions` の項目と、`loaded_commands` の値)。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Definition {
    pub primary: Vec<u32>,
    pub alias: Option<Vec<u32>>,
    pub kind: Vec<u32>,
    /// `skill` か `command`。
    pub loader: &'static str,
    pub path: Vec<u32>,
    pub public: bool,
    pub model: bool,
    pub plugin: Option<Vec<u32>>,
    pub content_sha256: String,
}

/// 呼び出し先 1 つ(旧版の `invocation_routes` の値)。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Route {
    pub target: Vec<u32>,
    pub user: bool,
    pub model: bool,
}

/// 旧版の `component_namespace` の戻り。`loaded_commands` は `definitions` から決まるので持たない。
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Namespace {
    pub definitions: Vec<Definition>,
    pub invocation_routes: Vec<(Vec<u32>, Route)>,
    pub lookup_names: Vec<Vec<u32>>,
    pub invocation_names: Vec<Vec<u32>>,
    pub model_invocation_names: Vec<Vec<u32>>,
    pub public_names: Vec<Vec<u32>>,
}

fn names(items: &[Vec<u32>]) -> PyValue {
    list(items.iter().cloned().map(text).collect())
}

fn keyed(items: impl Iterator<Item = (Vec<u32>, PyDict)>) -> PyValue {
    let mut out = PyDict::new();
    for (key, value) in items {
        out.insert(text(key), PyValue::Dict(value))
            .expect("文字列は hash できる");
    }
    PyValue::Dict(out)
}

impl Namespace {
    /// 方針の値と、`component-policy` の出力の両方に入る 6 つの項目。
    fn shared_fields(&self) -> Vec<(&'static str, PyValue)> {
        let optional = |value: &Option<Vec<u32>>| value.clone().map_or(PyValue::None, text);
        let loaded = self.definitions.iter().map(|item| {
            let fields = dict(vec![
                ("primary", text(item.primary.clone())),
                ("alias", optional(&item.alias)),
                ("kind", text(item.kind.clone())),
                ("loader", text_of(item.loader)),
                ("plugin", optional(&item.plugin)),
                ("content_sha256", text_of(&item.content_sha256)),
                ("public", PyValue::Bool(item.public)),
                ("model", PyValue::Bool(item.model)),
            ]);
            (item.primary.clone(), fields)
        });
        let routes = self.invocation_routes.iter().map(|(name, route)| {
            let fields = dict(vec![
                ("target", text(route.target.clone())),
                ("user", PyValue::Bool(route.user)),
                ("model", PyValue::Bool(route.model)),
            ]);
            (name.clone(), fields)
        });
        vec![
            ("loaded_commands", keyed(loaded)),
            ("invocation_routes", keyed(routes)),
            ("invocation_names", names(&self.invocation_names)),
            ("lookup_names", names(&self.lookup_names)),
            (
                "model_invocation_names",
                names(&self.model_invocation_names),
            ),
            ("public_names", names(&self.public_names)),
        ]
    }
}

/// 旧版の `fixed_host_policy` の戻り。変わるのは、`off` にする名前だけ。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct FixedPolicy {
    /// `skillOverrides` で `off` にする名前(名前の順)。
    pub off: Vec<&'static str>,
}

impl FixedPolicy {
    pub fn to_value(&self) -> PyValue {
        let mut out = PyDict::new();
        for (name, value) in FIXED_FLAGS {
            out.insert_str(name, PyValue::Bool(value));
        }
        let off = self.off.iter().map(|&name| (name, text_of("off")));
        out.insert_str("skillOverrides", PyValue::Dict(dict(off.collect())));
        PyValue::Dict(out)
    }
}

/// 旧版の `fixed_host_policy(namespace)`: plugin でない有効な定義から、固定するホストの設定を求める。
pub fn fixed_host_policy(namespace: &Namespace) -> FixedPolicy {
    let external = || {
        namespace.definitions.iter().filter(|item| {
            item.kind.starts_with(&cps("enterprise-")) || item.kind.starts_with(&cps("personal-"))
        })
    };
    let primary = |name: &[u32]| external().any(|item| item.primary == name);
    // 別名は、名前空間に残った(引ける)物だけを数える。
    let alias = |name: &[u32]| {
        external().any(|item| item.alias.as_deref() == Some(name))
            && namespace.lookup_names.iter().any(|known| known == name)
    };
    // 予約された名前は、フォルダの名前で決まる。別名でも有効になるのは `checkup` だけ。
    let present = |name: &str| {
        let name = cps(name);
        primary(&name) || (name == cps("checkup") && alias(&name))
    };
    FixedPolicy {
        off: NATIVE_RESERVED
            .into_iter()
            .filter(|name| !present(name))
            .collect(),
    }
}

/// 旧版の `policy_digest(component_digest, namespace, policy, direct_allow)`。`depth` は呼ぶフレームの深さ。
pub fn policy_digest(
    component_digest: &PyValue,
    namespace: &Namespace,
    policy: &FixedPolicy,
    direct_allow: &PyValue,
    depth: usize,
) -> Result<String, PyException> {
    let component_digest = digest_value(component_digest, "component_sha256")?;
    let mut payload = dict(namespace.shared_fields());
    payload.insert_str("component_sha256", PyValue::Str(component_digest));
    payload.insert_str("resolver_version", PyValue::from(RESOLVER_VERSION));
    payload.insert_str("fixed", policy.to_value());
    payload.insert_str("direct_allow", direct_allow.clone());
    let line = dumps(&PyValue::Dict(payload), DumpOptions::STATE, ctx(depth + 1))?;
    Ok(sha256_hex(to_string(&line).as_bytes()))
}

/// `[settings.get('user'), settings.get('cache'), *settings.get('managed', [])]`。
fn setting_sources(settings: &PyDict) -> Result<Vec<PyValue>, PyException> {
    let get = |name: &str| settings.get_str(name).cloned().unwrap_or(PyValue::None);
    let mut sources = vec![get("user"), get("cache")];
    if let Some(managed) = settings.get_str("managed") {
        let managed =
            crate::commands::environment_guard::pyops::iterate(managed).map_err(|_| {
                PyException::type_error(&format!(
                    "Value after * must be an iterable, not {}",
                    managed.type_name()
                ))
            })?;
        sources.extend(managed);
    }
    Ok(sources)
}

/// 旧版の `assert_fixed_policy(settings, policy)`: 既にある設定が、固定する値と競合しないか。
/// 真偽値の設定は、型と値の両方を見る(`1` は `true` と同じにしない)。
pub fn assert_fixed_policy(settings: &PyValue, policy: &FixedPolicy) -> Result<(), PyException> {
    let shape = || stop("host-settings の形が違う");
    let settings = settings.as_dict().ok_or_else(shape)?;
    for source in setting_sources(settings)? {
        if matches!(source, PyValue::None) {
            continue;
        }
        let source = source.as_dict().ok_or_else(shape)?;
        for (key, fixed) in FIXED_FLAGS {
            if let Some(value) = source.get_str(key)
                && !matches!(value, PyValue::Bool(value) if *value == fixed)
            {
                return Err(stop(&format!("固定する {key} と既存設定が競合している")));
            }
        }
        let Some(overrides) = source.get_str("skillOverrides") else {
            continue;
        };
        let Some(overrides) = overrides.as_dict() else {
            return Err(stop("固定する skillOverrides と既存設定が競合している"));
        };
        for name in &policy.off {
            if overrides
                .get_str(name)
                .is_some_and(|value| value.py_ne(&text_of("off")))
            {
                return Err(stop(&format!(
                    "固定する skillOverrides.{name} と既存設定が競合している"
                )));
            }
        }
    }
    Ok(())
}

/// 旧版の `apply_user_skill_off(namespace, settings)`: 設定の `off` を、呼び出し先と公開の名前からだけ外す。
pub fn apply_user_skill_off(
    namespace: &Namespace,
    settings: &PyValue,
) -> Result<Namespace, PyException> {
    let mut disabled: HashSet<Vec<u32>> = HashSet::new();
    for source in setting_sources(get_attr_dict(settings)?)? {
        let overrides = match source
            .as_dict()
            .and_then(|source| source.get_str("skillOverrides"))
        {
            None | Some(PyValue::None) => continue,
            Some(overrides) => overrides.as_dict(),
        };
        let bad = || stop("保持した skillOverrides の形が違う");
        for (name, value) in overrides.ok_or_else(bad)?.iter() {
            let name = as_text(name).ok_or_else(bad)?;
            match as_text(value) {
                Some(value) if value == cps("off") => {
                    disabled.insert(name.to_vec());
                }
                Some(value) if value == cps("on") => {}
                _ => return Err(bad()),
            }
        }
    }
    let mut result = namespace.clone();
    for (name, route) in &mut result.invocation_routes {
        if disabled.contains(name) {
            route.user = false;
            route.model = false;
        }
    }
    for names in [
        &mut result.invocation_names,
        &mut result.model_invocation_names,
        &mut result.public_names,
    ] {
        names.retain(|name| !disabled.contains(name));
    }
    Ok(result)
}

/// 旧版の `component_policy` の戻り。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ComponentPolicy {
    pub component_sha256: CodepointString,
    pub policy_sha256: String,
    pub namespace: Namespace,
    pub fixed: FixedPolicy,
}

/// 旧版の `component_policy_output(policy)`: 部品のパスや起動時の出力を混ぜない、決まった形の出力。
pub fn component_policy_output(policy: &ComponentPolicy) -> PyDict {
    let mut out = dict(policy.namespace.shared_fields());
    out.insert_str("version", PyValue::from(1));
    out.insert_str("resolver_version", PyValue::from(RESOLVER_VERSION));
    out.insert_str(
        "component_sha256",
        PyValue::Str(policy.component_sha256.clone()),
    );
    out.insert_str("policy_sha256", text_of(&policy.policy_sha256));
    out.insert_str("fixed", policy.fixed.to_value());
    out
}

#[cfg(test)]
mod tests {
    use super::super::py::ctx;
    use super::*;
    use crate::commands::environment_guard::pyjson::{Hooks, loads_bytes};
    use crate::commands::environment_guard::pystr::to_string;

    fn value(raw: &str) -> PyValue {
        loads_bytes(raw.as_bytes(), Hooks::None, ctx(2)).unwrap()
    }

    fn message(error: &PyException) -> String {
        let text = to_string(error.message.as_codepoints());
        format!("{}: {text}", error.type_name)
    }

    fn definition(primary: &str, kind: &str, alias: Option<&str>) -> Definition {
        Definition {
            primary: cps(primary),
            alias: alias.map(cps),
            kind: cps(kind),
            loader: "skill",
            path: cps("/r/x"),
            public: true,
            model: true,
            plugin: None,
            content_sha256: "a".repeat(64),
        }
    }

    #[test]
    fn names_owned_by_an_external_skill_stay_on() {
        let off = |space: &Namespace| fixed_host_policy(space).off;
        assert_eq!(off(&Namespace::default()), NATIVE_RESERVED);
        let mut space = Namespace {
            definitions: vec![
                definition("design", "personal-skill", None),
                definition("doctor", "plugin-skill", None),
                definition("x", "enterprise-command", Some("checkup")),
                definition("y", "personal-skill", Some("plugin-authoring")),
            ],
            lookup_names: vec![cps("checkup"), cps("plugin-authoring")],
            ..Namespace::default()
        };
        // 別名で残るのは `checkup` だけ。
        assert_eq!(off(&space), ["doctor", "plugin-authoring"]);
        // 使われない別名(検索の名前に無い)は数えない。
        space.lookup_names.clear();
        assert_eq!(off(&space), ["checkup", "doctor", "plugin-authoring"]);
    }

    #[test]
    fn fixed_values_are_compared_with_their_type() {
        let policy = fixed_host_policy(&Namespace::default());
        let check = |raw: &str| match assert_fixed_policy(&value(raw), &policy) {
            Ok(()) => "ok".to_owned(),
            Err(error) => message(&error),
        };
        for raw in [
            "{}",
            r#"{"user": null, "managed": [{"disableBundledSkills": true}]}"#,
            r#"{"cache": {"syncClaudeAiSkills": false, "skillOverrides": {"design": "off", "x": 1}}}"#,
        ] {
            assert_eq!(check(raw), "ok", "{raw}");
        }
        for (raw, reason) in [
            ("[]", "host-settings の形が違う"),
            (r#"{"user": []}"#, "host-settings の形が違う"),
            (
                r#"{"user": {"disableBundledSkills": 1}}"#,
                "固定する disableBundledSkills と既存設定が競合している",
            ),
            (
                r#"{"managed": [{"syncClaudeAiPlugins": true}]}"#,
                "固定する syncClaudeAiPlugins と既存設定が競合している",
            ),
            (
                r#"{"cache": {"skillOverrides": null}}"#,
                "固定する skillOverrides と既存設定が競合している",
            ),
            (
                r#"{"cache": {"skillOverrides": {"doctor": "on"}}}"#,
                "固定する skillOverrides.doctor と既存設定が競合している",
            ),
        ] {
            assert_eq!(check(raw), format!("Stop: {reason}"), "{raw}");
        }
    }

    #[test]
    fn user_off_leaves_only_the_lookup_name() {
        let route = Route {
            target: cps("a"),
            user: true,
            model: true,
        };
        let names = vec![cps("a"), cps("b")];
        let space = Namespace {
            invocation_routes: vec![(cps("a"), route.clone()), (cps("b"), route)],
            lookup_names: names.clone(),
            invocation_names: names.clone(),
            model_invocation_names: names.clone(),
            public_names: names.clone(),
            ..Namespace::default()
        };
        let settings = value(r#"{"user": {"skillOverrides": {"a": "off", "b": "on"}}}"#);
        let result = apply_user_skill_off(&space, &settings).unwrap();
        assert_eq!(result.lookup_names, names);
        for left in [
            &result.invocation_names,
            &result.model_invocation_names,
            &result.public_names,
        ] {
            assert_eq!(*left, [cps("b")]);
        }
        let flags: Vec<_> = result
            .invocation_routes
            .iter()
            .map(|(_, route)| (route.user, route.model))
            .collect();
        assert_eq!(flags, [(false, false), (true, true)]);
        let settings = value(r#"{"managed": [{"skillOverrides": {"a": "name-only"}}]}"#);
        assert_eq!(
            message(&apply_user_skill_off(&space, &settings).unwrap_err()),
            "Stop: 保持した skillOverrides の形が違う"
        );
    }

    /// 期待の値は、旧版の `policy_digest` に同じ値を渡して作った。
    #[test]
    fn the_digest_is_the_same_as_the_legacy_one() {
        let policy = fixed_host_policy(&Namespace::default());
        let digest = |component: &str| {
            policy_digest(
                &PyValue::from(component),
                &Namespace::default(),
                &policy,
                &PyValue::None,
                4,
            )
        };
        assert_eq!(
            digest(&"a".repeat(64)).unwrap(),
            "b3bf6a809e083d9e23b41e808ec530b1a7aef9509ddd702feebc0960038a012f"
        );
        assert!(message(&digest("x").unwrap_err()).starts_with("Stop: component_sha256"));
    }

    #[test]
    fn the_output_has_no_paths() {
        let namespace = Namespace {
            definitions: vec![definition("a", "personal-skill", None)],
            ..Namespace::default()
        };
        let output = component_policy_output(&ComponentPolicy {
            component_sha256: "a".repeat(64).as_str().into(),
            policy_sha256: "b".repeat(64),
            fixed: fixed_host_policy(&namespace),
            namespace,
        });
        let mut keys: Vec<_> = output
            .keys()
            .map(|key| to_string(as_text(key).unwrap()))
            .collect();
        keys.sort();
        assert_eq!(
            keys,
            [
                "component_sha256",
                "fixed",
                "invocation_names",
                "invocation_routes",
                "loaded_commands",
                "lookup_names",
                "model_invocation_names",
                "policy_sha256",
                "public_names",
                "resolver_version",
                "version",
            ]
        );
        let line = dumps(&PyValue::Dict(output), DumpOptions::SORT_KEY, ctx(2)).unwrap();
        assert!(!to_string(&line).contains("/r/x"));
    }
}
