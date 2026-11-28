//! 旧版 issue-body.py の `main`(:471-515)と `run`(:450-462)の写し。
//!
//! - 単位 1: 引数の解析(`parser.parse_args()`)。
//! - 単位 2: `check-checkboxes`(`run_update` の :367-371)と、`main` の `except`・「停止:」・成功の出力。
//! - 単位 3: `preflight`(`run` の :453-456。`resolve_repo` → `permission`)。
//! - 単位 4: `snapshot`(`run` の :454-462・`run_snapshot` :401-417・`check_execution` :259-274・保存)。
//! - `update`・`create` の本処理は単位 5 で写す。それまでは、解析に成功したら
//!   [`UNIMPLEMENTED`] の 1 行を標準エラーへ書いて終了 70 にする(検査用の入口だけの仮の動き。製品には登録しない)。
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

/// 本処理をまだ写していないコマンドの仮の動き(解析に成功した後)の文と終了値。
pub const UNIMPLEMENTED: &str = "R4J の入口: このコマンドの本処理は単位 5 で写す(未実装)\n";
pub const UNIMPLEMENTED_CODE: u8 = 70;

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
        _ => {
            if !py.write_object(Which::Stderr, UNIMPLEMENTED.as_bytes()) {
                py.err = None;
            }
            return Ok(UNIMPLEMENTED_CODE);
        }
    };
    if py.eval_breaker().is_err() {
        return Err(interrupt(vec![f::MODULE, f::MAIN_RUN]));
    }
    match outcome {
        Ok(result) => {
            // print(json.dumps(result, ensure_ascii=False))(:514)。結果の値は ASCII の数と鍵だけ。
            let text = dumps_text(&result);
            match print_to(py, Which::Stdout, text.as_bytes()) {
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
        Catch::Uncaught => return Err(error.chain),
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
    let site = with(&[f::RUN_SNAPSHOT_SAVE]);
    let mut text = r4a_json::dumps(&result, false);
    text.push(u32::from(b'\n'));
    let raw = super::r4a::chars::to_utf8_strict(&text).map_err(|error| {
        PyError::unicode(
            [&site[..], &[f::SAVE_SNAPSHOT]].concat(),
            super::errors::utf8_encode_error(&text, error.start, error.end),
        )
    })?;
    super::files::save(out, &raw, &[&site[..], &[f::SAVE_SNAPSHOT]].concat())?;
    // save(args.body_out, result["body"].encode("utf-8"))(本文は raw_sha の符号化を通った)。
    // result は snapshot() が組んだ辞書で、"body" は文字列(入力からは届かない)。
    let Some(PyJson::String(body)) = super::pyjson::get(&result, "body") else {
        unreachable!("snapshot() の値は本文を持つ")
    };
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
        _ => unreachable!("snapshot() が確かめた"),
    };
    let viewer = login(field("viewer"));
    let PyJson::Array(edits) = field("edits") else {
        unreachable!("snapshot() の値")
    };
    let foreign = edits.iter().any(|edit| {
        let editor = login(super::pyjson::get(edit, "editor").expect("編集者"));
        editor != viewer
            && since.is_none_or(|since| {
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
        unreachable!("read_snapshot が本文の型を確かめた")
    };
    let counts = check_checkboxes(before_body, &body, &with(f::RUN_UPDATE_CHECK))?;
    Ok(counts.to_json())
}
