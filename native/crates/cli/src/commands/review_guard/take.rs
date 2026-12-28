//! `take`(旧版 816〜868 行)。開始の記録と照らし、レビューに渡す集合を `manifest.json` に記録する。
use super::args::Args;
use super::child::{compile_excludes, excluded_paths};
use super::collect::{changes, quality_inventory};
use super::paths::{absolute, path_of, public_path, rel_path, repo_root};
use super::source::{checked_digest, configure_source, source_identity, task_bytes};
use super::state::{
    binding, current, get, in_set, item, not_concatenated, print_state, same_observation, set_of,
};
use super::store::{b64encode, load_start, safe_output, state_path, write_state};
use super::{Cps, Guard, frame, guard_error, json_context};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{
    as_text, concat, iterate, lit, starts_with, text, text_of,
};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use std::collections::{BTreeSet, HashSet};

/// 集合のうちの文字列。
fn texts(set: &PyDict) -> impl Iterator<Item = Cps> + '_ {
    set.keys().filter_map(as_text).map(<[u32]>::to_vec)
}

/// `sorted(set)`。文字列だけ・数だけの集合は並ぶ。混ざった集合は、旧版と同じく比べられない。
fn sorted_values(set: &PyDict) -> Result<Vec<PyValue>, PyException> {
    let number = |value: &PyValue| match value {
        PyValue::Bool(value) => Some(f64::from(u8::from(*value))),
        PyValue::Int(value) => Some(value.to_f64().unwrap_or(if value.is_negative() {
            f64::NEG_INFINITY
        } else {
            f64::INFINITY
        })),
        PyValue::Float(value) => Some(*value),
        _ => None,
    };
    let mut values: Vec<PyValue> = set.keys().cloned().collect();
    if values.len() < 2 {
        return Ok(values);
    }
    if values.iter().all(PyValue::is_str) {
        values.sort_by(|a, b| as_text(a).cmp(&as_text(b)));
        return Ok(values);
    }
    if values.iter().all(|value| number(value).is_some()) {
        values.sort_by(|a, b| {
            let order = number(a).partial_cmp(&number(b));
            order.unwrap_or(std::cmp::Ordering::Equal)
        });
        return Ok(values);
    }
    // 旧版の文に出る 2 つの種類は、集合の中の順(実行ごとに変わる)で決まる。ここでは最初の値と、それと違う値にする。
    let first = &values[0];
    let other = values
        .iter()
        .find(|value| value.type_name() != first.type_name())
        .unwrap_or(first);
    Err(PyException::type_error(&format!(
        "'<' not supported between instances of '{}' and '{}'",
        other.type_name(),
        first.type_name()
    )))
}

/// `a + b` を順に取り出した値。
fn joined(a: &PyValue, b: &PyValue) -> Result<Vec<PyValue>, PyException> {
    let is_number = |value: &PyValue| {
        matches!(
            value,
            PyValue::Bool(_) | PyValue::Int(_) | PyValue::Float(_)
        )
    };
    match (a, b) {
        (PyValue::List(a), PyValue::List(b)) => Ok([&a[..], b].concat()),
        (PyValue::Str(_), PyValue::Str(_)) => Ok([iterate(a)?, iterate(b)?].concat()),
        (PyValue::List(_), _) => Err(not_concatenated("list", b)),
        (PyValue::Str(_), _) => Err(not_concatenated("str", b)),
        (a, b) if is_number(a) && is_number(b) => {
            // 和は数になり、次の繰り返しで止まる。大きすぎる整数と小数の和だけは、和の所で止まる。
            let mut kind = PyValue::from(0);
            for (side, other) in [(a, b), (b, a)] {
                if let PyValue::Float(_) = side {
                    if let PyValue::Int(other) = other {
                        other.to_f64()?;
                    }
                    kind = side.clone();
                }
            }
            iterate(&kind)
        }
        _ => Err(PyException::type_error(&format!(
            "unsupported operand type(s) for +: '{}' and '{}'",
            a.type_name(),
            b.type_name()
        ))),
    }
}

/// `[item for item in data["task_files"] if item["path"] != data["task_path"]]`。
fn other_tasks(data: &PyDict) -> Result<PyValue, PyException> {
    let mut found = Vec::new();
    for entry in iterate(get(data, "task_files")?)? {
        if item(&entry, "path")?.py_ne(get(data, "task_path")?) {
            found.push(entry);
        }
    }
    Ok(PyValue::List(found))
}

/// `{item["path"]: item for item in data["controls"] + data["external_ignore"]}`。
fn ignore_rules(data: &PyDict) -> Result<PyDict, PyException> {
    let mut found = PyDict::new();
    for entry in joined(get(data, "controls")?, get(data, "external_ignore")?)? {
        found.insert(item(&entry, "path")?.clone(), entry)?;
    }
    Ok(found)
}

/// 開始の記録のうち、今の機密の指定に当たらない物。当たる物の値は、開示の欄へ運ばない。
fn without_secrets(
    guard: &mut Guard<'_>,
    before: &PyDict,
    patterns: &[Cps],
) -> Result<PyDict, PyException> {
    let names: Vec<PyValue> = before.keys().cloned().collect();
    let hidden = excluded_values(guard, &names, patterns)?;
    let mut kept = PyDict::new();
    for (key, value) in before.iter() {
        if !as_text(key).is_some_and(|name| hidden.contains(name)) {
            kept.insert(key.clone(), value.clone())?;
        }
    }
    Ok(kept)
}

/// 旧 `excluded_paths(list(names), patterns)`。記録の中の値なので、文字とは限らない。
fn excluded_values(
    guard: &mut Guard<'_>,
    names: &[PyValue],
    patterns: &[Cps],
) -> Result<HashSet<Cps>, PyException> {
    if set_of(names.iter().cloned())?.len() != names.len() {
        return Err(guard_error("除外判定の path 集合に重複がある"));
    }
    // NUL のある文字が先に見つかれば、後ろの値の種類は見ない。
    let mut texts = Vec::new();
    for name in names {
        let text = as_text(name).ok_or_else(|| {
            PyException::type_error(&format!(
                "argument of type '{}' is not iterable",
                name.type_name()
            ))
        })?;
        texts.push(text.to_vec());
        if text.contains(&0) {
            break;
        }
    }
    excluded_paths(guard, &texts, patterns)
}

fn text_list(items: impl IntoIterator<Item = Cps>) -> PyValue {
    PyValue::List(items.into_iter().map(text).collect())
}

/// commit に入れてよいパス。開始の前からあった未追跡は、後から `git add` されても入れない(対象の MD だけは別)。
fn commit_paths(
    started: &PyDict,
    data: &PyDict,
    task_in_root: bool,
) -> Result<PyValue, PyException> {
    let existing = set_of(iterate(get(started, "preexisting_untracked")?)?)?;
    let mut tracked = PyDict::new();
    for entry in joined(get(started, "head_tree")?, get(started, "index")?)? {
        tracked.insert(item(&entry, "path")?.clone(), PyValue::None)?;
    }
    let ignored = set_of(iterate(get(data, "ignored")?)?)?;
    let task = get(data, "task_path")?;
    let mut kept = Vec::new();
    for entry in get(data, "worktree")?.as_list().unwrap_or_default() {
        let kind = as_text(item(entry, "kind")?).unwrap_or_default();
        let path = item(entry, "path")?;
        if ["file", "symlink", "gitlink"]
            .iter()
            .any(|k| kind == lit(k))
            && !in_set(&ignored, path)?
            && (!in_set(&existing, path)?
                || in_set(&tracked, path)?
                || (task_in_root && path.py_eq(task)))
        {
            kept.push(as_text(path).unwrap_or_default().to_vec());
        }
    }
    kept.sort_unstable();
    Ok(text_list(kept))
}

pub fn take(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let root = repo_root(guard, &args.path("cwd")?)?;
    let patterns = compile_excludes(guard, &args.values("exclude_ere"))?;
    let expected_start = args.value("expect_start_sha256");
    let place = absolute(&args.path("start_state")?)?;
    let started = load_start(guard, &place, &expected_start)?;
    let task = configure_source(guard, args, &root, &patterns, Some(&started))?;
    let task_root = guard.task_root.clone().unwrap_or_else(|| root.clone());
    let identity = match &guard.task_source {
        Some(source) => source.identity()?,
        None => rel_path(&task_root, &task, "対象 task MD")?,
    };
    if get(&started, "root")?.py_ne(&text(root.to_cps()))
        || get(&started, "task_path")?.py_ne(&text(identity))
    {
        return Err(guard_error("開始時 state の対象が一致しない"));
    }
    let known = set_of(patterns.iter().cloned().map(text))?;
    for pattern in set_of(iterate(get(&started, "exclude_patterns")?)?)?.keys() {
        if !in_set(&known, pattern)? {
            return Err(guard_error("開始時の機密除外 ERE が削除された"));
        }
    }
    let old_quality = get(&started, "quality_paths")?;
    let added = args
        .values("quality_path")
        .iter()
        .map(|name| Ok(text(absolute(&path_of(name)?)?.to_cps())))
        .collect::<Result<_, PyException>>()?;
    let listed = sorted_values(&set_of(joined(old_quality, &PyValue::List(added))?)?)?;
    let mut quality_paths = Vec::with_capacity(listed.len());
    for name in &listed {
        public_path(guard, &root, &path_of(name)?, &patterns, "品質入口")?;
        quality_paths.push(as_text(name).unwrap_or_default().to_vec());
    }
    let mut data = current(guard, &root, &task, &[], &patterns)?;
    let raw = task_bytes(guard, &data)?;
    let digest = checked_digest(guard, &raw)?;
    if digest.py_ne(get(&started, "task_body_digest")?) {
        return Err(guard_error("開始時から task 本文 digest が変わった"));
    }
    if other_tasks(&started)?.py_ne(&other_tasks(&data)?) {
        return Err(guard_error("開始時から対象外の状態名 task MD が変わった"));
    }
    let phase = args.value("phase");
    let is_phase = |name: &str| phase.py_eq(&PyValue::from(name));
    if is_phase("doc") && guard.task_source.is_none() && !starts_with(&task.name(), "完了_") {
        return Err(guard_error("doc は完了 task で新しい start が必要"));
    }
    let quality = quality_inventory(guard, &root, &data, &quality_paths, &patterns)?;
    let hidden: BTreeSet<Cps> = {
        let now = set_of(iterate(get(&data, "ignored")?)?)?;
        let before = set_of(iterate(get(&started, "ignored")?)?)?;
        let before: HashSet<Cps> = texts(&before).collect();
        texts(&now).filter(|path| !before.contains(path)).collect()
    };
    let old_quality = get(&started, "quality")?;
    let Some(old_quality) = old_quality.as_dict() else {
        // 旧版は、名前の一覧として除外を判定した後の `.items()` で、捕まえない誤りになる。
        let names = iterate(old_quality)?;
        excluded_values(guard, &names, &patterns)?;
        return Err(PyException::new(
            "AttributeError",
            &format!(
                "'{}' object has no attribute 'items'",
                old_quality.type_name()
            ),
        ));
    };
    // 開始の後に機密の指定が増えるのは許す。開始のときの値は、開示の欄へ運ばない。
    let before_quality = without_secrets(guard, old_quality, &patterns)?;
    let before_rules = without_secrets(guard, &ignore_rules(&started)?, &patterns)?;

    data.insert_str("start_sha256", expected_start);
    data.insert_str("phase", phase.clone());
    data.insert_str("sealed", PyValue::from(is_phase("hold")));
    data.insert_str("task_original", text_of(&b64encode(&raw)));
    data.insert_str("task_body_digest", digest);
    data.insert_str("task_source", source_identity(guard));
    data.insert_str("quality_paths", text_list(quality_paths));
    let reviewers = sorted_values(&set_of(args.values("reviewer"))?)?;
    data.insert_str("reviewers", PyValue::List(reviewers));
    let mut disclosures = PyDict::new();
    let rules = ignore_rules(&data)?;
    disclosures.insert_str("ignore_changes", changes(&before_rules, &rules)?);
    disclosures.insert_str("new_ignored_paths", text_list(hidden));
    disclosures.insert_str("quality_changes", changes(&before_quality, &quality)?);
    disclosures.insert_str(
        "quality_coverage",
        text_of("静的入口・指定パスのみ。動的依存の網羅は保証しない"),
    );
    let disclosures = PyValue::Dict(disclosures);
    data.insert_str("quality", PyValue::Dict(quality));
    data.insert_str("disclosures", disclosures.clone());
    let paths = commit_paths(&started, &data, task_root == root)?;
    data.insert_str("commit_paths", paths);
    let again = current(guard, &root, &task, &[], &patterns)?;
    if !same_observation(&again, &data)? {
        return Err(guard_error("take の収集中に対象集合が変わった"));
    }
    binding(&mut data)?;
    let state = state_path(args)?;
    safe_output(guard, &state, &root)?;
    let checksum = write_state(guard, &state, &data)?;
    print_state(guard, &state, &data, &checksum)?;
    let shown = dumps(&disclosures, DumpOptions::SORT_KEY, json_context())?;
    guard.print(&concat(&[&lit("DISCLOSURES="), &shown]))?;
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pyvalue::PyInt;

    #[test]
    fn quality_names_that_are_not_text_stop_as_before() {
        let mut held = super::super::testing::guard();
        let mut judge = |names: &[PyValue]| {
            let error = excluded_values(&mut held, names, &[lit("^x")]).unwrap_err();
            (
                error.type_name.clone(),
                super::super::lossy(error.message.as_codepoints()),
            )
        };
        let nul = text(vec![0]);
        let expected = |kind: &str, message: &str| (kind.to_owned(), message.to_owned());
        assert_eq!(
            judge(&[PyValue::from(true)]),
            expected("TypeError", "argument of type 'bool' is not iterable")
        );
        assert_eq!(
            judge(&[nul.clone(), PyValue::None]),
            expected("GuardError", "除外判定の path に NUL がある")
        );
        assert_eq!(
            judge(&[PyValue::None, PyValue::None]),
            expected("GuardError", "除外判定の path 集合に重複がある")
        );
        assert_eq!(
            judge(&[nul, PyValue::List(Vec::new())]),
            expected("TypeError", "unhashable type: 'list'")
        );
    }

    fn values() -> Vec<PyValue> {
        vec![
            PyValue::None,
            PyValue::from(true),
            PyValue::from(5),
            PyValue::Float(1.5),
            text_of("ab"),
            PyValue::List(vec![PyValue::from(1)]),
            PyValue::Dict(set_of([text_of("a")]).unwrap()),
        ]
    }

    #[test]
    fn a_sum_of_two_saved_values_follows_python() {
        let values = values();
        for a in &values {
            for b in &values {
                let (x, y) = (a.type_name(), b.type_name());
                let number = |kind: &str| matches!(kind, "bool" | "int" | "float");
                let expected = match (x, y) {
                    ("list", "list") => Ok(2),
                    ("str", "str") => Ok(4),
                    ("list" | "str", _) => {
                        Err(format!("can only concatenate {x} (not \"{y}\") to {x}"))
                    }
                    _ if number(x) && number(y) => {
                        let kind = if [x, y].contains(&"float") {
                            "float"
                        } else {
                            "int"
                        };
                        Err(format!("'{kind}' object is not iterable"))
                    }
                    _ => Err(format!(
                        "unsupported operand type(s) for +: '{x}' and '{y}'"
                    )),
                };
                match (joined(a, b), expected) {
                    (Ok(found), Ok(count)) => assert_eq!(found.len(), count),
                    (found, Err(expected)) => {
                        assert_eq!(super::super::testing::message(found), expected);
                    }
                    (Err(error), Ok(_)) => panic!("{error:?}"),
                }
            }
        }
        let huge = PyValue::Int(PyInt::from_decimal(false, &"9".repeat(400)));
        let error = joined(&huge, &PyValue::Float(1.5)).unwrap_err();
        assert_eq!(error.type_name, "OverflowError");
    }

    #[test]
    fn a_set_is_sorted_only_when_its_values_can_be_compared() {
        let sorted = |items: Vec<PyValue>| sorted_values(&set_of(items).unwrap());
        // 1 つだけなら比べない。数だけなら並び、使う所(パス)で止まる。
        assert!(sorted(vec![PyValue::None, PyValue::None]).unwrap()[0].py_eq(&PyValue::None));
        let found = sorted(vec![
            PyValue::from(2),
            PyValue::Float(1.5),
            PyValue::from(true),
        ]);
        let kinds: Vec<_> = found.unwrap().iter().map(PyValue::type_name).collect();
        assert_eq!(kinds, ["bool", "float", "int"]);
        let error = sorted(vec![text_of("a"), PyValue::from(1)]).unwrap_err();
        assert_eq!(error.type_name, "TypeError");
        assert!(set_of([PyValue::List(Vec::new())]).is_err());
    }
}
