//! パスとして読む単語・短いオプション・代入・ファイル操作(Git の単語は `git`)。
//! `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::lex::Word;
use super::paths::{
    Ctx, Outcome, WriteOptions, basename, eq, is_protected, is_protected_name, isdir, islink, join,
    one_of, other, refuse, refuse_with, text, trim_slashes,
};
use crate::commands::environment_guard::pyops::starts_with;
use crate::commands::environment_guard::pystr::{rstrip_char, truncate};

/// 代入を許す環境変数の名。
const ASSIGN_NAMES: [&str; 5] = [
    "CDPATH",
    "LC_ALL",
    "LANG",
    "GIT_NO_LAZY_FETCH",
    "GIT_TERMINAL_PROMPT",
];

/// ファイル操作のコマンドと、受け付ける短いオプションの文字。
const FILE_OPS: [(&str, &str); 7] = [
    ("mkdir", ""),
    ("touch", ""),
    ("rmdir", ""),
    ("rm", "frRv"),
    ("cp", "frRpv"),
    ("mv", "frRpv"),
    ("tee", "a"),
];

fn cut(value: &[u32]) -> &[u32] {
    truncate(value, 100)
}

/// ファイル操作のコマンドの名前と、受け付けるオプションの文字。
pub fn file_op(name: &[u32]) -> Option<(&'static str, &'static str)> {
    FILE_OPS.into_iter().find(|(word, _)| eq(name, word))
}

/// 旧版の `looks_like_path`。
pub fn looks_like_path(text: &[u32], tilde: bool) -> bool {
    tilde || text.contains(&0x2f) || starts_with(text, ".") || is_protected_name(text)
}

/// 字面がパスでなくても、作業フォルダに在るリンクはパスとして判定する。
pub fn is_bare_symlink(ctx: &Ctx<'_>, text: &[u32], tilde: bool) -> Outcome<bool> {
    if looks_like_path(text, tilde) || text.is_empty() {
        return Ok(false);
    }
    islink(&ctx.resolve(text, tilde)?)
}

/// 裸の名前も、保護された作業フォルダの中か、在るリンクなら、パスとして判定する。
pub fn is_bare_path(ctx: &Ctx<'_>, text: &[u32], tilde: bool) -> Outcome<bool> {
    if looks_like_path(text, tilde) || text.is_empty() {
        return Ok(false);
    }
    Ok(is_protected(&ctx.rel(&ctx.cwd)) || is_bare_symlink(ctx, text, tilde)?)
}

/// 短いオプションへ連結した値を、字面だけで検査する。
pub fn check_attached_short_option(ctx: &mut Ctx<'_>, d: usize, word: &Word) -> Outcome<()> {
    /// OS が受け付けるパスの長さの上限(Linux の `PATH_MAX`。Mac はこれより短い)。
    const PATH_LIMIT: usize = 4096;
    let last_slash = word.text.iter().rposition(|&c| c == 0x2f);
    // 3 文字目から後ろの、どの位置から始まる値もパスの候補にする。
    for start in 2..word.text.len() {
        let candidate = &word.text[start..];
        // `/` を含まず OS の上限を超える値は、リンクとして在りえないので、開かずに飛ばす(長い単語の時間を抑える)。
        // 作業フォルダの検査は候補によらないので、最初の候補だけは必ず見る。
        let bare = last_slash.is_none_or(|at| at < start) && !matches!(candidate[0], 0x2e | 0x7e);
        if start > 2 && bare && candidate.len() > PATH_LIMIT {
            continue;
        }
        if starts_with(candidate, "~") {
            return Err(refuse_with(
                "~ を含む短いオプションの形を判定できない: ",
                cut(&word.text),
            ));
        }
        if looks_like_path(candidate, false) || is_bare_symlink(ctx, candidate, false)? {
            let path = ctx.resolve(candidate, false)?;
            ctx.check_path_word(d + 1, &path)?;
        }
    }
    Ok(())
}

/// 旧版の `check_words_as_paths`。
pub fn check_words_as_paths(
    ctx: &mut Ctx<'_>,
    d: usize,
    words: &[Word],
    skip_bare_first: bool,
) -> Outcome<()> {
    let mut options = true;
    for (index, word) in words.iter().enumerate() {
        let text = &word.text[..];
        let tilde = word.tilde();
        if options && eq(text, "--") {
            options = false;
            continue;
        }
        if options && starts_with(text, "-") {
            // `-` で始まる名前のリンクは、前のオプションの値としてパスになりうる。
            if is_bare_symlink(ctx, text, false)? {
                let path = ctx.resolve(text, false)?;
                ctx.check_path_word(d + 1, &path)?;
            }
            let long = starts_with(text, "--");
            if let Some(at) = text.iter().position(|c| *c == 0x3d).filter(|_| long) {
                let value = &text[at + 1..];
                let tilde = starts_with(value, "~") && !word.quoted[at + 1];
                if !value.is_empty()
                    && (looks_like_path(value, tilde) || is_bare_path(ctx, value, tilde)?)
                {
                    let path = ctx.resolve(value, tilde)?;
                    ctx.check_path_word(d + 1, &path)?;
                }
                continue;
            }
            if text.contains(&0x2f) {
                return Err(refuse_with(
                    "パスを含むオプションの形を判定できない: ",
                    cut(text),
                ));
            }
            if !long && text.len() >= 3 {
                check_attached_short_option(ctx, d + 1, word)?;
            }
            continue;
        }
        if looks_like_path(text, tilde)
            || (!(skip_bare_first && index == 0) && is_bare_path(ctx, text, tilde)?)
        {
            let path = ctx.resolve(text, tilde)?;
            ctx.check_path_word(d + 1, &path)?;
        }
    }
    Ok(())
}

/// 旧版の `check_assignment`。代入の形でない単語は、呼び出し側が先に除く。
pub fn check_assignment(ctx: &mut Ctx<'_>, d: usize, word: &Word) -> Outcome<()> {
    let Some((name, value)) = word.assignment() else {
        return Err(refuse_with(
            "export の後に代入でない単語: ",
            cut(&word.text),
        ));
    };
    if !one_of(name, &ASSIGN_NAMES) {
        return Err(refuse_with("代入を許さない環境変数の名: ", name));
    }
    if eq(name, "CDPATH") && !value.text.is_empty() {
        return Err(refuse("CDPATH の値は空だけ"));
    }
    if eq(name, "GIT_NO_LAZY_FETCH") && !eq(&value.text, "1") {
        return Err(refuse("GIT_NO_LAZY_FETCH の値は 1 だけ"));
    }
    let tilde = value.tilde();
    if !value.text.is_empty()
        && (looks_like_path(&value.text, tilde) || is_bare_path(ctx, &value.text, tilde)?)
    {
        let path = ctx.resolve(&value.text, tilde)?;
        ctx.check_path_word(d + 1, &path)?;
    }
    Ok(())
}

/// 旧版の `split_opts`。
fn split_opts(words: &[Word]) -> (Vec<&[u32]>, Vec<&Word>) {
    let (mut opts, mut operands, mut ended) = (Vec::new(), Vec::new(), false);
    for word in words {
        let text = &word.text[..];
        if !ended && eq(text, "--") {
            ended = true;
        } else if !ended && starts_with(text, "-") && text.len() > 1 {
            opts.push(text);
        } else {
            operands.push(word);
        }
    }
    (opts, operands)
}

/// 旧版の `check_file_op`。
pub fn check_file_op(
    ctx: &mut Ctx<'_>,
    d: usize,
    (name, allowed): (&'static str, &'static str),
    args: &[Word],
) -> Outcome<()> {
    ctx.track.dropped_link = false;
    let (opts, operands) = split_opts(args);
    let mut recursive = false;
    for opt in opts {
        let accepted = |c: &u32| allowed.chars().any(|other| u32::from(other) == *c);
        if !opt[1..].iter().all(accepted) {
            return Err(other(text([
                name.into(),
                " のオプションを受け付けない: ".into(),
                cut(opt).into(),
            ])));
        }
        recursive |= opt.contains(&u32::from('r')) || opt.contains(&u32::from('R'));
    }
    if operands.is_empty() {
        return Err(refuse(&format!("{name} の対象が無い")));
    }
    let paths = operands
        .iter()
        .map(|word| ctx.resolve(&word.text, word.tilde()))
        .collect::<Outcome<Vec<_>>>()?;
    match name {
        "mkdir" => {
            let options = WriteOptions {
                mkdir: true,
                ..WriteOptions::default()
            };
            for path in &paths {
                ctx.check_write(d + 1, path, "mkdir の作成先", options)?;
            }
            ctx.note_changed(d + 2, &paths, true)?;
        }
        "touch" | "tee" => {
            for path in &paths {
                let what = format!("{name} の対象");
                ctx.check_write(d + 1, path, &what, WriteOptions::default())?;
            }
            ctx.note_changed(d + 2, &paths, false)?;
        }
        "rm" | "rmdir" => {
            for path in &paths {
                ctx.check_remove(d + 1, path, &format!("{name} の対象"), recursive)?;
            }
            ctx.note_changed(d + 2, &paths, true)?;
            ctx.track.links_moved |= ctx.track.dropped_link;
        }
        _ => check_copy(ctx, d, name, recursive, &paths)?,
    }
    Ok(())
}

/// `cp`・`mv` の元と行き先(`d` は `check_file_op` の深さ)。
fn check_copy(
    ctx: &mut Ctx<'_>,
    d: usize,
    name: &str,
    recursive: bool,
    paths: &[Vec<u32>],
) -> Outcome<()> {
    let Some((dest, sources)) = paths.split_last().filter(|(_, rest)| !rest.is_empty()) else {
        return Err(refuse(&format!("{name} の行き先が無い")));
    };
    let into_folder = isdir(dest)? && !islink(trim_slashes(dest))?;
    if into_folder {
        // 行き先のフォルダの単語も、書き込み先の一部。
        let loc = ctx.locate(d + 1, dest)?.loc;
        ctx.mark_write(&loc);
    }
    for source in sources {
        if name == "mv" {
            ctx.check_remove(d + 1, source, "mv の元", false)?;
        } else {
            ctx.check_path_word(d + 1, source)?;
        }
        let what = format!("{name} の行き先");
        if into_folder {
            let target = join(dest, basename(rstrip_char(source, 0x2f)));
            ctx.check_write(d + 1, &target, &what, WriteOptions::default())?;
        } else {
            ctx.check_write(d + 1, dest, &what, WriteOptions::default())?;
        }
    }
    // ほかの理由で拒否が決まっていれば、その理由のまま返す。
    if ctx.pending_denial().is_some() {
        return Ok(());
    }
    ctx.check_transfer(d + 1, name, recursive, sources, dest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    fn word(text: &str) -> Word {
        Word {
            text: cps(text),
            quoted: vec![false; text.chars().count()],
            had_quote: false,
        }
    }

    #[test]
    fn options_end_at_the_double_dash() {
        let words = ["-r", "a", "-", "-f", "--", "-b", "--"].map(word);
        let (options, paths) = split_opts(&words);
        assert_eq!(options, [cps("-r"), cps("-f")]);
        let paths: Vec<_> = paths.iter().map(|word| word.text.clone()).collect();
        assert_eq!(paths, ["a", "-", "-b", "--"].map(cps));
    }

    #[test]
    fn paths_are_recognized_by_their_spelling() {
        for (text, expected) in [
            ("a/b", true),
            ("/", true),
            ("..", true),
            (".", true),
            (".git", true),
            ("a", false),
            ("a.b", false),
        ] {
            assert_eq!(looks_like_path(&cps(text), false), expected, "{text}");
        }
        assert!(looks_like_path(&cps("~a"), true));
        assert!(!looks_like_path(&cps("~a"), false));
    }

    #[test]
    fn the_file_operations_are_a_fixed_list() {
        assert_eq!(file_op(&cps("rm")), Some(("rm", "frRv")));
        assert_eq!(file_op(&cps("ln")), None);
    }
}
