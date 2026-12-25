//! ホスト CLI の起動時の出力から、保存してよい値だけを取り出す(`host-check.py`:1899-1958)。
//!
//! 残すのは、公開の skill の名前と、`probe-judge` が使う結果の一部だけ。元の出力・アカウントの情報・補助の欄は残さない。
//! `depth` は呼ぶフレームの深さ(`init-sanitize` は `main` の 2)。
use super::fs::MAX_TEXT;
use super::manifest::{Label, strict_json};
use super::proof::INIT_SCHEMA_VERSION;
use super::py::{ctx, is_name};
use super::refuse::Refuse;
use super::runtime::check_signals;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::fsio::os_err;
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{as_text, dict, list, text, text_of};
use crate::commands::environment_guard::pystr::{cps, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_platform::environment_guard as os;
use std::collections::BTreeSet;
use std::os::fd::{AsFd, BorrowedFd};

fn stop(message: &str) -> Refuse {
    PyException::stop(message).into()
}

fn get<'a>(dict: &'a PyDict, key: &str) -> &'a PyValue {
    dict.get_str(key).unwrap_or(&PyValue::None)
}

fn is_word(value: &PyValue, word: &str) -> bool {
    as_text(value).is_some_and(|value| value == cps(word))
}

/// 旧版の `sanitize_init(raw, expected_public)`。
pub fn sanitize_init(
    raw: &[u8],
    expected_public: &[Vec<u32>],
    depth: usize,
) -> Result<PyDict, Refuse> {
    let value = strict_json(raw, Label::INIT, depth + 1)?;
    let shape = || stop("init の形が違う");
    let fields = value.as_dict().ok_or_else(shape)?;
    let known = |key: &PyValue| {
        ["type", "subtype", "skills"]
            .iter()
            .any(|name| is_word(key, name))
    };
    if !fields.keys().all(known) || !is_word(get(fields, "type"), "init") {
        return Err(shape());
    }
    // 名前の順に並ぶ集合。重複は拒むので、戻りの `sorted(names)` と同じになる。
    let mut names: BTreeSet<&[u32]> = BTreeSet::new();
    for item in get(fields, "skills").as_list().ok_or_else(shape)? {
        match as_text(item) {
            Some(name) if is_name(name) && names.insert(name) => {}
            _ => return Err(stop("init の skill 名の形が違う")),
        }
    }
    if names != expected_public.iter().map(Vec::as_slice).collect() {
        return Err(stop("init の公開 skill 名が検査済み component と違う"));
    }
    let names = names.into_iter().map(|name| text(name.to_vec())).collect();
    Ok(dict(vec![
        ("init_schema", PyValue::from(INIT_SCHEMA_VERSION)),
        ("public_names", list(names)),
    ]))
}

/// 旧版の `sanitize_supervisor(raw, expected_public)`。
pub fn sanitize_supervisor(
    raw: &[u8],
    expected_public: &[Vec<u32>],
    depth: usize,
) -> Result<PyDict, Refuse> {
    let value = strict_json(raw, Label::SUPERVISOR, depth + 1)?;
    let stream = match &value {
        PyValue::List(items) => items.as_slice(),
        other => std::slice::from_ref(other),
    };
    let stream: Vec<&PyDict> = stream
        .iter()
        .map(PyValue::as_dict)
        .collect::<Option<_>>()
        .ok_or_else(|| stop("supervisor の出力の形が違う"))?;
    let is_init = |item: &&&PyDict| {
        is_word(get(item, "type"), "init")
            || (is_word(get(item, "type"), "system") && is_word(get(item, "subtype"), "init"))
    };
    let is_result = |item: &&&PyDict| is_word(get(item, "type"), "result");
    let init_items: Vec<_> = stream.iter().filter(is_init).collect();
    let results: Vec<_> = stream.iter().filter(is_result).collect();
    let ([init], [result]) = (&init_items[..], &results[..]) else {
        return Err(stop("supervisor の init または result が一意でない"));
    };
    let skills = PyValue::Dict(dict(vec![
        ("type", text_of("init")),
        ("skills", get(init, "skills").clone()),
    ]));
    let skills = dumps(&skills, DumpOptions::RECEIPT, ctx(depth + 1))?;
    let init = sanitize_init(to_string(&skills).as_bytes(), expected_public, depth + 1)?;
    let is_error @ PyValue::Bool(_) = get(result, "is_error") else {
        return Err(stop("supervisor の result の形が違う"));
    };
    let bad = || stop("supervisor の permission_denials の形が違う");
    let denials = match result.get_str("permission_denials") {
        None => &[],
        Some(denials) => denials.as_list().ok_or_else(bad)?,
    };
    let mut clean = Vec::new();
    for denial in denials {
        let denial = denial.as_dict().ok_or_else(bad)?;
        let tool = get(denial, "tool_name");
        let (true, Some(input)) = (tool.is_str(), get(denial, "tool_input").as_dict()) else {
            return Err(bad());
        };
        // `probe-judge` が使う `Write` と `file_path` だけを残す。
        if !is_word(tool, "Write") {
            continue;
        }
        let path @ PyValue::Str(_) = get(input, "file_path") else {
            return Err(bad());
        };
        let input = dict(vec![("file_path", path.clone())]);
        clean.push(PyValue::Dict(dict(vec![
            ("tool_name", text_of("Write")),
            ("tool_input", PyValue::Dict(input)),
        ])));
    }
    let result = dict(vec![
        ("type", text_of("result")),
        ("is_error", is_error.clone()),
        ("permission_denials", list(clean)),
    ]);
    Ok(dict(vec![
        ("init", PyValue::Dict(init)),
        ("result", PyValue::Dict(result)),
    ]))
}

/// 旧版の `read_bounded_stdin()`。上限は 4 MiB。
///
/// `std::io::stdin()` の読み取りは、読めない fd(`EBADF`)を空の入力にするので、fd 0 を直接読む。
pub fn read_bounded_stdin() -> Result<Vec<u8>, PyException> {
    read_bounded(std::io::stdin().as_fd(), MAX_TEXT as usize)
}

/// `sys.stdin.buffer.read(limit + 1)` と、上限の確かめ。
///
/// `BufferedReader.read` と同じく、`limit + 1` バイトか終わりまで読む。待たずに読む fd で続きが無ければ、読めた分を返し、
/// 1 バイトも無ければ `None` を返す(旧版は、その `len()` で `TypeError` になる)。
pub fn read_bounded(fd: BorrowedFd<'_>, limit: usize) -> Result<Vec<u8>, PyException> {
    let mut out = Vec::new();
    let mut buffer = vec![0u8; 64 * 1024];
    while out.len() <= limit {
        check_signals()?;
        let want = buffer.len().min(limit + 1 - out.len());
        match os::retry(|| os::read(fd, &mut buffer[..want])) {
            Ok(0) => break,
            Ok(count) => out.extend_from_slice(&buffer[..count]),
            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock => {
                if out.is_empty() {
                    return Err(PyException::type_error(
                        "object of type 'NoneType' has no len()",
                    ));
                }
                break;
            }
            Err(error) => return Err(os_err(error, None)),
        }
    }
    if out.len() > limit {
        return Err(PyException::stop("init の出力が読み取り上限を超える"));
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{isolated, serial};
    use super::*;
    use std::fs::File;
    use std::io::Write;

    fn shown(result: Result<PyDict, Refuse>) -> String {
        match result {
            Ok(value) => {
                let line = dumps(&PyValue::Dict(value), DumpOptions::SORT_KEY, ctx(2)).unwrap();
                to_string(&line)
            }
            Err(refuse) => format!(
                "{}: {}",
                refuse.type_name(),
                to_string(refuse.message().as_codepoints())
            ),
        }
    }

    fn failure<T: std::fmt::Debug>(result: Result<T, PyException>) -> String {
        let error = result.unwrap_err();
        let text = to_string(error.message.as_codepoints());
        format!("{}: {text}", error.type_name)
    }

    #[test]
    fn init_keeps_only_the_checked_names() {
        let check = |raw: &str| shown(sanitize_init(raw.as_bytes(), &[cps("a"), cps("p:b")], 3));
        assert_eq!(
            check(r#"{"type": "init", "subtype": 1, "skills": ["p:b", "a"]}"#),
            r#"{"init_schema": 1, "public_names": ["a", "p:b"]}"#
        );
        for (raw, reason) in [
            ("[]", "Stop: init の形が違う"),
            (r#"{"type": "init"}"#, "Stop: init の形が違う"),
            (
                r#"{"type": "init", "skills": [], "cwd": "/x"}"#,
                "Stop: init の形が違う",
            ),
            (
                r#"{"type": "init", "skills": ["a", "a"]}"#,
                "Stop: init の skill 名の形が違う",
            ),
            (
                r#"{"type": "init", "skills": ["a b"]}"#,
                "Stop: init の skill 名の形が違う",
            ),
            (
                r#"{"type": "init", "skills": ["a"]}"#,
                "Stop: init の公開 skill 名が検査済み component と違う",
            ),
            ("{", "Unclear: init を JSON として読めない"),
        ] {
            assert_eq!(check(raw), reason, "{raw}");
        }
    }

    #[test]
    fn supervisor_drops_everything_that_is_not_needed() {
        let check = |init: &str, result: &str| {
            let raw = format!("[{init}, {{\"type\": \"other\"}}, {result}]");
            shown(sanitize_supervisor(raw.as_bytes(), &[cps("a")], 2))
        };
        let init = r#"{"type": "system", "subtype": "init", "skills": ["a"], "cwd": "/secret"}"#;
        let result = r#"{"type": "result", "is_error": false, "account": "secret", "permission_denials": [
            {"tool_name": "Edit", "tool_input": {}},
            {"tool_name": "Write", "tool_input": {"file_path": "/x", "content": "secret"}, "tool_use_id": "secret"}]}"#;
        assert_eq!(
            check(init, result),
            r#"{"init": {"init_schema": 1, "public_names": ["a"]}, "result": {"is_error": false, "permission_denials": [{"tool_input": {"file_path": "/x"}, "tool_name": "Write"}], "type": "result"}}"#
        );
        for (init, result, reason) in [
            ("1", result, "supervisor の出力の形が違う"),
            (
                "{}",
                result,
                "supervisor の init または result が一意でない",
            ),
            (init, init, "supervisor の init または result が一意でない"),
            (
                init,
                r#"{"type": "result", "is_error": 0}"#,
                "supervisor の result の形が違う",
            ),
            (
                init,
                r#"{"type": "result", "is_error": true, "permission_denials": null}"#,
                "supervisor の permission_denials の形が違う",
            ),
            (
                init,
                r#"{"type": "result", "is_error": true, "permission_denials": [{"tool_name": "Write", "tool_input": {}}]}"#,
                "supervisor の permission_denials の形が違う",
            ),
        ] {
            assert_eq!(check(init, result), format!("Stop: {reason}"));
        }
    }

    #[test]
    fn standard_input_is_read_up_to_the_limit() {
        let _serial = serial();
        let pipe = |raw: &'static [u8]| {
            let (reader, mut writer) = std::io::pipe().unwrap();
            writer.write_all(raw).unwrap();
            (reader, writer)
        };
        let (reader, writer) = pipe(b"abcd");
        drop(writer);
        assert_eq!(read_bounded(reader.as_fd(), 4).unwrap(), b"abcd");
        // 1 バイト超えると、終わりを待たずに止まる。
        let (reader, _writer) = pipe(b"abcde");
        assert_eq!(
            failure(read_bounded(reader.as_fd(), 4)),
            "Stop: init の出力が読み取り上限を超える"
        );
        let device = File::options().write(true).open("/dev/null").unwrap();
        assert_eq!(
            failure(read_bounded(device.as_fd(), 4)),
            "OSError: [Errno 9] Bad file descriptor"
        );
    }

    #[test]
    fn a_waiting_pipe_gives_what_has_arrived() {
        let _serial = serial();
        let (ours, mut theirs) = std::os::unix::net::UnixStream::pair().unwrap();
        ours.set_nonblocking(true).unwrap();
        assert_eq!(
            failure(read_bounded(ours.as_fd(), 4)),
            "TypeError: object of type 'NoneType' has no len()"
        );
        theirs.write_all(b"ab").unwrap();
        assert_eq!(read_bounded(ours.as_fd(), 4).unwrap(), b"ab");
    }

    #[test]
    fn an_interrupt_stops_the_read() {
        if !isolated(module_path!(), "an_interrupt_stops_the_read") {
            return;
        }
        // 入れたか、既に入っているときに本体を流す。SIGINT を無視した環境だけ飛ばす(印が立たない)。
        let installed = os::install_sigint_handler().unwrap_or(false)
            || os::signal_disposition(os::SIGINT).ok() == Some(os::Disposition::Handler);
        if installed {
            let (reader, mut writer) = std::io::pipe().unwrap();
            writer.write_all(b"ab").unwrap();
            drop(writer);
            dev_workflow_platform::loop_state::signal::raise_interrupt();
            // 信号は別のスレッドが受けることがあるので、印が立つまで待つ。
            let limit = std::time::Instant::now() + std::time::Duration::from_secs(10);
            while !os::sigint_pending() && std::time::Instant::now() < limit {
                std::thread::yield_now();
            }
            assert_eq!(
                read_bounded(reader.as_fd(), 4).unwrap_err().type_name,
                "KeyboardInterrupt"
            );
        }
    }
}
