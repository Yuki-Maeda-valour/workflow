//! S3I-B の単体テスト。`cargo test -p dev-workflow-cli --example implement_guard_contract` で流れる。
//! - take の失敗の場所の表の各行が、固定した旧版のその行番号の行にあること。
//! - 連想配列の並びが、bash 5.2.21 で測った並び(2,743 個の鍵。ASCII でない鍵を含む)と同じこと。新しく作った表と、
//!   スカラーを `declare -A` で変えた表の両方。C の `char` が符号つきの機械(x86_64・Mac)の並びは
//!   `implement_guard_take_fixtures/assoc_order.tsv`、符号なしの機械(Linux aarch64)の並びは
//!   `assoc_order_unsigned.tsv`。どの機械でも両方を照らし、入口がこの機械の方を選ぶことも確かめる。
//! - 予算の境目・`execve` の失敗の文(基準の容器の bash で確かめた形)・子の環境の変数の規則。
//! - 記録の書き手(`4-meta.txt`・`config-origins.txt`・`config-contexts.txt`・`manifest.tsv`)と、道具のモックか
//!   LD_PRELOAD でしか起こせない失敗: 旧版で測った固定期待(`implement_guard_take_fixtures/expected_old_take.json`。
//!   番号・パス・sha256 を伏せた形)と、この実行物を子のプロセスとして起動した take の結果を照らす。
//! 番号と時刻まで含む記録のバイト列の一致は、比較器 `check_implement_guard_take.py` が、同じ配置の旧版の記録と
//! バイト単位で比べる。
use super::config_origins::assoc::{
    ASSOC_HASH_BUCKETS, Assoc, DEFAULT_HASH_BUCKETS, hash_string, hash_with_sign,
};
use super::config_origins::budget::{Budget, CONFIG_LIMIT};
use super::sites;
use super::vars::Vars;

const OLD: &[u8] = include_bytes!(
    "../../../../../../plugins/dev-workflow/skills/do-task/scripts/implement-guard.sh"
);
const ASSOC_ORDER: &str =
    include_str!("../../../../../ci/implement_guard_take_fixtures/assoc_order.tsv");
const ASSOC_ORDER_UNSIGNED: &str =
    include_str!("../../../../../ci/implement_guard_take_fixtures/assoc_order_unsigned.tsv");
const ASSOC_KEYS: &str =
    include_str!("../../../../../ci/implement_guard_take_fixtures/assoc_keys.txt");

#[test]
fn take_sites_match_the_old_script() {
    let lines: Vec<&[u8]> = OLD.split(|b| *b == b'\n').collect();
    for site in sites::TAKE_ALL {
        let line = lines[site.line as usize - 1];
        assert!(
            line.windows(site.text.len())
                .any(|w| w == site.text.as_bytes()),
            "{} (行 {}) に字面が無い: {}",
            site.name,
            site.line,
            site.text
        );
        assert!(site.err_line >= site.line);
    }
    let mut names: Vec<&str> = sites::ALL
        .iter()
        .chain(sites::TAKE_ALL.iter())
        .map(|s| s.name)
        .collect();
    let total = names.len();
    names.sort();
    names.dedup();
    assert_eq!(names.len(), total, "失敗の場所の名前が重なる");
}

fn measured(order: &str, kind: &str) -> Vec<Vec<u8>> {
    order
        .lines()
        .filter_map(|line| line.strip_prefix(kind))
        .filter_map(|rest| rest.strip_prefix('\t'))
        .map(|k| k.as_bytes().to_vec())
        .collect()
}

#[test]
fn assoc_order_matches_the_measured_bash() {
    let keys: Vec<&str> = ASSOC_KEYS.lines().collect();
    assert_eq!(keys.len(), 2743);
    let order_of = |mut table: Assoc<()>| {
        for key in &keys {
            table.insert(key.as_bytes(), ());
        }
        table.keys()
    };
    // この機械の C の `char` の符号(0xff を `char` にして負になるか)。
    let native_signed = (0xffu8 as std::os::raw::c_char) < 1;
    for (kind, buckets) in [
        ("fresh", ASSOC_HASH_BUCKETS),
        ("conv", DEFAULT_HASH_BUCKETS),
    ] {
        let signed = measured(ASSOC_ORDER, kind);
        let unsigned = measured(ASSOC_ORDER_UNSIGNED, kind);
        assert_eq!(signed.len(), keys.len(), "{kind} の測った件数(符号つき)");
        assert_eq!(unsigned.len(), keys.len(), "{kind} の測った件数(符号なし)");
        assert!(signed != unsigned, "{kind} の 2 つの固定期待が同じ");
        assert!(
            order_of(Assoc::with_hash(buckets, |k| hash_with_sign(k, true))) == signed,
            "{kind} の並びが bash と違う(char が符号つき)"
        );
        assert!(
            order_of(Assoc::with_hash(buckets, |k| hash_with_sign(k, false))) == unsigned,
            "{kind} の並びが bash と違う(char が符号なし)"
        );
        // 製品の入口は、この機械の `char` の符号の方を選ぶ。
        let native = if native_signed { &signed } else { &unsigned };
        assert!(
            order_of(Assoc::with_buckets(buckets)) == *native,
            "{kind} の並びが、この機械の char の符号(符号つき: {native_signed})の bash と違う"
        );
    }
    for key in &keys {
        let key = key.as_bytes();
        assert_eq!(hash_string(key), hash_with_sign(key, native_signed));
    }
}

#[test]
fn budget_boundaries_match_the_old_arithmetic() {
    // 残りちょうどは通り、+ 1 は落ちて累計が上限 + 1 で止まる(selftest N4 の境目と同じ規則)。
    let mut budget = Budget {
        git_cost: 10,
        ..Budget::default()
    };
    assert!(budget.reserve_bytes(CONFIG_LIMIT - 30));
    assert!(budget.reserve_git(3));
    assert_eq!(budget.read_bytes, CONFIG_LIMIT);
    assert!(!budget.reserve_git(1));
    assert_eq!(budget.read_bytes, CONFIG_LIMIT + 1);
    // 生成した設定の費用: 16G + D + 32N。
    let mut budget = Budget::default();
    assert_eq!(budget.generated(5, 7, 2), 5 * 16 + 7 + 2 * 32);
}

#[test]
fn script_variables_follow_bash_scoping() {
    let imported = vec![
        (b"rc".to_vec(), b"outer".to_vec()),
        (b"CTX_WT".to_vec(), b"x".to_vec()),
        (b"A-B".to_vec(), b"y".to_vec()),
    ];
    let mut vars = Vars::new(&imported, false);
    vars.set_array("CTX_WT");
    assert_eq!(vars.value("CTX_WT"), None);
    vars.enter();
    vars.local(&["rc"]);
    assert_eq!(vars.value("rc"), Some(b"outer".to_vec()));
    vars.set("rc", "1");
    assert_eq!(vars.value("rc"), Some(b"1".to_vec()));
    vars.leave();
    assert_eq!(vars.value("rc"), Some(b"outer".to_vec()));
    // 識別子でない名前は追わない(そのまま子へ渡る)。
    assert!(
        vars.child(1, false, false)
            .1
            .iter()
            .all(|(n, _)| n != b"A-B")
    );
}

#[test]
fn lineno_rebuilds_only_after_a_mark() {
    let mut vars = Vars::new(&[(b"LINENO".to_vec(), b"1".to_vec())], true);
    vars.fork_at(404);
    vars.fork_at(500);
    assert_eq!(vars.lineno, Some(404));
    vars.mark();
    vars.fork_at(600);
    assert_eq!(vars.lineno, Some(600));
    vars.remake_at(2545);
    assert_eq!(vars.lineno, Some(2545));
}

// ---- 道具のモックか LD_PRELOAD でしか起こせない失敗(Task 3.2) ----
//
// 旧版で起こした結果(`implement_guard_take_fixtures/expected_old_take.json`。`implement_guard_measure.py
// --write-take` が書く)と同じ地点を差し込み点で起こし、終了値・stdout・stderr(配置のパス・記録と印の名前・
// sha256 の値を置き換えた形)と、記録と印の数を照らす。take は cwd・umask・罠・fd を変えるので、この実行物を
// 子のプロセスとして起動し、`take_child` のテストだけを流す。

const EXPECTED_OLD_TAKE: &str =
    include_str!("../../../../../ci/implement_guard_take_fixtures/expected_old_take.json");
static TAKE_WORLDS: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
const GIT_ENV: [(&str, &str); 8] = [
    ("GIT_CONFIG_NOSYSTEM", "1"),
    ("GIT_AUTHOR_NAME", "a"),
    ("GIT_AUTHOR_EMAIL", "a@b"),
    ("GIT_COMMITTER_NAME", "a"),
    ("GIT_COMMITTER_EMAIL", "a@b"),
    ("GIT_AUTHOR_DATE", "2026-01-01T00:00:00Z"),
    ("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z"),
    ("LC_ALL", "C"),
];

pub(super) struct TakeWorld {
    pub(super) base: std::path::PathBuf,
    pub(super) repo: std::path::PathBuf,
}

impl Drop for TakeWorld {
    fn drop(&mut self) {
        let _ = std::process::Command::new("chmod")
            .args(["-R", "u+rwx"])
            .arg(&self.base)
            .status();
        let _ = std::fs::remove_dir_all(&self.base);
    }
}

/// `scripts/support_git.py` の `QUIET` と同じ。commit の後に裏で始まる手入れが、`.git` の削除と競り合わないようにする(#600)。
const NO_AUTO_MAINTENANCE: [&str; 6] = [
    "-c",
    "maintenance.auto=false",
    "-c",
    "gc.auto=0",
    "-c",
    "maintenance.autoDetach=false",
];

fn git_command(cwd: &std::path::Path, options: &[&str], args: &[&str]) -> std::process::Command {
    let mut command = std::process::Command::new("git");
    command
        .args(options)
        .args(args)
        .current_dir(cwd)
        .env("HOME", cwd)
        .env_remove("GIT_DIR")
        .envs(GIT_ENV);
    command
}

pub(super) fn git_in(cwd: &std::path::Path, args: &[&str], check: bool) {
    git_in_with(cwd, args, check, &[]);
}

/// `git_in` の本体。環境を足せる(下のテストが、同じ道を通って git の記録を取るため)。
fn git_in_with(cwd: &std::path::Path, args: &[&str], check: bool, env: &[(&str, &str)]) -> Vec<u8> {
    let done = git_command(cwd, &NO_AUTO_MAINTENANCE, args)
        .envs(env.iter().copied())
        .output()
        .unwrap();
    assert!(
        !check || done.status.success(),
        "配置の git {args:?} が失敗した"
    );
    done.stderr
}

#[test]
fn fixture_git_never_starts_background_maintenance() {
    let world = take_world("clean");
    let env = [("GIT_CONFIG_GLOBAL", "/dev/null"), ("GIT_TRACE", "2")];
    let starts_maintenance = |trace: Vec<u8>| {
        let trace = String::from_utf8_lossy(&trace).into_owned();
        assert!(trace.contains("built-in: git commit"), "{trace}");
        trace.contains("maintenance run") || trace.contains("gc --auto")
    };
    let commit = ["commit", "-q", "--allow-empty", "-m", "traced"];
    let quiet = git_in_with(&world.repo, &commit, true, &env);
    assert!(!starts_maintenance(quiet));
    // 対照: 指定の無い commit は手入れを起こす(裏で続けずに終わらせてから、配置を消す)。
    let control = git_command(
        &world.repo,
        &["-c", "maintenance.autoDetach=false"],
        &commit,
    )
    .envs(env)
    .output()
    .unwrap();
    assert!(control.status.success());
    assert!(starts_maintenance(control.stderr));
}

/// 比較器の `new_world`(と `layout_unmerged`)と同じ配置。
pub(super) fn take_world(layout: &str) -> TakeWorld {
    let home = std::env::var_os("HOME").expect("HOME");
    let n = TAKE_WORLDS.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
    let base =
        std::path::PathBuf::from(home).join(format!(".s3ib-unit-{}-{n}", std::process::id()));
    std::fs::create_dir_all(&base).unwrap();
    let base = std::fs::canonicalize(&base).unwrap();
    let repo = base.join("repo");
    for dir in [&repo, &base.join("home"), &base.join("state")] {
        std::fs::create_dir_all(dir).unwrap();
    }
    git_in(&repo, &["init", "-q", "-b", "main"], true);
    std::fs::write(repo.join("a.txt"), b"a\n").unwrap();
    git_in(&repo, &["add", "a.txt"], true);
    git_in(&repo, &["commit", "-q", "-m", "one"], true);
    std::fs::create_dir_all(repo.join("task")).unwrap();
    std::fs::write(repo.join("task/t.md"), b"# t\n- [ ] one\n- [ ] two\nbody\n").unwrap();
    for name in ["u1.txt", "u2.txt"] {
        std::fs::write(repo.join(name), format!("x-{name}\n")).unwrap();
    }
    fix_modes(&base);
    let append = |path: &std::path::Path, data: &[u8]| {
        use std::io::Write;
        let mut file = std::fs::OpenOptions::new().append(true).open(path).unwrap();
        file.write_all(data).unwrap();
    };
    let at = |rel: &str| base.join(rel).to_string_lossy().into_owned();
    match layout {
        "HEAD 無し" => {
            // 比較器の layout_no_head(commit をしない配置に a.txt をステージする)。
            std::fs::remove_dir_all(repo.join(".git")).unwrap();
            git_in(&repo, &["init", "-q", "-b", "main"], true);
            git_in(&repo, &["add", "a.txt"], true);
        }
        "include と includeIf" => {
            std::fs::write(
                base.join("inc.cfg"),
                b"[user]\n\tname = x\n[include]\n\tpath = inc2.cfg\n",
            )
            .unwrap();
            std::fs::write(base.join("inc2.cfg"), b"[core]\n\tabbrev = 12\n").unwrap();
            let text = format!(
                "[include]\n\tpath = {}\n[includeIf \"onbranch:main\"]\n\tpath = {}\n[includeIf \"gitdir:/nowhere/\"]\n\tpath = missing.cfg\n",
                at("inc.cfg"),
                at("onbranch.cfg")
            );
            append(&repo.join(".git/config"), text.as_bytes());
            std::fs::write(base.join("onbranch.cfg"), b"[core]\n\tautocrlf = false\n").unwrap();
        }
        "リンクを通る include" => {
            std::fs::create_dir(base.join("cfgdir")).unwrap();
            std::fs::write(base.join("cfgdir/a.cfg"), b"[include]\n\tpath = b.cfg\n").unwrap();
            std::fs::write(base.join("cfgdir/b.cfg"), b"[core]\n\tabbrev = 9\n").unwrap();
            std::os::unix::fs::symlink("cfgdir", base.join("alias")).unwrap();
            let text = format!("[include]\n\tpath = {}\n", at("alias/a.cfg"));
            append(&repo.join(".git/config"), text.as_bytes());
        }
        "下のリポジトリと .gitmodules" => {
            let src = base.join("subsrc");
            std::fs::create_dir(&src).unwrap();
            git_in(&src, &["init", "-q", "-b", "main"], true);
            std::fs::write(src.join("x"), b"x\n").unwrap();
            git_in(&src, &["add", "x"], true);
            git_in(&src, &["commit", "-q", "-m", "s"], true);
            // url は相対(比較器の layout_submodule と同じ。.gitmodules の長さを配置のパスに依らせない)
            git_in(
                &repo,
                &[
                    "-c",
                    "protocol.file.allow=always",
                    "submodule",
                    "add",
                    "-q",
                    "../subsrc",
                    "sub",
                ],
                true,
            );
            git_in(&repo, &["commit", "-q", "-m", "sub"], true);
            std::fs::write(repo.join("sub/x"), b"dirty\n").unwrap();
        }
        "リンクと下のリポジトリと FIFO の未追跡" => {
            std::os::unix::fs::symlink("a.txt", repo.join("ln")).unwrap();
            std::os::unix::fs::symlink("nowhere", repo.join("dangling")).unwrap();
            let nested = repo.join("nested");
            std::fs::create_dir(&nested).unwrap();
            std::fs::set_permissions(&nested, std::os::unix::fs::PermissionsExt::from_mode(0o755))
                .unwrap();
            git_in(&nested, &["init", "-q", "-b", "main"], true);
            std::fs::write(nested.join("n.txt"), b"n\n").unwrap();
            dev_workflow_platform::implement_guard::make_fifo(
                repo.join("fifo").to_string_lossy().as_bytes(),
                0o644,
            )
            .unwrap();
        }
        "読めない未追跡と mode 444" => {
            use std::os::unix::fs::PermissionsExt;
            for (name, mode) in [("secret.txt", 0o000), ("m444.txt", 0o444)] {
                let path = repo.join(name);
                std::fs::write(&path, if mode == 0 { &b"s\n"[..] } else { b"m\n" }).unwrap();
                std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
            }
        }
        "detached と hooks がファイル" => {
            git_in(&repo, &["checkout", "-q", "--detach"], true);
            let _ = std::fs::remove_dir_all(repo.join(".git/hooks"));
            std::fs::write(repo.join(".git/hooks"), b"x\n").unwrap();
        }
        _ => {}
    }
    if layout == "unmerged" {
        git_in(&repo, &["checkout", "-q", "-b", "other"], true);
        std::fs::write(repo.join("a.txt"), b"other\n").unwrap();
        git_in(&repo, &["commit", "-q", "-am", "o"], true);
        git_in(&repo, &["checkout", "-q", "main"], true);
        std::fs::write(repo.join("a.txt"), b"main\n").unwrap();
        git_in(&repo, &["commit", "-q", "-am", "m"], true);
        git_in(&repo, &["merge", "-q", "other"], false);
    }
    TakeWorld { base, repo }
}

/// 作ったファイルを 0644 にする(比較器と測定は umask 022 の容器で作る。テストの umask に依らない)。
fn fix_modes(dir: &std::path::Path) {
    use std::os::unix::fs::PermissionsExt;
    for entry in std::fs::read_dir(dir).unwrap().flatten() {
        let path = entry.path();
        let kind = std::fs::symlink_metadata(&path).unwrap().file_type();
        if kind.is_dir() && entry.file_name() != ".git" {
            fix_modes(&path);
        } else if kind.is_file() {
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
        }
    }
}

/// `implement_guard_measure.py` の `normalize_take_text` と同じ置き換え。
pub(super) fn normalize_take(data: &[u8], base: &std::path::Path) -> String {
    let mut text = String::from_utf8_lossy(data).into_owned();
    text = text.replace(&base.to_string_lossy().into_owned(), "<base>");
    for head in ["guard-", "owner-"] {
        let mut out = String::new();
        let mut rest = text.as_str();
        while let Some(index) = rest.find(head) {
            let (before, after) = rest.split_at(index);
            out.push_str(before);
            let tail = &after[head.len()..];
            if tail.len() >= 6 && tail.as_bytes()[..6].iter().all(u8::is_ascii_alphanumeric) {
                out.push_str(head);
                out.push_str("<id>");
                rest = &tail[6..];
            } else {
                out.push_str(head);
                rest = tail;
            }
        }
        out.push_str(rest);
        text = out;
    }
    let bytes = text.as_bytes();
    let mut out = String::new();
    let mut i = 0;
    while i < bytes.len() {
        let hex = |b: u8| b.is_ascii_digit() || (b'a'..=b'f').contains(&b);
        if hex(bytes[i]) && (i == 0 || !hex(bytes[i - 1])) {
            let mut j = i;
            while j < bytes.len() && hex(bytes[j]) {
                j += 1;
            }
            if j - i == 64 {
                out.push_str("<sha>");
                i = j;
                continue;
            }
            out.push_str(&text[i..j]);
            i = j;
            continue;
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// PATH の先頭に置く git の包み(`base/pids` に自分の pid を足してから、本物を同じ pid で動かす)。PATH の値を返す。
pub(super) fn pid_recording_git(world: &TakeWorld) -> String {
    use std::os::unix::fs::PermissionsExt;
    let path = std::env::var("PATH").unwrap();
    let real = path
        .split(':')
        .map(|dir| std::path::Path::new(dir).join("git"))
        .find(|p| p.is_file())
        .unwrap();
    let bin = world.base.join("pidbin");
    std::fs::create_dir(&bin).unwrap();
    let text = format!(
        "#!/bin/sh\necho $$ >> '{}'\nexec '{}' \"$@\"\n",
        world.base.join("pids").display(),
        real.display()
    );
    std::fs::write(bin.join("git"), text).unwrap();
    std::fs::set_permissions(bin.join("git"), std::fs::Permissions::from_mode(0o755)).unwrap();
    format!("{}:{path}", bin.display())
}

/// `No record of process <pid>` の番号が、最後に起動した git の pid と同じことを確かめて伏せる。
fn mask_last_child(world: &TakeWorld, err: &[u8]) -> Vec<u8> {
    let text = String::from_utf8_lossy(err).into_owned();
    let head = "No record of process ";
    let Some(index) = text.find(head) else {
        return err.to_vec();
    };
    let start = index + head.len();
    let end = text[start..]
        .find(|c: char| !c.is_ascii_digit())
        .map_or(text.len(), |n| start + n);
    let pids = std::fs::read_to_string(world.base.join("pids")).unwrap();
    assert_eq!(
        Some(&text[start..end]),
        pids.lines().last(),
        "直前の子の pid"
    );
    format!("{}<pid>{}", &text[..start], &text[end..]).into_bytes()
}

fn take_child_name() -> String {
    let path = module_path!();
    let inner = path.split_once("::").map(|(_, rest)| rest).unwrap_or(path);
    format!("{inner}::take_child")
}

/// 子のプロセスで take を差し込み点つきで流す。終了値・stdout・stderr を返す。
pub(super) fn run_take_child(
    world: &TakeWorld,
    point: &str,
    errno: i64,
    side: &str,
    extra: &[(&str, &str)],
) -> (i32, Vec<u8>, Vec<u8>) {
    let spec = world.base.join("child.spec");
    let out = world.base.join("child.out");
    let err = world.base.join("child.err");
    let place = world.base.join("state/dev-workflow");
    let fields = [
        point.to_string(),
        errno.to_string(),
        side.to_string(),
        out.to_string_lossy().into_owned(),
        err.to_string_lossy().into_owned(),
        world.repo.to_string_lossy().into_owned(),
        "task/t.md".to_string(),
        place.to_string_lossy().into_owned(),
    ];
    std::fs::write(&spec, fields.join("\n")).unwrap();
    let done = std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            &take_child_name(),
            "--nocapture",
            "--test-threads=1",
        ])
        .current_dir(&world.repo)
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("HOME", world.base.join("home"))
        .env("XDG_STATE_HOME", world.base.join("state"))
        .env("LANG", "C.UTF-8")
        .env("S3IB_TAKE_CHILD", &spec)
        .envs(extra.iter().copied())
        .stdin(std::process::Stdio::null())
        .output()
        .unwrap();
    let code = done.status.code().unwrap_or(-1);
    (
        code,
        std::fs::read(&out).unwrap_or_default(),
        std::fs::read(&err).unwrap_or_default(),
    )
}

/// 子のプロセスの入口。環境の `S3IB_TAKE_CHILD`(差し込み点の書き付け)が無ければ何もしない。
#[test]
fn take_child() {
    use dev_workflow_platform::implement_guard as os;
    use std::os::fd::AsRawFd;
    let Some(spec) = std::env::var_os("S3IB_TAKE_CHILD") else {
        return;
    };
    let text = std::fs::read_to_string(spec).unwrap();
    let fields: Vec<String> = text.split('\n').map(str::to_string).collect();
    let [point, errno, side, out, err, cwd, task, place] = <[String; 8]>::try_from(fields).unwrap();
    let errno: i32 = errno.parse().unwrap();
    if point.starts_with("fail:fork:") {
        // 書き手を起動できないのに FIFO を開くと戻らない。その回帰を、止まらずに失敗(124)で見つける。
        std::thread::spawn(|| {
            std::thread::sleep(std::time::Duration::from_secs(120));
            std::process::exit(124);
        });
    }
    for (path, fd) in [(&out, 1), (&err, 2)] {
        let file = os::open_redirect(path.as_bytes(), os::Redirect::Write).unwrap();
        os::dup_onto(file.as_raw_fd(), fd).unwrap();
    }
    // 差し込み点は「名前#何回目」(省けば 1 回目)。side: 空は失敗の errno・signal は道具の地点の信号(-番号)・
    // log:<パス> は通った差し込み点の名前を全部書く(地点の並びを測る)・dir と link は印の名前にエントリを置く。
    let (point_name, occurrence) = match point.rsplit_once('#') {
        Some((name, n)) => (name.to_string(), n.parse::<usize>().unwrap()),
        None => (point.clone(), 1),
    };
    let mut seen = 0;
    // `hold:<置き場>:<地点>`=その地点の最初の回に、`rm` が消せない物を置く。差し込み点では、番号が 0 でなければ信号。
    let mut hold = side.strip_prefix("hold:").map(str::to_string);
    let hook: super::shell::Hook = Box::new(move |name: &str| {
        if let Some((folder, at)) = hold.as_deref().and_then(|h| h.split_once(':'))
            && at == name
        {
            hold_folder(std::path::Path::new(&place), folder);
            hold = None;
        }
        if let Some(log) = side.strip_prefix("log:") {
            use std::io::Write;
            let mut file = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(log)
                .unwrap();
            writeln!(file, "{name}").unwrap();
            return None;
        }
        if name != point_name {
            return None;
        }
        seen += 1;
        // 何回目の 0 は「毎回」(旧版の LD_PRELOAD が、当たる open を毎回失敗させるのと同じ)。
        if occurrence != 0 && seen != occurrence {
            return None;
        }
        if side.is_empty() {
            return Some(errno);
        }
        if side == "soon" {
            // 少し後に、このスレッドへ本物の信号を送る(待っている `waitpid` を起こす)。送り手は、このプロセスの子にしない。
            let thread = std::fs::read_link("/proc/thread-self").unwrap();
            let thread = thread.file_name().unwrap().to_string_lossy().into_owned();
            let script = format!("(sleep 0.3; kill -{errno} {thread}) >/dev/null 2>&1 &");
            let sent = std::process::Command::new("/bin/sh")
                .args(["-c", &script])
                .status()
                .unwrap();
            assert!(sent.success());
            return None;
        }
        if side == "pending" {
            // 次の区切りで罠が動く(差し込み点では、まだ確かめない)。
            os::simulate_trap(errno);
            return None;
        }
        if side == "signal" || side.starts_with("hold:") {
            return (errno != 0).then_some(-errno);
        }
        if side == "fifo" {
            // 記録の snapshot に通常でない物(FIFO)を置く(旧版の「終わりの rm -rf "$WORK" の偽」と同じ場面)。
            for entry in std::fs::read_dir(&place).unwrap().flatten() {
                let name = entry.file_name().to_string_lossy().into_owned();
                if name.starts_with("guard-") {
                    let fifo = std::path::Path::new(&place)
                        .join(&name)
                        .join("snapshot/zz-fifo");
                    os::make_fifo(fifo.to_string_lossy().as_bytes(), 0o644).unwrap();
                }
            }
            return None;
        }
        // 記録の名前(guard-XXXXXX)から印の名前を決め、そこにフォルダかリンクを置く(旧版の「名前を決めた
        // mktemp のモック」と同じ場面。印を書く前に置けば、旧版で前から在ったのと同じに見える)。
        let entries = std::fs::read_dir(&place).unwrap();
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if let Some(suffix) = name.strip_prefix("guard-") {
                let mark = std::path::Path::new(&place).join(format!("owner-{suffix}"));
                if side == "dir" {
                    std::fs::create_dir(&mark).unwrap();
                } else {
                    std::os::unix::fs::symlink("none", &mark).unwrap();
                }
            }
        }
        None
    });
    let argv: Vec<std::ffi::OsString> = ["take", "--cwd", &cwd, "--task-md", &task]
        .iter()
        .map(std::ffi::OsString::from)
        .collect();
    let code = super::main_entry_with(&argv, Some(hook));
    // 起動した子を残したまま終わらない(旧版は、どの道でも子の終わりを待つ)。
    let left = children();
    if !left.is_empty() {
        eprintln!("残った子: {left:?}");
        std::process::exit(LEFT_CHILD);
    }
    std::process::exit(i32::from(code));
}

/// 子を残して終わったことを表す、テストの子の終了値。
const LEFT_CHILD: i32 = 98;

/// このプロセスの、まだ回収していない子(調べられる機械だけ)。
fn children() -> Vec<String> {
    let mut found = Vec::new();
    for task in std::fs::read_dir("/proc/self/task")
        .into_iter()
        .flatten()
        .flatten()
    {
        let text = std::fs::read_to_string(task.path().join("children")).unwrap_or_default();
        found.extend(text.split_whitespace().map(str::to_string));
    }
    found
}

/// 上限つきの読み取りの git を起動した直後に信号を受けたとき、git を残さず、作業用のフォルダも残さない(#580)。
#[test]
fn a_signal_right_after_the_bounded_git_leaves_no_child() {
    use dev_workflow_platform::implement_guard as os;
    let point = "fail:git:bounded-writer";
    let world = take_world("下のリポジトリと .gitmodules");
    let log = world.base.join("points");
    let side = format!("log:{}", log.display());
    assert_eq!(run_take_child(&world, "none", 0, &side, &[]).0, 0);
    let count = std::fs::read_to_string(&log)
        .unwrap()
        .lines()
        .filter(|name| *name == point)
        .count();
    assert!(count > 1);
    for number in 1..=count {
        for signal in [os::SIGTERM, os::SIGINT, os::SIGHUP] {
            let world = take_world("下のリポジトリと .gitmodules");
            let at = format!("{point}#{number}");
            let (code, out, err) = run_take_child(&world, &at, i64::from(signal), "pending", &[]);
            assert_eq!(
                (code, out, err),
                (20, Vec::new(), Vec::new()),
                "{at} {signal}"
            );
            let left =
                std::fs::read_dir(world.base.join("state/dev-workflow")).map_or(0, Iterator::count);
            assert_eq!(left, 0, "{at} {signal}");
        }
    }
}

/// 上限つきの読み取りを終え、git の終わりを待っている間に信号を受けたとき、git を残さず、すぐに終わる(#580)。
/// git は、出力を閉じた後も終わらない物に替える。
#[test]
fn a_signal_while_waiting_for_the_bounded_git_leaves_no_child() {
    use dev_workflow_platform::implement_guard as os;
    use std::os::unix::fs::PermissionsExt;
    // 信号を待つスレッドへ送るために、その番号を /proc で調べる。
    if !std::path::Path::new("/proc/self/task").is_dir() {
        return;
    }
    let path = std::env::var("PATH").unwrap();
    let real = std::env::split_paths(&path)
        .map(|folder| folder.join("git"))
        .find(|git| git.is_file())
        .unwrap();
    for signal in [os::SIGTERM, os::SIGINT, os::SIGHUP] {
        let world = take_world("下のリポジトリと .gitmodules");
        let bin = world.base.join("slow");
        std::fs::create_dir(&bin).unwrap();
        let git = bin.join("git");
        let text = format!(
            "#!/bin/sh\ncase \" $* \" in *' --stage '*) '{0}' \"$@\"; exec sleep 60 >&-;; esac\nexec '{0}' \"$@\"\n",
            real.display()
        );
        std::fs::write(&git, text).unwrap();
        std::fs::set_permissions(&git, std::fs::Permissions::from_mode(0o755)).unwrap();
        let search = format!("{}:{path}", bin.display());
        let started = std::time::Instant::now();
        let (code, out, err) = run_take_child(
            &world,
            "fail:bounded-wait",
            i64::from(signal),
            "soon",
            &[("PATH", &search)],
        );
        assert_eq!((code, out, err), (20, Vec::new(), Vec::new()), "{signal}");
        assert!(started.elapsed().as_secs() < 30, "{signal}");
        let left =
            std::fs::read_dir(world.base.join("state/dev-workflow")).map_or(0, Iterator::count);
        assert_eq!(left, 0, "{signal}");
    }
}

/// 記録の中の `folder`。
fn held_folders(place: &std::path::Path, folder: &str) -> Vec<std::path::PathBuf> {
    std::fs::read_dir(place)
        .unwrap()
        .map(|entry| entry.unwrap().path().join(folder))
        .filter(|path| path.is_dir())
        .collect()
}

/// 記録の中の `folder` に、`rm` が消せない物(書けないフォルダの中のファイル)を置く。
fn hold_folder(place: &std::path::Path, folder: &str) {
    use std::os::unix::fs::PermissionsExt;
    let folders = held_folders(place, folder);
    assert_eq!(folders.len(), 1, "記録が 1 つ在る地点で置く");
    let held = folders[0].join("held");
    std::fs::create_dir(&held).unwrap();
    std::fs::write(held.join("x"), "").unwrap();
    std::fs::set_permissions(&held, std::fs::Permissions::from_mode(0o500)).unwrap();
}

/// 後始末の `rm` が失敗するときの、文の並びと終了値(#580。基準の容器の旧版で測った)。
#[test]
fn a_folder_that_stays_ends_like_the_old_version() {
    use dev_workflow_platform::implement_guard as os;
    use std::os::unix::fs::PermissionsExt;
    // 旧版を測ったのは Linux の基準の容器だけ。
    if !cfg!(target_os = "linux") {
        return;
    }
    let (term, int, hup) = (os::SIGTERM, os::SIGINT, 1);
    let git = "git:ls-files-other";
    let (end, trap) = ("rm-work-end", "trap-rm-work");
    let cases: &[(&str, &str, i32, &str)] = &[
        // 終わりの `rm`(行 2659)だけが失敗する。
        (".work", end, 0, "rm 2659 rm"),
        // 終わりの `rm` の最中に信号を受ける。
        (".work", end, term, "rm rm rm"),
        (".work", end, hup, "rm rm rm"),
        (".work", end, int, "rm rm 300 rm"),
        // EXIT の罠の `rm` の最中に信号を受ける。
        (".work", trap, term, "rm 2659 rm rm pop"),
        (".work", trap, hup, "rm 2659 rm rm pop"),
        (".work", trap, int, "rm 2659 rm rm pop"),
        // git の間に信号を受ける。
        (".work", git, term, "rm 300 rm"),
        (".work", git, hup, "rm 300 rm"),
        (".work", git, int, "rm 300 rm"),
        ("snapshot", git, term, "rm 301 rm"),
        ("snapshot", git, hup, "rm 301 rm"),
        ("snapshot", git, int, "rm 301 rm"),
    ];
    for (folder, point, signal, expected) in cases {
        let world = take_world("clean");
        let side = format!("hold:{folder}:{git}");
        let (code, out, err) = run_take_child(&world, point, i64::from(*signal), &side, &[]);
        for path in held_folders(&world.base.join("state/dev-workflow"), folder) {
            let open = std::fs::Permissions::from_mode(0o700);
            std::fs::set_permissions(path.join("held"), open).unwrap();
        }
        let text = String::from_utf8(err).unwrap();
        let lines: Vec<&str> = text
            .lines()
            .map(|line| {
                if line.starts_with("rm: cannot remove '") && line.ends_with("held/x': Permission denied") {
                    "rm"
                } else if line
                    == "implement-guard.sh: line 1: pop_var_context: head of shell_variables not a function context"
                {
                    "pop"
                } else {
                    line.strip_prefix("ERROR [internal] 予期しない失敗(終了コード 1・行 ")
                        .and_then(|rest| rest.strip_suffix(')'))
                        .unwrap_or(line)
                }
            })
            .collect();
        assert_eq!(lines.join(" "), *expected, "{folder} {point} {signal}");
        assert_eq!(
            (code, out.is_empty()),
            (1, true),
            "{folder} {point} {signal}"
        );
    }
}

#[test]
fn take_faults_match_the_measured_old_version() {
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_TAKE).unwrap();
    let faults = data["faults"].as_array().unwrap();
    assert!(!faults.is_empty());
    let mut checked = 0;
    for record in faults {
        // LD_PRELOAD で起こした失敗の文(GNU の rm の文)は、Linux の旧版で測った物なので、Linux だけで照らす。
        if !cfg!(target_os = "linux")
            && ["preload:", "fork:"]
                .iter()
                .any(|head| record["old"].as_str().unwrap_or("").starts_with(head))
        {
            continue;
        }
        checked += 1;
        let world = take_world(record["layout"].as_str().unwrap());
        if record.get("meta").is_some() {
            // 4-meta.txt も照らす故障は、git の版で変わる hooks の見本を消して流す(測定と同じ)。
            std::fs::remove_dir_all(world.repo.join(".git/hooks")).unwrap();
        }
        // fork の失敗の文の pid は、直前に作った子の番号。git の包みに自分の pid を書かせ、最後の番号と照らしてから
        // 伏せる(06:58 の決定)。
        let forked = record["old"].as_str().unwrap_or("").starts_with("fork:");
        let mut extra: Vec<(&str, &str)> = Vec::new();
        let search = forked.then(|| pid_recording_git(&world));
        if let Some(search) = &search {
            extra.push(("PATH", search));
        }
        let (code, out, mut err) = run_take_child(
            &world,
            record["point"].as_str().unwrap(),
            record["errno"].as_i64().unwrap(),
            record["side"].as_str().unwrap(),
            &extra,
        );
        if forked {
            err = mask_last_child(&world, &err);
        }
        let place = world.base.join("state/dev-workflow");
        let names: Vec<String> = std::fs::read_dir(&place)
            .map(|entries| {
                entries
                    .flatten()
                    .map(|e| e.file_name().to_string_lossy().into_owned())
                    .collect()
            })
            .unwrap_or_default();
        let count = |head: &str| names.iter().filter(|n| n.starts_with(head)).count() as i64;
        let label = record["fault"].as_str().unwrap();
        assert_eq!(
            i64::from(code),
            record["rc"].as_i64().unwrap(),
            "{label}: 終了値"
        );
        assert_eq!(
            normalize_take(&out, &world.base),
            record["stdout"].as_str().unwrap(),
            "{label}: stdout"
        );
        assert_eq!(
            normalize_take(&err, &world.base),
            record["stderr"].as_str().unwrap(),
            "{label}: stderr"
        );
        assert_eq!(
            count("guard-"),
            record["states"].as_i64().unwrap(),
            "{label}: 記録の数"
        );
        assert_eq!(
            count("owner-"),
            record["marks"].as_i64().unwrap(),
            "{label}: 印の数"
        );
        if let Some(want) = record["meta"].as_str().filter(|m| !m.is_empty()) {
            // 4-meta.txt の特殊な値(config-digest の (読めない) など)も照らす。
            let state = String::from_utf8_lossy(&out)
                .lines()
                .find_map(|l| l.strip_prefix("STATE_DIR=").map(str::to_string))
                .unwrap();
            let meta =
                std::fs::read(std::path::Path::new(&state).join("snapshot/4-meta.txt")).unwrap();
            assert_eq!(
                normalize_record(&meta, &world.base),
                want,
                "{label}: 4-meta.txt"
            );
        }
    }
    assert!(checked > 0);
}

/// `implement_guard_measure.py` の `normalize_record` と同じ置き換え(配置より上の node の行を落とし、番号を伏せる)。
fn normalize_record(data: &[u8], base: &std::path::Path) -> String {
    let base_text = base.to_string_lossy().into_owned();
    let text = String::from_utf8_lossy(data).into_owned();
    let mut lines = Vec::new();
    for line in text.split('\n') {
        if let Some(rest) = line.strip_prefix("node\t") {
            let mut parts: Vec<&str> = std::iter::once("node").chain(rest.split('\t')).collect();
            let last = parts.last().copied().unwrap_or("");
            if last != base_text && !last.starts_with(&format!("{base_text}/")) {
                continue;
            }
            if parts.len() > 2 {
                parts[2] = "<id>";
            }
            lines.push(parts.join("\t"));
        } else {
            lines.push(line.to_string());
        }
    }
    let text = normalize_take(lines.join("\n").as_bytes(), base);
    let bytes = text.as_bytes();
    let hex = |b: u8| b.is_ascii_digit() || (b'a'..=b'f').contains(&b);
    let mut out = String::new();
    let mut i = 0;
    while i < bytes.len() {
        if hex(bytes[i]) && (i == 0 || !hex(bytes[i - 1])) {
            let mut j = i;
            while j < bytes.len() && hex(bytes[j]) {
                j += 1;
            }
            out.push_str(if j - i == 40 { "<oid>" } else { &text[i..j] });
            i = j;
            continue;
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// 記録の書き手(Task 2.4b・2.5): 固定の配置で Rust の take が書いた `4-meta.txt`・`config-origins.txt`・
/// `config-contexts.txt`・`manifest.tsv` が、同じ配置で旧版が書いたバイト列(番号・パス・sha256 を伏せた形)と
/// 同じ。Linux だけ(Mac の Git は system の設定の場所と版に依る欄が違う)。
#[test]
fn take_records_match_the_measured_old_version() {
    if !cfg!(target_os = "linux") {
        return;
    }
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_TAKE).unwrap();
    let records = data["records"].as_array().unwrap();
    assert_eq!(records.len(), 8);
    for record in records {
        let label = record["layout"].as_str().unwrap();
        let world = take_world(label);
        if label != "detached と hooks がファイル" {
            for hooks in [
                world.repo.join(".git/hooks"),
                world.repo.join(".git/modules/sub/hooks"),
            ] {
                let _ = std::fs::remove_dir_all(hooks);
            }
        }
        let (code, out, err) = run_take_child(&world, "", 0, "", &[("GIT_CONFIG_NOSYSTEM", "1")]);
        assert_eq!(
            code,
            0,
            "{label}: take が失敗した: {}",
            String::from_utf8_lossy(&err)
        );
        let state = String::from_utf8_lossy(&out)
            .lines()
            .find_map(|l| l.strip_prefix("STATE_DIR=").map(str::to_string))
            .unwrap();
        for (name, want) in record["files"].as_object().unwrap() {
            let got = std::fs::read(std::path::Path::new(&state).join(name)).unwrap();
            assert_eq!(
                normalize_record(&got, &world.base),
                want.as_str().unwrap(),
                "{label}: {name}"
            );
        }
    }
}

// ---- 上限つきの読み取りの境目(Task 2.4a) ----
//
// 旧版の `bounded_config_stdout`(関数だけを取り出して bash で呼ぶ。`implement_guard_measure.py --write-take` の
// `bounded`)と、Rust の `bounded_stdout` を、同じ書き手(`git cat-file blob <長さ n の blob>`)と上限で流し、
// 返す値・`BOUNDED_SIZE`・保存先の長さを照らす。dd の失敗は、旧版は偽の dd、Rust は差し込み点で起こす。

/// 子のプロセスの入口(`S3IB_BOUNDED_CHILD` の書き付けが無ければ何もしない)。
#[test]
fn bounded_child() {
    let Some(spec) = std::env::var_os("S3IB_BOUNDED_CHILD") else {
        return;
    };
    let text = std::fs::read_to_string(spec).unwrap();
    let fields: Vec<String> = text.split('\n').map(str::to_string).collect();
    let [work, top, out, limit, oid, fault, result] = <[String; 7]>::try_from(fields).unwrap();
    let raw = dev_workflow_platform::implement_guard::raw_environment();
    let imported = super::childenv::imported(&raw);
    let mut context = super::Context {
        path: super::childenv::lookup(&imported, "PATH").map(<[u8]>::to_vec),
        ..super::Context::default()
    };
    context.startup.raw = raw;
    context.startup.cwd = Some(top.as_bytes().to_vec());
    let mut shell = super::shell::Shell::new(Box::new(super::stdio::RealIo));
    shell.sub = Some(super::shell::Sub::Take);
    if !fault.is_empty() {
        let fault = fault.clone();
        shell.hook = Some(Box::new(move |name: &str| (name == fault).then_some(5)));
    }
    shell.work = Some(work.as_bytes().to_vec());
    let runner = super::git::Runner::new(&context.startup, context.path.as_deref());
    let vars = super::vars::Vars::new(&imported, false);
    let mut take = super::take::Take {
        function_line: 0,
        shell: &mut shell,
        context: &context,
        runner,
        vars,
        g: super::take::Globals::default(),
        config: super::config_origins::State::default(),
        fd6_replaced: false,
        loop_fds: Vec::new(),
        meta_sink: None,
    };
    take.g.top = top.as_bytes().to_vec();
    take.config.parse_seq = 1;
    let rest = vec![b"cat-file".to_vec(), b"blob".to_vec(), oid.into_bytes()];
    let rc = take
        .bounded_stdout(
            out.as_bytes(),
            limit.parse().unwrap(),
            super::config_origins::bounded::Mode::Effective,
            rest,
        )
        .unwrap_or(-1);
    let size = take
        .g
        .bounded_size
        .map(|s| s.to_string())
        .unwrap_or_default();
    let len = std::fs::metadata(&out).map(|m| m.len()).unwrap_or(0);
    std::fs::write(result, format!("{rc} {size} {len}")).unwrap();
    std::process::exit(0);
}

/// bash の文の先頭の「<名前>: line <行>: 」を外す(無ければそのまま)。
fn strip_line_prefix(line: &str) -> &str {
    if let Some(index) = line.find(": line ") {
        let rest = &line[index + ": line ".len()..];
        let digits = rest.bytes().take_while(u8::is_ascii_digit).count();
        if digits > 0 && rest[digits..].starts_with(": ") {
            return &rest[digits + 2..];
        }
    }
    line
}

#[test]
fn bounded_reads_match_the_measured_old_version() {
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_TAKE).unwrap();
    let cases = data["bounded"].as_array().unwrap();
    assert!(!cases.is_empty());
    for case in cases {
        let world = take_world("clean");
        let n = case["n"].as_u64().unwrap() as usize;
        let blob = world.base.join("blob");
        std::fs::write(&blob, vec![b'x'; n]).unwrap();
        let oid = std::process::Command::new("git")
            .args(["hash-object", "-w"])
            .arg(&blob)
            .current_dir(&world.repo)
            .output()
            .unwrap();
        let oid = String::from_utf8(oid.stdout).unwrap().trim().to_string();
        let work = world.base.join("work");
        std::fs::create_dir(&work).unwrap();
        let out = work.join("out");
        let result = world.base.join("result");
        let spec = world.base.join("bounded.spec");
        let fields = [
            work.to_string_lossy().into_owned(),
            world.repo.to_string_lossy().into_owned(),
            out.to_string_lossy().into_owned(),
            case["limit"].as_u64().unwrap().to_string(),
            oid,
            case["rust_fault"].as_str().unwrap().to_string(),
            result.to_string_lossy().into_owned(),
        ];
        std::fs::write(&spec, fields.join("\n")).unwrap();
        let name = take_child_name().replace("take_child", "bounded_child");
        let done = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", &name, "--nocapture", "--test-threads=1"])
            .current_dir(&world.repo)
            .env("S3IB_BOUNDED_CHILD", &spec)
            .stdin(std::process::Stdio::null())
            .output()
            .unwrap();
        assert!(done.status.success(), "子が失敗した");
        let got = std::fs::read_to_string(&result).unwrap();
        let want = format!(
            "{} {} {}",
            case["rc"].as_i64().unwrap(),
            case["bounded_size"].as_str().unwrap(),
            case["out_len"].as_u64().unwrap()
        );
        assert_eq!(got, want, "上限 {} ・長さ {n}", case["limit"]);
        // stderr(旧版は関数だけを取り出して流したので、文の先頭の「<名前>: line <行>: 」を外して比べる)。
        let err = String::from_utf8_lossy(&done.stderr)
            .replace(&work.to_string_lossy().into_owned(), "<work>");
        let stripped: String = err
            .split_inclusive('\n')
            .map(|line| strip_line_prefix(line))
            .collect();
        assert_eq!(
            stripped,
            case["stderr"].as_str().unwrap(),
            "上限 {} ・長さ {n}: stderr",
            case["limit"]
        );
        if !stripped.is_empty() {
            assert!(
                err.starts_with("implement-guard.sh: line 1687: "),
                "書き手の行が違う: {err}"
            );
        }
        assert!(
            !std::fs::read_dir(&work).unwrap().flatten().any(|e| {
                e.file_name()
                    .to_string_lossy()
                    .starts_with("config-stream-")
            }),
            "FIFO が残った"
        );
    }
}

// ---- selector のコピーの木(Task 2.4c) ----
//
// 旧版の `selector_copy_tree`・`selector_prepare`(関数だけを取り出して bash で呼ぶ。`implement_guard_measure.py
// --write-take` の `selector`)と、Rust の同じ関数を、同じ元の木と予算の残りで流し、返す値・コピーの課金
// (`SELECT_COPY_BYTES` の増え)・作った木の全部(種類・mode・中身。index は種類と mode だけ)を照らす。

const SELECT_LIMIT: u64 = 200 * 1024 * 1024;

/// `implement_guard_measure.py` の `selector_source` と同じ配置。(mode, 元, gd, common, 予算の前の値)。
fn selector_source(
    case_root: &std::path::Path,
    label: &str,
) -> (&'static str, std::path::PathBuf, String, String, u64) {
    use std::os::unix::fs::{PermissionsExt, symlink};
    let src = case_root.join("src");
    let write = |path: std::path::PathBuf, body: &[u8]| {
        std::fs::write(&path, body).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o644)).unwrap();
    };
    let mkdirs = |path: &std::path::Path| {
        std::fs::create_dir_all(path).unwrap();
        let mut p = path.to_path_buf();
        while p.starts_with(case_root) && p != case_root {
            std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o755)).unwrap();
            p.pop();
        }
    };
    match label {
        "深さ 40" | "深さ 41" => {
            let depth = if label == "深さ 40" { 40 } else { 41 };
            let mut leaf = src.clone();
            for i in 1..=depth {
                leaf.push(format!("d{i}"));
            }
            mkdirs(&leaf);
            write(leaf.join("x"), b"x\n");
            ("tree", src, String::new(), String::new(), 0)
        }
        "予算の残りちょうど" | "予算の残り + 1" => {
            mkdirs(&src.join("sub"));
            for (name, body) in [
                ("a", &b"aaaaa"[..]),
                (".h", b"hhh"),
                ("..x", b"xx"),
                ("sub/b", b"bbbb"),
            ] {
                write(src.join(name), body);
            }
            let preset = SELECT_LIMIT - 14 + u64::from(label != "予算の残りちょうど");
            ("tree", src, String::new(), String::new(), preset)
        }
        "読めない元" => {
            mkdirs(&src);
            write(src.join("a"), b"a\n");
            write(src.join("z"), b"z\n");
            std::fs::set_permissions(src.join("z"), std::fs::Permissions::from_mode(0)).unwrap();
            ("tree", src, String::new(), String::new(), 0)
        }
        "壊れたリンク" => {
            mkdirs(&src);
            write(src.join("a"), b"a\n");
            symlink("none", src.join("b")).unwrap();
            ("tree", src, String::new(), String::new(), 0)
        }
        "リンクを通る元" => {
            mkdirs(&case_root.join("real/inner"));
            write(case_root.join("real/inner/f"), b"f\n");
            write(case_root.join("real/g"), b"g\n");
            mkdirs(&src);
            symlink("../real", src.join("dir")).unwrap();
            symlink("../real/g", src.join("file")).unwrap();
            ("tree", src, String::new(), String::new(), 0)
        }
        _ => {
            // 比較器の layout_worktree と同じ(linked worktree の gd と、元のリポジトリの common)。
            let world = take_world("clean");
            let wt = world.base.join("wt");
            git_in(
                &world.repo,
                &["worktree", "add", "-q", "-b", "side", &wt.to_string_lossy()],
                true,
            );
            mkdirs(&wt.join("task"));
            write(wt.join("task/t.md"), b"# t\n- [ ] one\n- [ ] two\nbody\n");
            write(wt.join("w1.txt"), b"w1\n");
            let gd = std::fs::canonicalize(world.repo.join(".git/worktrees/wt")).unwrap();
            let common = std::fs::canonicalize(world.repo.join(".git")).unwrap();
            let moved = case_root.join("world");
            // 片付けは case_root と一緒にする(TakeWorld の Drop で消えないよう、パスを控えて忘れる)。
            std::fs::write(&moved, world.base.to_string_lossy().as_bytes()).unwrap();
            let cwd = wt.clone();
            std::mem::forget(world);
            (
                "prepare",
                cwd,
                gd.to_string_lossy().into_owned(),
                common.to_string_lossy().into_owned(),
                0,
            )
        }
    }
}

fn tree_listing(root: &std::path::Path) -> Vec<serde_json::Value> {
    use sha2::{Digest, Sha256};
    use std::os::unix::fs::PermissionsExt;
    fn walk(base: &std::path::Path, dir: &std::path::Path, out: &mut Vec<serde_json::Value>) {
        let mut entries: Vec<_> = std::fs::read_dir(dir).unwrap().flatten().collect();
        entries.sort_by_key(|e| e.file_name());
        let (dirs, files): (Vec<_>, Vec<_>) = entries
            .into_iter()
            .partition(|e| e.file_type().map(|t| t.is_dir()).unwrap_or(false));
        for entry in dirs.iter().chain(files.iter()) {
            let path = entry.path();
            let meta = std::fs::symlink_metadata(&path).unwrap();
            let kind = if meta.is_dir() {
                "d"
            } else if meta.file_type().is_symlink() {
                "l"
            } else {
                "f"
            };
            let body = if kind != "f" {
                String::new()
            } else if entry.file_name() == "index" {
                "<index>".to_string()
            } else {
                Sha256::digest(std::fs::read(&path).unwrap())
                    .iter()
                    .map(|b| format!("{b:02x}"))
                    .collect()
            };
            let rel = path
                .strip_prefix(base)
                .unwrap()
                .to_string_lossy()
                .into_owned();
            out.push(serde_json::json!([
                rel,
                kind,
                format!("{:o}", meta.permissions().mode() & 0o7777),
                body
            ]));
        }
        for entry in dirs {
            walk(base, &entry.path(), out);
        }
    }
    let mut out = Vec::new();
    if root.exists() {
        walk(root, root, &mut out);
    }
    out
}

/// 子のプロセスの入口(`S3IB_SELECTOR_CHILD` の書き付けが無ければ何もしない)。
#[test]
fn selector_child() {
    let Some(spec) = std::env::var_os("S3IB_SELECTOR_CHILD") else {
        return;
    };
    let text = std::fs::read_to_string(spec).unwrap();
    let fields: Vec<String> = text.split('\n').map(str::to_string).collect();
    let [mode, src, dst, preset, gd, common, result] = <[String; 7]>::try_from(fields).unwrap();
    // 旧版を測った容器と同じ umask(作るファイルとフォルダの mode が umask で決まる)。
    dev_workflow_platform::adopt_candidate::set_umask(0o022);
    let raw = dev_workflow_platform::implement_guard::raw_environment();
    let imported = super::childenv::imported(&raw);
    let mut context = super::Context {
        path: super::childenv::lookup(&imported, "PATH").map(<[u8]>::to_vec),
        ..super::Context::default()
    };
    context.startup.raw = raw;
    let mut shell = super::shell::Shell::new(Box::new(super::stdio::RealIo));
    shell.sub = Some(super::shell::Sub::Take);
    shell.work = Some(dst.as_bytes().to_vec());
    let runner = super::git::Runner::new(&context.startup, context.path.as_deref());
    let vars = super::vars::Vars::new(&imported, false);
    let mut take = super::take::Take {
        function_line: 0,
        shell: &mut shell,
        context: &context,
        runner,
        vars,
        g: super::take::Globals::default(),
        config: super::config_origins::State::default(),
        fd6_replaced: false,
        loop_fds: Vec::new(),
        meta_sink: None,
    };
    let preset: u64 = preset.parse().unwrap();
    take.config.budget.select_copy = preset;
    take.g.top = src.as_bytes().to_vec();
    let ok = if mode == "tree" {
        let target = format!("{dst}/tree");
        take.selector_copy_tree(src.as_bytes(), target.as_bytes(), 0)
    } else {
        take.config.ctx.list = vec![super::config_origins::Ctx {
            gd: gd.into_bytes(),
            common: common.into_bytes(),
            format: b"sha1".to_vec(),
            refs: b"files".to_vec(),
            ..super::config_origins::Ctx::default()
        }];
        take.selector_prepare(0)
    };
    let rc = match ok {
        Ok(true) => 0,
        Ok(false) => 1,
        Err(_) => -1,
    };
    let total = take.config.budget.select_copy - preset;
    std::fs::write(result, format!("{rc} {total}")).unwrap();
    std::process::exit(0);
}

#[test]
fn selector_trees_match_the_measured_old_version() {
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_TAKE).unwrap();
    let cases = data["selector"].as_array().unwrap();
    assert_eq!(cases.len(), 8);
    for case in cases {
        let label = case["case"].as_str().unwrap();
        let world = take_world("clean");
        let case_root = world.base.join("selector");
        std::fs::create_dir(&case_root).unwrap();
        let (mode, src, gd, common, preset) = selector_source(&case_root, label);
        let dst = case_root.join("dst");
        std::fs::create_dir(&dst).unwrap();
        let result = case_root.join("result");
        let spec = case_root.join("selector.spec");
        let fields = [
            mode.to_string(),
            src.to_string_lossy().into_owned(),
            dst.to_string_lossy().into_owned(),
            preset.to_string(),
            gd,
            common,
            result.to_string_lossy().into_owned(),
        ];
        std::fs::write(&spec, fields.join("\n")).unwrap();
        let name = take_child_name().replace("take_child", "selector_child");
        let done = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", &name, "--nocapture", "--test-threads=1"])
            .current_dir(&src)
            .env("S3IB_SELECTOR_CHILD", &spec)
            .env("LC_ALL", "C")
            .stdin(std::process::Stdio::null())
            .output()
            .unwrap();
        assert!(done.status.success(), "{label}: 子が失敗した");
        let got = std::fs::read_to_string(&result).unwrap();
        let want = format!(
            "{} {}",
            case["rc"].as_i64().unwrap(),
            case["select_copy_bytes"].as_u64().unwrap()
        );
        assert_eq!(got, want, "{label}: 返す値と課金");
        assert_eq!(
            serde_json::Value::Array(tree_listing(&dst)),
            case["tree"],
            "{label}: 木"
        );
        if let Ok(other) = std::fs::read_to_string(case_root.join("world")) {
            let _ = std::process::Command::new("chmod")
                .args(["-R", "u+rwx", &other])
                .status();
            let _ = std::fs::remove_dir_all(other);
        }
    }
}

// ---- 道具の地点の信号(Task 3.2。2026-11-27 の決定: 旧版の行ごとに最初の 1 回) ----
//
// `implement_guard_measure.py --write-take-signals` が、代表の 2 配置で旧版の道具の回を止めて TERM・INT・HUP を
// 送った結果(6〜30 回)を固定した。Rust は同じ地点(差し込み点の名前と何回目)で同じ信号を起こし、結果が旧版で
// 見た結果のどれかと同じ。Linux だけ(旧版を測ったのは Linux の基準の容器)。

const EXPECTED_OLD_TAKE_SIGNALS: &str =
    include_str!("../../../../../ci/implement_guard_take_fixtures/expected_old_take_signals.json");
/// Rust だけにある `mkfifo` の地点の期待。直す前の旧版で測った値。直した旧版には無い地点(#596)。
pub(super) const RUST_ONLY_MKFIFO: &str =
    include_str!("../../../../../ci/implement_guard_fixtures/rust_only_mkfifo.json");

/// `implement_guard_measure.py` の `fixed_hooks` と同じ(hooks の見本を決まった 2 つにする)。
fn fixed_hooks(repo: &std::path::Path) {
    use std::os::unix::fs::PermissionsExt;
    for hooks in [repo.join(".git/hooks"), repo.join(".git/modules/sub/hooks")] {
        if !hooks.is_dir() {
            continue;
        }
        std::fs::remove_dir_all(&hooks).unwrap();
        std::fs::create_dir(&hooks).unwrap();
        std::fs::set_permissions(&hooks, std::fs::Permissions::from_mode(0o755)).unwrap();
        for (name, body, mode) in [
            ("pre-commit", &b"#!/bin/sh\nexit 0\n"[..], 0o755),
            ("post-update.sample", b"#!/bin/sh\n", 0o644),
        ] {
            std::fs::write(hooks.join(name), body).unwrap();
            std::fs::set_permissions(hooks.join(name), std::fs::Permissions::from_mode(mode))
                .unwrap();
        }
    }
}

pub(super) fn signal_world(layout: &str) -> TakeWorld {
    let world = if layout == "include と下のリポジトリ" {
        let world = take_world("下のリポジトリと .gitmodules");
        use std::io::Write;
        let inc = world.base.join("inc.cfg");
        let mut config = std::fs::OpenOptions::new()
            .append(true)
            .open(world.repo.join(".git/config"))
            .unwrap();
        write!(config, "[include]\n\tpath = {}\n", inc.to_string_lossy()).unwrap();
        std::fs::write(&inc, b"[core]\n\tabbrev = 12\n").unwrap();
        world
    } else {
        take_world("clean")
    };
    fixed_hooks(&world.repo);
    world
}

#[test]
fn take_signals_match_the_measured_old_version() {
    if !cfg!(target_os = "linux") {
        return;
    }
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_TAKE_SIGNALS).unwrap();
    let records = data["signals"].as_array().unwrap();
    // 旧版と比べる分と、Rust だけの分(合計 234)。
    assert!(records.len() >= 228);
    let only: serde_json::Value = serde_json::from_str(RUST_ONLY_MKFIFO).unwrap();
    let only = only["take_signals"].as_array().unwrap();
    assert!(only.len() >= 6);
    for record in records.iter().chain(only) {
        let layout = record["layout"].as_str().unwrap();
        let number = match record["signal"].as_str().unwrap() {
            "TERM" => 15,
            "INT" => 2,
            _ => 1,
        };
        let point = format!(
            "{}#{}",
            record["rust_point"].as_str().unwrap(),
            record["occurrence"].as_u64().unwrap()
        );
        let world = signal_world(layout);
        let (code, out, err) = run_take_child(
            &world,
            &point,
            number,
            "signal",
            &[("GIT_CONFIG_NOSYSTEM", "1")],
        );
        let place = world.base.join("state/dev-workflow");
        let names: Vec<String> = std::fs::read_dir(&place)
            .map(|entries| {
                entries
                    .flatten()
                    .map(|e| e.file_name().to_string_lossy().into_owned())
                    .collect()
            })
            .unwrap_or_default();
        let count = |head: &str| names.iter().filter(|n| n.starts_with(head)).count() as i64;
        let got = serde_json::json!({
            "rc": i64::from(code),
            "stdout": normalize_take(&out, &world.base),
            "stderr": normalize_take(&err, &world.base),
            "states": count("guard-"),
            "marks": count("owner-"),
        });
        let seen: Vec<serde_json::Value> = record["outcomes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|o| {
                let mut o = o.clone();
                o.as_object_mut().unwrap().remove("count");
                o
            })
            .collect();
        assert!(
            seen.contains(&got),
            "{layout} {} {} 行 {}({point}): Rust の結果 {got} が旧版の結果 {seen:?} に無い",
            record["tool"],
            record["line"],
            record["signal"]
        );
    }
}
