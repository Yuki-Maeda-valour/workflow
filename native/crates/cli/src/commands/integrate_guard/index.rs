//! index の読み取り(旧版 305〜327 行)。
use super::child::git;
use super::readers::{at_tab, decoded, fs_bytes, records};
use super::{Cps, Guard, Result};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::sha_hex;
use crate::commands::environment_guard::pystr::{cps, decode_fs, parse_int};
use std::collections::{BTreeMap, BTreeSet};

/// index の 1 項目。`stage` は 0 が衝突なし、1〜3 が衝突の段。`u32` に入らない値は [`OTHER_STAGE`]。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct IndexEntry {
    pub mode: String,
    pub oid: String,
    pub stage: u32,
    pub path: Cps,
}

/// 負の値と大きい値の段。旧版が見分けるのは 0 と 2 と 3 だけなので、1 つの値にまとめる。
const OTHER_STAGE: u32 = u32::MAX;

/// 旧版 `index_entries`(305 行)。
pub fn index_entries(guard: &mut Guard<'_>) -> Result<Vec<IndexEntry>> {
    let out = git(guard, &[], &["ls-files", "-s", "-z", "--full-name"])?;
    let limit = guard.max_str_digits;
    let entry = |record| index_entry(record, limit);
    records(&out).into_iter().map(entry).collect()
}

fn index_entry(record: &[u8], max_digits: usize) -> Result<IndexEntry> {
    let broken = || PyException::value_error("ls-files の項目の形が違う");
    let (meta, path) = at_tab(record);
    let meta = decoded(meta)?;
    let fields: Vec<&str> = meta.split(' ').collect();
    let [mode, oid, stage] = fields[..] else {
        return Err(broken().into());
    };
    Ok(IndexEntry {
        mode: mode.to_owned(),
        oid: oid.to_owned(),
        stage: stage_number(stage, max_digits)?,
        path: decode_fs(path),
    })
}

/// 旧版の `int(stage)`。
fn stage_number(text: &str, max_digits: usize) -> Result<u32> {
    let text = cps(text);
    let value = parse_int(&text, max_digits).map_err(|error| error.exception(&text))?;
    Ok(value.to_decimal(0)?.parse().unwrap_or(OTHER_STAGE))
}

/// 旧版 `index_digest`(314 行)。衝突の項目と `skip` を除いた index の要約。
pub fn index_digest(guard: &mut Guard<'_>, skip: &[Cps]) -> Result<String> {
    let skip: BTreeSet<&Cps> = skip.iter().collect();
    let mut material = Vec::new();
    for entry in index_entries(guard)? {
        if entry.stage == 0 && !skip.contains(&entry.path) {
            material.extend(format!("{} {} ", entry.mode, entry.oid).into_bytes());
            material.extend(fs_bytes(&entry.path)?);
            material.push(0);
        }
    }
    Ok(sha_hex(&material))
}

/// 旧版 `unmerged_paths`(322 行)。衝突のパスと、ある段の集まり。
pub fn unmerged_paths(guard: &mut Guard<'_>) -> Result<BTreeMap<Cps, BTreeSet<u32>>> {
    let mut found: BTreeMap<Cps, BTreeSet<u32>> = BTreeMap::new();
    for entry in index_entries(guard)? {
        if entry.stage != 0 {
            found.entry(entry.path).or_default().insert(entry.stage);
        }
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Scratch, strings, unexpected};
    use super::*;

    #[test]
    fn an_index_line_has_three_fields_and_any_path() {
        let entry = index_entry(b"100644 abc 2\ta\tb \xff", 4300).ok().unwrap();
        let expected = IndexEntry {
            mode: "100644".to_owned(),
            oid: "abc".to_owned(),
            stage: 2,
            path: [cps("a\tb "), vec![0xdcff]].concat(),
        };
        assert_eq!(entry, expected);
        for raw in [&b""[..], b"100644 abc\tp", b"1 2 3 4\tp", b"1 2 x\tp"] {
            assert_eq!(unexpected(index_entry(raw, 4300)), "ValueError", "{raw:?}");
        }
    }

    #[test]
    fn the_stage_is_read_as_python_reads_an_integer() {
        let nines = "9".repeat(30);
        for (text, expected) in [
            ("2", 2),
            ("+2", 2),
            ("-0", 0),
            ("\u{ff12}", 2),
            ("0_3", 3),
            ("1_0", 10),
            ("-1", OTHER_STAGE),
            (&nines, OTHER_STAGE),
        ] {
            assert_eq!(stage_number(text, 4300).ok(), Some(expected), "{text}");
        }
        let long = "9".repeat(4301);
        for text in ["", "x", "_1", "1__0", &long] {
            assert_eq!(unexpected(stage_number(text, 4300)), "ValueError");
        }
        assert_eq!(stage_number(&long, 0).ok(), Some(OTHER_STAGE));
    }

    #[test]
    fn the_digest_covers_everything_but_the_conflicts() {
        let dir = Scratch::with_repository();
        let blob = dir.git(&["rev-parse", "HEAD:source.txt"]);
        let mut guard = dir.guard();
        let line = format!("100644 {blob} source.txt\0");
        let whole = index_digest(&mut guard, &[]).ok().unwrap();
        assert_eq!(whole, sha_hex(line.as_bytes()));
        // 衝突の段だけがあるパスは、除外の指定が無くても入らない。
        let stages = format!("100644 {blob} 1\tc\n100755 {blob} 3\tc\n100644 {blob} 2\td\n");
        dir.git_input(&["update-index", "--index-info"], stages.as_bytes());
        assert_eq!(index_digest(&mut guard, &[]).ok().unwrap(), whole);
        let found = unmerged_paths(&mut guard).ok().unwrap();
        let paths: Vec<Cps> = found.keys().cloned().collect();
        assert_eq!(strings(&paths), ["c", "d"]);
        assert_eq!(found[&cps("c")], BTreeSet::from([1, 3]));
        assert_eq!(found[&cps("d")], BTreeSet::from([2]));
        // 指定したパスは除く。権限の違いは要約を変える。
        let without = index_digest(&mut guard, &[cps("source.txt")]);
        assert_eq!(without.ok().unwrap(), sha_hex(b""));
        dir.git(&["update-index", "--chmod=+x", "source.txt"]);
        assert_ne!(index_digest(&mut guard, &[]).ok().unwrap(), whole);
    }
}
