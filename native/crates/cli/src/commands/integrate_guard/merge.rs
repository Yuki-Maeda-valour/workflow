//! `merge`(旧版 645〜684・719〜859 行)。取り込み先の最新を、レビュー済みの作業ブランチへ取り込む。
use super::args::Args;
use super::child::{
    config_digest, git, git_env_unchanged, git_rc, net, net_rc, precheck, prepare_git_env,
};
use super::files::{Entry, branch_ref, read_entry};
use super::index::{index_digest, unmerged_paths};
use super::inject::sites;
use super::origin::origin_checked;
use super::readers::{
    fs_bytes, merge_bases, merge_head, nul_list, raw_diff, rev_parse, stripped, tree_entries,
    verify_integration,
};
use super::resolve::{Prepared, commit_merge, unknown_secret};
use super::secrets::{excluded_paths, extend_columns, secret_globs};
use super::state::{
    has_opening_marker, head_checked, is_at, require_clean_content, secret_index_check,
    tracked_clean,
};
use super::{
    Cps, Failure, Guard, PyValue, Result, Stop, check_eres, check_name, check_oids, fail,
    fail_from, text_of, texts,
};
use crate::commands::environment_guard::pyops::{concat, lit, text};
use crate::commands::environment_guard::pystr::{decode_fs, to_string};
use dev_workflow_platform::environment_guard::S_IFDIR;
use std::collections::BTreeSet;
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;

const LEFT_BEHIND: &str = "取り込みの途中の状態が残った";
const FAILED_MIDWAY: &str = "取り込みの途中で失敗した";

/// 旧版の `REPO`(36 行)の `fullmatch`。
fn is_repo(value: &[u32]) -> bool {
    let good = |part: &[u32], marks: &str| {
        let allowed = |code: &u32| {
            char::from_u32(*code).is_some_and(|c| c.is_ascii_alphanumeric() || marks.contains(c))
        };
        !part.is_empty() && part.iter().all(allowed)
    };
    let parts: Vec<&[u32]> = value.split(|&code| code == 0x2f).collect();
    matches!(parts[..], [host, owner, name] if good(host, ".-") && good(owner, "._-") && good(name, "._-"))
}

/// 旧版 `merge_driver_refused`(719 行)。設定された merge driver があれば止まる。
fn merge_driver_refused(guard: &mut Guard<'_>) -> Result<()> {
    let args = [
        "config",
        "--null",
        "--name-only",
        "--get-regexp",
        r"^merge\.",
    ];
    let (code, out) = git_rc(guard, &[], &args, guard.limits.git)?;
    if !matches!(code, 0 | 1) {
        return Err(fail("git config を読めない"));
    }
    if names_a_driver(&nul_list(&out)?) {
        return Err(fail("merge driver の設定がある(人が取り込む)"));
    }
    Ok(())
}

fn names_a_driver(names: &[Cps]) -> bool {
    names.iter().any(|key| {
        // 比べる相手は ASCII だけなので、ASCII の小文字化で足りる。
        let key = to_string(key).to_ascii_lowercase();
        key == "merge.default" || (key.starts_with("merge.") && key.ends_with(".driver"))
    })
}

/// 旧版 `fetch_settings_checked`。`fetch` が見る設定は、作業を始める前に控えた物のままであること。
fn fetch_settings_checked(guard: &mut Guard<'_>, expected: Option<Cps>) -> Result<()> {
    if let Some(expected) = expected {
        return config_digest(guard, &fs_bytes(&expected)?);
    }
    let args = ["config", "--null", "--show-scope", "--includes", "--list"];
    let items = nul_list(&git(guard, &[], &args)?)?;
    if !items.len().is_multiple_of(2) {
        return Err(fail("git config を読めない"));
    }
    if items
        .chunks(2)
        .any(|pair| is_local_helper(&pair[0], &pair[1]))
    {
        return Err(fail(
            "接続の補助の設定がリポジトリの中にある(--config-digest を渡すか、人が取り込む)",
        ));
    }
    Ok(())
}

/// リポジトリの中(`local`・`worktree`)にある、接続の補助のプログラムの設定か。`item` は `<名前>\n<値>`。
fn is_local_helper(scope: &[u32], item: &[u32]) -> bool {
    let key = item.split(|&code| code == 0x0a).next().unwrap_or_default();
    let key = to_string(key).to_ascii_lowercase();
    matches!(to_string(scope).as_str(), "local" | "worktree")
        && (matches!(key.as_str(), "core.askpass" | "core.gitproxy")
            || (key.starts_with("credential.") && key.ends_with(".helper")))
}

/// 旧版の `sha256:[0-9a-f]{64}` の `fullmatch`。
fn is_digest(value: &[u32]) -> bool {
    value.len() == 71
        && value.starts_with(&lit("sha256:"))
        && value[7..]
            .iter()
            .all(|code| matches!(code, 0x30..=0x39 | 0x61..=0x66))
}

/// 旧版 `abort_if_merging`(645 行)。途中の取り込みがあれば取り消す。
fn abort_if_merging(guard: &mut Guard<'_>) -> Result<()> {
    if merge_head(guard)?.is_none() {
        return Ok(());
    }
    // 設定が変わった後かもしれないので、控えた組を使わずに作り直す。
    guard.git_envs.forget();
    let code = match net_rc(guard, &["merge", "--abort"], &[]) {
        Err(Failure::Stop(_)) => -1,
        other => other?,
    };
    if code != 0 {
        return Err(fail(LEFT_BEHIND));
    }
    Ok(())
}

/// 取り込みの途中の失敗の後始末(旧版 851〜858 行)。レビューが要る終わり方だけは、途中のまま残す。
pub fn given_up(guard: &mut Guard<'_>, failure: Failure) -> Failure {
    if matches!(&failure, Failure::Stop(stop) if stop.code == 3) {
        return failure;
    }
    if let Err(second) = abort_if_merging(guard) {
        return second.during(failure.exception());
    }
    match failure {
        Failure::Stop(_) => failure,
        Failure::Py(error) => fail_from(FAILED_MIDWAY, error),
    }
}

/// 旧版 `name_collisions`(657 行)。取り込み先が足すパスのうち、作業ツリーに同じ名前の物があるパス。
fn name_collisions(
    guard: &mut Guard<'_>,
    work: &str,
    base: &str,
    bases: &[String],
) -> Result<Vec<Cps>> {
    let ours = tree_entries(guard, work)?;
    let theirs = tree_entries(guard, base)?;
    let mut forks = Vec::new();
    for fork in bases {
        forks.push(tree_entries(guard, fork)?);
    }
    let mut found = Vec::new();
    for (path, entry) in &theirs {
        let changed = forks.iter().any(|fork| fork.get(path) != Some(entry));
        if !ours.contains_key(path) && changed && is_taken(guard, path)? {
            found.push(path.clone());
        }
    }
    Ok(found)
}

/// 名前を 1 段ずつ見る。無ければ使える。フォルダでない物・最後の段にある物・見られない物は、ぶつかると数える。
fn is_taken(guard: &mut Guard<'_>, path: &[u32]) -> Result<bool> {
    let mut current = decode_fs(&guard.root);
    let parts: Vec<&[u32]> = path.split(|&code| code == 0x2f).collect();
    for (index, part) in parts.iter().enumerate() {
        if current.last() != Some(&0x2f) {
            current.push(0x2f);
        }
        current.extend_from_slice(part);
        let raw = fs_bytes(&current)?;
        let info = guard.call(sites::NAME_COLLISIONS_LSTAT, &current, || {
            std::fs::symlink_metadata(OsStr::from_bytes(&raw))
        });
        match info {
            Err(error) if error.type_name == "FileNotFoundError" => return Ok(false),
            Err(error) if error.is_instance("OSError") => return Ok(true),
            Err(error) => return Err(error.into()),
            Ok(info) => {
                let folder = info.mode() & 0o170_000 == S_IFDIR;
                if index == parts.len() - 1 || !folder {
                    return Ok(true);
                }
            }
        }
    }
    Ok(false)
}

/// 取り込みの始めに決まり、最後まで変わらない値。
struct Merging {
    branch: Cps,
    /// レビュー済みの作業の commit。
    work: String,
    /// 取り込み先の最新の commit。
    base: String,
    /// 共通の祖先。
    bases: Vec<String>,
    /// 作業と取り込み先の両方が変えたパス。
    overlap: Vec<Cps>,
    patterns: Vec<Cps>,
}

impl Merging {
    /// 共通の祖先が 1 つなら、その番号。
    fn fork(&self) -> PyValue {
        match &self.bases[..] {
            [fork] => text_of(fork),
            _ => PyValue::None,
        }
    }

    /// 旧版 `needs_review`(680 行)。
    fn needs_review(
        &self,
        guard: &mut Guard<'_>,
        reason: &'static str,
        problem: Vec<Cps>,
        binary: Vec<Cps>,
    ) -> Result<Failure> {
        let digest = index_digest(guard, &problem)?;
        let message = "取り込みの途中で止めた(レビューが要る)";
        let mut stop = Stop::new(3, message, "needs-review")
            .field("head", text_of(&self.work))
            .field("merge_base", self.fork())
            .field("overlap", texts(self.overlap.clone()))
            .paths(problem)
            .field("binary_conflicts", texts(binary))
            .field("index_sha256", text_of(&digest));
        stop.reason = Some(reason);
        Ok(stop.into())
    }

    /// `git merge` の後の、中断の範囲の全部(旧版 807〜850 行)。戻り値は作った commit の番号。
    fn completed(&self, guard: &mut Guard<'_>, code: i32, timed_out: bool) -> Result<String> {
        if timed_out {
            return Err(fail(FAILED_MIDWAY));
        }
        git_env_unchanged(guard)?;
        if merge_head(guard)?.as_ref() != Some(&self.base)
            || (code != 0 && unmerged_paths(guard)?.is_empty())
        {
            return Err(fail("merge の状態が想定と違う"));
        }
        precheck(guard)?;
        let bad = secret_index_check(guard, &self.work, &self.base, &self.patterns)?;
        if !bad.is_empty() {
            return Err(unknown_secret(bad).field("merge_base", self.fork()).into());
        }
        let conflicts = unmerged_paths(guard)?;
        if !conflicts.is_empty() {
            let mut binary = Vec::new();
            for (path, stages) in &conflicts {
                // 両方の側に中身があるのに、解くための印が無い物。
                if stages.contains(&2) && stages.contains(&3) {
                    let entry = read_entry(guard, path)?;
                    if !matches!(entry, Entry::Regular { data, .. } if has_opening_marker(&data)) {
                        binary.push(path.clone());
                    }
                }
            }
            let problem = conflicts.into_keys().collect();
            return Err(self.needs_review(guard, "conflict", problem, binary)?);
        }
        if self.bases.len() != 1 {
            let reason = "multiple-merge-bases";
            return Err(self.needs_review(guard, reason, Vec::new(), Vec::new())?);
        }
        let tree = stripped(&git(guard, &[], &["write-tree"])?)?;
        let (work, base, patterns) = (&self.work, &self.base, &self.patterns);
        let mismatch = verify_integration(guard, work, base, &tree, patterns, false)?;
        if let Some(paths) = mismatch {
            return Err(self.needs_review(guard, "diff-changed", paths, Vec::new())?);
        }
        let clean = Prepared {
            conflict: false,
            problem_paths: Vec::new(),
            binary_conflicts: Vec::new(),
            index_sha256: lit(&index_digest(guard, &[])?),
        };
        commit_merge(guard, &self.branch, work, base, patterns, &clean)
    }
}

/// `git merge-base --is-ancestor`。
fn is_ancestor(guard: &mut Guard<'_>, old: &str, new: &str) -> Result<bool> {
    let args = ["merge-base", "--is-ancestor", old, new];
    match git_rc(guard, &[], &args, guard.limits.git)?.0 {
        0 => Ok(true),
        1 => Ok(false),
        _ => Err(fail("git merge-base が失敗した")),
    }
}

/// 旧版 `cmd_merge`(746 行)。
pub fn run(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let [work] = check_oids(args, ["reviewed_sha"])?;
    let branch = check_name(args, "branch")?;
    let base_name = check_name(args, "base")?;
    let patterns = check_eres(args)?;
    let repo = args.pattern_text("repo")?;
    if !is_repo(&repo) {
        return Err(fail("--repo が host/owner/name の形でない"));
    }
    let digest = args
        .given("config_digest")
        .then(|| args.pattern_text("config_digest"))
        .transpose()?;
    if digest.as_ref().is_some_and(|digest| !is_digest(digest)) {
        return Err(fail("--config-digest が固定設定ダイジェストの形でない"));
    }
    guard.set("base", text(base_name.clone()));
    guard.set("reviewed_sha", text_of(&work));
    guard.set("exclude_ere", texts(patterns.clone()));
    precheck(guard)?;
    head_checked(guard, &branch, &work)?;
    merge_driver_refused(guard)?;
    if merge_head(guard)?.is_some() {
        return Err(fail("途中の merge が残っている"));
    }
    if !tracked_clean(guard, false)? {
        return Err(fail("追跡しているファイルに未 commit の変更がある"));
    }
    require_clean_content(guard, &work, &patterns)?;
    origin_checked(guard, &to_string(&repo))?;
    fetch_settings_checked(guard, digest)?;
    // ここから、取り込み先の参照が動く。
    let name = fs_bytes(&base_name)?;
    let refspec = [b"+refs/heads/", &name[..], b":refs/remotes/origin/", &name].concat();
    let fetch: [&[u8]; 6] = [
        b"fetch",
        b"--no-tags",
        b"--no-recurse-submodules",
        b"--no-write-fetch-head",
        b"origin",
        &refspec,
    ];
    net(guard, &fetch, &[b"--net"])?;
    let latest = [b"refs/remotes/origin/", &name[..], b"^{commit}"].concat();
    let Some(base) = rev_parse(guard, latest)? else {
        return Err(fail("取り込み先の最新を取れない"));
    };
    guard.set("base_sha", text_of(&base));
    let held = secret_globs(guard, None)?;
    let wanted = secret_globs(guard, Some(&base))?;
    let columns = extend_columns(guard, &held, &patterns, wanted)?;
    let patterns = columns.eres;
    guard.set("exclude_ere", texts(patterns.clone()));
    guard.set("exclude_globs", texts(columns.globs));
    guard.set("added_globs", texts(columns.added));
    if is_ancestor(guard, &base, &work)? {
        let fields = [("head", text_of(&work)), ("merge_base", text_of(&base))];
        return guard.finish(0, "up-to-date", &fields);
    }
    if is_ancestor(guard, &work, &base)? {
        return Err(fail("作業が取り込み先に含まれている(PR の差分が空になる)"));
    }
    let bases = merge_bases(guard, &work, &base)?;
    if bases.is_empty() {
        return Err(fail("共通の祖先が無い"));
    }
    let (mut ours, mut theirs) = (BTreeSet::new(), BTreeSet::new());
    for fork in &bases {
        ours.extend(raw_diff(guard, fork, &work)?.into_keys());
        theirs.extend(raw_diff(guard, fork, &base)?.into_keys());
    }
    let merging = Merging {
        branch,
        work,
        base,
        bases,
        overlap: ours.intersection(&theirs).cloned().collect(),
        patterns,
    };
    let paths = merging.overlap.iter().cloned();
    let secret = excluded_paths(guard, paths, &merging.patterns)?;
    if !secret.is_empty() {
        let message = "機密のパスを作業と取り込み先の両方が変えた";
        let stop = Stop::new(4, message, "secret-overlap").paths(secret.into_iter().collect());
        return Err(stop.field("merge_base", merging.fork()).into());
    }
    let collisions = name_collisions(guard, &merging.work, &merging.base, &merging.bases)?;
    if !collisions.is_empty() {
        let message = "取り込み先が足すファイルと同じ名前のものが作業ツリーにある";
        return Err(Stop::refused(message).paths(collisions).into());
    }
    integrate(guard, &merging, &base_name)
}

/// `git merge` から後(旧版 794〜859 行)。
fn integrate(guard: &mut Guard<'_>, merging: &Merging, base_name: &[u32]) -> Result<i64> {
    let message = concat(&[
        &lit("Merge remote-tracking branch 'origin/"),
        base_name,
        &lit("' into "),
        &merging.branch,
    ]);
    let message = fs_bytes(&message)?;
    let line: [&[u8]; 11] = [
        b"merge",
        b"-s",
        b"ort",
        b"--no-ff",
        b"--no-commit",
        b"--no-squash",
        b"--no-autostash",
        b"--no-verify-signatures",
        b"-m",
        &message,
        merging.base.as_bytes(),
    ];
    let branch = fs_bytes(&merging.branch)?;
    // 組を作れない失敗を、始めた取り込みの失敗と分ける。
    prepare_git_env(guard, &[b"--merge-branch", &branch])?;
    // 時間切れと起動の失敗だけは、残った物を見てから決める。`SIGINT` は受け止めない。
    let (code, timed_out) = match net_rc(guard, &line, &[b"--merge-branch", &branch]) {
        Err(Failure::Stop(_)) => (-1, true),
        other => (other?, false),
    };
    // この確かめ自身の失敗では、取り消さない。
    if merge_head(guard)?.is_none() {
        let branch = fs_bytes(&branch_ref(&merging.branch))?;
        let untouched = !timed_out
            && is_at(guard, b"HEAD", &merging.work)?
            && is_at(guard, &branch, &merging.work)?
            && tracked_clean(guard, false)?;
        return Err(fail(if untouched {
            "取り込みを始められない(作業ツリーは変わっていない)"
        } else {
            LEFT_BEHIND
        }));
    }
    let head = match merging.completed(guard, code, timed_out) {
        Ok(head) => head,
        Err(failure) => return Err(given_up(guard, failure)),
    };
    let fields = [
        ("head", text_of(&head)),
        ("merge_base", text_of(&merging.bases[0])),
        ("overlap", texts(merging.overlap.clone())),
    ];
    guard.finish(0, "merged", &fields)
}

#[cfg(test)]
mod tests {
    use super::super::inject::Phase;
    use super::super::testing::{Once, Scratch};
    use super::*;
    use crate::commands::environment_guard::pystr::cps;
    use std::os::unix::fs::symlink;

    #[test]
    fn a_repository_has_a_host_an_owner_and_a_name() {
        for good in ["github.com/o/r", "h-1/a_b/c.d", "h/../."] {
            assert!(is_repo(&cps(good)), "{good}");
        }
        for bad in [
            "", "o/r", "h/o/r/x", "h/o/", "/o/r", "h_1/o/r", "h/o/r\n", "h/o/あ", "h:1/o/r",
        ] {
            assert!(!is_repo(&cps(bad)), "{bad:?}");
        }
    }

    #[test]
    fn a_driver_is_found_by_its_key_without_case() {
        for refused in [
            "merge.default",
            "merge.x.driver",
            "merge.x y.driver",
            "merge.a\nb.DRIVER",
            "merge.DEFAULT",
            "merge.X.y.Driver",
            "merge..driver",
        ] {
            assert!(
                names_a_driver(&[cps("merge.ff"), cps(refused)]),
                "{refused:?}"
            );
        }
        for ignored in [
            "",
            "merge.ff",
            "merge.x.name",
            "merge.x.driver2",
            "merge.default2",
            "merge.x.recursive",
        ] {
            assert!(!names_a_driver(&[cps(ignored)]), "{ignored:?}");
        }
        assert!(names_a_driver(&[decode_fs(b"merge.\xff.driver")]));
    }

    #[test]
    fn a_connection_helper_inside_the_repository_is_found() {
        for (scope, item, found) in [
            ("local", "core.askpass\n/x", true),
            ("worktree", "core.gitproxy\nx", true),
            ("local", "credential.helper\nx", true),
            ("local", "credential.https://h.Helper\nx", true),
            ("local", "credential.helper", true),
            ("local", "credential.https://a\nb", false),
            ("local", "credential.usehttppath\ntrue", false),
            ("local", "core.sshcommand\nx", false),
            ("global", "credential.helper\nx", false),
            ("system", "core.askpass\nx", false),
        ] {
            assert_eq!(
                is_local_helper(&cps(scope), &cps(item)),
                found,
                "{scope} {item:?}"
            );
        }
        assert!(is_digest(&cps(&format!("sha256:{}", "0a".repeat(32)))));
        for bad in [
            "",
            "sha256:",
            &"a".repeat(71),
            &format!("sha256:{}", "A".repeat(64)),
        ] {
            assert!(!is_digest(&cps(bad)), "{bad}");
        }
    }

    #[test]
    fn a_name_is_free_only_below_real_folders() {
        let dir = Scratch::new();
        let repo = dir.repo();
        std::fs::create_dir(repo.join("d")).unwrap();
        std::fs::write(repo.join("d/f"), "").unwrap();
        symlink("nowhere", repo.join("link")).unwrap();
        symlink("d", repo.join("to-d")).unwrap();
        let mut guard = dir.guard();
        for (name, taken) in [
            ("new", false),
            ("d/new", false),
            ("new/x", false),
            ("d/f", true),
            ("d", true),
            ("d/f/x", true),
            ("link", true),
            ("link/x", true),
            ("to-d/new", true),
        ] {
            let found = is_taken(&mut guard, &cps(name)).ok().unwrap();
            assert_eq!(found, taken, "{name}");
        }
        // 見られない物は、ぶつかると数える。無い物(`ENOENT`)だけを、空きと数える。
        for (errno, taken) in [(13, true), (2, false)] {
            guard.inject = Box::new(Once {
                site: sites::NAME_COLLISIONS_LSTAT,
                phase: Phase::Before,
                n: 1,
                act: move || Some(errno),
            });
            let found = is_taken(&mut guard, &cps("d/new")).ok().unwrap();
            assert_eq!(found, taken, "{errno}");
        }
    }
}
