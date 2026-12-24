//! 旧版の控えの値の確かめ: `actor_login`(:200-208)・`edit_time`(:211-217)・`snapshot()`(:220-256)・
//! `read_snapshot`(:285-303)。確かめの順と文は旧版のまま。
use super::args::Value;
use super::errors::{PyError, utf8_encode_error};
use super::pyjson::{self, get};
use super::r4a::json::PyJson;
use super::traceback::{Exception, Frame, Raised, frames as f};
use super::values::{
    EditTime, PyStr, casefold_ascii, edit_time, from_str, is_login, is_repo, is_sha, splitlines,
    to_string,
};
use sha2::{Digest, Sha256};

const LOGIN_ERROR: &str =
    "Issue の作者・編集者または実行者を取得できない。実行せず人に確認してください";
const EDIT_TIME_ERROR: &str = "Issue の編集日時を確認できない。実行せず人に確認してください";

fn with(outer: &[Frame], more: &[Frame]) -> Vec<Frame> {
    [outer, more].concat()
}

/// `actor_login(actor, cli_author=…)`。`login` は `actor.get("login")`、`is_bot` は `actor.get("is_bot")`。
/// `outer` は `actor_login` を呼んだ段まで。
pub fn actor_login(
    login: Option<&PyJson>,
    is_bot: Option<&PyJson>,
    cli_author: bool,
    outer: &[Frame],
) -> Result<(), PyError> {
    let app = from_str("app/");
    let checked = match login {
        Some(PyJson::String(text))
            if cli_author && text.starts_with(&app) && is_bot == Some(&PyJson::Bool(true)) =>
        {
            Some(&text[4..])
        }
        Some(PyJson::String(text)) => Some(text.as_slice()),
        _ => None,
    };
    if checked.is_some_and(is_login) {
        Ok(())
    } else {
        Err(PyError::issue(
            with(outer, &[f::ACTOR_LOGIN_RAISE]),
            LOGIN_ERROR,
        ))
    }
}

/// `edit_time(value)`。`outer` は `edit_time` を呼んだ段まで。
pub fn checked_edit_time(value: &PyJson, outer: &[Frame]) -> Result<EditTime, PyError> {
    edit_time(value)
        .ok_or_else(|| PyError::issue(with(outer, &[f::EDIT_TIME_RAISE]), EDIT_TIME_ERROR))
}

/// `raw_sha(body)`。`outer` は `raw_sha` を呼んだ段まで。
pub fn raw_sha(body: &[u32], outer: &[Frame]) -> Result<String, PyError> {
    match super::r4a::chars::to_utf8_strict(body) {
        Ok(bytes) => Ok(Sha256::digest(&bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()),
        Err(error) => Err(PyError::unicode(
            with(outer, &[f::RAW_SHA]),
            utf8_encode_error(body, error.start, error.end),
        )),
    }
}

/// `body_digest(body)`(旧 `task-digest.py` の `digest`。`DigestError` なら None)。本文は正しい UTF-8
/// (呼出元が先に `raw_sha` を通す)。
pub fn body_digest(body: &[u32]) -> Option<String> {
    use crate::commands::task_digest::normalize;
    let text = to_string(body)?;
    normalize::body(&text)
        .ok()
        .map(|normalized| normalize::digest(&normalized))
}

/// `snapshot()` に渡す値。
pub struct Fields<'a> {
    pub repo: &'a PyJson,
    pub issue: &'a PyJson,
    pub title: &'a PyJson,
    pub body: &'a [u32],
    pub author: &'a PyJson,
    pub author_is_bot: &'a PyJson,
    pub editor: &'a PyJson,
    pub last_edited_at: &'a PyJson,
    pub viewer: &'a PyJson,
    pub edits: &'a PyJson,
}

fn text(value: &str) -> PyJson {
    PyJson::String(from_str(value))
}

/// `snapshot(…, check_history=…)`。成功すれば旧版と同じ鍵の順の辞書。`outer` は `snapshot` を呼んだ段まで。
pub fn snapshot(
    fields: &Fields<'_>,
    check_history: bool,
    outer: &[Frame],
) -> Result<PyJson, PyError> {
    let issue = |site: Frame, message: &str| PyError::issue(with(outer, &[site]), message);
    if !matches!(fields.author_is_bot, PyJson::Bool(_)) {
        return Err(issue(f::SNAPSHOT_BOT, "Issue の作者の種類を確認できない"));
    }
    actor_login(
        Some(fields.author),
        Some(fields.author_is_bot),
        true,
        &with(outer, &[f::SNAPSHOT_AUTHOR]),
    )?;
    actor_login(
        Some(fields.viewer),
        None,
        false,
        &with(outer, &[f::SNAPSHOT_VIEWER]),
    )?;
    if *fields.editor != PyJson::Null {
        actor_login(
            Some(fields.editor),
            None,
            false,
            &with(outer, &[f::SNAPSHOT_EDITOR]),
        )?;
    }
    if (*fields.editor == PyJson::Null) != (*fields.last_edited_at == PyJson::Null) {
        return Err(issue(
            f::SNAPSHOT_EDITOR_PAIR,
            "Issue の最終編集者と編集日時を確認できない。実行せず人に確認してください",
        ));
    }
    let PyJson::Array(edits) = fields.edits else {
        return Err(issue(
            f::SNAPSHOT_EDITS_LIST,
            "Issue の編集履歴を確認できない",
        ));
    };
    let mut keyed: Vec<(EditTime, &PyStr, &PyJson)> = Vec::with_capacity(edits.len());
    for edit in edits {
        let shaped = match edit {
            PyJson::Object(entries) => {
                entries.len() == 2
                    && get(edit, "editor").is_some()
                    && get(edit, "edited_at").is_some()
                    && entries
                        .iter()
                        .all(|(key, _)| *key == from_str("editor") || *key == from_str("edited_at"))
            }
            _ => false,
        };
        if !shaped {
            return Err(issue(
                f::SNAPSHOT_EDIT_SHAPE,
                "Issue の編集履歴を確認できない",
            ));
        }
        // 届かない: 直前の shaped の確かめで、鍵が editor と edited_at のちょうど 2 つの辞書だと分かっている。
        let editor = get(edit, "editor").expect("鍵を確かめた");
        actor_login(
            Some(editor),
            None,
            false,
            &with(outer, &[f::SNAPSHOT_EDIT_EDITOR]),
        )?;
        let time = checked_edit_time(
            // 届かない: 直前の shaped の確かめで、edited_at の鍵があると分かっている。
            get(edit, "edited_at").expect("鍵を確かめた"),
            &with(outer, &[f::SNAPSHOT_EDIT_TIME]),
        )?;
        let PyJson::String(name) = editor else {
            // 届かない: 直前の actor_login が、editor が LOGIN に合った文字列だと確かめた(違えば ? で返した)。
            unreachable!("actor_login が文字列を確かめた")
        };
        keyed.push((time, name, edit));
    }
    if *fields.last_edited_at == PyJson::Null {
        if !edits.is_empty() {
            return Err(issue(
                f::SNAPSHOT_UNEDITED,
                "未編集の Issue に編集履歴がある",
            ));
        }
    } else {
        let latest = checked_edit_time(fields.last_edited_at, &with(outer, &[f::SNAPSHOT_LATEST]))?;
        let PyJson::String(editor) = fields.editor else {
            // 届かない: 上の editor と last_edited_at の組の確かめで、日時があれば編集者も null でない(actor_login で文字列)。
            unreachable!("最終編集日時があれば最終編集者もある")
        };
        let editor = casefold_ascii(editor);
        if check_history
            && (keyed.is_empty()
                || keyed.iter().any(|(time, _, _)| *time > latest)
                || !keyed
                    .iter()
                    .any(|(time, name, _)| *time == latest && casefold_ascii(name) == editor))
        {
            return Err(issue(
                f::SNAPSHOT_HISTORY,
                "Issue の最終編集と編集履歴が一致しない",
            ));
        }
    }
    // sorted(edits, key=(時刻, 編集者)) は安定な並べ替え。
    let mut sorted = keyed.clone();
    sorted.sort_by(|a, b| (a.0, a.1).cmp(&(b.0, b.1)));
    let body_sha256 = raw_sha(fields.body, &with(outer, &[f::SNAPSHOT_SHA]))?;
    let task_digest = body_digest(fields.body).map_or(PyJson::Null, |digest| text(&digest));
    let line_count = splitlines(fields.body, false).len();
    Ok(PyJson::Object(vec![
        (from_str("version"), PyJson::int(1)),
        (from_str("repo"), fields.repo.clone()),
        (from_str("issue"), fields.issue.clone()),
        (from_str("title"), fields.title.clone()),
        (from_str("body"), PyJson::String(fields.body.to_vec())),
        (from_str("history_checked"), PyJson::Bool(check_history)),
        (from_str("body_sha256"), text(&body_sha256)),
        (from_str("task_digest"), task_digest),
        (from_str("line_count"), PyJson::int(line_count)),
        (from_str("author"), fields.author.clone()),
        (from_str("author_is_bot"), fields.author_is_bot.clone()),
        (from_str("editor"), fields.editor.clone()),
        (from_str("last_edited_at"), fields.last_edited_at.clone()),
        (from_str("viewer"), fields.viewer.clone()),
        (
            from_str("edits"),
            PyJson::Array(
                sorted
                    .into_iter()
                    .map(|(_, _, edit)| edit.clone())
                    .collect(),
            ),
        ),
    ]))
}

/// 控えの 15 の鍵(`snapshot()` が作る順)。
pub const SNAPSHOT_KEYS: [&str; 15] = [
    "version",
    "repo",
    "issue",
    "title",
    "body",
    "history_checked",
    "body_sha256",
    "task_digest",
    "line_count",
    "author",
    "author_is_bot",
    "editor",
    "last_edited_at",
    "viewer",
    "edits",
];

fn is_int(value: Option<&PyJson>) -> bool {
    matches!(value, Some(PyJson::Int { .. }))
}

fn int_is(value: &PyJson, expected: &[u8]) -> bool {
    matches!(value, PyJson::Int { negative: false, digits } if digits == expected)
}

/// `read_snapshot(path, expected_sha)`。`outer` は `read_snapshot` を呼んだ段まで(`<module>` から)。
pub fn read_snapshot(
    path: &Value,
    expected: &Value,
    outer: &[Frame],
    int_max_digits: u64,
) -> Result<PyJson, PyError> {
    let issue = |site: Frame, message: &str| PyError::issue(with(outer, &[site]), message);
    let call = with(outer, &[f::READ_SNAPSHOT_JSON]);
    let text = super::files::read_text(path, &call)?;
    // 届かない: read_text は厳密な UTF-8 で読んだ字を返すので、surrogate を含まない。
    let raw = super::r4a::chars::to_utf8_strict(&text).expect("UTF-8 で読んだ本文");
    let value = pyjson::json_object(&raw, &call, pyjson::SNAPSHOT_DEPTH, int_max_digits)?;
    // 旧版 :287-291 の or の並び(先に真になった所で止まる。最後の SHA.fullmatch だけが例外を投げうる)。
    let format = !is_int(get(&value, "version"))
        // 届かない: 直前の条件(短絡の or)で version の鍵が int だと確かめてから読む。
        || !int_is(get(&value, "version").expect("確かめた"), b"1")
        || !matches!(get(&value, "repo"), Some(PyJson::String(_)))
        || !matches!(get(&value, "repo"), Some(PyJson::String(repo)) if is_repo(repo))
        || !is_int(get(&value, "issue"))
        || matches!(get(&value, "issue"), Some(PyJson::Int { negative, digits }) if *negative || digits == b"0")
        || !matches!(get(&value, "title"), Some(PyJson::String(_)))
        || !matches!(get(&value, "body"), Some(PyJson::String(_)))
        || match expected {
            Value::Text(raw) => !is_sha(&super::code_points(raw)),
            _ => {
                return Err(PyError::uncaught(Raised::single(
                    with(outer, &[f::READ_SNAPSHOT_SHA]),
                    Exception::new("TypeError", "expected string or bytes-like object"),
                )));
            }
        };
    if format {
        return Err(issue(
            f::READ_SNAPSHOT_FORMAT,
            "本文の控えまたは期待する SHA-256 の形式が不正",
        ));
    }
    if get(&value, "history_checked") != Some(&PyJson::Bool(true)) {
        return Err(issue(
            f::READ_SNAPSHOT_HISTORY,
            "編集履歴を確認した控えが必要。snapshot で再取得してください",
        ));
    }
    let required = [
        "author",
        "author_is_bot",
        "editor",
        "last_edited_at",
        "viewer",
        "edits",
    ];
    if required.iter().any(|key| get(&value, key).is_none()) {
        return Err(issue(
            f::READ_SNAPSHOT_KEYS,
            "本文の控えに作者・編集者・実行者・編集履歴がない。再取得してください",
        ));
    }
    // 届かない: 上で、控えの鍵の集合が SNAPSHOT_KEYS を含むと確かめた。
    let field = |key: &str| get(&value, key).expect("鍵を確かめた");
    let PyJson::String(body) = field("body") else {
        // 届かない: 上の確かめ(:290)で body が文字列だと分かっている。
        unreachable!("本文の型を確かめた")
    };
    let fields = Fields {
        repo: field("repo"),
        issue: field("issue"),
        title: field("title"),
        body,
        author: field("author"),
        author_is_bot: field("author_is_bot"),
        editor: field("editor"),
        last_edited_at: field("last_edited_at"),
        viewer: field("viewer"),
        edits: field("edits"),
    };
    let fresh = snapshot(&fields, true, &with(outer, &[f::READ_SNAPSHOT_FRESH]))?;
    // `value != fresh`(:300)の置き換え。fresh の鍵は 15 で、repo・issue・title・body・author・author_is_bot・
    // editor・last_edited_at・viewer は value と同じオブジェクト、version は int の 1、history_checked は True を
    // 先に確かめたので、ほかの鍵は等しい。違いうるのは、鍵の集合・body_sha256・task_digest・line_count・edits
    // (fresh は (時刻, 編集者) で安定に並べ替えた同じ要素の列なので、value の列が既にその順のときだけ等しい)。
    // line_count は、dict の比べ方で等しくても型が int でなければ次の条件で同じ文になるので、int で等しいかを見る。
    let PyJson::Object(entries) = &value else {
        // 届かない: json_object は辞書でなければ誤りを返す。
        unreachable!("json_object が辞書を確かめた")
    };
    let same_keys = entries.len() == SNAPSHOT_KEYS.len()
        && SNAPSHOT_KEYS.iter().all(|key| get(&value, key).is_some());
    let mismatch = !same_keys
        || get(&value, "body_sha256") != get(&fresh, "body_sha256")
        || get(&value, "task_digest") != get(&fresh, "task_digest")
        || !matches!(
            (get(&value, "line_count"), get(&fresh, "line_count")),
            (Some(PyJson::Int { negative: false, digits }), Some(PyJson::Int { digits: want, .. }))
                if digits == want
        )
        // 届かない: fresh は snapshot() が 15 の鍵で組んだ辞書。
        || !super::values::py_eq(field("edits"), get(&fresh, "edits").expect("作った"), true);
    let expected_sha = match expected {
        Value::Text(raw) => PyJson::String(super::code_points(raw)),
        // 届かない: 期待する SHA が [] のときは、上の SHA の形の確かめで TypeError を返した。
        _ => unreachable!("[] は上で TypeError にした"),
    };
    if mismatch || get(&value, "body_sha256") != Some(&expected_sha) {
        return Err(issue(
            f::READ_SNAPSHOT_MISMATCH,
            "本文の控えが取得時の値と一致しない",
        ));
    }
    Ok(value)
}
