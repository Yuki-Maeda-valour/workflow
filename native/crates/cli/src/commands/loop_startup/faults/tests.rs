//! 検査専用の故障と差し替えの層の単体テスト。
use super::*;
use crate::loop_startup::system::RealSystem;
use crate::loop_startup::test_support::Scratch;
use crate::r4g_support::ScriptedClock;
use std::os::unix::ffi::OsStrExt;

fn hexs(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn wrap(rules: Vec<Rule>) -> FaultSystem<RealSystem> {
    FaultSystem::new(
        RealSystem::new(Box::new(ScriptedClock::new(vec![1.0, 2.0]).unwrap())),
        Plan { rules },
    )
}

#[test]
fn the_hooks_file_is_parsed_with_every_effect_kind() {
    let json = format!(
        r#"{{"clock": [0.0, 5.5], "clock_log_hex": "{log}", "rules": [
            {{"op": "stat", "suffix_hex": "{suffix}", "nth": 2, "phase": "after", "effects": [
                {{"kind": "rename", "from_hex": "{a}", "to_hex": "{b}"}},
                {{"kind": "remove", "path_hex": "{a}"}}, {{"kind": "mkfifo", "path_hex": "{a}"}},
                {{"kind": "mkdir", "path_hex": "{a}"}}, {{"kind": "write_file", "path_hex": "{a}", "data_hex": "6869"}},
                {{"kind": "symlink", "target_hex": "{b}", "path_hex": "{a}"}}]}},
            {{"op": "open", "nth": 1, "phase": "before", "effects": [{{"kind": "fail", "errno": 13}}]}},
            {{"op": "read", "nth": 3, "phase": "before", "effects": [{{"kind": "interrupt"}}]}},
            {{"op": "write", "nth": 1, "phase": "before", "effects": [{{"kind": "partial", "bytes": 4}}]}}]}}"#,
        log = hexs(b"/tmp/log"),
        suffix = hexs(b".git"),
        a = hexs(b"/a"),
        b = hexs(b"/b"),
    );
    let hooks = parse_hooks(json.as_bytes()).unwrap();
    assert_eq!(hooks.clock, Some(vec![0.0, 5.5]));
    assert_eq!(hooks.clock_log, Some(PathBuf::from("/tmp/log")));
    let rules = hooks.faults.unwrap().rules;
    assert_eq!(rules.len(), 4);
    assert_eq!(rules[0].op, Op::Stat);
    assert_eq!(rules[0].suffix.as_deref(), Some(&b".git"[..]));
    assert_eq!((rules[0].nth, rules[0].phase), (2, Phase::After));
    assert_eq!(rules[0].effects.len(), 6);
    assert_eq!(rules[1].effects, [Effect::Fail { errno: 13 }]);
    assert_eq!(rules[2].effects, [Effect::Interrupt]);
    assert_eq!(rules[3].effects, [Effect::Partial { bytes: 4 }]);
}

#[test]
fn malformed_hooks_files_are_refused() {
    for bad in [
        "{",
        r#"{"clock": []}"#,
        r#"{"clock": ["x"]}"#,
        r#"{"clock": [1e999]}"#,
        r#"{"rules": [{"op": "nope", "nth": 1, "phase": "before", "effects": []}]}"#,
        r#"{"rules": [{"op": "stat", "nth": 0, "phase": "before", "effects": []}]}"#,
        r#"{"rules": [{"op": "stat", "nth": 1, "phase": "later", "effects": []}]}"#,
        r#"{"rules": [{"op": "stat", "nth": 1, "phase": "after", "effects": [{"kind": "fail", "errno": 1}]}]}"#,
        r#"{"rules": [{"op": "stat", "nth": 1, "phase": "after", "effects": [{"kind": "partial", "bytes": 1}]}]}"#,
        r#"{"rules": [{"op": "stat", "nth": 1, "phase": "before", "effects": [{"kind": "melt"}]}]}"#,
        r#"{"rules": [{"op": "stat", "suffix_hex": "zz", "nth": 1, "phase": "before", "effects": []}]}"#,
        r#"{"rules": [{"op": "stat", "suffix_hex": "abc", "nth": 1, "phase": "before", "effects": []}]}"#,
    ] {
        assert!(parse_hooks(bad.as_bytes()).is_err(), "{bad}");
    }
    // 差し込みの無い空のファイルは、規則 0 件の層になる。
    let empty = parse_hooks(b"{}").unwrap();
    assert!(empty.clock.is_none() && empty.faults.unwrap().rules.is_empty());
}

#[test]
fn rules_count_only_the_matching_calls_and_fire_on_the_nth() {
    let scratch = Scratch::new("faults-nth");
    std::fs::create_dir(scratch.path("d")).unwrap();
    let target = scratch.path("d").as_os_str().as_bytes().to_vec();
    let mut system = wrap(vec![Rule {
        op: Op::Stat,
        suffix: Some(b"/d".to_vec()),
        nth: 2,
        phase: Phase::Before,
        effects: vec![Effect::Fail { errno: 5 }],
    }]);
    // 名前が違う呼出しは数えない。
    assert!(
        system
            .stat(None, scratch.root.as_os_str().as_bytes())
            .is_ok()
    );
    assert!(system.stat(None, &target).is_ok());
    assert_eq!(
        system.stat(None, &target).unwrap_err(),
        SysErr::Os(Errno::IO)
    );
    // 3 回目以降は通る。
    assert!(system.stat(None, &target).is_ok());
}

#[test]
fn after_effects_replace_files_without_changing_the_call_result() {
    let scratch = Scratch::new("faults-after");
    let file = scratch.path("f");
    std::fs::write(&file, b"x").unwrap();
    let path = file.as_os_str().as_bytes().to_vec();
    let mut system = wrap(vec![Rule {
        op: Op::Stat,
        suffix: Some(b"/f".to_vec()),
        nth: 1,
        phase: Phase::After,
        effects: vec![
            Effect::Remove { path: path.clone() },
            Effect::Mkfifo { path: path.clone() },
        ],
    }]);
    // 1 回目の結果は、差し替える前の通常ファイル。2 回目は FIFO。
    assert!(system.stat(None, &path).unwrap().is_regular());
    let after = system.stat(None, &path).unwrap();
    assert!(!after.is_regular() && !after.is_dir());
}

#[test]
fn partial_writes_and_interrupts_and_the_clock_counter() {
    let scratch = Scratch::new("faults-write");
    let dir = std::fs::File::open(&scratch.root).unwrap();
    use std::os::fd::AsRawFd;
    let _ = dir.as_raw_fd();
    let mut system = wrap(vec![
        Rule {
            op: Op::Write,
            suffix: None,
            nth: 1,
            phase: Phase::Before,
            effects: vec![Effect::Partial { bytes: 3 }],
        },
        Rule {
            op: Op::Fsync,
            suffix: None,
            nth: 1,
            phase: Phase::Before,
            effects: vec![Effect::Interrupt],
        },
    ]);
    let parent = open_dir(&mut system, &scratch);
    let fd = system
        .open(
            Some(parent),
            b"out",
            OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::NOFOLLOW,
            Some(0o600),
        )
        .unwrap();
    assert_eq!(system.write(fd, b"abcdefgh").unwrap(), 3);
    assert_eq!(system.write(fd, b"defgh").unwrap(), 5);
    assert_eq!(system.fsync(fd).unwrap_err(), SysErr::Interrupt);
    assert_eq!(std::fs::read(scratch.path("out")).unwrap(), b"abcdefgh");
    // 時計の呼出しの回数。台本の時計は、順に返し、使い切ったら最後の値を返し続ける。
    assert_eq!(system.clock_reads(), 0);
    assert_eq!(
        [system.monotonic(), system.monotonic(), system.monotonic()],
        [1.0, 2.0, 2.0]
    );
    assert_eq!(system.clock_reads(), 3);
    // 効果を行った規則の数(`nth` 回目に当たった規則だけ)。
    assert_eq!(system.fired(), 2);
}

fn open_dir(system: &mut FaultSystem<RealSystem>, scratch: &Scratch) -> Fd {
    system
        .open(
            None,
            scratch.root.as_os_str().as_bytes(),
            OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::NONBLOCK,
            None,
        )
        .unwrap()
}
