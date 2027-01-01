//! 衝突を解いた後の `stage-resolved` と `commit`、`merge` も使う commit の作成(旧版 606〜640・687〜716・864〜907 行)。
use super::args::Args;
use super::child::{FS_FLAGS, git, git_env_unchanged, git_rc, net, precheck};
use super::files::{Entry, branch_ref, read_entry, read_json_file, str_list};
use super::index::{index_digest, unmerged_paths};
use super::readers::{fs_bytes, merge_head, rev_parse, status_entries, stripped, words};
use super::secrets::excluded_paths;
use super::state::{
    has_marker, head_checked, is_at, marker_paths, secret_index_check, tracked_clean,
};
use super::{
    Cps, Guard, PyDict, PyValue, Result, Stop, as_text, check_eres, check_name, check_oids, fail,
    holds, text_of, texts,
};
use crate::commands::environment_guard::pyops::lit;
use std::collections::BTreeSet;

const LABEL: &str = "merge の結果のファイル";

/// 取り込みの途中の状態について `merge` が決めた値のうち、commit の前に照らす物。
pub struct Prepared {
    /// 理由が `conflict` か。
    pub conflict: bool,
    pub problem_paths: Vec<Cps>,
    pub binary_conflicts: Vec<Cps>,
    pub index_sha256: Cps,
}

/// 前提が全部通った後の引数と、`merge` の結果。
struct Resolution {
    branch: Cps,
    reviewed: String,
    base: String,
    patterns: Vec<Cps>,
    result: PyDict,
    prepared: Prepared,
}

/// 旧版 `merge_result_loaded`(606 行)。
fn merge_result_loaded(
    guard: &mut Guard<'_>,
    args: &Args,
    reviewed: &str,
    base: &str,
    patterns: &[Cps],
) -> Result<(PyDict, Prepared)> {
    let expected = args.pattern_text("expect_merge_result_sha256")?;
    // コマンドの関数 → `resolution_preconditions` → `merge_result_loaded`。
    guard.depth += 2;
    let result = read_json_file(guard, || args.path_text("merge_result"), &expected, LABEL);
    guard.depth -= 2;
    let result = result?;
    if !holds(&result, "base_sha", base)
        || !holds(&result, "reviewed_sha", reviewed)
        || !holds(&result, "result", "needs-review")
    {
        return Err(fail("merge の結果のファイルが今の取り込みと合わない"));
    }
    let problem_paths = str_list(&result, "problem_paths", LABEL)?;
    let binary_conflicts = str_list(&result, "binary_conflicts", LABEL)?;
    let eres = str_list(&result, "exclude_ere", LABEL)?;
    let Some(index_sha256) = result.get_str("index_sha256").and_then(as_text) else {
        return Err(fail("merge の結果のファイルに index_sha256 が無い"));
    };
    if eres.iter().any(|value| !patterns.contains(value)) {
        return Err(fail(
            "--exclude-ere が merge の結果の exclude_ere を含まない(機密の指定を落とせない)",
        ));
    }
    let prepared = Prepared {
        conflict: holds(&result, "reason", "conflict"),
        problem_paths,
        binary_conflicts,
        index_sha256: index_sha256.to_vec(),
    };
    Ok((result, prepared))
}

/// 値が一覧ならそのまま、違えば空の一覧。要素の型は、旧版と同じく確かめない。
fn list_or_empty(data: &PyDict, key: &str) -> PyValue {
    match data.get_str(key) {
        Some(value @ PyValue::List(_)) => value.clone(),
        _ => PyValue::List(Vec::new()),
    }
}

/// 旧版 `resolution_preconditions`(622 行)。
fn resolution_preconditions(guard: &mut Guard<'_>, args: &Args) -> Result<Resolution> {
    let [reviewed, base] = check_oids(args, ["reviewed_sha", "base_sha"])?;
    let branch = check_name(args, "branch")?;
    let patterns = check_eres(args)?;
    let (result, prepared) = merge_result_loaded(guard, args, &reviewed, &base, &patterns)?;
    guard.set("base_sha", text_of(&base));
    guard.set("reviewed_sha", text_of(&reviewed));
    guard.set("exclude_ere", texts(patterns.clone()));
    guard.set("exclude_globs", list_or_empty(&result, "exclude_globs"));
    precheck(guard)?;
    head_checked(guard, &branch, &reviewed)?;
    if merge_head(guard)?.as_ref() != Some(&base) {
        return Err(fail("MERGE_HEAD が取り込み先の commit でない"));
    }
    Ok(Resolution {
        branch,
        reviewed,
        base,
        patterns,
        result,
        prepared,
    })
}

fn refuse(message: &str, paths: impl IntoIterator<Item = Cps>) -> Result<()> {
    let paths = paths.into_iter().collect();
    Err(Stop::refused(message).paths(paths).into())
}

const NOT_REGULAR: &str = "衝突したパスがリンク・フォルダなど通常ファイルでない";

fn refuse_binary(prepared: &Prepared) -> Result<()> {
    if !prepared.binary_conflicts.is_empty() {
        let paths = prepared.binary_conflicts.clone();
        return refuse("印の無い衝突(バイナリなど)は人が解く", paths);
    }
    Ok(())
}

/// 旧版 `kind_problems`(635 行)。
fn kind_problems(guard: &mut Guard<'_>, prepared: &Prepared) -> Result<()> {
    refuse_binary(prepared)?;
    let mut bad = Vec::new();
    for path in &prepared.problem_paths {
        let entry = read_entry(guard, path)?;
        if !matches!(entry, Entry::Missing | Entry::Regular { .. }) {
            bad.push(path.clone());
        }
    }
    if !bad.is_empty() {
        return refuse(NOT_REGULAR, bad);
    }
    Ok(())
}

/// 衝突の項目が残っていれば止まる。出すパスは、旧版と同じく読み直す。
fn refuse_unmerged(guard: &mut Guard<'_>) -> Result<()> {
    if !unmerged_paths(guard)?.is_empty() {
        let paths = unmerged_paths(guard)?.into_keys();
        return refuse("衝突の項目が残っている", paths);
    }
    Ok(())
}

/// 衝突の外の index が、`merge` の直後と違えば止まる。
fn refuse_changed_index(guard: &mut Guard<'_>, prepared: &Prepared) -> Result<()> {
    if lit(&index_digest(guard, &prepared.problem_paths)?) != prepared.index_sha256 {
        return Err(fail("衝突の外のインデックスが merge の直後と違う"));
    }
    Ok(())
}

/// 旧版 `commit_merge`(687 行)。用意の済んだ取り込みを commit にし、その番号を返す。
///
/// commit の後の確かめで止まっても、作った commit は残る。
pub fn commit_merge(
    guard: &mut Guard<'_>,
    branch: &[u32],
    work: &str,
    base: &str,
    patterns: &[Cps],
    prepared: &Prepared,
) -> Result<String> {
    let bad = secret_index_check(guard, work, base, patterns)?;
    if !bad.is_empty() {
        return Err(unknown_secret(bad).into());
    }
    let problem = &prepared.problem_paths;
    let secret = excluded_paths(guard, problem.iter().cloned(), patterns)?;
    if !secret.is_empty() {
        let message = "衝突したパスが機密の除外に当たる(中身は読まない)";
        refuse(message, secret)?;
    }
    refuse_unmerged(guard)?;
    if !tracked_clean(guard, true)? {
        return Err(fail("追跡しているファイルにステージしていない変更がある"));
    }
    refuse_changed_index(guard, prepared)?;
    let marked = marker_paths(guard, problem)?;
    if !marked.is_empty() {
        refuse("衝突の印が残っている", marked)?;
    }
    if prepared.conflict {
        kind_problems(guard, prepared)?;
    }
    let tree = stripped(&git(guard, &[], &["write-tree"])?)?;
    net(guard, &["commit", "--no-edit", "--cleanup=strip"], &[])?;
    let head = rev_parse(guard, "HEAD")?;
    let symbolic = ["symbolic-ref", "--quiet", "HEAD"];
    let (code, current) = git_rc(guard, &[], &symbolic, guard.limits.git)?;
    let line = git(guard, &[], &["rev-list", "--parents", "-n", "1", "HEAD"])?;
    let parents = words(&line)?;
    if let Some(head) = head
        && code == 0
        && lit(&stripped(&current)?) == branch_ref(branch)
        && parents.get(1..).unwrap_or_default() == [work, base]
        && is_at(guard, b"HEAD^{tree}", &tree)?
    {
        git_env_unchanged(guard)?;
        return Ok(head);
    }
    Err(fail("取り込みの commit の親か tree が想定と違う"))
}

/// 機密のパスの index が、どちらの側とも違うときの終わり方(終了 4)。
pub fn unknown_secret(paths: Vec<Cps>) -> Stop {
    let message = "機密のパスにレビューも照合もできない変更が入る";
    Stop::new(4, message, "secret-overlap").paths(paths)
}

/// 旧版 `cmd_stage_resolved`(864 行)。
pub fn stage_resolved(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let found = resolution_preconditions(guard, args)?;
    let problem = &found.prepared.problem_paths;
    refuse_binary(&found.prepared)?;
    let secret = excluded_paths(guard, problem.iter().cloned(), &found.patterns)?;
    if !secret.is_empty() {
        refuse("衝突したパスが機密の除外に当たる", secret)?;
    }
    // 消した物は index から消し、残した物はステージする。
    let mut plan: Vec<(bool, &Cps)> = Vec::new();
    let mut marked = Vec::new();
    for path in problem {
        match read_entry(guard, path)? {
            Entry::Missing => plan.push((false, path)),
            Entry::Regular { data, .. } => {
                if has_marker(&data) {
                    marked.push(path.clone());
                }
                plan.push((true, path));
            }
            Entry::Symlink(_) | Entry::Other => refuse(NOT_REGULAR, [path.clone()])?,
        }
    }
    if !marked.is_empty() {
        refuse("衝突の印が残っている", marked)?;
    }
    refuse_changed_index(guard, &found.prepared)?;
    let outside: BTreeSet<Cps> = status_entries(guard)?
        .into_iter()
        .filter(|entry| entry.worktree != u32::from(' ') && !problem.contains(&entry.path))
        .map(|entry| entry.path)
        .collect();
    if !outside.is_empty() {
        refuse("衝突の外にステージしていない変更がある", outside)?;
    }
    for (add, path) in plan {
        let path = fs_bytes(path)?;
        if add {
            git(guard, &FS_FLAGS, &[&b"add"[..], b"--", &path])?;
        } else {
            git(
                guard,
                &[],
                &[b"update-index", &b"--force-remove"[..], b"--", &path],
            )?;
        }
    }
    refuse_unmerged(guard)?;
    let fields = [
        ("head", text_of(&found.reviewed)),
        ("problem_paths", texts(problem.clone())),
    ];
    guard.finish(0, "resolved", &fields)
}

/// 旧版 `cmd_commit`(901 行)。
pub fn commit(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let found = resolution_preconditions(guard, args)?;
    let fork = found.result.get_str("merge_base").cloned();
    guard.set("merge_base", fork.unwrap_or(PyValue::None));
    let head = commit_merge(
        guard,
        &found.branch,
        &found.reviewed,
        &found.base,
        &found.patterns,
        &found.prepared,
    )?;
    let fields = [
        ("head", text_of(&head)),
        ("overlap", list_or_empty(&found.result, "overlap")),
        ("problem_paths", texts(found.prepared.problem_paths)),
    ];
    guard.finish(0, "committed", &fields)
}
