//! 単体テスト。旧版との比較(`native/ci/check_implementer_choice.py`)で当てられない所と、判定の表・境目を確かめる。
use super::args::{self, Exit};
use super::choice::{Current, Decision, add_approval, judge, timestamp};
use super::hooks::{NoHooks, Point, guarded};
use super::part::{
    OnTimeout, Outcome, Plan, Reap, SAFE_GIT, Unreaped, part_timeout, run, single_line,
};
use super::repo::{MAX_CONFIG_BYTES, MAX_CONFIG_ITEMS, RUNNER_CONFIG_DIRS, probe};
use super::secret_set::probe_answer;
use super::store::{
    Approval, Data, MAX_APPROVALS, MAX_REPOS, PARSE_DEPTH, PARSE_DEPTH_LONG, hex64, is_datetime,
    parse_store, runner_name, stamp_fields,
};
use super::text::lit;
use super::{Stop, files, helper};
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::cell::Cell;
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, Instant};

const LEGACY: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../plugins/dev-workflow/skills/do-task/scripts/implementer-choice.py"
);

/// 自分だけのフォルダ。終わりに、作ったパスだけを消す。
struct Scratch(PathBuf);

impl Scratch {
    fn new() -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let base = fs::canonicalize(std::env::temp_dir()).unwrap();
        loop {
            let number = NEXT.fetch_add(1, Ordering::Relaxed);
            let path = base.join(format!("r4k-unit-{}-{number}", std::process::id()));
            match fs::create_dir(&path) {
                Ok(()) => return Self(path),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {}
                Err(error) => panic!("一時フォルダを作れない: {error}"),
            }
        }
    }

    fn bytes(&self) -> &[u8] {
        self.0.as_os_str().as_bytes()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn message(stop: Stop) -> String {
    match stop {
        Stop::Failure { message, code: 20 } | Stop::Unusable(message) => {
            String::from_utf8(message).unwrap()
        }
        _ => panic!("終了 20 の失敗でない"),
    }
}

// ---------------------------------------------------------------- 判定

const KEY: &str = "/r/.git";

fn approval(repo_id: &str, runner: &str, launch: &str, secret: &str, config: &str) -> Approval {
    Approval::new([
        repo_id,
        runner,
        launch,
        secret,
        config,
        "2026-01-01T00:00:00Z",
    ])
}

fn data(choice: &str, items: Vec<Approval>) -> Data {
    Data {
        choice: choice.to_owned(),
        repos: vec![(lit(KEY), items)],
    }
}

fn decide<'a>(
    data: &Data,
    key: &'a [u32],
    change: impl FnOnce(&mut Current<'a>),
) -> (bool, &'static str) {
    let mut current = Current {
        key,
        repo_id: "7",
        runner: "codex",
        launch: "L",
        secret: "S",
        config: "C",
    };
    change(&mut current);
    let (decision, reason) = judge(data, &current);
    (matches!(decision, Decision::External(_)), reason)
}

#[test]
fn only_the_whole_tuple_becomes_external() {
    let stored = data("codex", vec![approval("7", "codex", "L", "S", "C")]);
    let (key, other) = (lit(KEY), lit("/other/.git"));
    assert_eq!((true, "approved"), decide(&stored, &key, |_| {}));
    assert_eq!((false, "new-project"), decide(&stored, &other, |_| {}));
    assert_eq!(
        (false, "new-project"),
        decide(&stored, &key, |c| c.repo_id = "8")
    );
    assert_eq!(
        (false, "runner-mismatch"),
        decide(&stored, &key, |c| c.runner = "x")
    );
    assert_eq!(
        (false, "launch-changed"),
        decide(&stored, &key, |c| c.launch = "x")
    );
    assert_eq!(
        (false, "runner-config-changed"),
        decide(&stored, &key, |c| c.config = "x")
    );
    assert_eq!(
        (false, "secret-set-changed"),
        decide(&stored, &key, |c| c.secret = "x")
    );
    assert_eq!(
        (false, "secret-set-unknown"),
        decide(&stored, &key, |c| c.secret = "unknown")
    );
    let internal = data("internal", vec![approval("7", "codex", "L", "S", "C")]);
    assert_eq!((false, "saved-internal"), decide(&internal, &key, |_| {}));
}

#[test]
fn parts_of_different_approvals_are_not_joined() {
    let key = lit(KEY);
    // 5 つの値はどれも保存の中にあるが、1 つの承認にはそろっていない。
    let stored = data(
        "codex",
        vec![
            approval("7", "codex", "L", "x", "C"),
            approval("7", "codex", "x", "S", "C"),
            approval("7", "codex", "L", "S", "x"),
            approval("7", "other", "L", "S", "C"),
            approval("8", "codex", "L", "S", "C"),
        ],
    );
    assert_eq!((false, "secret-set-changed"), decide(&stored, &key, |_| {}));
    // `unknown` を値に持つ承認があっても、`external` にしない。
    let stored = data("codex", vec![approval("7", "codex", "L", "unknown", "C")]);
    assert_eq!(
        (false, "secret-set-unknown"),
        decide(&stored, &key, |c| c.secret = "unknown")
    );
}

// ---------------------------------------------------------------- 承認の上限

fn dated(launch: &str, minute: usize) -> Approval {
    let at = format!("2026-01-01T00:{minute:02}:00Z");
    Approval::new(["7", "codex", launch, "S", "C", &at])
}

#[test]
fn the_ninth_approval_drops_the_oldest_one_but_never_the_new_one() {
    let mut repos = vec![(lit(KEY), Vec::new())];
    for index in 0..MAX_APPROVALS {
        add_approval(
            &mut repos,
            &lit(KEY),
            dated(&format!("L{index}"), index + 10),
        );
    }
    assert_eq!(MAX_APPROVALS, repos[0].1.len());
    // 時計が戻っていて、足す承認が最も古くても残す。
    add_approval(&mut repos, &lit(KEY), dated("new", 1));
    let left: Vec<&str> = repos[0]
        .1
        .iter()
        .map(|item| item.get("launch_sha256"))
        .collect();
    assert_eq!(vec!["L1", "L2", "L3", "L4", "L5", "L6", "L7", "new"], left);
    // 同じ組は、時刻だけを直す。
    add_approval(&mut repos, &lit(KEY), dated("L3", 50));
    assert_eq!(MAX_APPROVALS, repos[0].1.len());
    assert_eq!("2026-01-01T00:50:00Z", repos[0].1[2].get("approved_at"));
}

#[test]
fn the_sixty_fifth_key_drops_the_oldest_key_but_never_the_new_one() {
    let mut repos = Vec::new();
    for index in 0..MAX_REPOS {
        // 5 番の鍵だけを、最も古くする。
        let minute = if index == 5 { 1 } else { 30 };
        add_approval(&mut repos, &lit(&format!("/{index}")), dated("L", minute));
    }
    add_approval(&mut repos, &lit("/new"), dated("L", 0));
    assert_eq!(MAX_REPOS, repos.len());
    assert!(!repos.iter().any(|(key, _)| *key == lit("/5")));
    assert_eq!(lit("/new"), repos.last().unwrap().0);
    // 承認が 0 件の鍵は、どの時刻よりも古い。
    repos[9].1.clear();
    let empty = repos[9].0.clone();
    add_approval(&mut repos, &lit("/more"), dated("L", 0));
    assert!(!repos.iter().any(|(key, _)| *key == empty));
}

// ---------------------------------------------------------------- 保存ファイルの値

fn parsed(raw: &str, depth: usize) -> Result<Data, String> {
    parse_store(raw.as_bytes(), 4300, depth).map_err(message)
}

fn nested(open: &str, core: &str, close: &str, count: usize) -> String {
    [&open.repeat(count), core, &close.repeat(count)].concat()
}

#[test]
fn nesting_limits_are_the_ones_measured_on_the_legacy_script() {
    // 最適化しないビルドでは、検査の糸のスタック(2 MiB)に入り切らない(ほかの部品の検査と同じ大きさにする)。
    std::thread::Builder::new()
        .stack_size(256 * 1024 * 1024)
        .spawn(check_nesting_limits)
        .unwrap()
        .join()
        .unwrap();
}

fn check_nesting_limits() {
    let unreadable = Err("保存ファイルが JSON として読めない".to_owned());
    let wrong_keys = Err("保存ファイルの鍵が違う".to_owned());
    for (depth, list, dict) in [(PARSE_DEPTH, 990, 988), (PARSE_DEPTH_LONG, 989, 987)] {
        assert_eq!(wrong_keys, parsed(&nested("[", "", "]", list - 1), depth));
        assert_eq!(unreadable, parsed(&nested("[", "", "]", list), depth));
        assert_eq!(
            wrong_keys,
            parsed(&nested("{\"a\":", "1", "}", dict - 1), depth)
        );
        assert_eq!(
            unreadable,
            parsed(&nested("{\"a\":", "1", "}", dict), depth)
        );
        // 最も内側だけが object でも、object の境目で止まる。
        assert_eq!(unreadable, parsed(&nested("[", "{}", "]", dict - 1), depth));
    }
}

#[test]
fn the_number_of_stored_items_is_limited() {
    let hex = "0".repeat(64);
    let item = format!(
        r#"{{"repo_id":"1","runner":"codex","launch_sha256":"{hex}","secret_set_sha256":"{hex}","runner_config_sha256":"{hex}","approved_at":"2026-01-01T00:00:00Z"}}"#
    );
    let store = |keys: usize, items: usize| {
        let list = vec![item.as_str(); items].join(",");
        let repos: Vec<String> = (0..keys)
            .map(|key| format!(r#""/{key}":[{list}]"#))
            .collect();
        format!(
            r#"{{"schema":1,"choice":"codex","repos":{{{}}}}}"#,
            repos.join(",")
        )
    };
    assert_eq!(
        MAX_REPOS * MAX_APPROVALS,
        parsed(&store(MAX_REPOS, MAX_APPROVALS), PARSE_DEPTH)
            .unwrap()
            .count()
    );
    assert!(parsed(&store(MAX_REPOS + 1, 1), PARSE_DEPTH).is_err());
    assert!(parsed(&store(1, MAX_APPROVALS + 1), PARSE_DEPTH).is_err());
    assert!(
        parsed(
            r#"{"schema":true,"choice":"codex","repos":{}}"#,
            PARSE_DEPTH
        )
        .is_err()
    );
    assert!(
        parsed(
            r#"{"schema":1,"schema":1,"choice":"codex","repos":{}}"#,
            PARSE_DEPTH
        )
        .is_err()
    );
}

#[test]
fn dates_follow_strptime() {
    let good = |text: &str| stamp_fields(text.as_bytes()).is_some_and(is_datetime);
    for text in [
        "0001-01-01T00:00:00Z",
        "9999-12-31T23:59:59Z",
        "2000-02-29T00:00:00Z",
        "2024-02-29T00:00:00Z",
    ] {
        assert!(good(text), "{text}");
    }
    for text in [
        "0000-01-01T00:00:00Z",
        "1900-02-29T00:00:00Z",
        "2023-02-29T00:00:00Z",
        "2026-04-31T00:00:00Z",
        "2026-00-01T00:00:00Z",
        "2026-13-01T00:00:00Z",
        "2026-01-00T00:00:00Z",
        "2026-01-01T24:00:00Z",
        "2026-01-01T00:60:00Z",
        "2026-01-01T00:00:60Z",
        "2026-01-01T00:00:00Z\n",
        "2026-01-01 00:00:00Z",
        "2026-1-01T00:00:00Z",
    ] {
        assert!(!good(text), "{text:?}");
    }
}

#[test]
fn timestamps_are_utc() {
    for (seconds, text) in [
        (0, "1970-01-01T00:00:00Z"),
        (951_782_400, "2000-02-29T00:00:00Z"),
        (951_868_799, "2000-02-29T23:59:59Z"),
        (951_868_800, "2000-03-01T00:00:00Z"),
        (1_798_761_599, "2026-12-31T23:59:59Z"),
        (4_107_542_400, "2100-03-01T00:00:00Z"),
        (-1, "1969-12-31T23:59:59Z"),
    ] {
        assert_eq!(text, timestamp(seconds));
    }
}

#[test]
fn names_and_digests_have_exact_forms() {
    assert!(runner_name(b"codex") && runner_name(b"a") && runner_name(&[b'a'; 32]));
    for name in [
        &b""[..],
        b"internal",
        b"Codex",
        b"1a",
        b"-a",
        b"a_b",
        b"a\n",
        &[b'a'; 33],
    ] {
        assert!(!runner_name(name), "{name:?}");
    }
    assert!(hex64(&[b'f'; 64]));
    for value in [&[b'f'; 63][..], &[b'f'; 65], &[b'F'; 64], &[b'g'; 64]] {
        assert!(!hex64(value));
    }
}

// ---------------------------------------------------------------- 外部 CLI の設定

#[test]
fn the_walk_stops_at_the_item_limit_without_reading_the_rest() {
    let scratch = Scratch::new();
    let config = scratch.0.join(".codex");
    fs::create_dir(&config).unwrap();
    let fill = |from: usize, to: usize| {
        for index in from..to {
            fs::write(config.join(format!("f{index}")), b"").unwrap();
        }
    };
    // フォルダ自身も 1 個に数える。
    fill(1, MAX_CONFIG_ITEMS);
    let (count, result) = probe::walk(scratch.bytes(), &[".codex"]);
    assert!(result.is_ok());
    assert_eq!(MAX_CONFIG_ITEMS, count);
    fill(MAX_CONFIG_ITEMS, MAX_CONFIG_ITEMS + 500);
    let (count, result) = probe::walk(scratch.bytes(), &[".codex"]);
    assert!(message(result.unwrap_err()).contains("2000 個を超える"));
    assert_eq!(
        MAX_CONFIG_ITEMS + 1,
        count,
        "上限を超えた所で読むのを止める"
    );
}

#[test]
fn the_walk_stops_at_the_byte_limit() {
    let scratch = Scratch::new();
    let config = scratch.0.join(".codex");
    fs::create_dir(&config).unwrap();
    let file = fs::File::create(config.join("a")).unwrap();
    file.set_len(MAX_CONFIG_BYTES as u64).unwrap();
    assert!(probe::walk(scratch.bytes(), &[".codex"]).1.is_ok());
    fs::write(config.join("b"), b"x").unwrap();
    let (_, result) = probe::walk(scratch.bytes(), &[".codex"]);
    assert!(message(result.unwrap_err()).contains("16 MiB を超える"));
}

// ---------------------------------------------------------------- 旧版のソースと同じ並び

/// 旧版のソースの `<名前> = ` の後の、閉じる字までの文字列リテラル。
fn legacy_strings(name: &str, close: &str) -> Vec<String> {
    let source = fs::read_to_string(LEGACY).unwrap();
    let start = source.find(&format!("\n{name} = ")).unwrap() + 1;
    let body = &source[start..];
    let body = &body[..body.find(close).unwrap()];
    body.split('"')
        .skip(1)
        .step_by(2)
        .map(str::to_owned)
        .collect()
}

#[test]
fn the_git_options_and_the_runner_list_are_the_legacy_ones() {
    assert_eq!(legacy_strings("SAFE_GIT", "\n)"), SAFE_GIT);
    let ours: Vec<&str> = RUNNER_CONFIG_DIRS
        .iter()
        .flat_map(|(runner, names)| std::iter::once(runner).chain(*names))
        .copied()
        .collect();
    assert_eq!(legacy_strings("RUNNER_CONFIG_DIRS", "}"), ours);
}

// ---------------------------------------------------------------- 子の止め方

fn sleeper() -> std::process::Child {
    Command::new("sleep")
        .arg("60")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .process_group(0)
        .spawn()
        .unwrap()
}

/// 番号を手放す型。複製できる型にすると、この検査はコンパイルできなくなる。
#[test]
fn a_reaped_child_leaves_nothing_to_signal() {
    trait NotClone {
        const CLONE: bool = false;
    }
    impl<T> NotClone for T {}
    struct Probe<T>(std::marker::PhantomData<T>);
    #[allow(dead_code)]
    impl<T: Clone> Probe<T> {
        const CLONE: bool = true;
    }
    const { assert!(!Probe::<Unreaped>::CLONE) };
    const { assert!(Probe::<i32>::CLONE) };

    let mut child = sleeper();
    let pid = i32::try_from(child.id()).unwrap();
    let Ok(Reap::Alive(alive)) = Unreaped::new(pid).reap(false) else {
        panic!("動いている子は、回収されない");
    };
    child.kill().unwrap();
    // 回収の結果は、終了値だけを持ち、信号を送れる値を返さない。
    assert!(matches!(alive.reap(true), Ok(Reap::Exited(-9))));
    // もう子でない番号は、成功とも生きているとも読まない。
    assert!(matches!(Unreaped::new(pid).reap(false), Ok(Reap::Lost)));
}

fn shell(script: &str, limit: Duration, on_timeout: OnTimeout, input: Option<&[u8]>) -> Outcome {
    let mut env = PythonEnviron::default();
    env.insert(b"PATH", b"/usr/bin:/bin");
    let argv = [&b"sh"[..], b"-c", script.as_bytes()].map(<[u8]>::to_vec);
    run(&Plan {
        argv: &argv,
        executable: None,
        env: &env,
        input,
        limit,
        on_timeout,
    })
    .unwrap()
}

#[test]
fn the_limit_covers_both_the_output_and_the_direct_child() {
    let long = Duration::from_secs(30);
    let short = Duration::from_millis(300);
    let group = OnTimeout::GroupThenDrain;
    assert_eq!(
        Outcome::Done(3, b"a".to_vec()),
        shell("printf a; exit 3", long, group, None)
    );
    assert_eq!(
        Outcome::Done(-15, Vec::new()),
        shell("kill -TERM $$", long, group, None)
    );
    assert_eq!(
        Outcome::Done(0, b"abc".to_vec()),
        shell("cat", long, group, Some(b"abc"))
    );
    let began = Instant::now();
    // 出力を閉じて動き続ける子・子が終わった後も出力を持つ孫・群ごと止まる孫。
    assert_eq!(
        Outcome::TimedOut,
        shell("exec >&-; exec sleep 60", short, group, None)
    );
    assert_eq!(
        Outcome::TimedOut,
        shell("sleep 60 & exit 0", short, group, None)
    );
    assert_eq!(
        Outcome::TimedOut,
        shell("sleep 60 & wait", short, group, None)
    );
    // 読まない子へ、パイプに入り切らない本文を渡す。
    let body = vec![b'x'; 1 << 20];
    assert_eq!(
        Outcome::TimedOut,
        shell("exec sleep 60", short, group, Some(&body))
    );
    assert_eq!(
        Outcome::TimedOut,
        shell("exec sleep 60", short, OnTimeout::DirectOnly, None)
    );
    assert!(began.elapsed() < Duration::from_secs(20));
}

#[test]
fn the_part_limit_reads_only_short_positive_integers() {
    let with = |value: Option<&str>| {
        let mut env = PythonEnviron::default();
        if let Some(value) = value {
            env.insert(b"DEV_WORKFLOW_IMPLEMENTER_CHOICE_TIMEOUT", value.as_bytes());
        }
        part_timeout(&env)
    };
    assert_eq!(60, with(None));
    assert_eq!(1, with(Some("1")));
    for value in ["", "0", "-1", "1.5", "a", " 1", "1\n"] {
        assert_eq!(60, with(Some(value)), "{value:?}");
    }
}

#[test]
fn a_single_line_ends_with_its_only_newline() {
    assert!(single_line(b"a\n"));
    for out in [&b""[..], b"a", b"a\nb\n", b"a\n\n"] {
        assert!(!single_line(out), "{out:?}");
    }
}

// ---------------------------------------------------------------- 機密ファイルの集合

#[test]
fn the_grep_probe_accepts_only_nul_separated_answers() {
    for good in [&b".env\0"[..], b"x\0.env\0", b".env\0y\0", b"x\0.env\0y\0"] {
        assert!(probe_answer(good), "{good:?}");
    }
    for bad in [
        &b""[..],
        b"\0",
        b".env",
        b".env\n",
        b"x\0",
        b"x\0.env\0y",
        b".env\0.env\0",
        b"y\0.env\0",
        b".env\0z\0",
        b"\0.env\0",
        b"x\0.env\0y\0\0",
        b"x\n.env\0",
    ] {
        assert!(!probe_answer(bad), "{bad:?}");
    }
}

#[test]
fn the_helper_refuses_option_like_values() {
    let value = |text: &str| helper::is_value(&lit(text));
    assert!(value("/r") && value("-1") && value("-.5") && value("-") && value("-a b"));
    assert!(!value("-x") && !value("--") && !value("--cwd") && !value("--ref=x"));
}

// ---------------------------------------------------------------- 入力と差し込み

#[test]
fn unknown_commands_and_missing_options_are_usage_errors() {
    let parse = |argv: &[&str]| {
        args::parse(
            &argv
                .iter()
                .map(|arg| arg.as_bytes().to_vec())
                .collect::<Vec<_>>(),
        )
    };
    assert!(parse(&["status"]).is_ok());
    assert!(matches!(parse(&["status", "-h"]), Err(Exit::Help(Some(_)))));
    assert!(matches!(parse(&["-h"]), Err(Exit::Help(None))));
    for argv in [
        &[][..],
        &["other"],
        &["record"],
        &["secret-set"],
        &["status", "extra"],
        &["status", "--runner"],
    ] {
        assert!(matches!(parse(argv), Err(Exit::Error { .. })), "{argv:?}");
    }
}

#[test]
fn a_path_with_nul_is_a_value_error() {
    assert!(matches!(
        files::realpath(&NoHooks, b"/x\0"),
        Err(Stop::Named("ValueError"))
    ));
}

#[test]
fn the_product_hooks_run_the_real_operation_once() {
    let calls = Cell::new(0);
    let done = guarded(&NoHooks, Point::Mkdir, || {
        calls.set(calls.get() + 1);
        Ok(())
    });
    assert!(done.is_ok());
    assert_eq!(1, calls.get());
    assert!(Path::new(LEGACY).is_file());
}
