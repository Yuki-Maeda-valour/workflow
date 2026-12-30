//! S3I-C の単体テスト。`cargo test -p dev-workflow-cli --example implement_guard_contract` で流れる。
//! - S3I-C と S3I-C2 の失敗の場所の表の各行が、固定した旧版のその行番号の行にあること。
//! - 記録の行との照合(`candidate_row`)の許す 2 つと、許さない違い。`diff_fs_meta` の並び。添え字の算術。
//! - `config-check`・`compare` の全体: この実行物を子のプロセスとして起動し(`reader_child`)、Rust の take が
//!   作った記録を読む。`GIT_SKIPPED` の出方・記録の不正な行・`.work-*` を消せないとき・hooks か設定が
//!   違えば git を 1 回も起動しないこと。期待の文と終了値は、基準の容器の旧版で測った。
//! 旧版とのバイト単位の比較は、比較器 `check_implement_guard_compare.py` が受け持つ。
use super::config_origins::verify::{Subscript, arithmetic, subscript};
use super::shell::Sub;
use super::sites;
use super::take::Take;
use super::take_tests::{
    RUST_ONLY_MKFIFO, TakeWorld, git_in, normalize_take, pid_recording_git, run_take_child,
    signal_world,
};
use super::tests::{context_for, fake_shell, make_world, serial};
use sha2::{Digest, Sha256};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::process::ExitStatusExt;
use std::path::{Path, PathBuf};

/// 基準の容器の旧版で測った固定期待(道具の失敗と `root` の行・道具の地点の信号)。
const EXPECTED_OLD_COMPARE: &str =
    include_str!("../../../../../ci/implement_guard_compare_fixtures/expected_old_compare.json");
const EXPECTED_OLD_COMPARE_SIGNALS: &str = include_str!(
    "../../../../../ci/implement_guard_compare_fixtures/expected_old_compare_signals.json"
);
const OLD: &str = include_str!(
    "../../../../../../plugins/dev-workflow/skills/do-task/scripts/implement-guard.sh"
);

#[test]
fn verify_sites_match_the_old_script() {
    let lines: Vec<&str> = OLD.split('\n').collect();
    for site in sites::VERIFY_ALL.iter().chain(sites::COMPARE_ALL) {
        assert!(
            lines[site.line as usize - 1].contains(site.text),
            "{} (行 {}) に字面が無い: {}",
            site.name,
            site.line,
            site.text
        );
        assert!(site.err_line >= site.line);
    }
    let mut names: Vec<&str> = [
        sites::ALL,
        sites::TAKE_ALL,
        sites::VERIFY_ALL,
        sites::COMPARE_ALL,
    ]
    .concat()
    .iter()
    .map(|s| s.name)
    .collect();
    let total = names.len();
    names.sort();
    names.dedup();
    assert_eq!(names.len(), total, "失敗の場所の名前が重なる");
}

#[test]
fn subscripts_follow_bash_arithmetic() {
    let base = |t: &str| Subscript::Base(t.as_bytes().to_vec());
    let syntax = |operand, t: &str| Subscript::Syntax {
        operand,
        token: t.as_bytes().to_vec(),
    };
    for (text, want) in [
        ("0", Subscript::Index(0)),
        ("00", Subscript::Index(0)),
        ("2", Subscript::Index(2)),
        ("3", Subscript::Unbound),
        ("010", Subscript::Unbound),
        ("002", Subscript::Index(2)),
        ("08", base("08")),
        ("09", base("09")),
        ("0:0", syntax(false, ":0")),
        (":0", syntax(true, ":0")),
        // 桁あふれは 64 ビットで回る。
        ("18446744073709551616", Subscript::Index(0)),
        ("18446744073709551615", Subscript::Index(2)),
        ("9223372036854775807", Subscript::Unbound),
        ("9223372036854775808", Subscript::Bad),
    ] {
        assert_eq!(subscript(text.as_bytes(), 3), want, "{text}");
    }
    assert_eq!(arithmetic(b"0777"), Some(0o777));
    assert_eq!(arithmetic(b"0778"), None);
}

/// 偽の入出力の `Take` で `run` を流す。
fn with_take(run: impl FnOnce(&mut Take<'_>, &Path)) {
    let _guard = serial();
    let world = make_world();
    let context = context_for(&world);
    let (mut shell, _) = fake_shell(Sub::ConfigCheck);
    let mut take = Take::new(&mut shell, &context, Sub::ConfigCheck);
    let base = PathBuf::from(String::from_utf8(world.repo.clone()).unwrap());
    run(&mut take, &base);
}

/// 今の歩きの記録の行。
fn probe(take: &mut Take<'_>, target: &Path) -> (bool, Vec<Vec<u8>>) {
    let (ok, rows) = take
        .candidate_probe(target.to_string_lossy().as_bytes())
        .unwrap();
    let rows = rows
        .split(|b| *b == b'\n')
        .filter(|row| !row.is_empty())
        .map(<[u8]>::to_vec)
        .collect();
    (ok, rows)
}

/// 記録の行と照らす。成否と、読み残した行の数。
fn walk_against(take: &mut Take<'_>, target: &Path, rows: &[Vec<u8>]) -> (bool, usize) {
    take.config.compare = true;
    take.config.expected = rows.iter().cloned().collect();
    let walk = take
        .candidate_walk(target.to_string_lossy().as_bytes())
        .unwrap();
    take.config.compare = false;
    (walk.ok, take.config.expected.len())
}

/// 最後から `back` 番目の行の、`index` 番目の欄を替える。
fn edited(rows: &[Vec<u8>], back: usize, index: usize, value: &str) -> Vec<Vec<u8>> {
    let mut rows = rows.to_vec();
    let at = rows.len() - 1 - back;
    let text = String::from_utf8(rows[at].clone()).unwrap();
    let mut fields: Vec<&str> = text.split('\t').collect();
    assert_ne!(fields[index], value);
    fields[index] = value;
    rows[at] = fields.join("\t").into_bytes();
    rows
}

#[test]
fn a_file_with_the_same_text_may_be_replaced_but_nothing_else_may_change() {
    with_take(|take, base| {
        let dir = base.join("d");
        std::fs::create_dir(&dir).unwrap();
        std::fs::write(dir.join("f"), "same\n").unwrap();
        std::os::unix::fs::symlink("d", base.join("l")).unwrap();
        let target = base.join("l/f");
        let (ok, rows) = probe(take, &target);
        assert!(ok);
        for (row, head) in rows
            .iter()
            .rev()
            .zip([&b"data\t"[..], b"node\tf\t", b"node\td\t"])
        {
            assert!(row.starts_with(head));
        }
        assert_eq!(walk_against(take, &target, &rows), (true, 0));
        // 許す: 末端の通常ファイルの番号だけの違い(置き換え)。
        std::fs::write(dir.join("g"), "same\n").unwrap();
        std::fs::rename(dir.join("g"), dir.join("f")).unwrap();
        assert_ne!(probe(take, &target).1, rows, "番号は変わっている");
        assert_eq!(walk_against(take, &target, &rows), (true, 0));
        // 許さない: フォルダの番号・種類・パス・中身・リンク先・行の不足。
        let link = rows
            .iter()
            .rev()
            .position(|row| row.starts_with(b"node\tl\t"))
            .expect("リンクの行");
        for (label, bad) in [
            ("フォルダの番号", edited(&rows, 2, 2, "0:0")),
            ("種類", edited(&rows, 1, 1, "d")),
            ("ファイルのパス", edited(&rows, 1, 4, "/x")),
            ("中身", edited(&rows, 0, 1, "0")),
            ("リンクの番号", edited(&rows, link, 2, "0:0")),
            ("リンク先", edited(&rows, link, 3, "./d")),
            ("行の不足", rows[..rows.len() - 1].to_vec()),
            ("行が無い", Vec::new()),
        ] {
            assert!(!walk_against(take, &target, &bad).0, "{label}");
        }
        std::fs::write(dir.join("f"), "other\n").unwrap();
        assert!(!walk_against(take, &target, &rows).0, "中身の変更");
    });
}

#[test]
fn only_plain_folders_may_appear_where_a_candidate_was_missing() {
    with_take(|take, base| {
        let target = base.join("a/b/c");
        let (ok, rows) = probe(take, &target);
        assert!(ok);
        assert!(rows.last().unwrap().starts_with(b"missing\t"));
        assert_eq!(walk_against(take, &target, &rows), (true, 0));
        // 許す: 途中に通常のフォルダだけができ、末端はまだ無い。
        for dir in ["a", "a/b"] {
            std::fs::create_dir(base.join(dir)).unwrap();
            assert_eq!(walk_against(take, &target, &rows), (true, 0), "{dir}");
        }
        // 許さない: 末端ができた(ファイル・フォルダ・切れたリンク)。
        std::fs::write(&target, "").unwrap();
        assert!(!walk_against(take, &target, &rows).0, "末端のファイル");
        std::fs::remove_file(&target).unwrap();
        std::os::unix::fs::symlink("none", &target).unwrap();
        assert!(!walk_against(take, &target, &rows).0, "末端の切れたリンク");
        std::fs::remove_file(&target).unwrap();
        // 許さない: 途中がリンク(先が通常のフォルダでも)か、ファイル。
        std::fs::remove_dir(base.join("a/b")).unwrap();
        std::fs::create_dir(base.join("real")).unwrap();
        std::os::unix::fs::symlink("../real", base.join("a/b")).unwrap();
        assert!(!walk_against(take, &target, &rows).0, "途中のリンク");
        std::fs::remove_file(base.join("a/b")).unwrap();
        std::fs::write(base.join("a/b"), "").unwrap();
        assert!(!walk_against(take, &target, &rows).0, "途中のファイル");
        std::fs::remove_dir_all(base.join("a")).unwrap();
        // 別の所が無いという記録とは合わない。
        let other = edited(&rows, 0, 1, "/elsewhere");
        assert!(!walk_against(take, &target, &other).0, "別のパス");
    });
}

#[test]
fn changes_come_in_the_old_order() {
    with_take(|take, _| {
        let old = "hooks-path\t/r/hooks\nhooks-real\t/r/real\nhooks-digest\t1\nhook\tf\t755\ta\tz\nhook\tf\t755\ta\tgone\nhook\tf\t755\ta\tkeep\nhook\tf\t755\ta\tb\nconfig-path\t/r/c\nconfig-digest\t1\nconfig-worktree-path\t/r/w\nconfig-worktree-digest\t-\n";
        let new = "hooks-path\t/r/hooks\nhooks-real\t/r/real\nhooks-digest\t2\nhook\tf\t755\ta\tnew2\nhook\tf\t644\ta\tb\nhook\tf\t755\ta\tkeep\nhook\tf\t755\tq\tz\nhook\tl\t777\tx\t\"q\\tq\"\nconfig-path\t/r/c\nconfig-digest\t2\nconfig-worktree-path\t/r/w\nconfig-worktree-digest\t9\n";
        take.diff_fs_meta(old.as_bytes(), new.as_bytes()).unwrap();
        // 記録の順(変わった・消えた)→ 新しい側だけの順 → 設定 → worktree の設定。
        let got: Vec<String> = take
            .g
            .changes
            .drain(..)
            .map(|c| String::from_utf8(c).unwrap())
            .collect();
        assert_eq!(
            got,
            [
                "CHANGE=hooks\t/r/real/z",
                "CHANGE=hooks\t/r/real/gone",
                "CHANGE=hooks\t/r/real/b",
                "CHANGE=hooks\t/r/real/new2",
                "CHANGE=hooks\t\"/r/real/q\\tq\"",
                "CHANGE=config\t/r/c",
                "CHANGE=config\t/r/w",
            ]
        );
        assert!(take.g.fs_hooks_changed && take.g.fs_config_changed);
        // 1 件ずつの違いが無ければ、hooks のフォルダの行。
        take.g.fs_config_changed = false;
        take.diff_fs_meta(
            b"hooks-path\t/a\nhooks-digest\t1\n",
            b"hooks-path\t/b\nhooks-digest\t1\n",
        )
        .unwrap();
        assert_eq!(take.g.changes, [b"CHANGE=hooks\t/b".to_vec()]);
        assert!(!take.g.fs_config_changed);
    });
}

// ---- 子のプロセスで、Rust の take の記録を読む ----

/// take の記録。
pub(super) struct Held {
    pub(super) world: TakeWorld,
    pub(super) state: PathBuf,
    pub(super) manifest: String,
    snapshot: String,
    /// git の包みを先頭に置いた PATH(`base/pids` に、起動された git の数だけ行が増える)。
    search: String,
}

fn held(layout: &str) -> Held {
    held_in(signal_world(layout))
}

/// 用意した配置で、Rust の take の記録を作る。
pub(super) fn held_in(world: TakeWorld) -> Held {
    let (code, out, err) = run_take_child(&world, "", 0, "", &[("GIT_CONFIG_NOSYSTEM", "1")]);
    assert_eq!(code, 0, "{}", String::from_utf8_lossy(&err));
    let out = String::from_utf8(out).unwrap();
    let value = |key: &str| {
        out.lines()
            .find_map(|line| line.strip_prefix(key))
            .unwrap()
            .to_string()
    };
    let search = pid_recording_git(&world);
    Held {
        state: PathBuf::from(value("STATE_DIR=")),
        manifest: value("MANIFEST_SHA256="),
        snapshot: value("SNAPSHOT_SHA256="),
        world,
        search,
    }
}

pub(super) struct Ran {
    pub(super) code: i32,
    pub(super) out: String,
    pub(super) err: String,
    /// 起動された git の数。
    pub(super) git: usize,
    /// 残った `.work-*` の数。
    pub(super) work: usize,
}

fn reader_name() -> String {
    let path = module_path!();
    let inner = path.split_once("::").map_or(path, |(_, rest)| rest);
    format!("{inner}::reader_child")
}

impl Held {
    /// 書き換えた記録の値を付け直す。
    pub(super) fn redigest(&mut self) {
        let hex = |data: &[u8]| -> String {
            Sha256::digest(data)
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect()
        };
        let mut names: Vec<String> = std::fs::read_dir(self.state.join("snapshot"))
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        let listing: String = names
            .iter()
            .map(|name| {
                let data = std::fs::read(self.state.join("snapshot").join(name)).unwrap();
                format!("{}  {name}\n", hex(&data))
            })
            .collect();
        self.snapshot = hex(listing.as_bytes());
        self.manifest = hex(&std::fs::read(self.state.join("manifest.tsv")).unwrap());
    }

    fn run(&self, sub: &str, point: &str, number: i32, side: &str) -> Ran {
        self.run_rc(sub, point, number, side, "0")
    }

    /// `compare` に渡す `--run-rc` を選ぶ `run`。
    pub(super) fn run_rc(
        &self,
        sub: &str,
        point: &str,
        number: i32,
        side: &str,
        run_rc: &str,
    ) -> Ran {
        let base = &self.world.base;
        let spec = base.join("reader.spec");
        let (out, err, pids) = (
            base.join("reader.out"),
            base.join("reader.err"),
            base.join("pids"),
        );
        let _ = std::fs::remove_file(&pids);
        let text = |p: &Path| p.to_string_lossy().into_owned();
        let fields = [
            point.to_string(),
            number.to_string(),
            side.to_string(),
            text(&out),
            text(&err),
            sub.to_string(),
            text(&self.world.repo),
            text(&self.state),
            self.manifest.clone(),
            self.snapshot.clone(),
            run_rc.to_string(),
        ];
        std::fs::write(&spec, fields.join("\n")).unwrap();
        let done = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", &reader_name(), "--nocapture", "--test-threads=1"])
            .current_dir(&self.world.repo)
            .env_clear()
            .env("PATH", &self.search)
            .env("HOME", base.join("home"))
            .env("XDG_STATE_HOME", base.join("state"))
            .env("LANG", "C.UTF-8")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("S3IC_READER_CHILD", &spec)
            .stdin(std::process::Stdio::null())
            .output()
            .unwrap();
        let work = std::fs::read_dir(&self.state)
            .unwrap()
            .flatten()
            .filter(|e| e.file_name().to_string_lossy().starts_with(".work-"))
            .count();
        Ran {
            // 信号で終わったら、Python の測定と同じく負の番号。
            code: done
                .status
                .code()
                .or_else(|| done.status.signal().map(|signal| -signal))
                .unwrap_or(-1000),
            out: normalize_reader(&std::fs::read(&out).unwrap_or_default(), base),
            err: normalize_reader(&std::fs::read(&err).unwrap_or_default(), base),
            git: std::fs::read_to_string(&pids).map_or(0, |t| t.lines().count()),
            work,
        }
    }

    /// 元のリポジトリへの最初の git の直前に、hooks のファイルを変える(測定の `MIDWAY_GIT` と同じ形)。
    fn change_hooks_midway(&mut self) {
        let place = self.world.base.join("midway");
        std::fs::create_dir(&place).unwrap();
        let hook = self.world.repo.join(".git/hooks/pre-commit");
        std::fs::copy(&hook, place.join("kept")).unwrap();
        let text = format!(
            "#!/bin/sh\ncase \"${{GIT_DIR-}}\" in\n  */.work-*) ;;\n  *) [ -e '{mark}' ] || {{ : > '{mark}'; printf 'x\\n' >> '{hook}'; }} ;;\nesac\nexec '{git}' \"$@\"\n",
            mark = place.join("mark").display(),
            hook = hook.display(),
            git = self.world.base.join("pidbin/git").display(),
        );
        std::fs::write(place.join("git"), text).unwrap();
        let open = std::fs::Permissions::from_mode(0o755);
        std::fs::set_permissions(place.join("git"), open).unwrap();
        self.search = format!("{}:{}", place.display(), self.search);
    }

    /// git の前に、シェルの文を挟む(`$*` は git の引数)。何度でも書き換えられる。
    pub(super) fn before_git(&mut self, script: &str) {
        let place = self.world.base.join("before");
        let real = self.world.base.join("pidbin/git");
        if !place.exists() {
            std::fs::create_dir(&place).unwrap();
            self.search = format!("{}:{}", place.display(), self.search);
        }
        let text = format!("#!/bin/sh\n{script}\nexec '{}' \"$@\"\n", real.display());
        std::fs::write(place.join("git"), text).unwrap();
        let open = std::fs::Permissions::from_mode(0o755);
        std::fs::set_permissions(place.join("git"), open).unwrap();
    }

    /// 途中の変化を元へ戻す(次の流しが同じ状態から始まるように)。
    fn restore_midway(&self) {
        let place = self.world.base.join("midway");
        if std::fs::remove_file(place.join("mark")).is_ok() {
            let hook = self.world.repo.join(".git/hooks/pre-commit");
            std::fs::write(hook, std::fs::read(place.join("kept")).unwrap()).unwrap();
        }
    }

    fn plain(&self, sub: &str) -> Ran {
        self.run(sub, "", 0, "")
    }
}

/// `normalize_take` に加えて、`.work-XXXXXX` の名前と、FIFO の名前の pid を伏せる。
fn normalize_reader(data: &[u8], base: &Path) -> String {
    let text = normalize_take(data, base);
    let mut parts = text.split(".work-");
    let mut out = parts.next().unwrap_or_default().to_string();
    for part in parts {
        out.push_str(".work-");
        match part.get(..6) {
            Some(name) if name.bytes().all(|b| b.is_ascii_alphanumeric()) => {
                out.push_str("<name>");
                out.push_str(&part[6..]);
            }
            _ => out.push_str(part),
        }
    }
    let head = "config-stream-0-";
    let mut parts = out.split(head);
    let mut masked = parts.next().unwrap_or_default().to_string();
    for part in parts {
        let rest = part.trim_start_matches(|c: char| c.is_ascii_digit());
        masked.push_str(head);
        masked.push_str(if rest.len() < part.len() { "<pid>" } else { "" });
        masked.push_str(rest);
    }
    masked
}

/// 子のプロセスの入口。環境の `S3IC_READER_CHILD`(書き付け)が無ければ何もしない。書き付けは改行区切りの
/// 10 欄(と、あれば 11 欄めの `--run-rc`。無ければ 0): 差し込み点(名前#何回目。末尾の `*` は前方一致)・errno か信号の番号・side(空=失敗・signal=道具の
/// 地点の信号・`hold:<地点>`=その地点の最初の回に `.work-*` の中へ消せない物を置き、差し込み点では信号・
/// `log:<パス>`=通った差し込み点の名前を全部書く)・stdout・stderr・sub・cwd・state・
/// manifest-sha256・snapshot-sha256。
#[test]
fn reader_child() {
    use dev_workflow_platform::implement_guard as os;
    use std::io::Write;
    use std::os::fd::AsRawFd;
    let Some(spec) = std::env::var_os("S3IC_READER_CHILD") else {
        return;
    };
    let text = std::fs::read_to_string(spec).unwrap();
    let mut fields: Vec<String> = text.split('\n').map(str::to_string).collect();
    let run_rc = if fields.len() > 10 {
        fields.remove(10)
    } else {
        "0".to_string()
    };
    let [
        point,
        number,
        side,
        out,
        err,
        sub,
        cwd,
        state,
        manifest,
        snapshot,
    ] = <[String; 10]>::try_from(fields).unwrap();
    let number: i32 = number.parse().unwrap();
    if point == IGNORE_CHILD {
        os::set_disposition(os::SIGCHLD, os::Disposition::Ignore).unwrap();
    }
    if point.starts_with("fail:fork:") {
        // 書き手を起動できないのに FIFO を開くと戻らない。止まらずに失敗(124)で見つける。
        std::thread::spawn(|| {
            std::thread::sleep(std::time::Duration::from_secs(120));
            std::process::exit(124);
        });
    }
    for (path, fd) in [(&out, 1), (&err, 2)] {
        let file = os::open_redirect(path.as_bytes(), os::Redirect::Write).unwrap();
        os::dup_onto(file.as_raw_fd(), fd).unwrap();
    }
    let (target, occurrence) = match point.rsplit_once('#') {
        Some((name, n)) => (name.to_string(), n.parse::<usize>().unwrap()),
        None => (point.clone(), 1),
    };
    let mut seen = 0;
    let mut hold = side.strip_prefix("hold:").map(str::to_string);
    let place = PathBuf::from(&state);
    let hook: super::shell::Hook = Box::new(move |name: &str| {
        if hold.as_deref() == Some(name) {
            hold = None;
            hold_work(&place);
        }
        if let Some(log) = side.strip_prefix("log:") {
            let mut file = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(log)
                .unwrap();
            writeln!(file, "{name}").unwrap();
            return None;
        }
        let hit = match target.strip_suffix('*') {
            Some(head) => name.starts_with(head),
            None => name == target,
        };
        if !hit {
            return None;
        }
        seen += 1;
        // 何回目の 0 は「毎回」。
        if occurrence != 0 && seen != occurrence {
            return None;
        }
        let signal = side == "signal" || side.starts_with("hold:");
        Some(if signal { -number } else { number })
    });
    let mut argv = vec![
        sub.as_str(),
        "--cwd",
        &cwd,
        "--state",
        &state,
        "--manifest-sha256",
        &manifest,
        "--snapshot-sha256",
        &snapshot,
    ];
    if sub == "compare" {
        argv.extend(["--run-rc", &run_rc]);
    }
    let argv: Vec<std::ffi::OsString> = argv.iter().map(std::ffi::OsString::from).collect();
    let code = super::main_entry_with(&argv, Some(hook));
    std::process::exit(i32::from(code));
}

/// 残った `.work-*`。
fn work_folders(state: &Path) -> Vec<PathBuf> {
    std::fs::read_dir(state)
        .unwrap()
        .map(|entry| entry.unwrap().path())
        .filter(|path| {
            let name = path.file_name().unwrap().to_string_lossy();
            name.starts_with(".work-")
        })
        .collect()
}

/// `.work-*` の中に、`rm` が消せない物(書けないフォルダの中のファイル)を置く(測定の `hold_work` と同じ形)。
fn hold_work(state: &Path) {
    let mut placed = 0;
    for work in work_folders(state) {
        let place = work.join("zz");
        std::fs::create_dir(&place).unwrap();
        std::fs::write(place.join("q"), "").unwrap();
        std::fs::set_permissions(&place, std::fs::Permissions::from_mode(0o500)).unwrap();
        placed += 1;
    }
    assert_eq!(placed, 1, "`.work-*` が 1 つ在る地点で置く");
}

fn append(path: &Path, text: &str) {
    let mut data = std::fs::read(path).unwrap_or_default();
    data.extend_from_slice(text.as_bytes());
    std::fs::write(path, data).unwrap();
}

/// 差し込み点ではなく、`SIGCHLD` を無視して起動した形にする印。
const IGNORE_CHILD: &str = "ignore-sigchld";
const SAME: &str = "CONFIG=same\nGIT_SKIPPED=no\n";
/// 変化が無く、`--run-rc 0` のときの `compare` の出力。
const NORMAL: &str = "RESULT=normal\nWORKTREE_CHANGED=no\nGITMETA_CHANGED=no\n";
const COMPARE_HEAD: &str = "RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=yes\n";
const CONFIG: &str = "<base>/repo/.git/config";

#[test]
fn the_same_state_is_the_same() {
    for layout in ["clean", "include と下のリポジトリ"] {
        let held = held(layout);
        let ran = held.plain("config-check");
        assert_eq!(
            (ran.code, ran.out.as_str(), ran.err.as_str()),
            (0, SAME, "")
        );
        assert!(ran.git > 0, "使用先は git で確かめる");
        let ran = held.plain("compare");
        assert_eq!(
            (ran.code, ran.out.as_str(), ran.err.as_str(), ran.work),
            (0, NORMAL, "", 0)
        );
    }
}

#[test]
fn changed_hooks_or_config_never_start_git() {
    for (label, change_config, change_hooks) in [
        ("設定", true, false),
        ("hooks", false, true),
        ("設定と hooks", true, true),
    ] {
        let held = held("include と下のリポジトリ");
        let git = held.world.repo.join(".git");
        if change_config {
            append(&git.join("config"), "#\n");
        }
        if change_hooks {
            append(&git.join("hooks/added"), "x\n");
        }
        let log = held.world.base.join("points");
        let side = format!("log:{}", log.display());
        let mut subs = vec!["compare"];
        // config-check は hooks を見ない。
        if change_config {
            subs.push("config-check");
        }
        for sub in subs {
            let _ = std::fs::remove_file(&log);
            let ran = held.run(sub, "", 0, &side);
            let mut want = if sub == "compare" {
                let reason = if change_hooks {
                    "hooks-changed"
                } else {
                    "config-changed"
                };
                format!("{COMPARE_HEAD}REASON={reason}\nGIT_SKIPPED=yes\n")
            } else {
                "RESULT=incomparable\nREASON=config-changed\nGIT_SKIPPED=yes\n".to_string()
            };
            if change_config {
                want.push_str(&format!("CHANGE=config\t{CONFIG}\n"));
            }
            if sub == "compare" && change_hooks {
                want.push_str("CHANGE=hooks\t<base>/repo/.git/hooks/added\n");
            }
            assert_eq!(
                (ran.code, ran.out.as_str()),
                (33, want.as_str()),
                "{label} {sub}"
            );
            assert_eq!(ran.git, 0, "{label} {sub}: git を起動した");
            assert_eq!(ran.work, 0);
            // git の起動の差し込み点(`fail:fork:`)も、起動の後の道具の地点も通らない。
            let points = std::fs::read_to_string(&log).unwrap();
            assert!(points.lines().any(|p| p == "stat-mode-state"), "地点の記録");
            for point in points.lines() {
                assert!(
                    !point.starts_with("fail:fork:") && !point.starts_with("git:"),
                    "{label} {sub}: {point}"
                );
            }
        }
    }
}

#[test]
fn git_skipped_is_no_after_git_was_used() {
    // 通常の設定と hooks は同じで、使用先の確かめ(隔離した git)で違いが出た形。
    let held = held("clean");
    std::fs::write(held.world.repo.join(".git/index"), "garbage\n").unwrap();
    let ran = held.plain("config-check");
    assert_eq!(ran.code, 33);
    assert!(
        ran.out.starts_with(
            "RESULT=incomparable\nREASON=config-changed\nGIT_SKIPPED=no\nCHANGE=config\t"
        ),
        "{}",
        ran.out
    );
    assert!(ran.git > 0);
    let ran = held.plain("compare");
    assert_eq!(ran.code, 33);
    assert!(
        ran.out.starts_with(&format!(
            "{COMPARE_HEAD}REASON=config-changed\nGIT_SKIPPED=no\nCHANGE=config\t"
        )),
        "{}",
        ran.out
    );
    assert!(ran.git > 0);
}

#[test]
fn a_record_without_origins_cannot_be_compared() {
    let mut held = held("clean");
    std::fs::remove_file(held.state.join("snapshot/config-origins.txt")).unwrap();
    held.redigest();
    let missing =
        "ERROR [config-origin-missing] 開始時の設定候補記録が無い。旧 state は比較できない\n";
    let ran = held.plain("config-check");
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str(), ran.git),
        (
            33,
            "RESULT=incomparable\nREASON=config-origin-missing\nGIT_SKIPPED=yes\n",
            missing,
            0
        )
    );
    let ran = held.plain("compare");
    let want = "RESULT=incomparable\nWORKTREE_CHANGED=unknown\nGITMETA_CHANGED=unknown\nREASON=config-origin-missing\nGIT_SKIPPED=yes\n";
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str(), ran.git),
        (33, want, missing, 0)
    );
}

#[test]
fn malformed_context_rows_end_like_the_old_version() {
    let mut held = held("clean");
    let file = held.state.join("snapshot/config-contexts.txt");
    let text = std::fs::read_to_string(&file).unwrap();
    assert!(text.contains("\nroot\t0:0\t"));
    let line = |n: u32, tail: &str| format!("implement-guard.sh: line {n}: {tail}\n");
    // `root` の行の添え字(基準の容器の旧版で測った文と終了値)。
    for (id, code, err) in [
        (
            "08:08",
            0,
            line(1339, "08: value too great for base (error token is \"08\")"),
        ),
        ("5:5", 1, line(1339, "CTX_GD[$id]: unbound variable")),
        ("010:010", 1, line(1339, "CTX_GD[$id]: unbound variable")),
        (
            "99999999999999999999:99999999999999999999",
            1,
            line(1339, "CTX_GD[$id]: unbound variable"),
        ),
        (
            "0:0:0",
            0,
            line(
                1343,
                "0:0: syntax error in expression (error token is \":0\")",
            ),
        ),
        ("0:7", 1, line(1343, "CTX_GD[$owner]: unbound variable")),
        (
            "9223372036854775808:0",
            1,
            line(1339, "CTX_GD: bad array subscript"),
        ),
    ] {
        std::fs::write(
            &file,
            text.replace("\nroot\t0:0\t", &format!("\nroot\t{id}\t")),
        )
        .unwrap();
        held.redigest();
        let ran = held.plain("config-check");
        assert_eq!((ran.code, ran.out.as_str()), (code, ""), "{id}");
        assert!(ran.err.ends_with(&err), "{id}: {}", ran.err);
    }
    // 字面の検査で断る行: 設定の違いとして、git を起動せずに終わる。
    let first = text.lines().nth(1).unwrap().to_string();
    let row = |edit: &dyn Fn(&mut Vec<String>)| {
        let mut fields: Vec<String> = first.split('\t').map(str::to_string).collect();
        edit(&mut fields);
        text.replacen(&first, &fields.join("\t"), 1)
    };
    let set = |index: usize, value: &'static str| {
        row(&move |fields: &mut Vec<String>| fields[index] = value.to_string())
    };
    for (label, bad) in [
        ("版", text.replacen("context-plan-v1", "context-plan-v2", 1)),
        ("知らない行", format!("{text}zzz\n")),
        ("空の行", format!("{text}\n")),
        ("番号の飛び", set(1, "1")),
        ("親", set(2, "0")),
        ("深さ", set(3, "41")),
        ("使うかの印", set(4, "2")),
        ("別のフォルダ", set(5, "/other")),
        ("相対のパス", set(5, "rel")),
        ("形式", set(8, "md5")),
        ("root の名前", text.replace("\nroot\t0:0\t", "\nroot\tx\t")),
        ("空の記録", String::new()),
    ] {
        std::fs::write(&file, bad).unwrap();
        held.redigest();
        let ran = held.plain("config-check");
        assert_eq!((ran.code, ran.git), (33, 0), "{label}: {}", ran.out);
        assert_eq!(ran.err, "", "{label}");
    }
}

#[test]
fn a_work_folder_that_cannot_be_removed_ends_with_one() {
    let held = held("clean");
    let rm = "rm: cannot remove '<base>/state/dev-workflow/guard-<id>/.work-<name>': Permission denied\n";
    let clear = |held: &Held| {
        for entry in std::fs::read_dir(&held.state).unwrap().flatten() {
            if entry.file_name().to_string_lossy().starts_with(".work-") {
                std::fs::remove_dir_all(entry.path()).unwrap();
            }
        }
    };
    let ran = held.run("config-check", "fail:rm-rmdir:.work-*#0", 13, "");
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str(), ran.work),
        (1, SAME, rm, 1)
    );
    clear(&held);
    append(&held.world.repo.join(".git/config"), "#\n");
    let ran = held.run("compare", "fail:rm-rmdir:.work-*#0", 13, "");
    assert_eq!((ran.code, ran.work), (1, 1), "33 ではなく 1");
    assert!(ran.out.contains("GIT_SKIPPED=yes\n"));
    assert!(ran.err.ends_with(rm), "{}", ran.err);
}

#[test]
fn a_signal_at_a_tool_ends_with_twenty_and_no_output() {
    let held = held("clean");
    for sub in ["config-check", "compare"] {
        for number in [15, 2, 1] {
            let ran = held.run(sub, "sha256-env", number, "signal");
            assert_eq!(
                (ran.code, ran.out.as_str(), ran.err.as_str(), ran.work),
                (20, "", "", 0),
                "{sub} {number}"
            );
        }
    }
}

#[test]
fn an_ignored_sigchld_does_not_lose_the_children() {
    // 旧版の bash は自分の処理を置くので、無視を引き継いでも `CONFIG=same`。
    let held = held("clean");
    let ran = held.run("config-check", IGNORE_CHILD, 0, "");
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (0, SAME, "")
    );
    let ran = held.run("compare", IGNORE_CHILD, 0, "");
    assert_eq!(
        (ran.code, ran.out.as_str(), ran.err.as_str()),
        (0, NORMAL, "")
    );
}

/// 固定期待の配置の記録。場面は、測定(`implement_guard_measure.py` の `HELD_SCENES`)と同じ。
fn measured_world(record: &serde_json::Value) -> Held {
    let world = signal_world(record["layout"].as_str().unwrap());
    let repo = world.repo.clone();
    let put = |rel: &str, text: &str| std::fs::write(repo.join(rel), text).unwrap();
    let relink = |target: &str| {
        let _ = std::fs::remove_file(repo.join("ln"));
        std::os::unix::fs::symlink(target, repo.join("ln")).unwrap();
    };
    let stash = |text: &str| {
        let kept = std::fs::read(repo.join("a.txt")).unwrap();
        put("a.txt", text);
        git_in(&repo, &["stash", "-q"], true);
        std::fs::write(repo.join("a.txt"), kept).unwrap();
    };
    let scene = record["scenario"].as_str().unwrap();
    match scene {
        "worktree" => {
            relink("a.txt");
            append(&repo.join(".git/info/exclude"), "/task/\n");
        }
        "gitmeta" => {
            git_in(&repo, &["branch", "gone"], true);
            stash("one\n");
        }
        _ => {}
    }
    let mut held = held_in(world);
    match scene {
        "same" => {}
        "hooks" => append(&repo.join(".git/hooks/added"), "x\n"),
        "worktree" => {
            put("a.txt", "changed\n");
            put("u1.txt", "changed\n");
            std::fs::remove_file(repo.join("u2.txt")).unwrap();
            relink("u1.txt");
            put("task/t.md", "changed\n");
            if repo.join("sub").exists() {
                put("sub/x", "changed\n");
            }
        }
        "gitmeta" => {
            git_in(&repo, &["branch", "-q", "-D", "gone"], true);
            git_in(&repo, &["branch", "added"], true);
            git_in(&repo, &["stash", "drop", "-q"], true);
            stash("two\n");
        }
        "midway" => held.change_hooks_midway(),
        "unreadable" => {
            put("a.txt", "changed\n");
            let closed = std::fs::Permissions::from_mode(0);
            std::fs::set_permissions(repo.join("a.txt"), closed).unwrap();
        }
        other => panic!("知らない場面 {other}"),
    }
    held
}

fn measured_outcome(ran: &Ran) -> serde_json::Value {
    serde_json::json!({"rc": ran.code, "stdout": ran.out, "stderr": ran.err, "work": ran.work})
}

#[test]
fn faults_match_the_measured_old_version() {
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_COMPARE).unwrap();
    let faults = data["faults"].as_array().unwrap();
    // 旧版と比べる分と、Rust だけの分(合計 46)。
    assert!(faults.len() >= 44);
    let only: serde_json::Value = serde_json::from_str(RUST_ONLY_MKFIFO).unwrap();
    let only = only["compare_faults"].as_array().unwrap();
    assert!(only.len() >= 2);
    let mut failures = Vec::new();
    for record in faults.iter().chain(only) {
        // LD_PRELOAD で起こした失敗の文は、Linux の旧版で測った物なので、Linux だけで照らす。
        let old = record["old"].as_str().unwrap();
        if !cfg!(target_os = "linux") && old.starts_with("preload:") {
            continue;
        }
        let sub = record["sub"].as_str().unwrap();
        let errno = i32::try_from(record["errno"].as_i64().unwrap()).unwrap();
        let point = match record["point"].as_str().unwrap() {
            // 固定期待に差し込み点の名前が無い物。
            "" => match old {
                "nth:find-hooks" => "fail:find-hooks",
                // Rust は fsmeta.old2 をファイルにしないので、この失敗は起きない。
                "preload:read:/fsmeta.old2:cmp" => continue,
                other => panic!("差し込み点の無い失敗 {other}"),
            },
            point => point,
        };
        // 測定の errno 0 は、道具の文を出さない失敗。
        let ran = measured_world(record).run(sub, point, errno.max(1), "");
        let got = measured_outcome(&ran);
        if got != record["outcome"] {
            failures.push(format!(
                "{} {sub}: Rust {got} / 旧版 {}",
                record["fault"], record["outcome"]
            ));
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
    check_roots(&data);
}

/// `.work-*` を消せないとき: ふつうの終わり・罠の信号(TERM・INT・HUP)・終わりの信号(USR1・ALRM)の 3 つの道の、
/// 終了値・文の数・残る物。旧版を測ったのは Linux の基準の容器だけ(信号の番号も Linux の値)。
#[test]
fn a_work_folder_that_stays_matches_the_measured_old_version() {
    if !cfg!(target_os = "linux") {
        return;
    }
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_COMPARE).unwrap();
    let records = data["held_work"].as_array().unwrap();
    assert_eq!(records.len(), 33);
    let mut failures = Vec::new();
    for record in records {
        let text = |key: &str| record[key].as_str().unwrap();
        let held = measured_world(record);
        let number = i32::try_from(record["signal_number"].as_i64().unwrap()).unwrap();
        let side = format!("hold:{}", text("hold"));
        let ran = held.run(text("sub"), text("point"), number, &side);
        for work in work_folders(&held.state) {
            let open = std::fs::Permissions::from_mode(0o700);
            std::fs::set_permissions(work.join("zz"), open).unwrap();
        }
        let got = measured_outcome(&ran);
        if got != record["outcome"] {
            failures.push(format!(
                "{} {} {}: Rust {got} / 旧版 {}",
                text("sub"),
                text("end"),
                text("signal"),
                record["outcome"]
            ));
        }
    }
    assert!(failures.is_empty(), "{}", failures.join("\n"));
}

fn check_roots(data: &serde_json::Value) {
    let roots = data["roots"].as_array().unwrap();
    assert!(roots.len() >= 10);
    let mut held = held("clean");
    let file = held.state.join("snapshot/config-contexts.txt");
    let text = std::fs::read_to_string(&file).unwrap();
    for record in roots {
        let (pair, sub) = (
            record["pair"].as_str().unwrap(),
            record["sub"].as_str().unwrap(),
        );
        let row = format!("\nroot\t{pair}\t");
        std::fs::write(&file, text.replace("\nroot\t0:0\t", &row)).unwrap();
        held.redigest();
        assert_eq!(
            measured_outcome(&held.plain(sub)),
            record["outcome"],
            "{pair} {sub}"
        );
    }
}

#[test]
fn signals_match_the_measured_old_version() {
    // 旧版を測ったのは Linux の基準の容器だけ。
    if !cfg!(target_os = "linux") {
        return;
    }
    let data: serde_json::Value = serde_json::from_str(EXPECTED_OLD_COMPARE_SIGNALS).unwrap();
    let records = data["signals"].as_array().unwrap();
    // 旧版と比べる分と、Rust だけの分(合計 711)。
    assert!(records.len() >= 699);
    let only: serde_json::Value = serde_json::from_str(RUST_ONLY_MKFIFO).unwrap();
    let only = only["compare_signals"].as_array().unwrap();
    assert!(only.len() >= 12);
    // 記録は、同じ配置と場面で使い回す(どちらのコマンドも、記録とリポジトリを変えない)。
    let mut worlds = std::collections::HashMap::new();
    for record in records.iter().chain(only) {
        let place = (record["layout"].to_string(), record["scenario"].to_string());
        let held = worlds
            .entry(place)
            .or_insert_with(|| measured_world(record));
        let sub = record["sub"].as_str().unwrap();
        let number = match record["signal"].as_str().unwrap() {
            "TERM" => 15,
            "INT" => 2,
            "HUP" => 1,
            other => panic!("知らない信号 {other}"),
        };
        let point = format!(
            "{}#{}",
            record["rust_point"].as_str().unwrap(),
            record["occurrence"].as_u64().unwrap()
        );
        let got = measured_outcome(&held.run(sub, &point, number, "signal"));
        held.restore_midway();
        let seen: Vec<serde_json::Value> = record["outcomes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|outcome| {
                let mut outcome = outcome.clone();
                outcome.as_object_mut().unwrap().remove("count");
                outcome
            })
            .collect();
        assert!(
            seen.contains(&got),
            "{} {sub} {} 行 {} {}({point}): Rust の結果 {got} が旧版の結果 {seen:?} に無い",
            record["layout"],
            record["tool"],
            record["line"],
            record["signal"]
        );
    }
}
