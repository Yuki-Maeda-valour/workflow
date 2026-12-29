//! 除外の判定と範囲の選択(R4D-5)。旧版 `diagnostic-paths.py` の `Matcher.excluded`・`Matcher.scope`・`selected`
//! (:73-100)と同じ順で処理する。式の検査と `grep` の起動は、R4D-4 の [`Matcher`] の公開の口だけを使う。
//!
//! 返すのは、除外した名前の側だけである。「判定を通った名前」の集合は返さない。
use super::args::Stop;
use super::json::{Dict, Value, b64, unb64};
use super::matcher::Matcher;
use super::request::at;
use super::runtime::Runtime;
use super::state::under;
use std::collections::{BTreeSet, HashMap, HashSet};

/// どの計画でも除外する名前の式(旧版の `DEFAULT`)。
const DEFAULT: &[u8] =
    br"(^|/)\.claude/(reviews/|grasp\.md$|settings\.local\.json$|\.understand-project-done$)";

/// 操作の指定の `--path` と `--under`(指定の順)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Scopes {
    pub path: Vec<Vec<u8>>,
    pub under: Vec<Vec<u8>>,
}

impl Scopes {
    /// `validate_options` を通った指定から読む。範囲を持たない操作では、どちらも空になる。
    pub fn new(options: &Value) -> Result<Self, Stop> {
        let names = |key| -> Result<Vec<Vec<u8>>, Stop> {
            match at(options, key) {
                Value::List(items) => items.iter().map(|item| Ok(unb64(item)?)).collect(),
                _ => Ok(Vec::new()),
            }
        };
        Ok(Self {
            path: names("path_b64")?,
            under: names("under_b64")?,
        })
    }

    pub fn is_empty(&self) -> bool {
        self.path.is_empty() && self.under.is_empty()
    }
}

/// 除外に当たる名前の集合。既定の式・`.git` の段・方針ごとの式の順に見る。
///
/// `names` の順に `grep` へ渡す。旧版は集合の順(実行ごとに変わる)で渡すので、呼ぶ側は並べ替えて渡す。
pub fn excluded(
    matcher: &mut Matcher,
    runtime: &mut Runtime,
    names: &[Vec<u8>],
) -> Result<BTreeSet<Vec<u8>>, Stop> {
    let mut seen = HashSet::new();
    let names: Vec<Vec<u8>> = names
        .iter()
        .filter(|name| seen.insert(name.as_slice()))
        .cloned()
        .collect();
    let mut found = matcher.matches(runtime, DEFAULT, &names)?;
    found.extend(names.iter().filter(|name| in_git_folder(name)).cloned());
    for policy in matcher.compiled().to_vec() {
        if policy.expression.is_empty() {
            continue;
        }
        let mut order = Vec::new();
        let mut originals: HashMap<Vec<u8>, Vec<&Vec<u8>>> = HashMap::new();
        for name in &names {
            let Some(value) = translate(name, &policy.relative, &policy.prefix) else {
                continue;
            };
            let held = originals.entry(value.clone()).or_default();
            if held.is_empty() {
                order.push(value);
            }
            held.push(name);
        }
        for value in matcher.matches(runtime, &policy.expression, &order)? {
            // 旧版の `KeyError`(渡していない名前を `grep` が返したとき)。
            let names = originals.get(&value).ok_or(Stop::Internal)?;
            found.extend(names.iter().map(|name| (*name).clone()));
        }
    }
    Ok(found)
}

/// 段のどれかが `.git` か。
fn in_git_folder(name: &[u8]) -> bool {
    name.split(|&byte| byte == b'/').any(|part| part == b".git")
}

/// 名前を、方針の根からの相対にする。根そのものは空の名前。根の外なら `None`。
///
/// `relative` は方針の作業ツリーから選んだ作業ツリーまで、`prefix` は方針の根までの相対パス(どちらも同じなら空)。
fn translate(name: &[u8], relative: &[u8], prefix: &[u8]) -> Option<Vec<u8>> {
    let value = if relative.is_empty() {
        name.to_vec()
    } else {
        under(relative, name)
    };
    if prefix.is_empty() {
        return Some(value);
    }
    if value == prefix {
        return Some(Vec::new());
    }
    Some(
        value
            .strip_prefix(prefix)?
            .strip_prefix(b"/".as_slice())?
            .to_vec(),
    )
}

/// 頼まれた範囲を、応答の形にする。除外に当たる範囲は、名前を伏せる(旧版の `scope`)。
pub fn scope(matcher: &mut Matcher, runtime: &mut Runtime, options: &Value) -> Result<Value, Stop> {
    let scopes = Scopes::new(options)?;
    let rows: Vec<(&str, Vec<u8>)> = (scopes.path.into_iter().map(|name| ("path", name)))
        .chain(scopes.under.into_iter().map(|name| ("under", name)))
        .collect();
    let names: Vec<Vec<u8>> = rows.iter().map(|(_, name)| name.clone()).collect();
    let hidden = excluded(matcher, runtime, &names)?;
    let items = rows.into_iter().map(|(kind, name)| {
        let redacted = hidden.contains(&name);
        let mut item = Dict::new();
        item.insert_str("kind", Value::str(kind));
        let shown = if redacted {
            Value::Null
        } else {
            Value::str(&b64(&name))
        };
        item.insert_str("path_b64", shown);
        item.insert_str("redacted", Value::Bool(redacted));
        Value::Dict(item)
    });
    Ok(Value::List(items.collect()))
}

/// `--path` のどれかと同じか、`--under` のどれかの下か(`.` なら全部)。
pub fn selected(path: &[u8], scopes: &Scopes) -> bool {
    scopes.path.iter().any(|name| name == path)
        || scopes
            .under
            .iter()
            .any(|folder| folder == b"." || is_below(path, folder))
}

/// `path` が `folder` の下か(`folder` 自身は含まない)。
pub(super) fn is_below(path: &[u8], folder: &[u8]) -> bool {
    path.strip_prefix(folder)
        .is_some_and(|rest| rest.starts_with(b"/"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_read_from_the_root_of_the_policy() {
        for (name, relative, prefix, expected) in [
            ("a/b", "", "", Some("a/b")),
            // 先祖の方針: 選んだ作業ツリーまでの段を足す。
            ("a/b", "sub/repo", "", Some("sub/repo/a/b")),
            ("a/b", "sub", "sub/a", Some("b")),
            // 根そのものは空の名前。
            ("a", "", "a", Some("")),
            ("a/b", "sub", "sub/a/b", Some("")),
            ("a/b", "", "a", Some("b")),
            // 根の外は見ない。
            ("ab/c", "", "a", None),
            ("b", "", "a", None),
            ("a", "", "a/b", None),
        ] {
            let found = translate(name.as_bytes(), relative.as_bytes(), prefix.as_bytes());
            assert_eq!(found.as_deref(), expected.map(str::as_bytes), "{name}");
        }
    }

    #[test]
    fn a_git_folder_is_found_only_as_a_whole_step() {
        for (name, expected) in [
            (".git", true),
            ("a/.git", true),
            (".git/config", true),
            ("a/.git/b", true),
            (".gitignore", false),
            ("a.git/b", false),
            ("a/.github/b", false),
        ] {
            assert_eq!(in_git_folder(name.as_bytes()), expected, "{name}");
        }
    }

    #[test]
    fn a_selection_is_an_exact_name_or_a_folder() {
        let scopes = |path: &[&str], under: &[&str]| {
            let bytes = |names: &[&str]| -> Vec<Vec<u8>> {
                names.iter().map(|name| name.as_bytes().to_vec()).collect()
            };
            Scopes {
                path: bytes(path),
                under: bytes(under),
            }
        };
        for (name, scopes, expected) in [
            ("foo", scopes(&["foo"], &[]), true),
            ("foo/a", scopes(&["foo"], &[]), false),
            ("foobar", scopes(&["foo"], &[]), false),
            ("foo", scopes(&[], &["foo"]), false),
            ("foo/a", scopes(&[], &["foo"]), true),
            ("foobar", scopes(&[], &["foo"]), false),
            ("foobar/a", scopes(&[], &["foo"]), false),
            ("any/where", scopes(&[], &["."]), true),
            ("any", scopes(&[], &[]), false),
        ] {
            assert_eq!(selected(name.as_bytes(), &scopes), expected, "{name}");
        }
    }
}
