//! 引数の解析と help の単体テスト。固定期待(`arg_cases.json`)は、`gen_arg_cases.py` が本家 CPython 3.10.11 で旧スクリプトを動かして採る。
use super::*;
use crate::r4g_support::python_startup;
use crate::r4g_support::text::{encode_backslashreplace, encode_surrogateescape};
use serde_json::Value;

const CASES: &str = include_str!("../../../../../../ci/loop_startup_fixtures/arg_cases.json");

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).unwrap())
        .collect()
}

fn columns_of(value: &Value) -> Option<Vec<u8>> {
    match value {
        Value::Null => None,
        Value::String(text) => Some(text.as_bytes().to_vec()),
        other => {
            let times = other["times"].as_u64().unwrap() as usize;
            Some(other["text"].as_str().unwrap().repeat(times).into_bytes())
        }
    }
}

/// 起動の環境変数 `PYTHONINTMAXSTRDIGITS` から決まる桁の上限。
fn digits_of(value: &Value) -> u64 {
    let environ = match value.as_str() {
        Some(text) => vec![(b"PYTHONINTMAXSTRDIGITS".to_vec(), text.as_bytes().to_vec())],
        None => Vec::new(),
    };
    python_startup::config(&environ).unwrap().int_max_str_digits
}

fn described(value: &Option<PathArg>) -> Value {
    match value {
        None => Value::Null,
        Some(PathArg::EmptyList) => serde_json::json!({"list": 0}),
        Some(PathArg::Text(text)) => {
            let digits: String = text.iter().map(|b| format!("{b:02x}")).collect();
            serde_json::json!({"text": digits})
        }
    }
}

fn expected_bytes(case: &Value, name: &str) -> Vec<u8> {
    match case.get(name) {
        Some(text) => text.as_str().unwrap().as_bytes().to_vec(),
        None => hex(case[format!("{name}_hex")].as_str().unwrap()),
    }
}

/// 失敗か help の書き出しを、標準出力は UTF-8 と surrogateescape、標準エラーは UTF-8 と backslashreplace にして集める。
fn rendered(exit: &Exit) -> (Vec<u8>, Vec<u8>) {
    let (mut out, mut err) = (Vec::new(), Vec::new());
    for write in &exit.writes {
        match write.stream {
            Stream::Stdout => out.extend(encode_surrogateescape(&write.text).unwrap()),
            Stream::Stderr => err.extend(encode_backslashreplace(&write.text)),
        }
    }
    (out, err)
}

fn check(cases: &[Value], description: bool) -> (usize, usize, usize) {
    let (mut parsed, mut helped, mut failed) = (0, 0, 0);
    for case in cases {
        let args: Vec<Vec<u8>> = case["args"]
            .as_array()
            .unwrap()
            .iter()
            .map(|item| hex(item.as_str().unwrap()))
            .collect();
        let columns = columns_of(&case["columns"]);
        let width = layout_width(columns.as_deref(), digits_of(&case["max_digits"]), || 80);
        let context = format!("args={args:?} columns={:?}", case["columns"]);
        match (parse(&args, width, description), case.get("parsed")) {
            (Ok(got), Some(expected)) => {
                parsed += 1;
                let actual = serde_json::json!({
                    "repo": described(&Some(got.repo.clone())),
                    "state_base": described(&Some(got.state_base.clone())),
                    "bind": got.bind,
                    "reject_inflight": got.reject_inflight,
                    "expect_top": described(&got.expect_top),
                    "expect_repo_admin": described(&got.expect_repo_admin),
                    "expect_common": described(&got.expect_common),
                    "expect_management_sha256": described(&got.expect_management_sha256),
                });
                assert_eq!(&actual, expected, "{context}");
            }
            (Err(exit), None) => {
                if exit.code == 0 {
                    helped += 1;
                } else {
                    failed += 1;
                }
                let (out, err) = rendered(&exit);
                assert_eq!(i64::from(exit.code), case["code"], "{context}");
                let lossy = |bytes: &[u8]| String::from_utf8_lossy(bytes).into_owned();
                assert_eq!(
                    lossy(&out),
                    lossy(&expected_bytes(case, "stdout")),
                    "{context}"
                );
                assert_eq!(
                    lossy(&err),
                    lossy(&expected_bytes(case, "stderr")),
                    "{context}"
                );
                assert_eq!(out, expected_bytes(case, "stdout"), "{context}");
                assert_eq!(err, expected_bytes(case, "stderr"), "{context}");
            }
            (got, expected) => panic!("{context}: {got:?} は期待 {expected:?} と合わない"),
        }
    }
    (parsed, helped, failed)
}

#[test]
fn every_recorded_case_matches_the_old_parser() {
    let document: Value = serde_json::from_str(CASES).unwrap();
    assert_eq!(
        document["argparse_sha256"],
        "a238b700513237e10d26056e42c5b4e42d4961ea70e15ebeef4c61c76615f004"
    );
    let cases = document["cases"].as_array().unwrap();
    assert!(cases.len() > 800);
    let (parsed, helped, failed) = check(cases, true);
    // 通る・help・失敗の 3 種が、どれも十分にある。
    assert!(
        parsed >= 30 && helped > 300 && failed > 300,
        "{parsed} {helped} {failed}"
    );
}

#[test]
fn help_without_the_description_matches_pythonoptimize_2() {
    let document: Value = serde_json::from_str(CASES).unwrap();
    let cases = document["optimize2_cases"].as_array().unwrap();
    assert!(cases.len() > 500);
    check(cases, false);
}

#[test]
fn the_default_help_is_941_bytes_and_changes_in_53_ways() {
    let normal = help_text(78, true);
    assert_eq!(normal.len(), 941);
    let mut seen = std::collections::BTreeSet::new();
    let mut last = None;
    for columns in 1..=400i64 {
        let both = (help_text(columns - 2, true), usage(columns - 2));
        if last.as_ref() != Some(&both) {
            last = Some(both.clone());
            seen.insert(both);
        }
    }
    // 幅で変わる help と usage の組は、旧版の実測どおり 53 通り(246 より大きい幅では変わらない)。
    assert_eq!(seen.len(), 53);
    assert_eq!(help_text(246 - 2, true), help_text(400 - 2, true));
    assert_ne!(help_text(245 - 2, true), help_text(246 - 2, true));
}

#[test]
fn columns_follow_pythons_int_and_the_terminal() {
    let width = |columns: Option<&[u8]>, digits: u64, terminal: usize| {
        layout_width(columns, digits, || terminal)
    };
    // `COLUMNS` が正の整数なら端末を見ない。0・負・不正は端末の幅(端末の幅が 0 なら 0)。
    assert_eq!(width(Some(b"100"), 4300, 1), 98);
    assert_eq!(width(Some(b" +1_00 "), 4300, 1), 98);
    assert_eq!(width(Some("\u{0663}\u{0660}".as_bytes()), 4300, 1), 28);
    for bad in [&b"0"[..], b"-5", b"abc", b"", b"1__0"] {
        assert_eq!(width(Some(bad), 4300, 42), 40, "{bad:?}");
    }
    assert_eq!(width(None, 4300, 0), -2);
    // 4300 桁は通り、4301 桁は `ValueError`(桁の上限が 0 なら通る)。
    let nines = |n: usize| "9".repeat(n).into_bytes();
    assert!(width(Some(&nines(4300)), 4300, 1) > 1_000_000);
    assert_eq!(width(Some(&nines(4301)), 4300, 7), 5);
    assert!(width(Some(&nines(4301)), 0, 7) > 1_000_000);
}

/// 書き出しが失敗したときの例外(argparse の呼出履歴)の形。help は 8 段、使い方の誤りは 2 回の書き出しごとに別の段。
#[test]
fn a_failed_write_carries_the_argparse_frames() {
    let args =
        |list: &[&str]| -> Vec<Vec<u8>> { list.iter().map(|a| a.as_bytes().to_vec()).collect() };
    let Err(help) = parse(&args(&["--help"]), 78, true) else {
        panic!("help")
    };
    assert_eq!(help.writes.len(), 1);
    let lines: Vec<u32> = help.writes[0].trace.frames.iter().map(|f| f.line).collect();
    assert_eq!(lines, [2573, 2567, 1106, 1943, 2019, 2079, 1866, 1833]);
    assert!(help.writes[0].trace.context.is_none());
    // 引数の誤り(`ArgumentError`)は、処理中の例外を持つ。
    let Err(missing) = parse(&args(&["--repo"]), 78, true) else {
        panic!("expected one argument")
    };
    assert_eq!(missing.writes.len(), 2);
    let first: Vec<u32> = missing.writes[0]
        .trace
        .frames
        .iter()
        .map(|f| f.line)
        .collect();
    assert_eq!(first, [2573, 2562, 2592, 1869, 1833]);
    let second: Vec<u32> = missing.writes[1]
        .trace
        .frames
        .iter()
        .map(|f| f.line)
        .collect();
    assert_eq!(second, [2573, 2580, 2594, 1869, 1833]);
    let context = missing.writes[0].trace.context.as_ref().unwrap();
    assert_eq!(
        context.frames.iter().map(|f| f.line).collect::<Vec<_>>(),
        [2174, 2009, 2079, 1866]
    );
    // 必須の欠け・曖昧・未知の引数は、`ArgumentError` を持たない。
    let Err(required) = parse(&args(&["--repo", "a"]), 78, true) else {
        panic!("required")
    };
    assert!(required.writes[0].trace.context.is_none());
    assert_eq!(required.writes[0].trace.frames[3].line, 2107);
    let Err(unknown) = parse(&args(&["--repo", "a", "--state-base", "b", "x"]), 78, true) else {
        panic!("unrecognized")
    };
    assert_eq!(unknown.writes[0].trace.frames[3].line, 1836);
}

#[test]
fn the_error_messages_are_python_reprs() {
    let args = |list: &[&[u8]]| -> Vec<Vec<u8>> { list.iter().map(|a| a.to_vec()).collect() };
    let Err(exit) = parse(&args(&[b"--bind=\x01\xff"]), 78, true) else {
        panic!("explicit")
    };
    let text: String = exit.writes[1]
        .text
        .iter()
        .map(|c| char::from_u32(*c).unwrap_or('?'))
        .collect();
    assert!(
        text.ends_with("argument --bind: ignored explicit argument '\\x01\\udcff'\n"),
        "{text:?}"
    );
}
