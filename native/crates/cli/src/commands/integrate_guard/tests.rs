//! `main` の流れ・出力・3 コマンドの単体テスト。
use super::testing::{ARG_ENV, Once, Scratch, message};
use super::*;
use crate::commands::environment_guard::pyops::sha_hex;
use std::collections::BTreeMap;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

/// 出力を受ける口と、その中身。ファイルは、開いたらすぐに名前を消す。
fn captured() -> (Streams, impl Fn() -> String) {
    use std::os::unix::fs::FileExt;
    static NEXT: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
    let number = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let name = format!("r4m-out-{}-{number}", std::process::id());
    let path = std::env::temp_dir().join(name);
    let mut options = std::fs::File::options();
    let file = options
        .read(true)
        .write(true)
        .create_new(true)
        .open(&path)
        .unwrap();
    std::fs::remove_file(&path).unwrap();
    let held = file.try_clone().unwrap();
    let read = move || {
        let mut raw = vec![0; usize::try_from(held.metadata().unwrap().len()).unwrap()];
        held.read_exact_at(&mut raw, 0).unwrap();
        String::from_utf8(raw).unwrap()
    };
    (Streams::capture(Box::leak(Box::new(file))), read)
}

fn startup(line: &[&str]) -> Startup {
    Startup {
        environ: PythonEnviron::from_process(),
        arg_env: ARG_ENV,
        max_str_digits: 4300,
        docstrings: true,
        child_status_lost: false,
        arguments: line.iter().map(|arg| cps(arg)).collect(),
    }
}

fn run(line: &[&str]) -> std::result::Result<i64, PyException> {
    process::start(
        startup(line),
        &mut Streams::discard([false; 2]),
        Box::new(|startup, streams| main(startup, streams, Hooks::default())),
    )
}

/// `command` に要る引数を全部付けた行。
fn line<'a>(command: &'a str, dir: &'a str, oid: &'a str) -> Vec<&'a str> {
    let rest: &[&str] = match command {
        "merge" => &[
            "--branch=b",
            "--base=b",
            "--repo=h/o/r",
            "--exclude-ere=x",
            "--reviewed-sha",
        ],
        "stage-resolved" | "commit" => &[
            "--branch=b",
            "--base-sha=x",
            "--merge-result=x",
            "--expect-merge-result-sha256=x",
            "--exclude-ere=x",
            "--reviewed-sha",
        ],
        "check" => &[
            "--base-sha=x",
            "--reviewed-sha=x",
            "--exclude-ere=x",
            "--sha",
        ],
        "worktree" => &["--branch=b", "--exclude-ere=x", "--head"],
        _ => &[
            "--base-sha=x",
            "--previous=x",
            "--expect-previous-sha256=x",
            "--reviewed-sha",
        ],
    };
    [&[command, "--dir", dir][..], rest, &[oid]].concat()
}

// Mac は、libc がプロセスの環境の `TZ` を読む。
#[cfg(not(target_os = "macos"))]
#[test]
fn a_broken_time_zone_stops_every_command_before_its_arguments() {
    let dir = Scratch::new();
    // 版 1 の TZif。型の数・時差・略称の 1 バイト目を変える。
    let zone = |types: u32, offset: i32, letter: u8| {
        let mut raw = b"TZif".to_vec();
        raw.extend([0; 16]);
        for count in [0, 0, 0, 0, types, types * 2] {
            raw.extend(count.to_be_bytes());
        }
        for _ in 0..types {
            raw.extend(offset.to_be_bytes());
            raw.extend([0, 0, letter, 0]);
        }
        raw
    };
    let path = dir.0.join("zone");
    for (raw, kind) in [
        (zone(0, 0, 0), "RuntimeError"),
        (zone(1, 172_801, b'A'), "RuntimeError"),
        (zone(1, 0, 0xff), "UnicodeDecodeError"),
    ] {
        std::fs::write(&path, raw).unwrap();
        for command in args::COMMANDS.into_iter().chain(["-h"]) {
            let started = |zone: &[u8]| {
                let mut startup = startup(&[command, "--unknown"]);
                startup.environ.insert(b"TZ", zone);
                process::start(
                    startup,
                    &mut Streams::discard([false; 2]),
                    Box::new(|startup, streams| main(startup, streams, Hooks::default())),
                )
            };
            let error = started(path.as_os_str().as_bytes()).unwrap_err();
            assert_eq!(error.type_name, kind, "{command}");
            // 壊れていなければ、引数の誤りかヘルプまで進む。
            let expected = if command == "-h" { 0 } else { 2 };
            assert_eq!(started(b"UTC0").unwrap(), expected, "{command}");
        }
    }
}

#[test]
fn the_directory_and_the_time_limit_are_checked_before_every_command() {
    let dir = Scratch::new();
    let repo = dir.repo().display().to_string();
    for command in args::COMMANDS {
        assert_eq!(run(&line(command, "/nonexistent", "x")).unwrap(), 2);
        assert_eq!(run(&line(command, "", "x")).unwrap(), 2);
        let list = line(command, "x", "x");
        let list: Vec<&str> = [&[command, "--dir=--"][..], &list[3..]].concat();
        assert_eq!(run(&list).unwrap_err().type_name, "TypeError");
        for (value, code) in [
            ("0", 2),
            ("121", 2),
            ("", 2),
            ("0120", 2),
            ("１", 2),
            ("120", 0),
        ] {
            let mut startup = startup(&line(command, &repo, "x"));
            let name = b"INTEGRATE_GUARD_NET_TIMEOUT";
            startup.environ.insert(name, value.as_bytes());
            let mut streams = Streams::discard([false; 2]);
            let found = main(startup, &mut streams, Hooks::default()).unwrap();
            // 通れば、境界の印(99)か、形の誤り(1)まで進む。
            assert_eq!(found == 2, code == 2, "{command} {value}: {found}");
        }
    }
    assert_eq!(net_timeout(b"007"), Some(7.0));
}

#[test]
fn the_three_later_commands_stop_at_the_boundary_without_children() {
    let dir = Scratch::with_repository();
    let repo = dir.repo().display().to_string();
    let before = tree(&dir.repo());
    for command in ["merge", "stage-resolved", "commit"] {
        let mut startup = startup(&line(command, &repo, "x"));
        // 子を探せない `PATH` でも同じに終わる。
        startup.environ.insert(b"PATH", b"/nonexistent");
        let hooks = Hooks {
            inject: Box::new(NoChildren),
            ..Hooks::default()
        };
        let (mut streams, out) = captured();
        assert_eq!(main(startup, &mut streams, hooks).unwrap(), 99, "{command}");
        assert_eq!(out(), "");
    }
    assert!(tree(&dir.repo()) == before);
}

/// 子の起動の地点を通ったら失敗する。
struct NoChildren;

impl Inject for NoChildren {
    fn at(&mut self, site: &'static str, _: Phase, _: Option<&[u32]>) -> Option<i32> {
        assert!(site != sites::RUN && site != sites::EXCLUDED_PATHS_RUN);
        None
    }
}

/// フォルダの下の全部の名前・権限・時刻・中身。
fn tree(root: &Path) -> BTreeMap<std::path::PathBuf, (std::fs::FileType, u32, i64, Vec<u8>)> {
    use std::os::unix::fs::MetadataExt;
    let mut found = BTreeMap::new();
    let mut waiting = vec![root.to_owned()];
    while let Some(path) = waiting.pop() {
        let info = path.symlink_metadata().unwrap();
        let data = if info.is_file() {
            std::fs::read(&path).unwrap()
        } else {
            Vec::new()
        };
        if info.is_dir() {
            waiting.extend(
                std::fs::read_dir(&path)
                    .unwrap()
                    .map(|item| item.unwrap().path()),
            );
        }
        let shown = (info.file_type(), info.mode(), info.mtime_nsec(), data);
        found.insert(path, shown);
    }
    found
}

const EMPTY_TAIL: &str = r#""changed_paths": [], "untracked": [], "exclude_ere": [], "exclude_globs": [], "added_globs": []}"#;

#[test]
fn the_output_keeps_the_legacy_order_and_defaults() {
    let dir = Scratch::new();
    let (mut streams, out) = captured();
    let mut guard = dir.guard_with(&mut streams);
    // `STATE` は入れた順に依らない。欄の `None` は、`merge_base` だけが上書きする。
    guard.set("head", text_of("h"));
    guard.set("base_sha", text_of("b"));
    guard.set("merge_base", text_of("m"));
    let paths = texts(vec![vec![0xdcff], cps("あ")]);
    let fields = [
        ("problem_paths", paths),
        ("head", PyValue::None),
        ("merge_base", PyValue::None),
    ];
    guard.emit("ok", Some("why"), &fields).unwrap();
    let expected = r#"{"result": "ok", "reason": "why", "base": null, "base_sha": "b", "reviewed_sha": null, "merge_base": null, "head": "h", "overlap": [], "problem_paths": ["\udcff", "\u3042"], "binary_conflicts": [], "index_sha256": null, "#;
    assert_eq!(out(), format!("{expected}{EMPTY_TAIL}\n"));
}

#[test]
fn failures_become_the_legacy_answers() {
    let dir = Scratch::new();
    let error = |name: &str| Failure::Py(PyException::new(name, "x"));
    for name in [
        "OSError",
        "FileNotFoundError",
        "ValueError",
        "UnicodeDecodeError",
        "UnicodeEncodeError",
        "JSONDecodeError",
        "KeyError",
        "IndexError",
    ] {
        let (mut streams, out) = captured();
        let mut guard = dir.guard_with(&mut streams);
        guard.set("head", text_of("h"));
        assert_eq!(report(&mut guard, error(name)).unwrap(), 1, "{name}");
        assert!(out().starts_with(r#"{"result": "error", "reason": null, "base": null"#));
        assert!(out().contains(r#""head": "h""#), "{name}");
    }
    for name in [
        "TypeError",
        "RecursionError",
        "AttributeError",
        "KeyboardInterrupt",
        "TimeoutExpired",
    ] {
        let mut guard = dir.guard();
        let found = report(&mut guard, error(name)).unwrap_err();
        assert_eq!(found.type_name, name);
    }
    let (mut streams, out) = captured();
    let mut guard = dir.guard_with(&mut streams);
    let mut stop = Stop::new(4, "m", "secret-overlap").paths(vec![cps("p")]);
    stop.reason = Some("r");
    assert_eq!(report(&mut guard, stop.into()).unwrap(), 4);
    assert!(out().contains(r#""reason": "r""#) && out().contains(r#""problem_paths": ["p"]"#));
}

#[test]
fn a_failure_while_answering_keeps_the_first_failure() {
    let dir = Scratch::new();
    let mut streams = Streams::discard([true, false]);
    let mut guard = dir.guard_with(&mut streams);
    let cause = PyException::new("OSError", "first");
    let found = report(&mut guard, fail_from("second", cause)).unwrap_err();
    assert_eq!(found.type_name, "AttributeError");
    let stop = found.context.unwrap();
    assert_eq!(
        (stop.type_name.as_str(), stop.explicit_cause),
        ("Stop", true)
    );
    assert_eq!(stop.context.unwrap().type_name, "OSError");
}

#[test]
fn argument_forms_follow_the_legacy_rules() {
    for name in ["a", "a/b", "あ", "-x", "a.b"] {
        assert!(valid_ref_name(&cps(name)), "{name}");
    }
    for name in [
        "", "/a", "a/", "a.", "a..b", "a@{b", "a b", "a~", "a^", "a:", "a?", "a*", "a[", "a\\",
        "a\n", "a\u{7f}",
    ] {
        assert!(!valid_ref_name(&cps(name)), "{name:?}");
    }
    for (length, good) in [(39, false), (40, true), (41, false), (64, true)] {
        assert_eq!(is_oid(&cps(&"a".repeat(length))), good);
    }
    assert!(!is_oid(&cps(&"A".repeat(40))) && !is_oid(&cps(&"１".repeat(40))));
    let parsed = |ere: &str| {
        let items = [
            "check",
            "--dir=d",
            "--sha=1",
            "--reviewed-sha=--",
            "--base-sha=1",
            ere,
        ];
        let items: Vec<Cps> = items.iter().map(|item| cps(item)).collect();
        Args::parse(&items, &ARG_ENV, true).ok().unwrap()
    };
    for ere in [
        "--exclude-ere=",
        "--exclude-ere=--",
        "--exclude-ere=a\nb",
        "--exclude-ere=a\0",
    ] {
        assert_eq!(
            message(check_eres(&parsed(ere))),
            "--exclude-ere の形が不正"
        );
    }
    let args = parsed("--exclude-ere=a");
    assert_eq!(check_eres(&args).unwrap(), [cps("a")]);
    assert_eq!(
        message(check_oids(&args, ["base_sha"])),
        "--base-sha が完全な object ID でない"
    );
    assert_eq!(
        testing::unexpected(check_oids(&args, ["reviewed_sha"])),
        "TypeError"
    );
}

// ---------------------------------------------------------------- 3 コマンド

/// `line` を `repo` で動かす。事前検査と機密指定の子は、`self` の台本で代える。
fn command(
    dir: &Scratch,
    line: &[&str],
    lost: bool,
    inject: Box<dyn Inject + Send>,
) -> (i64, String) {
    let script = "#!/bin/sh\ncase \"$1 $3\" in --print*) printf '<%s>\\n' \"$3\";; *--precheck) ;; *) printf 'new\\000';; esac\n";
    dir.executable("bin/self", script);
    let items: Vec<Cps> = line.iter().map(|item| cps(item)).collect();
    let args = Args::parse(&items, &ARG_ENV, true).ok().unwrap();
    let (mut streams, out) = captured();
    let mut guard = dir.guard_with(&mut streams);
    guard.executable = dir.executable_of("bin/self");
    guard.child_status_lost = lost;
    guard.inject = inject;
    let code = guarded(&mut guard, &args).unwrap();
    (code, out())
}

#[test]
fn a_clean_work_tree_passes_and_a_changed_one_does_not() {
    let dir = Scratch::with_repository();
    let head = dir.git(&["rev-parse", "HEAD"]);
    let repo = dir.repo().display().to_string();
    let line = [
        "worktree",
        "--dir",
        &repo,
        "--branch=work",
        "--head",
        &head,
        "--exclude-ere=secret",
    ];
    let run = |line: &[&str], lost| command(&dir, line, lost, Box::new(Plain));
    let (code, out) = run(&line, false);
    assert_eq!(code, 0, "{out}");
    // 終了値を失った起動では、途中の merge が無いことを確かめられない。
    let (code, out) = run(&line, true);
    assert!(code == 1 && out.contains(r#""result": "error""#), "{out}");

    // 基準の後に増えた未追跡のパス。
    std::fs::write(dir.repo().join("old"), "").unwrap();
    let (code, held) = run(&line, false);
    assert_eq!(code, 0, "{held}");
    let baseline = dir.0.join("baseline");
    std::fs::write(&baseline, &held).unwrap();
    let digest = sha_hex(held.as_bytes());
    let baseline = baseline.display().to_string();
    let based = ["--baseline", &baseline, "--expect-baseline-sha256", &digest];
    let based = [&line[..], &based].concat();
    assert_eq!(run(&based, false).0, 0);
    std::fs::write(dir.repo().join("fresh"), "").unwrap();
    let (code, out) = run(&based, false);
    assert!(
        code == 1 && out.contains(r#""problem_paths": ["fresh"]"#),
        "{out}"
    );
    let allowed = [&based[..], &["--allow-path=fresh"]].concat();
    assert_eq!(run(&allowed, false).0, 0);
    std::fs::remove_file(dir.repo().join("old")).unwrap();
    let (code, out) = run(&allowed, false);
    assert!(
        code == 1 && out.contains(r#""problem_paths": ["old"]"#),
        "{out}"
    );

    std::fs::write(dir.repo().join("source.txt"), "two\n").unwrap();
    let (code, out) = run(&line, false);
    assert!(
        code == 1 && out.contains(r#""problem_paths": ["source.txt"]"#),
        "{out}"
    );
}

#[test]
fn check_accepts_only_a_real_integration() {
    let dir = Scratch::with_repository();
    dir.git(&["branch", "base"]);
    let work = dir.commit(&[("ours", "o\n")]);
    dir.git(&["checkout", "-q", "base"]);
    let base = dir.commit(&[("theirs", "t\n")]);
    dir.git(&["checkout", "-q", "work"]);
    dir.git(&["merge", "-q", "--no-ff", "-m", "m", "base"]);
    let merged = dir.git(&["rev-parse", "HEAD"]);
    let repo = dir.repo().display().to_string();
    let run = |sha: &str| {
        let line = [
            "check",
            "--dir",
            &repo,
            "--sha",
            sha,
            "--reviewed-sha",
            &work,
            "--base-sha",
            &base,
            "--exclude-ere=x",
        ];
        command(&dir, &line, false, Box::new(Plain))
    };
    let (code, out) = run(&merged);
    assert!(
        code == 0 && out.starts_with(r#"{"result": "match""#),
        "{out}"
    );
    let (code, out) = run(&work);
    assert!(
        code == 1 && out.starts_with(r#"{"result": "mismatch""#),
        "{out}"
    );
}

#[test]
fn exclude_appends_and_reports_unknown_contents() {
    let dir = Scratch::with_repository();
    let base = dir.git(&["rev-parse", "HEAD"]);
    let repo = dir.repo().display().to_string();
    let previous = dir.0.join("previous");
    let text = format!(
        r#"{{"reviewed_sha": "{base}", "base_sha": "{base}", "exclude_globs": ["\ud800", "a", "a"], "exclude_ere": ["\u0000"]}}"#
    );
    std::fs::write(&previous, &text).unwrap();
    let (previous, digest) = (previous.display().to_string(), sha_hex(text.as_bytes()));
    let line = [
        "exclude",
        "--dir",
        &repo,
        "--reviewed-sha",
        &base,
        "--base-sha",
        &base,
        "--previous",
        &previous,
        "--expect-previous-sha256",
        &digest,
    ];
    let (code, out) = command(&dir, &line, false, Box::new(Plain));
    assert_eq!(code, 0, "{out}");
    let columns = r#""exclude_ere": ["\u0000", "<new>"], "exclude_globs": ["\ud800", "a", "a", "new"], "added_globs": ["new"]}"#;
    assert!(out.ends_with(&format!("{columns}\n")), "{out}");
    // 後から当たったパスの中身が、どちらの側とも違う。
    dir.commit(&[("<new>", "unknown\n")]);
    let (code, out) = command(&dir, &line, false, Box::new(Plain));
    assert!(
        code == 4 && out.starts_with(r#"{"result": "secret-overlap""#),
        "{out}"
    );
}

#[test]
fn a_failed_write_is_answered_once_more() {
    let dir = Scratch::with_repository();
    let head = dir.git(&["rev-parse", "HEAD"]);
    let repo = dir.repo().display().to_string();
    let line = [
        "worktree",
        "--dir",
        &repo,
        "--branch=work",
        "--head",
        &head,
        "--exclude-ere=x",
    ];
    let once = Once {
        site: sites::EMIT,
        phase: Phase::Before,
        n: 1,
        act: || Some(5),
    };
    let (code, out) = command(&dir, &line, false, Box::new(once));
    assert!(
        code == 1 && out.starts_with(r#"{"result": "error""#),
        "{out}"
    );
    assert_eq!(out.lines().count(), 1);
}

#[test]
fn the_legacy_limits_are_kept() {
    let limits = Limits::LEGACY;
    let seconds = [
        limits.git,
        limits.precheck,
        limits.tool,
        limits.grep,
        limits.net,
    ];
    assert_eq!(seconds, [30.0, 120.0, 30.0, 30.0, 120.0]);
    assert_eq!(
        (limits.json_bytes, limits.file_bytes),
        (16_777_216, 67_108_864)
    );
    assert_eq!(crate::commands::secret_profiles::GIT_TIMEOUT, 10.0);
}
