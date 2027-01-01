//! 旧版の `publish`(publish-guard.py:334-365)と、その前の確かめ。
//!
//! `local_checked_sha`(:161-169)と、2 つの経路の分かれ道と、送る前の確かめ(push-only の :337-342、PR の :349-356。
//! 確かめの子による origin の判定と設定の確認値・push URL の確認値)と、送信(:344・:358)・送り先の確かめ
//! (`remote_checked` :215-227)・追跡設定(`set_tracking` :230-237)を作る。PR の経路の終わり(`created_pr_checked` と
//! URL の出力。:363-364)は `created.rs` にある。
use super::args::{Namespace, Value};
use super::child::{self, Stop};
use super::display;
use super::helper::Helper;
use super::legacy::{self, Context};
use super::pyio::Py;
use super::pyjson::chars;
use super::pyjson::chars::PyStr;
use super::pyjson::json::{self as pyjson, JsonFailure, JsonPolicy, PyJson};
use super::text;
use super::traceback::{CallSite, ConfigCall, Exception, Raised, Site, ToolCall};
use sha2::{Digest, Sha256};

/// 確かめの子の文(:145)。
const TOOL_FAILED: &str = "公開前のローカル照合が失敗した";
/// origin の判定の出力が JSON の dict でない(:176・:178)。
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

/// 旧版の `valid_ref_name`(:149-152)。符号位置で判定する(surrogateescape の符号位置は通る)。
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
pub(super) fn strip(text: &[u32]) -> &[u32] {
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

pub(super) fn os_bytes(text: &[u32]) -> Vec<u8> {
    chars::to_os_bytes(text).expect("引数は surrogateescape で戻せる")
}

/// 旧版の `local_checked_sha(directory, branch, held_sha)`(:161-169)。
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
    let args = [
        b"rev-parse".to_vec(),
        b"--verify".to_vec(),
        b"--quiet".to_vec(),
        os_bytes(&head_ref(branch)),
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

/// 旧版の `tool(directory, script, *args)`(:141-146)。確かめの子として自分の実行物を、`argv[0]` を兄弟の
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
pub(super) fn get<'a>(object: &'a [(Vec<u32>, PyJson)], key: &str) -> Option<&'a PyJson> {
    let key = text::lit(key);
    object
        .iter()
        .rev()
        .find(|(name, _)| *name == key)
        .map(|(_, value)| value)
}

/// 旧版の `origin_decision(directory)`(:172-179)。JSON の dict の項目を返す。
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
        // dict でない値(:177-178)と JSONDecodeError(:175-176)。確かめの子はいつも 7 欄の dict を出すので、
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

/// 旧版の `origin_checked(directory, repo)`(:182-186)。
fn origin_checked(context: &Context, directory: &[u8], repo: &[u32]) -> Result<(), Stop> {
    let data = origin_decision(context, directory, ToolCall::PrOrigin)?;
    let same_repo =
        matches!(get(&data, "repo"), Some(PyJson::String(value)) if value.as_slice() == repo);
    if !(unique_origin(&data) && same_repo) {
        return Err(Stop::Failed("origin の送信先が固定リポジトリと一致しない"));
    }
    Ok(())
}

/// `re.fullmatch(r"sha256:[0-9a-f]{64}", value)`(:190・:202)。
fn digest_form(value: &[u32]) -> bool {
    let prefix = text::lit("sha256:");
    value.len() == 71
        && value.starts_with(&prefix)
        && value[7..]
            .iter()
            .all(|&code| matches!(code, 0x30..=0x39 | 0x61..=0x66))
}

/// 旧版の `config_checked(directory, expected)`(:189-192)。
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
pub(super) fn is_line_boundary(code: u32) -> bool {
    matches!(
        code,
        0x0a | 0x0b | 0x0c | 0x0d | 0x1c | 0x1d | 0x1e | 0x85 | 0x2028 | 0x2029
    )
}

/// 旧版の `effective_push_url_checked(directory, expected)`(:195-212)。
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

/// `f"refs/heads/{branch}"`。
fn head_ref(branch: &[u32]) -> PyStr {
    let mut reference = text::lit("refs/heads/");
    reference.extend_from_slice(branch);
    reference
}

/// `f"{sha}:refs/heads/{branch}"`(push の引数と、porcelain の行の 2 列目)。
fn refspec(sha: &[u32], branch: &[u32]) -> PyStr {
    let mut spec = sha.to_vec();
    spec.push(u32::from(b':'));
    spec.extend(head_ref(branch));
    spec
}

/// 両方の経路の `git push`(:344・:358)。完全な SHA を 1 つのブランチへ 1 回だけ送る(再試行しない)。
fn push(context: &Context, directory: &[u8], spec: &[u32], call: CallSite) -> Result<(), Stop> {
    let args = [
        b"push".to_vec(),
        b"--no-follow-tags".to_vec(),
        b"--recurse-submodules=no".to_vec(),
        b"origin".to_vec(),
        os_bytes(spec),
    ];
    child::git(context, directory, &args, call)?;
    Ok(())
}

/// `git push --dry-run --porcelain` の出力の、タブを含む行(:225-226)がちょうど 1 行・3 列・1 列目が `=`・2 列目が
/// `spec` か。ブランチの名前に U+2028 などの区切りがあれば、行が分かれて偽になる(旧版どおり)。
fn already_up_to_date(output: &[u32], spec: &[u32]) -> bool {
    const TAB: u32 = 0x09;
    let mut records = output
        .split(|&code| is_line_boundary(code))
        .filter(|line| line.contains(&TAB))
        .map(|line| line.split(|&code| code == TAB).collect::<Vec<_>>());
    let (Some(record), None) = (records.next(), records.next()) else {
        return false;
    };
    matches!(record.as_slice(), [flag, sent, _] if *flag == [u32::from(b'=')] && *sent == spec)
}

/// 旧版の `remote_checked(directory, branch, held_sha)`(:215-227)。送った先と同じ解決で、もう一度 dry-run で照らす。
fn remote_checked(
    context: &Context,
    directory: &[u8],
    spec: &[u32],
    call: CallSite,
) -> Result<(), Stop> {
    let args = [
        b"push".to_vec(),
        b"--dry-run".to_vec(),
        b"--porcelain".to_vec(),
        b"--no-follow-tags".to_vec(),
        b"--recurse-submodules=no".to_vec(),
        b"origin".to_vec(),
        os_bytes(spec),
    ];
    let output = child::git(context, directory, &args, call)?;
    if !already_up_to_date(&output, spec) {
        return Err(Stop::Failed(
            "送信後の remote branch がレビュー済み SHA と一致しない",
        ));
    }
    Ok(())
}

/// 旧版の `set_tracking(directory, branch)`(:230-237)。`DEV_WORKFLOW_LOOP_ITER` は `os.environ` の写しの値
/// (同じ名前の重複は最初の値)で、空でなければ拒否する。
fn set_tracking(context: &Context, directory: &[u8], branch: &[u32]) -> Result<(), Stop> {
    if context
        .environ
        .get(b"DEV_WORKFLOW_LOOP_ITER")
        .is_some_and(|value| !value.is_empty())
    {
        return Err(Stop::Failed(
            "無人のイテレーションでは追跡設定を変更できない",
        ));
    }
    for (key, value, call) in [
        ("remote", text::lit("origin"), CallSite::TrackingRemote),
        ("merge", head_ref(branch), CallSite::TrackingMerge),
    ] {
        let mut name = text::lit("branch.");
        name.extend_from_slice(branch);
        name.extend(text::lit(&format!(".{key}")));
        let args = [
            b"config".to_vec(),
            b"--local".to_vec(),
            b"--replace-all".to_vec(),
            os_bytes(&name),
            os_bytes(&value),
        ];
        child::git(context, directory, &args, call)?;
    }
    Ok(())
}

/// 旧版の `publish(args)`。戻り値は終了値(Stop は main が扱う)。
fn publish_inner(py: &mut Py, context: &Context, namespace: &Namespace) -> Result<u8, Stop> {
    let directory = match namespace.dir.as_ref() {
        Some(Value::Str(dir)) => os_bytes(dir),
        _ => unreachable!("--dir は main の os.path.isdir を通った文字列"),
    };
    let branch = namespace.branch.as_ref().expect("--branch は必須");
    let sha = namespace.sha.as_ref().expect("--sha は必須");
    local_checked_sha(context, &directory, branch, sha)?;
    let (Value::Str(branch), Value::Str(sha)) = (branch, sha) else {
        unreachable!("local_checked_sha を通った --branch と --sha は文字列");
    };
    let spec = refspec(sha, branch);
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
        push(context, &directory, &spec, CallSite::PushOnlyPush)?;
        remote_checked(context, &directory, &spec, CallSite::PushOnlyDryRun)?;
        child::git_env_unchanged(context, CallSite::PushOnlyDryRun)?;
        py.print(b"PUSH_ONLY").map_err(|error| {
            Stop::Raised(Raised::single(
                Site::PushOnlyPrint,
                display::io_exception(error),
            ))
        })?;
        return Ok(0);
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
    // These are deliberately the final operations before the exact-SHA push.(:354)
    origin_checked(context, &directory, repo)?;
    let config_digest = namespace
        .config_digest
        .as_ref()
        .expect("--config-digest は必須");
    config_checked(context, &directory, config_digest, ConfigCall::Pr)?;
    push(context, &directory, &spec, CallSite::PrPush)?;
    remote_checked(context, &directory, &spec, CallSite::PrDryRun)?;
    child::git_env_unchanged(context, CallSite::PrDryRun)?;
    if namespace.set_upstream {
        set_tracking(context, &directory, branch)?;
    }
    super::created::publish_created(py, context, &directory, namespace)
}

/// main の `try: return publish(args) except Failed as exc: print(str(exc), file=sys.stderr); return 1`(:389-393)。
pub fn publish(py: &mut Py, context: &Context, namespace: &Namespace) -> Result<u8, Raised> {
    match publish_inner(py, context, namespace) {
        Ok(code) => Ok(code),
        Err(Stop::Failed(message)) => {
            legacy::print_stderr(py, Site::FailedPrint, message.as_bytes())?;
            Ok(1)
        }
        Err(Stop::FailedText(message)) => {
            legacy::print_stderr(py, Site::FailedPrint, &text::encode_stderr(&message))?;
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

    fn context(executable: Option<Vec<u8>>) -> Context {
        Context {
            environ: Default::default(),
            int_max_str_digits: 4300,
            doc: None,
            limits: super::super::Limits::PRODUCT,
            child_limits: None,
            executable,
            git_envs: Default::default(),
        }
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
    fn dry_run_records_follow_remote_checked() {
        let sha = "a".repeat(40);
        let spec = refspec(&text::lit(&sha), &text::lit("task/x"));
        assert_eq!(spec, text::lit(&format!("{sha}:refs/heads/task/x")));
        let row = format!("=\t{sha}:refs/heads/task/x\t[up to date]");
        let same = |output: &str| already_up_to_date(&text::lit(output), &spec);
        for good in [
            format!("To https://github.com/o/r.git\n{row}\nDone\n"),
            row.clone(),
            format!("{row}\u{2028}x\n"),
            row.replace("[up to date]", ""),
        ] {
            assert!(same(&good), "{good:?}");
        }
        for bad in [
            String::new(),
            "To x\nDone\n".to_owned(),
            format!("{row}\n{row}\n"),
            format!("{row}\nx\ty\n"),
            format!("{row}\tx\n"),
            format!("=\t{sha}:refs/heads/task/x\n"),
            row.replacen('=', "*", 1),
            row.replacen('=', " ", 1),
            row.replacen('=', "!", 1),
            row.replacen('=', "= ", 1),
            row.replacen('=', "", 1),
            row.replace("task/x", "task/y"),
            row.replace("task/x", "task\u{2028}/x"),
        ] {
            assert!(!same(&bad), "{bad:?}");
        }
        // ブランチの名前の区切りで、期待する 2 列目を持つ行が分かれる。
        for boundary in ["\u{2028}", "\u{2029}", "\u{85}"] {
            let spec = refspec(&text::lit(&sha), &text::lit(&format!("a{boundary}b")));
            let output = format!("=\t{sha}:refs/heads/a{boundary}b\t[up to date]\n");
            assert!(!already_up_to_date(&text::lit(&output), &spec));
        }
    }

    #[test]
    fn tracking_is_refused_only_for_a_non_empty_loop_iteration() {
        // 拒否は git を起動する前。空と無しは git へ進む(PATH を空にして、起動の失敗で止める)。
        for (value, message) in [
            (None, child::LAUNCH_FAILED),
            (Some(b"".as_slice()), child::LAUNCH_FAILED),
            (Some(b"0"), "無人のイテレーションでは追跡設定を変更できない"),
            (Some(b" "), "無人のイテレーションでは追跡設定を変更できない"),
        ] {
            let mut context = context(None);
            context.environ.insert(b"PATH", b"/nonexistent");
            if let Some(value) = value {
                context.environ.insert(b"DEV_WORKFLOW_LOOP_ITER", value);
            }
            let stopped = set_tracking(&context, b".", &text::lit("task/x"));
            assert!(
                matches!(stopped, Err(Stop::Failed(found)) if found == message),
                "{value:?}"
            );
        }
    }

    #[test]
    fn an_unknown_or_missing_executable_is_a_launch_failure() {
        // 自分の実行物のパスを決められないときと、起動が失敗したときは、旧版の起動の失敗と同じ文(:128)。
        for executable in [None, Some(b"/nonexistent/r4n".to_vec())] {
            let context = context(executable);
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
