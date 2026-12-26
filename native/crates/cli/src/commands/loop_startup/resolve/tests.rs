//! 起動先の解決と保存の単体テスト。固定期待は、本家 CPython 3.10.11 で旧スクリプトの関数を動かした実測値。
use super::*;
use crate::loop_startup::faults::{Effect, FaultSystem, Op, Phase, Plan, Rule};
use crate::loop_startup::system::RealSystem;
use crate::loop_startup::test_support::{Scratch, rendered};
use crate::r4g_support::MonotonicClock;
use std::os::unix::ffi::OsStrExt;

const ENV: Env = Env {
    max_str_digits: 4300,
};

fn real() -> RealSystem {
    RealSystem::new(Box::new(MonotonicClock::default()))
}

fn faulty(rules: Vec<Rule>) -> FaultSystem<RealSystem> {
    FaultSystem::new(real(), Plan { rules })
}

fn rule(op: Op, suffix: Option<&[u8]>, nth: usize, phase: Phase, effects: Vec<Effect>) -> Rule {
    Rule {
        op,
        suffix: suffix.map(<[u8]>::to_vec),
        nth,
        phase,
        effects,
    }
}

fn last_line(exc: &Exc) -> String {
    rendered(exc).lines().last().unwrap().to_owned()
}

fn frames(exc: &Exc) -> Vec<(&'static str, u32)> {
    exc.frames.iter().map(|f| (f.function, f.line)).collect()
}

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).unwrap())
        .collect()
}

/// `pointer_path` の固定期待(raw・base・prefix → 結果か `Stop`)。
const POINTER_PATHS: &[(&str, &str, &str, &str, &str)] = &[
    (
        "6769746469723a202e2e2f780a",
        "/a/b",
        "6769746469723a20",
        "ok",
        "2f612f78",
    ),
    (
        "6769746469723a202f782f2f792f2e2e2f7a0d0a0d0a",
        "/a/b",
        "6769746469723a20",
        "ok",
        "2f782f7a",
    ),
    (
        "6769746469723a200a",
        "/a",
        "6769746469723a20",
        "stop",
        "Git 管理先の指定形式を確認できない",
    ),
    (
        "78",
        "/a",
        "6769746469723a20",
        "stop",
        "Git 管理先の指定形式を確認できない",
    ),
    (
        "6769746469723a20610062",
        "/a",
        "6769746469723a20",
        "stop",
        "Git 管理先の指定形式を確認できない",
    ),
    (
        "6769746469723a20610a62",
        "/a",
        "6769746469723a20",
        "stop",
        "Git 管理先の指定形式を確認できない",
    ),
    ("2e2e2f2e2e2f63", "/a/b/c", "", "ok", "2f612f63"),
    ("2f2f78", "/a", "", "ok", "2f2f78"),
    ("2f2f2f782f2e2f79", "/a", "", "ok", "2f782f79"),
    ("782f2e2e", "/a", "", "ok", "2f61"),
    ("2f", "/a", "", "ok", "2f"),
    ("2e2e", "/", "", "ok", "2f"),
    ("6164ff6d", "/a", "", "ok", "2f612f6164ff6d"),
    (
        "0d0a",
        "/a",
        "",
        "stop",
        "Git 管理先の指定形式を確認できない",
    ),
    ("610d", "/a", "", "ok", "2f612f61"),
    ("2e", "/a/b", "", "ok", "2f612f62"),
];

#[test]
fn pointer_path_matches_python() {
    for (raw, base, prefix, kind, want) in POINTER_PATHS {
        let got = pointer_path(&mut real(), &hex(raw), base.as_bytes(), &hex(prefix));
        match (*kind, got) {
            ("ok", Ok(path)) => assert_eq!(path, hex(want), "{raw}"),
            ("stop", Err(error)) => {
                assert!(last_line(&error).ends_with(want), "{raw}");
                assert!(
                    frames(&error)[0].1 == 122 || frames(&error)[0].1 == 126,
                    "{raw}"
                );
            }
            (kind, other) => panic!("{raw}: {kind} のはずが {other:?}"),
        }
    }
}

#[test]
fn the_binding_path_and_state_id_are_sha256_of_the_raw_bytes() {
    assert_eq!(
        binding_path(b"/x/y", b"/state"),
        b"/state/.repo-bind-62b0ea75ac8650ff40024c2d01a4950c1d06776886fd360855d6442cb92ff14b.json"
    );
    assert_eq!(
        sha256_hex(b"/x/y"),
        "62b0ea75ac8650ff40024c2d01a4950c1d06776886fd360855d6442cb92ff14b"
    );
    // 非 UTF-8 のバイトも、`os.fsencode` と同じ生のバイトで計算する。
    assert_eq!(sha256_hex(b"\xff").len(), 64);
}

fn sample() -> Resolved {
    let dir = Some(vec![66306, 5, 16877]);
    Resolved {
        input: b"/r/\xc3\xa9/\xf0\x9f\x98\x80/\xff\"\\\n".to_vec(),
        top: b"/r/\xc3\xa9/\xf0\x9f\x98\x80/\xff\"\\\n".to_vec(),
        repo_admin: b"/r/\xc3\xa9/\xf0\x9f\x98\x80/\xff\"\\\n/.git".to_vec(),
        common: b"/r/\xc3\xa9/\xf0\x9f\x98\x80/\xff\"\\\n/.git".to_vec(),
        state_id: "0123456789abcdef".to_owned(),
        state_path: b"/s/0123456789abcdef".to_vec(),
        state_exists: false,
        inflight: "absent",
        stop_mark: "absent",
        locked: false,
        management: Management {
            dotgit: dir.clone(),
            admin: dir,
            commondir: None,
            common: Some(vec![66306, 7, 33204, 9, 1_700_000_000_000_000_001, -5]),
        },
        state_identity: None,
        binding_path: b"/s/.repo-bind-x.json".to_vec(),
        bound: false,
        management_sha256: "21b687cc4894cd484d55801c80c0d1c53cbd2753e8d255ab764dfffd0ad5424e"
            .to_owned(),
    }
}

/// 保存ファイルのバイト列は、`json.dumps(…, ensure_ascii=True)` と同じ(`\uXXXX` は小文字・BMP の外はサロゲートの対・非 UTF-8 は `\udcXX`)。
#[test]
fn the_saved_bytes_match_json_dumps() {
    let saved = sample().saved_bytes(ENV, 3).unwrap();
    assert_eq!(
        String::from_utf8(saved).unwrap(),
        "{\"schema\": 2, \"input\": \"/r/\\u00e9/\\ud83d\\ude00/\\udcff\\\"\\\\\\n\", \"top\": \"/r/\\u00e9/\\ud83d\\ude00/\\udcff\\\"\\\\\\n\", \"repo_admin\": \"/r/\\u00e9/\\ud83d\\ude00/\\udcff\\\"\\\\\\n/.git\", \"common\": \"/r/\\u00e9/\\ud83d\\ude00/\\udcff\\\"\\\\\\n/.git\", \"management\": {\"dotgit\": [66306, 5, 16877], \"admin\": [66306, 5, 16877], \"commondir\": null, \"common\": [66306, 7, 33204, 9, 1700000000000000001, -5]}, \"state_root\": {\"path\": \"/s/0123456789abcdef\", \"identity\": null}}\n"
    );
}

#[test]
fn the_result_json_has_the_legacy_key_order_and_scalars() {
    let json = sample().to_json(ENV, 2).unwrap();
    let text: String = json.iter().map(|c| char::from_u32(*c).unwrap()).collect();
    assert!(text.starts_with("{\"input\": \"/r/\\u00e9/"), "{text}");
    let keys: Vec<&str> = [
        "input",
        "top",
        "repo_admin",
        "common",
        "state_id",
        "state_path",
        "state_exists",
        "markers",
        "locked",
        "management",
        "state_root",
        "binding_path",
        "bound",
        "management_sha256",
    ]
    .to_vec();
    let mut at = 0;
    for key in keys {
        let found = text[at..]
            .find(&format!("\"{key}\": "))
            .unwrap_or_else(|| panic!("{key}"));
        at += found + key.len();
    }
    assert!(text.contains(
        "\"markers\": {\"inflight\": \"absent\", \"stop_mark\": \"absent\"}, \"locked\": false"
    ));
    assert!(text.ends_with("\"bound\": false, \"management_sha256\": \"21b687cc4894cd484d55801c80c0d1c53cbd2753e8d255ab764dfffd0ad5424e\"}"));
}

#[test]
fn stamp_uses_three_values_for_directories_and_six_for_the_rest() {
    use dev_workflow_platform::r4g::fs::Stat;
    let make = |mode: u32| Stat {
        dev: -2,
        ino: 7,
        mode,
        nlink: 1,
        uid: 0,
        gid: 0,
        rdev: 0,
        size: 9,
        blksize: 4096,
        atime_ns: 0,
        mtime_ns: 11,
        ctime_ns: 12,
    };
    assert_eq!(stamp(&None), None);
    assert_eq!(stamp(&Some(make(0o040755))), Some(vec![-2, 7, 0o040755]));
    assert_eq!(
        stamp(&Some(make(0o100644))),
        Some(vec![-2, 7, 0o100644, 9, 11, 12])
    );
    assert_eq!(kind(&None), "absent");
    assert_eq!(kind(&Some(make(0o040755))), "directory");
    assert_eq!(kind(&Some(make(0o100644))), "file");
    assert_eq!(kind(&Some(make(0o120777))), "unsafe");
}

/// 保存ファイルの形の確かめ。`2.0` は通り、`true` と `"2"` は不正。
#[test]
fn the_saved_record_is_validated_like_python() {
    let parse = |text: &str| {
        let value = pyjson::loads_bytes(text.as_bytes(), Hooks::None, PyCtx::new(4)).unwrap();
        validate(&value).map(|_| ()).map_err(|e| last_line(&e))
    };
    let body = |schema: &str| {
        format!(
            "{{\"schema\": {schema}, \"input\": \"/a\", \"top\": \"/a\", \"repo_admin\": \"/a\", \"common\": \"/a\", \"management\": {{}}}}"
        )
    };
    assert!(parse(&body("2")).is_ok());
    assert!(parse(&body("2.0")).is_ok());
    for bad in ["true", "\"2\"", "3", "null", "[2]", "2.5", "1e0"] {
        assert_eq!(
            parse(&body(bad)),
            Err("__main__.Stop: 保存した起動先の対応が不正。前の状態を人が確認する".to_owned()),
            "{bad}"
        );
    }
    assert!(parse("[]").is_err());
    assert_eq!(
        parse(
            "{\"schema\": 2, \"input\": \"a\", \"top\": \"a\", \"repo_admin\": \"a\", \"common\": \"a\"}"
        ),
        Err("__main__.Stop: 保存した管理入口の状態が無い".to_owned())
    );
    assert!(parse("{\"schema\": 2, \"input\": 1, \"top\": \"a\", \"repo_admin\": \"a\", \"common\": \"a\", \"management\": {}}").is_err());
    // `management` が辞書でなければ、「状態が無い」の方。
    assert!(parse("{\"schema\": 2, \"input\": \"a\", \"top\": \"a\", \"repo_admin\": \"a\", \"common\": \"a\", \"management\": []}").is_err());
}

fn worktree(scratch: &Scratch) -> (Vec<u8>, Vec<u8>) {
    std::fs::create_dir_all(scratch.path("r/.git/objects")).unwrap();
    std::fs::create_dir_all(scratch.path("r/.git/refs")).unwrap();
    std::fs::write(scratch.path("r/.git/HEAD"), "x").unwrap();
    std::fs::create_dir_all(scratch.path("state")).unwrap();
    (
        scratch.path("r").as_os_str().as_bytes().to_vec(),
        scratch.path("state").as_os_str().as_bytes().to_vec(),
    )
}

/// バイト列のパス。
fn p(bytes: &[u8]) -> &std::path::Path {
    std::path::Path::new(std::ffi::OsStr::from_bytes(bytes))
}

fn args(repo: &[u8], state: &[u8]) -> (PathArg, PathArg) {
    (PathArg::Text(repo.to_vec()), PathArg::Text(state.to_vec()))
}

fn expectation(result: &Resolved) -> Expectation {
    Expectation {
        top: PathArg::Text(result.top.clone()),
        repo_admin: PathArg::Text(result.repo_admin.clone()),
        common: PathArg::Text(result.common.clone()),
        management_sha256: PathArg::Text(result.management_sha256.clone().into_bytes()),
    }
}

/// 保存ファイルの JSON の入れ子の深さ。`resolve` では容器 992 段まで通り 993 段で止まり、`--bind` では 991 段まで通り 992 段で止まる。
#[test]
fn the_json_nesting_boundary_is_992_for_resolve_and_991_for_bind() {
    crate::environment_guard::testing::with_big_stack(|| {
        let scratch = Scratch::new("res-depth");
        let (repo, state) = worktree(&scratch);
        let (repo_arg, state_arg) = args(&repo, &state);
        let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
        let expected = expectation(&first);
        let mut binding = std::fs::read_dir(p(&state)).unwrap().count();
        assert_eq!(binding, 0);
        // 保存ファイルを置く(`bind` で作る)。
        bind(&mut real(), &repo_arg, &state_arg, &expected, ENV, 3).unwrap();
        binding = std::fs::read_dir(p(&state)).unwrap().count();
        assert_eq!(binding, 1);
        let file = std::fs::read_dir(p(&state))
            .unwrap()
            .next()
            .unwrap()
            .unwrap()
            .path();
        let deep = |n: usize| [vec![b'['; n], vec![b']'; n]].concat();
        let verdict = |n: usize, binding_call: bool| {
            std::fs::write(&file, deep(n)).unwrap();
            let result = if binding_call {
                bind(&mut real(), &repo_arg, &state_arg, &expected, ENV, 3).map(|_| ())
            } else {
                resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).map(|_| ())
            };
            last_line(&result.unwrap_err())
        };
        let invalid = "__main__.Stop: 保存した起動先の対応が不正。前の状態を人が確認する";
        let unreadable = "__main__.Stop: 保存した起動先の対応を読めない。前の状態を人が確認する";
        assert_eq!(verdict(992, false), invalid);
        assert_eq!(verdict(993, false), unreadable);
        assert_eq!(verdict(991, true), invalid);
        assert_eq!(verdict(992, true), unreadable);
    });
}

#[test]
fn big_integers_follow_the_digit_limit_of_the_environment() {
    let scratch = Scratch::new("res-digits");
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    bind(
        &mut real(),
        &repo_arg,
        &state_arg,
        &expectation(&first),
        ENV,
        3,
    )
    .unwrap();
    let file = std::fs::read_dir(p(&state))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let body = |digits: usize| format!("{{\"schema\": {}}}", "9".repeat(digits)).into_bytes();
    for (limit, digits, readable) in [
        (4300usize, 4300usize, true),
        (4300, 4301, false),
        (0, 5000, true),
        (5000, 5000, true),
        (5000, 5001, false),
    ] {
        std::fs::write(&file, body(digits)).unwrap();
        let error = resolve(
            &mut real(),
            &repo_arg,
            &state_arg,
            Env {
                max_str_digits: limit,
            },
            3,
        )
        .unwrap_err();
        let text = last_line(&error);
        // 読めれば「不正」(`schema` が 2 でない)、桁の上限を超えれば「読めない」。
        assert_eq!(
            text.ends_with("不正。前の状態を人が確認する"),
            readable,
            "{limit} {digits} {text}"
        );
    }
}

#[test]
fn the_saved_file_is_created_exclusively_with_mode_0600_and_never_rewritten() {
    use std::os::unix::fs::PermissionsExt;
    let scratch = Scratch::new("res-save");
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    assert!(!first.bound);
    let expected = expectation(&first);
    let bound = bind(&mut real(), &repo_arg, &state_arg, &expected, ENV, 3).unwrap();
    assert!(bound.bound);
    let file = std::fs::read_dir(p(&state))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let before = std::fs::read(&file).unwrap();
    assert_eq!(
        std::fs::metadata(&file).unwrap().permissions().mode() & 0o7777,
        0o600 & !0o022 | 0o600 & 0o022
    );
    assert!(before.ends_with(b"}\n"));
    // 保存済みなら書かない(中身のバイト列が同じ)。
    let again = bind(&mut real(), &repo_arg, &state_arg, &expected, ENV, 3).unwrap();
    assert!(again.bound);
    assert_eq!(std::fs::read(&file).unwrap(), before);
    // 期待が 1 つでも違えば、書かずに止まる。
    let scratch2 = Scratch::new("res-save2");
    let (repo2, state2) = worktree(&scratch2);
    let (repo_arg2, state_arg2) = args(&repo2, &state2);
    let mut wrong = expectation(&resolve(&mut real(), &repo_arg2, &state_arg2, ENV, 3).unwrap());
    wrong.common = PathArg::EmptyList;
    let error = bind(&mut real(), &repo_arg2, &state_arg2, &wrong, ENV, 3).unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: Git 検証後に起動先が変わった"
    );
    assert_eq!(std::fs::read_dir(p(&state2)).unwrap().count(), 0);
}

/// 保存の途中で止まったときに残る物(書く前の `check` は何も残さず、`write` の刻みと失敗は 0 バイトか途中まで、後の失敗は全部)。
#[test]
fn what_remains_when_the_save_stops_depends_on_where_it_stops() {
    let run = |rules: Vec<Rule>| {
        let scratch = Scratch::new("res-remain");
        let (repo, state) = worktree(&scratch);
        let (repo_arg, state_arg) = args(&repo, &state);
        let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
        let mut system = faulty(rules);
        let error = bind(
            &mut system,
            &repo_arg,
            &state_arg,
            &expectation(&first),
            ENV,
            3,
        )
        .unwrap_err();
        let files: Vec<_> = std::fs::read_dir(p(&state)).unwrap().flatten().collect();
        let size = files.first().map(|f| f.metadata().unwrap().len());
        (last_line(&error), frames(&error), size)
    };
    // 作成の失敗(`EEXIST`・`EACCES` など)は、何も残さず `OSError`(283 行)。
    let (line, frames_, size) = run(vec![rule(
        Op::Open,
        Some(b".json"),
        1,
        Phase::Before,
        vec![Effect::Fail { errno: 13 }],
    )]);
    assert!(line.starts_with("PermissionError: [Errno 13]"), "{line}");
    assert_eq!(frames_[0], ("bind", 283));
    assert_eq!(size, None);
    // `write` の失敗は、0 バイトの保存ファイルが残る。
    let (line, frames_, size) = run(vec![rule(
        Op::Write,
        None,
        1,
        Phase::Before,
        vec![Effect::Fail { errno: 28 }],
    )]);
    assert!(line.contains("No space left on device"), "{line}");
    assert_eq!(frames_[0], ("bind", 288));
    assert_eq!(size, Some(0));
    // 0 バイトを返す `write` は「保存できない」(290 行)。
    let (line, frames_, size) = run(vec![rule(
        Op::Write,
        None,
        1,
        Phase::Before,
        vec![Effect::Partial { bytes: 0 }],
    )]);
    assert_eq!(line, "__main__.Stop: 起動先の対応を保存できない");
    assert_eq!(frames_[0], ("bind", 290));
    assert_eq!(size, Some(0));
    // `fsync` の失敗は、全部を書いた保存ファイルが残る(ファイルの `fsync` は 292 行、親フォルダの `fsync` は 295 行)。
    let (line, frames_, size) = run(vec![rule(
        Op::Fsync,
        None,
        1,
        Phase::Before,
        vec![Effect::Fail { errno: 5 }],
    )]);
    assert!(line.contains("Input/output error"), "{line}");
    assert_eq!(frames_[0], ("bind", 292));
    assert!(size.unwrap() > 300);
    let (_, frames_, size) = run(vec![rule(
        Op::Fsync,
        None,
        2,
        Phase::Before,
        vec![Effect::Fail { errno: 5 }],
    )]);
    assert_eq!(frames_[0], ("bind", 295));
    assert!(size.unwrap() > 300);
}

/// 部分書き込みで `write` が何度も要ると、1 回ごとに刻みが進み、513 回目で止まる(途中までの保存ファイルが残る)。
#[test]
fn many_partial_writes_exhaust_the_budget_and_leave_a_partial_file() {
    // 保存ファイルが 512 バイトより十分に大きくなるよう、パスを長くする。
    let scratch = Scratch::new(&"p".repeat(120));
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    let mut rules = Vec::new();
    // 1 バイトずつ書く。最初の呼出しの前に 2 回目以降も同じ規則にしたいので、規則を並べる。
    for nth in 1..=600 {
        rules.push(rule(
            Op::Write,
            None,
            nth,
            Phase::Before,
            vec![Effect::Partial { bytes: 1 }],
        ));
    }
    let mut system = faulty(rules);
    let error = bind(
        &mut system,
        &repo_arg,
        &state_arg,
        &expectation(&first),
        ENV,
        3,
    )
    .unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 起動前の管理パス検査が上限を超えた"
    );
    assert_eq!(frames(&error)[..2], [("tick", 46), ("bind", 287)]);
    let file = std::fs::read_dir(p(&state))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    let size = std::fs::metadata(&file).unwrap().len();
    // 作った時点までの刻み(ディレクトリ k 段 + `check` k 回)を除いた残りの回数だけ、1 バイトずつ書けた。
    assert!(size > 0 && size < 600, "{size}");
}

/// `lstat` と `open` の間に、通常ファイル(`lock`・`.git` のファイル)を FIFO へ差し替えても、`O_NONBLOCK` で待たずに「変わった」と止まる。
#[test]
fn a_regular_file_swapped_for_a_fifo_does_not_hang() {
    let scratch = Scratch::new("res-fifo");
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    let state_dir = String::from_utf8(first.state_path.clone()).unwrap();
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::write(format!("{state_dir}/lock"), b"").unwrap();
    let lock = format!("{state_dir}/lock").into_bytes();
    let mut system = faulty(vec![rule(
        Op::Stat,
        Some(b"lock"),
        1,
        Phase::After,
        vec![
            Effect::Remove { path: lock.clone() },
            Effect::Mkfifo { path: lock },
        ],
    )]);
    let error = resolve(&mut system, &repo_arg, &state_arg, ENV, 3).unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 保存状態のロックが検査中に変わった"
    );
    // `.git` を FIFO に差し替えた場合は `pointer` の前の `lstat` で通常ファイルでないと分かるので、`open` 前に止まる(待たない)。
    let scratch = Scratch::new("res-fifo2");
    std::fs::create_dir_all(scratch.path("w")).unwrap();
    std::fs::write(scratch.path("w/.git"), b"gitdir: ../adm\n").unwrap();
    std::fs::create_dir_all(scratch.path("adm")).unwrap();
    std::fs::create_dir_all(scratch.path("state")).unwrap();
    let dotgit = scratch.path("w/.git").as_os_str().as_bytes().to_vec();
    let mut system = faulty(vec![rule(
        Op::Stat,
        Some(b".git"),
        1,
        Phase::After,
        vec![
            Effect::Remove {
                path: dotgit.clone(),
            },
            Effect::Mkfifo { path: dotgit },
        ],
    )]);
    let (repo_arg, state_arg) = args(
        scratch.path("w").as_os_str().as_bytes(),
        scratch.path("state").as_os_str().as_bytes(),
    );
    let error = resolve(&mut system, &repo_arg, &state_arg, ENV, 3).unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 管理先を示すファイルが検査中に変わった"
    );
}

#[test]
fn the_lock_is_reported_and_released() {
    let scratch = Scratch::new("res-lock");
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    assert!(!first.locked);
    let state_dir = String::from_utf8(first.state_path.clone()).unwrap();
    std::fs::create_dir_all(&state_dir).unwrap();
    std::fs::write(format!("{state_dir}/lock"), b"").unwrap();
    // 取れて外す(持ち主ではない)。
    let free = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    assert!(!free.locked);
    // 別の持ち主がいれば `locked`。
    use std::os::fd::AsFd;
    let held = std::fs::File::open(format!("{state_dir}/lock")).unwrap();
    dev_workflow_platform::loop_startup::try_lock_exclusive(held.as_fd(), &mut || false).unwrap();
    assert!(
        resolve(&mut real(), &repo_arg, &state_arg, ENV, 3)
            .unwrap()
            .locked
    );
    drop(held);
    assert!(
        !resolve(&mut real(), &repo_arg, &state_arg, ENV, 3)
            .unwrap()
            .locked
    );
    // `flock` の失敗(`ENOLCK`)・外す失敗・閉じる失敗は `OSError`(151・154・157 行)。
    let nolck = dev_workflow_platform::r4g::Errno::NOLCK.raw_os_error();
    for (op, nth, errno, line) in [(Op::Lock, 1, nolck, 151u32), (Op::Unlock, 1, 5, 154)] {
        let mut system = faulty(vec![rule(
            op,
            None,
            nth,
            Phase::Before,
            vec![Effect::Fail { errno }],
        )]);
        let error = resolve(&mut system, &repo_arg, &state_arg, ENV, 3).unwrap_err();
        assert_eq!(frames(&error)[0], ("lock_is_held", line), "{op:?}");
    }
}

#[test]
fn a_failing_close_during_unwinding_keeps_the_original_exception_as_its_context() {
    let scratch = Scratch::new("res-close");
    let (repo, state) = worktree(&scratch);
    let (repo_arg, state_arg) = args(&repo, &state);
    // 保存ファイルが壊れていて `Stop` で止まるとき、`finally` の `close` も失敗する。
    let first = resolve(&mut real(), &repo_arg, &state_arg, ENV, 3).unwrap();
    bind(
        &mut real(),
        &repo_arg,
        &state_arg,
        &expectation(&first),
        ENV,
        3,
    )
    .unwrap();
    let file = std::fs::read_dir(p(&state))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    std::fs::write(&file, b"x").unwrap();
    let mut system = faulty(vec![rule(
        Op::Close,
        None,
        1,
        Phase::Before,
        vec![Effect::Fail { errno: 5 }],
    )]);
    let error = resolve(&mut system, &repo_arg, &state_arg, ENV, 3).unwrap_err();
    // 先に閉じるのは、読んだ後の `pointer` の fd。その失敗は `OSError` で、元の例外の文脈になる。
    let text = rendered(&error);
    assert!(text.contains("OSError: [Errno 5]"), "{text}");
}
