//! 操作の指定の検査と解決(R4D-4)。旧版 `diagnostic-git.py` の `options`・`validate_options`・`resolve_request`・
//! `validate_request`(:102-162)と同じ順で処理する。
//!
//! `validate_options` と `validate_request` は、計画ファイルから読んだ値にも使う。だから、値は JSON の値のまま受け、
//! 型の違う値も、旧版と同じ理由で落とす。
use super::args::{Operation, Stop, Word, fs_encode, has_duplicates, hex_text, is_text};
use super::budget::Failure;
use super::json::{Dict, Int, Value, b64, keys, unb64};
use super::paths::{literal, revision};
use super::private::Private;
use super::runtime::Runtime;
use super::state::Error;
use dev_workflow_core::loop_state::CodepointString;

pub(super) const SCHEMA: Failure = Failure::new("schema", 2);
const SCOPE: Failure = Failure::new("scope", 2);
const LIMIT: Failure = Failure::new("limit", 2);
const CONTEXT: Failure = Failure::new("context", 2);
const BLOB_SCOPE: Failure = Failure::new("blob-scope", 2);
const ENDPOINTS: Failure = Failure::new("endpoints", 2);

/// `rev-list` の標準出力の上限(旧版の `limit=4096`)。
const PARENTS_LIMIT: u64 = 4096;
/// 実名の指定の数の上限。
const MAX_SCOPES: usize = 4096;

/// 操作の名前と、指定の鍵。
const OPTION_KEYS: [(&str, &str); 7] = [
    ("status", "path_b64 under_b64 untracked"),
    ("files", "path_b64 under_b64 kind"),
    ("diff", "path_b64 under_b64 left right format context"),
    ("show", "path_b64 under_b64 rev format"),
    ("log", "path_b64 under_b64 to limit format"),
    ("refs", ""),
    ("stashes", "limit"),
];

/// REV を持つ鍵。
const REVISIONS: [&str; 4] = ["left", "right", "to", "rev"];

// ---------------------------------------------------------------- 値の比べ方

/// Python の `==` と同じ比較。辞書は鍵の並びを見ない。数は `1 == True == 1.0` とする。
///
/// 計画ファイルは鍵を並べ替えて書かれるので、鍵の並びも比べる `json::Dict` の `==` は使わない。
pub fn same(left: &Value, right: &Value) -> bool {
    match (left, right) {
        (Value::Null, Value::Null) => true,
        (Value::Str(left), Value::Str(right)) => left == right,
        (Value::List(left), Value::List(right)) => {
            left.len() == right.len() && left.iter().zip(right).all(|(a, b)| same(a, b))
        }
        (Value::Dict(left), Value::Dict(right)) => {
            left.len() == right.len()
                && left
                    .iter()
                    .all(|(key, value)| right.get(key).is_some_and(|other| same(value, other)))
        }
        (Value::Float(left), Value::Float(right)) => left == right,
        _ => match (whole(left), whole(right)) {
            (Some(left), Some(right)) => left == right,
            _ => false,
        },
    }
}

/// 整数に等しい数の 10 進の字面(真偽値は 0 と 1。端数のある小数と無限大は `None`)。
fn whole(value: &Value) -> Option<String> {
    match value {
        Value::Bool(value) => Some(i32::from(*value).to_string()),
        Value::Int(value) => Some(value.as_str().to_owned()),
        Value::Float(value) if *value == 0.0 => Some("0".to_owned()),
        // `{:.0}` は、整数の値の小数を全部の桁で書く。
        Value::Float(value) if value.is_finite() && value.fract() == 0.0 => {
            Some(format!("{value:.0}"))
        }
        _ => None,
    }
}

/// 値が、この文字列か。
pub(super) fn is_str(value: &Value, expected: &str) -> bool {
    matches!(value, Value::Str(text) if is_text(text, expected))
}

pub(super) fn is_any(value: &Value, expected: &[&str]) -> bool {
    expected.iter().any(|one| is_str(value, one))
}

/// 辞書の欄。鍵の確かめの後に使う(無ければ null)。
pub(super) fn at<'a>(value: &'a Value, key: &str) -> &'a Value {
    static MISSING: Value = Value::Null;
    match value {
        Value::Dict(dict) => dict.get_str(key).unwrap_or(&MISSING),
        _ => &MISSING,
    }
}

/// 値が整数(真偽値でない)で `minimum` 以上 `maximum` 以下か。
pub(super) fn in_range(value: &Value, minimum: i64, maximum: i64) -> bool {
    matches!(value, Value::Int(number)
        if number.to_i64().is_some_and(|number| (minimum..=maximum).contains(&number)))
}

/// 値が、小文字の 16 進でちょうど `width` 桁の文字列か。
pub(super) fn is_hex(value: &Value, width: usize) -> bool {
    matches!(value, Value::Str(text) if hex_text(text, width).is_some())
}

/// 文字列だけの並びで、同じ物が 2 つ無ければ、その並び。
pub(super) fn distinct_texts(value: &Value) -> Result<Vec<&CodepointString>, Failure> {
    let Value::List(items) = value else {
        return Err(SCHEMA);
    };
    let texts: Option<Vec<&CodepointString>> = items
        .iter()
        .map(|item| match item {
            Value::Str(text) => Some(text),
            _ => None,
        })
        .collect();
    texts
        .filter(|texts| !has_duplicates(texts.iter().copied()))
        .ok_or(SCHEMA)
}

fn length(value: &Value) -> usize {
    match value {
        Value::List(items) => items.len(),
        _ => 0,
    }
}

// ---------------------------------------------------------------- 指定の検査

/// 操作の引数から指定を作り、確かめる(旧版の `options`)。
pub fn options(operation: &Operation) -> Result<Value, Stop> {
    let mut out = Dict::new();
    if OPTION_KEYS
        .iter()
        .any(|(name, keys)| *name == operation.name && keys.starts_with("path_b64"))
    {
        for (key, words, under) in [
            ("path_b64", &operation.path, false),
            ("under_b64", &operation.under, true),
        ] {
            let mut names = Vec::new();
            for word in words {
                // 旧版の `os.fsencode([])`(`TypeError`)。
                let Word::Text(text) = word else {
                    return Err(Stop::Internal);
                };
                let raw = fs_encode(text)?;
                literal(&raw, under)?;
                names.push(b64(&raw));
            }
            let mut seen = std::collections::HashSet::new();
            names.retain(|name| seen.insert(name.clone()));
            let names = names.iter().map(|name| Value::str(name)).collect();
            out.insert_str(key, Value::List(names));
        }
    }
    for (key, value) in &operation.values {
        out.insert_str(key, value.clone());
    }
    let out = Value::Dict(out);
    validate_options(&CodepointString::from(operation.name), &out)?;
    Ok(out)
}

/// 指定の値を確かめる(旧版の `validate_options`)。
pub fn validate_options(operation: &CodepointString, options: &Value) -> Result<(), Stop> {
    let Some(&(name, names)) = OPTION_KEYS
        .iter()
        .find(|(name, _)| is_text(operation, name))
    else {
        return Err(SCHEMA.into());
    };
    keys(options, names)?;
    let has = |key: &str| matches!(options, Value::Dict(dict) if dict.get_str(key).is_some());
    let value = |key: &str| at(options, key);
    for (key, under) in [("path_b64", false), ("under_b64", true)] {
        if has(key) {
            distinct_texts(value(key))?;
            if let Value::List(items) = value(key) {
                for item in items {
                    literal(&unb64(item)?, under)?;
                }
            }
        }
    }
    let count = length(value("path_b64")) + length(value("under_b64"));
    if count > MAX_SCOPES || (["status", "files", "diff", "show"].contains(&name) && count == 0) {
        return Err(SCOPE.into());
    }
    if has("limit") && !in_range(value("limit"), 1, 1000) {
        return Err(LIMIT.into());
    }
    if has("context") && !in_range(value("context"), 0, 100) {
        return Err(CONTEXT.into());
    }
    let (chosen, choices): (&str, &[&str]) = match name {
        "status" => ("untracked", &["no", "names"]),
        "files" => ("kind", &["tracked", "untracked", "all"]),
        "diff" => ("format", &["records", "patch"]),
        "show" => ("format", &["records", "patch", "blob"]),
        "log" => ("format", &["oneline", "fuller"]),
        _ => ("", &[]),
    };
    if !choices.is_empty() && !is_any(value(chosen), choices) {
        return Err(SCHEMA.into());
    }
    if name == "show"
        && is_str(value("format"), "blob")
        && (length(value("path_b64")) != 1 || length(value("under_b64")) != 0)
    {
        return Err(BLOB_SCOPE.into());
    }
    if name == "diff" && (is_str(value("left"), "worktree") || same(value("left"), value("right")))
    {
        return Err(ENDPOINTS.into());
    }
    for (_, value) in revisions(options) {
        match value {
            Value::Str(text) => revision(Some(text))?,
            _ => revision(None)?,
        }
    }
    Ok(())
}

/// REV を持つ欄(`index`・`worktree` を除く)を、確かめる順に並べる。
fn revisions(options: &Value) -> Vec<(&'static str, &Value)> {
    let Value::Dict(dict) = options else {
        return Vec::new();
    };
    REVISIONS
        .iter()
        .filter_map(|&key| Some((key, dict.get_str(key)?)))
        .filter(|(_, value)| !is_any(value, &["index", "worktree"]))
        .collect()
}

// ---------------------------------------------------------------- 解決

fn optional(value: Option<String>) -> Value {
    value.map_or(Value::Null, |text| Value::str(&text))
}

/// 指定の中の REV を object の名前にして、操作の全部の値を作る(旧版の `resolve_request`)。
/// `options` は `validate_options` を通った値。
pub fn resolve(
    runtime: &mut Runtime,
    private: &mut Private,
    operation: &str,
    options: Value,
) -> Result<Value, Stop> {
    let mut resolved = Dict::new();
    let head = CodepointString::from("HEAD");
    let mut shown = None;
    for (key, value) in revisions(&options) {
        let Value::Str(text) = value else {
            return Err(Stop::Internal);
        };
        let unborn = *text == head && ["status", "diff", "log"].contains(&operation);
        let oid = private.oid(runtime, text, unborn)?;
        if key == "rev" {
            shown.clone_from(&oid);
        }
        resolved.insert_str(key, optional(oid));
    }
    if ["status", "files"].contains(&operation) {
        resolved.insert_str("head", optional(private.oid(runtime, &head, true)?));
    }
    if operation == "show" {
        // 名前が無ければ、上の `oid` が止める。
        let name = shown.ok_or(Stop::Internal)?;
        let args: [&[u8]; 5] = [b"rev-list", b"--parents", b"-n", b"1", name.as_bytes()];
        let raw = private.git(runtime, &args, Some(PARENTS_LIMIT))?;
        let parent = raw
            .split(|&byte| matches!(byte, b' ' | 0x09..=0x0d))
            .filter(|part| !part.is_empty())
            .nth(1)
            .map(|part| String::from_utf8(part.to_vec()).map_err(|_| Error::Unicode))
            .transpose()?;
        resolved.insert_str("parent", optional(parent));
    }
    let mut request = Dict::new();
    request.insert_str("operation", Value::str(operation));
    request.insert_str("options", options);
    request.insert_str("resolved_revisions", Value::Dict(resolved));
    Ok(Value::Dict(request))
}

/// 計画の中の操作を確かめる(旧版の `validate_request`)。`width` は object の名前の桁数。
pub fn validate_request(request: &Value, width: usize) -> Result<(), Stop> {
    keys(request, "operation options resolved_revisions")?;
    let Value::Str(operation) = at(request, "operation") else {
        return Err(SCHEMA.into());
    };
    let options = at(request, "options");
    validate_options(operation, options)?;
    let named = |names: &[&str]| names.iter().any(|name| is_text(operation, name));
    let mut expected: Vec<&str> = revisions(options).into_iter().map(|(key, _)| key).collect();
    if named(&["status", "files"]) {
        expected.push("head");
    }
    if named(&["show"]) {
        expected.push("parent");
    }
    let resolved = at(request, "resolved_revisions");
    keys(resolved, &expected.join(" "))?;
    for key in expected {
        let value = at(resolved, key);
        let good = match value {
            Value::Null => {
                ["parent", "head"].contains(&key)
                    || (is_str(at(options, key), "HEAD") && named(&["diff", "log"]))
            }
            _ => is_hex(value, width),
        };
        if !good {
            return Err(SCHEMA.into());
        }
    }
    Ok(())
}

/// 計画と応答に書く、0 以上の番号。
pub(super) fn number(value: usize) -> Value {
    Value::Int(Int::from(value as u64))
}

#[cfg(test)]
mod tests {
    use super::super::json::decode;
    use super::*;

    fn value(text: &str) -> Value {
        decode(text.as_bytes(), 1).unwrap()
    }

    fn reason(operation: &str, options: &str) -> &'static str {
        match validate_options(&CodepointString::from(operation), &value(options)) {
            Ok(()) => "ok",
            Err(Stop::Error(Error::Failure(failure))) => failure.reason,
            Err(Stop::Error(Error::Unicode)) => "unicode",
            Err(other) => panic!("{other:?}"),
        }
    }

    #[test]
    fn same_follows_the_equality_of_python() {
        for (left, right, expected) in [
            (r#"{"a":1,"b":[2]}"#, r#"{"b":[2],"a":1}"#, true),
            (r#"{"a":1}"#, r#"{"a":1,"b":null}"#, false),
            (r#"{"a":1,"c":null}"#, r#"{"a":1,"b":null}"#, false),
            ("[1,2]", "[2,1]", false),
            ("1", "true", true),
            ("0", "false", true),
            ("1.0", "true", true),
            ("1", "1.0", true),
            ("1", "1.5", false),
            ("0", "-0.0", true),
            ("9007199254740993", "9007199254740992.0", false),
            ("100000000000000000000000", "1e23", false),
            ("99999999999999991611392", "1e23", true),
            ("1e999", "1e999", true),
            ("1e999", "1", false),
            ("null", "false", false),
            ("null", "0", false),
            (r#""1""#, "1", false),
            ("[]", "{}", false),
        ] {
            let (left, right) = (value(left), value(right));
            assert_eq!(same(&left, &right), expected, "{left:?} {right:?}");
            assert_eq!(same(&right, &left), expected, "{right:?} {left:?}");
        }
    }

    #[test]
    fn options_are_checked_in_the_legacy_order() {
        for (operation, options, expected) in [
            ("none", "{}", "schema"),
            ("refs", "{}", "ok"),
            ("refs", r#"{"limit":1}"#, "schema"),
            ("refs", "[]", "schema"),
            ("stashes", r#"{"limit":1000}"#, "ok"),
            ("stashes", r#"{"limit":0}"#, "limit"),
            ("stashes", r#"{"limit":1001}"#, "limit"),
            ("stashes", r#"{"limit":true}"#, "limit"),
            ("stashes", r#"{"limit":1.0}"#, "limit"),
            (
                "status",
                r#"{"path_b64":"","under_b64":[],"untracked":1}"#,
                "schema",
            ),
            (
                "status",
                r#"{"path_b64":["YQ==","YQ=="],"under_b64":[],"untracked":"no"}"#,
                "schema",
            ),
            (
                "status",
                r#"{"path_b64":["Lg=="],"under_b64":[1],"untracked":"no"}"#,
                "path",
            ),
            (
                "status",
                r#"{"path_b64":[],"under_b64":[],"untracked":1}"#,
                "scope",
            ),
            (
                "status",
                r#"{"path_b64":[],"under_b64":["Lg=="],"untracked":1}"#,
                "schema",
            ),
            (
                "log",
                r#"{"path_b64":[],"under_b64":[],"to":"x","limit":0,"format":1}"#,
                "limit",
            ),
            (
                "log",
                r#"{"path_b64":[],"under_b64":[],"to":"x","limit":1,"format":1}"#,
                "schema",
            ),
            (
                "log",
                r#"{"path_b64":[],"under_b64":[],"to":"x","limit":1,"format":"fuller"}"#,
                "revision",
            ),
            (
                "log",
                r#"{"path_b64":[],"under_b64":[],"to":"\ud800","limit":1,"format":"fuller"}"#,
                "unicode",
            ),
            (
                "log",
                r#"{"path_b64":[],"under_b64":[],"to":"index","limit":1,"format":"fuller"}"#,
                "ok",
            ),
            (
                "show",
                r#"{"path_b64":["YQ=="],"under_b64":["Lg=="],"rev":"x","format":"blob"}"#,
                "blob-scope",
            ),
            (
                "show",
                r#"{"path_b64":["YQ=="],"under_b64":[],"rev":"x","format":"blob"}"#,
                "revision",
            ),
            (
                "diff",
                r#"{"path_b64":["YQ=="],"under_b64":[],"left":"worktree","right":"x","format":"patch","context":101}"#,
                "context",
            ),
            (
                "diff",
                r#"{"path_b64":["YQ=="],"under_b64":[],"left":"worktree","right":"x","format":"patch","context":100}"#,
                "endpoints",
            ),
            (
                "diff",
                r#"{"path_b64":["YQ=="],"under_b64":[],"left":1,"right":true,"format":"patch","context":0}"#,
                "endpoints",
            ),
            (
                "diff",
                r#"{"path_b64":["YQ=="],"under_b64":[],"left":1,"right":2,"format":"patch","context":0}"#,
                "revision",
            ),
        ] {
            assert_eq!(
                reason(operation, options),
                expected,
                "{operation} {options}"
            );
        }
    }

    #[test]
    fn requests_need_the_resolved_names_of_their_operation() {
        let oid = "a".repeat(40);
        let log = |to: &str, resolved: &str| {
            let text = format!(
                r#"{{"operation":"log","options":{{"path_b64":[],"under_b64":[],"to":"{to}","limit":1,"format":"oneline"}},"resolved_revisions":{resolved}}}"#
            );
            validate_request(&value(&text), 40).is_ok()
        };
        assert!(log("HEAD", r#"{"to":null}"#));
        assert!(!log("refs/heads/x", r#"{"to":null}"#));
        assert!(log("refs/heads/x", &format!(r#"{{"to":"{oid}"}}"#)));
        assert!(!log("refs/heads/x", &format!(r#"{{"to":"{oid}a"}}"#)));
        assert!(!log("HEAD", "{}"));
        assert!(!log("HEAD", r#"{"to":null,"head":null}"#));
        assert!(!log("HEAD", "[]"));
    }
}
