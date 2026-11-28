//! 旧版の `fetch`(:147-197)の写し。確かめの順と文は旧版のまま。
//!
//! - 3 つの gh の応答(`issue view`・`api user`・`api graphql`)を `json_object` で読む(入れ子の上限は
//!   [`FETCH_DEPTH`](super::pyjson::FETCH_DEPTH))。
//! - `try`(:167-195)の中の `KeyError`・`TypeError`(辞書の鍵が無い・辞書でない値の添字)だけを
//!   「Issue の編集者と編集履歴を取得できない。…」の `IssueError` にする(:194-195)。`try` の中で出る
//!   `IssueError`(`actor_login` の文など)は、捕まえずにそのまま出す。
//! - ページ送りのカーソルは、gh の引数の符号化(surrogateescape)で `UnicodeEncodeError`(`main` が捕まえる)か、
//!   NUL の `ValueError`(捕まえない)になりうる。どちらも gh の `try`(:106-118)と fetch の `try` の外。
use super::errors::PyError;
use super::gh::{Target, gh};
use super::pyjson::{self, get};
use super::r4a::json::PyJson;
use super::snapshot::{Fields, actor_login, snapshot};
use super::traceback::{Exception, Frame, Raised, frames as f};
use super::values::{PyStr, from_str, py_eq};
use std::time::Duration;

/// 旧版の `ISSUE_QUERY`(:30-40)。
pub const ISSUE_QUERY: &str = "query($owner: String!, $name: String!, $number: Int!, $cursor: String) {\n  repository(owner: $owner, name: $name) {\n    issue(number: $number) {\n      number title body author { login } editor { login } lastEditedAt\n      userContentEdits(first: 100, after: $cursor) {\n        nodes { editor { login } editedAt }\n        pageInfo { hasNextPage endCursor }\n      }\n    }\n  }\n}";
/// 旧版の `POST_WRITE_QUERY`(:41-47)。
pub const POST_WRITE_QUERY: &str = "query($owner: String!, $name: String!, $number: Int!) {\n  repository(owner: $owner, name: $name) {\n    issue(number: $number) {\n      number title body author { login } editor { login } lastEditedAt\n    }\n  }\n}";

const TRY_MESSAGE: &str = "Issue の編集者と編集履歴を取得できない。実行せず人に確認してください";

/// `value[key]`(`value` は JSON から作った値)。辞書に鍵が無ければ `KeyError`、辞書でなければ `TypeError`。
fn subscript<'a>(value: &'a PyJson, key: &str) -> Result<&'a PyJson, Exception> {
    let type_error = |text: &str| Exception::new("TypeError", text);
    match value {
        PyJson::Object(_) => get(value, key).ok_or_else(|| {
            let shown: String = super::r4a::json::py_repr(&PyJson::String(from_str(key)))
                .into_iter()
                .filter_map(char::from_u32)
                .collect();
            Exception::new("KeyError", shown)
        }),
        PyJson::Array(_) => Err(type_error(
            "list indices must be integers or slices, not str",
        )),
        PyJson::String(_) => Err(type_error("string indices must be integers")),
        PyJson::Null => Err(type_error("'NoneType' object is not subscriptable")),
        PyJson::Bool(_) => Err(type_error("'bool' object is not subscriptable")),
        PyJson::Int { .. } => Err(type_error("'int' object is not subscriptable")),
        PyJson::Float(_) => Err(type_error("'float' object is not subscriptable")),
    }
}

/// Python の真偽(`response.get("errors")` の値)。
fn truthy(value: &PyJson) -> bool {
    match value {
        PyJson::Null => false,
        PyJson::Bool(flag) => *flag,
        PyJson::Int { digits, .. } => digits.iter().any(|digit| *digit != b'0'),
        PyJson::Float(number) => *number != 0.0,
        PyJson::String(text) => !text.is_empty(),
        PyJson::Array(items) => !items.is_empty(),
        PyJson::Object(entries) => !entries.is_empty(),
    }
}

/// `actor_login(actor, cli_author=…)` の戻り値(`actor.get("login")`。`actor` が辞書でなければ確かめで止まる)。
fn login_of(actor: Option<&PyJson>, cli_author: bool, outer: &[Frame]) -> Result<PyStr, PyError> {
    let (login, is_bot) = match actor {
        Some(actor @ PyJson::Object(_)) => (get(actor, "login"), get(actor, "is_bot")),
        _ => (None, None),
    };
    actor_login(login, is_bot, cli_author, outer)?;
    match login {
        Some(PyJson::String(login)) => Ok(login.clone()),
        // actor_login が文字列を確かめたので届かない。届いたら同じ文の誤りにする(パニックしない)。
        _ => Err(PyError::issue(
            [outer, &[f::ACTOR_LOGIN_RAISE]].concat(),
            "Issue の作者・編集者または実行者を取得できない。実行せず人に確認してください",
        )),
    }
}

/// `args.issue` の値。argparse の `type=positive` を通った整数か、`--issue=--` の `[]`(型の変換をしない)。
#[derive(Clone, Copy, Debug)]
pub enum Issue<'a> {
    /// 10 進の字(`positive` の `[1-9][0-9]*`)。
    Number(&'a [u8]),
    /// `[]`。`str([])` は `"[]"`、どの JSON の値とも等しくない。
    EmptyList,
}

impl Issue<'_> {
    /// `str(issue)`。
    fn text(&self) -> &[u8] {
        match self {
            Issue::Number(digits) => digits,
            Issue::EmptyList => b"[]",
        }
    }
}

/// `try` の中の段: `KeyError`・`TypeError` なら :195 の `IssueError` にする。
enum Step {
    Py(PyError),
    Lookup(Frame, Exception),
}

impl From<PyError> for Step {
    fn from(error: PyError) -> Self {
        Self::Py(error)
    }
}

/// 旧版の `fetch(repo, issue, check_history=…)`。`repo` は REPO に合った値、`issue` は 10 進の字。
/// `outer` は `fetch` を呼んだ段まで(`<module>` から)。成功すれば `snapshot()` の辞書。
pub fn fetch(
    repo: &PyStr,
    issue: Issue<'_>,
    check_history: bool,
    limit: Duration,
    int_max_digits: u64,
    outer: &[Frame],
) -> Result<PyJson, PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let depth = pyjson::FETCH_DEPTH;
    // repo は resolve_repo が REPO(ASCII の字だけ)に合わせた値なので、そのまま ASCII のバイトにできる。
    let repo_bytes: Vec<u8> = repo.iter().map(|&code| code as u8).collect();
    // `[]` の Issue は、控えに入る前に番号の確かめ(:149)で止まる。この値は比べるだけに使う。
    let issue_json = match issue {
        Issue::Number(digits) => PyJson::Int {
            negative: false,
            digits: digits.to_vec(),
        },
        Issue::EmptyList => PyJson::Array(Vec::new()),
    };
    // :148-151
    let site = with(&[f::FETCH_VIEW]);
    let view_args = [
        b"issue".to_vec(),
        b"view".to_vec(),
        issue.text().to_vec(),
        b"--json".to_vec(),
        b"number,title,body,author".to_vec(),
    ];
    let raw = gh(&repo_bytes, Target::Issue(&view_args), None, limit, &site)?;
    let result = pyjson::json_object(&raw, &site, depth, int_max_digits)?;
    // `result["number"] != issue`: `[]` とは必ず違う(py_eq は整数と配列を等しくしない)。
    let number_ok = matches!(get(&result, "number"), Some(number @ PyJson::Int { .. }) if py_eq(number, &issue_json, false));
    let title = get(&result, "title");
    let body = get(&result, "body");
    let (Some(title @ PyJson::String(_)), Some(PyJson::String(body))) = (title, body) else {
        return Err(PyError::issue(
            with(&[f::FETCH_NUMBER_RAISE]),
            "Issue の番号・題名・本文を確認できない",
        ));
    };
    if !number_ok {
        return Err(PyError::issue(
            with(&[f::FETCH_NUMBER_RAISE]),
            "Issue の番号・題名・本文を確認できない",
        ));
    }
    // :152-155
    let author_json = get(&result, "author");
    let author = login_of(author_json, true, &with(&[f::FETCH_AUTHOR]))?;
    let author_is_bot = match author_json.and_then(|actor| get(actor, "is_bot")) {
        None => PyJson::Bool(false),
        Some(value) => value.clone(),
    };
    if !matches!(author_is_bot, PyJson::Bool(_)) {
        return Err(PyError::issue(
            with(&[f::FETCH_BOT_RAISE]),
            "Issue の作者の種類を確認できない",
        ));
    }
    // :156
    let site = with(&[f::FETCH_USER]);
    let user_args = [from_str("api"), from_str("user")];
    let raw = gh(&repo_bytes, Target::Api(&user_args), None, limit, &site)?;
    let user = pyjson::json_object(&raw, &site, depth, int_max_digits)?;
    let viewer = login_of(Some(&user), false, &site)?;
    // :157-195
    let parts: Vec<&[u32]> = repo.split(|code| *code == u32::from(b'/')).collect();
    let (owner, name) = (parts[1], parts[2]);
    let mut edits: Vec<PyJson> = Vec::new();
    let mut cursors: Vec<PyStr> = Vec::new();
    let mut cursor: Option<PyStr> = None;
    let mut first_edit: Option<(Option<PyStr>, PyJson)> = None;
    let query = if check_history {
        ISSUE_QUERY
    } else {
        POST_WRITE_QUERY
    };
    let joined = |head: &str, tail: &[u32]| {
        let mut text = from_str(head);
        text.extend_from_slice(tail);
        text
    };
    let (editor, last_edited_at) = loop {
        let mut args = vec![
            from_str("api"),
            from_str("graphql"),
            from_str("-f"),
            joined("query=", &from_str(query)),
            from_str("-f"),
            joined("owner=", owner),
            from_str("-f"),
            joined("name=", name),
            from_str("-F"),
            joined(
                "number=",
                &issue
                    .text()
                    .iter()
                    .map(|&byte| u32::from(byte))
                    .collect::<Vec<u32>>(),
            ),
        ];
        if let Some(cursor) = &cursor {
            args.push(from_str("-f"));
            args.push(joined("cursor=", cursor));
        }
        let site = with(&[f::FETCH_GRAPHQL]);
        let raw = gh(&repo_bytes, Target::Api(&args), None, limit, &site)?;
        let response = pyjson::json_object(&raw, &site, depth, int_max_digits)?;
        let step = page(
            &response,
            &result,
            &author,
            check_history,
            &mut first_edit,
            &mut edits,
            &mut cursors,
            outer,
        );
        match step {
            Ok(Page::Done(editor, last)) => break (editor, last),
            Ok(Page::Next(next)) => cursor = Some(next),
            Err(Step::Py(error)) => return Err(error),
            Err(Step::Lookup(frame, exception)) => {
                return Err(PyError::issue_from(
                    Raised::single(vec![frame], exception),
                    with(&[f::FETCH_TRY_RAISE]),
                    TRY_MESSAGE,
                ));
            }
        }
    };
    // :196-197
    let fields = Fields {
        repo: &PyJson::String(repo.clone()),
        issue: &issue_json,
        title,
        body,
        author: &PyJson::String(author),
        author_is_bot: &author_is_bot,
        editor: &editor.map_or(PyJson::Null, PyJson::String),
        last_edited_at: &last_edited_at,
        viewer: &PyJson::String(viewer),
        edits: &PyJson::Array(edits),
    };
    snapshot(&fields, check_history, &with(&[f::FETCH_SNAPSHOT]))
}

/// 1 ページの結果。
enum Page {
    /// ループを抜けた(最終編集者と最終編集日時)。
    Done(Option<PyStr>, PyJson),
    /// 次のページのカーソル。
    Next(PyStr),
}

/// `value[key]` の `KeyError`・`TypeError` を、その段の `Step::Lookup` にする。
fn look<'a>(value: &'a PyJson, key: &str, frame: Frame) -> Result<&'a PyJson, Step> {
    subscript(value, key).map_err(|exception| Step::Lookup(frame, exception))
}

/// `try`(:167-195)の中の 1 回。
#[allow(clippy::too_many_arguments)]
fn page(
    response: &PyJson,
    result: &PyJson,
    author: &[u32],
    check_history: bool,
    first_edit: &mut Option<(Option<PyStr>, PyJson)>,
    edits: &mut Vec<PyJson>,
    cursors: &mut Vec<PyStr>,
    outer: &[Frame],
) -> Result<Page, Step> {
    let with = |more: &[Frame]| [outer, more].concat();
    // :168
    let data = look(response, "data", f::FETCH_EDITED)?;
    let repository = look(data, "repository", f::FETCH_EDITED)?;
    let edited = look(repository, "issue", f::FETCH_EDITED)?;
    // :169-173
    let mismatch = || {
        Step::Py(PyError::issue(
            with(&[f::FETCH_MISMATCH_RAISE]),
            "Issue 本文と編集者の取得結果が一致しない。再取得して確認してください",
        ))
    };
    if get(response, "errors").is_some_and(truthy) || !matches!(edited, PyJson::Object(_)) {
        return Err(mismatch());
    }
    if !matches!(get(edited, "number"), Some(PyJson::Int { .. })) {
        return Err(mismatch());
    }
    for key in ["number", "title", "body"] {
        let theirs = get(edited, key).unwrap_or(&PyJson::Null);
        // `result[key]`: 3 つの鍵は fetch が :149-151 で確かめたので、旧版でも KeyError にならない。届いたら、
        // 旧版の try の中の KeyError と同じく :195 の誤りにする(パニックしない。段は確かめの行で代える)。
        let ours = look(result, key, f::FETCH_MISMATCH_RAISE)?;
        if !py_eq(theirs, ours, false) {
            return Err(mismatch());
        }
    }
    let app = from_str("app/");
    let author = author.strip_prefix(&app[..]).unwrap_or(author);
    if login_of(
        get(edited, "author"),
        false,
        &with(&[f::FETCH_MISMATCH_AUTHOR]),
    )? != author
    {
        return Err(mismatch());
    }
    // :174-179
    let last_edited_at = look(edited, "lastEditedAt", f::FETCH_LAST)?.clone();
    let editor = match look(edited, "editor", f::FETCH_EDITOR)? {
        PyJson::Null => None,
        actor => Some(login_of(Some(actor), false, &with(&[f::FETCH_EDITOR]))?),
    };
    match first_edit {
        None => *first_edit = Some((editor.clone(), last_edited_at.clone())),
        // タプルの比べ方(同じ物かを先に見る。JSON の定数は共有の物)。
        Some((first_editor, first_last)) => {
            if *first_editor != editor || !py_eq(first_last, &last_edited_at, true) {
                return Err(Step::Py(PyError::issue(
                    with(&[f::FETCH_CHANGED_RAISE]),
                    "編集履歴の取得中に最終編集者か日時が変わった。再取得してください",
                )));
            }
        }
    }
    // :180-181
    if !check_history {
        return Ok(Page::Done(editor, last_edited_at));
    }
    // :182-185
    let history = look(edited, "userContentEdits", f::FETCH_HISTORY)?;
    let nodes = look(history, "nodes", f::FETCH_NODES)?;
    let page_info = look(history, "pageInfo", f::FETCH_NODES)?;
    let history_error = || {
        Step::Py(PyError::issue(
            with(&[f::FETCH_HISTORY_RAISE]),
            "Issue の編集履歴を確認できない",
        ))
    };
    let PyJson::Array(nodes) = nodes else {
        return Err(history_error());
    };
    let has_next = look(page_info, "hasNextPage", f::FETCH_PAGE)?;
    let PyJson::Bool(has_next) = *has_next else {
        return Err(history_error());
    };
    // :186-187(editor を先に確かめてから editedAt を読む)
    for node in nodes {
        let actor = look(node, "editor", f::FETCH_NODE)?;
        let login = login_of(Some(actor), false, &with(&[f::FETCH_NODE]))?;
        let edited_at = look(node, "editedAt", f::FETCH_NODE)?.clone();
        edits.push(PyJson::Object(vec![
            (from_str("editor"), PyJson::String(login)),
            (from_str("edited_at"), edited_at),
        ]));
    }
    // :188-193
    if !has_next {
        return Ok(Page::Done(editor, last_edited_at));
    }
    let cursor = look(page_info, "endCursor", f::FETCH_CURSOR)?;
    match cursor {
        PyJson::String(cursor)
            if !cursor.is_empty() && !cursors.contains(cursor) && !nodes.is_empty() =>
        {
            cursors.push(cursor.clone());
            Ok(Page::Next(cursor.clone()))
        }
        _ => Err(Step::Py(PyError::issue(
            with(&[f::FETCH_CURSOR_RAISE]),
            "Issue の編集履歴を最後まで取得できない",
        ))),
    }
}
