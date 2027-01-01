//! 根拠の読み取りと `pr-evidence`(旧版 980〜990・1407〜1427 行)。
use super::args::Args;
use super::check::{check_current, is};
use super::inject::sites;
use super::paths::{absolute, public_path};
use super::seal::{Context, read_context};
use super::state::{add_text, get, item, not_concatenated};
use super::store::{dumps_indented, load_json};
use super::{Cps, Guard, frame, guard_error, json_context};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{as_text, concat, iterate, lit};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::py::py_repr;

/// `data.get(key) != expected`。
pub fn differs(data: &PyDict, key: &str, expected: &PyValue) -> bool {
    data.get_str(key).unwrap_or(&PyValue::None).py_ne(expected)
}

/// `out + value`。`value` が文字列でなければ、旧版と同じ型の誤り。
pub fn push(out: &mut Cps, value: &PyValue) -> Result<(), PyException> {
    out.extend_from_slice(as_text(value).ok_or_else(|| not_concatenated("str", value))?);
    Ok(())
}

/// `str(value)`。
pub fn str_of(value: &PyValue) -> Result<Cps, PyException> {
    as_text(value).map_or_else(|| repr_of(value), |text| Ok(text.to_vec()))
}

/// `repr(value)`。R4H の `py_repr` は整数の桁の上限が固定なので、`PYTHONINTMAXSTRDIGITS` を読む旧版に合わせて、
/// 整数と入れ物だけをここで書く。
fn repr_of(value: &PyValue) -> Result<Cps, PyException> {
    let mut out = Vec::new();
    match value {
        PyValue::Int(int) => out = lit(&int.to_decimal(json_context().max_str_digits)?),
        PyValue::List(items) => {
            for item in items {
                out.extend(lit(if out.is_empty() { "[" } else { ", " }));
                out.extend(repr_of(item)?);
            }
            out.extend(lit(if out.is_empty() { "[]" } else { "]" }));
        }
        PyValue::Dict(dict) => {
            for (key, item) in dict.iter() {
                out.extend(lit(if out.is_empty() { "{" } else { ", " }));
                out.extend(repr_of(key)?);
                out.extend(lit(": "));
                out.extend(repr_of(item)?);
            }
            out.extend(lit(if out.is_empty() { "{}" } else { "}" }));
        }
        other => out = py_repr(other)?,
    }
    Ok(out)
}

/// 旧版 `evidence`(980 行)。呼び出し側が持つ sha256 で、毎回読み直す。
pub fn evidence(
    guard: &mut Guard<'_>,
    args: &Args,
    context: &Context,
) -> Result<PyDict, PyException> {
    let _frame = frame();
    let given = args.given("evidence");
    let path = given.then(|| args.path("evidence")).transpose()?;
    guard.through(sites::r4v2::EVIDENCE, path.as_ref(), |guard| {
        let expected = args.value("expect_evidence_sha256");
        let Some(path) = path.as_ref().filter(|_| expected.truthy()) else {
            return Err(guard_error("外部保持 hash を伴う直接検証結果が必要"));
        };
        let (saved, label) = (&context.saved, "検証根拠");
        public_path(guard, &context.root, path, &context.patterns[1..], label)?;
        let result = load_json(guard, &absolute(path)?, &expected, label)?;
        if differs(
            &result,
            "review_binding_sha256",
            get(saved, "review_binding_sha256")?,
        ) || differs(&result, "phase", get(saved, "phase")?)
        {
            return Err(guard_error("検証根拠が review 集合に結び付いていない"));
        }
        let verdict = verdict(saved)?;
        if differs(&result, "verdict", &PyValue::from(verdict)) {
            return Err(guard_error("検証根拠の承認区分が一致しない"));
        }
        Ok(result)
    })
}

/// 未承認保存の記録か。
pub fn is_hold(saved: &PyDict) -> Result<bool, PyException> {
    Ok(is(get(saved, "phase")?, "hold"))
}

/// 記録の区分に合う、根拠の承認区分。
pub fn verdict(saved: &PyDict) -> Result<&'static str, PyException> {
    Ok(if is_hold(saved)? {
        "UNAPPROVED"
    } else {
        "APPROVED"
    })
}

/// `json.dumps(value, ensure_ascii=True)`。
fn json(value: &PyValue) -> Result<Cps, PyException> {
    dumps(value, DumpOptions::RECEIPT, json_context())
}

/// 旧版 `pr_evidence`(1407 行)。
pub fn pr_evidence(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let context = read_context(guard, args)?;
    if !check_current(guard, args, &context)? {
        return Err(guard_error("PR 根拠生成前に commit 集合が変わった"));
    }
    if !is(&args.value("mode"), "commit") {
        return Err(guard_error("PR 根拠は commit 照合だけを使う"));
    }
    let proof = evidence(guard, args, &context)?;
    let quoted = |prefix: &str, value: &PyValue| {
        add_text(prefix, value).map(|shown| concat(&[&shown, &lit("`")]))
    };
    guard.print(&lit("## 検証\n"))?;
    guard.print(&add_text("- 区分: ", get(&proof, "verdict")?)?)?;
    let sum = get(&context.saved, "review_binding_sha256")?;
    guard.print(&quoted("- review 集合: `", sum)?)?;
    let sum = args.value("expect_evidence_sha256");
    guard.print(&quoted("- 検証根拠: `", &sum)?)?;
    let checks = get(&proof, "checks")?;
    if checks.truthy() {
        guard.print(&lit(
            "- 機密・既存未追跡・ignored 生成物を持ち込まない clean checkout で実行",
        ))?;
        for check in iterate(item(checks, "results")?)? {
            let mut line = lit("- 検証: ");
            line.extend(json(item(&check, "name")?)?);
            line.extend(lit(" / argv="));
            line.extend(json(item(&check, "argv")?)?);
            line.extend(lit(" / exit="));
            line.extend(str_of(item(&check, "exit_code")?)?);
            guard.print(&line)?;
        }
    }
    for review in iterate(get(&proof, "reviews")?)? {
        let mut line = lit("- review: ");
        line.extend(json(item(&review, "reviewer")?)?);
        line.extend(lit(" / "));
        push(&mut line, item(&review, "verdict")?)?;
        guard.print(&line)?;
    }
    guard.print(&lit("\n## ignore・品質入口の変更\n\n```json"))?;
    guard.print(&dumps_indented(get(&proof, "disclosures")?)?)?;
    guard.print(&lit("```"))?;
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::super::check::tests::{binding_of, held, moved, run_with, sealed, sum};
    use super::super::testing::{Scratch, message};
    use super::*;
    use crate::commands::environment_guard::pyops::text_of;
    use crate::commands::environment_guard::pystr::to_string;
    use crate::commands::environment_guard::pyvalue::PyInt;
    use crate::commands::environment_guard::runtime::{PyStream, StreamKind};

    /// `pr-evidence` の標準出力。
    fn shown(dir: &Scratch, extra: &[String]) -> Result<String, PyException> {
        let extra: Vec<&str> = extra.iter().map(String::as_str).collect();
        let mut out = Vec::new();
        {
            let mut held = super::super::testing::guard();
            held.environ = dir.guard().environ;
            held.stdout = PyStream::new(&mut out, StreamKind::Stdout, false, 4096, false);
            run_with(&mut held, dir, pr_evidence, "pr-evidence", &extra)?;
            held.stdout.flush().unwrap();
        }
        Ok(String::from_utf8(out).unwrap())
    }

    #[test]
    fn the_text_for_a_pull_request_has_the_legacy_shape() {
        let dir = sealed();
        let mut extra = moved(&dir, "complete", &[]);
        assert_eq!(
            message(shown(&dir, &extra)),
            "PR 根拠生成前に commit 集合が変わった"
        );
        dir.git(&["add", "-A"]);
        extra.extend(["--mode", "stage"].map(str::to_owned));
        assert_eq!(
            message(shown(&dir, &extra)),
            "PR 根拠は commit 照合だけを使う"
        );
        extra.truncate(extra.len() - 2);
        dir.git(&["commit", "-q", "-m", "done"]);
        let (sum, proof) = (binding_of(&dir), sum(&dir, "evidence.json"));
        let expected = format!(
            "## 検証\n\n- 区分: APPROVED\n- review 集合: `{sum}`\n- 検証根拠: `{proof}`\n\
             - 機密・既存未追跡・ignored 生成物を持ち込まない clean checkout で実行\n\
             - 検証: \"\\u3042\" / argv=[\"true\", 1] / exit=0\n\
             - review: \"reviewer\" / APPROVED\n\n## ignore・品質入口の変更\n\n```json\n{{\n  \"ignore_changes\": "
        );
        let found = shown(&dir, &extra).unwrap();
        assert!(found.starts_with(&expected), "{found}");
        assert!(found.ends_with("\n}\n```\n"), "{found}");
    }

    #[test]
    fn a_hold_shows_no_checks_and_no_reviews() {
        let dir = held();
        let extra = moved(&dir, "pending", &[]);
        dir.git(&["add", "-A"]);
        dir.git(&["commit", "-q", "-m", "held"]);
        let found = shown(&dir, &extra).unwrap();
        assert!(found.starts_with("## 検証\n\n- 区分: UNAPPROVED\n"));
        assert!(!found.contains("- review: ") && !found.contains("- 検証: "));
    }

    #[test]
    fn evidence_must_belong_to_the_same_set() {
        let dir = sealed();
        let extra = moved(&dir, "complete", &[]);
        let good = std::fs::read_to_string(dir.0.join("evidence.json")).unwrap();
        let bound = "検証根拠が review 集合に結び付いていない";
        for (old, new, reason) in [
            ("_sha256\": \"", "_sha256\": \"0", bound),
            ("\"implementation\"", "\"doc\"", bound),
            (
                "\n  \"verdict\": \"APPROVED\"",
                "\n  \"verdict\": \"UNAPPROVED\"",
                "検証根拠の承認区分が一致しない",
            ),
        ] {
            let changed = good.replace(old, new);
            assert_ne!(changed, good, "{old}");
            dir.write("evidence.json", changed.as_bytes());
            let held = "検証根拠の外部保持 sha256 が一致しない";
            assert_eq!(message(shown(&dir, &extra)), held);
            let mut extra = extra.clone();
            extra[3] = sum(&dir, "evidence.json");
            assert_eq!(message(shown(&dir, &extra)), reason);
        }
    }

    #[test]
    fn values_are_shown_as_python_shows_them() {
        let huge = PyValue::Int(PyInt::from_decimal(false, &"9".repeat(5000)));
        let mut dict = PyDict::new();
        dict.insert_str("a", PyValue::List(vec![PyValue::None, PyValue::from(true)]));
        dict.insert_str("b", PyValue::Dict(PyDict::new()));
        for (value, expected) in [
            (text_of("x'"), "x'"),
            (PyValue::None, "None"),
            (PyValue::from(-5), "-5"),
            (PyValue::List(Vec::new()), "[]"),
            (PyValue::List(vec![text_of(""), 1.into()]), "['', 1]"),
            (PyValue::Dict(dict), "{'a': [None, True], 'b': {}}"),
        ] {
            assert_eq!(to_string(&str_of(&value).unwrap()), expected);
        }
        let limit = message(str_of(&PyValue::List(vec![huge])));
        assert!(limit.starts_with("Exceeds the limit (4300)"), "{limit}");
    }
}
