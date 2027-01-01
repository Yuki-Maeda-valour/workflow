//! 今の対象の集合と、その比べ方(旧版 531〜584・850〜865 行)。
use super::collect::{
    control_files, entries_value, external_ignore, git_index, ignored, line, task_files, tree, walk,
};
use super::files::{read_regular, regular};
use super::inject::sites;
use super::paths::{is_below, public_path, real_under_root, rel_path};
use super::{Cps, Guard, child, exception, frame, guard_error, json_context};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{
    as_text, concat, lit, not_subscriptable, sha_hex, text, text_of,
};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};

/// `data[key]`。無ければ `KeyError`。
pub fn get<'a>(data: &'a PyDict, key: &str) -> Result<&'a PyValue, PyException> {
    data.get_str(key)
        .ok_or_else(|| PyException::new("KeyError", &format!("'{key}'")))
}

/// `value[key]`。`value` が辞書でなければ、旧版と同じ型の誤り。
pub fn item<'a>(value: &'a PyValue, key: &str) -> Result<&'a PyValue, PyException> {
    match value {
        PyValue::Dict(data) => get(data, key),
        PyValue::Str(_) => Err(PyException::type_error("string indices must be integers")),
        PyValue::List(_) => Err(PyException::type_error(
            "list indices must be integers or slices, not str",
        )),
        other => Err(not_subscriptable(other)),
    }
}

/// `path / value`。
pub fn join_value(path: &PyPath, value: &PyValue) -> Result<PyPath, PyException> {
    as_text(value).map(|name| path.join(name)).ok_or_else(|| {
        PyException::type_error(&format!(
            "unsupported operand type(s) for /: 'PosixPath' and '{}'",
            value.type_name()
        ))
    })
}

/// `set(items)`。同じ値(`1`・`True`・`1.0`)は 1 つにまとまる。一覧と辞書は、旧版と同じく集合に入れられない。
pub fn set_of(items: impl IntoIterator<Item = PyValue>) -> Result<PyDict, PyException> {
    let mut found = PyDict::new();
    for item in items {
        found.insert(item, PyValue::None)?;
    }
    Ok(found)
}

/// `value in set`。
pub fn in_set(set: &PyDict, value: &PyValue) -> Result<bool, PyException> {
    Ok(set.get(value)?.is_some())
}

/// `"…" + value`。`value` が文字列でなければ、旧版と同じ型の誤り。
pub fn add_text(prefix: &str, value: &PyValue) -> Result<Cps, PyException> {
    as_text(value)
        .map(|value| concat(&[&lit(prefix), value]))
        .ok_or_else(|| not_concatenated("str", value))
}

/// 文字列か一覧に、種類の違う値を `+` したときの誤り。
pub fn not_concatenated(left: &str, value: &PyValue) -> PyException {
    PyException::type_error(&format!(
        "can only concatenate {left} (not \"{}\") to {left}",
        value.type_name()
    ))
}

/// 旧版 `digest_json`(531 行)。
pub fn digest_json(value: &PyValue) -> Result<String, PyException> {
    let _frame = frame();
    let shown = dumps(value, DumpOptions::STATE, json_context())?;
    let raw: Vec<u8> = shown.iter().map(|&c| c as u8).collect();
    Ok(sha_hex(&raw))
}

/// 旧版 `current`(535 行)。
pub fn current(
    guard: &mut Guard<'_>,
    root: &PyPath,
    task: &PyPath,
    reviews: &[PyPath],
    patterns: &[Cps],
) -> Result<PyDict, PyException> {
    let _frame = frame();
    guard.through(sites::CURRENT, None, |guard| {
        collect(guard, root, task, reviews, patterns)
    })
}

fn collect(
    guard: &mut Guard<'_>,
    root: &PyPath,
    task: &PyPath,
    reviews: &[PyPath],
    patterns: &[Cps],
) -> Result<PyDict, PyException> {
    let task_root = guard.task_root.clone().unwrap_or_else(|| root.clone());
    let external = guard.task_source.clone();
    let (task, name) = match &external {
        Some(source) => {
            let label = "外部 task 本文";
            let task = PyPath::new(&source.body_path);
            public_path(guard, &task_root, &task, &patterns[1..], label)?;
            let raw = read_regular(guard, &task, label)?;
            if lit(&sha_hex(&raw)) != source.body_sha256 {
                return Err(guard_error("外部 task 本文の外部保持 sha256 が一致しない"));
            }
            (task, source.identity()?)
        }
        None => {
            let label = "対象 task MD";
            real_under_root(guard, &task_root, task, label)?;
            regular(guard, task, label)?;
            let name = rel_path(&task_root, task, label)?;
            public_path(guard, &task_root, task, patterns, label)?;
            (task.clone(), name)
        }
    };
    let head = line(&child::git(
        guard,
        root,
        &["rev-parse", "HEAD"],
        None,
        false,
    )?)?;
    let (worktree, excluded_worktree) = walk(guard, root, patterns)?;
    let (index, excluded_index) = git_index(guard, root, patterns)?;
    let (head_tree, excluded_tree) = tree(guard, root, "HEAD", patterns)?;
    let task_sha256 = sha_hex(&read_regular(guard, &task, "対象 task MD")?);
    let index = entries_value(index);
    let mut data = PyDict::new();
    data.insert_str("version", PyValue::from(1));
    data.insert_str("root", text(root.to_cps()));
    data.insert_str("task_root", text(task_root.to_cps()));
    data.insert_str("task_path", text(name));
    data.insert_str("task_sha256", text_of(&task_sha256));
    data.insert_str("head", text(head));
    data.insert_str("head_tree", entries_value(head_tree));
    data.insert_str("excluded_head_tree", entries_value(excluded_tree));
    // `git write-tree` は index を書き換え得る。読み取りだけの index の表現を使う。
    data.insert_str("index_tree", text_of(&digest_json(&index)?));
    data.insert_str("index", index);
    data.insert_str("excluded_index", entries_value(excluded_index));
    let ignored = ignored(guard, root)?;
    let controls = control_files(&worktree, &excluded_worktree)?;
    data.insert_str("worktree", entries_value(worktree));
    data.insert_str("excluded_worktree", entries_value(excluded_worktree));
    data.insert_str(
        "ignored",
        PyValue::List(ignored.into_iter().map(text).collect()),
    );
    data.insert_str("controls", entries_value(controls));
    data.insert_str("external_ignore", external_ignore(guard, root, patterns)?);
    let listed = patterns.iter().cloned().map(text).collect();
    data.insert_str("exclude_patterns", PyValue::List(listed));
    let tasks = task_files(guard, &task, &task_root, patterns)?;
    data.insert_str("task_files", entries_value(tasks));

    let label = "review 入力";
    for review in reviews {
        if review.is_absolute() && (review == root || is_below(root, review)) {
            real_under_root(guard, root, review, label)?;
            let name = rel_path(root, review, label)?;
            // スナップショットは、既定の除外の `reviews` に置く。利用者の機密の式に当たる入力は渡さない。
            if !child::excluded_paths(guard, &[name], &patterns[1..])?.is_empty() {
                return Err(guard_error("機密除外が review 入力を隠す"));
            }
        }
    }
    let mut inputs = Vec::with_capacity(reviews.len());
    for review in reviews {
        let mut input = PyDict::new();
        input.insert_str("path", text(review.to_cps()));
        input.insert_str(
            "sha256",
            text_of(&sha_hex(&read_regular(guard, review, label)?)),
        );
        inputs.push(PyValue::Dict(input));
    }
    if external.is_some_and(|source| lit(&task_sha256) != source.body_sha256) {
        return Err(guard_error("外部 task 本文が収集中に変わった"));
    }
    let value = PyValue::Dict(data);
    let target = text_of(&digest_json(&value)?);
    let PyValue::Dict(mut data) = value else {
        unreachable!("辞書のまま")
    };
    let inputs = PyValue::List(inputs);
    data.insert_str("review_inputs", inputs.clone());
    data.insert_str("target_sha256", target.clone());
    data.insert_str("review_binding_sha256", binding_sha256(target, inputs)?);
    Ok(data)
}

fn binding_sha256(target: PyValue, inputs: PyValue) -> Result<PyValue, PyException> {
    let mut pair = PyDict::new();
    pair.insert_str("target_sha256", target);
    pair.insert_str("review_inputs", inputs);
    Ok(text_of(&digest_json(&PyValue::Dict(pair))?))
}

/// 旧版 `observation`(850 行)が選ぶ欄。`target_sha256` は、この観測から作るので入れない。
const OBSERVED: [&str; 17] = [
    "root",
    "task_root",
    "task_path",
    "task_sha256",
    "head",
    "head_tree",
    "excluded_head_tree",
    "index_tree",
    "index",
    "excluded_index",
    "worktree",
    "excluded_worktree",
    "ignored",
    "controls",
    "external_ignore",
    "task_files",
    "exclude_patterns",
];

/// 旧版 `observation`(850 行)。欄が無ければ `KeyError`。
pub fn observation(data: &PyDict) -> Result<PyDict, PyException> {
    let mut found = PyDict::new();
    for key in OBSERVED {
        found.insert_str(key, get(data, key)?.clone());
    }
    Ok(found)
}

/// `observation(a) == observation(b)`。
pub fn same_observation(a: &PyDict, b: &PyDict) -> Result<bool, PyException> {
    let (a, b) = (observation(a)?, observation(b)?);
    Ok(PyValue::Dict(a).py_eq(&PyValue::Dict(b)))
}

/// 旧版 `binding`(857 行)。
pub fn binding(data: &mut PyDict) -> Result<(), PyException> {
    let _frame = frame();
    let mut target = PyDict::new();
    target.insert_str("observation", PyValue::Dict(observation(data)?));
    for key in ["disclosures", "commit_paths", "phase"] {
        target.insert_str(key, get(data, key)?.clone());
    }
    let target = text_of(&digest_json(&PyValue::Dict(target))?);
    data.insert_str("target_sha256", target.clone());
    let inputs = get(data, "review_inputs")?.clone();
    data.insert_str("review_binding_sha256", binding_sha256(target, inputs)?);
    Ok(())
}

/// 旧版 `print_state`(863 行)。
pub fn print_state(
    guard: &mut Guard<'_>,
    state: &PyPath,
    data: &PyDict,
    checksum: &str,
) -> Result<(), PyException> {
    let field = |key| get(data, key).map(|value| as_text(value).unwrap_or_default().to_vec());
    let shown = concat(&[
        &lit("STATE="),
        &state.to_cps(),
        &lit(&format!(
            "\nSTATE_SHA256={checksum}\nREVIEW_BINDING_SHA256="
        )),
        &field("review_binding_sha256")?,
        &lit("\nTARGET_SHA256="),
        &field("target_sha256")?,
    ]);
    guard.print(&shown)
}

/// 文に文字番号の列を足した `GuardError`。
pub fn guard_error_with(message: &str, shown: &[u32]) -> PyException {
    exception(super::GUARD_ERROR, concat(&[&lit(message), shown]))
}
