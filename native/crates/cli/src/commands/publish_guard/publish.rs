//! 旧版の `publish`(publish-guard.py:268-297)と、その前の確かめ。
//!
//! 単位 3 までで、`local_checked_sha`(:95-103)と、2 つの経路の分かれ道と、送る前の確かめ(push-only の
//! :271-276、PR の :282-289。確かめの子による origin の判定と設定の確認値・push URL の確認値)を作る。その後の段
//! (両方の経路の push)へ入ると、標準エラーに `R4N の未実装の段: <段の名前>` と改行を出して終了 99 にする
//! (単位 5 で無くす)。
use super::args::{Namespace, Value};
use super::child::{self, Stop};
use super::helper::Helper;
use super::legacy::{self, Context};
use super::pyio::{Py, Which};
use super::pyjson::chars;
use super::pyjson::chars::PyStr;
use super::pyjson::json::{self as pyjson, JsonFailure, JsonPolicy, PyJson};
use super::text;
use super::traceback::{CallSite, ConfigCall, Exception, Raised, Site, ToolCall};
use sha2::{Digest, Sha256};

/// 確かめの子の文(:79)。
const TOOL_FAILED: &str = "公開前のローカル照合が失敗した";
/// origin の判定の出力が JSON の dict でない(:110・:112)。
const DECISION_UNREADABLE: &str = "origin の判定を読めない";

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

/// 旧版の `tool(directory, script, *args)`(:75-80)。確かめの子として自分の実行物を、`argv[0]` を兄弟の
/// スクリプトの名前にして直接の子として起動する(PATH を探さない。上限は git と同じ)。標準出力(改行を変えた後)を返す。
fn tool(
    context: &Context,
    directory: &[u8],
    helper: Helper,
    extra: &[Vec<u8>],
    call: ToolCall,
) -> Result<PyStr, Stop> {
    // 自分の実行物のパスを決められなかったときは、旧版の起動の失敗と同じ文。
    let Some(executable) = context.executable.as_deref() else {
        return Err(Stop::Failed(child::LAUNCH_FAILED));
    };
    let mut argv = vec![
        helper.argv0().as_bytes().to_vec(),
        b"--dir".to_vec(),
        directory.to_vec(),
    ];
    argv.extend(extra.iter().cloned());
    let done = child::run(
        context,
        &argv,
        context.limits.git,
        None,
        Some(executable),
        CallSite::Tool(call),
    )?;
    if done.returncode != 0 {
        return Err(Stop::Failed(TOOL_FAILED));
    }
    Ok(done.stdout)
}

/// `dict.get(key)`(同じ鍵は後の値。`json.loads` の dict と同じ)。
fn get<'a>(object: &'a [(Vec<u32>, PyJson)], key: &str) -> Option<&'a PyJson> {
    let key = text::lit(key);
    object
        .iter()
        .rev()
        .find(|(name, _)| *name == key)
        .map(|(_, value)| value)
}

/// 旧版の `origin_decision(directory)`(:106-113)。JSON の dict の項目を返す。
fn origin_decision(
    context: &Context,
    directory: &[u8],
    call: ToolCall,
) -> Result<Vec<(Vec<u32>, PyJson)>, Stop> {
    let output = tool(context, directory, Helper::Origin, &[], call)?;
    let policy = JsonPolicy {
        int_max_digits: context.int_max_str_digits,
        ..JsonPolicy::default()
    };
    match pyjson::loads_text(&output, policy) {
        Ok(PyJson::Object(items)) => Ok(items),
        // dict でない値(:111-112)と JSONDecodeError(:109-110)。確かめの子はいつも 7 欄の dict を出すので、
        // 入れ子の深さと int の桁の上限(旧版では捕まえない例外)にも届かない。届いたときも同じ文にする。
        Ok(_)
        | Err(
            JsonFailure::Decode { .. }
            | JsonFailure::IntDigits { .. }
            | JsonFailure::Recursion { .. },
        ) => Err(Stop::Failed(DECISION_UNREADABLE)),
    }
}

/// `data.get("origin") is True and data.get("same") is True and data.get("vcs") is False`。
fn unique_origin(data: &[(Vec<u32>, PyJson)]) -> bool {
    matches!(get(data, "origin"), Some(PyJson::Bool(true)))
        && matches!(get(data, "same"), Some(PyJson::Bool(true)))
        && matches!(get(data, "vcs"), Some(PyJson::Bool(false)))
}

/// 旧版の `origin_checked(directory, repo)`(:116-120)。
fn origin_checked(context: &Context, directory: &[u8], repo: &[u32]) -> Result<(), Stop> {
    let data = origin_decision(context, directory, ToolCall::PrOrigin)?;
    let same_repo =
        matches!(get(&data, "repo"), Some(PyJson::String(value)) if value.as_slice() == repo);
    if !(unique_origin(&data) && same_repo) {
        return Err(Stop::Failed("origin の送信先が固定リポジトリと一致しない"));
    }
    Ok(())
}

/// `re.fullmatch(r"sha256:[0-9a-f]{64}", value)`(:124・:136)。
fn digest_form(value: &[u32]) -> bool {
    let prefix = text::lit("sha256:");
    value.len() == 71
        && value.starts_with(&prefix)
        && value[7..]
            .iter()
            .all(|&code| matches!(code, 0x30..=0x39 | 0x61..=0x66))
}

/// 旧版の `config_checked(directory, expected)`(:123-126)。
fn config_checked(
    context: &Context,
    directory: &[u8],
    expected: &Value,
    call: ConfigCall,
) -> Result<(), Stop> {
    let Value::Str(expected) = expected else {
        // `--config-digest=--` の `[]`: `re.fullmatch` の中の TypeError。
        return Err(Stop::Raised(Raised::single(
            Site::ConfigType(call),
            Exception {
                type_name: "TypeError",
                value: "expected string or bytes-like object".to_owned(),
            },
        )));
    };
    if !digest_form(expected) {
        return Err(Stop::Failed("固定設定ダイジェストの形でない"));
    }
    let tool_call = match call {
        ConfigCall::Pr => ToolCall::PrConfig,
        ConfigCall::Push => ToolCall::PushConfig,
    };
    tool(
        context,
        directory,
        Helper::Digest,
        &[b"--expect".to_vec(), os_bytes(expected)],
        tool_call,
    )?;
    Ok(())
}

/// Python の `str.splitlines()` の境目(改行の変換の後なので `\r\n` は来ない)。
fn is_line_boundary(code: u32) -> bool {
    matches!(
        code,
        0x0a | 0x0b | 0x0c | 0x0d | 0x1c | 0x1d | 0x1e | 0x85 | 0x2028 | 0x2029
    )
}

/// 旧版の `effective_push_url_checked(directory, expected)`(:129-146)。
fn effective_push_url_checked(
    context: &Context,
    directory: &[u8],
    expected: &Value,
) -> Result<(), Stop> {
    let Value::Str(expected) = expected else {
        unreachable!("--push-url-digest の [] は、:273 の `not args.push_url_digest` で止まる");
    };
    if !digest_form(expected) {
        return Err(Stop::Failed("固定 push URL ダイジェストの形でない"));
    }
    let data = origin_decision(context, directory, ToolCall::PushOrigin)?;
    if !unique_origin(&data) {
        return Err(Stop::Failed("origin の送信先を一意に確認できない"));
    }
    let args = [
        b"remote".to_vec(),
        b"get-url".to_vec(),
        b"--push".to_vec(),
        b"--all".to_vec(),
        b"origin".to_vec(),
    ];
    let output = child::git(context, directory, &args, CallSite::PushUrl)?;
    let urls: Vec<&[u32]> = output
        .split(|&code| is_line_boundary(code))
        .filter(|line| !line.is_empty())
        .collect();
    let [url] = urls.as_slice() else {
        return Err(Stop::Failed("origin の push URL を一意に確認できない"));
    };
    let actual = format!("sha256:{:x}", Sha256::digest(os_bytes(url)));
    if text::lit(&actual) != *expected {
        return Err(Stop::Failed("origin の push URL が開始時の値と一致しない"));
    }
    Ok(())
}

/// まだ作っていない段に入ったとき(終了 99)。段の名前は旧版の関数の名前。
fn unfinished(py: &mut Py, stage: &str) -> u8 {
    let line = format!("R4N の未実装の段: {stage}\n");
    if let Some(stream) = py.stream(Which::Stderr) {
        let _ = stream.write(line.as_bytes());
    }
    99
}

/// 旧版の `publish(args)` の、単位 3 までで作った所。戻り値は終了値(Stop は main が扱う)。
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
        let config_digest = namespace
            .config_digest
            .as_ref()
            .expect("--config-digest は必須");
        config_checked(context, &directory, config_digest, ConfigCall::Push)?;
        let push_url_digest = namespace.push_url_digest.as_ref().expect("falsy でない");
        effective_push_url_checked(context, &directory, push_url_digest)?;
        return Ok(unfinished(py, "push"));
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
    // These are deliberately the final operations before the exact-SHA push.(:287)
    origin_checked(context, &directory, repo)?;
    let config_digest = namespace
        .config_digest
        .as_ref()
        .expect("--config-digest は必須");
    config_checked(context, &directory, config_digest, ConfigCall::Pr)?;
    Ok(unfinished(py, "push"))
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
    fn digest_form_and_line_boundaries_follow_the_legacy() {
        assert!(digest_form(&text::lit(&format!(
            "sha256:{}",
            "0a".repeat(32)
        ))));
        for bad in [
            format!("sha256:{}", "a".repeat(63)),
            format!("sha256:{}", "a".repeat(65)),
            format!("sha256:{}", "A".repeat(64)),
            format!("sha256:{}\n", "a".repeat(64)),
            format!("SHA256:{}", "a".repeat(64)),
            String::new(),
        ] {
            assert!(!digest_form(&text::lit(&bad)), "{bad:?}");
        }
        for code in [
            0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029,
        ] {
            assert!(is_line_boundary(code), "{code:x}");
        }
        for code in [0x09, 0x20, 0x1f, 0xa0, 0x200b] {
            assert!(!is_line_boundary(code), "{code:x}");
        }
    }

    #[test]
    fn an_unknown_or_missing_executable_is_a_launch_failure() {
        // 自分の実行物のパスを決められないときと、起動が失敗したときは、旧版の起動の失敗と同じ文(:64)。
        for executable in [None, Some(b"/nonexistent/r4n".to_vec())] {
            let context = Context {
                environ: Default::default(),
                int_max_str_digits: 4300,
                doc: None,
                limits: super::super::Limits::PRODUCT,
                child_limits: None,
                executable,
            };
            for helper in [Helper::Origin, Helper::Digest] {
                let stopped = tool(&context, b".", helper, &[], ToolCall::PrOrigin);
                assert!(matches!(
                    stopped,
                    Err(Stop::Failed(message)) if message == child::LAUNCH_FAILED
                ));
            }
        }
    }

    #[test]
    fn json_get_reads_the_last_duplicate() {
        let items = vec![
            (text::lit("origin"), PyJson::Bool(false)),
            (text::lit("origin"), PyJson::Bool(true)),
        ];
        assert!(matches!(get(&items, "origin"), Some(PyJson::Bool(true))));
        assert!(get(&items, "same").is_none());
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
