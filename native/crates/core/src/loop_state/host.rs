//! host-check の照らし合わせ(旧 `cross_check_yaml`)が使う、frontmatter の YAML の読み取り(R4H-2・#548)。
//!
//! 旧版の `yaml.safe_load(region)` と同じ結果のうち、照らし合わせが見る所(最上位の対応表の鍵と `allowed-tools` の値)
//! だけを返す。機密指定(`secret_paths`)の重複の検査は通さない(`safe_load` には無い)。
use super::{
    CodepointString, LegacyIntLimit,
    construct::{self, HostRoot, HostValue},
    graph,
    legacy_recursion::{self, LegacyRecursionContext},
};

/// 値を読む鍵の名前。
const GRANT_KEY: &str = "allowed-tools";

/// `yaml.safe_load` が例外を出す(YAML として読めない)。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Unreadable;

/// `allowed-tools` の値。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum GrantValue {
    Null,
    Text(CodepointString),
    /// 要素がすべて文字列の列(空の列を含む)。
    List(Vec<CodepointString>),
    /// 文字列でも、文字列の列でもない値。
    Other,
}

/// frontmatter を YAML として読んだ結果。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum HostDocument {
    /// 値が None(空の文書と `null` を含む)。
    Empty,
    /// 対応表でない。
    NotMapping,
    Mapping {
        /// 文字列でない鍵か、`-` と `_` を除いて小文字にすると `allowedtools` になる `allowed-tools` 以外の鍵がある。
        foreign_key: bool,
        /// `allowed-tools` の値(同じ鍵が 2 つあれば後の値)。鍵が無ければ `None`。
        grant: Option<GrantValue>,
    },
}

/// `re.sub('[-_]', '', key).lower() == 'allowedtools'`。`str.lower()` でこの 12 文字のどれかになる ASCII の外の文字は無い。
fn names_grant_key(key: &[u32]) -> bool {
    key.iter()
        .filter(|&&c| c != 0x2d && c != 0x5f)
        .map(|&c| {
            if (0x41..=0x5a).contains(&c) {
                c + 32
            } else {
                c
            }
        })
        .eq("allowedtools".chars().map(u32::from))
}

/// `yaml.safe_load(text)`。`recursion.entry_depth` は `safe_load` を呼ぶフレームの深さ。
pub fn host_frontmatter(
    text: &str,
    int_limit: LegacyIntLimit,
    recursion: LegacyRecursionContext,
) -> Result<HostDocument, Unreadable> {
    let unreadable = |()| Unreadable;
    legacy_recursion::compose(text, recursion, true).map_err(unreadable)?;
    let mut graph = graph::compose(text.as_bytes(), int_limit).map_err(unreadable)?;
    let root =
        construct::host_root(&mut graph, int_limit, recursion, GRANT_KEY).map_err(unreadable)?;
    let (keys, value) = match root {
        HostRoot::Empty => return Ok(HostDocument::Empty),
        HostRoot::NotMapping => return Ok(HostDocument::NotMapping),
        HostRoot::Mapping { keys, value } => (keys, value),
    };
    let grant_key = CodepointString::from(GRANT_KEY);
    Ok(HostDocument::Mapping {
        foreign_key: keys.iter().any(|key| match key {
            None => true,
            Some(key) => *key != grant_key && names_grant_key(key.as_codepoints()),
        }),
        grant: value.map(|value| match value {
            HostValue::Null => GrantValue::Null,
            HostValue::Text(text) => GrantValue::Text(text),
            HostValue::List(items) => items
                .into_iter()
                .collect::<Option<Vec<_>>>()
                .map_or(GrantValue::Other, GrantValue::List),
            HostValue::Other => GrantValue::Other,
        }),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read_at(text: &str, entry_depth: usize) -> Result<HostDocument, Unreadable> {
        host_frontmatter(
            text,
            LegacyIntLimit::from_python_value(4300).unwrap(),
            LegacyRecursionContext {
                entry_depth,
                ..LegacyRecursionContext::cpython310_pyyaml603()
            },
        )
    }
    fn read(text: &str) -> Result<HostDocument, Unreadable> {
        read_at(text, 5)
    }
    fn mapping(foreign_key: bool, grant: Option<GrantValue>) -> Result<HostDocument, Unreadable> {
        Ok(HostDocument::Mapping { foreign_key, grant })
    }
    fn list(items: &[&str]) -> Option<GrantValue> {
        Some(GrantValue::List(
            items.iter().map(|&s| CodepointString::from(s)).collect(),
        ))
    }
    fn text(value: &str) -> Option<GrantValue> {
        Some(GrantValue::Text(CodepointString::from(value)))
    }

    // 期待は PyYAML 6.0.3 の `safe_load` の結果。
    #[test]
    fn documents_and_values() {
        for source in ["", "# c\n", "~", "null\n", "---\n"] {
            assert_eq!(read(source), Ok(HostDocument::Empty), "{source:?}");
        }
        for source in ["x\n", "- a\n", "1\n", "!!set {a}\n", "!!omap []\n"] {
            assert_eq!(read(source), Ok(HostDocument::NotMapping), "{source:?}");
        }
        for source in [
            "a: b: c\n",
            "a: [\n",
            "a: \u{7}\n",
            "a: 1\n...\nb: 2\n---\n",
        ] {
            assert_eq!(read(source), Err(Unreadable), "{source:?}");
        }
        for (value, expected) in [
            ("", Some(GrantValue::Null)),
            ("~", Some(GrantValue::Null)),
            ("Read, Grep", text("Read, Grep")),
            ("\"\\ud800\"", {
                let lone = CodepointString::try_from_codepoints(vec![0xd800]).unwrap();
                Some(GrantValue::Text(lone))
            }),
            ("[]", list(&[])),
            ("[Read, 'x y']", list(&["Read", "x y"])),
            ("[Read, 1]", Some(GrantValue::Other)),
            ("[Read, ~]", Some(GrantValue::Other)),
            ("[Read, [x]]", Some(GrantValue::Other)),
            ("1", Some(GrantValue::Other)),
            ("yes", Some(GrantValue::Other)),
            ("2026-01-02", Some(GrantValue::Other)),
            ("{a: b}", Some(GrantValue::Other)),
            ("!!set {a}", Some(GrantValue::Other)),
            ("!!omap []", list(&[])),
            ("!!pairs []", list(&[])),
            ("!!omap [a: b]", Some(GrantValue::Other)),
            ("!!pairs [a: b]", Some(GrantValue::Other)),
        ] {
            let source = format!("name: x\nallowed-tools: {value}\n");
            assert_eq!(read(&source), mapping(false, expected), "{source:?}");
        }
    }

    #[test]
    fn keys_duplicates_and_merges() {
        for key in [
            "1",
            "~",
            "yes",
            "1.5",
            "2026-01-02",
            "!!binary aGk=",
            "allowed_tools",
            "Allowed-Tools",
            "allowedtools",
            "_a-llowed--tools-",
        ] {
            assert_eq!(read(&format!("{key}: x\n")), mapping(true, None), "{key}");
            assert_eq!(
                read(&format!("allowed-tools: Read\n{key}: x\n")),
                mapping(true, text("Read")),
                "{key}"
            );
        }
        for key in [
            "disallowed-tools",
            "allowed tools",
            "allowed\u{ff0d}tools",
            "'1'",
        ] {
            assert_eq!(read(&format!("{key}: x\n")), mapping(false, None), "{key}");
        }
        for source in ["[a]: x\n", "{a: b}: x\n", "? !!set {a}\n: x\n"] {
            assert_eq!(read(source), Err(Unreadable), "{source:?}");
        }
        // 同じ鍵は後の値。取り込み(`<<`)の鍵は、書いた所に関わらず前に並ぶ。
        assert_eq!(
            read("allowed-tools: Read\nallowed-tools: Grep\n"),
            mapping(false, text("Grep"))
        );
        assert_eq!(
            read("secret_paths: [a]\nsecret_paths: [b]\n"),
            mapping(false, None)
        );
        assert_eq!(
            read("allowed-tools: Read\n<<: {allowed-tools: Grep}\n"),
            mapping(false, text("Read"))
        );
        assert_eq!(
            read("<<: [{allowed-tools: Read}, {allowed-tools: Grep}]\n"),
            mapping(false, text("Read"))
        );
        assert_eq!(read("<<: {1: x}\n"), mapping(true, None));
        assert_eq!(read("<<: x\n"), Err(Unreadable));
        assert_eq!(read("=: x\n"), mapping(false, None));
    }

    // 段の境目は、2026-12-25 に CPython 3.10.11・PyYAML 6.0.3 の旧版で測った値。
    #[test]
    fn nesting_limits_follow_the_caller_depth() {
        let nested = |open: &str, close: &str, n: usize| {
            format!("name: x\nz: {}0{}\n", open.repeat(n), close.repeat(n))
        };
        for (depth, list, map) in LIMITS {
            for (open, close, last) in [("[", "]", list), ("{a: ", "}", map)] {
                assert_eq!(
                    read_at(&nested(open, close, last), depth),
                    mapping(false, None),
                    "{open} {last} at {depth}"
                );
                assert_eq!(
                    read_at(&nested(open, close, last + 1), depth),
                    Err(Unreadable),
                    "{open} {last}+1 at {depth}"
                );
            }
        }
    }
    const LIMITS: [(usize, usize, usize); 3] = [(5, 490, 489), (6, 489, 488), (7, 489, 488)];
}
