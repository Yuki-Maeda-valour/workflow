//! sed・find・awk の固定の形(旧版の 650〜790 行)。
use super::chars::{is_any_alnum, is_digit};
use super::lex::Word;
use super::paths::{Ctx, Outcome, WriteOptions, eq, one_of, refuse, refuse_with};
use crate::commands::environment_guard::pyops::starts_with;
use crate::commands::environment_guard::pystr::{is_space, truncate};

const BACKSLASH: u32 = 0x5c;
const DOLLAR: u32 = 0x24;
const SLASH: u32 = 0x2f;

/// `delim` で閉じる正規表現の、閉じた後の位置。閉じなければ `None`。
fn after_pattern(script: &[u32], mut i: usize, delim: u32) -> Option<usize> {
    while let Some(&c) = script.get(i) {
        if c == BACKSLASH && i + 1 < script.len() {
            i += 2;
        } else if c == delim {
            return Some(i + 1);
        } else {
            i += 1;
        }
    }
    None
}

/// 数字の並びか `$` の後の位置。どちらでもなければ `None`。
fn after_line(script: &[u32], i: usize) -> Option<usize> {
    let digits = script[i..].iter().take_while(|&&c| is_digit(c)).count();
    if digits > 0 {
        Some(i + digits)
    } else {
        (script.get(i) == Some(&DOLLAR)).then_some(i + 1)
    }
}

/// 限定した sed の番地の後の、命令の位置(旧版の 650 行)。
fn command_start(script: &[u32]) -> Option<usize> {
    let mut i = if let Some(next) = after_line(script, 0) {
        next
    } else {
        match (script.first(), script.get(1)) {
            (Some(&BACKSLASH), Some(&delim)) => after_pattern(script, 2, delim)?,
            (Some(&SLASH), _) => after_pattern(script, 1, SLASH)?,
            _ => 0,
        }
    };
    if script.get(i) == Some(&0x2c) {
        i = after_line(script, i + 1)?;
    }
    Some(i)
}

/// 出力だけを行う、短い sed の script だけを受け付ける(旧版の 695 行)。
fn sed_script_safe(script: &[u32]) -> bool {
    if script.iter().any(|&c| matches!(c, 0x0a | 0x0d | 0x3b)) {
        return false;
    }
    let Some(start) = command_start(script) else {
        return false;
    };
    let rest = &script[start..];
    if eq(rest, "p") || eq(rest, "d") {
        return true;
    }
    if !starts_with(rest, "s") || rest.len() < 3 {
        return false;
    }
    let delim = rest[1];
    if is_any_alnum(delim) || is_space(delim) || delim == BACKSLASH {
        return false;
    }
    after_pattern(rest, 2, delim)
        .and_then(|next| after_pattern(rest, next, delim))
        .is_some_and(|flags| {
            let flag = |c: &u32| (0x30..=0x39).contains(c) || one_of(&[*c], &["g", "I", "p"]);
            rest[flags..].iter().all(flag)
        })
}

/// 旧版の `check_sed`(724 行)。`d` は、この関数のフレームの深さ。
pub fn check_sed(ctx: &mut Ctx<'_>, d: usize, args: &[Word]) -> Outcome<()> {
    let mut scripts: Vec<&Word> = Vec::new();
    let mut files: Vec<&Word> = Vec::new();
    let (mut ended, mut in_place, mut implicit_script) = (false, false, true);
    let mut args = args.iter();
    while let Some(word) = args.next() {
        let text = &word.text[..];
        if !ended && starts_with(text, "-") && text.len() > 1 {
            if eq(text, "--") {
                ended = true;
            } else if one_of(text, &["-i", "--in-place"]) {
                in_place = true;
            } else if starts_with(text, "-i") || starts_with(text, "--in-place") {
                return Err(refuse("sed の in-place 接尾辞を受け付けない"));
            } else if eq(text, "-e") {
                let Some(script) = args.next() else {
                    return Err(refuse("sed -e の値が無い"));
                };
                scripts.push(script);
                implicit_script = false;
            } else if !one_of(text, &["-n", "-E", "-r", "--sandbox"]) {
                return Err(refuse_with(
                    "sed のオプションを受け付けない: ",
                    truncate(text, 100),
                ));
            }
        } else if implicit_script {
            scripts.push(word);
            implicit_script = false;
        } else {
            files.push(word);
        }
    }
    if scripts.is_empty() {
        return Err(refuse("sed の script が無い"));
    }
    if !scripts.iter().all(|script| sed_script_safe(&script.text)) {
        return Err(refuse("sed の read/write/execute または未知の script"));
    }
    if in_place && files.is_empty() {
        return Err(refuse("sed -i の対象が無い"));
    }
    for file in files {
        let target = ctx.resolve(&file.text, file.tilde())?;
        if in_place {
            ctx.check_write(d + 1, &target, "sed -i の対象", WriteOptions::default())?;
        } else {
            ctx.check_path_word(d + 1, &target)?;
        }
    }
    Ok(())
}

/// 旧版の `check_find`(773 行)。
pub fn check_find(args: &[Word]) -> Outcome<()> {
    const DENIED: [&str; 9] = [
        "-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls",
    ];
    match args.iter().find(|word| one_of(&word.text, &DENIED)) {
        Some(word) => Err(refuse_with(
            "find の書き込み/実行 action を受け付けない: ",
            &word.text,
        )),
        None => Ok(()),
    }
}

/// 旧版の `check_awk`(781 行)。
pub fn check_awk(args: &[Word]) -> Outcome<()> {
    const FIXED: [&str; 6] = [
        "{print}",
        "{ print }",
        "{print $0}",
        "{ print $0 }",
        "NR==1 {print}",
        "NR==1 { print }",
    ];
    let Some((_, rest)) = args
        .split_first()
        .filter(|(program, _)| one_of(&program.text, &FIXED))
    else {
        return Err(refuse("awk の任意 program を受け付けない"));
    };
    if rest.iter().any(|word| starts_with(&word.text, "-")) {
        return Err(refuse("awk の program 後の option を受け付けない"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    #[test]
    fn only_short_printing_sed_scripts_are_accepted() {
        for script in [
            "p",
            "1p",
            "1,3p",
            "$p",
            "1,$p",
            "/a\\/b/p",
            "\\,a,p",
            "s/a/b/",
            "s,a,b,g",
            "s/a\\/b/c/p",
        ] {
            assert!(sed_script_safe(&cps(script)), "{script}");
        }
        for script in [
            "",
            "w x",
            "r x",
            "e",
            "1e",
            "s/a/b/w x",
            "s/a/b/e",
            "p;p",
            "p\np",
            "s/a/b",
            "sxaxbx",
            "s a b ",
            "1,p",
            "/a",
            "{p}",
            "1!p",
            "a\\",
        ] {
            assert!(!sed_script_safe(&cps(script)), "{script}");
        }
    }

    #[test]
    fn sed_addresses_and_delimiters_follow_the_character_tables() {
        assert!(sed_script_safe(&cps("\u{663}p")));
        // Unicode 13.0.0 の後に足された数字は、番地にも区切りにもならない。
        assert!(!sed_script_safe(&cps("\u{1e4f0}p")));
        assert!(!sed_script_safe(&cps("s\u{1e4f0}a\u{1e4f0}b\u{1e4f0}")));
        assert!(!sed_script_safe(&cps("s\u{3042}a\u{3042}b\u{3042}")));
        assert!(sed_script_safe(&cps("s\u{3001}a\u{3001}b\u{3001}")));
    }
}
