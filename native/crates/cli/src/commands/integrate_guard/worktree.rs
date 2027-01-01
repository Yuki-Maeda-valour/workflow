//! `worktree`(旧版 953〜999 行)。作業ツリーが HEAD と同じか、基準から許したパスだけが変わったかを確かめる。
use super::args::Args;
use super::child::{FS_FLAGS, git, git_rc, precheck};
use super::files::{branch_ref, content_mismatches, read_json_file, str_list};
use super::readers::{merge_head, nul_list, rev_parse, status_entries, stripped};
use super::secrets::excluded_paths;
use super::{
    Cps, Guard, Result, Stop, as_text, check_eres, check_name, check_oids, fail, holds, text_of,
    texts,
};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::lit;
use std::collections::{BTreeSet, HashSet};

const LABEL: &str = "基準のファイル";

/// 旧版の `STATE_FILES`(39 行)の `search`。
fn is_state_file(path: &[u32]) -> bool {
    // `$` は、末尾の改行の前にも当たる。
    let ends = |rest: &[u32]| rest.is_empty() || rest == [0x0a];
    let starts = (0..path.len()).filter(|&at| at == 0 || path[at - 1] == 0x2f);
    starts.into_iter().any(|at| {
        let Some(rest) = path[at..].strip_prefix(&lit(".claude/")[..]) else {
            return false;
        };
        let reviews = rest.strip_prefix(&lit("reviews")[..]);
        reviews.is_some_and(|rest| ends(rest) || rest[0] == 0x2f)
            || [
                "grasp.md",
                "settings.local.json",
                ".understand-project-done",
            ]
            .iter()
            .any(|name| rest.strip_prefix(&lit(name)[..]).is_some_and(ends))
    })
}

fn refuse(message: &str, paths: impl IntoIterator<Item = Cps>) -> Result<i64> {
    Err(Stop::refused(message)
        .paths(paths.into_iter().collect())
        .into())
}

/// `set(args.allow_path)`。
fn allowed_paths(args: &Args) -> Result<HashSet<Cps>> {
    let mut allowed = HashSet::new();
    for value in args.values("allow_path") {
        let Some(path) = as_text(&value) else {
            return Err(PyException::type_error("unhashable type: 'list'").into());
        };
        allowed.insert(path.to_vec());
    }
    Ok(allowed)
}

pub fn run(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let [head] = check_oids(args, ["head"])?;
    let branch = check_name(args, "branch")?;
    let patterns = check_eres(args)?;
    guard.set("head", text_of(&head));
    guard.set("exclude_ere", texts(patterns.clone()));
    precheck(guard)?;
    let seconds = guard.limits.git;
    let symbolic = ["symbolic-ref", "--quiet", "HEAD"];
    let (code, out) = git_rc(guard, &[], &symbolic, seconds)?;
    if code != 0 || lit(&stripped(&out)?) != branch_ref(&branch) {
        return Err(fail("今のブランチが固定ブランチでない"));
    }
    if rev_parse(guard, "HEAD")?.as_ref() != Some(&head) {
        return Err(fail("HEAD が --head と違う"));
    }
    if merge_head(guard)?.is_some() {
        return Err(fail("途中の merge が残っている"));
    }
    let staged = ["diff-index", "--cached", "--name-only", "-z", "HEAD"];
    if !git(guard, &[], &staged)?.is_empty() {
        return Err(fail("ステージした変更がある"));
    }
    let entries = status_entries(guard)?;
    let changed: BTreeSet<Cps> = entries.into_iter().map(|entry| entry.path).collect();
    let others = ["ls-files", "-o", "--exclude-standard", "-z", "--full-name"];
    let mut untracked = nul_list(&git(guard, &FS_FLAGS, &others)?)?;
    untracked.retain(|path| !is_state_file(path));
    let allowed = allowed_paths(args)?;
    // 基準は、ファイルの中身を読む前に確かめる。
    let mut baseline = None;
    if args.given("baseline") {
        let expected = args.pattern_text("expect_baseline_sha256")?;
        let label = "--baseline のファイル";
        let found = read_json_file(guard, || args.path_text("baseline"), &expected, label)?;
        if !holds(&found, "head", &head) {
            return Err(fail("基準の head が --head と違う"));
        }
        let held = str_list(&found, "exclude_ere", LABEL)?;
        if held.iter().any(|value| !patterns.contains(value)) {
            return Err(fail(
                "--exclude-ere が基準の exclude_ere を含まない(機密の指定を落とせない)",
            ));
        }
        baseline = Some(found);
    }
    let bad = content_mismatches(guard, "HEAD", &patterns, &allowed)?;
    guard.set("changed_paths", texts(changed.iter().cloned().collect()));
    guard.set("untracked", texts(untracked.clone()));
    if !bad.is_empty() {
        return refuse("作業ツリーの中身が HEAD と違う", bad);
    }
    let Some(baseline) = baseline else {
        if !changed.is_empty() {
            return refuse("追跡しているファイルに変更がある", changed);
        }
        return guard.finish(0, "ok", &[]);
    };
    let before = str_list(&baseline, "untracked", LABEL)?;
    let before: BTreeSet<Cps> = before.into_iter().collect();
    let untracked: BTreeSet<Cps> = untracked.into_iter().collect();
    // 増えた未追跡と、追跡の変更。
    let touched: BTreeSet<Cps> = untracked
        .difference(&before)
        .chain(&changed)
        .cloned()
        .collect();
    let outside: Vec<Cps> = touched
        .iter()
        .filter(|path| !allowed.contains(*path))
        .cloned()
        .collect();
    if !outside.is_empty() {
        return refuse("許していないパスが変わっている", outside);
    }
    let secret = excluded_paths(guard, touched, &patterns)?;
    if !secret.is_empty() {
        return refuse("機密のパスが変わっている", secret);
    }
    let gone: Vec<Cps> = before.difference(&untracked).cloned().collect();
    if !gone.is_empty() {
        return refuse("基準にあった未追跡のパスが消えている", gone);
    }
    guard.finish(0, "ok", &[])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn state_files_are_found_like_the_legacy_search() {
        for path in [
            ".claude/reviews",
            ".claude/reviews/x",
            "a/.claude/reviews/x",
            ".claude/grasp.md",
            ".claude/grasp.md\n",
            "a/.claude/settings.local.json",
            ".claude/.understand-project-done",
        ] {
            assert!(is_state_file(&lit(path)), "{path:?}");
        }
        for path in [
            "",
            "x.claude/reviews",
            ".claude/reviews2",
            ".claude/grasp.md/x",
            ".claude/grasp.md\n\n",
            ".claude/graspxmd",
            "claude/reviews",
        ] {
            assert!(!is_state_file(&lit(path)), "{path:?}");
        }
    }
}
