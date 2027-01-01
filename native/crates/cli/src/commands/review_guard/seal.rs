//! `read_context` と `seal`(旧版 922〜950 行)。レビューへ渡す入力を、記録に結び付ける。
use super::args::Args;
use super::child::compile_excludes;
use super::paths::{absolute, path_of, public_path, repo_root};
use super::source::configure_source;
use super::state::{binding, current, get, join_value, print_state, same_observation};
use super::store::{load_state, state_file, state_path, write_manifest};
use super::{Cps, Guard, frame, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::text;
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};

/// 旧版 `read_context` の戻り値。
#[derive(Clone, Debug)]
pub struct Context {
    pub root: PyPath,
    /// `manifest.json` の中身(`manifest_sha256` を除く)。
    pub saved: PyDict,
    pub patterns: Vec<Cps>,
}

/// 旧版 `read_context`(922 行)。
pub fn read_context(guard: &mut Guard<'_>, args: &Args) -> Result<Context, PyException> {
    let _frame = frame();
    let root = repo_root(guard, &args.path("cwd")?)?;
    let patterns = compile_excludes(guard, &args.values("exclude_ere"))?;
    let state = state_path(args)?;
    public_path(guard, &root, &state_file(&state), &patterns[1..], "state")?;
    let saved = load_state(guard, &state, &args.value("expect_state_sha256"))?;
    let listed = PyValue::List(patterns.iter().cloned().map(text).collect());
    if text(root.to_cps()).py_ne(get(&saved, "root")?)
        || listed.py_ne(get(&saved, "exclude_patterns")?)
    {
        return Err(guard_error(
            "管理ルートまたは機密除外集合が state と一致しない",
        ));
    }
    configure_source(guard, args, &root, &patterns, Some(&saved))?;
    Ok(Context {
        root,
        saved,
        patterns,
    })
}

/// 記録の対象の MD: `Path(saved["task_root"]) / saved["task_path"]`。
pub fn saved_task(saved: &PyDict) -> Result<PyPath, PyException> {
    join_value(
        &path_of(get(saved, "task_root")?)?,
        get(saved, "task_path")?,
    )
}

/// 旧版 `seal`(933 行)。
pub fn seal(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let Context {
        root,
        mut saved,
        patterns,
    } = read_context(guard, args)?;
    if get(&saved, "phase")?.py_eq(&PyValue::from("hold")) {
        return Err(guard_error("未承認保存を承認用 seal に変換できない"));
    }
    let task = saved_task(&saved)?;
    let before = current(guard, &root, &task, &[], &patterns)?;
    if !same_observation(&before, &saved)? {
        return Err(guard_error(
            "snapshot 生成の前後で review 対象集合が変わった",
        ));
    }
    let reviews: Vec<PyPath> = args
        .values("review_input")
        .iter()
        .map(|path| absolute(&path_of(path)?))
        .collect::<Result<_, _>>()?;
    let actual = current(guard, &root, &task, &reviews, &patterns)?;
    if !same_observation(&actual, &saved)? {
        return Err(guard_error("seal の収集中に review 対象集合が変わった"));
    }
    saved.insert_str("review_inputs", get(&actual, "review_inputs")?.clone());
    saved.insert_str("sealed", PyValue::from(true));
    binding(&mut saved)?;
    let state = state_path(args)?;
    let checksum = write_manifest(guard, &state, &saved, false)?;
    print_state(guard, &state, &saved, &checksum)?;
    Ok(0)
}
