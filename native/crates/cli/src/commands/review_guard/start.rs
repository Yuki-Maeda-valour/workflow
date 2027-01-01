//! `start`(旧版 822〜847 行)。作業を始める前の集合を `start.json` に記録する。
use super::args::Args;
use super::child::compile_excludes;
use super::collect::{quality_inventory, untracked};
use super::files::open_directory;
use super::inject::sites;
use super::paths::{absolute, fs_bytes, path_of, public_path, repo_root};
use super::source::{checked_digest, configure_source, source_identity, task_bytes};
use super::state::current;
use super::store::{output_json, safe_output, start_manifest, state_path};
use super::{Cps, Guard, frame};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::{concat, ends_with, lit, text};
use crate::commands::environment_guard::pyvalue::PyValue;
use dev_workflow_platform::environment_guard as os;
use std::collections::BTreeSet;
use std::os::fd::AsFd;

pub fn start(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let root = repo_root(guard, &args.path("cwd")?)?;
    let patterns = compile_excludes(guard, &args.values("exclude_ere"))?;
    let task = configure_source(guard, args, &root, &patterns, None)?;
    // 品質入口は、作業ツリーを読む前にも機密の指定と照らす。
    let quality = args.values("quality_path");
    for name in &quality {
        public_path(guard, &root, &path_of(name)?, &patterns, "品質入口")?;
    }
    let mut data = current(guard, &root, &task, &[], &patterns)?;
    let raw = task_bytes(guard, &data)?;
    data.insert_str("task_body_digest", checked_digest(guard, &raw)?);
    data.insert_str("task_source", source_identity(guard));
    let quality: Vec<Cps> = quality
        .iter()
        .map(|name| Ok(absolute(&path_of(name)?)?.to_cps()))
        .collect::<Result<_, PyException>>()?;
    let listed = quality.iter().cloned().map(text).collect();
    data.insert_str("quality_paths", PyValue::List(listed));
    let found = quality_inventory(guard, &root, &data, &quality, &patterns)?;
    data.insert_str("quality", PyValue::Dict(found));
    // 入れ子のリポジトリは、無視された物も含めて `/` を除いた名前で残す。後から `git add` されても対象にしない。
    let mut existing = untracked(guard, &root, false)?;
    let ignored = untracked(guard, &root, true)?;
    existing.extend(ignored.into_iter().filter(|path| ends_with(path, "/")));
    let existing: BTreeSet<Cps> = existing
        .into_iter()
        .map(|mut path| {
            if ends_with(&path, "/") {
                path.pop();
            }
            path
        })
        .collect();
    let existing = existing.into_iter().map(text).collect();
    data.insert_str("preexisting_untracked", PyValue::List(existing));
    let state = state_path(args)?;
    safe_output(guard, &state, &root)?;
    {
        let parent = open_directory(guard, &state.parent())?;
        let name = state.name();
        let raw_name = fs_bytes(&name)?;
        guard.call(sites::START_MKDIR, Some(&state), Some(&name), || {
            os::mkdir_at(parent.as_fd(), &raw_name, 0o700)
        })?;
    }
    output_json(guard, &start_manifest(&state), &data, &root, "START")?;
    guard.print(&concat(&[&lit("START_STATE="), &state.to_cps()]))?;
    Ok(0)
}
