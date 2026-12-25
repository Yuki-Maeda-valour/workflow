//! 部品の frontmatter の欄の読み取りと、部品 1 つずつの安全の検査(`host-check.py`:1209-1348・:1633-1716・:1761-1777・
//! :1968-1980・:2021-2088)。
//!
//! - どれも、値を展開・実行せず、形を確かめられない物を拒む。
//! - 行の分け方・空白・大小文字の畳み方は Python 3.10 に合わせる(LF だけで行を分けると、U+001C などの後ろの鍵を
//!   見落とす)。
//! - `depth` は、呼ぶ側のフレームの深さ(`manifest` の説明と同じ)。深さの引数が無い関数は、深い所からは呼ばれず、中でも
//!   深くならない。
use super::frontmatter::{
    flow_items, frontmatter_grants, frontmatter_region, host_region_lines, host_region_loose,
    normalize_region, scalar, split_both,
};
use super::held::Component;
use super::manifest::{
    Label, MANIFEST_RELATIVE, MANIFEST_SUFFIX, held_reference, is_empty_hooks_file, lower,
    manifest_paths_ok, manifest_prefix, manifest_security, marketplace_security,
    normalized_yaml_key, squeezed_key, strict_json, strict_plugin_mcp, without_slashes,
    workflow_hook_exemptions,
};
use super::policy::Namespace;
use super::py::{ctx, encode_strict, is_name, splitlines};
use super::refuse::Refuse;
use super::rules::{name_part, name_start};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{Call, DumpOptions, dumps, enter_call};
use crate::commands::environment_guard::pyops::{
    as_text, concat, ends_with, get_attr_dict, lit, starts_with, text_of,
};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{is_space, strip, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_core::loop_state::CodepointString;
use std::collections::{BTreeMap, BTreeSet, HashSet};

/// 文字番号の列。
type Cps = Vec<u32>;

/// 旧版の `component_fields` が受ける範囲の文字数の上限。
const MAX_REGION: usize = 65536;
/// 中身のある入れ子の値の代わりに置く語(どの欄でも許す値に当たらない)。
const NONEMPTY_BLOCK: &str = "__nonempty_block__";
/// 旧版の `component_fields` の `sensitive`(`-` と `_` を除いて小文字にした鍵)。
const SENSITIVE: [&str; 8] = [
    "hooks",
    "modules",
    "mcpservers",
    "permissionmode",
    "skills",
    "name",
    "userinvocable",
    "disablemodelinvocation",
];
/// 旧版の `component_fields` の `marker`。語の間には、LF のほかの 1 文字が入ってよい。
const MARKERS: [&[&str]; 8] = [
    &["hooks"],
    &["modules"],
    &["mcp", "servers"],
    &["permission", "mode"],
    &["skills"],
    &["name"],
    &["user", "invocable"],
    &["disable", "model", "invocation"],
];

fn unclear<T>(message: &str) -> Result<T, Refuse> {
    Err(Refuse::unclear(message))
}

fn lstrip(text: &[u32]) -> &[u32] {
    let start = text.iter().position(|&c| !is_space(c));
    &text[start.unwrap_or(text.len())..]
}

/// `text in names`。
fn listed(text: &[u32], names: &[&str]) -> bool {
    names.iter().any(|name| lit(name) == text)
}

// ---------------------------------------------------------------- frontmatter の欄

/// `(?i)` の正規表現の英小文字 `letter` に `c` が当たるか(Python 3.10 の畳み方。`i` は U+0130 と U+0131、`k` は U+212A、
/// `s` は U+017F にも当たる)。
fn same_letter(letter: u32, c: u32) -> bool {
    c == letter
        || c + 0x20 == letter
        || matches!(
            (letter, c),
            (0x69, 0x130 | 0x131) | (0x6b, 0x212a) | (0x73, 0x17f)
        )
}

/// `text` の先頭から、`words` が間に高々 1 文字を挟んで並ぶか。
fn marker_at(text: &[u32], words: &[&str]) -> bool {
    let [word, later @ ..] = words else {
        return true;
    };
    if text.len() < word.len()
        || !word
            .bytes()
            .zip(text)
            .all(|(letter, &c)| same_letter(letter.into(), c))
    {
        return false;
    }
    let rest = &text[word.len()..];
    marker_at(rest, later)
        || rest.first().is_some_and(|&c| c != 0x0a) && marker_at(&rest[1..], later)
}

/// `marker.search(text) is not None`。
pub fn has_marker(text: &[u32]) -> bool {
    (0..text.len()).any(|at| MARKERS.iter().any(|words| marker_at(&text[at..], words)))
}

/// 欄の値。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Field {
    Text(Cps),
    /// `skills` の `-` の列。
    List(Vec<Cps>),
}

impl Field {
    /// `value in (names…)`(列は、どの語とも等しくない)。
    fn is_one_of(&self, names: &[&str]) -> bool {
        matches!(self, Self::Text(value) if listed(value, names))
    }

    /// `scalar(value)`。列になるのは `skills` だけで、`skills` には使わない。
    fn scalar(&self) -> Result<Cps, Refuse> {
        match self {
            Self::Text(value) => Ok(scalar(value)?),
            Self::List(_) => unreachable!("列になるのは skills だけ"),
        }
    }
}

/// 鍵([`SENSITIVE`])と値。
pub type Fields = BTreeMap<&'static str, Field>;

/// `^-(?:[ \t]|$)`(行の中なので、`$` は行の終わりだけ)。
fn is_sequence(line: &[u32]) -> bool {
    matches!(line, [0x2d] | [0x2d, 0x20 | 0x09, ..])
}

/// 旧版の `component_fields(raw)`: 特権と名前の欄だけを、限定した YAML として読む。
pub fn component_fields(raw: &[u8]) -> Result<Fields, Refuse> {
    let Ok(decoded) = std::str::from_utf8(raw) else {
        return unclear("component が UTF-8 でない");
    };
    let core = lit(decoded.trim_start_matches([' ', '\t', '\r', '\n', '\u{feff}', '\u{200b}']));
    if !starts_with(&core, "---") {
        return Ok(Fields::new());
    }
    let region = frontmatter_region(&core);
    let suspicious = |text: &[u32]| has_marker(text) || text.contains(&0x5c);
    let regions: Vec<&[u32]> = [
        region.as_deref(),
        host_region_loose(&core),
        host_region_lines(&core),
    ]
    .into_iter()
    .flatten()
    .collect();
    let readings: HashSet<Cps> = regions
        .iter()
        .map(|region| normalize_region(region))
        .collect();
    let region = match &region {
        Some(region) if readings.len() == 1 => region,
        _ => {
            if regions.iter().any(|region| suspicious(region)) || has_marker(&core) {
                return unclear("component frontmatter の範囲を確定できない");
            }
            return Ok(Fields::new());
        }
    };
    if region.len() > MAX_REGION {
        return unclear("component frontmatter が上限を超えた");
    }
    let ambiguous = |(index, &c): (usize, &u32)| match c {
        0x0d => region.get(index + 1) != Some(&0x0a),
        _ => matches!(c, 0x85 | 0x2028 | 0x2029 | 0x0b | 0x0c),
    };
    if region.iter().enumerate().any(ambiguous) {
        return unclear("component frontmatter の改行が曖昧");
    }
    read_lines(region)
}

fn read_lines(region: &[u32]) -> Result<Fields, Refuse> {
    let mut fields = Fields::new();
    let (mut block, mut current): (bool, Option<&'static str>) = (false, None);
    for line in splitlines(region) {
        let content = lstrip(line);
        if content.is_empty() || content[0] == 0x23 {
            continue;
        }
        let sequence = is_sequence(content);
        // YAML は、対応表の値の列を、鍵と同じ字下げでも書ける。次の鍵と読むと、値を空に戻してしまう。
        if matches!(line[0], 0x20 | 0x09) || (current.is_some() && sequence) {
            if block {
                continue;
            }
            match current {
                Some("skills") if sequence => {
                    let held = fields.get_mut("skills").expect("今の鍵は入っている");
                    if *held == Field::Text(Vec::new()) {
                        *held = Field::List(Vec::new());
                    }
                    let Field::List(items) = held else {
                        return unclear("agent skills の列が曖昧");
                    };
                    items.push(strip(&content[1..]).to_vec());
                }
                Some(key) => {
                    fields.insert(key, Field::Text(lit(NONEMPTY_BLOCK)));
                }
                None if has_marker(line) || line.contains(&0x5c) || starts_with(content, "<<") => {
                    return unclear("component frontmatter の階層を確定できない");
                }
                None => {}
            }
            continue;
        }
        (block, current) = (false, None);
        let Some(colon) = line.iter().position(|&c| c == 0x3a) else {
            if has_marker(line) || line.contains(&0x5c) {
                return unclear("component frontmatter の鍵を確定できない");
            }
            continue;
        };
        let (key, value) = (strip(&line[..colon]), strip(&line[colon + 1..]));
        if !key.first().is_some_and(|&c| name_start(c)) || !key.iter().all(|&c| name_part(c)) {
            if has_marker(key)
                || key.contains(&0x5c)
                || ["<<", "{", "[", "?"]
                    .iter()
                    .any(|mark| starts_with(key, mark))
            {
                return unclear("component frontmatter の鍵を確定できない");
            }
            continue;
        }
        let normalized = squeezed_key(key);
        if let Some(key) = SENSITIVE.into_iter().find(|name| lit(name) == normalized) {
            // ` #` から後ろは注釈。
            let comment = value.windows(2).position(|pair| pair == [0x20, 0x23]);
            let value = strip(&value[..comment.unwrap_or(value.len())]);
            if fields.insert(key, Field::Text(value.to_vec())).is_some() {
                return unclear("component frontmatter の鍵が重複している");
            }
            current = Some(key);
        } else if matches!(value.first(), Some(0x7c | 0x3e)) {
            block = true;
        }
    }
    Ok(fields)
}

/// 旧版の `component_frontmatter` の戻り。無い欄は `None`。
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Frontmatter {
    pub name: Option<Cps>,
    pub user_invocable: Option<bool>,
    pub disable_model_invocation: Option<bool>,
}

/// 旧版の `component_frontmatter(raw, label)`(`label` は使われない)。
pub fn component_frontmatter(raw: &[u8]) -> Result<Frontmatter, Refuse> {
    let fields = component_fields(raw)?;
    let name = fields.get("name").map(Field::scalar).transpose()?;
    if name.as_deref().is_some_and(|name| !is_name(name)) {
        return unclear("component の name の形が違う");
    }
    let flag = |key: &str| match fields.get(key) {
        None => Ok(None),
        Some(value) if value.is_one_of(&["true"]) => Ok(Some(true)),
        Some(value) if value.is_one_of(&["false"]) => Ok(Some(false)),
        Some(_) => unclear("component の可視性が真偽値でない"),
    };
    Ok(Frontmatter {
        name,
        user_invocable: flag("userinvocable")?,
        disable_model_invocation: flag("disablemodelinvocation")?,
    })
}

/// 旧版の `component_frontmatter_security(raw, label, allow_plugin_agent_mcp)`(`label` は使われない)。
pub fn component_frontmatter_security(raw: &[u8], plugin_agent: bool) -> Result<(), Refuse> {
    let fields = component_fields(raw)?;
    for key in ["hooks", "modules", "mcpservers", "permissionmode"] {
        let Some(value) = fields.get(key) else {
            continue;
        };
        let allowed = (plugin_agent && key != "modules")
            || if key == "permissionmode" {
                listed(
                    &value.scalar()?,
                    &["default", "manual", "acceptEdits", "plan", "dontAsk"],
                )
            } else {
                value.is_one_of(&["", "{}", "[]", "null", "~"])
            };
        if !allowed {
            return unclear(&format!(
                "component の {key} が許可された空値または mode でない"
            ));
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- 部品の一覧

/// `relative` が、大小文字を区別せずに `.md` で終わるか(ほかに小文字が `.`・`m`・`d` になる文字は無い)。
pub fn is_markdown(relative: &[u32]) -> bool {
    matches!(relative, [.., 0x2e, 0x4d | 0x6d, 0x44 | 0x64])
}

/// `relative.lower().endswith('/skill.md')`(U+212A も `k` になる)。
pub fn is_skill_file(relative: &[u32]) -> bool {
    ends_with(&lower(relative), "/skill.md")
}

/// 直下の 1 つのフォルダの中の `SKILL.md` か(`len(rel.split('/')) == 2` と [`is_skill_file`])。
pub fn is_folder_skill(relative: &[u32]) -> bool {
    relative.iter().filter(|&&c| c == 0x2f).count() == 1 && is_skill_file(relative)
}

/// 文字列なら 1 つの列、列ならその中身。ほかは `None`。
pub fn references(value: &PyValue) -> Option<&[PyValue]> {
    match value {
        PyValue::Str(_) => Some(std::slice::from_ref(value)),
        PyValue::List(items) => Some(items),
        _ => None,
    }
}

/// `data.get(name)`(`null` は、無いのと同じ)。
pub fn declared<'a>(data: &'a PyDict, name: &str) -> Option<&'a PyValue> {
    data.get_str(name)
        .filter(|value| !matches!(value, PyValue::None))
}

/// 旧版の `component_manifests(components)`: skill のフォルダの中の plugin と、選んだ marketplace の項目を、それぞれの
/// plugin の root の部品として後ろに足す(控えた中身を分類し直すだけで、新しく読まない)。
pub fn component_manifests(
    components: &[Component],
    depth: usize,
) -> Result<Vec<Component>, Refuse> {
    let frame = depth + 1;
    let mut result = components.to_vec();
    for manifest in components {
        if !(listed(&manifest.kind, &["personal-skill", "enterprise-skill"])
            && ends_with(&manifest.relative, MANIFEST_SUFFIX))
        {
            continue;
        }
        let prefix = manifest_prefix(&manifest.relative);
        let folder = without_slashes(prefix);
        if folder.contains(&0x2f) {
            return unclear("skill-folder plugin の位置を確定できない");
        }
        let data = strict_json(&manifest.raw, Label::SKILL_FOLDER_PLUGIN, frame)?;
        let name = data
            .as_dict()
            .and_then(|data| data.get_str("name"))
            .filter(|name| as_text(name).is_some_and(is_name));
        let Some(name) = name else {
            return unclear("skill-folder plugin の名前を確定できない");
        };
        let owner = lower(folder);
        if is_reserved(&owner) || owner == lit("synced") {
            continue;
        }
        let root = concat(&[&manifest.root, &[0x2f], folder]);
        for part in components {
            if part.root != manifest.root {
                continue;
            }
            let Some(relative) = part.relative.strip_prefix(prefix) else {
                continue;
            };
            result.push(Component {
                key: concat(&[&lit("component:plugin:"), &root, &[0x2f], relative]),
                kind: lit("plugin"),
                root: root.clone(),
                relative: relative.to_vec(),
                plugin: Some(name.clone()),
                source: Some(text_of("skill-folder-plugin")),
                held_directories: part
                    .held_directories
                    .iter()
                    .filter_map(|held| held.strip_prefix(prefix).map(<[u32]>::to_vec))
                    .collect(),
                ..part.clone()
            });
        }
    }
    for item in components {
        if item.kind == lit("marketplace-manifest") {
            marketplace_security(&item.raw, item.entry.as_ref(), frame)?;
            selected_entries(item, components, frame, &mut result)?;
        }
    }
    Ok(result)
}

/// `name.lower() == 'anthropic-skills' or name.lower().startswith('anthropic-skills:')`(`name` は小文字にした後)。
pub fn is_reserved(name: &[u32]) -> bool {
    name == lit("anthropic-skills") || starts_with(name, "anthropic-skills:")
}

/// 選んだ marketplace の項目を、対応する plugin の root のマニフェストとして足す。`item` は `marketplace_security` を
/// 通った後の部品。
fn selected_entries(
    item: &Component,
    components: &[Component],
    frame: usize,
    result: &mut Vec<Component>,
) -> Result<(), Refuse> {
    let selected = item.entry.as_ref().and_then(PyValue::as_list);
    for selected in selected.expect("`marketplace_security` が確かめた") {
        let field = |name: &str| {
            let selected = selected.as_dict().and_then(|item| item.get_str(name));
            selected.expect("`marketplace_security` が確かめた")
        };
        let (plugin, entry) = (field("plugin"), field("entry"));
        let roots: BTreeSet<&[u32]> = components
            .iter()
            .filter(|part| {
                part.kind == lit("plugin")
                    && part.plugin.as_ref().is_some_and(|held| held.py_eq(plugin))
            })
            .map(|part| part.root.as_slice())
            .collect();
        let source = item.source.as_ref().and_then(as_text);
        let (false, Some(source)) = (roots.is_empty(), source) else {
            return unclear("選択 marketplace entry の plugin root が無い");
        };
        // `str(Path(item['source']) / entry['source'])`
        let below = entry.as_dict().and_then(|entry| entry.get_str("source"));
        let below = below.ok_or_else(|| PyException::new("KeyError", "'source'"))?;
        let below = as_text(below).ok_or_else(|| {
            PyException::type_error(&format!(
                "unsupported operand type(s) for /: 'PosixPath' and '{}'",
                below.type_name()
            ))
        })?;
        if !roots.contains(PyPath::new(source).join(below).to_cps().as_slice()) {
            return unclear("選択 marketplace entry の source が保持されていない");
        }
        // 旧版は、ここで `strict` の形をもう 1 度確かめる。`marketplace_security` が先に止めるので、省く。
        let raw = dumps(entry, DumpOptions::RECEIPT, ctx(frame))?;
        let raw: std::rc::Rc<[u8]> = to_string(&raw).into_bytes().into();
        for root in roots {
            let marketplace = components
                .iter()
                .any(|part| part.root == root && part.source_is("marketplace-source"));
            let name = as_text(plugin).expect("`marketplace_security` が確かめた");
            result.push(Component {
                key: concat(&[&item.key, &[0x3a], name, &[0x3a], root]),
                kind: lit("plugin"),
                root: root.to_vec(),
                relative: lit(MANIFEST_RELATIVE),
                path: item.path.clone(),
                raw: raw.clone(),
                source: Some(text_of("selected-entry")),
                plugin: Some(plugin.clone()),
                entry: None,
                held_directories: [].into(),
                namespace_source: Some(if marketplace {
                    "marketplace-source"
                } else {
                    "active"
                }),
            });
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- agent

/// plugin の root の `plugin.json` か。
pub fn is_plugin_manifest(item: &Component) -> bool {
    item.kind == lit("plugin") && item.relative == lit(MANIFEST_RELATIVE)
}

/// 旧版の `plugin_agents(components)`: 利用者と plugin の agent の本文(重なりは除かない)。
pub fn plugin_agents(components: &[Component], depth: usize) -> Result<Vec<Component>, Refuse> {
    let frame = depth + 1;
    let components = component_manifests(components, frame)?;
    let mut agents: Vec<&Component> = components
        .iter()
        .filter(|item| {
            ends_with(&item.kind, "-agent")
                || (item.kind == lit("plugin")
                    && starts_with(&item.relative, "agents/")
                    && is_markdown(&item.relative))
        })
        .collect();
    for item in components.iter().filter(|item| is_plugin_manifest(item)) {
        let data = strict_json(&item.raw, Label::PLUGIN_JSON, frame)?;
        let Some(value) = declared(get_attr_dict(&data)?, "agents") else {
            continue;
        };
        let Some(references) = references(value) else {
            return unclear("plugin agents の参照の形が違う");
        };
        for reference in references {
            let held = held_reference(&components, &item.root, reference, true, frame)?;
            agents.extend(held.into_iter().filter(|part| is_markdown(&part.relative)));
        }
    }
    Ok(agents.into_iter().cloned().collect())
}

/// 旧版の `agent_preloads(components, namespace)`: agent が先に読む skill の名前が、どれも検査済みか。
pub fn agent_preloads(
    components: &[Component],
    namespace: &Namespace,
    depth: usize,
) -> Result<(), Refuse> {
    for item in plugin_agents(components, depth + 1)? {
        let names = match component_fields(&item.raw)?.remove("skills") {
            None => continue,
            Some(Field::List(names)) => names,
            Some(value) if value.is_one_of(&["", "[]", "null", "~"]) => continue,
            Some(Field::Text(value)) if value[0] == 0x5b && value.last() == Some(&0x5d) => {
                flow_items(&value)?
            }
            Some(Field::Text(_)) => return unclear("agent preload skills の形を確定できない"),
        };
        // `[` の列の要素は、`flow_items` の中と合わせて 2 回 `scalar` に通る(旧版と同じ)。
        let names: Vec<Cps> = names
            .iter()
            .map(|name| scalar(name))
            .collect::<Result<_, _>>()?;
        if !names
            .iter()
            .all(|name| is_name(name) && namespace.lookup_names.contains(name))
        {
            return unclear("agent preload skill が検査済みでない");
        }
    }
    Ok(())
}

/// 旧版の `plugin_agent_only_paths(components)`: plugin の agent としてだけ読まれるファイルのパス。
///
/// ホストが hooks などを無視するのは、plugin の agent だけ。同じファイルが command か skill としても読まれるなら含めない。
pub fn plugin_agent_only_paths(
    components: &[Component],
    depth: usize,
) -> Result<HashSet<Cps>, Refuse> {
    let frame = depth + 1;
    let expanded = component_manifests(components, frame)?;
    let mut agents: HashSet<Cps> = plugin_agents(components, frame)?
        .into_iter()
        .filter(|item| item.kind == lit("plugin"))
        .map(|item| item.path)
        .collect();
    if agents.is_empty() {
        return Ok(agents);
    }
    for item in &expanded {
        let (relative, kind) = (&item.relative, &item.kind);
        if is_markdown(relative)
            && (ends_with(kind, "-command")
                || (ends_with(kind, "-skill") && is_folder_skill(relative))
                || (*kind == lit("plugin")
                    && (*relative == lit("SKILL.md")
                        || starts_with(relative, "commands/")
                        || (starts_with(relative, "skills/") && is_skill_file(relative)))))
        {
            agents.remove(&item.path);
        }
    }
    for manifest in expanded.iter().filter(|item| is_plugin_manifest(item)) {
        let data = strict_json(&manifest.raw, Label::PLUGIN_JSON, frame)?;
        let data = get_attr_dict(&data)?;
        for role in ["commands", "skills"] {
            let Some(value) = declared(data, role) else {
                continue;
            };
            if let (PyValue::Dict(commands), "commands") = (value, role) {
                for entry in commands.values() {
                    let Some(entry) = entry.as_dict() else {
                        return unclear("plugin commands map の形が違う");
                    };
                    if let Some(source) = declared(entry, "source") {
                        for part in held_reference(&expanded, &manifest.root, source, false, frame)?
                        {
                            agents.remove(&part.path);
                        }
                    }
                }
                continue;
            }
            let Some(references) = references(value) else {
                return unclear("plugin component の参照の形が違う");
            };
            for reference in references {
                for part in held_reference(&expanded, &manifest.root, reference, true, frame)? {
                    let relative = lower(&part.relative);
                    if if role == "commands" {
                        ends_with(&relative, ".md")
                    } else {
                        relative == lit("skill.md") || ends_with(&relative, "/skill.md")
                    } {
                        agents.remove(&part.path);
                    }
                }
            }
        }
    }
    Ok(agents)
}

// ---------------------------------------------------------------- 安全の検査

/// `(?:^|/)(?:mods|modules)/[^/]+\.(?:[cm]?[jt]s|tsx?)\Z`。
fn is_mod_module(relative: &[u32]) -> bool {
    let mut names = relative.rsplit(|&c| c == 0x2f);
    let (Some(file), Some(folder)) = (names.next(), names.next()) else {
        return false;
    };
    let Some(dot) = file.iter().rposition(|&c| c == 0x2e) else {
        return false;
    };
    dot > 0
        && listed(folder, &["mods", "modules"])
        && listed(
            &file[dot + 1..],
            &["js", "ts", "cjs", "cts", "mjs", "mts", "tsx"],
        )
}

/// 旧版の `checked_component_security(components)`: 全部の部品の、実行の入口の検査。
pub fn checked_component_security(components: &[Component], depth: usize) -> Result<(), Refuse> {
    let frame = depth + 1;
    let expanded = component_manifests(components, frame)?;
    let agent_paths = plugin_agent_only_paths(components, frame)?;
    let exempt = workflow_hook_exemptions(&expanded, frame)?;
    for item in &expanded {
        if item.kind == lit("marketplace-manifest") {
            continue;
        }
        let relative = &item.relative;
        if *relative == lit(MANIFEST_RELATIVE) || ends_with(relative, MANIFEST_SUFFIX) {
            manifest_security(item, &expanded, frame)?;
            manifest_grants(&item.raw, frame)?;
        } else if (is_markdown(relative)
            || ends_with(relative, "/hooks.json")
            || *relative == lit("hooks.json")
            || is_mod_module(relative))
            && !exempt.contains(&item.key)
        {
            component_security(&item.raw, relative, agent_paths.contains(&item.path), frame)?;
        }
    }
    strict_plugin_mcp(&expanded, frame)
}

/// 旧版の `component_security(raw, label, allow_plugin_agent_mcp)`。`label` が `plugin.json` で終わる枝は、3 コマンドからは
/// 通らない。
pub fn component_security(
    raw: &[u8],
    label: &[u32],
    plugin_agent: bool,
    depth: usize,
) -> Result<(), Refuse> {
    let frame = depth + 1;
    component_frontmatter_security(raw, plugin_agent)?;
    let slashed = with_slashes(label);
    if (ends_with(&slashed, "/hooks.json") || slashed == lit("hooks.json"))
        && !is_empty_hooks_file(&strict_json(raw, Label::HOOKS_JSON, frame)?)
    {
        return unclear("hooks.json が空でない");
    }
    if is_mod_module(&slashed) {
        return unclear("component の mod module を実行しない");
    }
    if ends_with(label, "plugin.json") {
        let value = strict_json(raw, Label::PLUGIN_JSON, frame)?;
        if value.as_dict().is_none() {
            return unclear("plugin.json が対応表でない");
        }
        manifest_entries(&value, &lit("plugin.json"), frame)?;
    }
    Ok(())
}

/// `value.replace('\\', '/')`。
pub fn with_slashes(path: &[u32]) -> Cps {
    let slash = |&c: &u32| if c == 0x5c { 0x2f } else { c };
    path.iter().map(slash).collect()
}

/// `component_security` の中の `entries(item, trail)`。`trail` は、理由の文に出す、見ている値の位置。
fn manifest_entries(item: &PyValue, trail: &[u32], depth: usize) -> Result<(), Refuse> {
    let frame = depth + 1;
    enter_call(frame, Call::Frame)?;
    enter_call(frame + 1, Call::Native)?;
    let refuse = |here: Cps, reason: &str| {
        let message = CodepointString::try_from_codepoints([here, lit(reason)].concat());
        Err(Refuse::Unclear(message.expect("文字番号の範囲の中")))
    };
    match item {
        PyValue::Dict(dict) => {
            for (key, child) in dict.iter() {
                let key = as_text(key).expect("JSON の名前は文字列");
                let here = concat(&[trail, &[0x2e], key]);
                let normalized = normalized_yaml_key(key, frame)?;
                if listed(&normalized, &["hooks", "modules"]) && !is_blank(child) {
                    return refuse(here, " が空でない");
                }
                if normalized == lit("mcpservers")
                    && !matches!(child, PyValue::Dict(_) | PyValue::List(_) | PyValue::None)
                {
                    return refuse(here, " の形が違う");
                }
                manifest_entries(child, &here, frame)?;
            }
        }
        PyValue::List(items) => {
            for (number, child) in items.iter().enumerate() {
                // `str(number)`
                enter_call(frame + 2, Call::Str)?;
                let here = concat(&[trail, &lit(&format!("[{number}]"))]);
                manifest_entries(child, &here, frame)?;
            }
        }
        _ => {}
    }
    Ok(())
}

/// `value in (None, [], {}, '')`。呼ぶ所は `normalized_yaml_key` が先にここより深い所まで通っているので、深さを数えない。
fn is_blank(value: &PyValue) -> bool {
    match value {
        PyValue::None => true,
        PyValue::List(items) => items.is_empty(),
        PyValue::Dict(dict) => dict.is_empty(),
        PyValue::Str(text) => text.as_codepoints().is_empty(),
        _ => false,
    }
}

/// 旧版の `manifest_grants(raw)`: plugin のマニフェストから、ホストが command の `allowed-tools` に合わせる規則の列。
/// 戻りは (見出し, 規則の列)。
pub fn manifest_grants(raw: &[u8], depth: usize) -> Result<Vec<(Cps, Vec<Cps>)>, Refuse> {
    let frame = depth + 1;
    let data = strict_json(raw, Label::PLUGIN_JSON, frame)?;
    let Some(data) = data.as_dict() else {
        return unclear("plugin.json が対応表でない");
    };
    let mut out = Vec::new();
    for field in ["commands", "skills", "agents"] {
        let Some(value) = declared(data, field) else {
            continue;
        };
        if manifest_paths_ok(value, frame)? {
            continue;
        }
        let (PyValue::Dict(commands), "commands") = (value, field) else {
            return unclear(&format!(
                "plugin.json の {field} の形が違うか、installPath の外を指す"
            ));
        };
        for (name, item) in commands.iter() {
            let name = as_text(name).expect("JSON の名前は文字列");
            command_grants(name, item, frame, &mut out)?;
        }
    }
    Ok(out)
}

/// `manifest_grants` の、`commands` の項目 1 つ。`frame` は `manifest_grants` のフレームの深さ。
fn command_grants(
    name: &[u32],
    item: &PyValue,
    frame: usize,
    out: &mut Vec<(Cps, Vec<Cps>)>,
) -> Result<(), Refuse> {
    let bad = |what: &str| unclear(&format!("plugin.json の commands の項目 {what}"));
    let Some(item) = item.as_dict() else {
        return bad("が対応表でない");
    };
    if let Some(source) = declared(item, "source")
        && !manifest_paths_ok(source, frame)?
    {
        return bad("の source が installPath の外を指す");
    }
    let label = |field: &str| concat(&[&lit("commands."), name, &lit(field)]);
    if let Some(tools) = item.get_str("allowedTools") {
        let tools: Option<Vec<&[u32]>> = tools
            .as_list()
            .and_then(|tools| tools.iter().map(as_text).collect());
        let Some(tools) = tools else {
            return bad("の allowedTools が文字列の列でない");
        };
        out.push((label(".allowedTools"), split_both(&tools.join(&0x2c))?));
    }
    if let Some(content) = item.get_str("content") {
        let Some(content) = as_text(content) else {
            return bad("の content が文字列でない");
        };
        let content = encode_strict(content)?;
        component_security(&content, &lit("inline-command.md"), false, frame)?;
        // `frontmatter_grants` と、その中の `cross_check_yaml` の 2 段。
        if let Some(rules) = frontmatter_grants(&content, frame + 2)? {
            out.push((label(".content"), rules));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::held::tests::plugin;
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    fn reason(refuse: Refuse) -> String {
        to_string(refuse.message().as_codepoints())
    }

    /// `body` を `---` の間に持つ本文の欄。失敗は文にする。
    fn fields(body: &str) -> Result<Vec<(&'static str, String)>, String> {
        let raw = format!("---\n{body}\n---\n");
        let show = |value: Field| match value {
            Field::Text(text) => to_string(&text),
            Field::List(items) => {
                let items: Vec<_> = items.iter().map(|item| to_string(item)).collect();
                format!("-{}", items.join("-"))
            }
        };
        component_fields(raw.as_bytes())
            .map(|found| {
                found
                    .into_iter()
                    .map(|(key, value)| (key, show(value)))
                    .collect()
            })
            .map_err(reason)
    }

    fn one(key: &'static str, value: &str) -> Result<Vec<(&'static str, String)>, String> {
        Ok(vec![(key, value.to_owned())])
    }

    #[test]
    fn markers_fold_the_same_letters_as_python() {
        for text in [
            "HOOKS",
            "hook\u{17f}",
            "s\u{212a}ills",
            "user\u{131}nvocable",
            "user-\u{130}nvocable",
            "xmcp\u{3000}serversx",
            "disable model.invocation",
        ] {
            assert!(has_marker(&cps(text)), "{text}");
        }
        for text in ["hoo ks", "mcp--servers", "mcp\nservers", "nam\u{e9}", ""] {
            assert!(!has_marker(&cps(text)), "{text}");
        }
    }

    #[test]
    fn lines_are_split_like_python() {
        // LF だけで分けると、U+001C の後ろの鍵を見落とす。
        for separator in ['\u{1c}', '\u{1d}', '\u{1e}'] {
            let body = format!("description: a{separator}hooks: x");
            assert_eq!(fields(&body), one("hooks", "x"));
        }
        for separator in ['\r', '\u{85}', '\u{2028}', '\u{2029}', '\u{b}', '\u{c}'] {
            let body = format!("description: a{separator}hooks: x");
            let refused = Err("component frontmatter の改行が曖昧".to_owned());
            assert_eq!(fields(&body), refused, "{separator:?}");
        }
        // 前後の空白は Python の `strip()`。
        assert_eq!(fields("hooks\u{3000}:\u{a0}x\u{1f}"), one("hooks", "x"));
        assert_eq!(fields("name: a\r\nd: b"), one("name", "a"));
    }

    #[test]
    fn nested_values_are_not_read_as_empty() {
        let nonempty = one("hooks", NONEMPTY_BLOCK);
        for body in ["hooks:\n  a: 1", "hooks:\n- a", "hooks: {}\n\n# c\n\tx"] {
            assert_eq!(fields(body), nonempty, "{body}");
        }
        assert_eq!(fields("skills:\n- a\n  -  b "), one("skills", "-a-b"));
        assert_eq!(fields("d: |\n  hooks: x\n- hooks: y"), {
            let error = "component frontmatter の鍵を確定できない";
            Err(error.to_owned())
        });
        assert_eq!(fields("d: |\n  hooks: x"), Ok(Vec::new()));
        for (body, error) in [
            ("skills: x\n- a", "agent skills の列が曖昧"),
            (
                "d: x\n  hooks: y",
                "component frontmatter の階層を確定できない",
            ),
            (
                "d: x\n  <<: *a",
                "component frontmatter の階層を確定できない",
            ),
            (
                "name: a\nna_me: a",
                "component frontmatter の鍵が重複している",
            ),
            ("\"hooks\": x", "component frontmatter の鍵を確定できない"),
            ("{a: 1}: x", "component frontmatter の鍵を確定できない"),
        ] {
            assert_eq!(fields(body), Err(error.to_owned()), "{body}");
        }
    }

    #[test]
    fn regions_that_read_differently_are_refused_only_when_suspicious() {
        let read = |raw: &str| component_fields(raw.as_bytes()).map_err(reason);
        let refused = Err("component frontmatter の範囲を確定できない".to_owned());
        assert_eq!(read("---\na: b---\nhooks: x\n---\n"), refused);
        assert_eq!(read("---\na: b---\nc: x\n---\n"), Ok(Fields::new()));
        assert_eq!(read("---\nhooks: x"), refused);
        assert_eq!(read("hooks: x"), Ok(Fields::new()));
        let long = |count: usize| read(&format!("---\n{}\n---\n", "é".repeat(count)));
        assert_eq!(long(MAX_REGION), Ok(Fields::new()));
        assert_eq!(
            long(MAX_REGION + 1),
            Err("component frontmatter が上限を超えた".to_owned())
        );
    }

    #[test]
    fn only_plugin_agents_may_carry_the_ignored_fields() {
        let check = |body: &str, agent: bool| {
            let raw = format!("---\n{body}\n---\n");
            component_frontmatter_security(raw.as_bytes(), agent).map_err(reason)
        };
        let refused = |key: &str| {
            Err(format!(
                "component の {key} が許可された空値または mode でない"
            ))
        };
        assert_eq!(check("hooks: x", false), refused("hooks"));
        assert_eq!(
            check("hooks: x\nmcpServers: y\npermissionMode: auto", true),
            Ok(())
        );
        assert_eq!(check("modules: x", true), refused("modules"));
        assert_eq!(check("hooks: {}\npermissionMode: \"plan\"", false), Ok(()));
        assert_eq!(check("permissionMode:", false), refused("permissionmode"));
    }

    #[test]
    fn module_files_are_told_by_the_last_two_names() {
        for name in ["mods/a.js", "x/modules/.a.mts", "mods/a.b.tsx"] {
            assert!(is_mod_module(&cps(name)), "{name}");
        }
        for name in [
            "mods/.js",
            "mods/a/b.js",
            "xmods/a.js",
            "mods/a.jsx",
            "mods/a.js\n",
            "a.js",
        ] {
            assert!(!is_mod_module(&cps(name)), "{name}");
        }
    }

    #[test]
    fn selected_entries_keep_the_errors_of_missing_sources() {
        let entry = |source: &str| {
            let entry = format!(r#"{{"name": "p"{source}}}"#);
            let line = format!(r#"[{{"plugin": "p@m", "entry": {entry}}}]"#);
            let raw = format!(r#"{{"plugins": [{entry}]}}"#);
            let mut market = plugin("/m", ".claude-plugin/marketplace.json", raw.as_bytes());
            market.kind = cps("marketplace-manifest");
            market.source = Some(PyValue::from("/m"));
            let label = Label::PLUGIN_JSON;
            market.entry = Some(strict_json(line.as_bytes(), label, 3).unwrap());
            let mut held = plugin("/m/p", "a.md", b"x");
            held.plugin = Some(PyValue::from("p@m"));
            component_manifests(&[market, held], 3).map_err(|refuse| {
                let kind = refuse.type_name().to_owned();
                format!("{kind}: {}", reason(refuse))
            })
        };
        let found = entry(r#", "source": "./p""#).unwrap();
        assert_eq!(found.len(), 3);
        assert_eq!(found[2].root, cps("/m/p"));
        assert_eq!(&*found[2].raw, br#"{"name": "p", "source": "./p"}"#);
        assert_eq!(found[2].namespace_source, Some("active"));
        assert_eq!(entry("").unwrap_err(), "KeyError: 'source'");
        assert_eq!(
            entry(r#", "source": ["./p"]"#).unwrap_err(),
            "TypeError: unsupported operand type(s) for /: 'PosixPath' and 'list'"
        );
        assert_eq!(
            entry(r#", "source": "./q""#).unwrap_err(),
            "Unclear: 選択 marketplace entry の source が保持されていない"
        );
    }

    #[test]
    fn a_file_read_in_another_role_is_not_agent_only() {
        let paths = |manifest: &str| {
            let parts = [
                plugin("/p", ".claude-plugin/plugin.json", manifest.as_bytes()),
                plugin("/p", "agents/a.md", b"x"),
                plugin("/p", "b.md", b"x"),
            ];
            let mut found: Vec<String> = plugin_agent_only_paths(&parts, 3)
                .unwrap()
                .iter()
                .map(|path| to_string(path))
                .collect();
            found.sort();
            found
        };
        assert_eq!(paths("{}"), ["/p/agents/a.md"]);
        assert_eq!(
            paths(r#"{"agents": "./b.md"}"#),
            ["/p/agents/a.md", "/p/b.md"]
        );
        assert_eq!(
            paths(r#"{"agents": "./b.md", "commands": {"r": {"source": "./b.md"}}}"#),
            ["/p/agents/a.md"]
        );
        assert_eq!(paths(r#"{"commands": "./agents"}"#), [""; 0]);
    }

    #[test]
    fn manifest_commands_give_two_groups_of_rules() {
        let raw = br#"{"commands": {"r": {"allowedTools": ["Read(a", "b)"],
            "content": "---\nallowed-tools: Bash(ls), Write(x)\n---\n"}}, "skills": "./s"}"#;
        let found: Vec<(String, Vec<String>)> = manifest_grants(raw, 3)
            .unwrap()
            .into_iter()
            .map(|(label, rules)| {
                let rules = rules.iter().map(|rule| to_string(rule)).collect();
                (to_string(&label), rules)
            })
            .collect();
        let group = |label: &str, rules: &[&str]| {
            let rules = rules.iter().map(|rule| (*rule).to_owned()).collect();
            (label.to_owned(), rules)
        };
        assert_eq!(
            found,
            [
                group("commands.r.allowedTools", &["Read(a,b)"]),
                group("commands.r.content", &["Bash(ls)", "Write(x)"]),
            ]
        );
    }
}
