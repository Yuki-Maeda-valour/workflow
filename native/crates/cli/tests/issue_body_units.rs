//! R4J(#498)の単体検査(Python を使わない)。部品の表と折り返しと数の読み方を、旧版と本家 3.10.11 の実測の
//! 固定期待で確かめる。旧版と Rust の全体の比較は、tests/issue_body.rs の `--r4j-compare`(native/ci/check_r4j.py)。
#[path = "../src/commands/issue_body/mod.rs"]
#[allow(dead_code, clippy::duplicate_mod)]
mod issue_body;

#[path = "../src/commands/task_digest/mod.rs"]
// フェンスの判定と本文ダイジェスト(normalize)だけを使う。task-digest の入口の部品は使わない。
// issue_body と同じ resolve_task_dir の bytes.rs・unicode.rs を読み込む(R4A の残りの example と同じ)。
#[allow(dead_code, unused_imports, clippy::duplicate_mod)]
pub mod task_digest_definition;

// 製品の `commands` の形を、検査の入口の中に作る(登録表には載せない)。issue_body は
// `crate::commands::task_digest::normalize` を使う(R4A の残りの candidate_keys と同じ経路)。
mod commands {
    pub use super::task_digest_definition as task_digest;
}

use issue_body::Limits;
use issue_body::args::{self, negative_number, python_int, terminal_columns, wrap};
use issue_body::coerce::{self, Decision};
use issue_body::traceback::frames;
use std::path::PathBuf;
use std::time::Duration;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

fn legacy_lines(relative: &str) -> Vec<String> {
    let text = std::fs::read_to_string(root().join("plugins/dev-workflow/skills").join(relative))
        .expect("旧スクリプトを読めない");
    text.split('\n').map(str::to_owned).collect()
}

/// 旧スクリプトの段は、旧版の行の字面と同じ(標準ライブラリの段は、比較器が本家 3.10.11 の行と照らす)。
#[test]
fn legacy_frames_match_the_legacy_lines() {
    let issue_body = legacy_lines("do-task/scripts/issue-body.py");
    let task_digest = legacy_lines("create-task/scripts/task-digest.py");
    let origin = legacy_lines("ship-task/scripts/origin-repo.py");
    let mut seen = 0;
    for frame in frames::ALL {
        let lines = match frame.file {
            "issue-body.py" => &issue_body,
            "task-digest.py" => &task_digest,
            "origin-repo.py" => &origin,
            "argparse.py" | "json/__init__.py" | "json/decoder.py" | "subprocess.py"
            | "pathlib.py" | "posixpath.py" | "urllib/parse.py" => continue,
            other => panic!("表に無い固定名: {other}"),
        };
        assert_eq!(lines[frame.line as usize - 1], frame.source, "{frame:?}");
        seen += 1;
    }
    assert!(seen >= 4);
}

#[test]
fn frame_table_has_no_duplicates() {
    for (index, frame) in frames::ALL.iter().enumerate() {
        for other in &frames::ALL[index + 1..] {
            assert!(
                (frame.file, frame.line) != (other.file, other.line),
                "{frame:?}"
            );
        }
    }
}

#[test]
fn shown_source_strips_only_leading_indentation() {
    assert_eq!(
        frames::ERROR_EXIT.shown_source(),
        "self.exit(2, _('%(prog)s: error: %(message)s\\n') % args)"
    );
    assert_eq!(frames::MODULE.shown_source(), "sys.exit(main())");
}

/// 説明文は旧版の docstring と同じ。
#[test]
fn doc_is_the_legacy_docstring() {
    let text = std::fs::read_to_string(
        root().join("plugins/dev-workflow/skills/do-task/scripts/issue-body.py"),
    )
    .unwrap();
    let start = text.find("\"\"\"").unwrap() + 3;
    let end = start + text[start..].find("\"\"\"").unwrap();
    assert_eq!(&text[start..end], issue_body::legacy::DOC);
}

/// help の固定期待(本家 3.10.11 で旧版を COLUMNS=<列> で動かした実測)。幅は列 − 2。
const HELP: &[(i64, Option<&str>, &str)] = &[
    (
        80,
        None,
        "usage: issue-body.py [-h]\n                     {preflight,snapshot,update,check-checkboxes,create} ...\n\nGitHub Issue 本文を控え、競合を確かめてから書き換える。 本文の機密検査、公開作成の承認、承認済み設計の値の保持は呼出元の責務。\n取得から書込までを原子的にする API ではない。競合時は再試行も自動統合もしない。\n\npositional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help            show this help message and exit\n",
    ),
    (
        80,
        Some("preflight"),
        "usage: issue-body.py preflight [-h] --dir DIR\n\noptions:\n  -h, --help  show this help message and exit\n  --dir DIR\n",
    ),
    (
        80,
        Some("snapshot"),
        "usage: issue-body.py snapshot [-h] --dir DIR --out OUT --issue ISSUE\n                              --body-out BODY_OUT [--for-execution]\n                              [--approve-body-sha256 APPROVE_BODY_SHA256]\n                              [--edits-since EDITS_SINCE]\n\noptions:\n  -h, --help            show this help message and exit\n  --dir DIR\n  --out OUT\n  --issue ISSUE\n  --body-out BODY_OUT\n  --for-execution\n  --approve-body-sha256 APPROVE_BODY_SHA256\n  --edits-since EDITS_SINCE\n",
    ),
    (
        80,
        Some("update"),
        "usage: issue-body.py update [-h] --dir DIR --body-file BODY_FILE --snapshot\n                            SNAPSHOT --expect-body-sha256 EXPECT_BODY_SHA256\n                            [--security-task] [--approve-public-security]\n                            --issue ISSUE [--checkbox-only]\n                            [--expect-task-digest EXPECT_TASK_DIGEST]\n\noptions:\n  -h, --help            show this help message and exit\n  --dir DIR\n  --body-file BODY_FILE\n  --snapshot SNAPSHOT\n  --expect-body-sha256 EXPECT_BODY_SHA256\n  --security-task\n  --approve-public-security\n  --issue ISSUE\n  --checkbox-only\n  --expect-task-digest EXPECT_TASK_DIGEST\n",
    ),
    (
        80,
        Some("check-checkboxes"),
        "usage: issue-body.py check-checkboxes [-h] --body-file BODY_FILE --snapshot\n                                      SNAPSHOT --expect-body-sha256\n                                      EXPECT_BODY_SHA256\n\noptions:\n  -h, --help            show this help message and exit\n  --body-file BODY_FILE\n  --snapshot SNAPSHOT\n  --expect-body-sha256 EXPECT_BODY_SHA256\n",
    ),
    (
        80,
        Some("create"),
        "usage: issue-body.py create [-h] --dir DIR --out OUT --body-file BODY_FILE\n                            [--security-task] [--approve-public-security]\n                            --title TITLE [--approve-public]\n\noptions:\n  -h, --help            show this help message and exit\n  --dir DIR\n  --out OUT\n  --body-file BODY_FILE\n  --security-task\n  --approve-public-security\n  --title TITLE\n  --approve-public\n",
    ),
    (
        40,
        None,
        "usage: issue-body.py [-h]\n                     {preflight,snapshot,update,check-checkboxes,create}\n                     ...\n\nGitHub Issue 本文を控え、競合を確かめてから書き換える。\n本文の機密検査、公開作成の承認、承認済み設計の値の保持は呼出元の責務。\n取得から書込までを原子的にする API\nではない。競合時は再試行も自動統合もしない。\n\npositional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help      show this help\n                  message and exit\n",
    ),
    (
        20,
        None,
        "usage: issue-body.py\n       [-h]\n       {preflight,snapshot,update,check-checkboxes,create}\n       ...\n\nGitHub Issue 本文を控え\n、競合を確かめてから書き換える。 本\n文の機密検査、公開作成の承認、承認済\nみ設計の値の保持は呼出元の責務。\n取得から書込までを原子的にする\nAPI ではない。競合時は再試行も自\n動統合もしない。\n\npositional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help\n    show this help\n    message and\n    exit\n",
    ),
    (
        10,
        None,
        "usage: issue-body.py\n       [-h]\n       {preflight,snapshot,update,check-checkboxes,create}\n       ...\n\nGitHub\nIssue 本文を控え\n、競合を確かめてから書\nき換える。 本文の機密\n検査、公開作成の承認、\n承認済み設計の値の保持\nは呼出元の責務。 取得\nから書込までを原子的に\nする API ではない\n。競合時は再試行も自動\n統合もしない。\n\npositional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help\n    show this\n    help\n    message and\n    exit\n",
    ),
    (
        1,
        None,
        "usage: issue-body.py\n       [-h]\n       {preflight,snapshot,update,check-checkboxes,create}\n       ...\n\nGitHub\nIssue 本文を控え\n、競合を確かめてから書\nき換える。 本文の機密\n検査、公開作成の承認、\n承認済み設計の値の保持\nは呼出元の責務。 取得\nから書込までを原子的に\nする API ではない\n。競合時は再試行も自動\n統合もしない。\n\npositional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help\n    show this\n    help\n    message and\n    exit\n",
    ),
    (
        20,
        Some("snapshot"),
        "usage: issue-body.py snapshot\n       [-h] --dir\n       DIR --out\n       OUT --issue\n       ISSUE\n       --body-out\n       BODY_OUT\n       [--for-execution]\n       [--approve-body-sha256 APPROVE_BODY_SHA256]\n       [--edits-since EDITS_SINCE]\n\noptions:\n  -h, --help\n    show this help\n    message and\n    exit\n  --dir DIR\n  --out OUT\n  --issue ISSUE\n  --body-out BODY_OUT\n  --for-execution\n  --approve-body-sha256 APPROVE_BODY_SHA256\n  --edits-since EDITS_SINCE\n",
    ),
    (
        1,
        Some("create"),
        "usage: issue-body.py create\n       [-h]\n       --dir\n       DIR\n       --out\n       OUT\n       --body-file\n       BODY_FILE\n       [--security-task]\n       [--approve-public-security]\n       --title\n       TITLE\n       [--approve-public]\n\noptions:\n  -h, --help\n    show this\n    help\n    message and\n    exit\n  --dir DIR\n  --out OUT\n  --body-file BODY_FILE\n  --security-task\n  --approve-public-security\n  --title TITLE\n  --approve-public\n",
    ),
    (
        200,
        Some("update"),
        "usage: issue-body.py update [-h] --dir DIR --body-file BODY_FILE --snapshot SNAPSHOT --expect-body-sha256 EXPECT_BODY_SHA256 [--security-task] [--approve-public-security] --issue ISSUE\n                            [--checkbox-only] [--expect-task-digest EXPECT_TASK_DIGEST]\n\noptions:\n  -h, --help            show this help message and exit\n  --dir DIR\n  --body-file BODY_FILE\n  --snapshot SNAPSHOT\n  --expect-body-sha256 EXPECT_BODY_SHA256\n  --security-task\n  --approve-public-security\n  --issue ISSUE\n  --checkbox-only\n  --expect-task-digest EXPECT_TASK_DIGEST\n",
    ),
    (
        60,
        Some("check-checkboxes"),
        "usage: issue-body.py check-checkboxes [-h] --body-file\n                                      BODY_FILE --snapshot\n                                      SNAPSHOT\n                                      --expect-body-sha256\n                                      EXPECT_BODY_SHA256\n\noptions:\n  -h, --help            show this help message and exit\n  --body-file BODY_FILE\n  --snapshot SNAPSHOT\n  --expect-body-sha256 EXPECT_BODY_SHA256\n",
    ),
];

#[test]
fn help_matches_the_measured_legacy_help() {
    for &(columns, command, expected) in HELP {
        let got = args::format_help_for(command, columns - 2, Some(issue_body::legacy::DOC));
        assert_eq!(got, expected, "COLUMNS={columns} {command:?}");
    }
}

#[test]
fn usage_is_the_first_part_of_help() {
    for &(columns, command, expected) in HELP {
        let usage = args::format_usage_for(command, columns - 2);
        let head = expected.split("\n\n").next().unwrap();
        assert_eq!(usage, format!("{head}\n"), "COLUMNS={columns} {command:?}");
    }
}

#[test]
fn help_without_docstring_drops_the_description() {
    let got = args::format_help_for(None, 78, None);
    assert_eq!(
        got,
        "usage: issue-body.py [-h]\n                     {preflight,snapshot,update,check-checkboxes,create} ...\n\n\
positional arguments:\n  {preflight,snapshot,update,check-checkboxes,create}\n\noptions:\n  -h, --help            show this help message and exit\n"
    );
}

/// 折り返す文に `-` が無い(語の分け方を空白だけで写した前提)。
#[test]
fn wrapped_texts_have_no_hyphen() {
    assert!(!issue_body::legacy::DOC.contains('-'));
    assert!(!"show this help message and exit".contains('-'));
}

#[test]
fn textwrap_breaks_long_words_and_drops_spaces() {
    assert_eq!(
        wrap("show this help message and exit", 11),
        ["show this", "help", "message and", "exit"]
    );
    assert_eq!(wrap("abcdefghijklmnop", 11), ["abcdefghijk", "lmnop"]);
    assert_eq!(wrap("ab cdefghijklmnopq", 11), ["ab cdefghij", "klmnopq"]);
    // 長い語の中の `-` の後で切る(_handle_long_word)。
    assert_eq!(wrap("abcd-efghijklmn", 11), ["abcd-", "efghijklmn"]);
}

fn cps(text: &str) -> Vec<u32> {
    text.chars().map(u32::from).collect()
}

/// `int(str)` の実測(本家 3.10.11)。
#[test]
fn python_int_matches_measured_cases() {
    let cases: &[(&str, Option<i64>)] = &[
        ("_5", None),
        ("5_", None),
        ("5__0", None),
        ("5_0", Some(50)),
        (" 5 ", Some(5)),
        ("+_5", None),
        ("+5", Some(5)),
        ("-5", Some(-5)),
        ("\u{665}", Some(5)),
        ("5\x1c", None),
        ("\x1c5", None),
        ("\u{3000}5", Some(5)),
        ("5\u{3000}", Some(5)),
        ("0x10", None),
        ("007", Some(7)),
        ("\x0b5\u{3000}", Some(5)),
        ("\u{85}5", Some(5)),
        ("\u{a0}5", Some(5)),
        (" ", None),
        ("", None),
        ("+", None),
        ("5 _", None),
        ("1e2", None),
        ("5.0", None),
        ("\u{2028} 5", Some(5)),
        ("00", Some(0)),
        ("-0", Some(0)),
        ("+-5", None),
        ("5\x00", None),
        ("\x7f5", None),
        ("- 5", None),
    ];
    for &(text, expected) in cases {
        assert_eq!(python_int(&cps(text), 4300), expected, "{text:?}");
    }
    assert_eq!(python_int(&cps(&"1".repeat(4301)), 4300), None);
    assert_eq!(python_int(&cps(&"1".repeat(4300)), 4300), Some(1 << 40));
    assert_eq!(python_int(&cps(&"1".repeat(641)), 640), None);
    assert_eq!(python_int(&cps(&"1".repeat(641)), 0), Some(1 << 40));
    assert_eq!(
        python_int(&cps(&format!("{}_1", "1".repeat(640))), 640),
        None
    );
    assert_eq!(
        python_int(&cps(&format!("{}_1", "1".repeat(639))), 640),
        Some(1 << 40)
    );
}

#[test]
fn terminal_columns_falls_back_to_the_terminal_then_80() {
    assert_eq!(terminal_columns(Some(b"50"), 4300, Some(100)), 50);
    assert_eq!(terminal_columns(Some(b"0"), 4300, Some(100)), 100);
    assert_eq!(terminal_columns(Some(b"-3"), 4300, None), 80);
    // 端末が 0 列と答えたら 0(shutil は fallback を使わない)。
    assert_eq!(terminal_columns(Some(b"x"), 4300, Some(0)), 0);
    assert_eq!(terminal_columns(None, 4300, None), 80);
    assert_eq!(
        terminal_columns(Some("\u{3000}40".as_bytes()), 4300, None),
        40
    );
}

#[test]
fn negative_number_matcher() {
    for yes in ["-1", "-5\n", "-1.5", "-.5", "-\u{661}", "-12"] {
        assert!(negative_number(yes.as_bytes()), "{yes:?}");
    }
    for no in [
        "-", "-x", "--1", "-1.", "-1\n\n", "-1.5.2", "1", "-1e2", "- 1",
    ] {
        assert!(!negative_number(no.as_bytes()), "{no:?}");
    }
}

#[test]
fn test_limits_accept_only_short_positive_values() {
    let ok = |value: &str, gh: f64, ssh: f64| {
        assert_eq!(
            Limits::from_test_value(value.as_bytes()),
            Some(Limits {
                gh: Duration::from_secs_f64(gh),
                ssh: Duration::from_secs_f64(ssh)
            }),
            "{value}"
        );
    };
    ok("1.5,0.8", 1.5, 0.8);
    ok("59.999,9.999", 59.999, 9.999);
    ok("0.001,0.001", 0.001, 0.001);
    for bad in [
        "0,1",
        "0.000,1",
        "1,0",
        "007,1",
        "60,1",
        "1,10",
        "12345678901234567890,1",
        "1",
        "1,2,3",
        "",
        "1.2345,1",
        "1.,1",
        ".5,1",
        "+1,1",
        " 1,1",
        "1,1 ",
        "01,1",
        "1e1,1",
        "inf,1",
        "nan,1",
        "-1,1",
    ] {
        assert_eq!(Limits::from_test_value(bad.as_bytes()), None, "{bad:?}");
    }
    assert_eq!(Limits::from_test_value(b"\xff,1"), None);
}

#[test]
fn coercion_decisions_follow_the_copied_rules() {
    let keep = |warn_c_locale| Decision::Keep { warn_c_locale };
    let attempt = |warn| Decision::Try { warn };
    for linux in [true, false] {
        assert_eq!(coerce::decide(Some(b"0"), None, None, linux), keep(false));
        assert_eq!(
            coerce::decide(Some(b"0"), Some(b"C"), None, linux),
            keep(false)
        );
        assert_eq!(coerce::decide(None, None, None, linux), attempt(false));
        assert_eq!(
            coerce::decide(Some(b"warn"), None, Some(b"C"), linux),
            attempt(true)
        );
        assert_eq!(
            coerce::decide(Some(b"1"), None, Some(b"C"), linux),
            attempt(false)
        );
        assert_eq!(
            coerce::decide(Some(b"warn"), Some(b"C"), None, linux),
            keep(true)
        );
        assert_eq!(coerce::decide(None, Some(b"C"), None, linux), keep(false));
        assert_eq!(
            coerce::decide(Some(b"warn"), Some(b"C.UTF-8"), None, linux),
            keep(false)
        );
        assert_eq!(
            coerce::decide(Some(b"warn"), None, Some(b"C.UTF-8"), linux),
            keep(false)
        );
    }
    assert_eq!(
        coerce::decide(Some(b"warn"), Some(b"POSIX"), None, true),
        keep(true)
    );
    assert_eq!(
        coerce::decide(Some(b"warn"), Some(b"POSIX"), None, false),
        keep(false)
    );
    assert_eq!(
        coerce::decide(Some(b"warn"), None, Some(b"POSIX"), true),
        attempt(true)
    );
    assert_eq!(
        coerce::decide(Some(b"warn"), None, Some(b"POSIX"), false),
        keep(false)
    );
}

#[test]
fn coercion_warning_texts() {
    assert_eq!(
        coerce::coercion_warning(b"C.UTF-8"),
        b"Python detected LC_CTYPE=C: LC_CTYPE coerced to C.UTF-8 (set another locale or PYTHONCOERCECLOCALE=0 \
to disable this locale coercion behavior).\n"
    );
    assert!(coerce::C_LOCALE_WARNING.ends_with(b"is recommended.\n"));
}

/// `str.isspace()` は Unicode 13.0.0 で 29 字(本家 3.10.11 で数えた)。
#[test]
fn unicode_space_has_29_characters() {
    let count = (0..0x110000u32)
        .filter(|&code| issue_body::unicode_space(code))
        .count();
    assert_eq!(count, 29);
}

/// `--選択肢=--` は `_get_values` が `--` を除いて `[]` になり、型 `positive` を通らない(後勝ちもそのまま)。
#[test]
fn double_dash_value_becomes_an_empty_list() {
    use issue_body::args::{Value, parse_args};
    use issue_body::pyio::Py;
    let parse = |argv: &[&str]| {
        let mut py = Py {
            stdout: None,
            stderr: None,
            err: None,
        };
        let argv: Vec<Vec<u8>> = argv.iter().map(|a| a.as_bytes().to_vec()).collect();
        parse_args(&mut py, &argv, None, 4300, 78)
    };
    let all = [
        "snapshot",
        "--dir=--",
        "--out",
        "o",
        "--issue=--",
        "--body-out",
        "b",
    ];
    let namespace = parse(&all).unwrap();
    assert_eq!(namespace.get("issue"), &Value::EmptyList);
    assert_eq!(namespace.get("dir"), &Value::EmptyList);
    assert_eq!(namespace.get("out"), &Value::Text(b"o".to_vec()));
    let later = parse(&[
        "snapshot",
        "--issue=--",
        "--issue",
        "3",
        "--dir",
        "d",
        "--out",
        "o",
        "--body-out",
        "b",
    ])
    .unwrap();
    assert_eq!(later.get("issue"), &Value::Int(b"3".to_vec()));
    let earlier = parse(&[
        "snapshot",
        "--issue",
        "3",
        "--issue=--",
        "--dir",
        "d",
        "--out",
        "o",
        "--body-out",
        "b",
    ])
    .unwrap();
    assert_eq!(earlier.get("issue"), &Value::EmptyList);
}

#[test]
fn int_limit_message_is_the_measured_text() {
    assert_eq!(
        args::int_limit_message(4300, 4301),
        "Exceeds the limit (4300) for integer string conversion: value has 4301 digits; use sys.set_int_max_str_digits() to increase the limit"
    );
}

// ---------------------------------------------------------------- 単位 2

/// 本家 3.10.11 で作った固定期待(native/fixtures/r4j/values.json。比較器が作り直して一致を確かめる)。
fn values() -> serde_json::Value {
    let path = root().join("native/fixtures/r4j/values.json");
    serde_json::from_slice(&std::fs::read(path).expect("固定期待を読めない"))
        .expect("固定期待が JSON でない")
}

fn codes(value: &serde_json::Value) -> Vec<u32> {
    value
        .as_array()
        .expect("符号位置の列")
        .iter()
        .map(|code| code.as_u64().expect("符号位置") as u32)
        .collect()
}

#[test]
fn fixture_is_from_upstream_3_10_11() {
    let values = values();
    assert_eq!(values["python"], "3.10.11");
    assert_eq!(values["unidata_version"], "13.0.0");
}

#[test]
fn character_tables_match_python() {
    use issue_body::r4a::chars;
    use issue_body::values;
    let fixture = values();
    let all = 0..0x110000u32;
    let spaces: Vec<u32> = all
        .clone()
        .filter(|&c| issue_body::unicode_space(c))
        .collect();
    assert_eq!(spaces, codes(&fixture["isspace"]));
    assert_eq!(
        all.clone()
            .filter(|&c| chars::is_space(c))
            .collect::<Vec<_>>(),
        spaces
    );
    assert_eq!(values::LINE_BREAKS.to_vec(), codes(&fixture["splitlines"]));
    assert_eq!(
        values::NFKC_NETLOC_SEPARATORS.to_vec(),
        codes(&fixture["nfkc_netloc"])
    );
    assert_eq!(
        values::NON_ASCII_LOWER_TO_ASCII.to_vec(),
        codes(&fixture["lower_ascii"])
    );
    let mut printable = vec![false; 0x110000];
    for range in fixture["printable"].as_array().unwrap() {
        let pair = codes(range);
        for code in pair[0]..=pair[1] {
            printable[code as usize] = true;
        }
    }
    for code in all.clone() {
        let inside = printable[code as usize];
        assert_eq!(issue_body::printable(code), inside, "{code:#x}");
        assert_eq!(chars::is_printable(code), inside, "{code:#x}");
    }
    let mut decimals = std::collections::HashMap::new();
    for pair in fixture["decimal"].as_array().unwrap() {
        let pair = codes(pair);
        decimals.insert(pair[0], pair[1]);
    }
    for code in all {
        let want = decimals.get(&code).copied();
        assert_eq!(issue_body::decimal(code).map(u32::from), want, "{code:#x}");
        if !(0xd800..=0xdfff).contains(&code) {
            assert_eq!(chars::decimal_value(code), want, "{code:#x}");
        }
    }
}

#[test]
fn edit_time_matches_python() {
    use issue_body::r4a::json::PyJson;
    use issue_body::values::edit_time;
    for case in values()["edit_time"].as_array().unwrap() {
        let text = codes(&case[0]);
        let got = edit_time(&PyJson::String(text.clone())).map(|t| {
            vec![
                t.year,
                t.month,
                t.day,
                t.hour,
                t.minute,
                t.second,
                t.microsecond,
            ]
        });
        let want = case[1].as_array().map(|_| codes(&case[1]));
        assert_eq!(got, want, "{text:?}");
    }
    // 文字列でない値は読めない。
    assert_eq!(edit_time(&PyJson::Null), None);
}

#[test]
fn patterns_match_python() {
    use issue_body::values::{is_edit_time_text, is_login, is_repo, is_sha};
    for case in values()["patterns"].as_array().unwrap() {
        let text = codes(&case[0]);
        assert_eq!(is_repo(&text), case[1].as_bool().unwrap(), "REPO {text:?}");
        assert_eq!(is_sha(&text), case[2].as_bool().unwrap(), "SHA {text:?}");
        assert_eq!(
            is_login(&text),
            case[3].as_bool().unwrap(),
            "LOGIN {text:?}"
        );
        assert_eq!(
            is_edit_time_text(&text),
            case[4].as_bool().unwrap(),
            "EDIT_TIME {text:?}"
        );
    }
}

#[test]
fn checkbox_pattern_matches_python() {
    use issue_body::values::checkbox;
    for case in values()["checkbox"].as_array().unwrap() {
        let line = codes(&case[0]);
        let want = case[1].as_array().map(|pair| {
            (
                pair[0].as_u64().unwrap() as usize,
                pair[1].as_u64().unwrap() as u32,
            )
        });
        assert_eq!(checkbox(&line), want, "{line:?}");
    }
}

#[test]
fn splitlines_matches_python() {
    use issue_body::values::splitlines;
    for case in values()["splitlines_cases"].as_array().unwrap() {
        let text = codes(&case[0]);
        let keep: Vec<Vec<u32>> = case[1].as_array().unwrap().iter().map(codes).collect();
        let drop: Vec<Vec<u32>> = case[2].as_array().unwrap().iter().map(codes).collect();
        assert_eq!(splitlines(&text, true), keep, "{text:?}");
        assert_eq!(splitlines(&text, false), drop, "{text:?}");
    }
}

#[test]
fn python_equality_matches_python() {
    use issue_body::r4a::json::{JsonPolicy, loads_text};
    use issue_body::values::{from_str, py_eq};
    for case in values()["eq"].as_array().unwrap() {
        let parse = |text: &serde_json::Value| {
            loads_text(&from_str(text.as_str().unwrap()), JsonPolicy::default()).unwrap()
        };
        let (a, b) = (parse(&case[0]), parse(&case[1]));
        assert_eq!(py_eq(&a, &b, false), case[2].as_bool().unwrap(), "{case}");
        assert_eq!(py_eq(&a, &b, true), case[3].as_bool().unwrap(), "{case}");
    }
}

#[test]
fn open_containers_skips_strings_and_closed_containers() {
    use issue_body::pyjson::open_containers;
    use issue_body::values::from_str;
    let count = |text: &str| open_containers(&from_str(text), text.chars().count());
    assert_eq!(count("{\"a\": [[]], \"b\": ["), 2);
    assert_eq!(count("{\"s\": \"a\\\"[{\", \"b\": ["), 2);
    assert_eq!(count("{\"s\": \"\\\\\", \"b\": ["), 2);
    assert_eq!(count("[1 "), 1);
    // 位置の字は数えない。
    let text = from_str("[[1 [");
    assert_eq!(open_containers(&text, 4), 2);
}

/// 上限の近くの読取りの誤りは、r = L − c が 0・1・2 のときだけ RecursionError になる(本家 3.10.11 の実測)。
#[test]
fn near_limit_errors_become_recursion_errors() {
    use issue_body::pyjson::{LoadsError, loads};
    use issue_body::values::from_str;
    let depth = 990;
    let text = |c: usize| from_str(&format!("{{\"a\": {}1 2", "[".repeat(c - 1)));
    let kind = |c: usize| match loads(&text(c), depth, 4300) {
        Err(LoadsError::Recursion(frames, exception)) => {
            format!("{}:{}", frames.len(), exception.value)
        }
        Err(LoadsError::Value(raised)) => format!("value:{}", raised.0[0].exception.type_name),
        Ok(_) => "ok".to_owned(),
    };
    assert_eq!(kind(987), "value:json.decoder.JSONDecodeError");
    assert_eq!(
        kind(988),
        "4:maximum recursion depth exceeded while calling a Python object"
    );
    assert_eq!(kind(989), "3:maximum recursion depth exceeded");
    assert_eq!(
        kind(990),
        "3:maximum recursion depth exceeded while calling a Python object"
    );
    let value = |c: usize| from_str(&format!("{{\"a\": {}x", "[".repeat(c - 1)));
    assert!(matches!(
        loads(&value(990), depth, 4300),
        Err(LoadsError::Value(_))
    ));
}

#[test]
fn check_checkboxes_counts_and_rejects() {
    use issue_body::checkbox::check_checkboxes;
    use issue_body::values::from_str;
    let body = from_str("- [X] a\n- [ ] b\n```\n- [ ] c\n```\n");
    let after = from_str("- [X] a\n- [x] b\n```\n- [ ] c\n```\n");
    let counts = check_checkboxes(&body, &after, &[]).unwrap();
    assert_eq!(
        (counts.changed, counts.total, counts.complete_before),
        (1, 2, 1)
    );
    let inside = from_str("- [X] a\n- [ ] b\n```\n- [x] c\n```\n");
    assert!(check_checkboxes(&body, &inside, &[]).is_err());
    let unclosed = from_str("```\n");
    let error = check_checkboxes(&unclosed, &unclosed, &[]).unwrap_err();
    assert_eq!(
        error.catch,
        issue_body::errors::Catch::Issue("閉じていないコードフェンスがある".to_owned())
    );
}

#[test]
fn encode_and_decode_error_messages() {
    use issue_body::errors::{utf8_decode_error, utf8_encode_error};
    assert_eq!(
        utf8_decode_error(b"\xff").unwrap().value,
        "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"
    );
    assert_eq!(
        utf8_decode_error(b"ab\xe3\x81").unwrap().value,
        "'utf-8' codec can't decode bytes in position 2-3: unexpected end of data"
    );
    assert_eq!(
        utf8_decode_error(b"\xe3\x81x").unwrap().value,
        "'utf-8' codec can't decode bytes in position 0-1: invalid continuation byte"
    );
    assert_eq!(
        utf8_decode_error(b"\xed\xa0\x80").unwrap().value,
        "'utf-8' codec can't decode byte 0xed in position 0: invalid continuation byte"
    );
    assert_eq!(utf8_decode_error(b"ok"), None);
    let text = [u32::from(b'a'), 0xd800, 0xdc00];
    assert_eq!(
        utf8_encode_error(&text, 1, 2).value,
        "'utf-8' codec can't encode character '\\ud800' in position 1: surrogates not allowed"
    );
    assert_eq!(
        utf8_encode_error(&text, 1, 3).value,
        "'utf-8' codec can't encode characters in position 1-2: surrogates not allowed"
    );
}

/// 「維持する動作」4 の表の 4 つの場所ごとに、入れ子の上限と上限+1(配列・辞書・定数)。
#[test]
fn json_depth_limits_per_site() {
    use issue_body::pyjson::{
        FETCH_DEPTH, LoadsError, PERMISSION_DEPTH, PREFLIGHT_PERMISSION_DEPTH, SNAPSHOT_DEPTH,
        loads,
    };
    use issue_body::values::from_str;
    let sites = [
        ("preflight の permission", PREFLIGHT_PERMISSION_DEPTH, 991),
        ("update・create の permission", PERMISSION_DEPTH, 990),
        ("fetch の gh の応答", FETCH_DEPTH, 990),
        ("read_snapshot", SNAPSHOT_DEPTH, 990),
    ];
    let recursion = |text: &str, depth: usize| -> Option<String> {
        match loads(&from_str(text), depth, 4300) {
            Err(LoadsError::Recursion(_, exception)) => Some(exception.value),
            _ => None,
        }
    };
    for (name, depth, expected) in sites {
        assert_eq!(depth, expected, "{name}");
        let arrays = |total: usize| {
            format!(
                "{{\"a\": {}{}}}",
                "[".repeat(total - 1),
                "]".repeat(total - 1)
            )
        };
        let dicts = |total: usize| format!("{}1{}", "{\"a\": ".repeat(total), "}".repeat(total));
        let constant = |open: usize| {
            format!(
                "{{\"a\": {}NaN{}}}",
                "[".repeat(open - 1),
                "]".repeat(open - 1)
            )
        };
        assert_eq!(recursion(&arrays(depth), depth), None, "{name}");
        assert_eq!(
            recursion(&arrays(depth + 1), depth).as_deref(),
            Some(
                "maximum recursion depth exceeded while decoding a JSON array from a unicode string"
            ),
            "{name}"
        );
        assert_eq!(recursion(&dicts(depth), depth), None, "{name}");
        assert_eq!(
            recursion(&dicts(depth + 1), depth).as_deref(),
            Some(
                "maximum recursion depth exceeded while decoding a JSON object from a unicode string"
            ),
            "{name}"
        );
        assert_eq!(
            recursion(&constant(depth), depth).as_deref(),
            Some("maximum recursion depth exceeded while calling a Python object"),
            "{name}"
        );
        assert_eq!(recursion(&constant(depth - 1), depth), None, "{name}");
    }
}

/// 単体検査のスレッド(2 MiB のスタック)でも、上限の近くの入れ子を読める。
#[test]
fn deep_json_fits_a_test_thread_stack() {
    use issue_body::pyjson::loads;
    use issue_body::values::from_str;
    let text = from_str(&format!(
        "{{\"a\": {}{}}}",
        "[".repeat(990),
        "]".repeat(990)
    ));
    let handle = std::thread::Builder::new()
        .stack_size(2 * 1024 * 1024)
        .spawn(move || loads(&text, 991, 4300).is_ok())
        .unwrap();
    assert!(handle.join().unwrap());
}

/// 孤立 surrogate を含む本文でも panic せず、U+FFFD に替えた本文と同じ判定になる(呼出元では raw_sha が先に止める)。
#[test]
fn check_checkboxes_does_not_panic_on_lone_surrogates() {
    use issue_body::checkbox::{check_checkboxes, fence_text};
    use issue_body::values::from_str;
    assert_eq!(fence_text(&[0x60, 0xd800, 0x41]), "`\u{fffd}A");
    let with = |text: &str| -> Vec<u32> {
        text.chars()
            .map(|c| {
                if c == '\u{fffd}' {
                    0xd800
                } else {
                    u32::from(c)
                }
            })
            .collect()
    };
    for (before, after) in [
        (
            "```\u{fffd}\n- [ ] a\n```\n- [ ] b\u{fffd}\n",
            "```\u{fffd}\n- [ ] a\n```\n- [x] b\u{fffd}\n",
        ),
        ("\u{fffd}```\n- [ ] a\n", "\u{fffd}```\n- [x] a\n"),
        ("```\n- [ ] a\n```\u{fffd}\n", "```\n- [ ] a\n```\u{fffd}\n"),
    ] {
        let replaced = check_checkboxes(&from_str(before), &from_str(after), &[]);
        let surrogate = check_checkboxes(&with(before), &with(after), &[]);
        assert_eq!(
            replaced.map_err(|e| e.catch),
            surrogate.map_err(|e| e.catch),
            "{before:?}"
        );
    }
}

// ---------------------------------------------------------------- 単位 3

/// 旧 `origin-repo.py` の `parse` と同じ結果(固定期待は本家 3.10.11 で旧 `parse` を呼んだもの)。
#[test]
fn origin_parse_matches_the_legacy_parse() {
    use issue_body::origin::{Form, parse};
    let values = values();
    let table = values["origin_parse"].as_array().expect("origin_parse");
    assert!(table.len() >= 40);
    let mut matched = 0;
    for item in table {
        let url = codes(&item[0]);
        let ours = parse(&url).map(|found| {
            let form = match found.form {
                Form::Https => "https",
                Form::Ssh => "ssh",
                Form::Scp => "scp",
            };
            serde_json::json!([form, found.user, found.host, found.owner, found.repo])
        });
        assert_eq!(
            ours.unwrap_or(serde_json::Value::Null),
            item[1],
            "{:?}",
            item[0]
        );
        matched += usize::from(!item[1].is_null());
    }
    // 空振りしていない: 読める形と読めない形の両方がある。
    assert!(matched >= 10 && matched + 10 <= table.len(), "{matched}");
}

/// 旧 `ssh_is_github` の `ssh -G` の出力の確かめと同じ真偽(固定期待は、旧版の `subprocess.run` を差し替えて
/// `ssh_is_github()` を呼んだもの)。
#[test]
fn ssh_settings_match_the_legacy_check() {
    use issue_body::origin::ssh_settings_trusted;
    let values = values();
    let table = values["ssh_settings"].as_array().expect("ssh_settings");
    let mut trusted = 0;
    for item in table {
        let expected = item[1].as_bool().expect("真偽");
        assert_eq!(
            ssh_settings_trusted(&codes(&item[0])),
            expected,
            "{:?}",
            item[0]
        );
        trusted += usize::from(expected);
    }
    assert!(trusted >= 5 && trusted + 5 <= table.len(), "{trusted}");
}

/// `TimeoutExpired` の文の秒(旧版の写しの字面: 整数は int、ほかは float の str)。
#[test]
fn timeout_text_is_the_python_number() {
    use issue_body::subprocess::Timeout;
    let text = |seconds: f64| {
        Timeout {
            limit: Duration::from_secs_f64(seconds),
        }
        .text()
    };
    assert_eq!(text(60.0), "60");
    assert_eq!(text(2.0), "2");
    assert_eq!(text(1.5), "1.5");
    assert_eq!(text(0.25), "0.25");
    assert_eq!(text(59.999), "59.999");
    assert_eq!(text(0.001), "0.001");
    assert_eq!(text(0.1), "0.1");
}
