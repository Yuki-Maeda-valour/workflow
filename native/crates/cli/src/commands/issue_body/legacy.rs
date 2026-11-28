//! 旧版 issue-body.py の `main`(:471-515)と `run`(:450-462)の写し。
//!
//! - 単位 1: 引数の解析(`parser.parse_args()`)。
//! - 単位 2: `check-checkboxes`(`run_update` の :367-371)と、`main` の `except`・「停止:」・成功の出力。
//! - 単位 3: `preflight`(`run` の :453-456。`resolve_repo` → `permission`)。
//! - 単位 4: `snapshot`(`run` の :454-462・`run_snapshot` :401-417・`check_execution` :259-274・保存)。
//! - 単位 5: `update`(`run_update` :367-398)・`create`(`run_create` :420-447)。
use super::Limits;
use super::args::{self, Abort, Namespace, Value};
use super::checkbox::check_checkboxes;
use super::display::io_exception;
use super::errors::{Catch, PyError};
use super::pyio::{IoError, Py, Which};
use super::r4a::json::{self as r4a_json, PyJson};
use super::snapshot::read_snapshot;
use super::traceback::{Exception, Frame, Raised, frames as f};

/// 旧版の docstring(`main` が `ArgumentParser(description=__doc__)` に渡す)。
pub const DOC: &str = "GitHub Issue 本文を控え、競合を確かめてから書き換える。\n\
\n\
本文の機密検査、公開作成の承認、承認済み設計の値の保持は呼出元の責務。\n\
取得から書込までを原子的にする API ではない。競合時は再試行も自動統合もしない。\n";

/// `main` の `except` が、`IssueError` でない例外に出す文(:511)。
pub const IO_MESSAGE: &str =
    "ファイルまたは応答を読み書きできない。入力の形式と出力先を確認してください";

/// 旧版を起動したときの設定。
#[derive(Clone, Copy, Debug)]
pub struct Settings {
    /// `__doc__`(`PYTHONOPTIMIZE` が 2 以上なら None)。
    pub doc: Option<&'static str>,
    /// `int()` の桁数の上限(0 は上限なし)。
    pub int_max_digits: u64,
    /// `HelpFormatter` の幅(端末の列の数 − 2)。
    pub width: i64,
    /// gh と `ssh -G` の時間の上限。
    pub limits: Limits,
}

/// `print(text, file=…)`(本文と改行を別々の write で渡し、呼出しの後に印を見る)。
fn print_to(py: &mut Py, which: Which, text: &[u8]) -> Result<(), IoError> {
    if py.has(which) && (!py.write_object(which, text) || !py.write_string(which, b"\n")) {
        // 届かない: print_to の書込みが偽を返すときは、Py が例外(py.err)を残す(pyio.rs の約束)。
        return Err(py.err.take().expect("失敗した書込みは例外を残す"));
    }
    py.eval_breaker()
}

fn interrupt(frames: Vec<Frame>) -> Raised {
    Raised::single(frames, Exception::keyboard_interrupt())
}

/// `sys.exit(main())`。終了値か、捕まえない例外を返す。
pub fn main(py: &mut Py, argv: &[Vec<u8>], settings: Settings) -> Result<u8, Raised> {
    if py.eval_breaker().is_err() {
        return Err(interrupt(vec![f::MODULE]));
    }
    let namespace = match args::parse_args(
        py,
        argv,
        settings.doc,
        settings.int_max_digits,
        settings.width,
    ) {
        Ok(namespace) => namespace,
        Err(Abort::Exit(code)) => return Ok(code),
        Err(Abort::Raised(raised)) => return Err(raised),
    };
    let outcome = match namespace.command.as_str() {
        "check-checkboxes" => run_check_checkboxes(&namespace, settings),
        "preflight" => run_preflight(&namespace, settings),
        "snapshot" => run_snapshot_command(&namespace, settings),
        "update" => run_update(&namespace, settings),
        "create" => run_create_command(&namespace, settings),
        // argparse の add_subparsers(required=True)の選択肢は上の 5 つだけなので、ほかの名前は届かない。
        _ => unreachable!("argparse が 5 つのコマンドのどれかを選んだ"),
    };
    if py.eval_breaker().is_err() {
        return Err(interrupt(vec![f::MODULE, f::MAIN_RUN]));
    }
    match outcome {
        Ok(result) => {
            // print(json.dumps(result, ensure_ascii=False))(:514)。結果の値は ASCII の数と鍵だけ。
            // 標準出力は UTF-8+surrogateescape。U+DC80〜U+DCFF の外の surrogate(書込みの後に取り直した題名)は、
            // 書く前の符号化の UnicodeEncodeError(位置は json.dumps の字の中。設計の「維持する動作」2 の 2)。
            let text = r4a_json::dumps(&result, false);
            let raw = match super::r4a::chars::to_os_bytes(&text) {
                Ok(raw) => raw,
                Err(error) => {
                    return Err(Raised::single(
                        vec![f::MODULE, f::MAIN_PRINT_RESULT],
                        super::errors::utf8_encode_error(&text, error.start, error.end),
                    ));
                }
            };
            match print_to(py, Which::Stdout, &raw) {
                Ok(()) => Ok(0),
                Err(error) => Err(written(error, vec![f::MODULE, f::MAIN_PRINT_RESULT], None)),
            }
        }
        Err(error) => stop(py, error),
    }
}

/// 書込みの失敗の例外(`except` の中なら前の例外につなぐ)。
fn written(error: IoError, frames: Vec<Frame>, context: Option<Raised>) -> Raised {
    let exception = io_exception(error);
    match context {
        Some(chain) => chain.during(frames, exception),
        None => Raised::single(frames, exception),
    }
}

/// `main` の `except (IssueError, OSError, UnicodeError)`(:504-513)。ほかの例外は捕まえない。
fn stop(py: &mut Py, error: PyError) -> Result<u8, Raised> {
    let message = match &error.catch {
        Catch::Uncaught | Catch::Value => return Err(error.chain),
        Catch::Issue(message) => message.clone(),
        Catch::Execution { message, printed } => {
            // print(json.dumps({…本文を除いた値…}, ensure_ascii=False))(:506-507)。
            if let Err(write) = print_to(py, Which::Stdout, printed.as_bytes()) {
                return Err(written(
                    write,
                    vec![f::MODULE, f::MAIN_PRINT_EXECUTION],
                    Some(error.caught_chain()),
                ));
            }
            message.clone()
        }
        Catch::Os | Catch::Unicode => IO_MESSAGE.to_owned(),
    };
    let text = super::bytes::stderr(format!("停止: {message}").as_bytes());
    match print_to(py, Which::Stderr, &text) {
        Ok(()) => Ok(1),
        Err(write) => Err(written(
            write,
            vec![f::MODULE, f::MAIN_STOP],
            Some(error.caught_chain()),
        )),
    }
}

/// `run`(:453-456)の `preflight` の分: `resolve_repo(args.dir)` → `permission(repo)`。
fn run_preflight(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let repo = super::origin::resolve_repo(
        namespace.get("dir"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_RESOLVE],
        settings.limits.ssh,
    )?;
    let result = super::gh::permission(
        &repo,
        settings.limits.gh,
        &[f::MODULE, f::MAIN_RUN, f::RUN_PERMISSION],
        super::pyjson::PREFLIGHT_PERMISSION_DEPTH,
        settings.int_max_digits,
    )?;
    Ok(result.to_json())
}

/// `json.dumps(value, ensure_ascii=False)`(書く値は surrogate を含まない。題名と本文は保存の厳密な符号化を通った)。
fn dumps_text(value: &PyJson) -> String {
    r4a_json::dumps(value, false)
        .into_iter()
        .filter_map(char::from_u32)
        .collect()
}

/// `{key: value for key, value in result.items() if key != "body"}`(:462・:506)。
fn without_body(value: &PyJson) -> PyJson {
    // 渡すのは snapshot() が組んだ辞書だけ(入力からは届かない)。
    let PyJson::Object(entries) = value else {
        // 届かない: 渡すのは snapshot() が組んだ辞書だけ。
        unreachable!("snapshot() の値は辞書")
    };
    let body = super::values::from_str("body");
    PyJson::Object(
        entries
            .iter()
            .filter(|(key, _)| *key != body)
            .cloned()
            .collect(),
    )
}

/// `run`(:454-462)の `snapshot` の分: `resolve_repo` → `output_available(args.out)` → `run_snapshot`。
fn run_snapshot_command(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let repo = super::origin::resolve_repo(
        namespace.get("dir"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_RESOLVE],
        settings.limits.ssh,
    )?;
    super::files::output_available(
        namespace.get("out"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_OUTPUT_AVAILABLE],
    )?;
    let result = run_snapshot(
        namespace,
        &repo,
        settings,
        &[f::MODULE, f::MAIN_RUN, f::RUN_SNAPSHOT],
    )?;
    Ok(without_body(&result))
}

/// `run_snapshot(args, repo)`(:401-417)。`outer` は `run_snapshot` を呼んだ段まで。
fn run_snapshot(
    namespace: &Namespace,
    repo: &[u32],
    settings: Settings,
    outer: &[Frame],
) -> Result<PyJson, PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let for_execution = *namespace.get("for_execution") == Value::Flag(true);
    let approved = namespace.get("approve_body_sha256");
    let since = namespace.get("edits_since");
    if *approved != Value::Absent && !for_execution {
        return Err(PyError::issue(
            with(&[f::RUN_SNAPSHOT_APPROVE]),
            "--approve-body-sha256 は --for-execution と併せて指定してください",
        ));
    }
    if *since != Value::Absent && !for_execution {
        return Err(PyError::issue(
            with(&[f::RUN_SNAPSHOT_EDITS]),
            "--edits-since は --for-execution と併せて指定してください",
        ));
    }
    let body_out = super::files::output_available(
        namespace.get("body_out"),
        &with(&[f::RUN_SNAPSHOT_BODY_OUT]),
    )?;
    // args.out は、呼出元の run が先に output_available(:457)へ通した文字列(`[]` はそこで TypeError)。
    // 文字列でなければ、同じ確かめの誤りを返す(パニックしない)。
    let out = match namespace.get("out") {
        Value::Text(raw) => raw.as_slice(),
        other => super::files::output_available(other, outer)?,
    };
    let same = with(&[f::RUN_SNAPSHOT_SAME]);
    if super::files::absolute(out, &same)? == super::files::absolute(body_out, &same)? {
        return Err(PyError::issue(
            with(&[f::RUN_SNAPSHOT_SAME_RAISE]),
            "本文と控えの出力先が同じ",
        ));
    }
    // args.issue は、argparse の required・type=positive を通った整数か、`--issue=--` の `[]`(型の変換をしない)。
    // `[]` は、旧版と同じく gh issue view [] を起動し、番号の確かめ(:149)で止まる。
    let issue = match namespace.get("issue") {
        Value::Int(digits) => super::fetch::Issue::Number(digits),
        _ => super::fetch::Issue::EmptyList,
    };
    let result = super::fetch::fetch(
        &repo.to_vec(),
        issue,
        true,
        settings.limits.gh,
        settings.int_max_digits,
        &with(&[f::RUN_SNAPSHOT_FETCH]),
    )?;
    // save_snapshot(args.out, result)(:363-364): 厳密な UTF-8 へ符号化してから開く。
    save_snapshot(out, &result, &with(&[f::RUN_SNAPSHOT_SAVE]))?;
    // save(args.body_out, result["body"].encode("utf-8"))(本文は raw_sha の符号化を通った)。
    // result は snapshot() が組んだ辞書で、"body" は文字列(入力からは届かない)。
    let Some(PyJson::String(body)) = super::pyjson::get(&result, "body") else {
        // 届かない: result は snapshot() が組んだ辞書で、body は文字列。
        unreachable!("snapshot() の値は本文を持つ")
    };
    // 届かない: 本文は snapshot() の raw_sha が厳密な UTF-8 へ符号化できると確かめた。
    let body = super::r4a::chars::to_utf8_strict(body).expect("raw_sha が符号化を確かめた");
    super::files::save(body_out, &body, &with(&[f::RUN_SNAPSHOT_SAVE_BODY]))?;
    if for_execution
        && let Err(error) =
            check_execution(&result, approved, since, &with(&[f::RUN_SNAPSHOT_CHECK]))
    {
        // except IssueError as exc: raise ExecutionError(str(exc), result) from exc(:415-416)
        let super::errors::Catch::Issue(message) = &error.catch else {
            return Err(error);
        };
        return Err(PyError::execution(
            super::errors::caught_at(error.chain.clone(), &f::RUN_SNAPSHOT_CHECK),
            with(&[f::RUN_SNAPSHOT_RAISE]),
            message,
            dumps_text(&without_body(&result)),
        ));
    }
    Ok(result)
}

/// `check_execution(value, approved_sha, edits_since)`(:259-274)。`outer` は呼んだ段まで。
fn check_execution(
    value: &PyJson,
    approved: &Value,
    since: &Value,
    outer: &[Frame],
) -> Result<(), PyError> {
    use super::values::{casefold_ascii, edit_time};
    // value は snapshot() が組んだ辞書(15 の鍵。作者・実行者・編集者は LOGIN に合った文字列、日時は edit_time を
    // 通った値)。下の expect・unreachable は、その約束で入力からは届かない。
    let with = |more: &[Frame]| [outer, more].concat();
    // 届かない: value は snapshot() が組んだ 15 の鍵の辞書。
    let field = |key: &str| super::pyjson::get(value, key).expect("snapshot() の鍵");
    // :261 since = None if edits_since in {None, "null"} else edit_time(edits_since)
    let since = match since {
        Value::Absent => None,
        Value::Text(raw) if raw.as_slice() == b"null" => None,
        Value::Text(raw) => Some(super::snapshot::checked_edit_time(
            &PyJson::String(super::code_points(raw)),
            &with(&[f::CHECK_EXEC_SINCE]),
        )?),
        _ => {
            return Err(PyError::uncaught(Raised::single(
                with(&[f::CHECK_EXEC_SINCE]),
                Exception::new("TypeError", "unhashable type: 'list'"),
            )));
        }
    };
    // :262-264
    if let Some(since) = since {
        let last = field("last_edited_at");
        // 届かない: last_edited_at は snapshot() の edit_time を通った値。
        if *last == PyJson::Null || since > edit_time(last).expect("snapshot() が確かめた") {
            return Err(PyError::issue(
                with(&[f::CHECK_EXEC_AFTER]),
                "保持した編集日時が今回の最終編集より後。実行せず人に確認してください",
            ));
        }
    }
    // :265-266
    let approved = match approved {
        Value::Absent => None,
        Value::Text(raw) => Some(Some(super::code_points(raw))),
        // `[]` は None でなく、どの文字列とも等しくない。
        _ => Some(None),
    };
    let PyJson::String(body_sha256) = field("body_sha256") else {
        // 届かない: body_sha256 は snapshot() が作った文字列。
        unreachable!("snapshot() の値")
    };
    if let Some(approved) = &approved
        && approved.as_ref() != Some(body_sha256)
    {
        return Err(PyError::issue(
            with(&[f::CHECK_EXEC_SHA]),
            "人が確認した本文と今回の本文が違う。実行せず確認を取り直してください",
        ));
    }
    // :267-274
    let login = |value: &PyJson| match value {
        PyJson::String(text) => casefold_ascii(text),
        // 届かない: 作者・実行者・編集者は snapshot() が LOGIN に合った文字列だと確かめた。
        _ => unreachable!("snapshot() が確かめた"),
    };
    let viewer = login(field("viewer"));
    let PyJson::Array(edits) = field("edits") else {
        // 届かない: edits は snapshot() が組んだ配列。
        unreachable!("snapshot() の値")
    };
    let foreign = edits.iter().any(|edit| {
        // 届かない: edits の要素は snapshot() が editor・edited_at の鍵で組んだ辞書。
        let editor = login(super::pyjson::get(edit, "editor").expect("編集者"));
        editor != viewer
            && since.is_none_or(|since| {
                // 届かない: edits の日時は snapshot() の edit_time を通った値。
                edit_time(super::pyjson::get(edit, "edited_at").expect("日時"))
                    .expect("snapshot() が確かめた")
                    >= since
            })
    });
    if (*field("author_is_bot") == PyJson::Bool(true)
        || login(field("author")) != viewer
        || foreign)
        && approved.is_none()
    {
        return Err(PyError::issue(
            with(&[f::CHECK_EXEC_FOREIGN_RAISE]),
            "Issue の作者または確認対象の編集者が実行者と違う。実行せず、取得した本文と\
設計レビュー行の値を人に示して確認してください。\
承認後だけ --approve-body-sha256 に確認した本文の body_sha256 を渡してください",
        ));
    }
    Ok(())
}

/// `public_security(info, args)`(:347-349)。`outer` は呼んだ段まで。
fn public_security(
    info: &super::gh::Permission,
    namespace: &Namespace,
    outer: &[Frame],
) -> Result<(), PyError> {
    let flag = |name: &str| *namespace.get(name) == Value::Flag(true);
    if !info.is_private && flag("security_task") && !flag("approve_public_security") {
        return Err(PyError::issue(
            [outer, &[f::PUBLIC_SECURITY_RAISE]].concat(),
            "セキュリティ修正を公開 Issue に書く前の承認が必要(--approve-public-security)",
        ));
    }
    Ok(())
}

/// 辞書の値(呼出元が組んだ辞書か、鍵の集合を確かめた控えの鍵)。無ければ None の扱い(`PyJson::Null`)。
fn field<'a>(value: &'a PyJson, key: &str) -> &'a PyJson {
    super::pyjson::get(value, key).unwrap_or(&PyJson::Null)
}

/// 試みた後の失敗(:388-391・:443-446)の文。`IssueError` だけ `(…)` を添える。捕まえない種類なら None。
fn after_attempt(error: &PyError, catches_value: bool) -> Option<String> {
    match &error.catch {
        Catch::Issue(message) | Catch::Execution { message, .. } => Some(format!("({message})")),
        Catch::Os | Catch::Unicode => Some(String::new()),
        Catch::Value if catches_value => Some(String::new()),
        Catch::Value | Catch::Uncaught => None,
    }
}

/// `run_update(args)`(:367-398)の `update` の分。
fn run_update(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    use super::fetch::{Issue, fetch};
    use super::values::casefold_ascii;
    let outer = [f::MODULE, f::MAIN_RUN, f::RUN_UPDATE_CALL];
    let with = |more: &[Frame]| [&outer[..], more].concat();
    let before = read_snapshot(
        namespace.get("snapshot"),
        namespace.get("expect_body_sha256"),
        &with(&[f::RUN_UPDATE_SNAPSHOT]),
        settings.int_max_digits,
    )?;
    let body = super::files::read_text(namespace.get("body_file"), &with(&[f::RUN_UPDATE_BODY]))?;
    // :372-373 before["issue"] != args.issue(args.issue が `[]` なら必ず違う)
    let args_issue = match namespace.get("issue") {
        Value::Int(digits) => Some(digits.as_slice()),
        _ => None,
    };
    let before_issue = match field(&before, "issue") {
        PyJson::Int {
            negative: false,
            digits,
        } => Some(digits.as_slice()),
        _ => None,
    };
    let (Some(issue), true) = (
        args_issue,
        args_issue.is_some() && args_issue == before_issue,
    ) else {
        return Err(PyError::issue(
            with(&[f::RUN_UPDATE_ISSUE_RAISE]),
            "指定した Issue 番号と本文の控えの番号が違う",
        ));
    };
    // :374 check_digest(before, body, args.expect_task_digest)(:340-344)
    let expected = namespace.get("expect_task_digest");
    if *expected != Value::Absent {
        let mismatch = match expected {
            Value::Text(raw) => {
                let expected = super::code_points(raw);
                let before_digest = field(&before, "task_digest");
                *before_digest == PyJson::Null
                    || *before_digest != PyJson::String(expected.clone())
                    || super::snapshot::body_digest(&body)
                        .map(|digest| super::values::from_str(&digest))
                        != Some(expected)
            }
            // `[]` はどの文字列とも等しくない(None でもない)。
            _ => true,
        };
        if mismatch {
            return Err(PyError::issue(
                with(&[f::RUN_UPDATE_DIGEST, f::CHECK_DIGEST_RAISE]),
                "承認した本文の値と一致しない。設計の承認を取り直してください",
            ));
        }
    }
    // :375-376
    // 控えの本文は read_snapshot が文字列を確かめた。
    let PyJson::String(before_body) = field(&before, "body") else {
        // 届かない: read_snapshot が body を文字列と確かめた。
        unreachable!("read_snapshot が本文の型を確かめた")
    };
    if *namespace.get("checkbox_only") == Value::Flag(true) {
        check_checkboxes(before_body, &body, &with(&[f::RUN_UPDATE_CHECKBOX]))?;
    }
    // :377-379
    let repo = super::origin::resolve_repo(
        namespace.get("dir"),
        &with(&[f::RUN_UPDATE_RESOLVE]),
        settings.limits.ssh,
    )?;
    if *field(&before, "repo") != PyJson::String(repo.clone()) {
        return Err(PyError::issue(
            with(&[f::RUN_UPDATE_REPO_RAISE]),
            "origin のリポジトリが本文の取得時と違う",
        ));
    }
    // :380 public_security(permission(repo), args)
    let site = with(&[f::RUN_UPDATE_PERMISSION]);
    let info = super::gh::permission(
        &repo,
        settings.limits.gh,
        &site,
        super::pyjson::PERMISSION_DEPTH,
        settings.int_max_digits,
    )?;
    public_security(&info, namespace, &site)?;
    // :381-384(控えの番号は read_snapshot が 1 以上の整数を確かめ、上で args.issue と同じと確かめた)
    let current = fetch(
        &repo,
        Issue::Number(issue),
        true,
        settings.limits.gh,
        settings.int_max_digits,
        &with(&[f::RUN_UPDATE_FETCH]),
    )?;
    for key in [
        "body",
        "author",
        "author_is_bot",
        "editor",
        "last_edited_at",
        "viewer",
        "edits",
    ] {
        if !super::values::py_eq(field(&current, key), field(&before, key), false) {
            return Err(PyError::issue(
                with(&[f::RUN_UPDATE_CHANGED_RAISE]),
                "Issue 本文または作者・編集者・実行者が取得後に変わった。書かずに停止する",
            ));
        }
    }
    // :385-391
    let repo_bytes = super::gh::ascii_bytes(&repo, &with(&[f::RUN_UPDATE_EDIT]))?;
    let attempt = (|| {
        // body.encode("utf-8")(read_text が厳密な UTF-8 で読んだ本文なので失敗しない)。
        let raw = super::r4a::chars::to_utf8_strict(&body).map_err(|error| {
            Box::new((
                PyError::unicode(
                    with(&[f::RUN_UPDATE_EDIT, f::GH_RUN]),
                    super::errors::utf8_encode_error(&body, error.start, error.end),
                ),
                f::RUN_UPDATE_EDIT,
            ))
        })?;
        let edit_args = [
            b"issue".to_vec(),
            b"edit".to_vec(),
            issue.to_vec(),
            b"--body-file".to_vec(),
            b"-".to_vec(),
        ];
        super::gh::gh(
            &repo_bytes,
            super::gh::Target::Issue(&edit_args),
            Some(&raw),
            settings.limits.gh,
            &with(&[f::RUN_UPDATE_EDIT]),
        )
        .map_err(|error| Box::new((error, f::RUN_UPDATE_EDIT)))?;
        fetch(
            &repo,
            Issue::Number(issue),
            false,
            settings.limits.gh,
            settings.int_max_digits,
            &with(&[f::RUN_UPDATE_REFETCH]),
        )
        .map_err(|error| Box::new((error, f::RUN_UPDATE_REFETCH)))
    })();
    let result = match attempt {
        Ok(result) => result,
        Err(boxed) => {
            let (error, site) = *boxed;
            let Some(detail) = after_attempt(&error, false) else {
                return Err(error);
            };
            return Err(PyError::issue_from(
                super::errors::caught_at(error.chain, &site),
                with(&[f::RUN_UPDATE_WRITE_RAISE]),
                &format!(
                    "Issue 書込を試みた後に失敗した。変更済みの可能性がある。本文を確認し、自動で再実行しないでください{detail}"
                ),
            ));
        }
    };
    // :392-397(result は fetch の snapshot() が組んだ辞書。実行者は LOGIN に合った文字列)
    if *field(&result, "body") != PyJson::String(body.clone()) {
        return Err(PyError::issue(
            with(&[f::RUN_UPDATE_BODY_RAISE]),
            "書込後の Issue 本文が意図した本文と一致しない。再書込せず確認してください",
        ));
    }
    let login = |value: &PyJson| match value {
        PyJson::String(text) => Some(casefold_ascii(text)),
        _ => None,
    };
    let viewer = login(field(&before, "viewer"));
    if login(field(&result, "viewer")) != viewer
        || *field(&result, "editor") == PyJson::Null
        || login(field(&result, "editor")) != viewer
    {
        return Err(PyError::issue(
            with(&[f::RUN_UPDATE_EDITOR_RAISE]),
            "書込後の最終編集者が実行者と一致しない。変更済みの可能性がある。再書込せず確認してください",
        ));
    }
    Ok(without_body(&result))
}

/// `run`(:454-462)の `create` の分: `resolve_repo` → `output_available(args.out)` → `run_create`。
fn run_create_command(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let repo = super::origin::resolve_repo(
        namespace.get("dir"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_RESOLVE],
        settings.limits.ssh,
    )?;
    let out = super::files::output_available(
        namespace.get("out"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_OUTPUT_AVAILABLE],
    )?;
    let result = run_create(
        namespace,
        &repo,
        out,
        settings,
        &[f::MODULE, f::MAIN_RUN, f::RUN_CREATE],
    )?;
    Ok(without_body(&result))
}

/// `run_create(args, repo)`(:420-447)。`outer` は `run_create` を呼んだ段まで。
fn run_create(
    namespace: &Namespace,
    repo: &[u32],
    out: &[u8],
    settings: Settings,
    outer: &[Frame],
) -> Result<PyJson, PyError> {
    use super::values::{casefold_ascii, lower_for_ascii, strip};
    let with = |more: &[Frame]| [outer, more].concat();
    let body = super::files::read_text(namespace.get("body_file"), &with(&[f::RUN_CREATE_BODY]))?;
    // :422-423(`--title=--` の `[]` は `[].strip()` の AttributeError。捕まえない)
    let (title, title_raw) = match namespace.get("title") {
        Value::Text(raw) => (super::code_points(raw), raw.clone()),
        _ => {
            return Err(PyError::uncaught(Raised::single(
                with(&[f::RUN_CREATE_TITLE]),
                Exception::new("AttributeError", "'list' object has no attribute 'strip'"),
            )));
        }
    };
    if strip(&title).is_empty() {
        return Err(PyError::issue(
            with(&[f::RUN_CREATE_TITLE_RAISE]),
            "題名が空",
        ));
    }
    // :424-427
    let info = super::gh::permission(
        &repo.to_vec(),
        settings.limits.gh,
        &with(&[f::RUN_CREATE_PERMISSION]),
        super::pyjson::PERMISSION_DEPTH,
        settings.int_max_digits,
    )?;
    if !info.is_private && *namespace.get("approve_public") != Value::Flag(true) {
        return Err(PyError::issue(
            with(&[f::RUN_CREATE_PUBLIC_RAISE]),
            "公開 Issue の新規作成には対象と題名を示した承認が必要(--approve-public)",
        ));
    }
    public_security(&info, namespace, &with(&[f::RUN_CREATE_SECURITY]))?;
    // :428-446
    let repo_bytes = super::gh::ascii_bytes(repo, &with(&[f::RUN_CREATE_GH]))?;
    let attempt = (|| -> Result<PyJson, Box<(PyError, Frame)>> {
        let at = |site: Frame| move |error: PyError| Box::new((error, site));
        let raw_body = super::r4a::chars::to_utf8_strict(&body).map_err(|error| {
            Box::new((
                PyError::unicode(
                    with(&[f::RUN_CREATE_GH, f::GH_RUN]),
                    super::errors::utf8_encode_error(&body, error.start, error.end),
                ),
                f::RUN_CREATE_GH,
            ))
        })?;
        let create_args = [
            b"issue".to_vec(),
            b"create".to_vec(),
            b"--title".to_vec(),
            title_raw.clone(),
            b"--body-file".to_vec(),
            b"-".to_vec(),
        ];
        let raw = super::gh::gh(
            &repo_bytes,
            super::gh::Target::Issue(&create_args),
            Some(&raw_body),
            settings.limits.gh,
            &with(&[f::RUN_CREATE_GH]),
        )
        .map_err(at(f::RUN_CREATE_GH))?;
        // :430 urlsplit(raw.decode("utf-8").strip())
        let text = match std::str::from_utf8(&raw) {
            Ok(text) => super::values::from_str(text),
            Err(_) => {
                return Err(Box::new((
                    PyError::unicode(
                        with(&[f::RUN_CREATE_URL]),
                        // 届かない: すぐ上の from_utf8 が失敗したので、復号の誤りの位置がある。
                        super::errors::utf8_decode_error(&raw).expect("復号に失敗した"),
                    ),
                    f::RUN_CREATE_URL,
                )));
            }
        };
        let url = super::url::urlsplit(strip(&text)).map_err(|error| {
            Box::new((
                PyError::uncaught(Raised::single(
                    [&with(&[f::RUN_CREATE_URL])[..], &error.frames].concat(),
                    Exception::new("ValueError", error.message),
                )),
                f::RUN_CREATE_URL,
            ))
        })?;
        // :431-435(repo は REPO に合った「ホスト/所有者/名前」)
        let parts: Vec<&[u32]> = repo.split(|code| *code == u32::from(b'/')).collect();
        let (host, owner, name) = (parts[0], parts[1], parts[2]);
        let matched = super::url::issue_path(&url.path);
        let ok = url.scheme == super::values::from_str("https")
            && lower_for_ascii(&url.netloc) == lower_for_ascii(host)
            && url.query.is_empty()
            && url.fragment.is_empty()
            && matched.as_ref().is_some_and(|(o, n, _)| {
                lower_for_ascii(o) == lower_for_ascii(owner)
                    && lower_for_ascii(n) == lower_for_ascii(name)
            });
        let Some((_, _, digits)) = matched.filter(|_| ok) else {
            return Err(Box::new((
                PyError::issue(
                    with(&[f::RUN_CREATE_URL_RAISE]),
                    "作成した Issue の URL を確定できない",
                ),
                f::RUN_CREATE_URL_RAISE,
            )));
        };
        // :436 fetch(repo, int(match[3]), check_history=False)(int() の桁数の上限は ValueError)
        let digits: Vec<u8> = digits.iter().map(|&code| code as u8).collect();
        let limit = settings.int_max_digits;
        if limit > 0 && digits.len() as u64 > limit {
            return Err(Box::new((
                PyError::uncaught(Raised::single(
                    with(&[f::RUN_CREATE_FETCH]),
                    Exception::new(
                        "ValueError",
                        super::args::int_limit_message(limit, digits.len() as u64),
                    ),
                )),
                f::RUN_CREATE_FETCH,
            )));
        }
        let result = super::fetch::fetch(
            &repo.to_vec(),
            super::fetch::Issue::Number(&digits),
            false,
            settings.limits.gh,
            settings.int_max_digits,
            &with(&[f::RUN_CREATE_FETCH]),
        )
        .map_err(at(f::RUN_CREATE_FETCH))?;
        // :437-441(result は fetch の snapshot() が組んだ辞書)
        if *field(&result, "body") != PyJson::String(body.clone())
            || *field(&result, "title") != PyJson::String(title.clone())
        {
            return Err(Box::new((
                PyError::issue(
                    with(&[f::RUN_CREATE_MISMATCH_RAISE]),
                    "作成後の題名または本文が一致しない",
                ),
                f::RUN_CREATE_MISMATCH_RAISE,
            )));
        }
        let last_actor = match field(&result, "editor") {
            PyJson::Null => field(&result, "author"),
            editor => editor,
        };
        let login = |value: &PyJson| match value {
            PyJson::String(text) => Some(casefold_ascii(text)),
            _ => None,
        };
        if *field(&result, "author_is_bot") == PyJson::Bool(true)
            || login(last_actor) != login(field(&result, "viewer"))
        {
            return Err(Box::new((
                PyError::issue(
                    with(&[f::RUN_CREATE_ACTOR_RAISE]),
                    "作成後の作者または最終編集者が実行者と一致しない",
                ),
                f::RUN_CREATE_ACTOR_RAISE,
            )));
        }
        // :442 save_snapshot(args.out, result)
        save_snapshot(out, &result, &with(&[f::RUN_CREATE_SAVE]))
            .map_err(at(f::RUN_CREATE_SAVE))?;
        Ok(result)
    })();
    match attempt {
        Ok(result) => Ok(result),
        Err(boxed) => {
            let (error, site) = *boxed;
            let Some(detail) = after_attempt(&error, true) else {
                return Err(error);
            };
            Err(PyError::issue_from(
                super::errors::caught_at(error.chain, &site),
                with(&[f::RUN_CREATE_FAILED_RAISE]),
                &format!(
                    "Issue 作成を試みた後に失敗した。作成済みの可能性がある。対象を確認し、重複作成しないでください{detail}"
                ),
            ))
        }
    }
}

/// `save_snapshot(path, value)`(:363-364)。`outer` は `save_snapshot` を呼んだ段まで。
fn save_snapshot(path: &[u8], value: &PyJson, outer: &[Frame]) -> Result<(), PyError> {
    let site = [outer, &[f::SAVE_SNAPSHOT]].concat();
    let mut text = r4a_json::dumps(value, false);
    text.push(u32::from(b'\n'));
    let raw = super::r4a::chars::to_utf8_strict(&text).map_err(|error| {
        PyError::unicode(
            site.clone(),
            super::errors::utf8_encode_error(&text, error.start, error.end),
        )
    })?;
    super::files::save(path, &raw, &site)
}

/// `run_update`(:367-371)の `check-checkboxes` の分。
fn run_check_checkboxes(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let outer = [f::MODULE, f::MAIN_RUN, f::RUN_UPDATE_CALL];
    let with = |site: Frame| [&outer[..], &[site]].concat();
    let before = read_snapshot(
        namespace.get("snapshot"),
        namespace.get("expect_body_sha256"),
        &with(f::RUN_UPDATE_SNAPSHOT),
        settings.int_max_digits,
    )?;
    let body = super::files::read_text(namespace.get("body_file"), &with(f::RUN_UPDATE_BODY))?;
    let Some(PyJson::String(before_body)) = super::pyjson::get(&before, "body") else {
        // 届かない: read_snapshot が body を文字列と確かめた。
        unreachable!("read_snapshot が本文の型を確かめた")
    };
    let counts = check_checkboxes(before_body, &body, &with(f::RUN_UPDATE_CHECK))?;
    Ok(counts.to_json())
}
