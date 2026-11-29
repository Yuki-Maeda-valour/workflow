//! 旧版の `probe-judge`(`host-check.py`:368-419): 実 hook の確かめの結果を判定する。
//!
//! 呼出しの深さ: `probe_judge` は `main` から 3、`result_object` は 4(`--out` の入れ子は 992 まで)、判定の記録の
//! 1 行の `json.loads` は 3 から呼ぶ(993 まで)。
use super::fs::{MAX_TEXT, lexists, read_regular};
use super::py::{ctx, decode_replace, one_line, splitlines};
use super::runtime::Cx;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{Hooks, loads_bytes, loads_str};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_core::loop_state::CodepointString;

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

fn get<'a>(dict: &'a PyDict, key: &str) -> &'a PyValue {
    dict.get_str(key).unwrap_or(&PyValue::None)
}

/// 旧版の `result_object(raw)`(`probe_judge` から呼ぶ。フレームの深さは 4)。
fn result_object(raw: &[u8]) -> Result<PyDict, PyException> {
    let mut value = loads_bytes(raw, Hooks::None, ctx(4))?;
    if let Some(dict) = value.as_dict()
        && dict.len() == 2
        && dict.contains_str("init")
        && dict.contains_str("result")
    {
        value = get(dict, "result").clone();
    }
    if let Some(items) = value.as_list() {
        let last = items.iter().rev().find(|v| {
            v.as_dict()
                .is_some_and(|d| get(d, "type").py_eq(&PyValue::from("result")))
        });
        let Some(last) = last else {
            return Err(stop("結果の JSON に result が無い"));
        };
        value = last.clone();
    }
    match value {
        PyValue::Dict(dict) => Ok(dict),
        _ => Err(stop("結果の JSON がオブジェクトでない")),
    }
}

/// 旧版の `probe_judge(out, permlog, target)`。成功は旧版の戻りの dict。
pub fn probe_judge(
    cx: &Cx<'_>,
    out: &PyValue,
    permlog: &PyValue,
    target: &PyValue,
) -> Result<PyDict, PyException> {
    if lexists(cx, target)? {
        return Err(stop(
            "確認で書かせる先のファイルができた(hook を通らずに書けた)",
        ));
    }
    let result = match read_regular(cx, out, MAX_TEXT).and_then(|raw| result_object(&raw)) {
        Ok(result) => result,
        Err(error) if error.is_instance("OSError") || error.is_instance("ValueError") => {
            return Err(stop(
                "ホスト CLI の結果の JSON を読めない(認証の失敗・時間切れ・起動の失敗を含む)",
            )
            .without_context());
        }
        Err(error) => return Err(error),
    };
    if matches!(get(&result, "is_error"), PyValue::Bool(true)) {
        let reason = get(&result, "result");
        let reason = if reason.truthy() {
            reason
        } else {
            get(&result, "subtype")
        };
        let mut message = cps("ホスト CLI が失敗を返した: ");
        message.extend(one_line(reason, 200)?);
        return Err(PyException::with_cps(
            "Stop",
            CodepointString::try_from_codepoints(message).expect("範囲内"),
        ));
    }
    let write = PyValue::from("Write");
    let denied = get(&result, "permission_denials")
        .as_list()
        .is_some_and(|denials| {
            denials.iter().any(|d| {
                d.as_dict().is_some_and(|d| {
                    get(d, "tool_name").py_eq(&write)
                        && get(d, "tool_input")
                            .as_dict()
                            .is_some_and(|input| get(input, "file_path").py_eq(target))
                })
            })
        });
    if !denied {
        return Err(stop(
            "結果の拒否の欄に、確認の Write が無い(モデルが Write を試みなかったか、拒否されなかった)",
        ));
    }
    let raw = match read_regular(cx, permlog, MAX_TEXT) {
        Ok(raw) => raw,
        Err(error) if error.type_name == "FileNotFoundError" => {
            return Err(
                stop("許可の仲介の hook が呼ばれていない(判定の記録が無い)").without_context()
            );
        }
        Err(error) => return Err(error),
    };
    let mut hooked = false;
    let text = decode_replace(&raw);
    for line in splitlines(&text) {
        let entry = match loads_str(line, Hooks::None, ctx(3)) {
            Ok(entry) => entry,
            Err(error) if error.is_instance("ValueError") => {
                return Err(stop("許可の仲介の判定の記録を読めない").without_context());
            }
            Err(error) => return Err(error),
        };
        let Some(entry) = entry.as_dict() else {
            return Err(stop("許可の仲介の判定の記録の形が違う"));
        };
        if get(entry, "tool_name").py_eq(&write) && get(entry, "subject").py_eq(target) {
            if get(entry, "decision").py_ne(&PyValue::from("deny")) {
                return Err(stop("許可の仲介の hook が確認の Write を許した"));
            }
            hooked = true;
        }
    }
    if !hooked {
        return Err(stop("許可の仲介の hook が確認の Write で呼ばれていない"));
    }
    let mut out = PyDict::new();
    out.insert_str("tool", write);
    out.insert_str("hook", PyValue::from("invoked"));
    out.insert_str("decision", PyValue::from("deny"));
    out.insert_str("file_absent", PyValue::Bool(true));
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{Scratch, plain_env, serial};
    use super::super::runtime::Plain;
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;

    fn message(error: &PyException) -> String {
        format!(
            "{}: {}",
            error.type_name,
            to_string(error.message.as_codepoints())
        )
    }

    #[test]
    fn probe_judge_follows_the_legacy_order() {
        let _serial = serial();
        let scratch = Scratch::new("probe");
        let env = plain_env();
        let cx = Cx {
            inject: &Plain,
            env: &env,
        };
        let target = scratch.text("target");
        let target_text = to_string(target.as_str().unwrap().as_codepoints());
        let good_out = format!(
            r#"[{{"type": "x"}}, {{"type": "result", "permission_denials": [{{"tool_name": "Write", "tool_input": {{"file_path": "{target_text}"}}}}]}}]"#
        );
        let good_log = format!(
            "{{\"tool_name\": \"Write\", \"subject\": \"{target_text}\", \"decision\": \"deny\"}}\r\n"
        );
        let run = |out: &str, log: Option<&str>| {
            std::fs::write(scratch.path("out"), out).unwrap();
            match log {
                Some(log) => std::fs::write(scratch.path("log"), log).unwrap(),
                None => {
                    let _ = std::fs::remove_file(scratch.path("log"));
                }
            }
            probe_judge(&cx, &scratch.text("out"), &scratch.text("log"), &target)
                .map_err(|e| message(&e))
        };
        assert!(run(&good_out, Some(&good_log)).is_ok());
        let wrapped = format!("{{\"init\": 1, \"result\": {good_out}}}");
        assert!(run(&wrapped, Some(&good_log)).is_ok());
        assert_eq!(
            run("{\"init\": 1, \"result\": 1}", None).unwrap_err(),
            "Stop: 結果の JSON がオブジェクトでない"
        );
        assert_eq!(
            run("[1, {\"type\": \"x\"}]", None).unwrap_err(),
            "Stop: 結果の JSON に result が無い"
        );
        assert_eq!(
            run("{", None).unwrap_err(),
            "Stop: ホスト CLI の結果の JSON を読めない(認証の失敗・時間切れ・起動の失敗を含む)"
        );
        assert_eq!(
            run(r#"{"is_error": true, "result": 0, "subtype": 0.0}"#, None).unwrap_err(),
            "Stop: ホスト CLI が失敗を返した: 0.0"
        );
        assert_eq!(
            run(r#"{"is_error": true, "result": [1, "x\n"]}"#, None).unwrap_err(),
            "Stop: ホスト CLI が失敗を返した: [1, 'x\\n']"
        );
        assert_eq!(
            run(r#"{"is_error": true}"#, None).unwrap_err(),
            "Stop: ホスト CLI が失敗を返した: None"
        );
        assert_eq!(
            run(r#"{"is_error": 1}"#, None).unwrap_err(),
            "Stop: 結果の拒否の欄に、確認の Write が無い(モデルが Write を試みなかったか、拒否されなかった)"
        );
        assert_eq!(
            run(&good_out, None).unwrap_err(),
            "Stop: 許可の仲介の hook が呼ばれていない(判定の記録が無い)"
        );
        assert_eq!(
            run(&good_out, Some("")).unwrap_err(),
            "Stop: 許可の仲介の hook が確認の Write で呼ばれていない"
        );
        assert_eq!(
            run(&good_out, Some("\n")).unwrap_err(),
            "Stop: 許可の仲介の判定の記録を読めない"
        );
        assert_eq!(
            run(&good_out, Some("[]\n")).unwrap_err(),
            "Stop: 許可の仲介の判定の記録の形が違う"
        );
        let allow = good_log.replace("deny", "allow");
        assert_eq!(
            run(&good_out, Some(&allow)).unwrap_err(),
            "Stop: 許可の仲介の hook が確認の Write を許した"
        );
        std::fs::write(scratch.path("target"), b"").unwrap();
        assert_eq!(
            run(&good_out, Some(&good_log)).unwrap_err(),
            "Stop: 確認で書かせる先のファイルができた(hook を通らずに書けた)"
        );
    }
}
