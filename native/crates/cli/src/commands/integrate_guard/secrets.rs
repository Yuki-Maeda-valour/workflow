//! 除外の判定・glob から ERE への変換・除外の列を増やす処理(旧版 237〜291 行)。
use super::child::{self, grep, print_exclude_ere};
use super::readers::{fs_bytes, nul_list};
use super::{Cps, Guard, Result, fail};
use crate::commands::environment_guard::pystr::{cps, decode_fs};
use crate::commands::host_check::py::splitlines;
use std::collections::{BTreeSet, HashSet};

/// 旧版 `excluded_paths`(237 行)。GNU の ERE・`LC_ALL=C`・大文字小文字の無視で、一度に分類する。
pub fn excluded_paths(
    guard: &mut Guard<'_>,
    paths: impl IntoIterator<Item = Cps>,
    patterns: &[Cps],
) -> Result<BTreeSet<Cps>> {
    // 文字番号の順で、重複なし(`sorted(set(paths))`)。
    let unique: BTreeSet<Cps> = paths.into_iter().collect();
    if unique.is_empty() || patterns.is_empty() {
        return Ok(BTreeSet::new());
    }
    if unique.iter().any(|path| path.contains(&0)) {
        return Err(fail("除外判定の path に NUL がある"));
    }
    let expression: Vec<Cps> = patterns
        .iter()
        .map(|pattern| [&cps("("), &pattern[..], &cps(")")].concat())
        .collect();
    let expression = fs_bytes(&expression.join(&u32::from('|')))?;
    let mut input = Vec::new();
    for path in &unique {
        input.extend(fs_bytes(path)?);
        input.push(0);
    }
    let done = grep(guard, expression, &input)?;
    if !matches!(done.returncode, 0 | 1) {
        return Err(fail("機密除外 ERE が不正"));
    }
    let mut values: Vec<&[u8]> = done.stdout.split(|&byte| byte == 0).collect();
    if values.pop() != Some(b"") {
        return Err(fail("機密除外 ERE の NUL 出力が不正"));
    }
    let found: BTreeSet<Cps> = values.into_iter().map(decode_fs).collect();
    if !found.is_subset(&unique) {
        return Err(fail("機密除外 ERE が未知の path を返した"));
    }
    Ok(found)
}

/// 旧版 `secret_globs`(263 行)。`commit` が無ければ、今の profile だけの和集合。
pub fn secret_globs(guard: &mut Guard<'_>, commit: Option<&str>) -> Result<Vec<Cps>> {
    let done = child::secret_profiles(guard, commit)?;
    if done.returncode != 0 {
        return Err(fail("機密の指定(profile)を読めない"));
    }
    nul_list(&done.stdout)
}

/// 旧版 `glob_to_ere`(273 行)。
fn glob_to_ere(guard: &mut Guard<'_>, glob: &[u32]) -> Result<Cps> {
    let glob = fs_bytes(glob)?;
    let done = print_exclude_ere(guard, &glob)?;
    one_line(&done.stdout)
        .filter(|_| done.returncode == 0)
        .ok_or_else(|| fail("機密の glob を ERE に変えられない"))
}

/// `stdout.decode("utf-8", "replace").splitlines()` が、空でない 1 行だけなら、その行。
fn one_line(stdout: &[u8]) -> Option<Cps> {
    match &lines(stdout)[..] {
        [line] if !line.is_empty() => Some(line.clone()),
        _ => None,
    }
}

/// 子の出力を、旧版と同じ分け方で読んだ行。
pub fn lines(stdout: &[u8]) -> Vec<Cps> {
    let text = cps(&String::from_utf8_lossy(stdout));
    let lines = splitlines(&text);
    lines.into_iter().map(<[u32]>::to_vec).collect()
}

/// 除外の列(glob と ERE)と、新しく足した glob。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Columns {
    pub globs: Vec<Cps>,
    pub eres: Vec<Cps>,
    pub added: Vec<Cps>,
}

/// 旧版 `extend_columns`(282 行)。新しい glob だけを後ろに足す。前の項目は、並べ替えず、落とさない。
pub fn extend_columns(
    guard: &mut Guard<'_>,
    previous_globs: &[Cps],
    previous_eres: &[Cps],
    wanted: Vec<Cps>,
) -> Result<Columns> {
    let mut known: HashSet<Cps> = previous_globs.iter().cloned().collect();
    let added: Vec<Cps> = wanted
        .into_iter()
        .filter(|glob| known.insert(glob.clone()))
        .collect();
    let mut eres = previous_eres.to_vec();
    for glob in &added {
        eres.push(glob_to_ere(guard, glob)?);
    }
    Ok(Columns {
        globs: [previous_globs, &added].concat(),
        eres,
        added,
    })
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Scratch, message};
    use super::*;

    fn all(items: &[&str]) -> Vec<Cps> {
        items.iter().map(|item| cps(item)).collect()
    }

    #[test]
    fn paths_are_classified_once_without_case_and_with_newlines() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        let mut paths = all(&["b/.ENV", "a", "a", "line\n.env", "\u{3042}.key"]);
        paths.push(vec![0xdcff, u32::from('k')]);
        let patterns = all(&["(^|/)\\.env$", "\\.key$"]);
        let mut found = excluded_paths(&mut guard, paths.clone(), &patterns)
            .ok()
            .unwrap();
        // `-z` の `^` が名前の中の改行の後にも当たるかは、`grep` の実装で違う(GNU は当たらず、Mac の `grep` は当たる)。旧版も
        // 同じ `grep` を呼ぶので、Mac ではこの 1 件の答えだけを決めない。
        if cfg!(target_os = "macos") {
            found.remove(&cps("line\n.env"));
        }
        assert_eq!(
            found,
            all(&["b/.ENV", "\u{3042}.key"]).into_iter().collect()
        );
        // 改行を含む名前も 1 つの名前。UTF-8 でない名前は、そのまま戻る。
        let found = excluded_paths(&mut guard, paths, &all(&["env$", "k$"]))
            .ok()
            .unwrap();
        let whole = [cps("b/.ENV"), cps("line\n.env"), vec![0xdcff, 0x6b]];
        assert_eq!(found, whole.into());
        let none = excluded_paths(&mut guard, all(&["a"]), &[]).ok().unwrap();
        assert!(none.is_empty());
        let nul = excluded_paths(&mut guard, [vec![0]], &all(&["a"]));
        assert_eq!(message(nul), "除外判定の path に NUL がある");
        let broken = excluded_paths(&mut guard, all(&["a"]), &all(&["("]));
        assert_eq!(message(broken), "機密除外 ERE が不正");
    }

    #[test]
    fn a_strange_answer_from_grep_is_refused() {
        let dir = Scratch::new();
        for (script, expected) in [
            ("printf a", "機密除外 ERE の NUL 出力が不正"),
            ("printf 'b\\000'", "機密除外 ERE が未知の path を返した"),
            ("exit 2", "機密除外 ERE が不正"),
        ] {
            dir.executable("bin/grep", &format!("#!/bin/sh\n{script}\n"));
            let mut guard = dir.guard();
            let path = dir.0.join("bin");
            guard
                .environ
                .insert(b"PATH", path.to_str().unwrap().as_bytes());
            let found = excluded_paths(&mut guard, all(&["a"]), &all(&["a"]));
            assert_eq!(message(found), expected);
        }
    }

    #[test]
    fn one_printed_line_is_one_line_for_python() {
        assert_eq!(one_line(b"a b\n"), Some(cps("a b")));
        assert_eq!(one_line(b"a\xff"), Some(cps("a\u{fffd}")));
        for text in [
            "",
            "\n",
            "a\nb\n",
            "a\u{85}b\n",
            "a\u{2028}b",
            "a\u{b}b",
            "a\n\n",
        ] {
            assert_eq!(one_line(text.as_bytes()), None, "{text:?}");
        }
    }

    #[test]
    fn columns_only_grow_and_keep_their_order() {
        let dir = Scratch::new();
        // 渡された glob を `<…>` で囲んで出す、変換の代わり。
        dir.executable("bin/self", "#!/bin/sh\nprintf '<%s>\\n' \"$3\"\n");
        let mut guard = dir.guard();
        guard.executable = dir.executable_of("bin/self");
        // 前の列は、重複・サロゲート・NUL があっても、そのまま残す。
        let mut globs = all(&["z", "a", "z"]);
        globs.push(vec![0xd800, 0]);
        let eres = all(&["Z", "", "\n"]);
        let wanted = all(&["m", "a", "b", "m", "z"]);
        let grown = extend_columns(&mut guard, &globs, &eres, wanted)
            .ok()
            .unwrap();
        assert_eq!(grown.added, all(&["m", "b"]));
        assert_eq!(grown.globs, [&globs[..], &all(&["m", "b"])].concat());
        assert_eq!(grown.eres, all(&["Z", "", "\n", "<m>", "<b>"]));
        let failed = extend_columns(&mut guard, &globs, &eres, all(&["x\u{2028}y"]));
        assert_eq!(message(failed), "機密の glob を ERE に変えられない");
        dir.executable("bin/self", "#!/bin/sh\necho x\nexit 1\n");
        guard.executable = dir.executable_of("bin/self");
        let failed = extend_columns(&mut guard, &[], &[], all(&["x"]));
        assert_eq!(message(failed), "機密の glob を ERE に変えられない");
        assert_eq!(
            message(secret_globs(&mut guard, None)),
            "機密の指定(profile)を読めない"
        );
    }
}
