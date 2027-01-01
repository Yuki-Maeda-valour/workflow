//! S3I-C2 の単体テスト。`cargo test -p dev-workflow-cli --example implement_guard_contract` で流れる。
//! Rust の take が作った記録を、子のプロセス(`verify_tests::reader_child`)の `compare` で読む。
//! - 判定の表(`--run-rc` の値 × 変化の有無)。
//! - refs の 3 つの形と順・HEAD と index とブランチ・stash の違いと並び替えと制御文字。
//! - マニフェストの重複・列の不足・範囲の外・種別ごとの違い。退避の確かめの 6 つの不一致。タスク本文。
//! - 読めない場合・道具の失敗・道具の地点の信号で、`RESULT=` を出さないか、「違う」と報告すること。
//! - 前景の git が信号で終わったときの bash の知らせと、下のリポジトリの作業ファイルが読めないときの文。
//!
//! 期待の文と終了値は、基準の容器の旧版と同じ配置で照らした物。旧版とのバイト単位の比較は、比較器
//! `check_implement_guard_compare.py` が受け持つ。
use super::sites;
use super::take_tests::{git_in, signal_world, take_world};
use super::text::sanitize;
use super::verify_tests::{Held, Ran, held_in};
use std::collections::HashMap;
use std::os::unix::fs::{PermissionsExt, symlink};
use std::path::Path;

const PLACE: &str = "<base>/state/dev-workflow/guard-<id>";
/// 未追跡の名前の組が変わると、status の記録も変わる。
const STATUS: &str =
    "CHANGE=status\t<base>/state/dev-workflow/guard-<id>/snapshot/2-status.z\t<sha>";
const TRAP: &str = "ERROR [internal] 予期しない失敗(終了コード ";

fn world(setup: impl FnOnce(&Path)) -> Held {
    let world = take_world("clean");
    setup(&world.repo);
    held_in(world)
}

/// 出力のある git。
fn git(repo: &Path, args: &[&str]) -> String {
    let done = std::process::Command::new("git")
        .args(args)
        .current_dir(repo)
        .env("HOME", repo)
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .output()
        .unwrap();
    assert!(done.status.success(), "git {args:?}");
    String::from_utf8(done.stdout).unwrap().trim().to_string()
}

fn write(path: &Path, text: &str, mode: u32) {
    std::fs::write(path, text).unwrap();
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

/// 記録の 1 ファイルを書き換えて、値を付け直す。
fn edit(held: &mut Held, name: &str, change: impl FnOnce(&str) -> String) {
    let path = held.state.join(name);
    let text = std::fs::read_to_string(&path).unwrap();
    std::fs::write(&path, change(&text)).unwrap();
    held.redigest();
}

fn compare(held: &Held, run_rc: &str) -> Ran {
    held.run_rc("compare", "", 0, "", run_rc)
}

/// 頭の 3 行の後の行(`CHANGE=` と `BASE=`)。
fn changes(ran: &Ran) -> Vec<&str> {
    ran.out.lines().skip(3).collect()
}

/// `--run-rc 1` の結果。作業ツリーと git の情報の変化の有無と、続く行を照らす。
fn expect(held: &Held, label: &str, worktree: bool, meta: bool, want: &[&str]) {
    let ran = compare(held, "1");
    let word = |yes: bool| if yes { "yes" } else { "no" };
    let head = format!(
        "RESULT={}\nWORKTREE_CHANGED={}\nGITMETA_CHANGED={}\n",
        if worktree || meta {
            "takeover"
        } else {
            "fallback"
        },
        word(worktree),
        word(meta)
    );
    assert!(ran.out.starts_with(&head), "{label}: {}", ran.out);
    assert_eq!(changes(&ran), want, "{label}");
    assert_eq!(
        (ran.code, ran.work),
        (if worktree || meta { 31 } else { 32 }, 0),
        "{label}"
    );
}

#[test]
fn the_verdict_follows_the_table() {
    let held = world(|_| {});
    let repo = held.world.repo.clone();
    let max = "9223372036854775807";
    let over = "9223372036854775808";
    let zeros = "0".repeat(30);
    for (worktree, meta) in [(false, false), (true, false), (true, true), (false, true)] {
        write(
            &repo.join("u1.txt"),
            if worktree { "changed\n" } else { "x-u1.txt\n" },
            0o644,
        );
        if meta {
            git_in(&repo, &["branch", "-f", "added"], true);
        }
        for run_rc in ["0", "00", &zeros, "007", "1", "143", max, over] {
            let changed = worktree || meta;
            let zero = run_rc.bytes().all(|b| b == b'0');
            let (result, code) = match (zero, changed) {
                (true, _) => ("normal", 0),
                (false, true) => ("takeover", 31),
                (false, false) => ("fallback", 32),
            };
            let ran = compare(&held, run_rc);
            let word = |yes: bool| if yes { "yes" } else { "no" };
            let head = format!(
                "RESULT={result}\nWORKTREE_CHANGED={}\nGITMETA_CHANGED={}\n",
                word(worktree),
                word(meta)
            );
            let label = format!("{run_rc} {worktree} {meta}");
            assert_eq!(ran.code, code, "{label}");
            assert!(ran.out.starts_with(&head), "{label}: {}", ran.out);
            assert_eq!(changes(&ran).is_empty(), !changed, "{label}");
            // i64 に収まらない値は、0 とは見なさない(bash の `[` の文が出る)。
            let mut err = String::new();
            if run_rc == over {
                err = format!(
                    "implement-guard.sh: line 2978: [: {over}: integer expression expected\n"
                );
            }
            match code {
                31 => err.push_str(&format!(
                    "NOTE: 引き継ぎ(--run-rc={run_rc} で、作業ツリーか git メタに変化がある)\n"
                )),
                32 => err.push_str(&format!(
                    "NOTE: 縮退(--run-rc={run_rc} で、作業ツリーにも git メタにも変化が無い)\n"
                )),
                _ => {}
            }
            assert_eq!(ran.err, err, "{label}");
            assert_eq!(ran.work, 0, "{label}");
        }
    }
}

#[test]
fn refs_come_in_the_old_order() {
    let held = world(|repo| {
        for args in [
            &["branch", "gone"][..],
            &["tag", "a-moved"],
            &["tag", "z-gone"],
            &["commit", "-q", "--allow-empty", "-m", "two"],
        ] {
            git_in(repo, args, true);
        }
    });
    let repo = &held.world.repo;
    let (first, second) = (
        git(repo, &["rev-parse", "HEAD~1"]),
        git(repo, &["rev-parse", "HEAD"]),
    );
    for args in [
        &["branch", "-D", "gone"][..],
        &["tag", "-d", "z-gone"],
        &["tag", "-f", "a-moved"],
        &["branch", "b-new"],
        &["tag", "a-new"],
    ] {
        git_in(repo, args, true);
    }
    // 記録の順(消えた・動いた)→ 新しい側だけの順。
    expect(
        &held,
        "refs",
        false,
        true,
        &[
            &format!("CHANGE=refs\t- {first} refs/heads/gone"),
            &format!("CHANGE=refs\t~ refs/tags/a-moved {first} -> {second}"),
            &format!("CHANGE=refs\t- {first} refs/tags/z-gone"),
            &format!("CHANGE=refs\t+ {second} refs/heads/b-new"),
            &format!("CHANGE=refs\t+ {second} refs/tags/a-new"),
        ],
    );
}

#[test]
fn head_index_and_branch_are_compared_with_the_record() {
    let mut held = world(|_| {});
    let repo = held.world.repo.clone();
    let (head, tree) = (
        git(&repo, &["rev-parse", "HEAD"]),
        git(&repo, &["write-tree"]),
    );
    git_in(&repo, &["checkout", "-q", "-b", "new"], true);
    git_in(&repo, &["commit", "-q", "--allow-empty", "-m", "x"], true);
    let now = git(&repo, &["rev-parse", "HEAD"]);
    let new_ref = format!("CHANGE=refs\t+ {now} refs/heads/new");
    expect(
        &held,
        "commit",
        false,
        true,
        &[
            &format!("CHANGE=head\t{head} -> {now}"),
            "CHANGE=branch\trefs/heads/main -> refs/heads/new",
            &new_ref,
        ],
    );
    // 記録の行を消しても「同じ」にならない(空の値との違いになる)。
    edit(&mut held, "snapshot/4-meta.txt", |text| {
        text.lines()
            .filter(|line| {
                !["head\t", "index-tree\t", "branch\t"]
                    .iter()
                    .any(|key| line.starts_with(key))
            })
            .map(|line| format!("{line}\n"))
            .collect()
    });
    expect(
        &held,
        "行の無い記録",
        false,
        true,
        &[
            &format!("CHANGE=head\t -> {now}"),
            &format!("CHANGE=index-tree\t -> {tree}"),
            "CHANGE=branch\t -> refs/heads/new",
            &new_ref,
        ],
    );
}

#[test]
fn stash_changes_are_shown_without_control_characters() {
    let push = |repo: &Path, message: &str| {
        std::fs::write(repo.join("a.txt"), format!("{message}\n")).unwrap();
        git_in(repo, &["stash", "push", "-q", "-m", message], true);
    };
    let mut held = world(|repo| {
        for message in ["one", "two"] {
            push(repo, message);
        }
    });
    let repo = held.world.repo.clone();
    let list = |repo: &Path| -> Vec<String> {
        git(repo, &["stash", "list", "--format=%H %gs"])
            .lines()
            .map(str::to_string)
            .collect()
    };
    let before = list(&repo);
    git_in(&repo, &["stash", "drop", "-q", "stash@{1}"], true);
    // タブは git が空白にする。
    push(&repo, "a\tb\u{1b}[31mc \u{e9}");
    let after = list(&repo);
    let ran = compare(&held, "1");
    let shown: Vec<&str> = changes(&ran)
        .into_iter()
        .filter(|line| line.starts_with("CHANGE=stash\t"))
        .collect();
    assert_eq!(shown.len(), 2, "{shown:?}");
    let sha = |line: &String| line.split(' ').next().unwrap().to_string();
    assert!(shown[0].starts_with(&format!("CHANGE=stash\t- {}", sha(&before[1]))));
    assert!(shown[1].starts_with(&format!("CHANGE=stash\t+ {}", sha(&after[0]))));
    assert!(shown[1].contains("a b?[31mc \u{e9}"), "{}", shown[1]);
    assert!(ran.out.starts_with("RESULT=takeover\n") && ran.code == 31);
    // 並びだけの違い(記録の行を逆にする)。
    git_in(&repo, &["stash", "clear"], true);
    for message in ["p", "q"] {
        push(&repo, message);
    }
    held = held_in_again(held);
    edit(&mut held, "snapshot/5-stash.txt", |text| {
        text.lines().rev().map(|line| format!("{line}\n")).collect()
    });
    expect(
        &held,
        "並び",
        false,
        true,
        &["CHANGE=stash\t~ 並びだけが変わった"],
    );
    // 先頭の SHA が同じで文だけが違うときも、「同じ」にしない。
    edit(&mut held, "snapshot/5-stash.txt", |text| {
        text.lines()
            .rev()
            .map(|line| format!("{line}z\n"))
            .collect()
    });
    expect(
        &held,
        "文だけの違い",
        false,
        true,
        &["CHANGE=stash\t~ 並びだけが変わった"],
    );
}

/// 同じ配置で、記録を作り直す。
fn held_in_again(held: Held) -> Held {
    let Held { world, .. } = held;
    std::fs::remove_dir_all(world.base.join("pidbin")).unwrap();
    held_in(world)
}

#[test]
fn sanitize_replaces_every_control_byte_and_nothing_else() {
    for byte in 0..=255u8 {
        let want = if byte < 0x20 || byte == 0x7f {
            b'?'
        } else {
            byte
        };
        assert_eq!(sanitize(&[b'a', byte, b'z']), [b'a', want, b'z'], "{byte}");
    }
}

fn row(text: &str, path: &str) -> String {
    let tail = format!("\t{path}");
    text.lines()
        .find(|line| !line.starts_with("T\t") && line.ends_with(&tail))
        .unwrap()
        .to_string()
}

#[test]
fn malformed_manifest_rows_never_hide_a_change() {
    // 重複: 後の行と比べる。変わった報告は 1 回、消えた報告は行の数だけ。
    let base = |name: &str, state: &str| format!("BASE={PLACE}/files/{name}\t{state}");
    let mut held = world(|_| {});
    let original = std::fs::read_to_string(held.state.join("manifest.tsv")).unwrap();
    let u1 = row(&original, "u1.txt");
    edit(&mut held, "manifest.tsv", |text| {
        format!("{text}{}\n", u1.replacen("f\t644", "f\t600", 1))
    });
    let changed = "CHANGE=untracked-changed\tu1.txt";
    let removed = "CHANGE=untracked-removed\tu1.txt";
    let bad = base("u1.txt", "unverified");
    expect(&held, "重複", true, false, &[changed, &bad]);
    std::fs::remove_file(held.world.repo.join("u1.txt")).unwrap();
    expect(
        &held,
        "重複と削除",
        true,
        false,
        &[STATUS, removed, &bad, removed, &bad],
    );
    write(&held.world.repo.join("u1.txt"), "x-u1.txt\n", 0o644);
    // 列の不足: パスが空の行は、消えた物として報告する(「同じ」にしない)。
    for short in ["f\t644\n", "f\n", "\n", "f\t644\tabc\n"] {
        edit(&mut held, "manifest.tsv", |_| format!("{original}{short}"));
        expect(
            &held,
            short,
            true,
            false,
            &["CHANGE=untracked-removed\t", &base("", "unverified")],
        );
    }
    // 改行で終わらない最後の行は無い物(増えたと報告する)。
    edit(&mut held, "manifest.tsv", |_| {
        original.trim_end_matches('\n').to_string()
    });
    let last = original.lines().last().unwrap();
    let last = last.rsplit('\t').next().unwrap();
    expect(
        &held,
        "改行の無い最後",
        true,
        false,
        &[&format!("CHANGE=untracked-added\t{last}")],
    );
    // 範囲の外(除外したフォルダの中)の行は、消えていても報告しない。隣の名前は報告する。
    edit(&mut held, "manifest.tsv", |_| {
        format!("{original}f\t644\t1\t.claude/reviews/q\n")
    });
    expect(&held, "範囲の外", false, false, &[]);
    edit(&mut held, "manifest.tsv", |_| {
        format!("{original}f\t644\t1\t.claude/reviewsx\n")
    });
    expect(
        &held,
        "隣の名前",
        true,
        false,
        &[
            "CHANGE=untracked-removed\t.claude/reviewsx",
            &base(".claude/reviewsx", "unverified"),
        ],
    );
    // 空のマニフェスト: 今ある物は、どれも増えた物。
    edit(&mut held, "manifest.tsv", |_| String::new());
    expect(
        &held,
        "空",
        true,
        false,
        &[
            "CHANGE=untracked-added\ttask/t.md",
            "CHANGE=untracked-added\tu1.txt",
            "CHANGE=untracked-added\tu2.txt",
        ],
    );
}

#[test]
fn untracked_files_are_compared_by_kind_mode_and_content() {
    let held = world(|repo| {
        symlink("a.txt", repo.join("ln")).unwrap();
        write(&repo.join("dark"), "s\n", 0);
    });
    let repo = held.world.repo.clone();
    let ok = |name: &str| format!("BASE={PLACE}/files/{name}\tok");
    expect(&held, "同じ", false, false, &[]);
    let file = repo.join("u1.txt");
    let remake = |make: &dyn Fn()| {
        std::fs::remove_file(&file).unwrap();
        make();
    };
    let steps: [(&str, &dyn Fn()); 4] = [
        ("中身", &|| write(&file, "z\n", 0o644)),
        ("モード", &|| write(&file, "x-u1.txt\n", 0o600)),
        ("リンク", &|| symlink("u2.txt", &file).unwrap()),
        ("読めない", &|| write(&file, "x-u1.txt\n", 0)),
    ];
    for (label, make) in steps {
        remake(make);
        expect(
            &held,
            label,
            true,
            false,
            &["CHANGE=untracked-changed\tu1.txt", &ok("u1.txt")],
        );
    }
    remake(&|| write(&file, "x-u1.txt\n", 0o644));
    std::fs::remove_file(repo.join("ln")).unwrap();
    symlink("u1.txt", repo.join("ln")).unwrap();
    std::fs::remove_file(repo.join("dark")).unwrap();
    write(&repo.join("added"), "n\n", 0o644);
    expect(
        &held,
        "リンク先と削除と追加",
        true,
        false,
        &[
            STATUS,
            "CHANGE=untracked-added\tadded",
            "CHANGE=untracked-changed\tln",
            &ok("ln"),
            "CHANGE=untracked-removed\tdark",
            &format!("BASE={PLACE}/files/dark\tunverified"),
        ],
    );
}

#[test]
fn a_backup_is_ok_only_when_it_matches_the_record() {
    let held = world(|repo| symlink("a.txt", repo.join("ln")).unwrap());
    let repo = &held.world.repo;
    write(&repo.join("u1.txt"), "changed\n", 0o644);
    std::fs::remove_file(repo.join("ln")).unwrap();
    let (file, link) = (held.state.join("files/u1.txt"), held.state.join("files/ln"));
    let check = |label: &str, file_ok: bool, link_ok: bool| {
        let word = |ok: bool| if ok { "ok" } else { "unverified" };
        expect(
            &held,
            label,
            true,
            false,
            &[
                STATUS,
                "CHANGE=untracked-changed\tu1.txt",
                &format!("BASE={PLACE}/files/u1.txt\t{}", word(file_ok)),
                "CHANGE=untracked-removed\tln",
                &format!("BASE={PLACE}/files/ln\t{}", word(link_ok)),
            ],
        );
    };
    check("記録のとおり", true, true);
    let remake = |path: &Path, make: &dyn Fn()| {
        if std::fs::symlink_metadata(path).is_ok() {
            std::fs::remove_file(path).unwrap();
        }
        make();
    };
    remake(&file, &|| {});
    check("退避が無い", false, true);
    let same = held.state.join("files/same");
    write(&same, "x-u1.txt\n", 0o644);
    remake(&file, &|| symlink("same", &file).unwrap());
    check("ファイルの代わりにリンク", false, true);
    remake(&file, &|| write(&file, "x-u1.txt\n", 0o600));
    check("モード", false, true);
    remake(&file, &|| write(&file, "x-u2.txt\n", 0o644));
    check("中身", false, true);
    remake(&file, &|| write(&file, "x-u1.txt\n", 0o644));
    remake(&link, &|| symlink("b.txt", &link).unwrap());
    check("リンク先", true, false);
    remake(&link, &|| write(&link, "a.txt", 0o644));
    check("リンクの代わりにファイル", true, false);
}

#[test]
fn the_task_body_is_compared_even_when_it_is_excluded() {
    let held = world(|repo| write(&repo.join(".gitignore"), "task/\n", 0o644));
    let task = held.world.repo.join("task/t.md");
    let text = std::fs::read_to_string(&task).unwrap();
    let base = |state: &str| format!("BASE={PLACE}/taskmd-body\t{state}");
    let (changed, removed) = (
        "CHANGE=untracked-changed\t<base>/repo/task/t.md",
        "CHANGE=untracked-removed\t<base>/repo/task/t.md",
    );
    expect(&held, "同じ", false, false, &[]);
    write(&task, "other\n", 0o644);
    expect(&held, "中身", true, false, &[changed, &base("ok")]);
    write(&task, &text, 0o600);
    expect(&held, "モード", true, false, &[changed, &base("ok")]);
    write(&task, &text, 0);
    expect(&held, "読めない", true, false, &[changed, &base("ok")]);
    std::fs::remove_file(&task).unwrap();
    expect(&held, "削除", true, false, &[removed, &base("ok")]);
    // 退避を信頼できなくても、変化は T の行の値で判定する。
    std::fs::write(held.state.join("taskmd-body"), "broken\n").unwrap();
    expect(
        &held,
        "壊れた退避",
        true,
        false,
        &[removed, &base("unverified")],
    );
    write(&task, &text, 0o644);
    expect(&held, "壊れた退避と同じ本文", false, false, &[]);
}

#[test]
fn unreadable_files_are_never_the_same() {
    let held = world(|repo| {
        std::fs::write(repo.join("a.txt"), "s\n").unwrap();
        git_in(repo, &["stash", "push", "-q", "-m", "s"], true);
    });
    let eio = 5;
    // 記録とのバイト比較: 記録の側(1 回目)と新しい側(2 回目)が読めない。
    for (name, class) in [
        ("1-diff.bin", "tracked-diff"),
        ("2-status.z", "status"),
        ("6-contexts.txt", "submodule"),
    ] {
        for (nth, place) in [
            (1, format!("{PLACE}/snapshot/{name}")),
            (2, format!("{PLACE}/.work-<name>/new/{name}")),
        ] {
            let ran = held.run_rc(
                "compare",
                &format!("fail:read-cmp:{name}#{nth}"),
                eio,
                "",
                "1",
            );
            assert_eq!(
                (ran.code, ran.work, changes(&ran)),
                (
                    31,
                    0,
                    vec![format!("CHANGE={class}\t{PLACE}/snapshot/{name}\t<sha>").as_str()]
                ),
                "{name} {nth}"
            );
            assert!(
                ran.err
                    .starts_with(&format!("cmp: {place}: Input/output error\n")),
                "{name} {nth}: {}",
                ran.err
            );
        }
    }
    // 読めた所までで続けるループ: 読めなかった行は、違いになる。
    for (point, line) in [
        ("fail:read:manifest.tsv", 2885),
        ("fail:read:untracked.z", 2891),
        ("fail:read:4-meta.txt#2", 2833),
        ("fail:read:4-meta.txt#3", 2839),
    ] {
        let ran = held.run_rc("compare", point, eio, "", "1");
        let text =
            format!("implement-guard.sh: line {line}: read: read error: 0: Input/output error\n");
        assert!(ran.err.starts_with(&text), "{point}: {}", ran.err);
        assert!(!changes(&ran).is_empty(), "{point}");
        assert_eq!((ran.code, ran.work), (31, 0), "{point}");
    }
}

#[test]
fn a_failed_tool_leaves_no_verdict() {
    let held = world(|repo| {
        std::fs::write(repo.join("a.txt"), "s\n").unwrap();
        git_in(repo, &["stash", "push", "-q", "-m", "s"], true);
    });
    write(&held.world.repo.join("a.txt"), "changed\n", 0o644);
    let failed = |point: &str| {
        let ran = held.run_rc("compare", point, 13, "", "0");
        assert!(!ran.out.contains("RESULT=normal"), "{point}: {}", ran.out);
        assert_eq!(ran.work, 0, "{point}");
        ran
    };
    let trap = |rc: u32, line: u32| format!("{TRAP}{rc}・行 {line})\n");
    let ran = failed("fail:mkdir:new");
    assert_eq!((ran.code, ran.out.as_str()), (20, ""));
    assert_eq!(
        ran.err,
        format!(
            "mkdir: cannot create directory '{PLACE}/.work-<name>/new': Permission denied\n{}",
            trap(1, 2811)
        )
    );
    // 記録とのバイト比較の後の sha256。
    for (label, line) in [("new-diff", 2959), ("new-status", 2963)] {
        let ran = failed(&format!("fail:sha256:{label}"));
        assert_eq!((ran.code, ran.out.as_str()), (20, ""), "{label}");
        assert_eq!(ran.err, trap(1, 386) + &trap(20, line), "{label}");
    }
    let ran = failed("fail:cd");
    assert_eq!(ran.code, 33);
    assert_eq!(
        ran.out,
        "RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=unknown\nREASON=retake-failed\nGIT_SKIPPED=no\n"
    );
    assert_eq!(
        ran.err,
        "ERROR [retake-failed] toplevel へ移動できない: <base>/repo\n"
    );
}

#[test]
fn a_signal_at_any_tool_after_the_retake_leaves_no_output() {
    let held = world(|repo| {
        write(&repo.join(".gitignore"), "task/\n", 0o644);
        symlink("a.txt", repo.join("ln")).unwrap();
        std::fs::write(repo.join("a.txt"), "s\n").unwrap();
        git_in(repo, &["stash", "push", "-q", "-m", "s"], true);
    });
    let repo = &held.world.repo;
    // どの比較の道具も通るように、全部の種類を変える。
    write(&repo.join("a.txt"), "changed\n", 0o644);
    write(&repo.join("u1.txt"), "changed\n", 0o644);
    std::fs::remove_file(repo.join("ln")).unwrap();
    git_in(repo, &["stash", "push", "-q", "-m", "t"], true);
    write(&repo.join("a.txt"), "changed\n", 0o644);
    let log = held.world.base.join("points");
    held.run_rc("compare", "", 0, &format!("log:{}", log.display()), "1");
    let names = std::fs::read_to_string(&log).unwrap();
    let mut count: HashMap<&str, usize> = HashMap::new();
    let mut after = false;
    let mut points = Vec::new();
    for name in names.lines() {
        let nth = count.entry(name).or_insert(0);
        *nth += 1;
        after = after || name == "mkdir:new";
        // 終わりの片付け(結果を書いた後)は、固定期待で照らす。
        if after && !name.starts_with("fail:") && !name.starts_with("git:") && name != "rm-work" {
            points.push(format!("{name}#{nth}"));
        }
    }
    for name in [
        "mkdir:new",
        "rm-index-tmp",
        "cmp-diff",
        "sha256:new-diff",
        "cmp-status",
        "sha256:new-status",
        "cmp-contexts",
        "stat-mode:row",
        "sha256:row",
        "stat-mode:backup",
        "sha256:backup",
        "readlink",
        "stat-mode-body",
        "sha256-body",
        "stat-mode:taskmd-now",
        "sha256:taskmd-now",
        "cmp-fsmeta2",
        "cmp-stash",
        "tr-sanitize",
    ] {
        assert!(points.contains(&format!("{name}#1")), "{name}: {points:?}");
    }
    for (index, point) in points.iter().enumerate() {
        let number = [15, 2, 1][index % 3];
        let ran = held.run_rc("compare", point, number, "signal", "0");
        // hooks の一覧の find は、パイプの失敗の文が先に出る(take と同じ。旧版の測定にも在る形)。
        let err = if point.starts_with("find-hooks#") {
            format!("{TRAP}141・行 2001)\n")
        } else {
            String::new()
        };
        assert_eq!(
            (ran.code, ran.out.as_str(), ran.err.as_str(), ran.work),
            (20, "", err.as_str(), 0),
            "{point} {number}"
        );
    }
}

/// 前景の git が `KILL` で終わると、旧版の bash が知らせの行を出す(基準の容器で測った行と字面)。番号は、終わった子の
/// 番号。コマンド置換の中と、下のリポジトリの git では出ない。
#[test]
fn a_killed_foreground_git_is_announced_before_the_error() {
    let mut held = held_in(signal_world("include と下のリポジトリ"));
    let base = held.world.base.clone();
    let mut kill = |pattern: &str, sub: &str| {
        held.before_git(&format!(
            "case \" $* \" in {pattern}) echo $$ >> '{0}/pids'; echo $$ > '{0}/killed'; kill -KILL $$;; esac",
            base.display()
        ));
        let _ = std::fs::remove_file(base.join("killed"));
        let ran = held.run_rc(sub, "", 0, "", "0");
        let pid = std::fs::read_to_string(base.join("killed")).expect(pattern);
        assert_eq!(ran.work, 0, "{pattern}");
        (ran, pid.trim().to_string())
    };
    // 関数 `guard_git` の中の起動なので、知らせは関数の `2>` の先へ入る。画面に出るのは、その 1 行目を引用する
    // `diff` と `status` だけ。
    for (pattern, quoted) in [
        ("*' ls-files -s -z '*", None),
        ("*' update-index '*", None),
        ("*' for-each-ref '*", None),
        ("*' diff '*'exclude,literal'*", Some("diff")),
        ("*' status '*'exclude,literal'*", Some("status")),
        ("*' refs/stash '*", None),
        ("*' ls-files -o '*", None),
    ] {
        let (ran, pid) = kill(pattern, "compare");
        let notice = sites::NOTICE_GUARD_GIT;
        let line = format!(
            "implement-guard.sh: line {}: {pid:>5} {:<24}{}?\n",
            notice.line,
            super::strsignal(9),
            notice.command
        );
        let head = "ERROR [retake-failed] 5 要素を取り直せない: ";
        assert!(ran.err.starts_with(head), "{pattern}: {}", ran.err);
        match quoted {
            Some(name) => assert_eq!(ran.err, format!("{head}{name} が失敗した: {line}")),
            None => assert!(!ran.err.contains("Killed"), "{pattern}: {}", ran.err),
        }
        assert_eq!(ran.code, 33, "{pattern}");
    }
    for pattern in [
        "*' write-tree '*",
        "*' symbolic-ref '*",
        "*' diff '*' -- . '",
        "*' status '*' -- . '",
    ] {
        let (ran, _) = kill(pattern, "compare");
        assert!(
            ran.err.starts_with("ERROR [retake-failed] "),
            "{pattern}: {}",
            ran.err
        );
    }
    // 隔離した git config。`config-check` でも同じ文を出す。
    let isolated = "*' guard.depth '";
    let command = sites::NOTICE_ISOLATED.command;
    for sub in ["compare", "config-check"] {
        let (ran, _) = kill(isolated, sub);
        assert!(ran.err.contains(command), "{sub}: {}", ran.err);
    }
}

/// 下のリポジトリの作業ファイルが読めなければ、旧版が stderr を捨てない `sha256_file` の文を出す。
#[test]
fn unreadable_context_files_are_reported_like_the_old_version() {
    let mut held = held_in(signal_world("include と下のリポジトリ"));
    let state = held.state.clone();
    let mut run = |pattern: &str, file: &str, action: &str| {
        held.before_git(&format!(
            "case \" $* \" in {pattern}) for f in '{}'/.work-*/{file}; do {action}; done;; esac",
            state.display()
        ));
        let ran = held.run_rc("compare", "", 0, "", "0");
        let want = if file.starts_with("new/") { 20 } else { 33 };
        assert_eq!((ran.code, ran.work), (want, 0), "{file} {action}");
        ran.err
    };
    let failed = "ERROR [retake-failed] 5 要素を取り直せない: 下のリポジトリの状態を取得できない\n";
    for (pattern, file) in [
        ("*' status '*'exclude,literal'*", "context-1-stage.z"),
        ("*' diff '*' -- . '", "context-diff.bin"),
        ("*' status '*' -- . '", "context-status.z"),
    ] {
        assert_eq!(
            run(pattern, file, "rm \"$f\""),
            format!(
                "implement-guard.sh: line 386: {PLACE}/.work-<name>/{file}: No such file or directory\n{failed}"
            )
        );
        assert_eq!(
            run(pattern, file, "rm \"$f\"; mkdir \"$f\""),
            format!("sha256sum: -: Is a directory\n{failed}")
        );
    }
    // 一覧の最後の行を書けなくても、組の照合まで進む。照合の `cmp` と sha256 で止まる(基準の容器の旧版で測った)。
    let place = format!("{PLACE}/.work-<name>/new/6-contexts.txt: Is a directory\n");
    assert_eq!(
        run(
            "*' status '*' -- . '",
            "new/6-contexts.txt",
            "rm \"$f\"; mkdir \"$f\""
        ),
        format!(
            "implement-guard.sh: line 1485: {place}cmp: {place}sha256sum: -: Is a directory\n\
             ERROR [internal] 予期しない失敗(終了コード 1・行 386)\n\
             ERROR [internal] 予期しない失敗(終了コード 20・行 2967)\n"
        )
    );
}

/// 状態を集める git には、どれも組が渡る。設定を調べる git と、組を作る git には渡らない。
#[test]
fn every_collecting_git_receives_the_pairs() {
    let world = signal_world("include と下のリポジトリ");
    // stash があるときだけ、一覧を読む git(reflog show)が動く。
    std::fs::write(world.repo.join("a.txt"), b"stashed\n").unwrap();
    git_in(&world.repo, &["stash", "push", "-q", "-m", "s"], true);
    let mut held = held_in(world);
    let log = held.world.base.join("env-log");
    held.before_git(&format!(
        "printf '%s|%s|%s\\n' \"${{GIT_CONFIG_COUNT-}}\" \"${{GIT_ALLOW_PROTOCOL-}}\" \" $* \" >> '{}'",
        log.display()
    ));
    let ran = held.run_rc("compare", "", 0, "", "0");
    assert_eq!(ran.code, 0, "{}", ran.err);
    let text = std::fs::read_to_string(log).unwrap();
    let collecting = [
        " rev-parse --verify ",
        " ls-files ",
        " update-index ",
        " write-tree ",
        " symbolic-ref ",
        " for-each-ref ",
        " diff ",
        " status ",
        " hash-object ",
        " reflog show ",
        " --path-format=absolute --git-path config",
    ];
    let mut seen = 0;
    for line in text.lines() {
        let mut parts = line.splitn(3, '|');
        let (count, protocol, args) = (
            parts.next().unwrap(),
            parts.next().unwrap(),
            parts.next().unwrap(),
        );
        if count == "0" {
            // 隔離した読み取り。
            continue;
        }
        if collecting.iter().any(|name| args.contains(name)) {
            assert_eq!((count, protocol), ("26", "none"), "{args}");
            seen += 1;
        } else if !args.contains(" --show-scope ") {
            assert_eq!(count, "", "{args}");
        }
    }
    assert!(seen >= 12, "{seen}\n{text}");
    assert!(text.contains(" reflog show "), "{text}");
}

/// 集めている間に設定の名前が増えるか、設定を読めなくなったら、結果を使わない。
#[test]
fn a_changed_setting_while_collecting_stops_the_guard() {
    for (pattern, action, reason) in [
        (
            "*' diff '*'exclude,literal'*",
            "[ -e \"$BASE/done\" ] || { : > \"$BASE/done\"; printf '[hook \"late\"]\\n command = x\\n' >> \"$BASE/repo/.git/config\"; }",
            "集めている間に git の設定が変わった",
        ),
        (
            "*' status '*' -- . '",
            "[ -e \"$BASE/done\" ] || { : > \"$BASE/done\"; printf '[hook \"late\"]\\n command = x\\n' >> \"$BASE/repo/.git/modules/sub/config\"; }",
            "下のリポジトリの状態を取得できない",
        ),
        ("*' --show-scope '*", "exit 9", "git に渡す環境を作れない"),
    ] {
        let mut held = held_in(signal_world("include と下のリポジトリ"));
        let base = held.world.base.display().to_string();
        held.before_git(&format!(
            "BASE='{base}'; case \" $* \" in {pattern}) {action};; esac"
        ));
        let ran = held.run_rc("compare", "", 0, "", "0");
        assert_eq!(ran.code, 33, "{reason}: {}", ran.err);
        assert!(ran.err.contains(reason), "{reason}: {}", ran.err);
    }
}

/// 終わらない読み取りは、時間の上限で止める。
#[test]
fn a_reading_git_that_never_ends_is_stopped() {
    let mut held = held_in(signal_world("include と下のリポジトリ"));
    held.before_git("case \" $* \" in *' --show-scope '*) trap '' TERM; exec sleep 60;; esac");
    let begin = std::time::Instant::now();
    let ran = held.run_rc("compare", "", 0, "", "0");
    assert_eq!(ran.code, 33, "{}", ran.err);
    assert!(ran.err.contains("git に渡す環境を作れない"), "{}", ran.err);
    let spent = begin.elapsed().as_secs();
    assert!((10..40).contains(&spent), "{spent}");
}

/// 照合と取り直しの作業ファイルが途中で読めなくなると、旧版の bash と `cat` の文を出す。行と終了値は、基準の容器の
/// 旧版で測った。`config-check` も、照合の読み取りでは同じ文を出す。
#[test]
fn unreadable_work_files_are_reported_like_the_old_version() {
    let mut held = held_in(signal_world("include と下のリポジトリ"));
    let state = held.state.clone();
    let mut run = |sub: &str, pattern: &str, file: &str, action: &str| {
        held.before_git(&format!(
            "case \" $* \" in {pattern}) for f in '{}'/.work-*/{file}; do [ ! -f \"$f\" ] || {{ {action}; }}; done;; esac",
            state.display()
        ));
        let ran = held.run_rc(sub, "", 0, "", "0");
        assert_eq!(ran.work, 0, "{file} {action}");
        (ran.code, ran.err)
    };
    let (gone, folder) = ("rm \"$f\"", "rm \"$f\"; mkdir \"$f\"");
    let head = "*' rev-parse --verify --quiet HEAD '*";
    let open = |line: u32, file: &str| {
        format!(
            "implement-guard.sh: line {line}: {PLACE}/.work-<name>/{file}: No such file or directory\n"
        )
    };
    let read = |line: u32| {
        format!("implement-guard.sh: line {line}: read: read error: 0: Is a directory\n")
    };
    let failed = "ERROR [retake-failed] 5 要素を取り直せない: 下のリポジトリの状態を取得できない\n";
    let (sub_index, index) = ("context-1-stage.z", "context-0-stage.z");
    assert_eq!(
        run("compare", head, sub_index, gone),
        (
            33,
            open(1226, sub_index) + &open(1157, sub_index) + &open(386, sub_index) + failed
        )
    );
    assert_eq!(
        run("compare", head, sub_index, folder),
        (
            33,
            read(1241) + &read(1161) + "sha256sum: -: Is a directory\n" + failed
        )
    );
    assert_eq!(
        run("compare", head, index, gone).1,
        open(1226, index) + &open(1157, index)
    );
    assert_eq!(
        run("compare", head, index, folder).1,
        read(1241) + &read(1161)
    );
    let cat = |file: &str| format!("cat: {PLACE}/.work-<name>/{file}: No such file or directory\n");
    assert_eq!(
        run("compare", "*' guard.depth '", "depth.out", gone),
        (33, cat("depth.out"))
    );
    let hooks = "*' --git-path hooks '*";
    let (code, err) = run("compare", hooks, "refs.txt", gone);
    assert_eq!(code, 33);
    assert_eq!(
        err,
        open(2126, "refs.txt")
            + "ERROR [retake-failed] 5 要素を取り直せない: 4-meta.txt を書けない\n"
    );
    assert_eq!(run("compare", hooks, "refs.txt", folder), (0, read(2203)));
    // 未追跡の一覧は、読めた所まで(ここでは無し)で続ける。消えたと報告する(「同じ」にはしない)。
    let (code, err) = run("compare", "*' ls-files -o '*", "untracked.raw.z", folder);
    assert_eq!((code, err), (0, read(2246)));
    assert_eq!(
        run("config-check", head, sub_index, gone).1,
        open(1226, sub_index) + &open(1157, sub_index)
    );
    assert_eq!(
        run("config-check", head, sub_index, folder).1,
        read(1241) + &read(1161)
    );
}

/// 使い捨ての index を消せない・未追跡の一覧を書けないときの文(`rm`・bash・`sort`)。行と文は、基準の容器の旧版で
/// 測った。
#[test]
fn unwritable_work_files_are_reported_like_the_old_version() {
    let mut held = held_in(signal_world("根だけ"));
    let state = held.state.clone();
    let mut run = |pattern: &str, file: &str, action: &str| {
        held.before_git(&format!(
            "case \" $* \" in {pattern}) for d in '{}'/.work-*; do f=\"$d/{file}\"; {action}; done;; esac",
            state.display()
        ));
        let ran = held.run_rc("compare", "", 0, "", "0");
        assert_eq!(ran.work, 0, "{file} {action}");
        (ran.code, ran.err)
    };
    let failed = |why: &str| format!("ERROR [retake-failed] 5 要素を取り直せない: {why}\n");
    assert_eq!(
        run("*' ls-files -s '*", "index.tmp", "mkdir \"$f\""),
        (
            33,
            format!("rm: cannot remove '{PLACE}/.work-<name>/index.tmp': Is a directory\n")
                + &failed("使い捨ての index を作れない")
        )
    );
    let list = "*' ls-files -o '*";
    let open = |why: &str| {
        format!("implement-guard.sh: line 2249: {PLACE}/.work-<name>/untracked.z: {why}\n")
            + &failed("一覧を並べ替えられない")
    };
    assert_eq!(
        run(list, "untracked.z", "mkdir \"$f\""),
        (33, open("Is a directory"))
    );
    assert_eq!(
        run(list, "untracked.z", ": >\"$f\"; chmod 0 \"$f\""),
        (33, open("Permission denied"))
    );
}

/// 作業ファイルが空かの確かめは、旧版と同じくリンクの先を見る(空のファイルへのリンクで止まらない)。
#[test]
fn emptiness_checks_follow_links_like_the_old_version() {
    let mut held = held_in(signal_world("根だけ"));
    let state = held.state.clone();
    let empty = held.world.base.join("empty");
    std::fs::write(&empty, b"").unwrap();
    held.before_git(&format!(
        "case \" $* \" in *' guard.depth '*) for d in '{}'/.work-*; do ln -sf '{}' \"$d/depth.out\"; done;; esac",
        state.display(),
        empty.display()
    ));
    let ran = held.run_rc("compare", "", 0, "", "0");
    assert_eq!((ran.code, ran.err.as_str()), (0, ""));
}

/// `sort` の書き出しの失敗の段(基準の容器の `sort -z >/dev/full` で測った境目。数は NUL を含む行の長さ)。
#[cfg(target_os = "linux")]
#[test]
fn sorted_rows_fail_at_the_same_stage_as_sort() {
    use super::untracked::{SortFail, write_sorted};
    let write = |sizes: &[usize]| {
        let rows: Vec<Vec<u8>> = sizes.iter().map(|size| vec![b'a'; *size]).collect();
        write_sorted(b"/dev/full", &rows)
    };
    let full = 28;
    assert_eq!(write(&[]), Ok(()));
    for sizes in [
        &[1][..],
        &[4095],
        &[2000, 2096],
        &[2000, 2000, 96],
        &[10, 4086],
    ] {
        assert_eq!(write(sizes), Err(SortFail::Flush(full)), "{sizes:?}");
    }
    for sizes in [
        &[4096][..],
        &[4097],
        &[2000, 2097],
        &[2000, 2000, 97],
        &[10, 4087],
        &[8192],
        &[5, 9000],
        &[4096, 1],
        &[100, 4000],
    ] {
        assert_eq!(write(sizes), Err(SortFail::Write(full)), "{sizes:?}");
    }
}
