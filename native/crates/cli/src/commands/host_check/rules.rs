//! 許可の規則の解析と、skill の規則が許可リストより広いかの判定(旧版の 768〜974 行。R4H-2・#548)。
//!
//! - 関数の名前・検査の順・理由の文は旧版と同じ。規則は文字番号の列で扱う。
//! - `direct_allow_policy` の証明には、規則の値を置かず SHA-256 だけを置く。
//! - 拒否の理由の `kind=` は、旧版の一覧にある語か `component` だけになる([`source_kind`])。
use super::frontmatter::{Refusal, split_both};
use super::py::{ctx, is_hex64, sha256_hex};
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pystr::{cps, is_space, split_whitespace, strip};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_core::loop_state::CodepointString;
use std::collections::HashSet;

/// 文字番号の列。
type Cps = Vec<u32>;

/// 旧版の `KNOWN_TOOLS`(組み込みの道具の名前)。作業を別の AI に任せる道具は入れない。
const KNOWN_TOOLS: [&str; 42] = [
    "Artifact",
    "AskUserQuestion",
    "Bash",
    "CronCreate",
    "CronDelete",
    "CronList",
    "Edit",
    "EndConversation",
    "EnterPlanMode",
    "EnterWorktree",
    "ExitPlanMode",
    "ExitWorktree",
    "Glob",
    "Grep",
    "ListMcpResourcesTool",
    "LSP",
    "Monitor",
    "NotebookEdit",
    "PowerShell",
    "PushNotification",
    "Read",
    "ReadMcpResourceTool",
    "RemoteTrigger",
    "ReportFindings",
    "ScheduleWakeup",
    "SendFeedback",
    "SendUserFile",
    "ShareOnboardingGuide",
    "Skill",
    "TaskCreate",
    "TaskGet",
    "TaskList",
    "TaskOutput",
    "TaskStop",
    "TaskUpdate",
    "TodoWrite",
    "ToolSearch",
    "WaitForMcpServers",
    "WebFetch",
    "WebSearch",
    "Write",
    "MultiEdit",
];
/// 旧版の `BASH_SPECIAL_HEADS`(先頭の語がこれらの規則は、包含を判定しない)。
const BASH_SPECIAL_HEADS: [&str; 20] = [
    "timeout",
    "time",
    "nice",
    "nohup",
    "stdbuf",
    "command",
    "builtin",
    "noglob",
    "nocorrect",
    "xargs",
    "watch",
    "setsid",
    "ionice",
    "flock",
    "find",
    "env",
    "exec",
    "eval",
    "sudo",
    "doas",
];
/// 旧版の `SHELL_TOOLS`。
const SHELL_TOOLS: [&str; 2] = ["Bash", "PowerShell"];
/// 旧版の `SHELL_INPUT_FIELDS`(シェルの道具の入力の欄の名前)。
const SHELL_INPUT_FIELDS: [&str; 6] = [
    "command",
    "description",
    "timeout",
    "run_in_background",
    "dangerouslyDisableSandbox",
    "allowed_domains",
];
/// 旧版の `CLASSIFIER_DROPPED_TOOLS`。
const CLASSIFIER_DROPPED_TOOLS: [&str; 1] = ["Monitor"];
/// 旧版の `ALLOW_RULE_VERSION`。
pub const ALLOW_RULE_VERSION: i64 = 1;
/// 旧版の `FILE_INPUT_FIELDS`。道具の名前の列は `DIRECT_FILE_TOOLS` と同じ集合。
const FILE_INPUT_FIELDS: [(&str, &[&str]); 7] = [
    ("Read", &["file_path", "offset", "limit", "pages"]),
    (
        "Edit",
        &["file_path", "old_string", "new_string", "replace_all"],
    ),
    ("Write", &["file_path", "content"]),
    (
        "NotebookEdit",
        &[
            "notebook_path",
            "cell_id",
            "new_source",
            "cell_type",
            "edit_mode",
        ],
    ),
    ("MultiEdit", &["file_path", "edits"]),
    ("Glob", &["pattern", "path"]),
    (
        "Grep",
        &[
            "pattern",
            "path",
            "glob",
            "type",
            "output_mode",
            "multiline",
            "head_limit",
            "offset",
            "context",
            "A",
            "B",
            "C",
            "i",
            "n",
            "-A",
            "-B",
            "-C",
            "-i",
            "-n",
        ],
    ),
];
/// 旧版の `ALLOW_SOURCE_KINDS`。
const ALLOW_SOURCE_KINDS: [&str; 13] = [
    "cli",
    "user",
    "cache",
    "managed",
    "managed-drop-in",
    "plugin",
    "marketplace-manifest",
    "personal-skill",
    "personal-command",
    "personal-agent",
    "enterprise-skill",
    "enterprise-command",
    "enterprise-agent",
];
/// `direct_allow_policy` が受ける設定の source の種類。
const HELD_SOURCE_KINDS: [&str; 4] = ["user", "cache", "managed", "managed-drop-in"];

fn equals(text: &[u32], other: &str) -> bool {
    text.iter().copied().eq(other.chars().map(u32::from))
}

/// `text in names`。
fn listed(text: &[u32], names: &[&str]) -> bool {
    names.iter().any(|name| equals(text, name))
}

fn count(text: &[u32], c: u32) -> usize {
    text.iter().filter(|&&x| x == c).count()
}

/// `spec.split(':', 1)[0].strip()`。
fn field_name(spec: &[u32]) -> &[u32] {
    strip(spec.split(|&c| c == 0x3a).next().unwrap_or(&[]))
}

/// 規則の名前の先頭の文字 `[A-Za-z]`。
pub fn name_start(c: u32) -> bool {
    matches!(c, 0x41..=0x5a | 0x61..=0x7a)
}

/// 規則の名前の 2 文字目からの文字 `[A-Za-z0-9_-]`。
pub fn name_part(c: u32) -> bool {
    name_start(c) || matches!(c, 0x30..=0x39 | 0x5f | 0x2d)
}

/// `BASH_WORD` の文字 `[A-Za-z0-9_./:=@%+,~-]`。
pub fn bash_word_char(c: u32) -> bool {
    name_part(c)
        || matches!(
            c,
            0x2e | 0x2f | 0x3a | 0x3d | 0x40 | 0x25 | 0x2b | 0x2c | 0x7e
        )
}

/// `[A-Za-z][A-Za-z0-9_-]*` が先頭から当たる長さ(当たらなければ 0)。
fn name_length(text: &[u32]) -> usize {
    if !text.first().is_some_and(|&c| name_start(c)) {
        return 0;
    }
    text.iter()
        .position(|&c| !name_part(c))
        .unwrap_or(text.len())
}

/// `RULE.fullmatch(rule)`: 名前と、括弧があればその中身。
fn rule_parts(rule: &[u32]) -> Option<(&[u32], Option<&[u32]>)> {
    let length = name_length(rule);
    if length == 0 {
        return None;
    }
    let (name, rest) = rule.split_at(length);
    match rest {
        [] => Some((name, None)),
        [0x28, inner @ .., 0x29] => Some((name, Some(inner))),
        _ => None,
    }
}

// ---------------------------------------------------------------- 直接の許可の規則の検査

/// 理由の文に入れてよい種類の名前(一覧に無ければ `component`)。
fn source_kind(kind: &[u32]) -> &'static str {
    ALLOW_SOURCE_KINDS
        .into_iter()
        .find(|name| equals(kind, name))
        .unwrap_or("component")
}

/// `validate_direct_allow_rules(rules, source_kind)`。
pub fn validate_direct_allow_rules(rules: &PyValue, kind: &[u32]) -> Result<Vec<Cps>, Refusal> {
    let kind = source_kind(kind);
    let texts: Option<Vec<Cps>> = rules.as_list().and_then(|items| {
        items
            .iter()
            .map(|item| item.as_str().map(|text| text.as_codepoints().to_vec()))
            .collect()
    });
    let Some(texts) = texts else {
        return Err(dangerous(kind));
    };
    check_direct_rules(&texts, kind)?;
    Ok(texts)
}

/// 旧版の `validate_direct_allow_rules` の中の `stop()`。
fn dangerous(kind: &'static str) -> Refusal {
    Refusal::UnclearKind(kind, "直接 allow の規則が危険か、形を確定できない")
}

fn check_direct_rules(rules: &[Cps], kind: &'static str) -> Result<(), Refusal> {
    for rule in rules {
        let lead = rule
            .iter()
            .position(|&c| !is_space(c))
            .unwrap_or(rule.len());
        let head = &rule[lead..];
        let head = &head[..name_length(head)];
        let Some((_, fields)) = FILE_INPUT_FIELDS
            .iter()
            .find(|(tool, _)| equals(head, tool))
        else {
            continue;
        };
        let parts = rule_parts(rule);
        let Some((_, spec)) = parts else {
            return Err(dangerous(kind));
        };
        if strip(rule).len() != rule.len() || count(rule, 0x28) != 1 || count(rule, 0x29) != 1 {
            return Err(dangerous(kind));
        }
        let spec = spec.unwrap_or(&[]);
        if spec.is_empty()
            || equals(spec, "*")
            || strip(spec).len() != spec.len()
            || rule
                .iter()
                .any(|&c| (is_space(c) && c != 0x20) || c < 32 || c == 127)
        {
            return Err(dangerous(kind));
        }
        if spec.contains(&0x3a) && listed(field_name(spec), fields) {
            return Err(dangerous(kind));
        }
    }
    Ok(())
}

/// `permission_allow(settings, kind)`。
pub fn permission_allow(settings: &PyValue, kind: &[u32]) -> Result<Vec<Cps>, Refusal> {
    let unclear = || Refusal::UnclearKind(source_kind(kind), "permissions の形を確定できない");
    let settings = settings.as_dict().ok_or_else(unclear)?;
    let Some(permissions) = settings.get_str("permissions") else {
        return Ok(Vec::new());
    };
    match permissions.as_dict().ok_or_else(unclear)?.get_str("allow") {
        Some(rules) => validate_direct_allow_rules(rules, kind),
        None => Ok(Vec::new()),
    }
}

/// `sha256(json.dumps(rules, ensure_ascii=True, separators=(',', ':')).encode())`。
fn rules_digest(rules: &[Cps]) -> String {
    let list = PyValue::List(rules.iter().map(|rule| PyValue::Str(text(rule))).collect());
    let json: String = dumps(&list, DumpOptions::HOST, ctx(4))
        .expect("文字列だけの浅い列は書き出せる")
        .into_iter()
        .filter_map(char::from_u32)
        .collect();
    sha256_hex(json.as_bytes())
}

fn text(rule: &[u32]) -> CodepointString {
    CodepointString::try_from_codepoints(rule.to_vec()).expect("文字番号の範囲の中")
}

/// `direct_allow_policy` の結果。
#[derive(Clone, Debug)]
pub struct DirectAllow {
    /// 証明に置く要約(`version`・`cli_sha256`・`sources`。この並び)。規則の値は入れない。
    pub binding: PyDict,
    /// 引数の規則と、利用者の設定の規則(この並び)。
    pub allow: Vec<Cps>,
}

/// `direct_allow_policy(settings, allowed_tools)`。
pub fn direct_allow_policy(
    settings: &PyDict,
    allowed_tools: &[Cps],
) -> Result<DirectAllow, Refusal> {
    const SHAPE: Refusal = Refusal::Stop("host-settings の許可 source の形が違う");
    let mut cli = Vec::new();
    for value in allowed_tools {
        cli.extend(split_both(value).map_err(|_| {
            Refusal::UnclearKind("cli", "--allowed-tools の値の切り方を確定できない")
        })?);
    }
    check_direct_rules(&cli, "cli")?;
    let sources = settings
        .get_str("permission_sources")
        .and_then(PyValue::as_list)
        .filter(|sources| !sources.is_empty())
        .ok_or(Refusal::Stop(
            "host-settings の許可 source が保持されていない",
        ))?;
    let (mut seen, mut held, mut user) = (HashSet::new(), Vec::new(), Vec::new());
    let mut users = 0;
    for source in sources {
        let source = source
            .as_dict()
            .filter(|source| source.len() == 4)
            .ok_or(SHAPE)?;
        let field = |name| source.get_str(name).ok_or(SHAPE);
        let (kind, identity) = (field("kind")?, field("source")?);
        let (present, settings) = (field("present")?, field("settings")?);
        let kind = kind.as_str().ok_or(SHAPE)?.as_codepoints();
        let PyValue::Bool(present) = *present else {
            return Err(SHAPE);
        };
        let identity = identity.as_str().ok_or(SHAPE)?.as_codepoints();
        if !listed(kind, &HELD_SOURCE_KINDS) || !is_hex64(identity) || !seen.insert(identity) {
            return Err(SHAPE);
        }
        if !present && !matches!(settings, PyValue::None) {
            return Err(Refusal::Stop("host-settings の許可 source の不在が違う"));
        }
        let rules = if present {
            permission_allow(settings, kind)?
        } else {
            Vec::new()
        };
        let digest = rules_digest(&rules);
        if equals(kind, "user") {
            users += 1;
            user.extend(rules);
        }
        held.push((kind, identity, present, digest));
    }
    if users != 1 {
        return Err(Refusal::Stop("host-settings の利用者 source が一意でない"));
    }
    held.sort_by(|a, b| (a.0, a.1).cmp(&(b.0, b.1)));
    let sources = held
        .into_iter()
        .map(|(kind, identity, present, digest)| {
            let mut row = PyDict::new();
            row.insert_str("kind", PyValue::Str(text(kind)));
            row.insert_str("source", PyValue::Str(text(identity)));
            row.insert_str("present", PyValue::Bool(present));
            row.insert_str("allow_sha256", PyValue::from(digest.as_str()));
            PyValue::Dict(row)
        })
        .collect();
    let mut binding = PyDict::new();
    binding.insert_str("version", PyValue::from(ALLOW_RULE_VERSION));
    binding.insert_str("cli_sha256", PyValue::from(rules_digest(&cli).as_str()));
    binding.insert_str("sources", PyValue::List(sources));
    cli.extend(user);
    Ok(DirectAllow {
        binding,
        allow: cli,
    })
}

// ---------------------------------------------------------------- 規則の形と判定

/// `known_tool(tool)`。
pub fn known_tool(tool: &[u32]) -> bool {
    listed(tool, &KNOWN_TOOLS) || is_mcp_tool(tool)
}

/// `MCP_TOOL.fullmatch(tool)`: `mcp__[A-Za-z0-9_-]+__[A-Za-z0-9_-]+`。
fn is_mcp_tool(tool: &[u32]) -> bool {
    let prefix = cps("mcp__");
    let Some(rest) = tool.strip_prefix(prefix.as_slice()) else {
        return false;
    };
    // 区切りの `__` の前と後ろに 1 文字以上あればよい(区切りの文字は、名前の文字でもある)。
    rest.iter().all(|&c| name_part(c))
        && rest.len() >= 4
        && rest[1..rest.len() - 1]
            .windows(2)
            .any(|pair| pair == [0x5f, 0x5f])
}

/// `parse_rule` の結果。名前はどれも既知の道具。
#[derive(Clone, Debug, Eq, Hash, PartialEq)]
pub enum Rule {
    /// 解釈しない字面。
    Unknown(Cps),
    /// シェルの全体。
    All(Cps),
    /// シェルの、決まった 1 つの文。
    Exact(Cps, Cps),
    /// シェルの、決まった頭で始まる文。
    Prefix(Cps, Cps),
    /// 道具の全体。
    Tool(Cps),
    /// 範囲を指定した道具。
    Scoped(Cps, Cps),
}

/// `parse_rule(rule)`。
pub fn parse_rule(rule: &[u32]) -> Rule {
    let unknown = || Rule::Unknown(rule.to_vec());
    if rule.is_empty()
        || strip(rule).len() != rule.len()
        || rule.contains(&0x24)
        || count(rule, 0x28) > 1
        || count(rule, 0x29) > 1
    {
        return unknown();
    }
    let Some((tool, spec)) = rule_parts(rule).filter(|(tool, _)| known_tool(tool)) else {
        return unknown();
    };
    let name = tool.to_vec();
    if !listed(tool, &SHELL_TOOLS) {
        return match spec {
            None => Rule::Tool(name),
            // 単独の / で始まる指定は、定義した場所で起点が変わる。
            Some([] | [0x2f]) => unknown(),
            Some([0x2f, second, ..]) if *second != 0x2f => unknown(),
            Some(spec) => Rule::Scoped(name, spec.to_vec()),
        };
    }
    let Some(spec) = spec.filter(|spec| !equals(spec, "*")) else {
        return Rule::All(name);
    };
    if spec.is_empty() || spec != split_whitespace(spec).join(&0x20) {
        return unknown();
    }
    let (head, prefix) = match spec {
        [head @ .., 0x3a | 0x20, 0x2a] => (head, true),
        _ => (spec, false),
    };
    let words: Vec<&[u32]> = head.split(|&c| c == 0x20).collect();
    if head.is_empty()
        || strip(head).len() != head.len()
        || !words
            .iter()
            .all(|word| !word.is_empty() && word.iter().all(|&c| bash_word_char(c)))
        || listed(words[0], &BASH_SPECIAL_HEADS)
        || words[0].contains(&0x3d)
        || listed(field_name(spec), &SHELL_INPUT_FIELDS)
    {
        return unknown();
    }
    if prefix {
        Rule::Prefix(name, head.to_vec())
    } else {
        Rule::Exact(name, head.to_vec())
    }
}

/// `word_prefix(text, prefix)`。
pub fn word_prefix(text: &[u32], prefix: &[u32]) -> bool {
    text.strip_prefix(prefix)
        .is_some_and(|rest| rest.first().is_none_or(|&c| c == 0x20))
}

/// `effective_allow(allow_rules, classifier)`: 包含の根拠に使う規則(解析した形)と、字面の一致に使う集合。
pub fn effective_allow(allow_rules: &[Cps], classifier: bool) -> (Vec<Rule>, HashSet<Cps>) {
    let (mut parsed, mut raw) = (Vec::new(), HashSet::new());
    for text in allow_rules {
        let rule = parse_rule(text);
        let dropped = match &rule {
            Rule::Unknown(text) => SHELL_TOOLS.iter().any(|tool| text.starts_with(&cps(tool))),
            Rule::All(tool)
            | Rule::Exact(tool, _)
            | Rule::Prefix(tool, _)
            | Rule::Tool(tool)
            | Rule::Scoped(tool, _) => {
                listed(tool, &SHELL_TOOLS) || listed(tool, &CLASSIFIER_DROPPED_TOOLS)
            }
        };
        if classifier && dropped {
            continue;
        }
        if matches!(rule, Rule::Scoped(..)) {
            raw.insert(text.clone());
        }
        parsed.push(rule);
    }
    (parsed, raw)
}

/// `covered(rule, allow_rules, classifier)`。
pub fn covered(rule: &[u32], allow_rules: &[Cps], classifier: bool) -> bool {
    let (parsed, raw) = effective_allow(allow_rules, classifier);
    covered_by(rule, &parsed, &raw)
}

fn covered_by(rule: &[u32], parsed: &[Rule], raw: &HashSet<Cps>) -> bool {
    let kind = parse_rule(rule);
    match &kind {
        Rule::Unknown(_) | Rule::All(_) => false,
        Rule::Tool(_) => parsed.contains(&kind),
        Rule::Scoped(tool, _) => parsed.contains(&Rule::Tool(tool.clone())) || raw.contains(rule),
        Rule::Exact(tool, _) => parsed.contains(&Rule::All(tool.clone())) || parsed.contains(&kind),
        Rule::Prefix(tool, head) => {
            parsed.contains(&Rule::All(tool.clone()))
                || parsed.iter().any(|allowed| {
                    matches!(allowed, Rule::Prefix(name, prefix)
                        if name == tool && word_prefix(head, prefix))
                })
        }
    }
}

/// `judge_rules(rules, allow_rules, classifier)`: 許可リストより広い規則の列。
pub fn judge_rules(
    rules: &[Cps],
    allow_rules: &[Cps],
    classifier: bool,
) -> Result<Vec<Cps>, Refusal> {
    let mut seen = HashSet::new();
    for rule in rules {
        // 旧版は字面も見るが、字面が同じなら解析した形も同じ。
        if !seen.insert(parse_rule(rule)) {
            return Err(Refusal::Unclear("同じ規則が重複している"));
        }
    }
    let (parsed, raw) = effective_allow(allow_rules, classifier);
    Ok(rules
        .iter()
        .filter(|rule| !covered_by(rule, &parsed, &raw))
        .cloned()
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;

    fn list(items: &[&str]) -> Vec<Cps> {
        items.iter().map(|item| cps(item)).collect()
    }
    fn wider(rules: &[&str], allow: &[&str], classifier: bool) -> Vec<String> {
        judge_rules(&list(rules), &list(allow), classifier)
            .unwrap()
            .iter()
            .map(|rule| to_string(rule))
            .collect()
    }
    fn dict(items: Vec<(&str, PyValue)>) -> PyValue {
        let mut dict = PyDict::new();
        for (key, value) in items {
            dict.insert_str(key, value);
        }
        PyValue::Dict(dict)
    }
    fn source(kind: &str, id: char, allow: &[&str]) -> PyValue {
        let allow = allow.iter().map(|&rule| PyValue::from(rule)).collect();
        dict(vec![
            ("kind", kind.into()),
            ("source", id.to_string().repeat(64).as_str().into()),
            ("present", true.into()),
            (
                "settings",
                dict(vec![(
                    "permissions",
                    dict(vec![("allow", PyValue::List(allow))]),
                )]),
            ),
        ])
    }
    fn policy(sources: Vec<PyValue>, tools: &[&str]) -> Result<DirectAllow, Refusal> {
        let PyValue::Dict(settings) = dict(vec![("permission_sources", PyValue::List(sources))])
        else {
            unreachable!()
        };
        direct_allow_policy(&settings, &list(tools))
    }

    #[test]
    fn rules_are_split_into_the_legacy_shapes() {
        let (bash, read) = (cps("Bash"), cps("Read"));
        for (text, expected) in [
            ("Bash", Rule::All(bash.clone())),
            ("Bash(*)", Rule::All(bash.clone())),
            ("Bash(git add)", Rule::Exact(bash.clone(), cps("git add"))),
            ("Bash(git:*)", Rule::Prefix(bash.clone(), cps("git"))),
            ("Bash(git *)", Rule::Prefix(bash, cps("git"))),
            ("Read", Rule::Tool(read.clone())),
            ("Read(//x)", Rule::Scoped(read.clone(), cps("//x"))),
            ("mcp__a__b", Rule::Tool(cps("mcp__a__b"))),
        ] {
            assert_eq!(parse_rule(&cps(text)), expected, "{text}");
        }
        for text in [
            "",
            " Read",
            "Read()",
            "Read(/x)",
            "Read(/)",
            "Read($X)",
            "Agent",
            "mcp__a",
            "mcp____a",
            "Bash(a  b)",
            "Bash(find .)",
            "Bash(a=b c)",
            "Bash(timeout:5)",
            "Bash(a;b)",
            "Bash(:*)",
            "Read(a(b))",
        ] {
            assert_eq!(parse_rule(&cps(text)), Rule::Unknown(cps(text)), "{text}");
        }
    }

    #[test]
    fn only_equal_or_narrower_rules_are_covered() {
        let allow = [
            "Bash(git *)",
            "Bash(git status)",
            "Read",
            "Edit(src/**)",
            "Monitor",
        ];
        let asked = [
            "Bash(git add *)",
            "Bash(git status)",
            "Read(x)",
            "Edit(src/**)",
            "Monitor",
            "Bash(gitk *)",
            "Bash(git log)",
            "Bash",
            "Edit",
        ];
        assert_eq!(
            wider(&asked, &allow, false),
            ["Bash(gitk *)", "Bash(git log)", "Bash", "Edit"]
        );
        assert_eq!(
            wider(&asked, &allow, true),
            [
                "Bash(git add *)",
                "Bash(git status)",
                "Monitor",
                "Bash(gitk *)",
                "Bash(git log)",
                "Bash",
                "Edit"
            ]
        );
        assert_eq!(wider(&["Bash", "Bash(git x)"], &["Bash"], false), ["Bash"]);
        assert_eq!(
            judge_rules(&list(&["Bash(a:*)", "Bash(a *)"]), &[], false),
            Err(Refusal::Unclear("同じ規則が重複している"))
        );
    }

    #[test]
    fn direct_rules_refuse_with_a_known_kind_only() {
        let text = "直接 allow の規則が危険か、形を確定できない";
        let check = |rule: &str, kind: &str| {
            validate_direct_allow_rules(&PyValue::List(vec![rule.into()]), &cps(kind)).map(|_| ())
        };
        for rule in [
            "Read",
            "Read(*)",
            " Read(x)",
            "Grep(path:x)",
            "Edit( x)",
            "Write(a\tb)",
        ] {
            assert_eq!(
                check(rule, "cli"),
                Err(Refusal::UnclearKind("cli", text)),
                "{rule}"
            );
            assert_eq!(
                check(rule, "secret"),
                Err(Refusal::UnclearKind("component", text))
            );
        }
        for rule in ["Read(x)", "Read(a:b)", "Bash", "Agent(", "WebFetch"] {
            assert_eq!(check(rule, "cli"), Ok(()), "{rule}");
        }
        assert!(validate_direct_allow_rules(&PyValue::None, &cps("cli")).is_err());
    }

    #[test]
    fn the_policy_holds_digests_and_the_order() {
        let result = policy(
            vec![
                source("user", 'b', &["Bash(x)"]),
                source("cache", 'c', &[]),
                source("cache", 'a', &["Skill"]),
            ],
            &["Bash(git *), Read(y)"],
        )
        .unwrap();
        assert_eq!(result.allow, list(&["Bash(git *)", "Read(y)", "Bash(x)"]));
        let json =
            to_string(&dumps(&PyValue::Dict(result.binding), DumpOptions::HOST, ctx(1)).unwrap());
        let digest = |text: &str| sha256_hex(text.as_bytes());
        let row = |kind: &str, id: &str, rules: &str| {
            format!(
                r#"{{"kind":"{kind}","source":"{}","present":true,"allow_sha256":"{}"}}"#,
                id.repeat(64),
                digest(rules)
            )
        };
        assert_eq!(
            json,
            format!(
                r#"{{"version":1,"cli_sha256":"{}","sources":[{},{},{}]}}"#,
                digest(r#"["Bash(git *)","Read(y)"]"#),
                row("cache", "a", r#"["Skill"]"#),
                row("cache", "c", "[]"),
                row("user", "b", r#"["Bash(x)"]"#)
            )
        );
        // 単独のサロゲートは `\udXXX` の字面で要約に入る。
        assert_eq!(rules_digest(&[vec![0xd800]]), digest("[\"\\ud800\"]"));
    }

    #[test]
    fn the_policy_checks_in_the_legacy_order() {
        let reason = |sources, tools: &[&str]| policy(sources, tools).unwrap_err().message();
        let user = || source("user", 'a', &[]);
        assert_eq!(
            reason(vec![], &["Read", "((a) b"]),
            "kind=cli: --allowed-tools の値の切り方を確定できない"
        );
        assert_eq!(
            reason(vec![], &["Read"]),
            "kind=cli: 直接 allow の規則が危険か、形を確定できない"
        );
        assert_eq!(
            reason(vec![], &[]),
            "host-settings の許可 source が保持されていない"
        );
        assert_eq!(
            reason(vec![user(), user()], &[]),
            "host-settings の許可 source の形が違う"
        );
        assert_eq!(
            reason(vec![user(), source("managed", 'b', &["Read"])], &[]),
            "kind=managed: 直接 allow の規則が危険か、形を確定できない"
        );
        assert_eq!(
            reason(vec![user(), source("user", 'b', &[])], &[]),
            "host-settings の利用者 source が一意でない"
        );
    }
}
