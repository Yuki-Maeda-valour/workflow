//! 旧版の `publish`(publish-guard.py:268-297)と、その前の確かめ。
//!
//! 単位 2 は、`local_checked_sha`(:95-103)と、2 つの経路の分かれ道と、確かめの子より前の確かめ
//! (push-only の :271-274、PR の :282-286)まで。その後の段(push-only の `config_checked`、PR の `origin_checked`)
//! へ入ると、標準エラーに `R4N の未実装の段: <段の名前>` と改行を出して終了 99 にする(単位 5 で無くす)。
use super::args::{Namespace, Value};
use super::child::{self, Stop};
use super::legacy::{self, Context};
use super::pyio::{Py, Which};
use super::pyjson::chars;
use super::text;
use super::traceback::{CallSite, Exception, Raised, Site};

/// 旧版の `OID`(`(?:[0-9a-f]{40}|[0-9a-f]{64})\Z` を `fullmatch`)。
fn oid(text: &[u32]) -> bool {
    (text.len() == 40 || text.len() == 64)
        && text
            .iter()
            .all(|&code| matches!(code, 0x30..=0x39 | 0x61..=0x66))
}

/// 旧版の `REPO`(`[A-Za-z0-9.-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+\Z` を `fullmatch`)。
fn repo_form(text: &[u32]) -> bool {
    let parts: Vec<&[u32]> = text.split(|&code| code == u32::from(b'/')).collect();
    let [host, owner, name] = parts.as_slice() else {
        return false;
    };
    let ascii = |code: u32, extra: &[u8]| {
        u8::try_from(code).is_ok_and(|byte| byte.is_ascii_alphanumeric() || extra.contains(&byte))
    };
    !host.is_empty()
        && host.iter().all(|&code| ascii(code, b".-"))
        && [owner, name]
            .iter()
            .all(|part| !part.is_empty() && part.iter().all(|&code| ascii(code, b"._-")))
}

/// 旧版の `valid_ref_name`(:83-86)。符号位置で判定する(surrogateescape の符号位置は通る)。
fn valid_ref_name(value: &Value) -> bool {
    let Value::Str(name) = value else {
        // `bool([])` が偽(短絡して、残りを見ない)。
        return false;
    };
    let has = |needle: &str| {
        let needle = text::lit(needle);
        name.windows(needle.len())
            .any(|window| window == needle.as_slice())
    };
    !name.is_empty()
        && name.first() != Some(&u32::from(b'/'))
        && !matches!(name.last(), Some(&code) if code == u32::from(b'/') || code == u32::from(b'.'))
        && !has("..")
        && !has("@{")
        && !name.iter().any(|&code| {
            code < 32 || code == 127 || " ~^:?*[\\".chars().any(|ch| u32::from(ch) == code)
        })
}

/// `not value`(None・空の文字列・`[]` が偽)。
fn falsy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::EmptyList) => true,
        Some(Value::Str(text)) => text.is_empty(),
    }
}

/// `str.strip()`(Python の空白を両端から落とす)。
fn strip(text: &[u32]) -> &[u32] {
    let start = text
        .iter()
        .position(|&code| !chars::is_space(code))
        .unwrap_or(text.len());
    let end = text
        .iter()
        .rposition(|&code| !chars::is_space(code))
        .map_or(start, |index| index + 1);
    &text[start..end.max(start)]
}

fn os_bytes(text: &[u32]) -> Vec<u8> {
    chars::to_os_bytes(text).expect("引数は surrogateescape で戻せる")
}

/// 旧版の `local_checked_sha(directory, branch, held_sha)`(:95-103)。
fn local_checked_sha(
    context: &Context,
    directory: &[u8],
    branch: &Value,
    held_sha: &Value,
) -> Result<(), Stop> {
    let Value::Str(held_sha) = held_sha else {
        // `OID.fullmatch([])`(`--sha=--`)は TypeError。
        return Err(Stop::Raised(Raised::single(
            Site::ShaType,
            Exception {
                type_name: "TypeError",
                value: "expected string or bytes-like object".to_owned(),
            },
        )));
    };
    if !oid(held_sha) {
        return Err(Stop::Failed("レビュー済み SHA が完全な object ID でない"));
    }
    if !valid_ref_name(branch) {
        return Err(Stop::Failed("固定ブランチ名の形でない"));
    }
    let Value::Str(branch) = branch else {
        unreachable!("valid_ref_name は [] を偽にする");
    };
    let mut reference = text::lit("refs/heads/");
    reference.extend_from_slice(branch);
    let args = [
        b"rev-parse".to_vec(),
        b"--verify".to_vec(),
        b"--quiet".to_vec(),
        os_bytes(&reference),
    ];
    let actual = child::git(context, directory, &args, CallSite::RevParse)?;
    if strip(&actual) != held_sha.as_slice() {
        return Err(Stop::Failed("固定ブランチがレビュー済み SHA と一致しない"));
    }
    let mut object = held_sha.clone();
    object.extend(text::lit("^{commit}"));
    let args = [b"cat-file".to_vec(), b"-e".to_vec(), os_bytes(&object)];
    child::git(context, directory, &args, CallSite::CatFile)?;
    Ok(())
}

/// 単位 2 で作っていない段に入ったとき(終了 99)。段の名前は旧版の関数の名前。
fn unfinished(py: &mut Py, stage: &str) -> u8 {
    let line = format!("R4N の未実装の段: {stage}\n");
    if let Some(stream) = py.stream(Which::Stderr) {
        let _ = stream.write(line.as_bytes());
    }
    99
}

/// 旧版の `publish(args)` の、単位 2 で作った所。戻り値は終了値(Stop は main が扱う)。
fn publish_inner(py: &mut Py, context: &Context, namespace: &Namespace) -> Result<u8, Stop> {
    let directory = match namespace.dir.as_ref() {
        Some(Value::Str(dir)) => os_bytes(dir),
        _ => unreachable!("--dir は main の os.path.isdir を通った文字列"),
    };
    let branch = namespace.branch.as_ref().expect("--branch は必須");
    let sha = namespace.sha.as_ref().expect("--sha は必須");
    local_checked_sha(context, &directory, branch, sha)?;
    if namespace.push_only {
        if namespace.set_upstream {
            return Err(Stop::Failed("push-only では追跡設定を変更できない"));
        }
        if falsy(namespace.push_url_digest.as_ref()) {
            return Err(Stop::Failed("push-only に固定 push URL ダイジェストが無い"));
        }
        return Ok(unfinished(py, "config_checked"));
    }
    if falsy(namespace.repo.as_ref())
        || falsy(namespace.base.as_ref())
        || falsy(namespace.body_file.as_ref())
        || falsy(namespace.title.as_ref())
    {
        return Err(Stop::Failed("PR 公開に必要な固定値が無い"));
    }
    if !valid_ref_name(namespace.base.as_ref().expect("falsy でない")) {
        return Err(Stop::Failed("base ブランチ名の形でない"));
    }
    let Some(Value::Str(repo)) = namespace.repo.as_ref() else {
        unreachable!("falsy でない repo は文字列");
    };
    if !repo_form(repo) {
        return Err(Stop::Failed("固定リポジトリ名の形でない"));
    }
    Ok(unfinished(py, "origin_checked"))
}

/// main の `try: return publish(args) except Failed as exc: print(str(exc), file=sys.stderr); return 1`(:321-325)。
pub fn publish(py: &mut Py, context: &Context, namespace: &Namespace) -> Result<u8, Raised> {
    match publish_inner(py, context, namespace) {
        Ok(code) => Ok(code),
        Err(Stop::Failed(message)) => {
            legacy::print_stderr(py, Site::FailedPrint, message.as_bytes())?;
            Ok(1)
        }
        Err(Stop::Raised(raised)) => Err(raised),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn s(text: &str) -> Value {
        Value::Str(text::lit(text))
    }

    #[test]
    fn forms_follow_the_legacy_regexes() {
        assert!(oid(&text::lit(&"a".repeat(40))));
        assert!(oid(&text::lit(&"0".repeat(64))));
        for bad in [
            "a".repeat(39),
            "a".repeat(41),
            "A".repeat(40),
            "g".repeat(40),
            format!("{}\n", "a".repeat(40)),
            "０".repeat(40),
        ] {
            assert!(!oid(&text::lit(&bad)), "{bad:?}");
        }
        assert!(repo_form(&text::lit("github.com/o/r")));
        assert!(repo_form(&text::lit("a-b.c/o_o/r.r-r")));
        for bad in [
            "github.com/o",
            "a/b/c/d",
            "a_b/o/r",
            "a/b/c\n",
            "/o/r",
            "a//r",
            "ｇ/o/r",
        ] {
            assert!(!repo_form(&text::lit(bad)), "{bad:?}");
        }
    }

    #[test]
    fn ref_names_follow_valid_ref_name() {
        assert!(valid_ref_name(&s("task/x")));
        assert!(valid_ref_name(&s("a\u{2028}b")));
        assert!(valid_ref_name(&Value::Str(vec![0xdcff])));
        for bad in [
            "", "/x", "x/", "x.", "a..b", "a@{b", "a b", "a~b", "a^b", "a:b", "a?b", "a*b", "a[b",
            "a\\b", "a\u{1}b", "a\u{7f}b",
        ] {
            assert!(!valid_ref_name(&s(bad)), "{bad:?}");
        }
        assert!(!valid_ref_name(&Value::EmptyList));
    }

    #[test]
    fn strip_removes_python_whitespace_from_both_ends() {
        assert_eq!(
            strip(&text::lit("\u{3000} a b\u{85}\n")),
            text::lit("a b").as_slice()
        );
        assert_eq!(strip(&text::lit(" \t ")), &[] as &[u32]);
        assert_eq!(
            strip(&text::lit("\u{200b}a")),
            text::lit("\u{200b}a").as_slice()
        );
    }
}
