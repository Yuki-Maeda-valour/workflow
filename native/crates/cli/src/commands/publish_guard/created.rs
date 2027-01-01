//! 旧版の `created_pr_checked`(publish-guard.py:300-331)。本文を読み、`gh pr create` で PR を作り、`gh api` で照らす。
//!
//! - `gh` は 2 回だけ起動する(作成と照合)。再試行せず、違う PR を閉じない(:329)。
//! - 照合の JSON は R4A の `json.rs`(Python の `json.loads` の写し)で読む。入れ子の上限は、旧版の :312 の深さで通る
//!   992 段(本家 3.10.11 の実測)。値の等価は Python の `==` と同じ(`True == 1`・`17.0 == 17`・符号位置の列)。
use super::args::{Namespace, Value};
use super::body;
use super::child::{self, Stop};
use super::display;
use super::legacy::Context;
use super::publish::{get, os_bytes};
use super::pyio::Py;
use super::pyjson::chars::PyStr;
use super::pyjson::json::{self as pyjson, JsonFailure, JsonPolicy, PyJson};
use super::text;
use super::traceback::{CallSite, Exception, JsonCall, Raised, Site};
use super::url::{self, PrUrl};

const CREATE_FAILED: &str = "PR を作成できない";

/// :312 の `json.loads` で通る入れ子の段の数(本家 3.10.11 の実測。993 段で `RecursionError`)。
const JSON_DEPTH: usize = 992;

/// `created_pr_checked` の引数(`publish` が形を確かめた後の値)。
struct Request<'a> {
    directory: &'a [u8],
    gh: &'a Value,
    repo: &'a [u32],
    branch: &'a [u32],
    base: &'a [u32],
    sha: &'a [u32],
    body: &'a [u32],
    title: &'a [u32],
}

/// PR の経路の終わり(:363-365): PR を作って照らし、URL を標準出力へ出す。戻り値は終了値。
pub fn publish_created(
    py: &mut Py,
    context: &Context,
    directory: &[u8],
    namespace: &Namespace,
) -> Result<u8, Stop> {
    let text = |value: &'_ Option<Value>| match value {
        Some(Value::Str(text)) => text.clone(),
        _ => unreachable!("送る前の確かめ(:269・:282-286)を通った値は空でない文字列"),
    };
    let request = Request {
        directory,
        gh: namespace.gh.as_ref().expect("--gh の既定は gh"),
        repo: &text(&namespace.repo),
        branch: &text(&namespace.branch),
        base: &text(&namespace.base),
        sha: &text(&namespace.sha),
        body: &text(&namespace.body_file),
        title: &text(&namespace.title),
    };
    let url = created_pr_checked(context, &request)?;
    py.print(&os_bytes(&url)).map_err(|error| {
        Stop::Raised(Raised::single(Site::UrlPrint, display::io_exception(error)))
    })?;
    Ok(0)
}

/// `作成済み PR {url}<文の残り>`。
fn created(url: &[u32], rest: &str) -> Stop {
    let mut message = text::lit("作成済み PR ");
    message.extend_from_slice(url);
    message.extend(text::lit(rest));
    Stop::FailedText(message)
}

/// 照合の JSON を読めなかった理由。
#[derive(Debug, PartialEq, Eq)]
enum LoadError {
    /// `JSONDecodeError`(旧版が捕まえる)。
    Decode,
    /// 捕まえない例外(整数の桁数の上限・入れ子の深さ)。
    Raised(JsonCall, Exception),
}

fn recursion(call: JsonCall, rest: &str) -> LoadError {
    LoadError::Raised(
        call,
        Exception {
            type_name: "RecursionError",
            value: format!("maximum recursion depth exceeded{rest}"),
        },
    )
}

/// `position` の手前で開いたままの入れ物(`[` と `{`)の数。手前は正しい JSON の途中なので、文字列の外だけを数える。
fn open_containers(text: &[u32], position: usize) -> usize {
    let (mut depth, mut in_string, mut escaped) = (0_usize, false, false);
    for &item in &text[..position] {
        let item = u8::try_from(item).unwrap_or(b'x');
        if in_string {
            match item {
                _ if escaped => escaped = false,
                b'\\' => escaped = true,
                b'"' => in_string = false,
                _ => {}
            }
            continue;
        }
        match item {
            b'"' => in_string = true,
            b'[' | b'{' => depth += 1,
            b']' | b'}' => depth = depth.saturating_sub(1),
            _ => {}
        }
    }
    depth
}

/// :312 の `json.loads(view.stdout)`。
///
/// C の走査の中で見つけた誤りは、その深さで `JSONDecodeError` を作る(Python の `__init__` を呼ぶ)ので、上限の近くの
/// 3 段(990〜992)では、作る途中で `RecursionError` になる(本家 3.10.11 の実測)。`Expecting value` は、走査から
/// 戻った後に作るので変わらない。
fn loads(text: &[u32], int_max_digits: usize) -> Result<PyJson, LoadError> {
    const CALLING: &str = " while calling a Python object";
    let policy = JsonPolicy {
        int_max_digits,
        depth: JSON_DEPTH,
    };
    pyjson::loads_text(text, policy).map_err(|failure| match failure {
        JsonFailure::Decode {
            message, position, ..
        } => {
            if message == "Expecting value" {
                return LoadError::Decode;
            }
            match JSON_DEPTH - open_containers(text, position).min(JSON_DEPTH) {
                0 => recursion(JsonCall::Scan, CALLING),
                1 => recursion(JsonCall::Scan, ""),
                2 => recursion(JsonCall::DecodeErrorInit, CALLING),
                _ => LoadError::Decode,
            }
        }
        JsonFailure::IntDigits { .. } | JsonFailure::Recursion { .. } => LoadError::Raised(
            JsonCall::Scan,
            Exception {
                type_name: failure.exception_name(),
                value: failure.message(),
            },
        ),
    })
}

/// Python の型の名前(`AttributeError` の文)。
fn type_name(value: &PyJson) -> &'static str {
    match value {
        PyJson::Null => "NoneType",
        PyJson::Bool(_) => "bool",
        PyJson::Int { .. } => "int",
        PyJson::Float(_) => "float",
        PyJson::String(_) => "str",
        PyJson::Array(_) => "list",
        PyJson::Object(_) => "dict",
    }
}

type Items = [(PyStr, PyJson)];

/// `value or {}` が dict のときの項目(`isinstance(…, dict)` が偽なら None)。
fn dict_or_empty(value: Option<&PyJson>) -> Option<&Items> {
    let falsy = match value {
        None | Some(PyJson::Null | PyJson::Bool(false)) => true,
        Some(PyJson::Int { digits, .. }) => digits == b"0",
        // `-0.0` も偽。NaN は真。
        Some(PyJson::Float(number)) => *number == 0.0,
        Some(PyJson::String(text)) => text.is_empty(),
        Some(PyJson::Array(items)) => items.is_empty(),
        Some(PyJson::Object(items)) => return Some(items),
        Some(PyJson::Bool(true)) => false,
    };
    falsy.then_some(&[])
}

/// `value` が dict のときの項目。
fn dict(value: Option<&PyJson>) -> Option<&Items> {
    match value {
        Some(PyJson::Object(items)) => Some(items),
        _ => None,
    }
}

/// `value == text`(Python の str の等価)。
fn equals_text(value: Option<&PyJson>, text: &[u32]) -> bool {
    matches!(value, Some(PyJson::String(found)) if found.as_slice() == text)
}

/// `value == number`(Python の数の等価。`number` は 0 より大きい整数の、先頭の 0 の無い 10 進の桁)。
fn equals_number(value: Option<&PyJson>, number: &[u8]) -> bool {
    match value {
        Some(PyJson::Bool(true)) => number == b"1",
        Some(PyJson::Int { negative, digits }) => !negative && digits == number,
        // 整数の値の小数だけが、その厳密な値で等しくなりうる(`{:.0}` は厳密な 10 進の桁を出す)。
        Some(PyJson::Float(found)) => {
            found.is_finite() && found.fract() == 0.0 && format!("{found:.0}").as_bytes() == number
        }
        _ => false,
    }
}

/// 照合(:315-328)。違えば偽。`data` は JSON の dict。
fn matches_request(data: &Items, found: &PrUrl, request: &Request, repo: [&[u32]; 3]) -> bool {
    let [_, owner, name] = repo;
    let expected_name = [owner, &[u32::from(b'/')], name].concat();
    let check = || {
        let head = dict_or_empty(get(data, "head"))?;
        let base = dict_or_empty(get(data, "base"))?;
        let head_repo = dict(get(head, "repo"))?;
        let base_repo = dict(get(base, "repo"))?;
        let head_owner = dict(get(head_repo, "owner"))?;
        Some(
            equals_text(get(data, "html_url"), &found.url)
                && equals_number(get(data, "number"), &found.number)
                && equals_text(get(head, "ref"), request.branch)
                && equals_text(get(head, "sha"), request.sha)
                && equals_text(get(head_repo, "full_name"), &expected_name)
                && equals_text(get(head_owner, "login"), owner)
                && equals_text(get(base, "ref"), request.base)
                && equals_text(get(base_repo, "full_name"), &expected_name),
        )
    };
    check().unwrap_or(false)
}

/// `gh api` の標準出力を読んで照らす(:311-331)。
fn check_view(
    context: &Context,
    output: &[u32],
    found: &PrUrl,
    request: &Request,
    repo: [&[u32]; 3],
) -> Result<(), Stop> {
    let data = loads(output, context.int_max_str_digits).map_err(|error| match error {
        LoadError::Decode => created(&found.url, " の照合結果を読めない"),
        LoadError::Raised(call, exception) => {
            Stop::Raised(Raised::single(Site::Json(call), exception))
        }
    })?;
    let PyJson::Object(items) = &data else {
        // `data.get("head")`(:316)。
        return Err(Stop::Raised(Raised::single(
            Site::ViewType,
            Exception {
                type_name: "AttributeError",
                value: format!("'{}' object has no attribute 'get'", type_name(&data)),
            },
        )));
    };
    if !matches_request(items, found, request, repo) {
        return Err(created(
            &found.url,
            " が固定した repository/head/base/SHA と一致しない",
        ));
    }
    Ok(())
}

/// `repo_parts(repo)` の 3 つ(形は `publish` が確かめた)。
fn repo_parts(repo: &[u32]) -> [&[u32]; 3] {
    let parts: Vec<&[u32]> = repo.split(|&item| item == u32::from(b'/')).collect();
    <[&[u32]; 3]>::try_from(parts).expect("--repo は形を確かめた後の値")
}

/// 旧版の `created_pr_checked`。戻り値は PR の URL(`gh pr create` の出力の行)。
fn created_pr_checked(context: &Context, request: &Request) -> Result<PyStr, Stop> {
    let body = body::read_body(request.directory, &os_bytes(request.body))?;
    let Value::Str(gh) = request.gh else {
        // `--gh=--` の `[]`: `subprocess` の中の `os.path.dirname([])` が TypeError。
        return Err(Stop::Raised(Raised::single(
            Site::GhType,
            Exception {
                type_name: "TypeError",
                value: "expected str, bytes or os.PathLike object, not list".to_owned(),
            },
        )));
    };
    let gh = os_bytes(gh);
    let word = |text: &str| text.as_bytes().to_vec();
    let args = [
        gh.clone(),
        word("pr"),
        word("create"),
        word("-R"),
        os_bytes(request.repo),
        word("--base"),
        os_bytes(request.base),
        word("--head"),
        os_bytes(request.branch),
        word("--title"),
        os_bytes(request.title),
        word("--body-file"),
        word("-"),
    ];
    let limit = context.limits.gh;
    let create = child::run(context, &args, limit, Some(&body), None, CallSite::GhCreate)?;
    if create.returncode != 0 {
        return Err(Stop::Failed(CREATE_FAILED));
    }
    let repo = repo_parts(request.repo);
    let found = url::exact_pr_url(&create.stdout, repo, context.int_max_str_digits)?;
    let [host, owner, name] = repo.map(os_bytes);
    let path = [
        b"repos/".as_slice(),
        &owner,
        b"/",
        &name,
        b"/pulls/",
        &found.number,
    ]
    .concat();
    let args = [gh, word("api"), word("--hostname"), host, path];
    let view = child::run(context, &args, limit, None, None, CallSite::GhApi)?;
    if view.returncode != 0 {
        return Err(created(&found.url, " を照合できない"));
    }
    check_view(context, &view.stdout, &found, request, repo)?;
    Ok(found.url)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[derive(serde::Deserialize)]
    struct JsonFixture {
        url: String,
        repo: String,
        branch: String,
        base: String,
        sha: String,
        cases: Vec<JsonCase>,
        nests: Vec<NestCase>,
    }

    #[derive(serde::Deserialize)]
    struct JsonCase {
        text: String,
        /// 照らす PR の番号(`url` の最後の部分)。
        number: String,
        max_digits: usize,
        /// `ok`・`failed`(文)・`raised`(例外の型と文と、いちばん内側の段の行番号)。
        result: Vec<String>,
    }

    /// 入れ子の形: `open` を `depth` 回・`inner`・`close` を `depth` 回。
    #[derive(serde::Deserialize)]
    struct NestCase {
        open: String,
        inner: String,
        close: String,
        depth: usize,
        result: Vec<String>,
    }

    fn outcome(result: Result<(), Stop>) -> Vec<String> {
        match result {
            Ok(()) => vec!["ok".to_owned()],
            Err(Stop::Failed(message)) => vec!["failed".to_owned(), message.to_owned()],
            Err(Stop::FailedText(message)) => vec!["failed".to_owned(), text::to_string(&message)],
            Err(Stop::Raised(raised)) => vec![
                "raised".to_owned(),
                raised.0[0].exception.type_name.to_owned(),
                raised.0[0].exception.value.clone(),
                raised.0[0].frames.last().unwrap().line.to_string(),
            ],
        }
    }

    #[test]
    fn views_match_the_fixture() {
        let fixture: JsonFixture =
            serde_json::from_str(include_str!("../../../../../fixtures/r4n/json.json")).unwrap();
        assert!(fixture.cases.len() >= 80 && fixture.nests.len() >= 40);
        let (repo, branch, base) = (
            text::lit(&fixture.repo),
            text::lit(&fixture.branch),
            // 固定期待の JSON は孤立サロゲートを持てないので、`?` を U+DCFF にする(比較器の作り直しも同じ)。
            text::lit(&fixture.base)
                .into_iter()
                .map(|item| {
                    if item == u32::from(b'?') {
                        0xdcff
                    } else {
                        item
                    }
                })
                .collect::<Vec<_>>(),
        );
        let sha = text::lit(&fixture.sha);
        let gh = Value::EmptyList;
        let request = Request {
            directory: b".",
            gh: &gh,
            repo: &repo,
            branch: &branch,
            base: &base,
            sha: &sha,
            body: &[],
            title: &[],
        };
        let run = |view: &str, number: &str, max_digits: usize| {
            let context = Context {
                environ: Default::default(),
                int_max_str_digits: max_digits,
                doc: None,
                limits: super::super::Limits::PRODUCT,
                child_limits: None,
                executable: None,
                git_envs: Default::default(),
            };
            let found = PrUrl {
                url: text::lit(&format!("{}{number}", fixture.url)),
                // `exact_pr_url` の番号と同じく、先頭の 0 を除く。
                number: number.trim_start_matches('0').as_bytes().to_vec(),
            };
            outcome(check_view(
                &context,
                &text::lit(view),
                &found,
                &request,
                repo_parts(&repo),
            ))
        };
        for case in &fixture.cases {
            assert_eq!(
                run(&case.text, &case.number, case.max_digits),
                case.result,
                "{:?}",
                case.text
            );
        }
        for case in &fixture.nests {
            let view = [
                case.open.repeat(case.depth),
                case.inner.clone(),
                case.close.repeat(case.depth),
            ]
            .concat();
            assert_eq!(
                run(&view, "17", 4300),
                case.result,
                "{:?} {:?} {}",
                case.open,
                case.inner,
                case.depth
            );
        }
    }

    #[test]
    fn containers_are_counted_outside_strings() {
        let count = |text: &str| open_containers(&text::lit(text), text.chars().count());
        assert_eq!(count(r#"[{"a[{\"[":["#), 3);
        assert_eq!(count(r#"[[1],{"あ":{}},"#), 1);
        assert_eq!(count(""), 0);
    }
}
