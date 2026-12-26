//! 名前空間(`host-check.py`:1351-1371・:1388-1559): 部品の一覧から、名前ごとの定義と、呼び出し先を決める。
//!
//! - 定義の優先順位・呼び出し先・起動時に表示する主名を、別々に決める。
//! - 並びは旧版の入力の順のまま持ち、出力の所でだけ並べ替える(同じ順位の競合は、先に来た物との間で見つかる)。
//! - `depth` は、呼ぶ側のフレームの深さ(`manifest` の説明と同じ)。
use super::component::{
    component_frontmatter, component_manifests, declared, is_folder_skill, is_markdown,
    is_plugin_manifest, is_reserved, is_skill_file, references,
};
use super::held::Component;
use super::manifest::{
    Label, held_reference, lower, strict_json, without_dot_slash, without_slashes,
};
use super::policy::{Definition, Namespace, Route};
use super::py::{encode_strict, is_name, sha256_hex};
use super::refuse::Refuse;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::{as_text, concat, ends_with, lit, starts_with};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// 文字番号の列。
type Cps = Vec<u32>;
/// plugin のマニフェストと、その中身。
type Manifests<'a> = [(&'a Component, PyDict)];

fn unclear<T>(message: &str) -> Result<T, Refuse> {
    Err(Refuse::unclear(message))
}

/// 旧版の `plugin_prefix(component, manifests)`: plugin の部品の名前の頭。
fn plugin_prefix(component: &Component, manifests: &Manifests<'_>) -> Result<Cps, Refuse> {
    let own = || {
        manifests
            .iter()
            .filter(|(manifest, _)| manifest.root == component.root)
    };
    let truthy = |plugin: &Option<PyValue>| plugin.clone().filter(PyValue::truthy);
    let mut plugin = truthy(&component.plugin);
    if plugin.is_none() {
        let mut ids = PyDict::new();
        for (manifest, _) in own() {
            if let Some(id) = truthy(&manifest.plugin) {
                ids.insert(id, PyValue::None)?;
            }
        }
        if ids.len() > 1 {
            return unclear("plugin の出所が競合している");
        }
        plugin = ids.keys().next().cloned();
    }
    let names: BTreeSet<&[u32]> = own()
        .filter_map(|(_, data)| data.get_str("name").and_then(as_text))
        .collect();
    let prefix = if let Some(plugin) = &plugin {
        let Some(plugin) = as_text(plugin) else {
            let message = format!("'{}' object has no attribute 'rsplit'", plugin.type_name());
            return Err(PyException::new("AttributeError", &message).into());
        };
        let end = plugin.iter().rposition(|&c| c == 0x40);
        let prefix = &plugin[..end.unwrap_or(plugin.len())];
        if names.iter().any(|name| *name != prefix) {
            return unclear("plugin ID と manifest 名が一致しない");
        }
        prefix
    } else {
        match names.first() {
            Some(name) if names.len() == 1 => name,
            _ => return unclear("plugin の名前空間を一意に解決できない"),
        }
    };
    if !is_name(prefix) {
        return unclear("plugin の名前空間の形が違う");
    }
    Ok(prefix.to_vec())
}

/// 最後の `/` の前のフォルダの名前(`relative.split('/')[-2]`。`/` のある相対パスだけに使う)。
fn folder_name(relative: &[u32]) -> &[u32] {
    let folder = relative.rsplit(|&c| c == 0x2f).nth(1);
    folder.expect("`/` のある相対パスだけを渡す")
}

/// `.md` を除いて、`/` を `:` にした名前。
fn command_name(relative: &[u32]) -> Cps {
    let colon = |&c: &u32| if c == 0x2f { 0x3a } else { c };
    relative[..relative.len() - 3].iter().map(colon).collect()
}

/// `Path(relative).stem`(`.md` で終わる相対パスだけに使う)。
fn stem(relative: &[u32]) -> Cps {
    let mut name = PyPath::new(relative).name();
    if name.len() > 3 {
        name.truncate(name.len() - 3);
    }
    name
}

/// 旧版の `_namespace_definitions` の `add` と、足した定義の列。
struct Definitions<'a> {
    components: &'a [Component],
    manifests: &'a Manifests<'a>,
    found: Vec<Definition>,
}

impl Definitions<'_> {
    /// `add(item, primary, kind, raw, alias)`。
    fn add(
        &mut self,
        item: &Component,
        primary: &[u32],
        loader: &'static str,
        raw: &[u8],
        alias: bool,
    ) -> Result<(), Refuse> {
        let data = component_frontmatter(raw)?;
        let alternate = data.name.filter(|_| alias);
        let plugin = item.kind == lit("plugin");
        if !plugin {
            let mut parts = item.relative.split(|&c| c == 0x2f);
            let first = parts.clone().next().unwrap_or(&[]);
            let names = [Some(primary), alternate.as_deref()];
            if (loader == "skill" && lower(first) == lit("synced"))
                || names
                    .into_iter()
                    .flatten()
                    .any(|name| is_reserved(&lower(name)))
                || parts.any(|name| is_reserved(&lower(name)))
            {
                return Ok(());
            }
        }
        // `name` の欄の形は、`component_frontmatter` が確かめた。
        if !is_name(primary) {
            return unclear("component の公開名の形を確定できない");
        }
        let prefix = if plugin {
            Some(plugin_prefix(item, self.manifests)?)
        } else {
            None
        };
        let qualify = |name: &[u32]| match &prefix {
            Some(prefix) if !name.starts_with(&concat(&[prefix, &[0x3a]])) => {
                concat(&[prefix, &[0x3a], name])
            }
            _ => name.to_vec(),
        };
        self.found.push(Definition {
            primary: qualify(primary),
            alias: alternate.as_deref().map(qualify),
            kind: item.kind.clone(),
            loader,
            path: item.path.clone(),
            public: data.user_invocable != Some(false),
            model: data.disable_model_invocation != Some(true),
            plugin: prefix,
            content_sha256: sha256_hex(raw),
        });
        Ok(())
    }

    /// 既定の場所の skill と command。
    fn add_located(&mut self, item: &Component) -> Result<(), Refuse> {
        let (relative, kind) = (&item.relative, &item.kind);
        if !is_markdown(relative) {
            return Ok(());
        }
        if ends_with(kind, "-skill") && is_folder_skill(relative) {
            self.add(item, folder_name(relative), "skill", &item.raw, true)
        } else if ends_with(kind, "-command") {
            self.add(item, &command_name(relative), "command", &item.raw, true)
        } else if *kind != lit("plugin") {
            Ok(())
        } else if *relative == lit("SKILL.md") && !item.source_is("skill-folder-plugin") {
            self.add_root_skill(item)
        } else if starts_with(relative, "skills/") && is_skill_file(relative) {
            self.add(item, folder_name(relative), "skill", &item.raw, true)
        } else if starts_with(relative, "commands/") {
            let name = command_name(&relative["commands/".len()..]);
            self.add(item, &name, "command", &item.raw, true)
        } else {
            Ok(())
        }
    }

    /// plugin の root の `SKILL.md`。名前の欄が無ければ、root のフォルダの名前。
    fn add_root_skill(&mut self, item: &Component) -> Result<(), Refuse> {
        let name = component_frontmatter(&item.raw)?.name;
        let name = name.unwrap_or_else(|| PyPath::new(&item.root).name());
        self.add(item, &name, "skill", &item.raw, false)
    }

    /// 旧版の `_namespace_manifest_commands(components, manifest, data, add)`。
    fn add_manifest_commands(
        &mut self,
        manifest: &Component,
        data: &PyDict,
        frame: usize,
    ) -> Result<(), Refuse> {
        let components = self.components;
        let Some(commands) = declared(data, "commands") else {
            return Ok(());
        };
        if let PyValue::Dict(commands) = commands {
            for (name, entry) in commands.iter() {
                let name = as_text(name).expect("JSON の名前は文字列");
                let Some(entry) = entry.as_dict() else {
                    return unclear("plugin commands map の形が違う");
                };
                let mut bodies: Vec<Vec<u8>> = Vec::new();
                if let Some(source) = declared(entry, "source") {
                    let held = held_reference(components, &manifest.root, source, false, frame)?;
                    let [held] = held[..] else {
                        return unclear("command source が一意でない");
                    };
                    bodies.push(held.raw.to_vec());
                }
                if let Some(content) = declared(entry, "content") {
                    let Some(content) = as_text(content) else {
                        return unclear("command content が文字列でない");
                    };
                    bodies.push(encode_strict(content)?);
                }
                let Some(body) = bodies.first() else {
                    return unclear("command の本文が無い");
                };
                // どちらを使うかを決められない違う中身は、許す名前へ推定で足さない。
                if bodies.iter().any(|other| other != body) {
                    return unclear("command source と content が競合している");
                }
                self.add(manifest, name, "command", body, false)?;
            }
            return Ok(());
        }
        let Some(sources) = references(commands) else {
            return unclear("plugin commands の形が違う");
        };
        for source in sources {
            let held = held_reference(components, &manifest.root, source, true, frame)?;
            let source = as_text(source).expect("`held_reference` が確かめた");
            let relative = without_slashes(without_dot_slash(source));
            for item in held.into_iter().filter(|item| is_markdown(&item.relative)) {
                let primary = if item.relative == relative {
                    stem(relative)
                } else if relative.is_empty() {
                    command_name(&item.relative)
                } else {
                    command_name(&item.relative[relative.len() + 1..])
                };
                self.add(item, &primary, "command", &item.raw, true)?;
            }
        }
        Ok(())
    }

    /// 旧版の `_namespace_manifest_skills(components, manifest, data, add)`。
    fn add_manifest_skills(
        &mut self,
        manifest: &Component,
        data: &PyDict,
        frame: usize,
    ) -> Result<(), Refuse> {
        let components = self.components;
        let Some(skills) = declared(data, "skills") else {
            return Ok(());
        };
        let Some(sources) = references(skills) else {
            return unclear("plugin skills の形が違う");
        };
        for source in sources {
            for item in held_reference(components, &manifest.root, source, true, frame)? {
                if is_skill_file(&item.relative) {
                    // `./` を外すのは 1 回だけ(`commands` の側とは違う)。
                    let source = as_text(source).expect("`held_reference` が確かめた");
                    let source = source.strip_prefix(&[0x2e, 0x2f]).unwrap_or(source);
                    let direct = concat(&[without_slashes(source), &lit("/SKILL.md")]);
                    let direct = item.relative == direct;
                    let name = if direct {
                        component_frontmatter(&item.raw)?.name
                    } else {
                        None
                    };
                    let name = name.unwrap_or_else(|| folder_name(&item.relative).to_vec());
                    self.add(item, &name, "skill", &item.raw, !direct)?;
                } else if item.relative == lit("SKILL.md") {
                    self.add_root_skill(item)?;
                }
            }
        }
        Ok(())
    }
}

/// 旧版の `_namespace_rank(item)`: 組織の設定が先、次に skill が command より先。
fn rank(item: &Definition) -> (bool, bool) {
    (
        starts_with(&item.kind, "enterprise-"),
        item.loader == "skill",
    )
}

/// 入れた順を保つ対応表(名前 → 定義)。置き換えても、最初に入った位置のまま(Python の辞書と同じ)。
#[derive(Clone, Default)]
struct Ordered<'a> {
    index: HashMap<&'a [u32], usize>,
    items: Vec<(&'a [u32], &'a Definition)>,
}

impl<'a> Ordered<'a> {
    fn get(&self, name: &[u32]) -> Option<&'a Definition> {
        self.index.get(name).map(|&index| self.items[index].1)
    }
    fn set(&mut self, name: &'a [u32], item: &'a Definition) {
        if let Some(&index) = self.index.get(name) {
            self.items[index].1 = item;
        } else {
            self.index.insert(name, self.items.len());
            self.items.push((name, item));
        }
    }
    fn sorted(&self) -> BTreeMap<&'a [u32], &'a Definition> {
        self.items.iter().copied().collect()
    }
}

/// 旧版の `_namespace_winners(definitions)`: 主名ごとの、使われる定義。
fn winners(definitions: &[Definition]) -> Result<Ordered<'_>, Refuse> {
    let mut found = Ordered::default();
    for item in definitions {
        match found.get(&item.primary) {
            Some(old) if rank(item) < rank(old) => {}
            Some(old) if rank(item) == rank(old) => {
                let values = |item: &Definition| {
                    let Definition {
                        content_sha256,
                        plugin,
                        public,
                        model,
                        alias,
                        ..
                    } = item.clone();
                    (content_sha256, plugin, public, model, alias)
                };
                if values(old) != values(item) {
                    return unclear("同じ主名の component の出所が競合している");
                }
            }
            _ => found.set(&item.primary, item),
        }
    }
    Ok(found)
}

/// 旧版の `_namespace_routes(winners)`: 主名と別名の、呼び出し先。
fn routes<'a>(winners: &Ordered<'a>) -> Result<Ordered<'a>, Refuse> {
    let mut found = winners.clone();
    for (_, item) in &winners.items {
        let Some(alias) = item.alias.as_deref() else {
            continue;
        };
        if winners.get(alias).is_some() {
            continue;
        }
        match found.get(alias) {
            Some(old) if rank(item) < rank(old) => {}
            Some(old) if rank(item) == rank(old) => {
                if old != *item {
                    return unclear("component の alias の出所が競合している");
                }
            }
            _ => found.set(alias, item),
        }
    }
    Ok(found)
}

/// 旧版の `_namespace_output(winners, routes)`。
fn output(winners: &Ordered<'_>, routes: &Ordered<'_>) -> Namespace {
    let (winners, routes) = (winners.sorted(), routes.sorted());
    let names = |keep: &dyn Fn(&Definition) -> bool, from: &BTreeMap<&[u32], &Definition>| {
        let kept = from.iter().filter(|(_, item)| keep(item));
        kept.map(|(name, _)| name.to_vec()).collect::<Vec<_>>()
    };
    Namespace {
        definitions: winners.values().map(|&item| item.clone()).collect(),
        invocation_routes: routes
            .iter()
            .map(|(name, item)| {
                let route = Route {
                    target: item.primary.clone(),
                    user: item.public,
                    model: item.model,
                };
                (name.to_vec(), route)
            })
            .collect(),
        lookup_names: names(&|_| true, &routes),
        invocation_names: names(&|item| item.public, &routes),
        model_invocation_names: names(&|item| item.model, &routes),
        // 旧い形の command は、起動時の出力の別の欄に載るので、照らす名前に入れない。
        public_names: names(&|item| item.public && item.loader == "skill", &winners),
    }
}

/// 旧版の `component_namespace(components)`。
pub fn component_namespace(components: &[Component], depth: usize) -> Result<Namespace, Refuse> {
    let frame = depth + 1;
    let components = component_manifests(components, frame)?;
    let named: Vec<&Component> = components
        .iter()
        .filter(|item| {
            !item.source_is("marketplace-source")
                && item.namespace_source != Some("marketplace-source")
        })
        .collect();
    let mut manifests = Vec::new();
    for item in named.iter().filter(|item| is_plugin_manifest(item)) {
        // 内包表記のフレームから呼ぶ。
        let data = strict_json(&item.raw, Label::PLUGIN_JSON, frame + 1)?;
        manifests.push((*item, data));
    }
    let manifests: Option<Vec<(&Component, PyDict)>> = manifests
        .into_iter()
        .map(|(item, data)| match data {
            PyValue::Dict(data) => Some((item, data)),
            _ => None,
        })
        .collect();
    let Some(manifests) = manifests else {
        return unclear("plugin manifest が対応表でない");
    };
    let mut definitions = Definitions {
        components: &components,
        manifests: &manifests,
        found: Vec::new(),
    };
    for item in named {
        definitions.add_located(item)?;
    }
    for (manifest, data) in &manifests {
        definitions.add_manifest_commands(manifest, data, frame + 2)?;
        definitions.add_manifest_skills(manifest, data, frame + 2)?;
    }
    let winners = winners(&definitions.found)?;
    let routes = routes(&winners)?;
    Ok(output(&winners, &routes))
}

/// 旧版の `plugin_command_names(components)`: 使われる定義の主名のうち、`:` を含む物(名前の順)。
/// 3 コマンドからは呼ばれない(旧版では旧テストだけが呼ぶ)。
pub fn plugin_command_names(components: &[Component], depth: usize) -> Result<Vec<Cps>, Refuse> {
    // 集合の内包表記のフレームは、引数を呼び出し元のフレームで計算した後に作られる。
    let namespace = component_namespace(components, depth + 1)?;
    let primaries = namespace.definitions.into_iter().map(|item| item.primary);
    Ok(primaries.filter(|name| name.contains(&0x3a)).collect())
}

#[cfg(test)]
mod tests {
    use super::super::held::tests::plugin;
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn user(kind: &str, name: &str, lines: &str) -> Component {
        let relative = if kind.ends_with("-skill") {
            format!("{name}/SKILL.md")
        } else {
            format!("{name}.md")
        };
        let raw = format!("---\n{lines}---\n");
        let mut item = plugin(&format!("/{kind}"), &relative, raw.as_bytes());
        item.kind = cps(kind);
        item
    }

    fn space(parts: &[Component]) -> Result<Namespace, String> {
        component_namespace(parts, 3).map_err(|refuse| to_string(refuse.message().as_codepoints()))
    }

    fn texts(names: &[Cps]) -> Vec<String> {
        names.iter().map(|name| to_string(name)).collect()
    }

    /// 別名 `z` の呼び出し先。
    fn target(space: &Namespace) -> String {
        let (_, route) = space
            .invocation_routes
            .iter()
            .find(|(name, _)| *name == cps("z"))
            .unwrap();
        to_string(&route.target)
    }

    #[test]
    fn higher_ranks_replace_the_same_name_and_alias() {
        let low = user("personal-command", "a", "name: z\n");
        let skill = user("personal-skill", "a", "name: y\nuser-invocable: false\n");
        let high = user("enterprise-command", "a", "");
        for parts in [[&low, &skill, &high], [&high, &skill, &low]] {
            let found = space(&parts.map(Clone::clone)).unwrap();
            assert_eq!(found.definitions.len(), 1);
            assert_eq!(found.definitions[0].kind, cps("enterprise-command"));
            assert_eq!(texts(&found.lookup_names), ["a"]);
            // 旧い形の command は、起動時に表示する名前に入らない。
            assert!(found.public_names.is_empty());
        }
        let [a, b, c] = [
            user("personal-command", "a", "name: z\n"),
            user("personal-skill", "b", "name: z\n"),
            user(
                "enterprise-skill",
                "c",
                "name: z\ndisable-model-invocation: true\n",
            ),
        ];
        let found = space(&[a.clone(), b.clone(), c]).unwrap();
        assert_eq!(target(&found), "c");
        assert_eq!(texts(&found.lookup_names), ["a", "b", "c", "z"]);
        assert_eq!(texts(&found.model_invocation_names), ["a", "b"]);
        assert_eq!(target(&space(&[b, a]).unwrap()), "b");
    }

    #[test]
    fn equal_ranks_keep_the_first_only_for_the_same_values() {
        let first = user("personal-skill", "a", "");
        let mut second = first.clone();
        second.path = cps("/other");
        let found = space(&[first.clone(), second.clone()]).unwrap();
        assert_eq!(found.definitions[0].path, first.path);
        let other = user("personal-skill", "a", "user-invocable: false\n");
        assert_eq!(
            space(&[first, other]).unwrap_err(),
            "同じ主名の component の出所が競合している"
        );
        // 別名は、パスまで含めた全部の値で比べる。
        let alias = |name| user("personal-skill", name, "name: z\n");
        assert_eq!(
            space(&[alias("a"), alias("b")]).unwrap_err(),
            "component の alias の出所が競合している"
        );
        // 主名と同じ別名は、主名を置き換えない。
        let found = space(&[alias("a"), user("personal-command", "z", "")]).unwrap();
        assert_eq!(target(&found), "z");
    }

    #[test]
    fn names_of_paths_follow_pathlib() {
        for (path, name) in [
            ("a.md", "a"),
            ("d/.md", ".md"),
            ("a..md", "a."),
            ("d/a.b.MD", "a.b"),
        ] {
            assert_eq!(to_string(&stem(&cps(path))), name, "{path}");
        }
        assert_eq!(command_name(&cps("d/e.MD")), cps("d:e"));
    }

    #[test]
    fn plugin_names_get_the_prefix_once() {
        let manifest =
            br#"{"name": "p", "commands": {"p:r": {"content": "x"}, "s": {"content": "y"}},
            "skills": "./skills/q"}"#;
        let parts = [
            plugin("/p", ".claude-plugin/plugin.json", manifest),
            plugin("/p", "SKILL.md", b"x"),
            plugin("/p", "skills/q/SKILL.md", b"x"),
            plugin("/p", "commands/d/e.md", b"x"),
        ];
        let found = space(&parts).unwrap();
        assert_eq!(texts(&found.public_names), ["p:p", "p:q"]);
        let names = ["p:d:e", "p:p", "p:q", "p:r", "p:s"];
        assert_eq!(texts(&found.lookup_names), names);
        assert_eq!(texts(&plugin_command_names(&parts, 3).ok().unwrap()), names);
        assert_eq!(
            space(&parts[1..]).unwrap_err(),
            "plugin の名前空間を一意に解決できない"
        );
    }

    #[test]
    fn reserved_folders_do_not_enter_the_namespace() {
        for item in [
            user("personal-skill", "Synced", ""),
            user("personal-skill", "anthropic-skills", ""),
            user("personal-command", "x/Anthropic-Skills:y", ""),
            user("personal-command", "a", "name: anthropic-skills\n"),
        ] {
            assert_eq!(space(&[item]).unwrap(), space(&[]).unwrap());
        }
        // `synced` を外すのは skill だけ。形の確かめは、外すかどうかより先。
        let found = space(&[user("personal-command", "synced", "")]).unwrap();
        assert_eq!(texts(&found.lookup_names), ["synced"]);
        let odd = user("personal-skill", "synced", "name: A\n");
        assert_eq!(space(&[odd]).unwrap_err(), "component の name の形が違う");
    }
}
