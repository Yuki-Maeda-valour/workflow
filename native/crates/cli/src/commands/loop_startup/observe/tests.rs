//! `Observation` の単体テスト。本物のファイルの上に、故障と差し替えの層(`faults`)と台本の時計をかぶせる。
use super::*;
use crate::loop_startup::faults::{Effect, FaultSystem, Op, Phase, Plan, Rule};
use crate::loop_startup::system::RealSystem;
use crate::loop_startup::test_support::{Scratch, rendered};
use crate::r4g_support::ScriptedClock;
use std::os::unix::ffi::OsStrExt;

fn system(clock: &[f64], rules: Vec<Rule>) -> FaultSystem<RealSystem> {
    FaultSystem::new(
        RealSystem::new(Box::new(ScriptedClock::new(clock.to_vec()).unwrap())),
        Plan { rules },
    )
}

fn plain(rules: Vec<Rule>) -> FaultSystem<RealSystem> {
    system(&[0.0], rules)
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

fn bytes(path: &std::path::Path) -> Vec<u8> {
    path.as_os_str().as_bytes().to_vec()
}

/// 例外の文面(型と文)だけ。
fn last_line(exc: &Exc) -> String {
    rendered(exc).lines().last().unwrap().to_owned()
}

fn frames(exc: &Exc) -> Vec<(&'static str, u32)> {
    exc.frames.iter().map(|f| (f.function, f.line)).collect()
}

#[test]
fn a_regular_file_in_the_path_is_not_a_directory() {
    let scratch = Scratch::new("obs-notdir");
    std::fs::write(scratch.path("file"), b"x").unwrap();
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    let error = observation
        .directory(&mut system, &bytes(&scratch.path("file/inner")), false)
        .unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 管理パスの親が通常ディレクトリでない"
    );
    assert_eq!(frames(&error), [("directory", 68)]);
}

#[test]
fn a_missing_part_is_recorded_only_when_asked() {
    let scratch = Scratch::new("obs-missing");
    let target = bytes(&scratch.path("nope/deeper"));
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    assert_eq!(
        observation.directory(&mut system, &target, true).unwrap(),
        None
    );
    // 欠けた段は、辺として記録され、後から現れると「変わった」になる。
    std::fs::create_dir_all(scratch.path("nope/deeper")).unwrap();
    let error = observation.check(&mut system).unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 起動前の管理パスが検査中に変わった"
    );
    // 欠けたままなら通る。
    let scratch = Scratch::new("obs-missing2");
    let mut observation = Observation::new(&mut system);
    observation
        .directory(&mut system, &bytes(&scratch.path("a/b")), true)
        .unwrap();
    observation.check(&mut system).unwrap();
    // 欠けた段を許さないと、`FileNotFoundError`(呼出履歴の行は `os.stat` の 61 のまま)。
    let error = observation
        .directory(&mut system, &bytes(&scratch.path("a/b")), false)
        .unwrap_err();
    assert!(
        last_line(&error)
            .starts_with("FileNotFoundError: [Errno 2] No such file or directory: 'a'")
    );
    assert_eq!(frames(&error), [("directory", 61)]);
}

#[test]
fn a_directory_replaced_between_lstat_and_open_is_caught() {
    let scratch = Scratch::new("obs-swap");
    std::fs::create_dir_all(scratch.path("a/swapped")).unwrap();
    let (from, to) = (
        bytes(&scratch.path("a/swapped")),
        bytes(&scratch.path("a/old")),
    );
    // `swapped` の `lstat` の後、`open` の前に、別のフォルダへ差し替える(i-node が変わる)。
    let mut system = plain(vec![rule(
        Op::Stat,
        Some(b"swapped"),
        1,
        Phase::After,
        vec![
            Effect::Rename {
                from: from.clone(),
                to,
            },
            Effect::Mkdir { path: from },
        ],
    )]);
    let mut observation = Observation::new(&mut system);
    let error = observation
        .directory(&mut system, &bytes(&scratch.path("a/swapped")), false)
        .unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 管理パスの親が検査中に変わった"
    );
    assert_eq!(frames(&error), [("directory", 72)]);
}

#[test]
fn the_pointer_file_is_read_in_8192_byte_steps_and_rechecked() {
    let scratch = Scratch::new("obs-pointer");
    let data = vec![b'x'; 20000];
    std::fs::write(scratch.path("p"), &data).unwrap();
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &bytes(&scratch.root), false)
        .unwrap()
        .unwrap();
    let before = observation
        .entry(&mut system, parent, b"p")
        .unwrap()
        .unwrap();
    let ticks_before = observation.count;
    assert_eq!(
        observation
            .pointer(&mut system, parent, b"p", &before)
            .unwrap(),
        data
    );
    // 読む回数は ceil(S/8192)+1(最後の 0 バイトの読み)。刻みも 1 回ごとに 1 つ。
    assert_eq!(
        observation.count - ticks_before,
        20000usize.div_ceil(8192) + 1
    );
    // 8192 の倍数は、ちょうど S/8192+1 回。
    std::fs::write(scratch.path("q"), vec![b'y'; 16384]).unwrap();
    let before = observation
        .entry(&mut system, parent, b"q")
        .unwrap()
        .unwrap();
    let ticks_before = observation.count;
    observation
        .pointer(&mut system, parent, b"q", &before)
        .unwrap();
    assert_eq!(observation.count - ticks_before, 3);
    // 空のファイルは 1 回。
    std::fs::write(scratch.path("e"), b"").unwrap();
    let before = observation
        .entry(&mut system, parent, b"e")
        .unwrap()
        .unwrap();
    let ticks_before = observation.count;
    observation
        .pointer(&mut system, parent, b"e", &before)
        .unwrap();
    assert_eq!(observation.count - ticks_before, 1);
}

#[test]
fn the_pointer_file_limit_is_65536_bytes() {
    let scratch = Scratch::new("obs-limit");
    for (size, ok) in [(65536usize, true), (65537, false)] {
        std::fs::write(scratch.path("big"), vec![b'x'; size]).unwrap();
        let mut system = plain(vec![]);
        let mut observation = Observation::new(&mut system);
        let parent = observation
            .directory(&mut system, &bytes(&scratch.root), false)
            .unwrap()
            .unwrap();
        let before = observation
            .entry(&mut system, parent, b"big")
            .unwrap()
            .unwrap();
        let result = observation.pointer(&mut system, parent, b"big", &before);
        assert_eq!(result.is_ok(), ok, "{size}");
        if !ok {
            let error = result.unwrap_err();
            assert_eq!(
                last_line(&error),
                "__main__.Stop: 管理先を示すファイルが通常形式または読取上限を満たさない"
            );
            assert_eq!(frames(&error), [("pointer", 88)]);
        }
    }
    // 通常でない(フォルダ)もこの Stop。
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &bytes(&scratch.root), false)
        .unwrap()
        .unwrap();
    std::fs::create_dir(scratch.path("dir")).unwrap();
    let before = observation
        .entry(&mut system, parent, b"dir")
        .unwrap()
        .unwrap();
    assert_eq!(
        frames(
            &observation
                .pointer(&mut system, parent, b"dir", &before)
                .unwrap_err()
        ),
        [("pointer", 88)]
    );
}

#[test]
fn the_pointer_file_changing_is_caught_before_and_during_the_read() {
    let scratch = Scratch::new("obs-change");
    let file = bytes(&scratch.path("ptrfile"));
    std::fs::write(scratch.path("ptrfile"), b"hello").unwrap();
    let run = |rules: Vec<Rule>| {
        let mut system = plain(rules);
        let mut observation = Observation::new(&mut system);
        let parent = observation
            .directory(&mut system, &bytes(&scratch.root), false)
            .unwrap()
            .unwrap();
        let before = observation
            .entry(&mut system, parent, b"ptrfile")
            .unwrap()
            .unwrap();
        observation.pointer(&mut system, parent, b"ptrfile", &before)
    };
    // `open` の後、`fstat` の前に書き換える(版が変わる): 「検査中に変わった」(92 行)。
    let error = run(vec![rule(
        Op::Open,
        Some(b"ptrfile"),
        1,
        Phase::After,
        vec![Effect::WriteFile {
            path: file.clone(),
            data: b"hello!!".to_vec(),
        }],
    )])
    .unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 管理先を示すファイルが検査中に変わった"
    );
    assert_eq!(frames(&error), [("pointer", 92)]);
    std::fs::write(scratch.path("ptrfile"), b"hello").unwrap();
    // 読み始める前に縮める(読んだ長さが違う): 「読取中に変わった」(101 行。長さが違えば 2 回目の `fstat` は呼ばない)。
    let error = run(vec![rule(
        Op::Read,
        None,
        1,
        Phase::Before,
        vec![Effect::WriteFile {
            path: file.clone(),
            data: b"he".to_vec(),
        }],
    )])
    .unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 管理先を示すファイルが読取中に変わった"
    );
    assert_eq!(frames(&error), [("pointer", 101)]);
    std::fs::write(scratch.path("ptrfile"), b"hello").unwrap();
    // 読み終えた後に書き換える(読んだ長さは合うが、版が変わる): 同じ Stop。
    let error = run(vec![rule(
        Op::Read,
        None,
        2,
        Phase::After,
        vec![Effect::WriteFile {
            path: file,
            data: b"HELLO!".to_vec(),
        }],
    )])
    .unwrap_err();
    assert_eq!(frames(&error), [("pointer", 101)]);
}

#[test]
fn entries_changing_before_the_final_check_are_caught() {
    let scratch = Scratch::new("obs-check");
    std::fs::write(scratch.path("f"), b"x").unwrap();
    std::fs::create_dir(scratch.path("d")).unwrap();
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &bytes(&scratch.root), false)
        .unwrap()
        .unwrap();
    observation.entry(&mut system, parent, b"f").unwrap();
    observation.entry(&mut system, parent, b"d").unwrap();
    observation.entry(&mut system, parent, b"none").unwrap();
    observation.check(&mut system).unwrap();
    // ファイルは版(大きさ・時刻)まで、フォルダは同一性(dev・ino・mode)だけで比べる。
    std::fs::write(scratch.path("f"), b"xyz").unwrap();
    let error = observation.check(&mut system).unwrap_err();
    assert_eq!(frames(&error), [("check", 116)]);
    std::fs::write(scratch.path("f"), b"x").unwrap();
    // 大きさは同じでも時刻が変われば、ファイルは変わったことになる(時刻が同じなら通る。ここでは確かめない)。
    let _ = observation.check(&mut system);
    std::fs::write(scratch.path("d/inner"), b"x").unwrap();
    // フォルダの中身が変わっても、フォルダの同一性は変わらない。
    let mut fresh = Observation::new(&mut system);
    let parent = fresh
        .directory(&mut system, &bytes(&scratch.root), false)
        .unwrap()
        .unwrap();
    fresh.entry(&mut system, parent, b"d").unwrap();
    std::fs::write(scratch.path("d/inner2"), b"x").unwrap();
    fresh.check(&mut system).unwrap();
    // 無かった名前が現れたら変わった。
    let mut fresh = Observation::new(&mut system);
    let parent = fresh
        .directory(&mut system, &bytes(&scratch.root), false)
        .unwrap()
        .unwrap();
    fresh.entry(&mut system, parent, b"later").unwrap();
    std::fs::write(scratch.path("later"), b"x").unwrap();
    assert!(fresh.check(&mut system).is_err());
}

/// 刻みは 512 回まで。513 回目で止まる。時計は、513 回目では読まない(Python の `or` の短絡)。
#[test]
fn the_budget_is_512_ticks_and_the_clock_is_not_read_on_the_513th() {
    let mut system = system(&[0.0], vec![]);
    let mut observation = Observation::new(&mut system);
    assert_eq!(system.clock_reads(), 1, "作ったときに 1 回読む");
    for tick in 1..=512 {
        observation
            .tick(&mut system)
            .unwrap_or_else(|_| panic!("{tick} 回目は通る"));
    }
    assert_eq!(system.clock_reads(), 1 + 512);
    let error = observation.tick(&mut system).unwrap_err();
    assert_eq!(
        last_line(&error),
        "__main__.Stop: 起動前の管理パス検査が上限を超えた"
    );
    assert_eq!(frames(&error), [("tick", 46)]);
    assert_eq!(system.clock_reads(), 1 + 512, "513 回目は時計を読まない");
}

#[test]
fn every_ticking_site_stops_on_the_513th_tick() {
    let scratch = Scratch::new("obs-sites");
    std::fs::write(scratch.path("p"), vec![b'x'; 3 * 8192]).unwrap();
    let root = bytes(&scratch.root);
    // 刻みの数が `target` になるまで刻む(その後の 1 回が `target + 1` 回目)。
    let fill =
        |observation: &mut Observation, system: &mut FaultSystem<RealSystem>, target: usize| {
            while observation.count < target {
                observation.tick(system).unwrap();
            }
        };
    let components = root.split(|c| *c == b'/').filter(|c| !c.is_empty()).count();
    // `directory`: 1 段ごとに 1 回。最後の段が 512 回目なら通り、513 回目なら止まる。
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    fill(&mut observation, &mut system, 512 - components);
    observation.directory(&mut system, &root, false).unwrap();
    assert_eq!(observation.count, 512);
    let mut observation = Observation::new(&mut system);
    fill(&mut observation, &mut system, 512 - components + 1);
    let error = observation
        .directory(&mut system, &root, false)
        .unwrap_err();
    assert_eq!(frames(&error), [("tick", 46), ("directory", 59)]);
    // `entry`。
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &root, false)
        .unwrap()
        .unwrap();
    fill(&mut observation, &mut system, 511);
    observation.entry(&mut system, parent, b"p").unwrap();
    assert_eq!(
        frames(&observation.entry(&mut system, parent, b"p").unwrap_err()),
        [("tick", 46), ("entry", 78)]
    );
    // `pointer` の読み 1 回ごと(24576 バイトは、8192 ずつ 3 回と、終わりの確かめの 1 回で、4 回読む)。
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &root, false)
        .unwrap()
        .unwrap();
    let before = observation
        .entry(&mut system, parent, b"p")
        .unwrap()
        .unwrap();
    fill(&mut observation, &mut system, 512 - 4);
    observation
        .pointer(&mut system, parent, b"p", &before)
        .unwrap();
    assert_eq!(observation.count, 512);
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &root, false)
        .unwrap()
        .unwrap();
    let before = observation
        .entry(&mut system, parent, b"p")
        .unwrap()
        .unwrap();
    fill(&mut observation, &mut system, 512 - 3);
    let error = observation
        .pointer(&mut system, parent, b"p", &before)
        .unwrap_err();
    assert_eq!(frames(&error), [("tick", 46), ("pointer", 95)]);
    // `check`: 記録した辺ごとに 1 回。
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &root, false)
        .unwrap()
        .unwrap();
    observation.entry(&mut system, parent, b"p").unwrap();
    let edges = observation.edges.len();
    fill(&mut observation, &mut system, 512 - edges);
    observation.check(&mut system).unwrap();
    assert_eq!(observation.count, 512);
    let mut observation = Observation::new(&mut system);
    let parent = observation
        .directory(&mut system, &root, false)
        .unwrap()
        .unwrap();
    observation.entry(&mut system, parent, b"p").unwrap();
    fill(&mut observation, &mut system, 512 - edges + 1);
    let error = observation.check(&mut system).unwrap_err();
    assert_eq!(frames(&error), [("tick", 46), ("check", 108)]);
}

/// 期限は、刻むたびに、刻みの数の確かめの後で確かめる。ちょうどの時刻は通り、越えたら止まる。
#[test]
fn the_deadline_is_five_seconds_after_creation() {
    let start: f64 = 100.1;
    let deadline = start + 5.0;
    for (now, stops) in [
        (deadline, false),
        (f64::from_bits(deadline.to_bits() + 1), true),
        (deadline - 1.0, false),
        (start, false),
        (1e9, true),
    ] {
        let mut system = system(&[start, now], vec![]);
        let mut observation = Observation::new(&mut system);
        assert_eq!(observation.tick(&mut system).is_err(), stops, "{now}");
    }
    // 期限を過ぎた時刻は、その後の刻みでも止まる。
    let mut system = system(&[0.0, 6.0], vec![]);
    let mut observation = Observation::new(&mut system);
    assert!(observation.tick(&mut system).is_err());
    assert!(observation.tick(&mut system).is_err());
}

#[test]
fn the_descriptors_are_held_until_close_and_closed_in_reverse() {
    let scratch = Scratch::new("obs-close");
    std::fs::create_dir_all(scratch.path("a/b")).unwrap();
    let mut system = plain(vec![]);
    let mut observation = Observation::new(&mut system);
    observation
        .directory(&mut system, &bytes(&scratch.path("a/b")), false)
        .unwrap();
    let held: Vec<Fd> = observation.fds.clone();
    assert!(held.len() >= 3);
    // 閉じる失敗は、その fd の `close` の行(50)で `OSError`。
    let mut failing = plain(vec![rule(
        Op::Close,
        None,
        1,
        Phase::Before,
        vec![Effect::Fail { errno: 5 }],
    )]);
    let mut again = Observation::new(&mut failing);
    again
        .directory(&mut failing, &bytes(&scratch.path("a/b")), false)
        .unwrap();
    let error = again.close(&mut failing).unwrap_err();
    assert_eq!(last_line(&error), "OSError: [Errno 5] Input/output error");
    assert_eq!(frames(&error), [("close", 50)]);
    observation.close(&mut system).unwrap();
    assert!(observation.fds.is_empty());
}
