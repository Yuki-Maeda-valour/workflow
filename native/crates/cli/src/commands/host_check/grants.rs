//! `grants` と `component-policy` の本体(`host-check.py`:1780-1794・:2091-2152)。
//!
//! - 検査の順は、出る理由を決めるので、旧版のまま変えない。
//! - `grants` の部品ごとの検査では、`Unclear` だけを固定の 1 行に置き換える(規則の値を出さない)。ほかの失敗は外へ出す。
//! - `depth` は、呼ぶ側のフレームの深さ(`main` は 2)。
use super::component::{
    agent_preloads, checked_component_security, component_fields, component_manifests,
    component_security, is_markdown, manifest_grants, plugin_agent_only_paths, plugin_agents,
    with_slashes,
};
use super::frontmatter::frontmatter_grants;
use super::fs::{MAX_TEXT, read_regular};
use super::held::{
    Component, load_state, verified_component_digest, verified_components, verified_host_settings,
};
use super::manifest::{MANIFEST_RELATIVE, MANIFEST_SUFFIX};
use super::namespace::component_namespace;
use super::policy::{
    ComponentPolicy, apply_user_skill_off, assert_fixed_policy, fixed_host_policy, policy_digest,
};
use super::py::{one_line_text, sha256_hex};
use super::refuse::Refuse;
use super::rules::{direct_allow_policy, judge_rules, validate_direct_allow_rules};
use super::runtime::Cx;
use crate::commands::environment_guard::error::{PyException, STOP};
use crate::commands::environment_guard::pyops::{
    as_text, concat, dict, ends_with, list, lit, text,
};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::specs::Host;
use dev_workflow_core::loop_state::CodepointString;
use std::collections::HashSet;

/// 文字番号の列。
type Cps = Vec<u32>;

/// 拒否の理由に並べる行の数の上限。
const MAX_LINES: usize = 50;

/// 入力の文字を含む文の `Stop`。
fn stop(message: Cps) -> PyException {
    let message = CodepointString::try_from_codepoints(message);
    PyException::with_cps(STOP, message.expect("文字番号の範囲の中"))
}

/// `os.path.isabs(path)`。
fn is_absolute(path: &PyValue) -> Result<bool, PyException> {
    match path {
        PyValue::Str(path) => Ok(path.as_codepoints().first() == Some(&0x2f)),
        other => Err(PyException::type_error(&format!(
            "expected str, bytes or os.PathLike object, not {}",
            other.type_name()
        ))),
    }
}

/// 旧版の `MAX_BUNDLED_BINARY`(控えを作る側の 1 ファイルの上限と同じ)。
const MAX_BUNDLED_BINARY: i64 = 16 * 1024 * 1024;
/// 旧版の `BUNDLED_BINARIES`(配る実行ファイル)。この 3 つだけ、`MAX_TEXT` を超えて読む。
const BUNDLED_BINARIES: [&str; 3] = [
    "plugin/bin/dev-workflow/linux-x86_64/dev-workflow",
    "plugin/bin/dev-workflow/linux-arm64/dev-workflow",
    "plugin/bin/dev-workflow/macos-universal/dev-workflow",
];

/// 控えの中の plugin の 1 ファイルを読む上限。
fn held_limit(key: &[u32]) -> i64 {
    if BUNDLED_BINARIES.iter().any(|name| lit(name) == key) {
        MAX_BUNDLED_BINARY
    } else {
        MAX_TEXT
    }
}

/// 控えの中の plugin(ホストに付いてくる物の写し)のファイルを、控えたハッシュ値と照らして読む。
fn held_copies(cx: &Cx<'_>, state: &PyDict, found: &mut Vec<Component>) -> Result<(), PyException> {
    let Some(copy) = state.get_str("copy").and_then(as_text) else {
        return Ok(());
    };
    let entries = state.get_str("entries").and_then(PyValue::as_dict);
    for (key, entry) in entries.expect("`load_state` が確かめた").iter() {
        let key = as_text(key).expect("JSON の名前は文字列");
        let Some(relative) = key.strip_prefix(lit("plugin/").as_slice()) else {
            continue;
        };
        let Some(entry) = entry.as_list() else {
            continue;
        };
        if entry.first().and_then(as_text) != Some(&lit("file")) {
            continue;
        }
        let path = concat(&[copy, &[0x2f], relative]);
        let raw = read_regular(cx, &text(path.clone()), held_limit(key))?;
        let held = entry
            .get(2)
            .ok_or_else(|| PyException::new("IndexError", "list index out of range"))?;
        if PyValue::from(sha256_hex(&raw).as_str()).py_ne(held) {
            let head = lit("控えた時から内容が変わった: ");
            return Err(stop([head, one_line_text(key, 300)].concat()));
        }
        found.push(Component {
            key: key.to_vec(),
            kind: lit("plugin"),
            root: copy.to_vec(),
            relative: relative.to_vec(),
            path,
            raw: raw.into(),
            source: None,
            plugin: None,
            entry: None,
            held_directories: [].into(),
            namespace_source: None,
        });
    }
    Ok(())
}

/// `grants` の引数。`allowed_tools` は規則の文の列(空の列の値は、規則の無い空の文と同じ)。
pub struct GrantsArgs<'a> {
    pub state: &'a PyValue,
    pub expected: &'a PyValue,
    pub user_settings: &'a PyValue,
    pub allowed_tools: &'a [Cps],
    pub classifier: bool,
}

/// 旧版の `grants(state_path, expected, user_settings, allowed_tools, classifier)`。戻りは、調べたファイルの数。
pub fn grants(
    cx: &Cx<'_>,
    host: &dyn Host,
    args: &GrantsArgs<'_>,
    depth: usize,
) -> Result<usize, Refuse> {
    let frame = depth + 1;
    let (state, expected) = (args.state, args.expected);
    let value = load_state(cx, state, expected, frame)?;
    let settings = verified_host_settings(cx, host, state, expected, frame)?;
    let differs = || -> Result<bool, PyException> {
        if !is_absolute(args.user_settings)? {
            return Ok(true);
        }
        let held = settings.get_str("user_settings");
        let held = held.ok_or_else(|| PyException::new("KeyError", "'user_settings'"))?;
        Ok(args.user_settings.py_ne(held))
    };
    if differs()? {
        return Err(PyException::stop("利用者の設定のパスが保持した絶対パスと違う").into());
    }
    let allow = direct_allow_policy(&settings, args.allowed_tools)?.allow;
    let components = verified_components(cx, host, state, expected, frame)?;
    judge_components(cx, &value, components, &allow, args.classifier, frame)
}

/// `grants` の後半: 控え `state` の中の plugin のファイルを部品に足し、全部の部品を検査する。`allow` は許す規則の列、
/// `frame` は `grants` のフレームの深さ。
pub fn judge_components(
    cx: &Cx<'_>,
    state: &PyDict,
    mut components: Vec<Component>,
    allow: &[Cps],
    classifier: bool,
    frame: usize,
) -> Result<usize, Refuse> {
    held_copies(cx, state, &mut components)?;
    let components = components.as_slice();
    checked_component_security(components, frame)?;
    let agent_paths = plugin_agent_only_paths(components, frame)?;
    for item in plugin_agents(components, frame)? {
        if component_fields(&item.raw)?.contains_key("skills") {
            let namespace = component_namespace(components, frame)?;
            agent_preloads(components, &namespace, frame)?;
            break;
        }
    }
    let mut expanded = component_manifests(components, frame)?;
    expanded.sort_by(|a, b| a.key.cmp(&b.key));
    let (mut files, mut lines) = (0, Vec::new());
    for item in &expanded {
        let slashed = with_slashes(&item.relative);
        let manifest = slashed == lit(MANIFEST_RELATIVE) || ends_with(&slashed, MANIFEST_SUFFIX);
        if !manifest && !is_markdown(&item.relative) {
            continue;
        }
        files += 1;
        let line = |reason: &str| concat(&[&lit("kind="), &item.kind, &lit(reason)]);
        match wider_rules(item, manifest, &agent_paths, allow, classifier, frame) {
            Ok(count) => {
                let wider = line(": allowed-tools が許可リストより広い");
                lines.extend(std::iter::repeat_n(wider, count));
            }
            Err(Refuse::Unclear(_)) => lines.push(line(": allowed-tools を解釈できない")),
            Err(error) => return Err(error),
        }
    }
    if !lines.is_empty() {
        lines.truncate(MAX_LINES);
        let head = "skill・command の allowed-tools が無人のイテレーションの権限を広げうる:\n";
        return Err(stop([lit(head), lines.join(&0x0a)].concat()).into());
    }
    Ok(files)
}

/// 旧版の `grants` の `try` の中: 部品 1 つの規則のうち、許可リストより広い物の数。
fn wider_rules(
    item: &Component,
    manifest: bool,
    agent_paths: &HashSet<Cps>,
    allow: &[Cps],
    classifier: bool,
    frame: usize,
) -> Result<usize, Refuse> {
    let groups: Vec<Vec<Cps>> = if manifest {
        let groups = manifest_grants(&item.raw, frame)?;
        groups.into_iter().map(|(_, rules)| rules).collect()
    } else {
        let plugin_agent = agent_paths.contains(&item.path);
        component_security(&item.raw, &item.relative, plugin_agent, frame)?;
        // `frontmatter_grants` と、その中の `cross_check_yaml` の 2 段。
        frontmatter_grants(&item.raw, frame + 2)?
            .into_iter()
            .collect()
    };
    let mut count = 0;
    for rules in groups {
        let rules = list(rules.into_iter().map(text).collect());
        let rules = validate_direct_allow_rules(&rules, &item.kind)?;
        count += judge_rules(&rules, allow, classifier)?.len();
    }
    Ok(count)
}

/// 旧版の `component_policy(state_path, expected, allowed_tools)`。
pub fn component_policy(
    cx: &Cx<'_>,
    host: &dyn Host,
    state: &PyValue,
    expected: &PyValue,
    allowed_tools: &[Cps],
    depth: usize,
) -> Result<ComponentPolicy, Refuse> {
    let frame = depth + 1;
    let components = verified_components(cx, host, state, expected, frame)?;
    checked_component_security(&components, frame)?;
    let namespace = component_namespace(&components, frame)?;
    let settings = verified_host_settings(cx, host, state, expected, frame)?;
    let direct_allow = PyValue::Dict(direct_allow_policy(&settings, allowed_tools)?.binding);
    let settings = PyValue::Dict(settings);
    let namespace = apply_user_skill_off(&namespace, &settings)?;
    agent_preloads(&components, &namespace, frame)?;
    let fixed = fixed_host_policy(&namespace);
    assert_fixed_policy(&settings, &fixed)?;
    let own = PyValue::Dict(dict(vec![("user", fixed.to_value())]));
    let namespace = apply_user_skill_off(&namespace, &own)?;
    let digest = PyValue::Str(verified_component_digest(cx, host, state, expected, frame)?);
    let policy = policy_digest(&digest, &namespace, &fixed, &direct_allow, frame)?;
    let PyValue::Str(component_sha256) = digest else {
        unreachable!("上で文字列にした")
    };
    Ok(ComponentPolicy {
        component_sha256,
        policy_sha256: policy,
        namespace,
        fixed,
    })
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{Scratch, plain_env, serial};
    use super::super::held::tests::plugin;
    use super::super::runtime::Plain;
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn command(name: usize, lines: &str) -> Component {
        let raw = format!("---\n{lines}\n---\n");
        let mut item = plugin("/u", &format!("{name}.md"), raw.as_bytes());
        item.kind = cps("personal-command");
        item
    }

    fn judge(held: &PyDict, parts: Vec<Component>) -> Result<usize, String> {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        judge_components(&cx, held, parts, &[cps("Bash(ls)")], false, 3).map_err(|refuse| {
            let text = to_string(refuse.message().as_codepoints());
            format!("{}: {text}", refuse.type_name())
        })
    }

    const HEAD: &str =
        "Stop: skill・command の allowed-tools が無人のイテレーションの権限を広げうる:";

    #[test]
    fn only_the_three_bundled_binaries_have_the_larger_limit() {
        for name in BUNDLED_BINARIES {
            assert_eq!(held_limit(&cps(name)), 16 * 1024 * 1024, "{name}");
        }
        for name in [
            "plugin/bin/dev-workflow/linux-x86_64/dev-workflow2",
            "plugin/bin/dev-workflow/linux-x86_64/x/dev-workflow",
            "plugin/bin/dev-workflow/linux-riscv64/dev-workflow",
            "plugin/x/bin/dev-workflow/linux-x86_64/dev-workflow",
            "plugin/bin/dev-workflow/SHA256SUMS",
            "plugin//bin/dev-workflow/linux-x86_64/dev-workflow",
            "bin/dev-workflow/linux-x86_64/dev-workflow",
            "",
        ] {
            assert_eq!(held_limit(&cps(name)), MAX_TEXT, "{name}");
        }
    }

    #[test]
    fn at_most_fifty_lines_are_shown() {
        let parts = |count| {
            let wide = |name| command(name, "allowed-tools: Bash(ls), Bash(rm), Bash(cp)");
            (0..count).map(wide).collect::<Vec<_>>()
        };
        let line = "\nkind=personal-command: allowed-tools が許可リストより広い";
        for (count, shown) in [(1, 2), (24, 48), (25, 50), (26, 50), (40, 50)] {
            let error = judge(&PyDict::new(), parts(count)).unwrap_err();
            assert_eq!(error, format!("{HEAD}{}", line.repeat(shown)), "{count}");
        }
        assert_eq!(judge(&PyDict::new(), parts(0)), Ok(0));
    }

    #[test]
    fn only_unclear_rules_become_a_fixed_line() {
        // 部品ごとの検査の中の `Unclear` は、値を出さない固定の行になる。
        let parts = vec![
            command(1, "allowed-tools: Read(SECRET"),
            command(2, "allowed-tools: Bash(ls)"),
        ];
        assert_eq!(
            judge(&PyDict::new(), parts).unwrap_err(),
            format!("{HEAD}\nkind=personal-command: allowed-tools を解釈できない")
        );
        // その前の、全部の部品の安全の検査で出た `Unclear` は、そのまま外へ出る。
        assert_eq!(
            judge(&PyDict::new(), vec![command(1, "hooks: x")]).unwrap_err(),
            "Unclear: component の hooks が許可された空値または mode でない"
        );
    }

    #[test]
    fn copied_plugin_files_are_checked_against_the_state() {
        let scratch = Scratch::new("grants-copies");
        std::fs::write(scratch.path("a.md"), b"x").unwrap();
        let held = |entry: PyValue| {
            let mut entries = PyDict::new();
            entries.insert_str("plugin/a.md", entry);
            entries.insert_str("other/b.md", list(vec![PyValue::from("file")]));
            dict(vec![
                ("copy", PyValue::from(scratch.0.to_str().unwrap())),
                ("entries", PyValue::Dict(entries)),
            ])
        };
        let file = |sha: &str| {
            let mode = PyValue::from("0644");
            held(list(vec![PyValue::from("file"), mode, PyValue::from(sha)]))
        };
        // plugin の名前を決めるマニフェストが無くても、数えるだけなら通る。
        assert_eq!(judge(&file(&sha256_hex(b"x")), Vec::new()), Ok(1));
        assert_eq!(
            judge(&file(&sha256_hex(b"y")), Vec::new()).unwrap_err(),
            "Stop: 控えた時から内容が変わった: plugin/a.md"
        );
        assert_eq!(
            judge(&held(list(vec![PyValue::from("file")])), Vec::new()).unwrap_err(),
            "IndexError: list index out of range"
        );
        for skipped in [PyValue::None, list(vec![PyValue::from("directory")])] {
            assert_eq!(judge(&held(skipped), Vec::new()), Ok(0));
        }
    }

    #[test]
    fn a_user_settings_path_that_is_not_text_is_a_type_error() {
        assert!(is_absolute(&PyValue::from("/a")).unwrap());
        assert!(!is_absolute(&PyValue::from("a")).unwrap());
        let error = is_absolute(&list(Vec::new())).unwrap_err();
        assert_eq!(error.type_name, "TypeError");
        assert_eq!(
            to_string(error.message.as_codepoints()),
            "expected str, bytes or os.PathLike object, not list"
        );
    }
}
