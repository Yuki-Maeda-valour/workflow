//! `git` の出力の読み取りと、取り込みの照合(旧版 192〜196・225〜232・296〜302・330〜402・559〜560 行)。
use super::child::{FS_FLAGS, git, git_rc};
use super::secrets::excluded_paths;
use super::{Cps, Guard, Result, fail};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pystr::{
    decode_fs, encode_error, encode_fs, split_whitespace, strip, to_string,
};
use std::collections::{BTreeMap, BTreeSet};

/// `raw.decode()`。
pub fn decoded(raw: &[u8]) -> Result<String> {
    Ok(to_string(&decode_utf8(raw, false)?))
}

/// `raw.decode().strip()`。
pub fn stripped(raw: &[u8]) -> Result<String> {
    Ok(to_string(strip(&decode_utf8(raw, false)?)))
}

/// `raw.decode().split()`。
pub fn words(raw: &[u8]) -> Result<Vec<String>> {
    let text = decode_utf8(raw, false)?;
    Ok(split_whitespace(&text)
        .iter()
        .map(|word| to_string(word))
        .collect())
}

/// `os.fsencode(path)`。
pub fn fs_bytes(path: &[u32]) -> Result<Vec<u8>> {
    Ok(encode_fs(path).map_err(|failure| encode_error(&failure))?)
}

/// 旧版 `nul_list`(192 行)。
pub fn nul_list(data: &[u8]) -> Result<Vec<Cps>> {
    let mut parts: Vec<&[u8]> = data.split(|&byte| byte == 0).collect();
    if parts.pop() != Some(b"") {
        return Err(fail("git の出力が不正"));
    }
    Ok(parts.into_iter().map(decode_fs).collect())
}

/// `out.split(b"\0")[:-1]`。最後の要素は、空でなくても見ない。
pub fn records(data: &[u8]) -> Vec<&[u8]> {
    let mut parts: Vec<&[u8]> = data.split(|&byte| byte == 0).collect();
    parts.pop();
    parts
}

/// 旧版 `rev_parse`(225 行)。無ければ `None`。UTF-8 でない参照の名前は、元のバイト列で渡す。
///
/// Linux で `SIGCHLD` を無視して起動されたとき、旧版は子の終了値を 0 と読み、無い参照を空の文字列にする。
/// `MERGE_HEAD` が無いという答えを合格に変えないよう、同じ値にする。
pub fn rev_parse(guard: &mut Guard<'_>, rev: impl AsRef<[u8]>) -> Result<Option<String>> {
    let args = [&b"rev-parse"[..], b"-q", b"--verify", rev.as_ref()];
    let (code, out) = git_rc(guard, &[], &args, guard.limits.git)?;
    if code != 0 && !guard.child_status_lost {
        return Ok(None);
    }
    stripped(&out).map(Some)
}

/// 旧版 `commit_exists`(230 行)。
pub fn commit_exists(guard: &mut Guard<'_>, oid: &str) -> Result<()> {
    if rev_parse(guard, format!("{oid}^{{commit}}"))?.as_deref() != Some(oid) {
        return Err(fail("commit が見つからない"));
    }
    Ok(())
}

/// 旧版 `merge_head`(559 行)。
pub fn merge_head(guard: &mut Guard<'_>) -> Result<Option<String>> {
    rev_parse(guard, "MERGE_HEAD")
}

/// tree の 1 項目。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct TreeEntry {
    pub mode: String,
    pub oid: String,
}

/// `record.partition(b"\t")` の前と後。
pub fn at_tab(record: &[u8]) -> (&[u8], &[u8]) {
    match record.iter().position(|&byte| byte == b'\t') {
        Some(at) => (&record[..at], &record[at + 1..]),
        None => (record, b""),
    }
}

/// 旧版 `tree_entries`(296 行)。順は文字番号の順。
pub fn tree_entries(guard: &mut Guard<'_>, rev: &str) -> Result<BTreeMap<Cps, TreeEntry>> {
    let out = git(guard, &[], &["ls-tree", "-r", "-z", "--full-tree", rev])?;
    let mut entries = BTreeMap::new();
    for record in records(&out) {
        let (meta, path) = at_tab(record);
        let meta = decoded(meta)?;
        let fields: Vec<&str> = meta.split(' ').collect();
        let [mode, _, oid] = fields[..] else {
            return Err(PyException::value_error("ls-tree の項目が 3 つでない").into());
        };
        let entry = TreeEntry {
            mode: mode.to_owned(),
            oid: oid.to_owned(),
        };
        entries.insert(decode_fs(path), entry);
    }
    Ok(entries)
}

/// `git status` の 1 項目。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct StatusEntry {
    pub index: u32,
    pub worktree: u32,
    pub path: Cps,
}

/// 旧版 `status_entries`(330 行)。
pub fn status_entries(guard: &mut Guard<'_>) -> Result<Vec<StatusEntry>> {
    let args = [
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=no",
        "--ignore-submodules=dirty",
        "--no-renames",
    ];
    let out = git(guard, &FS_FLAGS, &args)?;
    records(&out).into_iter().map(status_entry).collect()
}

fn status_entry(record: &[u8]) -> Result<StatusEntry> {
    let text = decode_fs(record);
    match text[..] {
        [index, worktree, 0x20, ref path @ ..] if !path.is_empty() => Ok(StatusEntry {
            index,
            worktree,
            path: path.to_vec(),
        }),
        _ => Err(fail("git status の出力が不正")),
    }
}

/// 旧版 `merge_bases`(342 行)。
pub fn merge_bases(guard: &mut Guard<'_>, work: &str, base: &str) -> Result<Vec<String>> {
    let args = ["merge-base", "--all", work, base];
    let (code, out) = git_rc(guard, &[], &args, guard.limits.git)?;
    if !matches!(code, 0 | 1) {
        return Err(fail("git merge-base が失敗した"));
    }
    words(&out)
}

/// `diff-tree --raw` の 1 項目の欄(前の権限・後の権限・前の番号・後の番号・種類)。欄の数は使う所で確かめる。
pub type RawRow = Vec<String>;

/// 旧版 `raw_diff`(349 行)。
pub fn raw_diff(guard: &mut Guard<'_>, old: &str, new: &str) -> Result<BTreeMap<Cps, RawRow>> {
    let args = [
        "diff-tree",
        "-r",
        "-z",
        "--raw",
        "--no-abbrev",
        "--no-renames",
        old,
        new,
    ];
    let out = git(guard, &[], &args)?;
    let tokens = records(&out);
    let (pairs, []) = tokens.as_chunks() else {
        return Err(fail("git diff-tree の出力が不正"));
    };
    let mut rows = BTreeMap::new();
    for [fields, path] in pairs {
        let fields = decoded(fields)?;
        let fields = fields.trim_start_matches(':').split(' ');
        rows.insert(decode_fs(path), fields.map(str::to_owned).collect());
    }
    Ok(rows)
}

/// 旧版 `normalize_diff`(360 行)。取り込みで変わる行(`index` の番号と、行番号)だけを落とす。
pub fn normalize_diff(text: &[u8]) -> Vec<u8> {
    let lines: Vec<&[u8]> = text
        .split(|&byte| byte == b'\n')
        .filter(|line| !line.starts_with(b"index "))
        .map(|line| if line.starts_with(b"@@") { b"@@" } else { line })
        .collect();
    lines.join(&b'\n')
}

/// 旧版 `diff_body`(369 行)。
fn diff_body(guard: &mut Guard<'_>, old: &str, new: &str, path: &[u32]) -> Result<Vec<u8>> {
    let path = fs_bytes(path)?;
    let args: [&[u8]; 11] = [
        b"diff",
        b"--text",
        b"--no-ext-diff",
        b"--no-textconv",
        b"--no-color",
        b"--no-renames",
        b"-U3",
        old.as_bytes(),
        new.as_bytes(),
        b"--",
        &path,
    ];
    Ok(normalize_diff(&git(guard, &[], &args)?))
}

/// 通常ファイルの中身だけの変更か(旧版 398 行の `all(…)`)。欄が足りなければ `IndexError`。
fn plain_edits(rows: [&RawRow; 3]) -> Result<bool> {
    for row in rows {
        let field = |at: usize| {
            row.get(at)
                .ok_or_else(|| PyException::new("IndexError", "tuple index out of range"))
        };
        if field(4)? != "M"
            || field(0)? != field(1)?
            || !matches!(field(0)?.as_str(), "100644" | "100755")
        {
            return Ok(false);
        }
    }
    Ok(true)
}

/// 旧版 `verify_integration`(374 行)。一致すれば `None`、違えば違うパス(空もある)。
///
/// `parents` は、`target` の親が `work`・`base` の順の 2 つかも確かめるか。
pub fn verify_integration(
    guard: &mut Guard<'_>,
    work: &str,
    base: &str,
    target: &str,
    patterns: &[Cps],
    parents: bool,
) -> Result<Option<Vec<Cps>>> {
    if parents {
        let line = git(guard, &[], &["rev-list", "--parents", "-n", "1", target])?;
        if words(&line)?.get(1..).unwrap_or_default() != [work, base] {
            return Ok(Some(Vec::new()));
        }
    }
    let bases = merge_bases(guard, work, base)?;
    let [fork] = &bases[..] else {
        return Ok(Some(Vec::new()));
    };
    let ours = raw_diff(guard, fork, work)?;
    let theirs = raw_diff(guard, fork, base)?;
    let after = raw_diff(guard, base, target)?;
    let mut bad = BTreeSet::new();
    let mut overlap = Vec::new();
    for path in ours.keys().chain(after.keys()) {
        match (ours.get(path), after.get(path)) {
            (Some(_), Some(_)) if theirs.contains_key(path) => overlap.push(path.clone()),
            (Some(before), Some(now)) if before == now => {}
            _ => {
                bad.insert(path.clone());
            }
        }
    }
    // 旧版は集合の順(実行ごとに変わる)で見る。結果は順に依らないので、文字番号の順に固定する。
    overlap.sort_unstable();
    overlap.dedup();
    let secret = excluded_paths(guard, overlap.iter().cloned(), patterns)?;
    for path in overlap {
        let same = !secret.contains(&path)
            && plain_edits([&ours[&path], &theirs[&path], &after[&path]])?
            && diff_body(guard, fork, work, &path)? == diff_body(guard, base, target, &path)?;
        if !same {
            bad.insert(path);
        }
    }
    Ok((!bad.is_empty()).then(|| bad.into_iter().collect()))
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Scratch, message, strings, unexpected};
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    #[test]
    fn only_the_volatile_lines_of_a_diff_are_dropped() {
        let text = b"diff --git a/f b/f\nindex 1..2 100644\n@@ -1,2 +1,2 @@ fn\n index kept\n-index kept\n+@@ kept\nindex dropped\n@@x";
        let expected = b"diff --git a/f b/f\n@@\n index kept\n-index kept\n+@@ kept\n@@";
        assert_eq!(normalize_diff(text), expected);
        assert_eq!(normalize_diff(b""), b"");
        assert_eq!(normalize_diff(b"a\r\n@@\n"), b"a\r\n@@\n");
    }

    #[test]
    fn nul_output_must_end_with_nul() {
        assert_eq!(nul_list(b"").unwrap(), Vec::<Cps>::new());
        assert_eq!(nul_list(b"a\0\0").unwrap(), [cps("a"), cps("")]);
        assert_eq!(message(nul_list(b"a\0b")), "git の出力が不正");
        assert_eq!(records(b"a\0b"), [b"a"]);
    }

    #[test]
    fn a_status_line_needs_two_marks_a_space_and_a_path() {
        let entry = status_entry(b" M x y").ok().unwrap();
        let marks = (u32::from(' '), u32::from('M'));
        assert_eq!((entry.index, entry.worktree), marks);
        assert_eq!(entry.path, cps("x y"));
        for raw in [&b""[..], b" M ", b" Mxx", b"M x"] {
            assert_eq!(message(status_entry(raw)), "git status の出力が不正");
        }
    }

    #[test]
    fn only_content_edits_of_regular_files_are_compared_as_text() {
        let row = |text: &str| text.split(' ').map(str::to_owned).collect::<RawRow>();
        let good = row("100644 100644 1 2 M");
        assert!(plain_edits([&good, &good, &good]).unwrap());
        for text in [
            "100644 100755 1 2 M",
            "120000 120000 1 2 M",
            "160000 160000 1 2 M",
            "000000 100644 0 2 A",
            "100644 100644 1 2 T",
        ] {
            assert!(!plain_edits([&good, &good, &row(text)]).unwrap(), "{text}");
        }
        assert_eq!(
            unexpected(plain_edits([&row("100644"), &good, &good])),
            "IndexError"
        );
        // 先の行で決まれば、後の行は見ない。
        assert!(!plain_edits([&row("1 2 3 4 A"), &row(""), &good]).unwrap());
    }

    #[test]
    fn a_tree_is_ordered_by_code_points_and_not_by_bytes() {
        let dir = Scratch::with_repository();
        // UTF-8 でない名前は U+DC80 以上に読まれ、U+10000 以上より前、U+E000 以上より後にはならない。
        let names: [&[u8]; 4] = [b"z", b"\xff", "\u{e000}".as_bytes(), "\u{10000}".as_bytes()];
        let blob = dir.git(&["rev-parse", "HEAD:source.txt"]);
        let mut listing = Vec::new();
        for name in names {
            listing.extend(format!("100644 blob {blob}\t").into_bytes());
            listing.extend_from_slice(name);
            listing.push(0);
        }
        let tree = dir.git_input(&["mktree", "-z"], &listing);
        let mut guard = dir.guard();
        let found: Vec<Cps> = tree_entries(&mut guard, &tree)
            .ok()
            .unwrap()
            .into_keys()
            .collect();
        let expected = [vec![0x7a], vec![0xdcff], vec![0xe000], vec![0x10000]];
        assert_eq!(found, expected);
    }

    /// 取り込みの形: `main` が `theirs`、作業が `ours` を変え、`merged` を取り込みの結果にする。
    fn integration(
        ours: &[(&str, &str)],
        theirs: &[(&str, &str)],
        merged: &[(&str, &str)],
    ) -> (Scratch, [String; 3]) {
        let dir = Scratch::with_repository();
        let lines: String = (1..=30).map(|n| format!("line {n}\n")).collect();
        dir.commit(&[("shared.txt", &lines)]);
        dir.git(&["branch", "base"]);
        let work = dir.commit(ours);
        dir.git(&["checkout", "-q", "base"]);
        let base = dir.commit(theirs);
        dir.git(&["checkout", "-q", "--detach", &work]);
        dir.git(&["merge", "-q", "--no-commit", "-s", "ours", &base]);
        let target = dir.commit(merged);
        (dir, [work, base, target])
    }

    fn edited(changes: &[(usize, &str)]) -> String {
        (1..=30)
            .map(|n| match changes.iter().find(|(at, _)| *at == n) {
                Some((_, text)) => format!("{text}\n"),
                None => format!("line {n}\n"),
            })
            .collect()
    }

    fn verdict(
        dir: &Scratch,
        [work, base, target]: &[String; 3],
        patterns: &[Cps],
    ) -> Option<Vec<String>> {
        let found = verify_integration(&mut dir.guard(), work, base, target, patterns, true);
        found.ok().unwrap().map(|paths| strings(&paths))
    }

    #[test]
    fn an_integration_matches_only_when_the_reviewed_change_is_kept() {
        let (ours, theirs) = (edited(&[(25, "ours")]), edited(&[(2, "theirs\nmore")]));
        let both = edited(&[(2, "theirs\nmore"), (25, "ours")]);
        let work = [("shared.txt", &ours[..]), ("new.txt", "n\n")];
        let base = [("shared.txt", &theirs[..]), ("other.txt", "o\n")];
        let good = [
            ("shared.txt", &both[..]),
            ("new.txt", "n\n"),
            ("other.txt", "o\n"),
        ];
        let (dir, ids) = integration(&work, &base, &good);
        assert_eq!(verdict(&dir, &ids, &[cps("nothing")]), None);
        // 両方が変えたパスが機密に当たれば、中身を比べずに不一致。
        let found = verdict(&dir, &ids, &[cps("shared")]);
        assert_eq!(found, Some(vec!["shared.txt".to_owned()]));
        // 親の順が違う。
        let swapped = [ids[1].clone(), ids[0].clone(), ids[2].clone()];
        assert_eq!(verdict(&dir, &swapped, &[]), Some(Vec::new()));

        let extra = edited(&[(2, "theirs\nmore"), (10, "sneaked"), (25, "ours")]);
        let bad = [
            ("shared.txt", &extra[..]),
            ("new.txt", "changed\n"),
            ("other.txt", "x\n"),
        ];
        let (dir, ids) = integration(&work, &base, &bad);
        let expected = ["new.txt", "other.txt", "shared.txt"].map(str::to_owned);
        assert_eq!(verdict(&dir, &ids, &[]), Some(expected.to_vec()));
    }

    #[test]
    fn only_one_fork_point_can_match() {
        let dir = Scratch::with_repository();
        let first = dir.git(&["rev-parse", "HEAD"]);
        let work = dir.commit(&[("w", "w\n")]);
        dir.git(&["checkout", "-q", "--orphan", "other"]);
        let apart = dir.commit(&[("a", "a\n")]);
        let mut guard = dir.guard();
        let bases = merge_bases(&mut guard, &work, &apart).ok().unwrap();
        assert!(bases.is_empty());
        let one = merge_bases(&mut guard, &work, &first).ok().unwrap();
        assert_eq!(one, [first.clone()]);
        // 交差した取り込みは、分かれた所が 2 個になる。
        dir.git(&["checkout", "-q", "--detach", &first]);
        let side = dir.commit(&[("s", "s\n")]);
        let merge = |onto: &str, with: &str| {
            dir.git(&["checkout", "-q", "--detach", onto]);
            dir.git(&["merge", "-q", "--no-ff", "-m", "m", with]);
            dir.git(&["rev-parse", "HEAD"])
        };
        let (left, right) = (merge(&work, &side), merge(&side, &work));
        assert_eq!(
            merge_bases(&mut guard, &left, &right).ok().unwrap().len(),
            2
        );
        for (a, b) in [(&left, &right), (&work, &apart)] {
            let found = verify_integration(&mut guard, a, b, a, &[], false);
            assert_eq!(found.ok().unwrap(), Some(Vec::new()));
        }
        assert_eq!(
            message(merge_bases(&mut guard, &work, &"0".repeat(40))),
            "git merge-base が失敗した"
        );
    }

    #[test]
    fn a_missing_revision_stays_a_refusal_when_child_status_was_lost() {
        let dir = Scratch::with_repository();
        let mut guard = dir.guard();
        assert_eq!(merge_head(&mut guard).ok().unwrap(), None);
        guard.child_status_lost = true;
        assert_eq!(merge_head(&mut guard).ok().unwrap(), Some(String::new()));
        let missing = "1".repeat(40);
        assert_eq!(
            message(commit_exists(&mut guard, &missing)),
            "commit が見つからない"
        );
        let head = dir.git(&["rev-parse", "HEAD"]);
        commit_exists(&mut guard, &head).ok().unwrap();
    }
}
