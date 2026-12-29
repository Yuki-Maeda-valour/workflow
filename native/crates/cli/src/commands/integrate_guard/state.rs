//! 作業ツリー・ブランチ・index の共通の確かめ(旧版 480〜493・500〜501・514〜540 行)。
use super::child::git_rc;
use super::files::{Entry, branch_ref, content_mismatches, read_entry};
use super::index::index_entries;
use super::readers::{TreeEntry, fs_bytes, rev_parse, status_entries, stripped, tree_entries};
use super::secrets::excluded_paths;
use super::{Cps, Guard, Result, Stop, fail};
use crate::commands::environment_guard::pyops::lit;
use std::collections::{BTreeMap, HashSet};

/// 旧版の `MERGE_MARKER`(41 行)。
const OPENING: &[u8] = b"<<<<<<< ";
/// 旧版の `MARKERS`(40 行)。
const MARKERS: [&[u8]; 3] = [OPENING, b"||||||| ", b">>>>>>> "];

fn has_line(data: &[u8], markers: &[&[u8]]) -> bool {
    data.split(|&byte| byte == b'\n')
        .any(|line| markers.iter().any(|marker| line.starts_with(marker)))
}

/// 衝突の印のどれかが行の頭にあるか。
pub fn has_marker(data: &[u8]) -> bool {
    has_line(data, &MARKERS)
}

/// 衝突の始まりの印が行の頭にあるか。
pub fn has_opening_marker(data: &[u8]) -> bool {
    has_line(data, &[OPENING])
}

/// 旧版 `require_clean_content`(480 行)。
pub fn require_clean_content(guard: &mut Guard<'_>, head: &str, patterns: &[Cps]) -> Result<()> {
    let bad = content_mismatches(guard, head, patterns, &HashSet::new())?;
    if !bad.is_empty() {
        let message = "作業ツリーの中身が HEAD と違う(改行の変換・LFS の実体など)";
        return Err(Stop::refused(message).paths(bad).into());
    }
    Ok(())
}

/// 旧版 `head_checked`(488 行)。
pub fn head_checked(guard: &mut Guard<'_>, branch: &[u32], reviewed: &str) -> Result<()> {
    let args = ["symbolic-ref", "--quiet", "HEAD"];
    let (code, out) = git_rc(guard, &[], &args, guard.limits.git)?;
    if code != 0 || lit(&stripped(&out)?) != branch_ref(branch) {
        return Err(fail("今のブランチが固定ブランチでない"));
    }
    if !is_at(guard, &fs_bytes(&branch_ref(branch))?, reviewed)?
        || !is_at(guard, b"HEAD", reviewed)?
    {
        return Err(fail("固定ブランチがレビュー済み SHA と一致しない"));
    }
    Ok(())
}

/// `rev_parse(root, rev) == oid`。
pub fn is_at(guard: &mut Guard<'_>, rev: &[u8], oid: &str) -> Result<bool> {
    Ok(rev_parse(guard, rev)?.as_deref() == Some(oid))
}

/// 旧版 `tracked_clean`(500 行)。`unstaged_only` は、ステージしていない変更だけを数えるか。
pub fn tracked_clean(guard: &mut Guard<'_>, unstaged_only: bool) -> Result<bool> {
    let entries = status_entries(guard)?;
    let counted = |worktree: u32| !unstaged_only || worktree != u32::from(' ');
    Ok(!entries.iter().any(|entry| counted(entry.worktree)))
}

/// 旧版 `secret_index_check`(514 行)。機密のパスの index の項目が、作業 `work` か取り込み先 `base` の項目と同じでない物。
pub fn secret_index_check(
    guard: &mut Guard<'_>,
    work: &str,
    base: &str,
    patterns: &[Cps],
) -> Result<Vec<Cps>> {
    let ours = tree_entries(guard, work)?;
    let theirs = tree_entries(guard, base)?;
    let mut index: BTreeMap<Cps, Vec<(TreeEntry, u32)>> = BTreeMap::new();
    for entry in index_entries(guard)? {
        let (mode, oid) = (entry.mode, entry.oid);
        let rows = index.entry(entry.path).or_default();
        rows.push((TreeEntry { mode, oid }, entry.stage));
    }
    let paths = ours.keys().chain(theirs.keys()).chain(index.keys());
    let paths: Vec<Cps> = paths.cloned().collect();
    let secret = excluded_paths(guard, paths, patterns)?;
    let unknown = |path: &Cps| {
        let rows = index.get(path).map(Vec::as_slice).unwrap_or_default();
        let now = rows.first().map(|(entry, _)| entry);
        rows.iter().any(|(_, stage)| *stage != 0)
            || (now != ours.get(path) && now != theirs.get(path))
    };
    Ok(secret.into_iter().filter(unknown).collect())
}

/// 旧版 `marker_paths`(533 行)。通常ファイルのうち、衝突の印が残る物。
pub fn marker_paths(guard: &mut Guard<'_>, paths: &[Cps]) -> Result<Vec<Cps>> {
    let mut found = Vec::new();
    for path in paths {
        if let Entry::Regular { data, .. } = read_entry(guard, path)?
            && has_marker(&data)
        {
            found.push(path.clone());
        }
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Scratch, message, strings};
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    #[test]
    fn a_marker_counts_only_at_the_head_of_a_line() {
        for text in ["<<<<<<< x", "a\n||||||| \n", "a\r\n>>>>>>> b", "<<<<<<<  "] {
            assert!(has_marker(text.as_bytes()), "{text:?}");
        }
        for text in [
            "",
            "<<<<<<<",
            "<<<<<<<\tx",
            " <<<<<<< x",
            "=======\n",
            "a\r<<<<<<< x",
            "<<<<<<<< x",
        ] {
            assert!(!has_marker(text.as_bytes()), "{text:?}");
        }
        assert!(has_opening_marker(b"a\n<<<<<<< x"));
        assert!(!has_opening_marker(b"||||||| x\n>>>>>>> x"));
    }

    #[test]
    fn markers_are_looked_for_in_regular_files_only() {
        let dir = Scratch::new();
        let marked = "<<<<<<< x\n";
        std::fs::write(dir.repo().join("marked"), marked).unwrap();
        std::fs::write(dir.repo().join("plain"), "x\n").unwrap();
        std::os::unix::fs::symlink(marked, dir.repo().join("link")).unwrap();
        let paths = ["plain", "marked", "link", "none", "marked"].map(cps);
        let found = marker_paths(&mut dir.guard(), &paths).ok().unwrap();
        assert_eq!(strings(&found), ["marked", "marked"]);
    }

    #[test]
    fn a_secret_entry_must_come_from_one_of_the_two_sides() {
        let dir = Scratch::with_repository();
        let base = dir.commit(&[("s/both", "b\n"), ("s/theirs", "t\n"), ("open", "o\n")]);
        dir.git(&["rm", "-q", "s/theirs"]);
        let work = dir.commit(&[("s/both", "w\n"), ("s/ours", "o\n")]);
        let patterns = [cps("^s/")];
        let check = |line: &[&str]| {
            dir.git(&["read-tree", &work]);
            if !line.is_empty() {
                dir.git(line);
            }
            let found = secret_index_check(&mut dir.guard(), &work, &base, &patterns);
            strings(&found.ok().unwrap())
        };
        let blob = |rev: &str| dir.git(&["rev-parse", rev]);
        let set = |mode: &str, oid: &str, path: &str| {
            let info = format!("{mode},{oid},{path}");
            check(&["update-index", "--add", "--cacheinfo", &info])
        };
        let (ours, theirs) = (
            blob(&format!("{work}:s/both")),
            blob(&format!("{base}:s/both")),
        );
        assert!(check(&[]).is_empty());
        // 片方と同じなら、どちらでもよい。無いことも、片方に無ければよい。
        assert!(set("100644", &theirs, "s/both").is_empty());
        assert!(check(&["rm", "-q", "--cached", "s/ours"]).is_empty());
        // 中身・権限・有無が、どちらとも違う。
        assert_eq!(set("100755", &ours, "s/both"), ["s/both"]);
        assert_eq!(
            set("100644", &blob(&format!("{base}:open")), "s/both"),
            ["s/both"]
        );
        assert_eq!(check(&["rm", "-q", "--cached", "s/both"]), ["s/both"]);
        assert_eq!(set("100644", &ours, "s/new"), ["s/new"]);
        assert!(set("100644", &ours, "new").is_empty());
        // 衝突の段は、中身が同じでも通さない。
        dir.git(&["read-tree", &work]);
        dir.git(&["update-index", "--force-remove", "s/both"]);
        let stage = format!("100644 {ours} 2\ts/both\n");
        dir.git_input(&["update-index", "--index-info"], stage.as_bytes());
        let found = secret_index_check(&mut dir.guard(), &work, &base, &patterns);
        assert_eq!(strings(&found.ok().unwrap()), ["s/both"]);
    }

    #[test]
    fn the_branch_and_both_references_are_checked() {
        let dir = Scratch::with_repository();
        let head = dir.git(&["rev-parse", "HEAD"]);
        let mut guard = dir.guard();
        let mut check = |branch: &str, oid: &str| head_checked(&mut guard, &cps(branch), oid);
        check("work", &head).ok().unwrap();
        assert_eq!(
            message(check("other", &head)),
            "今のブランチが固定ブランチでない"
        );
        let moved = message(check("work", &"0".repeat(40)));
        assert_eq!(moved, "固定ブランチがレビュー済み SHA と一致しない");
        dir.git(&["checkout", "-q", "--detach"]);
        assert_eq!(
            message(check("work", &head)),
            "今のブランチが固定ブランチでない"
        );
    }

    #[test]
    fn staged_changes_count_only_when_asked() {
        let dir = Scratch::with_repository();
        let mut guard = dir.guard();
        let mut clean = || [false, true].map(|only| tracked_clean(&mut guard, only).ok().unwrap());
        assert_eq!(clean(), [true, true]);
        std::fs::write(dir.repo().join("source.txt"), "two\n").unwrap();
        assert_eq!(clean(), [false, false]);
        dir.git(&["add", "source.txt"]);
        assert_eq!(clean(), [false, true]);
    }
}
