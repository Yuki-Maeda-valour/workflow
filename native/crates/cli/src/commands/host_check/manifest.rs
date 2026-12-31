//! 参照とマニフェスト(plugin の設定のファイル)の検査(`host-check.py`:1085-1131・:1374-1385・:1719-1758・
//! :1797-1884・:1964-1966・:1983-2018)。
//!
//! - どれも、中身を実行・展開せず、控えから読み出した部品([`Component`])の間だけで参照を解く。
//! - 値の比べ方は Python の `==` に合わせる(`value in (None, {}, [], '')` に `0`・`false` は入らない)。
//! - `depth` は、呼ぶ側のフレームの深さ。入れ子の深い JSON と、長い参照の連なりは、深い所でこれらの関数へ入る。旧版は
//!   Python の呼び出しの深さの上限(1000)で `RecursionError` になり、文は、最初に上限を超えた呼び出しの種類で変わる。
//!   だから、旧版の呼び出しのうち、それまでより深くなる物を順に確かめる(同じか浅い物は、結果に効かないので省く)。
use super::held::Component;
use super::py::{self, ctx};
use super::refuse::Refuse;
use super::unicode13;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{
    Call, DumpOptions, Encoding, decode_json_bytes, detect_encoding, dumps, enter_call,
};
use crate::commands::environment_guard::pyops::{as_text, ends_with, get_attr_dict, starts_with};
use crate::commands::environment_guard::pystr::{cps, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};

/// `MANIFEST_SUFFIX`。
pub const MANIFEST_SUFFIX: &str = "/.claude-plugin/plugin.json";
/// plugin の root の直下のマニフェストの相対パス。
pub const MANIFEST_RELATIVE: &str = ".claude-plugin/plugin.json";

/// `WORKFLOW_PLUGIN_NAME`。
pub const WORKFLOW_PLUGIN_NAME: &str = "dev-workflow";
/// `WORKFLOW_HOOKS_DIR`。
pub const WORKFLOW_HOOKS_DIR: &str = "hooks/";
/// `WORKFLOW_HOOKS_RELATIVE`。
pub const WORKFLOW_HOOKS_RELATIVE: &str = "hooks/hooks.json";
/// `WORKFLOW_HOOKS_JSON`。旧版の値と `plugins/dev-workflow/hooks/hooks.json` の両方と、バイトで同じにする。
pub const WORKFLOW_HOOKS_JSON: &str = r#"{
	"description": "dev-workflow が使う道具の版を、プラグインを入れた後と版を上げた後の最初の起動で確かめて知らせる(止めない)",
	"hooks": {
		"SessionStart": [
			{
				"hooks": [
					{
						"type": "command",
						"command": "sh \"${CLAUDE_PLUGIN_ROOT}/hooks/tool-versions.sh\" --session-start",
						"timeout": 30
					}
				]
			}
		]
	}
}
"#;

fn frame(depth: usize) -> Result<(), PyException> {
    enter_call(depth, Call::Frame)
}

/// C の関数・メソッド・型の呼び出し。
fn native(depth: usize) -> Result<(), PyException> {
    enter_call(depth, Call::Native)
}

fn compare(depth: usize) -> Result<(), PyException> {
    enter_call(depth, Call::Comparison)
}

// ---------------------------------------------------------------- JSON

/// `strict_json` の見出しと、その 2 つの理由の文。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Label {
    pub name: &'static str,
    duplicate: &'static str,
    unreadable: &'static str,
}

macro_rules! label {
    ($name:literal) => {
        Label {
            name: $name,
            duplicate: concat!($name, " の JSON の鍵が重複している"),
            unreadable: concat!($name, " を JSON として読めない"),
        }
    };
}

impl Label {
    pub const PLUGIN_JSON: Self = label!("plugin.json");
    pub const HOOKS_JSON: Self = label!("hooks.json");
    pub const MARKETPLACE_JSON: Self = label!("marketplace.json");
    pub const COMPONENT_MANIFEST: Self = label!("component manifest");
    pub const COMPONENT_HOOKS: Self = label!("component hooks");
    pub const PLUGIN_MCP: Self = label!("plugin MCP");
    pub const SKILL_FOLDER_PLUGIN: Self = label!("skill-folder plugin");
    pub const INIT: Self = label!("init");
    pub const SUPERVISOR: Self = label!("supervisor");
    pub const ALL: [Self; 9] = [
        Self::PLUGIN_JSON,
        Self::HOOKS_JSON,
        Self::MARKETPLACE_JSON,
        Self::COMPONENT_MANIFEST,
        Self::COMPONENT_HOOKS,
        Self::PLUGIN_MCP,
        Self::SKILL_FOLDER_PLUGIN,
        Self::INIT,
        Self::SUPERVISOR,
    ];
}

thread_local! {
    /// この処理で、既に 1 回使った符号化の名前。
    static USED_CODECS: RefCell<HashSet<&'static str>> = RefCell::new(HashSet::new());
}

/// `json.detect_encoding` が選ぶ符号化のうち、CPython が中で済ませず、`encodings` のモジュールを使う物の名前。
fn codec_module(raw: &[u8]) -> Option<&'static str> {
    match detect_encoding(raw) {
        Encoding::Utf8 | Encoding::Utf16 | Encoding::Utf32 => None,
        Encoding::Utf8Sig => Some("utf-8-sig"),
        Encoding::Utf16Le => Some("utf-16-le"),
        Encoding::Utf16Be => Some("utf-16-be"),
        Encoding::Utf32Le => Some("utf-32-le"),
        Encoding::Utf32Be => Some("utf-32-be"),
    }
}

/// 控えの JSON を読んだ後に呼ぶ。同じ符号化のモジュールは、もう読み込まれている。
pub fn note_codec(raw: &[u8]) {
    if let Some(codec) = codec_module(raw) {
        USED_CODECS.with_borrow_mut(|used| used.insert(codec));
    }
}

/// `encodings` のモジュールを使う符号化の、復号の中の呼び出し。初めての符号化は、モジュールの読み込みで深くなる。
/// `depth` は `strict_json` を呼ぶフレームの深さ。深さの数は、本家の CPython 3.10.11 で測った。
fn codec_calls(raw: &[u8], depth: usize) -> Result<(), PyException> {
    // `loads` と `detect_encoding` の呼び出しは、`json.loads` の側が数える。
    let Some(codec) = codec_module(raw).filter(|_| enter_call(depth + 4, Call::Native).is_ok())
    else {
        return Ok(());
    };
    if !USED_CODECS.with_borrow(|used| used.contains(codec)) {
        for (offset, call) in (5..).zip([
            Call::Native,
            Call::Native,
            Call::Native,
            Call::Frame,
            Call::Native,
            Call::Frame,
            Call::Native,
            Call::InstanceCheck,
            Call::Native,
            Call::Native,
            Call::Native,
            Call::Frame,
            Call::Native,
        ]) {
            enter_call(depth + offset, call)?;
        }
    }
    // 2 回目からは、復号の関数の呼び出しと、誤りの例外の作成だけ。その失敗は、符号化の名前つきの文に包まれる。
    let call = if codec == "utf-8-sig" {
        Call::Comparison
    } else {
        Call::Native
    };
    let mut result = enter_call(depth + 5, call);
    // `surrogatepass` が通す単独のサロゲートでも、誤りの例外は作られる。
    let has_error = || {
        decode_json_bytes(raw).map_or(true, |text| {
            text.iter().any(|code| (0xd800..0xe000).contains(code))
        })
    };
    if result.is_ok() && enter_call(depth + 6, Call::Native).is_err() && has_error() {
        result = enter_call(depth + 6, Call::Native);
    }
    result.map_err(|error| {
        let message = to_string(error.message.as_codepoints());
        PyException::new(
            "RecursionError",
            &format!("decoding with '{codec}' codec failed (RecursionError: {message})"),
        )
    })?;
    note_codec(raw);
    Ok(())
}

/// 旧版の `strict_json(raw, label)`。名前の重複と、読めない JSON は `Unclear`。深さの超過は `RecursionError`。
pub fn strict_json(raw: &[u8], label: Label, depth: usize) -> Result<PyValue, Refuse> {
    codec_calls(raw, depth)?;
    py::strict_json(raw, label.duplicate, label.unreadable, depth).map_err(|error| {
        // `py::strict_json` が `Stop` で返すのは、旧版の `Unclear` の 2 つだけ。
        if error.is_stop() {
            Refuse::Unclear(error.message)
        } else {
            error.into()
        }
    })
}

/// `value in (None, {}, [], '')`。`frame` は、比べるフレームの深さ。
fn is_blank(value: &PyValue, frame: usize) -> Result<bool, PyException> {
    if matches!(value, PyValue::None) {
        // 同じ物なので、比較を呼ばない。
        return Ok(true);
    }
    compare(frame + 1)?;
    Ok(match value {
        PyValue::Dict(dict) => dict.is_empty(),
        PyValue::List(items) => items.is_empty(),
        PyValue::Str(text) => text.as_codepoints().is_empty(),
        _ => false,
    })
}

/// `value in (None, {}, [], {'hooks': {}}, {'hooks': []})`(空の hooks の宣言だけのファイル)。
/// 呼ぶ所は、どれも `strict_json` が先にここより深い所まで通っているので、深さを数えない。
pub fn is_empty_hooks_file(value: &PyValue) -> bool {
    let empty = |value: &PyValue| match value {
        PyValue::Dict(dict) => dict.is_empty(),
        PyValue::List(items) => items.is_empty(),
        _ => false,
    };
    matches!(value, PyValue::None)
        || empty(value)
        || value
            .as_dict()
            .is_some_and(|dict| dict.len() == 1 && dict.get_str("hooks").is_some_and(empty))
}

// ---------------------------------------------------------------- 名前とパス

const CAPITAL_SIGMA: u32 = 0x3a3;
const SMALL_SIGMA: u32 = 0x3c3;
const FINAL_SIGMA: u32 = 0x3c2;

/// `str.lower()`(CPython 3.10.11・Unicode 13.0.0。例: U+212A は `k`、U+0130 は `i` と U+0307)。
pub fn lower(text: &[u32]) -> Vec<u32> {
    let mut out = Vec::with_capacity(text.len());
    for (index, &code) in text.iter().enumerate() {
        if code == CAPITAL_SIGMA {
            out.push(if is_final_sigma(text, index) {
                FINAL_SIGMA
            } else {
                SMALL_SIGMA
            });
        } else {
            unicode13::push_full_lower(code, &mut out);
        }
    }
    out
}

/// 語末のシグマか(CPython の `handle_capital_sigma`)。
fn is_final_sigma(text: &[u32], index: usize) -> bool {
    let near = |code: Option<&u32>| code.is_some_and(|&code| unicode13::cased(code));
    let skip = |code: &&u32| !unicode13::case_ignorable(**code);
    near(text[..index].iter().rev().find(skip)) && !near(text[index + 1..].iter().find(skip))
}

/// 旧版の `normalized_yaml_key(value)`(`-` と `_` を除いて小文字にする)。
pub fn normalized_yaml_key(value: &[u32], depth: usize) -> Result<Vec<u32>, PyException> {
    // `normalized_yaml_key`・`re.sub`・`re._compile` のフレームと、`isinstance(flags, RegexFlag)`(列挙の型の
    // `__instancecheck__` を呼ぶ)。この形の正規表現は、浅い所で 1 回使った後なので、作り直しは起きない。
    frame(depth + 1)?;
    frame(depth + 2)?;
    frame(depth + 3)?;
    native(depth + 4)?;
    enter_call(depth + 5, Call::InstanceCheck)?;
    native(depth + 6)?;
    Ok(squeezed_key(value))
}

/// [`normalized_yaml_key`] の結果(深さを数えない。いつも浅い所で使う側のため)。
pub fn squeezed_key(value: &[u32]) -> Vec<u32> {
    let kept: Vec<u32> = value
        .iter()
        .copied()
        .filter(|&c| c != 0x2d && c != 0x5f)
        .collect();
    lower(&kept)
}

/// 旧版の `manifest_paths_ok(value)`: 文字列か文字列の列で、どれも installPath の中の相対パスか。
pub fn manifest_paths_ok(value: &PyValue, depth: usize) -> Result<bool, PyException> {
    frame(depth + 1)?;
    native(depth + 2)?;
    let paths = match value {
        PyValue::Str(_) => std::slice::from_ref(value),
        PyValue::List(items) => items.as_slice(),
        _ => return Ok(false),
    };
    // `all(生成式)` の中のフレームと、その中の呼び出し。
    frame(depth + 3)?;
    if !paths.is_empty() {
        native(depth + 4)?;
    }
    Ok(paths.iter().all(|path| {
        as_text(path).is_some_and(|path| {
            !path.is_empty()
                && path[0] != 0x2f
                && !path.contains(&0x5c)
                && !path.contains(&0)
                && !path.split(|&c| c == 0x2f).any(|part| part == [0x2e, 0x2e])
        })
    }))
}

/// 先頭の `./` を、無くなるまで外す。
pub fn without_dot_slash(mut path: &[u32]) -> &[u32] {
    while starts_with(path, "./") {
        path = &path[2..];
    }
    path
}

/// 末尾の `/` を、無くなるまで外す。
pub fn without_slashes(mut path: &[u32]) -> &[u32] {
    while let [rest @ .., 0x2f] = path {
        path = rest;
    }
    path
}

/// 旧版の `held_reference(components, root, source, directory)`。
pub fn held_reference<'a>(
    components: &'a [Component],
    root: &[u32],
    source: &PyValue,
    directory: bool,
    depth: usize,
) -> Result<Vec<&'a Component>, Refuse> {
    frame(depth + 1)?;
    native(depth + 2)?;
    let source = match as_text(source) {
        Some(text) if manifest_paths_ok(source, depth + 1)? => text,
        _ => return Err(Refuse::unclear("component の参照が root 内相対パスでない")),
    };
    let relative = without_slashes(without_dot_slash(source));
    let below = [relative, &[0x2f]].concat();
    let matches: Vec<&Component> = components
        .iter()
        .filter(|item| {
            item.root == root
                && (item.relative == relative
                    || (directory && (relative.is_empty() || item.relative.starts_with(&below))))
        })
        .collect();
    if matches.is_empty()
        && !(directory
            && components.iter().any(|item| {
                item.root == root && item.held_directories.iter().any(|held| held == relative)
            }))
    {
        return Err(Refuse::unclear("component の参照先が保持されていない"));
    }
    Ok(matches)
}

/// マニフェストの相対パスから、`.claude-plugin/plugin.json` の長さだけ末尾を除いた物(plugin の root の位置)。
pub fn manifest_prefix(relative: &[u32]) -> &[u32] {
    &relative[..relative.len().saturating_sub(MANIFEST_RELATIVE.len())]
}

/// 旧版の `manifest_reference(item, components, ref)`。
pub fn manifest_reference<'a>(
    item: &Component,
    components: &'a [Component],
    reference: &PyValue,
    depth: usize,
) -> Result<Vec<&'a Component>, Refuse> {
    frame(depth + 1)?;
    native(depth + 2)?;
    let path = match as_text(reference) {
        Some(text) if manifest_paths_ok(reference, depth + 1)? => text,
        _ => {
            return Err(Refuse::unclear(
                "component manifest の参照が root 内相対パスでない",
            ));
        }
    };
    let joined = [manifest_prefix(&item.relative), without_dot_slash(path)].concat();
    let joined = crate::commands::environment_guard::pyops::text(joined);
    held_reference(components, &item.root, &joined, false, depth + 1)
}

// ---------------------------------------------------------------- マニフェストの検査

/// 旧版の `manifest_security(item, components)`: hooks と modules が空か、空の hooks だけのファイルを指すか。
pub fn manifest_security(
    item: &Component,
    components: &[Component],
    depth: usize,
) -> Result<(), Refuse> {
    frame(depth + 1)?;
    let data = strict_json(&item.raw, Label::COMPONENT_MANIFEST, depth + 1)?;
    if !matches!(data, PyValue::Dict(_)) {
        return Err(Refuse::unclear("component manifest が対応表でない"));
    }
    walk_manifest(item, components, &data, depth + 1)
}

/// `manifest_security` の中の `walk(value)`。
fn walk_manifest(
    item: &Component,
    components: &[Component],
    value: &PyValue,
    depth: usize,
) -> Result<(), Refuse> {
    frame(depth + 1)?;
    native(depth + 2)?;
    match value {
        PyValue::Dict(dict) => {
            for (key, child) in dict.iter() {
                let key = as_text(key).expect("JSON の名前は文字列");
                let name = normalized_yaml_key(key, depth + 1)?;
                if name == cps("hooks") {
                    manifest_hooks(item, components, child, depth + 1)?;
                } else if name == cps("modules") && !is_blank(child, depth + 1)? {
                    return Err(Refuse::unclear("component modules が空でない"));
                } else {
                    walk_manifest(item, components, child, depth + 1)?;
                }
            }
        }
        PyValue::List(items) => {
            for child in items {
                walk_manifest(item, components, child, depth + 1)?;
            }
        }
        _ => {}
    }
    Ok(())
}

/// `manifest_security` の中の `hooks(value)`。
fn manifest_hooks(
    item: &Component,
    components: &[Component],
    value: &PyValue,
    depth: usize,
) -> Result<(), Refuse> {
    frame(depth + 1)?;
    if is_blank(value, depth + 1)? {
        return Ok(());
    }
    native(depth + 2)?;
    let inline = || Refuse::unclear("component hooks に非空実行定義がある");
    let references = match value {
        PyValue::Str(_) => std::slice::from_ref(value),
        PyValue::List(items) => items.as_slice(),
        _ => return Err(inline()),
    };
    // `all(isinstance(ref, str) for ref in refs)`(空の列は、ここへ来ない)。
    frame(depth + 3)?;
    native(depth + 4)?;
    if !references.iter().all(PyValue::is_str) {
        return Err(inline());
    }
    for reference in references {
        let [held] = manifest_reference(item, components, reference, depth + 1)?[..] else {
            return Err(Refuse::unclear(
                "component hooks の参照を一意に解決できない",
            ));
        };
        let value = strict_json(&held.raw, Label::COMPONENT_HOOKS, depth + 1)?;
        if !is_empty_hooks_file(&value) {
            return Err(Refuse::unclear(
                "component hooks の参照先に非空実行定義がある",
            ));
        }
    }
    Ok(())
}

/// 旧版の `strict_plugin_mcp(components)`: MCP を動かさず、同じ root の保持済みの JSON の参照だけを調べる。
pub fn strict_plugin_mcp(components: &[Component], depth: usize) -> Result<(), Refuse> {
    frame(depth + 1)?;
    let mut manifests: Vec<Component> = components
        .iter()
        .filter(|item| {
            item.relative == cps(MANIFEST_RELATIVE) || ends_with(&item.relative, MANIFEST_SUFFIX)
        })
        .cloned()
        .collect();
    let mut covered: HashSet<&[u32]> = components
        .iter()
        .filter(|item| item.relative == cps(MANIFEST_RELATIVE))
        .map(|item| item.root.as_slice())
        .collect();
    // マニフェストの無い plugin も、既定の `.mcp.json` は同じ検査を通す。
    for item in components {
        if item.kind == cps("plugin") && covered.insert(&item.root) {
            manifests.push(Component {
                relative: cps(MANIFEST_RELATIVE),
                raw: b"{}".as_slice().into(),
                ..item.clone()
            });
        }
    }
    for item in &manifests {
        let data = strict_json(&item.raw, Label::PLUGIN_JSON, depth + 1)?;
        let mut check = McpCheck {
            item,
            components,
            seen: HashSet::new(),
        };
        // `data.get('mcpServers')`。マニフェストが対応表でなければ `AttributeError`。
        let declared = get_attr_dict(&data)?
            .get_str("mcpServers")
            .unwrap_or(&PyValue::None);
        check.refs(declared, depth + 1)?;
        let default = [manifest_prefix(&item.relative), &cps(".mcp.json")].concat();
        for part in components {
            if part.root == item.root && part.relative == default {
                let value = strict_json(&part.raw, Label::PLUGIN_MCP, depth + 1)?;
                check.refs(&value, depth + 1)?;
            }
        }
    }
    Ok(())
}

/// `strict_plugin_mcp` の中の `refs`・`reference` と、2 つが共有する `seen`。
struct McpCheck<'a> {
    item: &'a Component,
    components: &'a [Component],
    seen: HashSet<Vec<u32>>,
}

impl McpCheck<'_> {
    fn refs(&mut self, value: &PyValue, depth: usize) -> Result<(), Refuse> {
        frame(depth + 1)?;
        // `value in (None, {}, [])`。空の文字列は入らない(参照として読む)。
        if is_blank(value, depth + 1)? && !value.is_str() {
            return Ok(());
        }
        native(depth + 2)?;
        match value {
            PyValue::Str(_) => self.reference(value, depth + 1),
            PyValue::List(items) => {
                frame(depth + 3)?;
                native(depth + 4)?;
                if !items.iter().all(PyValue::is_str) {
                    return Err(Refuse::unclear("plugin MCP の形が違う"));
                }
                items
                    .iter()
                    .try_for_each(|item| self.reference(item, depth + 1))
            }
            PyValue::Dict(dict) => {
                if dict.len() == 1
                    && let Some(inner) = dict.get_str("mcpServers")
                {
                    return self.refs(inner, depth + 1);
                }
                for server in dict.values() {
                    let Some(server) = server.as_dict() else {
                        return Err(Refuse::unclear("plugin MCP の server が対応表でない"));
                    };
                    for key in ["source", "config"] {
                        if let Some(value) = server.get_str(key) {
                            self.reference(value, depth + 1)?;
                        }
                    }
                }
                Ok(())
            }
            _ => Err(Refuse::unclear("plugin MCP の形が違う")),
        }
    }

    fn reference(&mut self, reference: &PyValue, depth: usize) -> Result<(), Refuse> {
        frame(depth + 1)?;
        native(depth + 2)?;
        match as_text(reference) {
            Some(path) if starts_with(path, "./") && self.seen.insert(path.to_vec()) => {}
            _ => {
                return Err(Refuse::unclear(
                    "plugin MCP の参照が root 内相対でないか循環している",
                ));
            }
        }
        let [held] = manifest_reference(self.item, self.components, reference, depth + 1)?[..]
        else {
            return Err(Refuse::unclear("plugin MCP の参照先が一意でない"));
        };
        let value = strict_json(&held.raw, Label::PLUGIN_MCP, depth + 1)?;
        self.refs(&value, depth + 1)
    }
}

/// 旧版の `marketplace_security(component)`: 選んだ項目が、保持した一覧にちょうど 1 つ載っているか。
/// 使うのは `raw` と `entry` だけ。
pub fn marketplace_security(
    raw: &[u8],
    entry: Option<&PyValue>,
    depth: usize,
) -> Result<(), Refuse> {
    frame(depth + 1)?;
    let bad = || Refuse::unclear("選択 marketplace entry を解釈できない");
    let data = strict_json(raw, Label::MARKETPLACE_JSON, depth + 1)?;
    let plugins = data
        .as_dict()
        .and_then(|data| data.get_str("plugins"))
        .and_then(PyValue::as_list)
        .ok_or_else(bad)?;
    let selected = entry
        .and_then(PyValue::as_list)
        .filter(|selected| !selected.is_empty())
        .ok_or_else(bad)?;
    let mut selected_plugins: HashSet<&[u32]> = HashSet::new();
    for item in selected {
        let fields = item
            .as_dict()
            .filter(|item| item.len() == 2)
            .ok_or_else(bad)?;
        let (Some(plugin), Some(entry @ PyValue::Dict(entry_fields))) = (
            fields.get_str("plugin").and_then(as_text),
            fields.get_str("entry"),
        ) else {
            return Err(bad());
        };
        if !selected_plugins.insert(plugin) {
            return Err(bad());
        }
        let canonical = dumps(entry, DumpOptions::STATE, ctx(depth + 1))?;
        let mut matches = 0;
        for known in plugins {
            // 内包表記のフレームから `json.dumps` を呼ぶ(上より 1 段深い)。
            frame(depth + 2)?;
            if matches!(known, PyValue::Dict(_))
                && dumps(known, DumpOptions::STATE, ctx(depth + 2))? == canonical
            {
                matches += 1;
            }
        }
        if matches != 1 {
            return Err(Refuse::unclear("選択 marketplace entry が一意でない"));
        }
        marketplace_entry(entry_fields, depth + 1)?;
    }
    Ok(())
}

/// `marketplace_security` の、選んだ項目 1 つの中身の確かめ。`depth` は `marketplace_security` のフレームの深さ。
fn marketplace_entry(entry: &PyDict, depth: usize) -> Result<(), Refuse> {
    let field = |name: &str| entry.get_str(name).unwrap_or(&PyValue::None);
    let source = field("source");
    if !matches!(source, PyValue::None) && !manifest_paths_ok(source, depth)? {
        return Err(Refuse::unclear("marketplace source が相対パスでない"));
    }
    if entry
        .get_str("strict")
        .is_some_and(|strict| !matches!(strict, PyValue::Bool(_)))
    {
        return Err(Refuse::unclear(
            "marketplace entry の strict が真偽値でない",
        ));
    }
    // 空でない実行の入口は、参照を解く前に拒否する。
    for key in ["hooks", "modules"] {
        let value = field(key);
        if !is_blank(value, depth)? && !(key == "hooks" && manifest_paths_ok(value, depth)?) {
            return Err(Refuse::unclear("marketplace entry の実行入口が空でない"));
        }
    }
    Ok(())
}

/// 旧版の `workflow_hook_exemptions(expanded)`: 空でない hook の拒否から外す hooks.json の部品の鍵。
///
/// 外すのは、次のすべてが成り立つ plugin の root の `hooks/hooks.json` だけ。
/// 1. skill の中の plugin でなく、中身が [`WORKFLOW_HOOKS_JSON`] とバイトで同じ。
/// 2. 同じ root の本物の plugin.json がちょうど 1 つで、`name` が `dev-workflow`(仮の `selected-entry` は数えず、`name` だけ見る。
///    読めない JSON は、理由を出さずに見送る)。
/// 3. 同じ root の `hooks/` の下のファイルの集合と中身が、`source` が `workflow` のただ 1 つの root と同じで、
///    その root の `hooks/hooks.json` も [`WORKFLOW_HOOKS_JSON`] と同じ。
pub fn workflow_hook_exemptions(
    expanded: &[Component],
    depth: usize,
) -> Result<HashSet<Vec<u32>>, Refuse> {
    frame(depth + 1)?;
    let mut exempt = HashSet::new();
    let plugins: Vec<&Component> = expanded
        .iter()
        .filter(|item| item.kind == cps("plugin"))
        .collect();
    let workflow_roots: HashSet<&[u32]> = plugins
        .iter()
        .filter(|item| item.source_is("workflow"))
        .map(|item| item.root.as_slice())
        .collect();
    let Some(&workflow_root) = workflow_roots
        .iter()
        .next()
        .filter(|_| workflow_roots.len() == 1)
    else {
        // 比べる相手が決まらなければ、例外を作らない。
        return Ok(exempt);
    };
    let hook_files = |root: &[u32]| -> HashMap<&[u32], &[u8]> {
        plugins
            .iter()
            .filter(|item| item.root == root && starts_with(&item.relative, WORKFLOW_HOOKS_DIR))
            .map(|item| (item.relative.as_slice(), &item.raw[..]))
            .collect()
    };
    let own = hook_files(workflow_root);
    let relative = cps(WORKFLOW_HOOKS_RELATIVE);
    if own.get(relative.as_slice()) != Some(&WORKFLOW_HOOKS_JSON.as_bytes()) {
        return Ok(exempt);
    }
    for item in &plugins {
        if item.source_is("skill-folder-plugin")
            || item.relative != relative
            || item.raw[..] != *WORKFLOW_HOOKS_JSON.as_bytes()
            || hook_files(&item.root) != own
        {
            continue;
        }
        let held: Vec<&&Component> = plugins
            .iter()
            .filter(|other| other.root == item.root && other.relative == cps(MANIFEST_RELATIVE))
            .collect();
        // 導入元の一覧の項目から作った仮の plugin.json(selected-entry)は数えない。名前だけは同じ条件を求める。
        let real = held
            .iter()
            .filter(|other| !other.source_is("selected-entry"));
        if real.count() != 1 {
            continue;
        }
        let mut named = true;
        for other in held {
            let manifest = match strict_json(&other.raw, Label::PLUGIN_JSON, depth + 1) {
                Ok(manifest) => manifest,
                Err(Refuse::Unclear(_)) => {
                    named = false;
                    break;
                }
                Err(error) => return Err(error),
            };
            named = manifest.as_dict().is_some_and(|manifest| {
                manifest
                    .get_str("name")
                    .and_then(as_text)
                    .is_some_and(|name| name == cps(WORKFLOW_PLUGIN_NAME))
            });
            if !named {
                break;
            }
        }
        if named {
            exempt.insert(item.key.clone());
        }
    }
    Ok(exempt)
}

#[cfg(test)]
mod tests {
    use super::super::held::tests::plugin;
    use super::*;
    use crate::commands::environment_guard::pyops::list;

    /// 旧版の失敗を「型: 文」にする。
    fn shown<T>(result: Result<T, impl Into<Refuse>>) -> String {
        match result.map_err(Into::into) {
            Ok(_) => "ok".to_owned(),
            Err(refuse) => format!(
                "{}: {}",
                refuse.type_name(),
                to_string(refuse.message().as_codepoints())
            ),
        }
    }

    fn with_manifest(raw: &str) -> Vec<Component> {
        vec![
            plugin("/r", MANIFEST_RELATIVE, raw.as_bytes()),
            plugin("/r", "hooks/empty.json", br#"{"hooks": {}}"#),
            plugin("/r", "hooks/full.json", br#"{"hooks": {"a": 1}}"#),
            plugin("/r", "m.json", br#"{"s": {"command": "x"}}"#),
            plugin("/r", "loop.json", br#""./loop.json""#),
        ]
    }

    #[test]
    fn hooks_json_is_the_distributed_file() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../plugins/dev-workflow/hooks/hooks.json");
        assert_eq!(std::fs::read(path).unwrap(), WORKFLOW_HOOKS_JSON.as_bytes());
    }

    #[test]
    fn strict_json_tells_duplicates_from_unreadable_text() {
        let read = |raw: &[u8]| shown(strict_json(raw, Label::INIT, 3));
        assert_eq!(read(b"{\"a\": 1}"), "ok");
        assert_eq!(
            read(b"{\"a\": 1, \"a\": 1}"),
            "Unclear: init の JSON の鍵が重複している"
        );
        for raw in [&b"{"[..], b"", b"\"\xff\"", b"1 2"] {
            assert_eq!(read(raw), "Unclear: init を JSON として読めない");
        }
    }

    /// 符号化のモジュールは、処理の中で初めて使うときだけ深くなる(テストは、それぞれ別のスレッドで流れる)。
    #[test]
    fn the_first_use_of_a_codec_is_deeper() {
        let read = |depth| shown(strict_json(b"\xef\xbb\xbf1", Label::INIT, depth));
        assert_eq!(
            read(984),
            "RecursionError: maximum recursion depth exceeded while calling a Python object"
        );
        assert_eq!(
            read(985),
            "RecursionError: maximum recursion depth exceeded"
        );
        assert_eq!(read(983), "ok");
        assert_eq!(read(995), "ok");
        assert_eq!(
            read(996),
            "RecursionError: decoding with 'utf-8-sig' codec failed (RecursionError: maximum recursion depth exceeded in comparison)"
        );
        // UTF-8 と、印つきの UTF-16 は、モジュールを使わない。
        assert_eq!(shown(strict_json(b"1", Label::INIT, 995)), "ok");
        assert_eq!(shown(strict_json(b"\xff\xfe1\0", Label::INIT, 995)), "ok");
    }

    #[test]
    fn names_follow_the_python_lower() {
        let key = |text: &str| to_string(&normalized_yaml_key(&cps(text), 3).unwrap());
        assert_eq!(key("Ho-Ok_s"), "hooks");
        assert_eq!(key("\u{212a}\u{130}"), "ki\u{307}");
        assert_eq!(key("ΑΣ"), "ας");
        assert_eq!(key("Σ"), "σ");
        // U+017F は小文字なので、そのまま残る。
        assert_eq!(key("hook\u{17f}"), "hook\u{17f}");
    }

    #[test]
    fn only_relative_paths_inside_the_root_are_accepted() {
        let ok = |value: PyValue| manifest_paths_ok(&value, 3).unwrap();
        for good in ["x", "./x", "a/b/", "..x", "."] {
            assert!(ok(PyValue::from(good)), "{good}");
        }
        for bad in ["", "/x", "a\\b", "a\0b", "..", "a/../b"] {
            assert!(!ok(PyValue::from(bad)), "{bad}");
        }
        assert!(ok(list(vec![])) && !ok(list(vec![PyValue::from("x"), PyValue::from(1)])));
        assert!(!ok(PyValue::None));
    }

    #[test]
    fn references_must_be_held() {
        let mut parts = with_manifest("{}");
        parts[1].held_directories = [cps(""), cps("empty")].into();
        let held = |source: &str, directory| {
            held_reference(&parts, &cps("/r"), &PyValue::from(source), directory, 3)
                .map(|found| found.len())
        };
        assert_eq!(held("./m.json", false).unwrap(), 1);
        assert_eq!(held("hooks/", true).unwrap(), 2);
        assert_eq!(held("empty", true).unwrap(), 0);
        assert_eq!(
            shown(held("hooks", false)),
            "Unclear: component の参照先が保持されていない"
        );
        assert_eq!(
            shown(held("../m.json", false)),
            "Unclear: component の参照が root 内相対パスでない"
        );
        // 下のフォルダのマニフェストの参照は、そのフォルダから数える。
        let nested = plugin("/r", "sub/.claude-plugin/plugin.json", b"{}");
        assert_eq!(manifest_prefix(&nested.relative), cps("sub/"));
        assert_eq!(
            shown(manifest_reference(
                &nested,
                &parts,
                &PyValue::from("m.json"),
                3
            )),
            "Unclear: component の参照先が保持されていない"
        );
    }

    #[test]
    fn hooks_and_modules_must_be_empty() {
        let check = |raw: &str| {
            let parts = with_manifest(raw);
            shown(manifest_security(&parts[0], &parts, 4))
        };
        for raw in [
            "{}",
            r#"{"hooks": null, "modules": []}"#,
            r#"{"hooks": "./hooks/empty.json"}"#,
            r#"{"x": [{"HOOKS": ["hooks/empty.json"]}]}"#,
        ] {
            assert_eq!(check(raw), "ok", "{raw}");
        }
        for (raw, reason) in [
            ("[]", "component manifest が対応表でない"),
            (r#"{"hooks": 0}"#, "component hooks に非空実行定義がある"),
            (
                r#"{"a": {"ho-oks": {"x": 1}}}"#,
                "component hooks に非空実行定義がある",
            ),
            (
                r#"{"hooks": "./hooks/full.json"}"#,
                "component hooks の参照先に非空実行定義がある",
            ),
            (
                r#"{"hooks": "/x"}"#,
                "component manifest の参照が root 内相対パスでない",
            ),
            (r#"{"Mod_ules": false}"#, "component modules が空でない"),
        ] {
            assert_eq!(check(raw), format!("Unclear: {reason}"), "{raw}");
        }
    }

    #[test]
    fn mcp_references_are_followed_once() {
        let check = |raw: &str| shown(strict_plugin_mcp(&with_manifest(raw), 4));
        for raw in [
            "{}",
            r#"{"mcpServers": "./m.json"}"#,
            r#"{"mcpServers": {"s": {"source": "./m.json"}}}"#,
        ] {
            assert_eq!(check(raw), "ok", "{raw}");
        }
        let outside = "Unclear: plugin MCP の参照が root 内相対でないか循環している";
        for (raw, reason) in [
            (r#"{"mcpServers": "m.json"}"#, outside),
            (r#"{"mcpServers": "./loop.json"}"#, outside),
            (r#"{"mcpServers": 1}"#, "Unclear: plugin MCP の形が違う"),
            (
                r#"{"mcpServers": {"s": 1}}"#,
                "Unclear: plugin MCP の server が対応表でない",
            ),
            ("[]", "AttributeError: 'list' object has no attribute 'get'"),
            (
                r#""x""#,
                "AttributeError: 'str' object has no attribute 'get'",
            ),
        ] {
            assert_eq!(check(raw), reason, "{raw}");
        }
        // マニフェストの無い plugin でも、既定の `.mcp.json` を見る。
        let parts = [plugin("/r", ".mcp.json", b"1")];
        assert_eq!(
            shown(strict_plugin_mcp(&parts, 4)),
            "Unclear: plugin MCP の形が違う"
        );
    }

    #[test]
    fn the_selected_entry_must_be_registered_once() {
        let check = |raw: &str, entry: &str| {
            let selected = format!(r#"[{{"plugin": "p@m", "entry": {entry}}}]"#);
            let selected = strict_json(selected.as_bytes(), Label::INIT, 3).unwrap();
            shown(marketplace_security(raw.as_bytes(), Some(&selected), 5))
        };
        let one = |entry: &str| check(&format!(r#"{{"plugins": [{entry}]}}"#), entry);
        assert_eq!(
            one(r#"{"name": "p", "source": "./p", "strict": true}"#),
            "ok"
        );
        // 名前の順は関係なく、`1` と `1.0` は別の値。
        assert_eq!(
            check(r#"{"plugins": [{"b": 1, "a": 2}]}"#, r#"{"a": 2, "b": 1}"#),
            "ok"
        );
        let several = "Unclear: 選択 marketplace entry が一意でない";
        assert_eq!(
            check(r#"{"plugins": [{"a": 1.0}]}"#, r#"{"a": 1}"#),
            several
        );
        assert_eq!(check(r#"{"plugins": [{}, {}]}"#, "{}"), several);
        assert_eq!(
            one(r#"{"source": "/p"}"#),
            "Unclear: marketplace source が相対パスでない"
        );
        assert_eq!(
            one(r#"{"strict": 1}"#),
            "Unclear: marketplace entry の strict が真偽値でない"
        );
        assert_eq!(one(r#"{"hooks": "./h.json"}"#), "ok");
        assert_eq!(
            one(r#"{"modules": "./h.json"}"#),
            "Unclear: marketplace entry の実行入口が空でない"
        );
        assert_eq!(
            shown(marketplace_security(b"{\"plugins\": []}", None, 5)),
            "Unclear: 選択 marketplace entry を解釈できない"
        );
    }

    #[test]
    fn only_the_same_hooks_are_exempted() {
        let build = |script: &[u8], name: &str| {
            let mut parts = Vec::new();
            for (root, script) in [("/w", &b"x"[..]), ("/r", script)] {
                let manifest = format!(r#"{{"name": "{name}"}}"#);
                parts.push(plugin(root, MANIFEST_RELATIVE, manifest.as_bytes()));
                parts.push(plugin(
                    root,
                    WORKFLOW_HOOKS_RELATIVE,
                    WORKFLOW_HOOKS_JSON.as_bytes(),
                ));
                parts.push(plugin(root, "hooks/x.sh", script));
            }
            for part in &mut parts[..3] {
                part.source = Some(PyValue::from("workflow"));
            }
            parts
        };
        let count = |parts: &[Component]| workflow_hook_exemptions(parts, 4).unwrap().len();
        assert_eq!(count(&build(b"x", WORKFLOW_PLUGIN_NAME)), 2);
        assert_eq!(count(&build(b"y", WORKFLOW_PLUGIN_NAME)), 1);
        assert_eq!(count(&build(b"x", "other")), 0);
        // 比べる相手の root が 2 つなら、例外を作らない。
        let mut parts = build(b"x", WORKFLOW_PLUGIN_NAME);
        parts[3].source = Some(PyValue::from("workflow"));
        assert_eq!(count(&parts), 0);
    }

    /// 入れ子の深いマニフェストと、長い参照の連なりは、旧版と同じ段で `RecursionError` になる(段の数は、旧版で測った値。
    /// 1 段ずつの一致は `check_r4h3.py` の組 D が見る)。
    #[test]
    fn deep_input_stops_with_the_recursion_error() {
        let run = || {
            let deep = [vec![b'['; 999], vec![b']'; 999]].concat();
            assert!(
                shown(strict_json(&deep, Label::INIT, 3)).starts_with("RecursionError: "),
                "`Unclear` にはならない"
            );
            let nested = |count: usize| {
                let raw = format!(r#"{{"z": {}0{}}}"#, "[".repeat(count), "]".repeat(count));
                let parts = with_manifest(&raw);
                shown(manifest_security(&parts[0], &parts, 4))
            };
            assert_eq!(nested(900), "ok");
            assert!(nested(999).starts_with("RecursionError: "));
            let chain = |count: usize| {
                let mut parts = with_manifest(r#"{"mcpServers": "./0.json"}"#);
                for index in 0..count {
                    let raw = format!(r#""./{}.json""#, index + 1);
                    parts.push(plugin("/r", &format!("{index}.json"), raw.as_bytes()));
                }
                parts.push(plugin("/r", &format!("{count}.json"), b"{}"));
                shown(strict_plugin_mcp(&parts, 4))
            };
            assert_eq!(chain(450), "ok");
            assert!(chain(520).starts_with("RecursionError: "));
        };
        std::thread::Builder::new()
            .stack_size(64 * 1024 * 1024)
            .spawn(run)
            .unwrap()
            .join()
            .unwrap();
    }
}
