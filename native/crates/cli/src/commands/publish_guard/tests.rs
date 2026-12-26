//! publish_guard の単体検査(Python を使わない。固定期待と照らす)。
//! 固定期待 `native/fixtures/r4n/help.json` は、比較器 `native/ci/check_r4n.py` が本家 3.10.11 で作り直して照らす。
use super::args::{self, Exit, Value};
use super::fault::{self, Method, Rule, Target};
use super::text::lit;
use super::traceback::{Cause, ErrorOrigin};
use super::*;

#[test]
fn pyio_is_the_r4u_copy_with_only_the_raw_write_replaced() {
    let original = include_str!("../check_links/pyio.rs");
    let copy = include_str!("pyio.rs");
    let from = "        match os::write(fd, data) {\n";
    let to = "        match super::fault::write(fd, data) {\n";
    assert_eq!(original.matches(from).count(), 1);
    assert_eq!(original.replacen(from, to, 1), copy);
}

#[test]
fn test_limits_follow_the_documented_form() {
    let ok = Limits::parse_test(b"1,2.5,0.001,9.999").unwrap();
    assert_eq!(ok.git, Duration::from_secs(1));
    assert_eq!(ok.gh, Duration::from_millis(2500));
    assert_eq!(ok.ssh, Duration::from_millis(1));
    assert_eq!(ok.digest_git, Duration::from_millis(9999));
    assert!(Limits::parse_test(b"29.999,29.999,9.999,9.999").is_some());
    for bad in [
        "",
        "1,1,1",
        "1,1,1,1,1",
        "0,1,1,1",
        "0.000,1,1,1",
        "007,1,1,1",
        "1.,1,1,1",
        ".5,1,1,1",
        "1.2345,1,1,1",
        "30,1,1,1",
        "1,30,1,1",
        "1,1,10,1",
        "1,1,1,10",
        "12345678901234567890,1,1,1",
        "-1,1,1,1",
        "+1,1,1,1",
        "1 ,1,1,1",
        "1e1,1,1,1",
        "１,1,1,1",
    ] {
        assert_eq!(Limits::parse_test(bad.as_bytes()), None, "{bad:?}");
    }
    assert!(!TEST_LIMITS_MESSAGE.contains('\n'));
}

#[test]
fn fault_rules_follow_the_documented_form() {
    assert_eq!(
        fault::parse(b"write1:budget:0,read:pause:2"),
        Some(vec![
            Rule {
                target: Target::Write1,
                method: Method::Budget,
                count: 0
            },
            Rule {
                target: Target::Read,
                method: Method::Pause,
                count: 2
            },
        ])
    );
    for good in [
        "write2:cut-first:1",
        "write2:short-fail:30",
        "read:eio:1",
        "read:change:3",
        "fstat:eio:1",
    ] {
        assert!(fault::parse(good.as_bytes()).is_some(), "{good:?}");
    }
    for bad in [
        "",
        "write1",
        "write1:budget",
        "write1:budget:1:2",
        "write3:budget:1",
        "read:budget:1",
        "write1:eio:1",
        "fstat:change:1",
        "write1:cut-first:0",
        "read:eio:0",
        "write1:budget:01",
        "write1:budget:-1",
        "write1:budget:1,write1:cut-first:2",
        "write1:budget:1,",
    ] {
        assert_eq!(fault::parse(bad.as_bytes()), None, "{bad:?}");
    }
    assert!(!fault::MESSAGE.contains('\n'));
}

fn parse(args: &[&str]) -> Result<args::Namespace, Exit> {
    let argv: Vec<_> = args.iter().map(|arg| lit(arg)).collect();
    args::parse(&argv)
}

fn error_text(result: Result<args::Namespace, Exit>) -> (String, ErrorOrigin, Option<Cause>) {
    match result {
        Err(Exit::Error {
            message,
            origin,
            argument,
        }) => (text::to_string(&message), origin, argument),
        other => panic!("{other:?}"),
    }
}

#[test]
fn argparse_errors_match_the_measured_texts() {
    let cases: &[(&[&str], &str, ErrorOrigin, Option<Cause>)] = &[
        (
            &[],
            "the following arguments are required: --dir, --sha, --branch, --config-digest",
            ErrorOrigin::Required,
            None,
        ),
        (
            &[
                "--dir",
                "d",
                "--sha",
                "s",
                "--branch",
                "b",
                "--config-digest",
                "c",
                "--zzz",
            ],
            "unrecognized arguments: --zzz",
            ErrorOrigin::Extra,
            None,
        ),
        (
            &[
                "--dir",
                "d",
                "--sha",
                "s",
                "--branch",
                "b",
                "--config-digest",
                "c",
                "-d",
                "x",
            ],
            "unrecognized arguments: -d x",
            ErrorOrigin::Extra,
            None,
        ),
        (
            &[
                "--dir",
                "d",
                "--sha",
                "s",
                "--branch",
                "b",
                "--config-digest",
                "c",
                "--",
            ],
            "unrecognized arguments: --",
            ErrorOrigin::Extra,
            None,
        ),
        (
            &["--p"],
            "ambiguous option: --p could match --push-only, --push-url-digest",
            ErrorOrigin::Ambiguous,
            None,
        ),
        (
            &["--push"],
            "ambiguous option: --push could match --push-only, --push-url-digest",
            ErrorOrigin::Ambiguous,
            None,
        ),
        (
            &["--s"],
            "ambiguous option: --s could match --sha, --set-upstream",
            ErrorOrigin::Ambiguous,
            None,
        ),
        (
            &["--push-only=1"],
            "argument --push-only: ignored explicit argument '1'",
            ErrorOrigin::Argument,
            Some(Cause::ExplicitLong),
        ),
        (
            &["--dir"],
            "argument --dir: expected one argument",
            ErrorOrigin::Argument,
            Some(Cause::ExpectedOne),
        ),
        (
            &["--sha", "-x"],
            "argument --sha: expected one argument",
            ErrorOrigin::Argument,
            Some(Cause::ExpectedOne),
        ),
        (
            &["--title", "-ab"],
            "argument --title: expected one argument",
            ErrorOrigin::Argument,
            Some(Cause::ExpectedOne),
        ),
        (
            &["--dir", "-h"],
            "argument --dir: expected one argument",
            ErrorOrigin::Argument,
            Some(Cause::ExpectedOne),
        ),
        (
            &["--title", "-h b"],
            "argument --title: expected one argument",
            ErrorOrigin::Argument,
            Some(Cause::ExpectedOne),
        ),
        (
            &["-hb"],
            "argument -h/--help: ignored explicit argument 'b'",
            ErrorOrigin::Argument,
            Some(Cause::ExplicitBundled),
        ),
        (
            &["-h=x"],
            "argument -h/--help: ignored explicit argument 'x'",
            ErrorOrigin::Argument,
            Some(Cause::ExplicitBundled),
        ),
        (
            &["--help=x"],
            "argument -h/--help: ignored explicit argument 'x'",
            ErrorOrigin::Argument,
            Some(Cause::ExplicitLong),
        ),
    ];
    for (args, message, origin, cause) in cases {
        assert_eq!(
            error_text(parse(args)),
            ((*message).to_owned(), *origin, *cause),
            "{args:?}"
        );
    }
}

#[test]
fn argparse_accepts_the_measured_forms() {
    let ns = parse(&[
        "--di", "d", "--conf", "c", "--sh=X", "--branch", "b", "--branch", "b2", "--title", "-a b",
        "--gh", "-", "--repo", "-1", "--base=",
    ])
    .unwrap();
    assert_eq!(ns.dir, Some(Value::Str(lit("d"))));
    assert_eq!(ns.config_digest, Some(Value::Str(lit("c"))));
    assert_eq!(ns.sha, Some(Value::Str(lit("X"))));
    assert_eq!(ns.branch, Some(Value::Str(lit("b2"))));
    assert_eq!(ns.title, Some(Value::Str(lit("-a b"))));
    assert_eq!(ns.gh, Some(Value::Str(lit("-"))));
    assert_eq!(ns.repo, Some(Value::Str(lit("-1"))));
    assert_eq!(ns.base, Some(Value::Str(lit(""))));
    let ns = parse(&[
        "--dir=--",
        "--sha",
        "s",
        "--branch",
        "b",
        "--config-digest",
        "c",
        "--set-up",
        "--push-only",
    ])
    .unwrap();
    assert_eq!(ns.dir, Some(Value::EmptyList));
    assert!(ns.set_upstream && ns.push_only);
    assert_eq!(ns.gh, Some(Value::Str(lit("gh"))));
    assert_eq!(parse(&["--zzz", "-h"]), Err(Exit::Help));
    assert_eq!(parse(&["-hh"]), Err(Exit::Help));
}

#[derive(serde::Deserialize)]
struct HelpFixture {
    widths: Vec<i128>,
    help: std::collections::BTreeMap<String, String>,
    help_nodoc: std::collections::BTreeMap<String, String>,
    usage: std::collections::BTreeMap<String, String>,
}

#[test]
fn help_and_usage_match_the_fixture_at_every_width() {
    let fixture: HelpFixture =
        serde_json::from_str(include_str!("../../../../../fixtures/r4n/help.json")).unwrap();
    assert!(fixture.widths.len() >= 40);
    for width in fixture.widths {
        let key = width.to_string();
        assert_eq!(
            help::help(width, Some(legacy::DOC)),
            fixture.help[&key],
            "{width}"
        );
        assert_eq!(help::help(width, None), fixture.help_nodoc[&key], "{width}");
        assert_eq!(help::usage(width), fixture.usage[&key], "{width}");
    }
}

#[test]
fn stderr_escapes_surrogates_and_repr_follows_python() {
    assert_eq!(
        text::encode_stderr(&text::decode_os(b"a\xffb\xc3\xa9")),
        b"a\\udcffb\xc3\xa9"
    );
    assert_eq!(repr(b"a\xff'"), "\"a\\udcff'\"");
}
