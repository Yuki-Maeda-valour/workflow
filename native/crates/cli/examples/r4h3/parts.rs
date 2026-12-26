//! R4H-3(#549)の部品の検査の入口(起動の条件は `r4h_contract.rs`)。比較器 `native/ci/check_r4h3.py`
//! だけが使う。
//!
//! 標準入力の JSON の行(`{"id": …, "op": <名前>, "args": {…}}`)を 1 行ずつ読み、`{"id": …, "ok": …}` か
//! `{"id": …, "error": [型, 文]}` を 1 行ずつ書く。`op` を知らない・引数が足りないか余る・形が違うときは、
//! 差し込みの失敗と同じ終了コード 97 で止まる。
//!
//! - 文字列は文字番号の配列、バイト列は 16 進の文字列で渡す(単独のサロゲートを JSON の文字列では渡せないため)。
//! - 任意の型の値は、`null`・真偽値のほかを、型の名前を付けた 1 項目の対応表で渡す: `{"i": 十進}`・`{"f": 数の文字列}`・
//!   `{"s": 文字番号}`・`{"b": 16 進}`・`{"l": 列}`・`{"d": [[名前, 値], …]}`。`{"n": [形, 段, 値]}` は、値を列(`list`)か
//!   対応表(`dict`。名前は `a`)で `段` 回包んだ物。
//! - 大きいか深い値(`load_state`・`strict_json` の戻り)は、型の印つきの JSON の SHA-256 で返す。
//! - `depth` は、旧版で部品を呼ぶフレームの深さ。
//! - 引数 `stdin` を付けると、行を読まずに、fd 0 を `read_bounded_stdin` で読んだ結果の 1 行だけを書く。
use crate::environment_guard::dispatch::HeldProcessHost;
use crate::environment_guard::error::PyException;
use crate::environment_guard::pyjson::{DumpOptions, dumps};
use crate::environment_guard::pyops::text;
use crate::environment_guard::pystr::to_string;
use crate::environment_guard::pyvalue::{PyDict, PyInt, PyValue, float_repr};
use crate::environment_guard::reader::typed_json;
use crate::fail;
use crate::host_check::component::{self, Field};
use crate::host_check::grants::{self, GrantsArgs};
use crate::host_check::held::{self, Component};
use crate::host_check::manifest::{self, Label};
use crate::host_check::namespace;
use crate::host_check::policy::{self, ComponentPolicy, Definition, FixedPolicy, Namespace, Route};
use crate::host_check::py::{ctx, sha256_hex};
use crate::host_check::refuse::Refuse;
use crate::host_check::runtime::{Cx, Plain};
use crate::host_check::sanitize;
use serde_json::{Map, Value, json};
use std::cell::Cell;
use std::collections::BTreeSet;
use std::io::{BufRead, Write};

/// 1 行の引数。使った数を数え、余りを見つける。
struct Args<'a> {
    op: &'a str,
    fields: &'a Map<String, Value>,
    used: Cell<usize>,
}

fn bad(what: &str) -> ! {
    fail(&format!("部品の検査の引数の形が違う: {what}"))
}

fn codes(value: &Value) -> Vec<u32> {
    let items = value.as_array().unwrap_or_else(|| bad("文字番号の配列"));
    items
        .iter()
        .map(|code| {
            code.as_u64()
                .and_then(|code| u32::try_from(code).ok())
                .filter(|code| *code < 0x11_0000)
                .unwrap_or_else(|| bad("文字番号"))
        })
        .collect()
}

fn bytes(value: &Value) -> Vec<u8> {
    crate::hex(value.as_str().unwrap_or_else(|| bad("16 進の文字列")))
}

fn list(value: &Value) -> &[Value] {
    value.as_array().unwrap_or_else(|| bad("列"))
}

fn decimal(value: &Value) -> PyInt {
    let digits = value.as_str().unwrap_or_else(|| bad("整数"));
    match digits.strip_prefix('-') {
        Some(rest) => PyInt::from_decimal(true, rest),
        None => PyInt::from_decimal(false, digits),
    }
}

fn value_in(value: &Value) -> PyValue {
    let fields = match value {
        Value::Null => return PyValue::None,
        Value::Bool(flag) => return PyValue::Bool(*flag),
        Value::Object(fields) if fields.len() == 1 => fields,
        _ => bad("値"),
    };
    let (kind, inner) = fields.iter().next().expect("1 項目");
    match kind.as_str() {
        "i" => PyValue::Int(decimal(inner)),
        "f" => PyValue::Float(
            inner
                .as_str()
                .and_then(|text| text.parse().ok())
                .unwrap_or_else(|| bad("小数")),
        ),
        "s" => text(codes(inner)),
        "b" => PyValue::Bytes(bytes(inner)),
        "l" => PyValue::List(list(inner).iter().map(value_in).collect()),
        "d" => {
            let mut dict = PyDict::new();
            for pair in list(inner) {
                let [key, item] = list(pair) else {
                    bad("対応表の項目")
                };
                if dict.insert(value_in(key), value_in(item)).is_err() {
                    bad("対応表の名前");
                }
            }
            PyValue::Dict(dict)
        }
        "n" => {
            let [shape, count, inner] = list(inner) else {
                bad("入れ子")
            };
            let mut value = value_in(inner);
            for _ in 0..count.as_u64().unwrap_or_else(|| bad("入れ子の段")) {
                value = match shape.as_str() {
                    Some("list") => PyValue::List(vec![value]),
                    Some("dict") => {
                        let mut dict = PyDict::new();
                        dict.insert_str("a", value);
                        PyValue::Dict(dict)
                    }
                    _ => bad("入れ子の形"),
                };
            }
            value
        }
        _ => bad("値の型"),
    }
}

fn value_out(value: &PyValue) -> Value {
    match value {
        PyValue::None => Value::Null,
        PyValue::Bool(flag) => json!(flag),
        PyValue::Int(int) => json!({"i": int.to_decimal(0).expect("上限なし")}),
        PyValue::Float(float) => json!({"f": float_repr(*float)}),
        PyValue::Str(text) => json!({"s": text.as_codepoints()}),
        PyValue::Bytes(raw) => json!({"b": hex_out(raw)}),
        PyValue::List(items) => json!({"l": items.iter().map(value_out).collect::<Vec<_>>()}),
        PyValue::Dict(dict) => json!({"d": dict
            .iter()
            .map(|(key, item)| json!([value_out(key), value_out(item)]))
            .collect::<Vec<_>>()}),
    }
}

fn hex_out(raw: &[u8]) -> String {
    raw.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn typed_sha256(value: &PyValue) -> Value {
    json!(sha256_hex(typed_json(value).as_bytes()))
}

impl Args<'_> {
    fn field(&self, name: &str) -> &Value {
        self.used.set(self.used.get() + 1);
        self.fields
            .get(name)
            .unwrap_or_else(|| fail(&format!("{} の引数 {name} が無い", self.op)))
    }
    fn text(&self, name: &str) -> Vec<u32> {
        codes(self.field(name))
    }
    fn texts(&self, name: &str) -> Vec<Vec<u32>> {
        list(self.field(name)).iter().map(codes).collect()
    }
    fn raw(&self, name: &str) -> Vec<u8> {
        bytes(self.field(name))
    }
    fn value(&self, name: &str) -> PyValue {
        value_in(self.field(name))
    }
    fn number(&self, name: &str) -> usize {
        self.field(name)
            .as_u64()
            .and_then(|number| usize::try_from(number).ok())
            .unwrap_or_else(|| bad(name))
    }
    fn depth(&self) -> usize {
        self.number("depth")
    }
    fn flag(&self, name: &str) -> bool {
        self.field(name).as_bool().unwrap_or_else(|| bad(name))
    }
    fn components(&self) -> Vec<Component> {
        list(self.field("components"))
            .iter()
            .map(component_in)
            .collect()
    }
    fn namespace(&self) -> Namespace {
        namespace_in(self.field("namespace"))
    }
    /// `off` にする名前。既知の 4 つだけを受ける。
    fn fixed(&self) -> FixedPolicy {
        let off = self.texts("off").into_iter().map(|name| {
            let name = to_string(&name);
            policy::NATIVE_RESERVED
                .into_iter()
                .find(|known| *known == name)
                .unwrap_or_else(|| bad("off"))
        });
        FixedPolicy { off: off.collect() }
    }
}

/// 名前の決まった項目だけを持つ対応表の読み取り。余りは失敗にする。
fn known<'a>(value: &'a Value, names: &[&str]) -> &'a Map<String, Value> {
    value
        .as_object()
        .filter(|fields| fields.keys().all(|key| names.contains(&key.as_str())))
        .unwrap_or_else(|| bad("項目の名前"))
}

fn component_in(value: &Value) -> Component {
    let fields = known(
        value,
        &[
            "key",
            "kind",
            "root",
            "relative",
            "path",
            "raw",
            "source",
            "plugin",
            "entry",
            "held_directories",
        ],
    );
    let need = |name: &str| fields.get(name).unwrap_or_else(|| bad(name));
    let optional = |name: &str| fields.get(name).map(value_in);
    Component {
        key: codes(need("key")),
        kind: codes(need("kind")),
        root: codes(need("root")),
        relative: codes(need("relative")),
        path: codes(need("path")),
        raw: bytes(need("raw")).into(),
        source: optional("source"),
        plugin: optional("plugin"),
        entry: optional("entry"),
        held_directories: fields
            .get("held_directories")
            .map_or_else(Vec::new, |held| list(held).iter().map(codes).collect())
            .into(),
        namespace_source: None,
    }
}

fn component_out(item: &Component) -> Value {
    let mut out = json!({
        "key": item.key,
        "kind": item.kind,
        "root": item.root,
        "relative": item.relative,
        "path": item.path,
        "raw": hex_out(&item.raw),
        "held_directories": item.held_directories.to_vec(),
    });
    if let Some(source) = item.namespace_source {
        out["namespace_source"] = json!(source);
    }
    for (name, value) in [
        ("source", &item.source),
        ("plugin", &item.plugin),
        ("entry", &item.entry),
    ] {
        // 旧版は `item.get(…)` で読むので、値が `None` の項目は、無い項目と同じ。
        if let Some(value) = value
            .as_ref()
            .filter(|value| !matches!(value, PyValue::None))
        {
            // 選んだ marketplace の項目は深いことがあり、入れ子のままでは渡せない。
            out[name] = match value {
                PyValue::List(_) | PyValue::Dict(_) if name == "entry" => typed_sha256(value),
                _ => value_out(value),
            };
        }
    }
    out
}

fn components_out(items: &[Component]) -> Value {
    items.iter().map(component_out).collect()
}

/// `components` の中の何番目か。
fn positions(components: &[Component], found: &[&Component]) -> Value {
    found
        .iter()
        .map(|item| {
            components
                .iter()
                .position(|known| std::ptr::eq(known, *item))
        })
        .collect::<Vec<_>>()
        .into()
}

fn namespace_in(value: &Value) -> Namespace {
    let fields = known(
        value,
        &[
            "definitions",
            "routes",
            "lookup_names",
            "invocation_names",
            "model_invocation_names",
            "public_names",
        ],
    );
    let need = |name: &str| fields.get(name).unwrap_or_else(|| bad(name));
    let names = |name: &str| list(need(name)).iter().map(codes).collect();
    Namespace {
        definitions: list(need("definitions"))
            .iter()
            .map(definition_in)
            .collect(),
        invocation_routes: list(need("routes"))
            .iter()
            .map(|route| {
                let [name, target, user, model] = list(route) else {
                    bad("routes")
                };
                let flag = |value: &Value| value.as_bool().unwrap_or_else(|| bad("routes"));
                let route = Route {
                    target: codes(target),
                    user: flag(user),
                    model: flag(model),
                };
                (codes(name), route)
            })
            .collect(),
        lookup_names: names("lookup_names"),
        invocation_names: names("invocation_names"),
        model_invocation_names: names("model_invocation_names"),
        public_names: names("public_names"),
    }
}

fn definition_in(value: &Value) -> Definition {
    let fields = known(
        value,
        &[
            "primary",
            "alias",
            "kind",
            "loader",
            "path",
            "public",
            "model",
            "plugin",
            "content_sha256",
        ],
    );
    let need = |name: &str| fields.get(name).unwrap_or_else(|| bad(name));
    let optional = |name: &str| Some(need(name)).filter(|value| !value.is_null()).map(codes);
    let flag = |name: &str| need(name).as_bool().unwrap_or_else(|| bad(name));
    Definition {
        primary: codes(need("primary")),
        alias: optional("alias"),
        kind: codes(need("kind")),
        loader: match to_string(&codes(need("loader"))).as_str() {
            "skill" => "skill",
            "command" => "command",
            _ => bad("loader"),
        },
        path: codes(need("path")),
        public: flag("public"),
        model: flag("model"),
        plugin: optional("plugin"),
        content_sha256: to_string(&codes(need("content_sha256"))),
    }
}

/// 旧版の辞書と照らす形。旧版の `loaded_commands` は、`definitions` から作れることを旧版の側で確かめる。
fn namespace_out(namespace: &Namespace) -> Value {
    json!({
        "definitions": namespace.definitions.iter().map(definition_out).collect::<Vec<_>>(),
        "routes": namespace
            .invocation_routes
            .iter()
            .map(|(name, route)| json!([name, route.target, route.user, route.model]))
            .collect::<Vec<_>>(),
        "lookup_names": namespace.lookup_names,
        "invocation_names": namespace.invocation_names,
        "model_invocation_names": namespace.model_invocation_names,
        "public_names": namespace.public_names,
    })
}

fn definition_out(item: &Definition) -> Value {
    json!({
        "primary": item.primary,
        "alias": item.alias,
        "kind": item.kind,
        "loader": item.loader,
        "path": item.path,
        "public": item.public,
        "model": item.model,
        "plugin": item.plugin,
        "content_sha256": item.content_sha256,
    })
}

/// 名前の目印の英字ごとに、代わりになる文字番号の列(大小文字の違いだけの文字は、0x20000 より前にしか無い)。
fn scan_marker() -> Value {
    let mut seen = BTreeSet::new();
    let words = [
        "hooks",
        "mcpservers",
        "permissionmode",
        "name",
        "userinvocable",
    ];
    words
        .into_iter()
        .flat_map(|word| {
            word.bytes()
                .enumerate()
                .map(move |(at, letter)| (word, at, letter))
        })
        .filter(|(_, _, letter)| seen.insert(*letter))
        .map(|(word, at, letter)| {
            let mut text: Vec<u32> = word.bytes().map(u32::from).collect();
            let found: Vec<u32> = (0..0x2_0000)
                .filter(|code| {
                    text[at] = *code;
                    component::has_marker(&text)
                })
                .collect();
            json!([letter, found])
        })
        .collect()
}

/// 文字番号ごとの、行の分け方・空白・鍵の前後の文字の読み方。空白と改行の仲間がある範囲だけを見る。
fn scan_fields() -> Value {
    (0..0x3100)
        .chain(0xfe00..0x1_0000)
        .map(|code| {
            let char = char::from_u32(code).expect("サロゲートの外");
            let shapes = ["z: a%hooks: x", "%name%:%a%", "skills:\n -%a%\n%- b"];
            let read = |shape: &str| {
                let raw = format!("---\n{}\n---\n", shape.replace('%', &char.to_string()));
                match component::component_fields(raw.as_bytes()) {
                    Ok(fields) => fields_out(&fields),
                    Err(refuse) => json!(to_string(refuse.message().as_codepoints())),
                }
            };
            shapes.map(read).to_vec()
        })
        .collect()
}

fn fields_out(fields: &component::Fields) -> Value {
    let value = |value: &Field| match value {
        Field::Text(text) => json!(text),
        Field::List(items) => json!({"list": items}),
    };
    fields
        .iter()
        .map(|(key, item)| ((*key).to_owned(), value(item)))
        .collect::<Map<_, _>>()
        .into()
}

fn sorted(found: impl IntoIterator<Item = Vec<u32>>) -> Value {
    let mut found: Vec<_> = found.into_iter().collect();
    found.sort();
    json!(found)
}

/// 全部の文字番号と、語末のシグマの組の `normalized_yaml_key` をつないだ文字番号の列の SHA-256。改行はシグマの前後の
/// 判定を切るので、組を改行でつないで、まとめて渡す。
fn scan_lower() -> Result<Value, Refuse> {
    const BLOCK: u32 = 4096;
    let mut all = Vec::new();
    for start in (0..0x11_0000).step_by(BLOCK as usize) {
        let mut text = Vec::new();
        for code in start..start + BLOCK {
            text.extend([code, 0x0a, 0x41, code, 0x3a3, 0x0a]);
            text.extend([0x41, 0x3a3, code, 0x0a, code, 0x3a3, 0x5f, 0x41, 0x0a]);
        }
        for code in manifest::normalized_yaml_key(&text, 3)? {
            all.extend_from_slice(&code.to_le_bytes());
        }
    }
    Ok(json!(sha256_hex(&all)))
}

fn reason(text: &'static str) -> Result<Value, Refuse> {
    Err(PyException::stop(text).into())
}

fn run_op(args: &Args<'_>) -> Result<Value, Refuse> {
    let env = crate::host_env();
    let cx = Cx {
        inject: &Plain,
        env: &env,
    };
    let host = HeldProcessHost;
    let state = || (args.value("state"), args.value("expected"), args.depth());
    let done = |()| Value::Null;
    let item = |components: &[Component]| {
        let index = args.number("item");
        components.get(index).unwrap_or_else(|| bad("item")).clone()
    };
    Ok(match args.op {
        // 控えの読みと reader の接続
        "load_state" => {
            let (state, expected, depth) = state();
            let value = held::load_state(&cx, &state, &expected, depth)?;
            typed_sha256(&PyValue::Dict(value))
        }
        "verified_host_settings" => {
            let (state, expected, depth) = state();
            let value = held::verified_host_settings(&cx, &host, &state, &expected, depth)?;
            value_out(&PyValue::Dict(value))
        }
        "verified_components" => {
            let (state, expected, depth) = state();
            components_out(&held::verified_components(
                &cx, &host, &state, &expected, depth,
            )?)
        }
        "verified_component_digest" => {
            let (state, expected, depth) = state();
            let digest = held::verified_component_digest(&cx, &host, &state, &expected, depth)?;
            json!(digest.as_codepoints())
        }
        "checked_components" => {
            let entries = args.value("entries");
            let entries = entries.as_dict().unwrap_or_else(|| bad("entries"));
            components_out(&held::checked_components(&args.value("result"), entries)?)
        }
        "host_settings_reason" => return reason(held::host_settings_reason(&args.text("detail"))),
        "components_reason" => return reason(held::components_reason(&args.text("detail"))),
        "component_digest_reason" => {
            return reason(held::component_digest_reason(&args.text("detail")));
        }
        // マニフェスト
        "constants" => json!({
            "hooks_json": hex_out(manifest::WORKFLOW_HOOKS_JSON.as_bytes()),
            "names": [
                manifest::MANIFEST_SUFFIX,
                manifest::WORKFLOW_PLUGIN_NAME,
                manifest::WORKFLOW_HOOKS_DIR,
                manifest::WORKFLOW_HOOKS_RELATIVE,
            ],
            "reserved": policy::NATIVE_RESERVED,
            "limits": [held::MAX_STATE, crate::host_check::fs::MAX_TEXT],
        }),
        "strict_json" => {
            let name = to_string(&args.text("label"));
            let label = Label::ALL
                .into_iter()
                .find(|label| label.name == name)
                .unwrap_or_else(|| bad("label"));
            typed_sha256(&manifest::strict_json(
                &args.raw("raw"),
                label,
                args.depth(),
            )?)
        }
        "normalized_yaml_key" => json!(manifest::normalized_yaml_key(
            &args.text("value"),
            args.depth()
        )?),
        "scan_lower" => scan_lower()?,
        "manifest_paths_ok" => json!(manifest::manifest_paths_ok(
            &args.value("value"),
            args.depth()
        )?),
        "held_reference" => {
            let components = args.components();
            let found = manifest::held_reference(
                &components,
                &args.text("root"),
                &args.value("source"),
                args.flag("directory"),
                args.depth(),
            )?;
            positions(&components, &found)
        }
        "manifest_reference" => {
            let components = args.components();
            let found = manifest::manifest_reference(
                &item(&components),
                &components,
                &args.value("reference"),
                args.depth(),
            )?;
            positions(&components, &found)
        }
        "manifest_security" => {
            let components = args.components();
            manifest::manifest_security(&item(&components), &components, args.depth()).map(done)?
        }
        "strict_plugin_mcp" => {
            manifest::strict_plugin_mcp(&args.components(), args.depth()).map(done)?
        }
        "marketplace_security" => {
            let entry = args.value("entry");
            manifest::marketplace_security(&args.raw("raw"), Some(&entry), args.depth())
                .map(done)?
        }
        "workflow_hook_exemptions" => {
            let found = manifest::workflow_hook_exemptions(&args.components(), args.depth())?;
            sorted(found)
        }
        // 部品の欄と、安全の検査
        "scan_marker" => scan_marker(),
        "scan_fields" => scan_fields(),
        "component_fields" => fields_out(&component::component_fields(&args.raw("raw"))?),
        "component_frontmatter" => {
            let found = component::component_frontmatter(&args.raw("raw"))?;
            json!([
                found.name,
                found.user_invocable,
                found.disable_model_invocation
            ])
        }
        "component_frontmatter_security" => {
            component::component_frontmatter_security(&args.raw("raw"), args.flag("agent"))
                .map(done)?
        }
        "component_security" => component::component_security(
            &args.raw("raw"),
            &args.text("label"),
            args.flag("agent"),
            args.depth(),
        )
        .map(done)?,
        "manifest_grants" => json!(component::manifest_grants(&args.raw("raw"), args.depth())?),
        "component_manifests" => components_out(&component::component_manifests(
            &args.components(),
            args.depth(),
        )?),
        "plugin_agents" => {
            components_out(&component::plugin_agents(&args.components(), args.depth())?)
        }
        "agent_preloads" => {
            component::agent_preloads(&args.components(), &args.namespace(), args.depth())
                .map(done)?
        }
        "plugin_agent_only_paths" => sorted(component::plugin_agent_only_paths(
            &args.components(),
            args.depth(),
        )?),
        "checked_component_security" => {
            component::checked_component_security(&args.components(), args.depth()).map(done)?
        }
        // 名前空間
        "component_namespace" => namespace_out(&namespace::component_namespace(
            &args.components(),
            args.depth(),
        )?),
        "plugin_command_names" => sorted(namespace::plugin_command_names(
            &args.components(),
            args.depth(),
        )?),
        // コマンドの本体(`judge_components` の `depth` は、`grants` のフレームの深さ)
        "judge_components" => json!(grants::judge_components(
            &cx,
            args.value("held").as_dict().unwrap_or_else(|| bad("held")),
            args.components(),
            &args.texts("allow"),
            args.flag("classifier"),
            args.depth(),
        )?),
        "grants" => {
            let (state, expected, depth) = state();
            let args = GrantsArgs {
                state: &state,
                expected: &expected,
                user_settings: &args.value("user_settings"),
                allowed_tools: &args.texts("allowed_tools"),
                classifier: args.flag("classifier"),
            };
            json!(grants::grants(&cx, &host, &args, depth)?)
        }
        "component_policy" => {
            let (state, expected, depth) = state();
            let tools = args.texts("allowed_tools");
            let found = grants::component_policy(&cx, &host, &state, &expected, &tools, depth)?;
            json!({
                "component": found.component_sha256.as_codepoints(),
                "policy": found.policy_sha256,
                "fixed": value_out(&found.fixed.to_value()),
                "namespace": namespace_out(&found.namespace),
            })
        }
        // 方針
        "fixed_host_policy" => value_out(&policy::fixed_host_policy(&args.namespace()).to_value()),
        "policy_digest" => json!(policy::policy_digest(
            &args.value("component"),
            &args.namespace(),
            &args.fixed(),
            &args.value("direct_allow"),
            args.depth(),
        )?),
        "assert_fixed_policy" => {
            policy::assert_fixed_policy(&args.value("settings"), &args.fixed()).map(done)?
        }
        "apply_user_skill_off" => namespace_out(&policy::apply_user_skill_off(
            &args.namespace(),
            &args.value("settings"),
        )?),
        "component_policy_output" => {
            let component = args.value("component");
            let output = policy::component_policy_output(&ComponentPolicy {
                component_sha256: component
                    .as_str()
                    .unwrap_or_else(|| bad("component"))
                    .clone(),
                policy_sha256: to_string(&args.text("policy")),
                namespace: args.namespace(),
                fixed: args.fixed(),
            });
            let line = dumps(&PyValue::Dict(output), DumpOptions::SORT_KEY, ctx(2))?;
            json!(to_string(&line))
        }
        // 起動時の出力の縮約
        "sanitize_init" => value_out(&PyValue::Dict(sanitize::sanitize_init(
            &args.raw("raw"),
            &args.texts("public"),
            args.depth(),
        )?)),
        "sanitize_supervisor" => value_out(&PyValue::Dict(sanitize::sanitize_supervisor(
            &args.raw("raw"),
            &args.texts("public"),
            args.depth(),
        )?)),
        other => fail(&format!("部品の名前を知らない: {other}")),
    })
}

fn reply(id: &Value, outcome: Result<Value, Refuse>) -> Value {
    match outcome {
        Ok(value) => json!({"id": id, "ok": value}),
        Err(refuse) => {
            json!({"id": id, "error": [refuse.type_name(), refuse.message().as_codepoints()]})
        }
    }
}

fn run_line(line: &str) -> Value {
    let row: Value = serde_json::from_str(line).unwrap_or_else(|_| bad("行が JSON でない"));
    let fields = known(&row, &["id", "op", "args"]);
    let (Some(id), Some(Value::String(op)), Some(Value::Object(inner))) =
        (fields.get("id"), fields.get("op"), fields.get("args"))
    else {
        bad("行の項目")
    };
    let args = Args {
        op,
        fields: inner,
        used: Cell::new(0),
    };
    let outcome = run_op(&args);
    if args.used.get() != inner.len() {
        fail(&format!("{op} の引数が余る"));
    }
    reply(id, outcome)
}

/// 部品の検査の入口。
pub fn run() -> std::process::ExitCode {
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    let mut write = |value: Value| {
        if writeln!(out, "{value}").is_err() {
            fail("標準出力へ書けない");
        }
    };
    let argv: Vec<_> = std::env::args_os().skip(1).collect();
    match argv.as_slice() {
        [] => {
            for line in std::io::stdin().lock().lines() {
                let line = line.unwrap_or_else(|_| fail("標準入力を読めない"));
                write(run_line(&line));
            }
        }
        [mode] if mode == "stdin" => {
            let outcome = sanitize::read_bounded_stdin()
                .map(|raw| json!([raw.len(), sha256_hex(&raw)]))
                .map_err(Refuse::from);
            write(reply(&json!("stdin"), outcome));
        }
        _ => fail("部品の検査の回の引数は、無しか stdin だけ"),
    }
    if out.flush().is_err() {
        fail("標準出力へ書けない");
    }
    std::process::ExitCode::SUCCESS
}
