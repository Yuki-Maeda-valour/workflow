//! origin の送信先の確かめ(旧版 567〜574 行)。判定は、R4N の部品を子として起動して受け取る。
use super::child::origin_repo;
use super::{Guard, PyDict, PyValue, Result, fail, fail_from, holds};
use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, loads_bytes};

/// 旧版 `origin_checked`(567 行)。
pub fn origin_checked(guard: &mut Guard<'_>, repo: &str) -> Result<()> {
    let out = origin_repo(guard)?;
    let context = PyCtx {
        depth: guard.depth + 1,
        max_str_digits: guard.max_str_digits,
    };
    let data = loads_bytes(&out, Hooks::None, context).map_err(|error| {
        if matches!(error.type_name.as_str(), "JSONDecodeError" | "TypeError") {
            fail_from("origin の判定を読めない", error)
        } else {
            error.into()
        }
    })?;
    if !data.as_dict().is_some_and(|data| is_trusted(data, repo)) {
        return Err(fail("origin の送信先が固定リポジトリと一致しない"));
    }
    Ok(())
}

/// 4 つの条件。真偽は `True`・`False` そのものだけを数える(`1`・`0` は通さない)。
fn is_trusted(data: &PyDict, repo: &str) -> bool {
    let is = |key: &str, wanted: bool| matches!(data.get_str(key), Some(PyValue::Bool(found)) if *found == wanted);
    is("origin", true) && is("same", true) && is("vcs", false) && holds(data, "repo", repo)
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Scratch, message, unexpected, with_big_stack};
    use super::*;

    /// 子が `out` を出し、`code` で終わるときの結果。
    fn answered(out: &str, code: i32) -> Result<()> {
        let dir = Scratch::new();
        let script = format!("#!/bin/sh\nprintf '%b' '{out}'\nexit {code}\n");
        dir.executable("bin/self", &script);
        let mut guard = dir.guard();
        guard.executable = dir.executable_of("bin/self");
        origin_checked(&mut guard, "h/o/r")
    }

    #[test]
    fn all_four_answers_must_hold_exactly() {
        let good = r#"{"origin": true, "same": true, "vcs": false, "repo": "h/o/r"}"#;
        answered(good, 0).ok().unwrap();
        for (from, to) in [
            (r#""origin": true"#, r#""origin": false"#),
            (r#""origin": true"#, r#""origin": 1"#),
            (r#""same": true"#, r#""same": false"#),
            (r#""same": true, "#, ""),
            (r#""vcs": false"#, r#""vcs": true"#),
            (r#""vcs": false"#, r#""vcs": 0"#),
            (r#""vcs": false"#, r#""vcs": null"#),
            ("h/o/r", "h/o/R"),
            (r#""h/o/r""#, "null"),
        ] {
            let failure = message(answered(&good.replace(from, to), 0));
            assert_eq!(
                failure, "origin の送信先が固定リポジトリと一致しない",
                "{to}"
            );
        }
        for other in ["[]", "null", "true"] {
            let failure = message(answered(other, 0));
            assert_eq!(failure, "origin の送信先が固定リポジトリと一致しない");
        }
        assert_eq!(message(answered(good, 1)), "ローカル照合が失敗した");
    }

    #[test]
    fn an_answer_that_cannot_be_read_is_not_trusted() {
        for out in ["", "{", "x"] {
            assert_eq!(
                message(answered(out, 0)),
                "origin の判定を読めない",
                "{out}"
            );
        }
        assert_eq!(unexpected(answered("{\\0377", 0)), "UnicodeDecodeError");
        with_big_stack(|| {
            let deep = "[".repeat(2000);
            assert_eq!(unexpected(answered(&deep, 0)), "RecursionError");
        });
    }
}
