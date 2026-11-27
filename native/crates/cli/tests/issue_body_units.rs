//! R4J(#498)の単体検査(Python を使わない)。部品の表と折り返しと数の読み方を、旧版と本家 3.10.11 の実測の
//! 固定期待で確かめる。旧版と Rust の全体の比較は、tests/issue_body.rs の `--r4j-compare`(native/ci/check_r4j.py)。
#[path = "../src/commands/issue_body/mod.rs"]
#[allow(dead_code)]
mod issue_body;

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
    let mut seen = 0;
    for frame in frames::ALL {
        let lines = match frame.file {
            "issue-body.py" => &issue_body,
            "argparse.py" => continue,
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
