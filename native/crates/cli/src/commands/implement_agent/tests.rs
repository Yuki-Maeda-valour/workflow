//! R4X-1・R4X-2 の単体テスト。旧版との比較で見えない部分(論理の `cd` の値・EXIT の罠の時点・翻訳ファイルを探す順・
//! 組み込みの書き込みの誤りの文・訳した errno の文)と、入力からは届かない分岐(既定表の形の崩れ G1・G4)と、
//! 旧版を止められない隙間・Mac のフォルダの固定・時刻帯の決定・境界の終わり方を確かめる。
//! 論理の `cd` の値は、基準の容器の bash 5.2.21 で測った固定期待。
use super::locale::{Catalog, Codeset, ToolLocale, catalog_candidates, select_languages};
use super::shell::{Exit, Phase, Shell};
use super::stdio::Io;
use super::*;
use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;

const OLD: &[u8] = include_bytes!(
    "../../../../../../plugins/dev-workflow/skills/do-task/scripts/implement-agent.sh"
);

/// 受けた信号の印はプロセスの全体で1つなので、Shell を使う単体テストは1つずつ流す。
static SIGNALS: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn lock() -> std::sync::MutexGuard<'static, ()> {
    let guard = SIGNALS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    os::clear_all_pending();
    guard
}

/// 書き込みを覚える偽の書き先。`fail` は (fd, 何回目の write から失敗するか, errno)。`raise` は、書くたびに
/// 受けたことにする信号。
#[derive(Default)]
struct Capture {
    out: Rc<RefCell<Vec<(i32, Vec<u8>)>>>,
    fail: Option<(i32, usize, i32)>,
    count: usize,
    raise: Option<i32>,
    /// ログ(fd 7)へ結んだファイル。書いた物は `out` にも覚える。
    log: Option<std::fs::File>,
}

impl Io for Capture {
    fn write(&mut self, fd: i32, data: &[u8]) -> std::io::Result<usize> {
        if let Some(signal) = self.raise {
            os::simulate_signal(signal);
        }
        if let Some((target, from, errno)) = self.fail
            && target == fd
        {
            self.count += 1;
            if self.count >= from && self.count < from + 1 {
                return Err(std::io::Error::from_raw_os_error(errno));
            }
        }
        if fd == super::stdio::LOG_FD
            && let Some(log) = self.log.as_mut()
        {
            std::io::Write::write_all(log, data)?;
        }
        self.out.borrow_mut().push((fd, data.to_vec()));
        Ok(data.len())
    }

    fn attach_log(&mut self, fd: std::os::fd::OwnedFd) {
        self.log = Some(fd.into());
    }

    fn blksize(&mut self, _fd: i32) -> Option<i64> {
        Some(4096)
    }
}

type Written = Rc<RefCell<Vec<(i32, Vec<u8>)>>>;

fn shell_with(
    fail: Option<(i32, usize, i32)>,
) -> (Shell, Written, std::sync::MutexGuard<'static, ()>) {
    shell_raising(fail, None)
}

fn shell_raising(
    fail: Option<(i32, usize, i32)>,
    raise: Option<i32>,
) -> (Shell, Written, std::sync::MutexGuard<'static, ()>) {
    let guard = lock();
    let out = Rc::new(RefCell::new(Vec::new()));
    let capture = Capture {
        out: out.clone(),
        fail,
        count: 0,
        raise,
        log: None,
    };
    let mut shell = Shell::new(Box::new(capture));
    shell.real_signals = false;
    shell.set_exit_trap();
    shell.err_trap = true;
    (shell, out, guard)
}

fn written(out: &Rc<RefCell<Vec<(i32, Vec<u8>)>>>, fd: i32) -> Vec<u8> {
    out.borrow()
        .iter()
        .filter(|(f, _)| *f == fd)
        .flat_map(|(_, d)| d.clone())
        .collect()
}

#[test]
fn usage_copy_matches_old_lines() {
    let lines: Vec<&[u8]> = OLD.split_inclusive(|b| *b == b'\n').collect();
    let expected: Vec<u8> = lines[1..98].concat();
    assert_eq!(args::USAGE, expected.as_slice());
    assert_eq!(lines[98], b"# --- end usage ---\n");
}

#[test]
fn site_table_matches_old_lines() {
    let lines: Vec<&[u8]> = OLD.split(|b| *b == b'\n').collect();
    for site in sites::ALL {
        let line = lines[site.line as usize - 1];
        let text = site.text.as_bytes();
        assert!(
            line.windows(text.len()).any(|w| w == text),
            "{}: 行 {} に {:?} が無い: {:?}",
            site.name,
            site.line,
            site.text,
            String::from_utf8_lossy(line)
        );
    }
}

#[test]
fn g1_start_command_without_write_flag_is_caught_by_argv_check() {
    // 旧 selftest の G1: 起動コマンドから書き込みフラグを落とすと、argv 照合(R4X-3 の判定 3′-argv)が止める。
    let table = state::lookup(b"codex").unwrap();
    let shape = state::read_tokens(table.write_flag);
    let good = state::build_cmd(table.command, b"", b"prompt");
    assert!(state::tokens_in_argv(&good, &shape[0], &shape[1]));
    let broken = state::build_cmd(b"codex exec -m {model}", b"", b"prompt");
    assert!(!state::tokens_in_argv(&broken, &shape[0], &shape[1]));
    // `{model}` が空ならフラグごと落とす。`-` で始まるプロンプトの前に `--`。
    assert_eq!(
        state::build_cmd(table.command, b"", b"-x"),
        vec![
            b"codex".to_vec(),
            b"exec".to_vec(),
            b"--sandbox".to_vec(),
            b"workspace-write".to_vec(),
            b"--".to_vec(),
            b"-x".to_vec()
        ]
    );
    assert!(state::tokens_in_argv(
        &[b"--sandbox=workspace-write".to_vec()],
        b"--sandbox",
        b"workspace-write"
    ));
}

#[test]
fn g4_broken_table_shape_dies_internal_20() {
    for (write, probe, label, value) in [
        (
            &b"--sandbox"[..],
            &b"--sandbox read-only"[..],
            "書き込みフラグ",
            "--sandbox",
        ),
        (b"--sandbox workspace-write", b"", "プローブ用フラグ", ""),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let table = state::Table {
            write_flag: write,
            probe_flag: probe,
            ..state::TABLE[0]
        };
        let result = state::check_shape(&mut shell, &table);
        assert_eq!(result.err(), Some(Exit::Code(20)));
        let want = format!(
            "ERROR [internal] 実装用既定表の{label}が「フラグ 値」の形になっていない: '{value}'\n"
        );
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
    }
    let (mut shell, _, _guard) = shell_with(None);
    let shape = state::check_shape(&mut shell, &state::TABLE[0]).unwrap();
    assert_eq!(shape.write_name, b"--sandbox");
    assert_eq!(shape.write_value, b"workspace-write");
}

#[test]
fn echo_write_error_goes_to_err_trap_with_old_line() {
    // need_val の echo(312 行)が書けない → bash の誤りの文 → ERR の罠(on_err)の行と終了値 20。
    let (mut shell, out, _guard) = shell_with(Some((2, 1, 28)));
    let argv = vec![std::ffi::OsString::from("--runner")];
    let result = args::parse(&mut shell, &argv);
    assert_eq!(result.err(), Some(Exit::Code(20)));
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "implement-agent.sh: line 312: echo: write error: No space left on device\nERROR [internal] 予期しない失敗(終了コード 1・行 312)\n"
    );
}

#[test]
fn fail_usage_and_die_lines() {
    let (mut shell, out, _guard) = shell_with(None);
    assert_eq!(shell.fail_usage(b"x"), Exit::Code(2));
    assert_eq!(written(&out, 2), "ERROR [usage] x\n".as_bytes());
    // 受けた信号の印の鍵は入れ子にできないので、次の Shell を作る前に放す。
    drop(_guard);
    let (mut shell, out, _guard) = shell_with(Some((2, 1, 28)));
    assert_eq!(shell.die(20, "internal", b"y"), Exit::Code(20));
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "implement-agent.sh: line 275: echo: write error: No space left on device\nERROR [internal] 予期しない失敗(終了コード 1・行 275)\n"
    );
}

/// 保護領域に見立てたフォルダ(EXIT の罠が走れば消える)。
fn state_folder(shell: &mut Shell, dir: &std::path::Path) -> PathBuf {
    let state = dir.join("state");
    std::fs::create_dir_all(state.join("inside")).unwrap();
    shell.state_dir = bytes(&state);
    state
}

/// 閉じたパイプ(SIGPIPE)で終わるときに消すのは、この回に自分が作った保護領域だけ。先に在った同じ形の名前の
/// フォルダは、空でも中身があっても残る。
#[test]
fn signal_death_removes_only_the_state_folder_made_by_this_run() {
    let dir = tempdir("own-state-only");
    let names = |dir: &std::path::Path| {
        let mut names: Vec<_> = std::fs::read_dir(dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect();
        names.sort();
        names
    };
    std::fs::create_dir(dir.join("implement-AAAAAA")).unwrap();
    std::fs::create_dir(dir.join("implement-BBBBBB")).unwrap();
    std::fs::write(dir.join("implement-BBBBBB/help.txt"), b"keep\n").unwrap();
    let before = names(&dir);
    let (mut shell, _, _guard) = shell_with(None);
    state::make_state_dir(&mut shell, &bytes(&dir)).unwrap();
    let own = PathBuf::from(
        <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(&shell.state_dir),
    );
    assert_eq!(own.parent(), Some(dir.as_path()));
    assert!(
        !before
            .iter()
            .any(|name| Some(name.as_os_str()) == own.file_name())
    );
    assert_eq!(
        std::fs::read_dir(&own).unwrap().count(),
        0,
        "作った直後は空"
    );
    assert_eq!(names(&dir).len(), before.len() + 1);
    assert_eq!(shell.die_by(os::SIGPIPE), Exit::Signal(os::SIGPIPE));
    assert_eq!(names(&dir), before);
    assert_eq!(
        std::fs::read(dir.join("implement-BBBBBB/help.txt")).unwrap(),
        b"keep\n"
    );
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn exit_trap_runs_once_at_exit_and_signal_death() {
    let dir = tempdir("exit-trap");
    let (mut shell, _, _guard) = shell_with(None);
    let state = state_folder(&mut shell, &dir);
    assert_eq!(shell.exit(2), Exit::Code(2));
    assert!(!state.exists(), "EXIT の罠が cleanup を走らせた");
    let state = state_folder(&mut shell, &dir);
    assert_eq!(shell.exit(3), Exit::Code(3));
    assert!(state.exists(), "EXIT の罠は 1 回だけ");
    // 受けた信号の印の鍵は入れ子にできないので、次の Shell を作る前に放す。
    drop(_guard);
    let (mut shell, _, _guard) = shell_with(None);
    let state = state_folder(&mut shell, &dir);
    assert_eq!(shell.die_by(os::SIGPIPE), Exit::Signal(os::SIGPIPE));
    assert!(!state.exists(), "終わりの信号でも EXIT の罠が走る");
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn on_signal_writes_aborted_line_and_code() {
    for (signal, name, code) in [
        (os::SIGTERM, "TERM", 143u8),
        (os::SIGHUP, "HUP", 129),
        (os::SIGINT, "INT", 130),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        assert_eq!(shell.phase, Phase::Traps);
        assert_eq!(shell.on_signal(signal), Exit::Code(code));
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "ERROR [aborted] シグナル {name} を受信したため中止した(外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った)\n"
            )
        );
    }
    // 罠の中の書き込みの失敗は、ERR の罠を外した後の set -e で終了値 1。
    let (mut shell, _, _guard) = shell_with(Some((2, 1, 28)));
    shell.set_signal_traps();
    assert_eq!(shell.on_signal(os::SIGTERM), Exit::Code(1));
}

#[test]
fn job_notice_line_matches_bash_format() {
    let status = |signal, core| launch::Status {
        pid: 20,
        status: os::ChildStatus::Signaled(signal, core),
        stdout: Vec::new(),
    };
    for (signal, core, want) in [
        (
            25,
            true,
            "implement-agent.sh: line 354:    20 File size limit exceeded(core dumped) LC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2> /dev/null\n",
        ),
        (
            25,
            false,
            "implement-agent.sh: line 354:    20 File size limit exceededLC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2> /dev/null\n",
        ),
        (
            3,
            true,
            "implement-agent.sh: line 354:    20 Quit                    (core dumped) LC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2> /dev/null\n",
        ),
        (2, false, ""),
        (13, false, ""),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        launch::notify(&mut shell, 354, &status(signal, core), args::GREP_TEXT);
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
    }
}

/// 罠のある信号で死んだ子の知らせは、信号の名前の 1 行だけ。罠の前と、罠を外した後は、番号つきの行に戻る。
#[test]
fn notice_of_a_trapped_signal_is_only_its_name() {
    let notice = |shell: &mut Shell, signal| {
        let status = launch::Status {
            pid: 20,
            status: os::ChildStatus::Signaled(signal, false),
            stdout: Vec::new(),
        };
        launch::notify(shell, 150, &status, b"x");
    };
    let numbered = |name: &str| format!("implement-agent.sh: line 150:    20 {name:<24}x\n");
    // (信号, 罠が無いとき, 罠があるとき)
    for (signal, before, during) in [
        (os::SIGHUP, numbered("Hangup"), "Hangup\n".to_owned()),
        (os::SIGTERM, "Terminated\n".into(), "Terminated\n".into()),
        (os::SIGINT, String::new(), String::new()),
        (os::SIGPIPE, String::new(), String::new()),
        (9, numbered("Killed"), numbered("Killed")),
        (
            25,
            numbered("File size limit exceeded"),
            numbered("File size limit exceeded"),
        ),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        notice(&mut shell, signal);
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), before);
        out.borrow_mut().clear();
        shell.set_signal_traps();
        notice(&mut shell, signal);
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), during);
        // 起動時に無視されていて罠を置けなかった信号は、番号つきの行のまま。
        let hooked = std::mem::take(&mut shell.hooked);
        out.borrow_mut().clear();
        notice(&mut shell, signal);
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), before);
        shell.hooked = hooked;
        // 中止の処理は、始めに罠を外す。
        assert_eq!(shell.on_signal(os::SIGTERM), Exit::Code(143));
        out.borrow_mut().clear();
        notice(&mut shell, signal);
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), before);
    }
}

/// Mac の信号の番号の読み替えは、darwin の `signal.h` の名前と Linux の名前の組で決まる(どの OS でも確かめる)。
#[test]
fn mac_signal_numbers_map_to_the_same_names() {
    let same = (1..=31).filter(|n| ![7, 10, 12, 16, 17, 18, 19, 20, 23, 29, 30, 31].contains(n));
    let table = [
        (7, None),      // SIGEMT(Linux に無い)
        (10, Some(7)),  // SIGBUS
        (12, Some(31)), // SIGSYS
        (16, Some(23)), // SIGURG
        (17, Some(19)), // SIGSTOP
        (18, Some(20)), // SIGTSTP
        (19, Some(18)), // SIGCONT
        (20, Some(17)), // SIGCHLD
        (23, Some(29)), // SIGIO
        (29, None),     // SIGINFO(Linux に無い)
        (30, Some(10)), // SIGUSR1
        (31, Some(12)), // SIGUSR2
    ];
    for (signal, want) in table.into_iter().chain(same.map(|n| (n, Some(n)))) {
        assert_eq!(launch::linux_number(signal, true), want, "{signal}");
        assert_eq!(launch::linux_number(signal, false), Some(signal));
    }
}

/// 知らせの行は、OS の信号の番号の違いを吸収して、Linux の旧版と同じ文になる。
#[test]
fn notices_use_the_names_of_this_systems_numbers() {
    #[cfg(target_os = "macos")]
    let table = [
        (7, "Unknown signal 7"),
        (10, "Bus error"),
        (12, "Bad system call"),
        (30, "User defined signal 1"),
        (31, "User defined signal 2"),
    ];
    #[cfg(not(target_os = "macos"))]
    let table = [
        (7, "Bus error"),
        (10, "User defined signal 1"),
        (12, "User defined signal 2"),
    ];
    for (signal, text) in table
        .into_iter()
        .chain([(9, "Killed"), (14, "Alarm clock")])
    {
        let status = launch::Status {
            pid: 20,
            status: os::ChildStatus::Signaled(signal, false),
            stdout: Vec::new(),
        };
        let (mut shell, out, _guard) = shell_with(None);
        launch::notify(&mut shell, 534, &status, b"x");
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!("implement-agent.sh: line 534:    20 {text:<24}x\n")
        );
    }
}

#[test]
fn second_signal_after_trap_reset_runs_exit_trap_and_dies() {
    // trap - TERM HUP INT ERR の後に同じ信号をもう一度受けると、bash 5.2.21 は EXIT の罠を走らせてからその信号で終わる。
    let dir = tempdir("second-signal");
    for signal in [os::SIGTERM, os::SIGHUP, os::SIGINT] {
        let (mut shell, out, _guard) = shell_raising(None, Some(signal));
        shell.set_signal_traps();
        let state = state_folder(&mut shell, &dir);
        assert_eq!(shell.on_signal(signal), Exit::Signal(signal));
        assert!(!state.exists(), "EXIT の罠が走った");
        // 1 回目の中止の行は、書いた所まで出る。
        assert!(written(&out, 2).starts_with("ERROR [aborted]".as_bytes()));
        os::clear_all_pending();
    }
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn whitespace_check_follows_gnu_grep_in_c() {
    let dir = tempdir("space");
    for (data, want) in [
        (&b""[..], false),
        (b" \t\n\x0b\x0c\r", false),
        (b"\0", false),
        (b" \0\n\0", false),
        (b"\0x", true),
        (b"\x80", true),
        (b"x", true),
    ] {
        let path = dir.join("p");
        std::fs::write(&path, data).unwrap();
        assert_eq!(
            args::file_has_non_space(path.as_os_str().as_encoded_bytes()),
            want,
            "{data:?}"
        );
    }
    let mut big = vec![b' '; 40001];
    big.push(b'\0');
    std::fs::write(dir.join("big"), &big).unwrap();
    assert!(!args::file_has_non_space(
        dir.join("big").as_os_str().as_encoded_bytes()
    ));
    assert!(!args::file_has_non_space(b"/nonexistent/prompt"));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn lex_norm_and_numbers() {
    for (input, want) in [
        (&b"/a/./b//c/../d"[..], &b"/a/b/d"[..]),
        (b"/..", b"/"),
        (b"/a/../../b", b"/b"),
        (b"/", b"/"),
        (b"", b"/"),
        (b"/x\n/y", b"/x\n/y"),
    ] {
        assert_eq!(state::lex_norm(input), want);
    }
    assert_eq!(childenv::legal_number(b"007"), Some(7));
    assert_eq!(
        childenv::legal_number(b"9223372036854775807"),
        Some(i64::MAX)
    );
    assert_eq!(childenv::legal_number(b"9223372036854775808"), None);
    assert_eq!(childenv::legal_number(b" 5 "), Some(5));
    // 末尾は bash の whitespace()(空白と TAB)だけ。先頭は strtoimax が isspace を読み飛ばす。
    assert_eq!(childenv::legal_number(b"7\t"), Some(7));
    assert_eq!(childenv::legal_number(b"\n7"), Some(7));
    assert_eq!(childenv::legal_number(b"7\n"), None);
    assert_eq!(childenv::legal_number(b"999\n"), None);
    assert_eq!(childenv::legal_number(b"7\r"), None);
    assert_eq!(childenv::adjust_shell_level(Some(b"7\n"), 1), (1, None));
    assert_eq!(childenv::adjust_shell_level(Some(b"999\n"), 1), (1, None));
    assert_eq!(
        childenv::adjust_shell_level(Some(b"999"), 1),
        (1, Some(1000))
    );
    assert_eq!(childenv::adjust_shell_level(Some(b"-5"), 1), (0, None));
}

/// 作業フォルダ。Mac の getcwd の子は、スレッドが 1 つのときだけ作られる。テストの枠組みのスレッドは数えない
/// ことにする(このテストのスレッドだけに効く)。
fn tempdir(label: &str) -> PathBuf {
    os::test_threads::pretend(Some(1));
    let base = std::env::temp_dir().canonicalize().unwrap();
    let dir = base.join(format!("r4x1-test-{label}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// 2 つの項目(見出しと訳)を持つ小さな `.mo` を組む。
fn mo(charset: &str, pairs: &[(&[u8], &[u8])]) -> Vec<u8> {
    let header = format!("Content-Type: text/plain; charset={charset}\n");
    let mut all: Vec<(Vec<u8>, Vec<u8>)> = vec![(Vec::new(), header.into_bytes())];
    for (a, b) in pairs {
        all.push((a.to_vec(), b.to_vec()));
    }
    all.sort();
    let count = all.len() as u32;
    let mut data = Vec::new();
    for value in [0x9504_12de_u32, 0, count, 28, 28 + count * 8, 0, 0] {
        data.extend_from_slice(&value.to_le_bytes());
    }
    let base = 28 + count * 16;
    let mut strings = Vec::new();
    let mut originals = Vec::new();
    let mut translations = Vec::new();
    for (original, _) in &all {
        originals.push((original.len() as u32, base + strings.len() as u32));
        strings.extend_from_slice(original);
        strings.push(0);
    }
    for (_, translated) in &all {
        translations.push((translated.len() as u32, base + strings.len() as u32));
        strings.extend_from_slice(translated);
        strings.push(0);
    }
    for (length, offset) in originals.into_iter().chain(translations) {
        data.extend_from_slice(&length.to_le_bytes());
        data.extend_from_slice(&offset.to_le_bytes());
    }
    data.extend_from_slice(&strings);
    data
}

#[test]
fn gettext_selects_languages_like_glibc() {
    // C・POSIX・C.UTF-8 は LANGUAGE を見ない(基準の容器で確かめた)。
    for name in [&b"C"[..], b"POSIX", b"C.UTF-8", b"C.utf8"] {
        assert!(select_languages(name, Some(b"ja")).is_empty());
    }
    assert_eq!(
        select_languages(b"ja_JP.UTF-8", Some(b"fr::ja")),
        vec![b"fr".to_vec(), b"ja".to_vec()]
    );
    assert_eq!(
        select_languages(b"ja_JP.UTF-8", None),
        vec![b"ja_JP.UTF-8".to_vec()]
    );
    assert_eq!(
        select_languages(b"ja_JP.UTF-8", Some(b"")),
        vec![b"ja_JP.UTF-8".to_vec()]
    );
}

#[test]
fn msgid_is_searched_in_every_found_catalog() {
    // glibc は、最初に見つけた翻訳ファイルに msgid が無ければ、後の候補(ほかの名前の形と locale-langpack)でも探す。
    let dir = tempdir("split");
    let first = dir.join("locale");
    let second = dir.join("langpack");
    for (base, name, msgid, text) in [
        (
            &first,
            "ja_JP",
            &b"missing operand"[..],
            "オペランドがありません",
        ),
        (&first, "ja", b"write error", "書き込みエラー"),
        (&second, "ja", b"extra operand %s", "余分な演算子 %s"),
    ] {
        let folder = base.join(name).join("LC_MESSAGES");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(
            folder.join("coreutils.mo"),
            mo("UTF-8", &[(msgid, text.as_bytes())]),
        )
        .unwrap();
    }
    let mut locale = ToolLocale::fixed(b"ja_JP.UTF-8", &[b"ja_JP.UTF-8"], Codeset::Utf8);
    locale.dirs = vec![first, second];
    assert_eq!(
        locale.gettext("coreutils", b"missing operand").unwrap(),
        "オペランドがありません".as_bytes()
    );
    assert_eq!(
        locale.gettext("coreutils", b"write error").unwrap(),
        "書き込みエラー".as_bytes()
    );
    assert_eq!(
        locale.gettext("coreutils", b"extra operand %s").unwrap(),
        "余分な演算子 %s".as_bytes()
    );
    assert_eq!(locale.gettext("coreutils", b"none").unwrap(), b"none");
    std::fs::remove_dir_all(dir).unwrap();
}

fn hex(text: &str) -> Vec<u8> {
    (0..text.len() / 2)
        .map(|i| u8::from_str_radix(&text[i * 2..i * 2 + 2], 16).unwrap())
        .collect()
}

#[test]
fn tools_match_the_measured_gnu_outputs() {
    // 基準の容器で本物の dirname・basename を測った固定期待(native/ci/implement_agent_fixtures/tool_outputs.json)。
    // 翻訳ファイルは固定期待の訳から作り、道具は起動しない(全 OS で流れる)。
    let data: serde_json::Value = serde_json::from_str(include_str!(
        "../../../../../ci/implement_agent_fixtures/tool_outputs.json"
    ))
    .unwrap();
    let dir = tempdir("tools");
    for domain in ["coreutils", "libc"] {
        let pairs: Vec<(Vec<u8>, Vec<u8>)> = data["catalogs"][domain]
            .as_array()
            .unwrap()
            .iter()
            .map(|pair| {
                (
                    hex(pair[0].as_str().unwrap()),
                    hex(pair[1].as_str().unwrap()),
                )
            })
            .filter(|(msgid, _)| !msgid.is_empty())
            .collect();
        let borrowed: Vec<(&[u8], &[u8])> = pairs
            .iter()
            .map(|(a, b)| (a.as_slice(), b.as_slice()))
            .collect();
        let folder = dir.join("ja/LC_MESSAGES");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join(format!("{domain}.mo")), mo("UTF-8", &borrowed)).unwrap();
    }
    let cases = data["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 594);
    let mut compared = 0;
    let mut launched = 0;
    for case in cases {
        let tool = match case["tool"].as_str().unwrap() {
            "dirname" => tools::Tool::Dirname,
            _ => tools::Tool::Basename,
        };
        let label = case["setting"].as_str().unwrap();
        let setting = &data["settings"][label];
        let languages: Vec<Vec<u8>> = setting["languages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|l| l.as_str().unwrap().as_bytes().to_vec())
            .collect();
        let borrowed: Vec<&[u8]> = languages.iter().map(Vec::as_slice).collect();
        let codeset = locale::Codeset::from_name(setting["codeset"].as_str().unwrap().as_bytes());
        let value = hex(case["value"].as_str().unwrap());
        if let Codeset::Other(_) = codeset {
            // 決定の表の (2): Rust の中で作らず、道具を起動する(state::run_tool)。
            launched += 1;
            continue;
        }
        let mut tool_locale = ToolLocale::fixed(
            setting["messages"].as_str().unwrap().as_bytes(),
            &borrowed,
            codeset,
        );
        tool_locale.dirs = vec![dir.clone()];
        let run = tools::run(tool, &mut tool_locale, tool.name(), &[&value]).unwrap();
        let what = format!(
            "{label} {} {:?}",
            case["tool"],
            String::from_utf8_lossy(&value)
        );
        assert_eq!(
            run.stdout,
            hex(case["stdout"].as_str().unwrap()),
            "stdout {what}"
        );
        assert_eq!(
            run.stderr.concat(),
            hex(case["stderr"].as_str().unwrap()),
            "stderr {what}"
        );
        assert_eq!(
            i64::from(run.status),
            case["status"].as_i64().unwrap(),
            "status {what}"
        );
        compared += 1;
    }
    assert_eq!((compared, launched), (540, 54));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn catalogs_are_searched_in_the_measured_order() {
    // 基準の容器で strace で確かめた順: /usr/share/locale の全部の形、次に /usr/share/locale-langpack の全部の形。
    let dirs: Vec<PathBuf> = locale::CATALOG_DIRS.iter().map(PathBuf::from).collect();
    let found: Vec<String> = catalog_candidates(&dirs, b"ja_JP.UTF-8", "coreutils")
        .into_iter()
        .map(|p| p.display().to_string())
        .collect();
    let mut want = Vec::new();
    for dir in ["/usr/share/locale", "/usr/share/locale-langpack"] {
        for name in [
            "ja_JP.UTF-8",
            "ja_JP.utf8",
            "ja_JP",
            "ja.UTF-8",
            "ja.utf8",
            "ja",
        ] {
            want.push(format!("{dir}/{name}/LC_MESSAGES/coreutils.mo"));
        }
    }
    assert_eq!(found, want);
}

#[test]
fn translations_are_read_at_run_time_and_converted() {
    let dir = tempdir("mo");
    let first = dir.join("locale");
    let second = dir.join("langpack");
    std::fs::create_dir_all(second.join("ja/LC_MESSAGES")).unwrap();
    std::fs::write(
        second.join("ja/LC_MESSAGES/coreutils.mo"),
        mo(
            "UTF-8",
            &[(b"missing operand", "オペランドがありません".as_bytes())],
        ),
    )
    .unwrap();
    std::fs::write(
        second.join("ja/LC_MESSAGES/libc.mo"),
        mo(
            "UTF-8",
            &[(
                b"No such file or directory",
                "そのようなファイルやディレクトリはありません".as_bytes(),
            )],
        ),
    )
    .unwrap();
    std::fs::create_dir_all(first.join("fr/LC_MESSAGES")).unwrap();
    std::fs::write(
        first.join("fr/LC_MESSAGES/coreutils.mo"),
        mo("ISO-8859-1", &[(b"other", b"autre")]),
    )
    .unwrap();
    let dirs = vec![first.clone(), second.clone()];
    let mut locale = ToolLocale::fixed(b"ja_JP.UTF-8", &[b"fr", b"ja"], Codeset::Utf8);
    locale.dirs = dirs.clone();
    // fr の翻訳ファイルはあるが msgid が無い → 次の ja。
    assert_eq!(
        locale.gettext("coreutils", b"missing operand").unwrap(),
        "オペランドがありません".as_bytes()
    );
    assert_eq!(locale.gettext("coreutils", b"none").unwrap(), b"none");
    // 訳が UTF-8 でない翻訳ファイルにあれば、道具を起動する。
    assert!(locale.gettext("coreutils", b"other").is_err());
    // 訳した errno の文。
    assert_eq!(
        locale.strerror(2).unwrap(),
        "そのようなファイルやディレクトリはありません".as_bytes()
    );
    // ASCII の地域設定では 1 字ずつ `?`。
    let mut ascii = ToolLocale::fixed(b"ja_JP.UTF-8", &[b"ja"], Codeset::Ascii);
    ascii.dirs = dirs;
    assert_eq!(
        ascii.gettext("coreutils", b"missing operand").unwrap(),
        b"???????????"
    );
    // UTF-8 でも ASCII でもない文字コードは、訳を作らない。
    let mut other = ToolLocale::fixed(b"ja_JP.eucJP", &[b"ja"], Codeset::Other(b"EUC-JP".to_vec()));
    assert!(other.gettext("coreutils", b"missing operand").is_err());
    assert!(Catalog::parse(vec![0; 3]).is_none());
    std::fs::remove_dir_all(dir).unwrap();
}

/// 論理の `cd` の値(`real_dir` の値。基準の容器の bash 5.2.21 で測った固定期待)。`@T` は木の根。
const LOGICAL_CD: &[(&str, Option<&str>, Option<&str>, &str, Option<&str>)] = &[
    // (名前, HOME, OLDPWD, 値, 期待〈None は失敗〉)
    ("sub", Some("@T/home"), None, "sub", Some("@T/w/sub")),
    ("l2dotdot", Some("@T/home"), None, "l2/..", Some("@T/w")),
    (
        "abslinkdotdot",
        Some("@T/home"),
        None,
        "@T/link/..",
        Some("@T"),
    ),
    (
        "dash-old",
        Some("@T/home"),
        Some("@T/old"),
        "-",
        Some("@T/old\n@T/old"),
    ),
    ("dash-noold", Some("@T/home"), None, "-", None),
    (
        "dash-oldfile",
        Some("@T/home"),
        Some("@T/a/b/../../w/sub/../../link"),
        "-",
        Some("@T/a/b/../../w/sub/../../link\n@T/a/b"),
    ),
    ("P-home", Some("@T/home"), None, "-P", Some("@T/home")),
    ("P-nohome", None, None, "-P", None),
    ("L-home", Some("@T/home"), None, "-L", Some("@T/home")),
    ("dd-home", Some("@T/home"), None, "--", Some("@T/home")),
    ("e-home", Some("@T/home"), None, "-e", Some("@T/home")),
    ("Pe-home", Some("@T/home"), None, "-Pe", Some("@T/home")),
    ("LP-home", Some("@T/home"), None, "-LP", Some("@T/home")),
    ("x", Some("@T/home"), None, "-x", None),
    ("at", Some("@T/home"), None, "-@", None),
    ("help", Some("@T/home"), None, "--help", None),
    ("dot", Some("@T/home"), None, ".", Some("@T/w")),
    ("dotdot", Some("@T/home"), None, "..", Some("@T")),
    ("L-emptyhome", Some(""), None, "-L", Some("@T/w")),
    ("P-emptyhome", Some(""), None, "-P", None),
    (
        "up-sub",
        Some("@T/home"),
        None,
        "../w/sub",
        Some("@T/w/sub"),
    ),
    ("missing", Some("@T/home"), None, "nonexist", None),
    ("dd-relhome", Some("sub"), None, "--", Some("@T/w/sub")),
    ("link", Some("@T/home"), None, "@T/link", Some("@T/a/b")),
];

#[test]
fn logical_cd_matches_measured_bash() {
    // 相対の値は起動時の cwd の下と読むので、cwd を @T/w にした子のテスト実行物の中で確かめる。
    const CHILD: &str = "R4X1_LOGICAL_CD_ROOT";
    if let Ok(root) = std::env::var(CHILD) {
        let root = root.as_bytes().to_vec();
        let at = |text: &str| -> Vec<u8> {
            text.as_bytes()
                .split(|b| *b == b'@')
                .enumerate()
                .flat_map(|(i, part)| {
                    if i == 0 {
                        part.to_vec()
                    } else {
                        let mut out = root.clone();
                        out.extend_from_slice(part.strip_prefix(b"T").unwrap_or(part));
                        out
                    }
                })
                .collect()
        };
        let mut logical_cwd = root.clone();
        logical_cwd.extend_from_slice(b"/wl");
        for (name, home, oldpwd, value, want) in LOGICAL_CD {
            let state = paths::Logical {
                cwd: paths::canonpath(&logical_cwd),
                home: home.map(at),
                oldpwd: oldpwd.map(at).filter(|v| paths::is_dir(v)),
            };
            let got = paths::real_dir(&os::Cwd::startup(), &state, &at(value));
            assert_eq!(got, want.map(at), "{name}");
        }
        println!("CHILD-OK");
        return;
    }
    let root = tempdir("cd");
    for dir in ["a/b", "home", "old", "w/sub", "w/-P", "w/-", "w/-x", "w/--"] {
        std::fs::create_dir_all(root.join(dir)).unwrap();
    }
    std::os::unix::fs::symlink("a/b", root.join("link")).unwrap();
    std::os::unix::fs::symlink("w", root.join("wl")).unwrap();
    std::os::unix::fs::symlink("../a/b", root.join("w/l2")).unwrap();
    let binary = std::env::current_exe().unwrap();
    let output = std::process::Command::new(binary)
        .current_dir(root.join("w"))
        .env(CHILD, &root)
        .args([
            "implement_agent::tests::logical_cd_matches_measured_bash",
            "--exact",
            "--nocapture",
            "--test-threads=1",
        ])
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&output.stdout);
    std::fs::remove_dir_all(&root).unwrap();
    assert!(
        output.status.success() && stdout.contains("CHILD-OK"),
        "{stdout}\n{}",
        String::from_utf8_lossy(&output.stderr)
    );
}

/// (パス, `sh_physpath` の値)。`@` は根の実体(`/` で始まる)。値は、bash 5.2.21 と 5.1.16 の `cd -P`・`pwd -P` と、
/// bash 5.2 の `pathphys.c` を組んだ物で測った(2026-12-26)。
const PHYSPATH: &[(&str, Option<&str>)] = &[
    // 先頭の `/`。
    ("/", Some("/")),
    ("//", Some("//")),
    ("///", Some("/")),
    ("//.", Some("//")),
    ("//..", Some("//")),
    ("/..", Some("/")),
    ("@/d", Some("@/d")),
    ("/@/d", Some("/@/d")),
    ("//@/d", Some("@/d")),
    // 重なった `/`・終わりの `/`・`.`・`..`。
    ("/@//d/./e/", Some("/@/d/e")),
    ("/@/d/e/../..", Some("/@")),
    // 相対のリンク先は先頭の形を変えない。`..` はリンクを解いた後のフォルダから上がる。
    ("/@/d/rel/f", Some("/@/d/e/f")),
    ("/@/d/up/..", Some("/@/d/e")),
    // 絶対のリンク先は、リンク先と残りをつないだ字で先頭の形を決め直す。
    ("/@/abs/f", Some("@/d/e/f")),
    ("@/dbl/e", Some("/@/d/e")),
    ("/@/dbl/../abs", Some("@/d/e")),
    ("/@/tri/e", Some("@/d/e")),
    ("@/root", Some("/")),
    ("@/root/", Some("//")),
    ("@/root@/d", Some("/@/d")),
    ("@/root/@/d", Some("@/d")),
    ("@/two", Some("//")),
    ("@/two@/d", Some("@/d")),
    // 通常ファイルの後の `.` と `..` は見逃し、名前なら失敗する。
    ("@/d/file/.", Some("@/d/file")),
    ("@/d/file/..", Some("@/d")),
    ("@/d/file/x", None),
    // 無い要素・先の無いリンク・輪。
    ("@/none", None),
    ("@/none/..", None),
    ("@/dang", None),
    ("@/loop", None),
    ("", None),
];

/// `PHYSPATH` の木。
fn physpath_tree(label: &str) -> (PathBuf, Vec<u8>) {
    let dir = tempdir(label);
    let root = bytes(&dir);
    assert!(root.starts_with(b"/") && !root.starts_with(b"//"));
    std::fs::create_dir_all(dir.join("d/e/f")).unwrap();
    std::fs::write(dir.join("d/file"), b"").unwrap();
    let text = dir.to_str().unwrap();
    for (name, target) in [
        ("d/rel", "e".to_owned()),
        ("d/up", "../d/e/f".to_owned()),
        ("abs", format!("{text}/d/e")),
        ("dbl", format!("/{text}/d")),
        ("tri", format!("//{text}/d")),
        ("root", "/".to_owned()),
        ("two", "//".to_owned()),
        ("dang", "none".to_owned()),
        ("loop", "loop".to_owned()),
    ] {
        std::os::unix::fs::symlink(target, dir.join(name)).unwrap();
    }
    chain(&dir, "n", "d", paths::MAX_SYMLINKS + 1);
    (dir, root)
}

#[test]
fn physpath_matches_measured_bash() {
    let (dir, root) = physpath_tree("physpath");
    let at = |text: &str| -> Vec<u8> {
        text.split('@')
            .map(str::as_bytes)
            .collect::<Vec<_>>()
            .join(&root[..])
    };
    let show = |value: Option<Vec<u8>>| value.map(|v| String::from_utf8(v).unwrap());
    for (path, want) in PHYSPATH {
        assert_eq!(
            show(paths::physpath(&at(path))),
            show(want.map(at)),
            "{path}"
        );
    }
    // リンクの段数の上限(パスの全体で数える)。
    let max = paths::MAX_SYMLINKS;
    let half = max / 2;
    for (path, want) in [
        (format!("/@/n{max}/e"), Some("/@/d/e")),
        (format!("/@/n{}", max + 1), None),
        (format!("/@/n{half}/../n{half}"), Some("/@/d")),
        (format!("/@/n{half}/../n{}", half + 1), None),
    ] {
        assert_eq!(
            show(paths::physpath(&at(&path))),
            show(want.map(at)),
            "{path}"
        );
    }
    // 長さの上限: 渡したパスが長くても、解いた値が短ければ通る。リンク先と残りと 2 の和が PATH_MAX なら失敗する。
    let long = [at("/@/"), b"d/../".repeat(os::PATH_MAX / 4), b"d".to_vec()].concat();
    assert_eq!(show(paths::physpath(&long)), show(Some(at("/@/d"))));
    for (rest, want) in [
        (os::PATH_MAX - 4, Some(at("/@/d/e"))),
        (os::PATH_MAX - 3, None),
    ] {
        let path = [at("/@/d/rel"), b"/".repeat(rest)].concat();
        assert_eq!(show(paths::physpath(&path)), show(want), "{rest}");
    }
    std::fs::remove_dir_all(dir).unwrap();
}

/// `dir` の下に、`last` へ着く symlink を `steps` 段つなぐ(`<name>1` → last、`<name>2` → `<name>1` …)。最後の名前。
fn chain(dir: &std::path::Path, name: &str, last: &str, steps: usize) -> String {
    let mut before = last.to_owned();
    for step in 1..=steps {
        let link = format!("{name}{step}");
        std::os::unix::fs::symlink(&before, dir.join(&link)).unwrap();
        before = link;
    }
    before
}

#[test]
fn getcwd_after_a_failed_physpath_is_the_moved_folder() {
    let (dir, root) = physpath_tree("moved");
    let at = |tail: &str| [root.as_slice(), tail.as_bytes()].concat();
    let here = os::Cwd::startup();
    let state = paths::Logical {
        cwd: Some(at("")),
        ..Default::default()
    };
    // `//` で始まる値は、`pwd -P` でも残る。移った先の getcwd には残らない(C ライブラリの種類に依らない)。
    let double = [&b"/"[..], &at("/d")].concat();
    assert_eq!(
        paths::real_dir(&here, &state, &double),
        Some(double.clone())
    );
    assert_eq!(
        here.descend(&double, true).unwrap().path().unwrap(),
        at("/d")
    );
    // bash の上限を 1 つ超えた段数: Linux の kernel では `cd` でき、`pwd -P` は移った先の getcwd になる(先頭の
    // `//` は消える)。Mac は kernel の上限も同じ 32 段なので、`cd` が失敗する。
    let deep = format!("/n{}", paths::MAX_SYMLINKS + 1);
    let deep = [b"/", at(&deep).as_slice()].concat();
    let want = (!cfg!(target_os = "macos")).then(|| at("/d"));
    assert_eq!(paths::real_dir(&here, &state, &deep), want);
    // Linux の kernel の上限ちょうどの 40 段(musl の `realpath` では解けない)。41 段は `cd` が失敗する。
    #[cfg(not(target_os = "macos"))]
    {
        let limit = chain(&dir, "k", "d", 40);
        assert_eq!(
            paths::real_dir(&here, &state, &at(&format!("/{limit}"))),
            Some(at("/d"))
        );
        std::os::unix::fs::symlink(&limit, dir.join("over")).unwrap();
        assert_eq!(paths::real_dir(&here, &state, &at("/over")), None);
    }
    // 字面では無いフォルダ(`..` の前がリンク): `cd` は字面のまま移り、getcwd の値になる。
    let physical_only = [b"/", root.as_slice(), b"/d/up/../f"].concat();
    assert_eq!(
        paths::real_dir(&here, &state, &physical_only),
        Some(at("/d/e/f"))
    );
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn descended_folder_knows_its_own_path() {
    // `descend` した先の `path()`: 相対の名前・symlink・重ねて下った先・`..` のどれでも、実体の絶対パスになる。
    // 移る前の値は変わらない。
    let name = "descended_folder_knows_its_own_path";
    // 起動時の cwd は、symlink を通した所にする。
    if !in_child_at(name, "descend", |dir| {
        std::fs::create_dir_all(dir.join("real/a/b")).unwrap();
        std::os::unix::fs::symlink("real", dir.join("link")).unwrap();
        dir.join("link")
    }) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    assert!(root.ends_with("real"));
    let via_link = bytes(&root.with_file_name("link").join("a"));
    let here = os::Cwd::startup();
    for (target, want) in [
        (&b"."[..], root.clone()),
        (b"a", root.join("a")),
        (b"a/b/..", root.join("a")),
        (&via_link, root.join("a")),
    ] {
        let moved = here.descend(target, true).unwrap();
        assert_eq!(moved.path().unwrap(), bytes(&want));
        assert_eq!(
            moved.descend(b"..", true).unwrap().path().unwrap(),
            bytes(want.parent().unwrap())
        );
    }
    assert_eq!(here.path().unwrap(), bytes(&root));
    assert_eq!(std::env::current_dir().unwrap(), root);
    // 後から名前を替えても、下ったフォルダの今のパスになる。
    let moved = here.descend(b"a/b", true).unwrap();
    std::fs::rename("a/b", "a/c").unwrap();
    assert_eq!(moved.path().unwrap(), bytes(&root.join("a/c")));
    println!("CHILD-OK");
}

#[test]
fn unreadable_folder_is_resolved_by_getcwd() {
    // 字面では無いフォルダ(`..` の前がリンク)で、読み取り権限も無いとき: 移った先の getcwd の値になる。`//` で
    // 始まる値でも、getcwd の値なので先頭の `//` は残らない。
    let (dir, root) = physpath_tree("unreadable");
    let at = |tail: &str| [root.as_slice(), tail.as_bytes()].concat();
    let place = dir.join("d/e/closed");
    std::fs::create_dir(&place).unwrap();
    set_mode(&place, 0o333);
    let state = paths::Logical {
        cwd: Some(at("")),
        ..Default::default()
    };
    let here = os::Cwd::startup();
    let got = paths::real_dir(&here, &state, &at("/d/up/../closed"));
    let double = [&b"/"[..], &at("/d/up/../closed")].concat();
    let double = paths::real_dir(&here, &state, &double);
    let plain = paths::real_dir(&here, &state, &at("/d/e/closed"));
    set_mode(&place, 0o755);
    assert_eq!(got, Some(at("/d/e/closed")));
    assert_eq!(double, Some(at("/d/e/closed")));
    assert_eq!(plain, Some(at("/d/e/closed")));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn getcwd_does_not_need_the_parent_to_be_searchable() {
    // 起動時の cwd の親に検索の権限が無いと、絶対のパスでは移れず、相対の値で移った先の getcwd になる。
    let name = "getcwd_does_not_need_the_parent_to_be_searchable";
    if !in_child_at(name, "parent", |dir| {
        std::fs::create_dir_all(dir.join("p/work/sub")).unwrap();
        dir.join("p/work")
    }) {
        return;
    }
    let cwd = std::env::current_dir().unwrap();
    let here = os::Cwd::startup();
    let state = paths::Logical {
        cwd: Some(bytes(&cwd)),
        ..Default::default()
    };
    set_mode(cwd.parent().unwrap(), 0);
    // Linux の getcwd は親の権限に依らない。Mac の getcwd は、返すパスの `stat` も、親を開く続きも失敗する
    // 見込み(Apple の公開ソース)。Rust は本物の getcwd を呼ぶので、どちらでも、同じ所で呼んだ値と同じになる。
    let real = std::env::current_dir().ok();
    let dot = paths::real_dir(&here, &state, b".");
    let sub = paths::real_dir(&here, &state, b"sub");
    let absolute = paths::real_dir(&here, &state, &bytes(&cwd));
    set_mode(cwd.parent().unwrap(), 0o755);
    if cfg!(not(target_os = "macos")) {
        assert_eq!(real.as_ref(), Some(&cwd));
    }
    assert_eq!(dot, real.as_deref().map(bytes));
    assert_eq!(sub, real.map(|path| bytes(&path.join("sub"))));
    assert_eq!(absolute, None);
    println!("CHILD-OK");
}

#[test]
fn getcwd_failure_after_cd_is_reported_like_bash() {
    // 論理の cwd のリンクと、相対の値のリンクを合わせて bash の上限を超え、字面では解けない。移った先は読めず、親も
    // 読めない。Linux の getcwd は値を返す。Mac の getcwd は失敗する見込みで、失敗すれば bash の文が出る(`real_dir`
    // が捨てるのは `cd` の文だけ)。期待は、同じフォルダへ移って呼んだ本物の getcwd の結果から作る。
    let name = "getcwd_failure_after_cd_is_reported_like_bash";
    if !in_child_at(name, "lost", |dir| {
        std::fs::create_dir_all(dir.join("w/p/closed")).unwrap();
        dir.join("w")
    }) {
        return;
    }
    let work = std::env::current_dir().unwrap();
    let root = work.parent().unwrap();
    let first = chain(root, "a", "w", paths::MAX_SYMLINKS - 1);
    let last = chain(&work, "b", "p", 3);
    let parent = work.join("p");
    set_mode(&parent.join("closed"), 0o333);
    set_mode(&parent, 0o311);
    std::env::set_current_dir(parent.join("closed")).unwrap();
    let there = std::env::current_dir().map_err(|error| error.raw_os_error().unwrap());
    std::env::set_current_dir(&work).unwrap();
    if cfg!(not(target_os = "macos")) {
        assert_eq!(there.as_ref(), Ok(&parent.join("closed")));
    }
    let (mut shell, out, _guard) = shell_with(None);
    let _context = ready(&mut shell);
    shell.world.place.logical.cwd = Some(bytes(&root.join(first)));
    let arg = format!("{last}/closed").into_bytes();
    let real = state::real_dir(&mut shell, &arg);
    let after_real = String::from_utf8(written(&out, 2)).unwrap();
    out.borrow_mut().clear();
    shell.world.args.prompt_file = [arg.as_slice(), b"/p.md"].concat();
    let done = record::absolute_prompt(&mut shell);
    let after_prompt = String::from_utf8(written(&out, 2)).unwrap();
    set_mode(&parent, 0o755);
    set_mode(&parent.join("closed"), 0o755);
    assert!(done.is_ok());
    match there {
        Err(errno) => {
            let reason = super::strerror(errno);
            let line = |who: &str| {
                format!(
                    "{who}: error retrieving current directory: getcwd: cannot access parent directories: {reason}\n"
                )
            };
            assert_eq!(real, None);
            assert_eq!(after_real, line("pwd"));
            assert_eq!(after_prompt, line("cd") + &line("pwd"));
            assert_eq!(shell.world.args.prompt_file, b"/p.md");
        }
        Ok(there) => {
            assert_eq!(real, Some(bytes(&there)));
            assert_eq!(after_real + &after_prompt, "");
            assert_eq!(shell.world.args.prompt_file, bytes(&there.join("p.md")));
        }
    }
    println!("CHILD-OK");
}

#[test]
fn relative_prompt_follows_links_over_the_bash_limit() {
    // 868 行: 置き場のリンクが bash の上限 +1 段なら、`pwd -P` は移った先の getcwd になる(起動時の cwd ではない)。
    let name = "relative_prompt_follows_links_over_the_bash_limit";
    if !in_child_at(name, "prompt-links", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    std::fs::create_dir(root.join("d")).unwrap();
    let last = chain(&root, "n", "d", paths::MAX_SYMLINKS + 1);
    let (mut shell, _out, _guard) = shell_with(None);
    let _context = ready(&mut shell);
    shell.world.args.prompt_file = format!("{last}/p.md").into_bytes();
    let done = record::absolute_prompt(&mut shell);
    // Mac は kernel の上限も同じなので、`cd` が失敗する。値は空になり、`/<名前>` で続く(867 行は止まらない)。
    let want = if cfg!(target_os = "macos") {
        b"/p.md".to_vec()
    } else {
        bytes(&root.join("d/p.md"))
    };
    assert!(done.is_ok());
    assert_eq!(shell.world.args.prompt_file, want);
    println!("CHILD-OK");
}

#[test]
fn candidates_skip_the_three_fixed_names() {
    // どれも作れない候補なので、試した候補の並びが文に出る(空・`/.local/state`・`/.cache` は試さない)。
    for (xdg, home, want) in [
        (
            Some(&b"/nonexistent-r4x2/x"[..]),
            Some(&b"/nonexistent-r4x2/h"[..]),
            " /nonexistent-r4x2/x/dev-workflow /nonexistent-r4x2/h/.local/state/dev-workflow /nonexistent-r4x2/h/.cache/dev-workflow",
        ),
        (
            None,
            Some(b"/nonexistent-r4x2"),
            " /nonexistent-r4x2/.local/state/dev-workflow /nonexistent-r4x2/.cache/dev-workflow",
        ),
        (Some(b""), Some(b""), " なし"),
        (Some(b"/.cache"), None, " なし"),
        (Some(b"/.local/state"), None, " なし"),
        (Some(b"-x"), None, " -x/dev-workflow"),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        let mut context = Context::new(&shell.world);
        context.places.xdg_state_home = xdg.map(<[u8]>::to_vec);
        context.places.home = home.map(<[u8]>::to_vec);
        shell.world.args.cwd = b"/".to_vec();
        shell.world.place.logical.cwd = Some(b"/".to_vec());
        let result = state::candidates(&mut shell, &mut context);
        assert_eq!(result.err(), Some(Exit::Code(20)));
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "ERROR [internal] 本実行の生出力を置く保護領域を外部の書き込み範囲外に解決できない(試した候補:{want}。/tmp・$TMPDIR・--cwd の配下は使えない。$XDG_STATE_HOME を書き込み範囲外へ設定する)\n"
            )
        );
    }
}

#[test]
fn boundary_text_is_fixed() {
    assert_eq!(
        BOUNDARY_TEXT,
        "ERROR [r4x-2-boundary] ヘルプ照合から後は R4X-3 で移す"
    );
}

/// `in_child` と同じ。作業フォルダは親だけが作り、子が終わったら消す(子は自分の cwd から知る)。`prepare` は、中の用意を
/// して、子の cwd を返す。
fn in_child_at(name: &str, label: &str, prepare: impl FnOnce(&std::path::Path) -> PathBuf) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        os::test_threads::pretend(Some(1));
        return true;
    }
    let dir = tempdir(label);
    let inside = in_child(name, Some(&prepare(&dir)));
    std::fs::remove_dir_all(dir).unwrap();
    inside
}

/// 子のテスト実行物に渡す印(値はテストの名前)。
const CHILD: &str = "R4X2_UNIT_CHILD";

/// プロセスの umask・cwd に触れるテストを、cwd を `dir` にした子のテスト実行物の中で流す。子の中なら真。
fn in_child(name: &str, dir: Option<&std::path::Path>) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        return true;
    }
    let mut command = std::process::Command::new(std::env::current_exe().unwrap());
    if let Some(dir) = dir {
        command.current_dir(dir);
    }
    let output = command
        .env(CHILD, name)
        .args([
            format!("implement_agent::tests::{name}").as_str(),
            "--exact",
            "--nocapture",
            "--test-threads=1",
        ])
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(
        output.status.success() && stdout.contains("CHILD-OK"),
        "{name}: {stdout}\n{}",
        String::from_utf8_lossy(&output.stderr)
    );
    false
}

fn mode(path: &std::path::Path) -> u32 {
    use std::os::unix::fs::MetadataExt;
    std::fs::symlink_metadata(path).unwrap().mode() & 0o7777
}

fn set_mode(path: &std::path::Path, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

fn bytes(path: &std::path::Path) -> Vec<u8> {
    path.as_os_str().as_encoded_bytes().to_vec()
}

#[test]
fn mkdir_parents_modes_follow_gnu() {
    // 途中の階層は u+wx が残り、最後の階層だけが umask のとおりになる(GNU の mkdir -p)。
    if !in_child("mkdir_parents_modes_follow_gnu", None) {
        return;
    }
    let dir = tempdir("mkdir");
    let mut shell = Shell::new(Box::new(Capture::default()));
    for (umask, middle, last) in [
        (0o022, 0o755, 0o755),
        (0o077, 0o700, 0o700),
        (0o333, 0o744, 0o444),
        (0o777, 0o300, 0o000),
        (0o000, 0o777, 0o777),
    ] {
        let base = dir.join(format!("{umask:o}"));
        os::replace_umask(umask);
        let made = state::mkdir_parents(&mut shell, &bytes(&base.join("b/./c//")));
        assert_eq!(os::replace_umask(0o022), umask, "umask が元に戻る");
        assert!(made);
        assert_eq!(mode(&base), middle, "{umask:o}");
        assert_eq!(mode(&base.join("b")), middle, "{umask:o}");
        set_mode(&base, 0o755);
        set_mode(&base.join("b"), 0o755);
        assert_eq!(mode(&base.join("b/c")), last, "{umask:o}");
        set_mode(&base.join("b/c"), 0o755);
        // 既にあるフォルダは成功し、mode を変えない。
        assert!(state::mkdir_parents(&mut shell, &bytes(&base.join("b/c"))));
    }
    std::fs::write(dir.join("f"), b"x").unwrap();
    assert!(!state::mkdir_parents(&mut shell, &bytes(&dir.join("f"))));
    assert!(!state::mkdir_parents(&mut shell, &bytes(&dir.join("f/x"))));
    std::fs::remove_dir_all(dir).unwrap();
    println!("CHILD-OK");
}

#[test]
fn link_placed_on_a_folder_just_made_is_not_followed() {
    // 旧版をこの隙間(作った直後から、そこへ下るまで)で止める手段が無いので、差し込み点で差し替える。
    let name = "link_placed_on_a_folder_just_made_is_not_followed";
    if !in_child_at(name, "mkdir-gap", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let outside = root.join("outside");
    std::fs::create_dir(&outside).unwrap();
    // 差し替える時点: 作った階層へ下る前(`new`)と、その 1 つ下を作った後(`new/a`)。
    for (umask, made, passes) in [
        (0o022, "new", false),
        (0o777, "new", false),
        (0o022, "new/a", true),
    ] {
        for path in [b"new/a/b".to_vec(), bytes(&root.join("new/a/b"))] {
            let mut shell = Shell::new(Box::new(Capture::default()));
            let mut done = false;
            let target = outside.clone();
            shell.hook = Some(Box::new(move |point| {
                if point == "mkdir-gap" && !done && std::path::Path::new(made).is_dir() {
                    done = true;
                    std::fs::rename("new", "moved").unwrap();
                    std::os::unix::fs::symlink(&target, "new").unwrap();
                }
                None
            }));
            os::replace_umask(umask);
            let ok = state::mkdir_parents(&mut shell, &path);
            os::replace_umask(0o022);
            assert_eq!(ok, passes, "{umask:o} {made}");
            assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
            set_mode(std::path::Path::new("moved"), 0o755);
            assert_eq!(std::path::Path::new("moved/a/b").is_dir(), passes);
            std::fs::remove_file("new").unwrap();
            std::fs::remove_dir_all("moved").unwrap();
        }
    }
    // もとから在る階層のリンクは、旧版と同じく辿る。
    std::os::unix::fs::symlink("outside", "link").unwrap();
    let mut shell = Shell::new(Box::new(Capture::default()));
    assert!(state::mkdir_parents(&mut shell, b"link/x/y"));
    assert!(outside.join("x/y").is_dir());
    println!("CHILD-OK");
}

/// `closed` を、字は同じで別のフォルダ(中身は `st/keep` と `f`)に差し替える。元のフォルダの新しい場所を返す。
fn swap(place: &std::path::Path, mode: u32) -> PathBuf {
    let moved = (0..)
        .map(|n| place.with_extension(format!("old{n}")))
        .find(|moved| !moved.exists())
        .unwrap();
    std::fs::rename(place, &moved).unwrap();
    std::fs::create_dir_all(place.join("st/keep")).unwrap();
    std::fs::write(place.join("f"), b"x").unwrap();
    set_mode(place, mode);
    moved
}

#[test]
fn unreadable_folder_swapped_while_making_folders_stops() {
    // `--log-file` の置き場(基点の外)の途中に、読めないフォルダがある。その中へ下る前に、上の階層を差し替える。
    let name = "unreadable_folder_swapped_while_making_folders_stops";
    if !in_child_at(name, "swap-mkdir", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    std::fs::create_dir_all("work").unwrap();
    std::fs::create_dir_all("out/closed").unwrap();
    std::env::set_current_dir("work").unwrap();
    let closed = root.join("out/closed");
    set_mode(&closed, 0o333);
    let (mut shell, out, _guard) = shell_with(None);
    let mut context = ready(&mut shell);
    context.log_dir = bytes(&closed.join("a/b"));
    context.log_name = b"x.md".to_vec();
    context.log_norm = [context.log_dir.as_slice(), b"/x.md"].concat();
    shell.world.args.log_file.clone_from(&context.log_norm);
    let place = closed.clone();
    let mut done = false;
    shell.hook = Some(Box::new(move |point| {
        if point == "mkdir-gap" && !done && place.join("a").exists() {
            done = true;
            swap(&place, 0o755);
        }
        None
    }));
    assert_eq!(
        log_place::open(&mut shell, &context).err(),
        Some(Exit::Code(2))
    );
    // 差し替え先には何も作らない。
    assert_eq!(std::fs::read_dir(&closed).unwrap().count(), 2);
    let label = format!("--log-file の置き場 '{}/a/b'", closed.display());
    let norm = String::from_utf8(context.log_norm.clone()).unwrap();
    let want = if cfg!(target_os = "macos") {
        format!(
            "ERROR [usage] {label} を固定できない。置き場の経路が symlink か差し替えられた: {}(検査の後に差し替えられたか、同じフォルダと確かめられない)\n",
            closed.display()
        )
    } else {
        // Linux は fd で持つので、元のフォルダに作り終え、旧版と同じくログの字の先が無くて止まる。
        format!("ERROR [usage] {label} に書き込めない: {norm}(ログを作れない。別の置き場を渡す)\n")
    };
    assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
    for entry in std::fs::read_dir(root.join("out")).unwrap() {
        set_mode(&entry.unwrap().path(), 0o755);
    }
    println!("CHILD-OK");
}

#[test]
fn folder_swapped_after_going_back_stops() {
    // 861 行の `cd "$ORIG_PWD"` の先が、起動時とは別のフォルダ(パスの字は同じなので、862 行の照合は通る)。その後で
    // もう一度差し替える。Mac で読めないフォルダなら止まる。読めるフォルダと Linux は、旧版と同じく元の物を使う。
    let name = "folder_swapped_after_going_back_stops";
    if !in_child_at(name, "swap-back", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    for (index, (mode, action)) in [0o333, 0o755]
        .into_iter()
        .flat_map(|mode| ["cd", "read", "child", "cleanup"].map(|action| (mode, action)))
        .enumerate()
    {
        let label = format!("{mode:o} {action}");
        let work = root.join(format!("work{index}"));
        std::fs::create_dir(&work).unwrap();
        std::env::set_current_dir(&work).unwrap();
        let (mut shell, out, _guard) = shell_with(None);
        let context = ready(&mut shell);
        let place = work.clone();
        let mut done = false;
        shell.hook = Some(Box::new(move |point| {
            if point == "open-gap" && !done {
                done = true;
                swap(&place, mode);
            }
            None
        }));
        log_place::open(&mut shell, &context).unwrap();
        assert!(shell.world.place.here.moved(), "{label}");
        let used = swap(&work, 0o755);
        let stops = cfg!(target_os = "macos") && mode == 0o333;
        assert_eq!(shell.world.place.here.held_by_text(), stops, "{label}");
        shell.state_dir = b"st".to_vec();
        let ended = match action {
            // `cd .` は字面の `PWD` の絶対パスへ移るので、旧版と同じく差し替え先に入る(止まらない)。
            "cd" => {
                let done = record::absolute_prompt(&mut shell);
                assert_eq!(
                    shell.world.args.prompt_file,
                    bytes(&work.join("p.md")),
                    "{label}"
                );
                done.err()
            }
            "read" => {
                shell.world.args.prompt_file = b"f".to_vec();
                record::check_length(&mut shell).err()
            }
            "child" => {
                let argv = [b"mkdir".to_vec(), b"made".to_vec()];
                let done = state::launch_captured(&mut shell, 1, &argv, None);
                assert_eq!(used.join("made").exists(), !stops, "{label}");
                done.err()
            }
            _ => Some(shell.exit(2)),
        };
        assert!(!work.join("made").exists(), "{label}");
        // 後片付けは、差し替え先の物を消さない。
        assert!(work.join("st/keep").exists(), "{label}");
        if action == "cleanup" {
            assert_eq!(used.join("st").exists(), stops, "{label}");
        }
        if stops && action != "cd" {
            assert_eq!(ended, Some(Exit::Code(20)), "{label}");
            assert_eq!(
                String::from_utf8(written(&out, 2)).unwrap(),
                format!(
                    "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: {}(検査の後に差し替えられたか、同じフォルダと確かめられない)\n",
                    work.display()
                ),
                "{label}"
            );
        } else {
            assert!(written(&out, 2).is_empty(), "{label}");
        }
    }
    std::env::set_current_dir(&root).unwrap();
    for entry in std::fs::read_dir(&root).unwrap() {
        set_mode(&entry.unwrap().path(), 0o755);
    }
    println!("CHILD-OK");
}

#[test]
fn replaced_folder_is_not_taken_for_a_missing_one() {
    // 移る先の差し替えに気付いたら、`real_dir` の「無い」や `cd` の失敗のまま先へ進まない(どの OS でも同じ形)。
    let name = "replaced_folder_is_not_taken_for_a_missing_one";
    if !in_child_at(name, "replaced", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let tail = "(検査の後に差し替えられたか、同じフォルダと確かめられない)\n";
    let internal = "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: ";
    for (action, code, want) in [
        ("candidates", 20, format!("{internal}/tmp{tail}")),
        ("prompt", 20, format!("{internal}{}{tail}", root.display())),
        (
            "log",
            2,
            format!(
                "ERROR [usage] --log-file の置き場 '{}/logs' を固定できない。置き場の経路が symlink か差し替えられた: /{tail}",
                root.display()
            ),
        ),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Replaced);
        let ended = match action {
            "candidates" => {
                context.places.xdg_state_home = Some(bytes(&root.join("state")));
                state::candidates(&mut shell, &mut context).err()
            }
            "prompt" => record::absolute_prompt(&mut shell).err(),
            _ => {
                context.log_dir = bytes(&root.join("logs"));
                context.log_name = b"x.md".to_vec();
                context.log_norm = bytes(&root.join("logs/x.md"));
                shell.world.args.log_file.clone_from(&context.log_norm);
                log_place::open(&mut shell, &context).err()
            }
        };
        assert_eq!(ended, Some(Exit::Code(code)), "{action}");
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
        assert_eq!(std::fs::read_dir(".").unwrap().count(), 0, "何も作らない");
    }
    println!("CHILD-OK");
}

/// `root/s` を、実体のパスが PATH_MAX を超えるフォルダへのリンクにする(字面では解けないので、`pwd -P` は移った先の
/// getcwd になる)。今のフォルダは変わらない。
fn link_to_a_long_place(root: &std::path::Path) -> PathBuf {
    let before = std::env::current_dir().unwrap();
    let name = "x".repeat(os::PATH_MAX / 20);
    let mut half = root.to_path_buf();
    std::env::set_current_dir(root).unwrap();
    for level in 0..24 {
        std::fs::create_dir(&name).unwrap();
        std::env::set_current_dir(&name).unwrap();
        if level < 14 {
            half.push(&name);
        }
    }
    std::env::set_current_dir(before).unwrap();
    std::os::unix::fs::symlink(&half, root.join("half")).unwrap();
    std::os::unix::fs::symlink([name.as_str(); 10].join("/"), half.join("rest")).unwrap();
    std::os::unix::fs::symlink("half/rest", root.join("s")).unwrap();
    root.join("s")
}

/// 差し替えか、同じフォルダと確かめられないときの文(`label` があれば、ログの置き場を扱っている間)。
fn replaced_text(label: Option<&str>, place: &std::path::Path) -> String {
    let head = match label {
        Some(label) => format!(
            "ERROR [usage] {label} を固定できない。置き場の経路が symlink か差し替えられた: "
        ),
        None => {
            "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: ".to_owned()
        }
    };
    format!(
        "{head}{}(検査の後に差し替えられたか、同じフォルダと確かめられない)\n",
        place.display()
    )
}

#[test]
fn getcwd_child_that_cannot_be_made_stops_without_writing() {
    // Mac の getcwd の子を作れないとき(2026-12-26 の決定の a)。どの OS でも、故障を起こして同じ形で止まる。
    let name = "getcwd_child_that_cannot_be_made_stops_without_writing";
    if !in_child_at(name, "no-child", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let place = link_to_a_long_place(&root);
    std::fs::create_dir("work").unwrap();
    std::env::set_current_dir("work").unwrap();
    let names = |place: &std::path::Path| {
        let mut names: Vec<_> = std::fs::read_dir(place)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        names
    };
    let before = names(&root);
    let label = format!("--log-file の置き場 '{}/logs'", place.display());
    let made = place.join("dev-workflow");
    for (action, code, want) in [
        ("cwd", 20, replaced_text(None, &place)),
        ("log", 2, replaced_text(Some(&label), &place)),
        ("prompt", 20, replaced_text(None, &place)),
        ("candidate", 20, replaced_text(None, &made)),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Fork);
        let ended = match action {
            "cwd" => {
                shell.world.args.cwd = bytes(&place);
                context.places.xdg_state_home = Some(bytes(&root.join("state")));
                state::candidates(&mut shell, &mut context).err()
            }
            "candidate" => {
                context.places.xdg_state_home = Some(bytes(&place));
                state::candidates(&mut shell, &mut context).err()
            }
            "log" => {
                context.log_dir = bytes(&place.join("logs"));
                context.log_name = b"x.md".to_vec();
                context.log_norm = bytes(&place.join("logs/x.md"));
                shell.world.args.log_file.clone_from(&context.log_norm);
                log_place::open(&mut shell, &context).err()
            }
            _ => {
                shell.world.args.prompt_file = b"../s/p.md".to_vec();
                record::absolute_prompt(&mut shell).err()
            }
        };
        assert_eq!(ended, Some(Exit::Code(code)), "{action}");
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            want,
            "{action}"
        );
        // 候補のフォルダは、旧版でも 715 行で先に作る。その中には何も作らない。
        assert_eq!(names(&place).len(), usize::from(action == "candidate"));
        assert_eq!(
            (names(&root), names(".".as_ref())),
            (before.clone(), vec![])
        );
    }
    assert_eq!(names(&made).len(), 0);
    println!("CHILD-OK");
}

#[test]
fn cwd_over_the_path_limit_is_resolved() {
    // 字では解けない長さでも、旧版(bash)と同じく getcwd で値を得て続く。
    let name = "cwd_over_the_path_limit_is_resolved";
    if !in_child_at(name, "long-cwd", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let place = link_to_a_long_place(&root);
    let (mut shell, out, _guard) = shell_with(None);
    let mut context = ready(&mut shell);
    shell.world.args.cwd = bytes(&place);
    context.places.xdg_state_home = Some(bytes(&root.join("state")));
    // 候補が使えるかは、作業フォルダが `/tmp` の下かで変わるので見ない。
    let _ = state::candidates(&mut shell, &mut context);
    let text = String::from_utf8(written(&out, 2)).unwrap();
    assert!(!text.contains("getcwd"), "{text}");
    // 候補の文にも `--cwd` の字が出るので、708 行の失敗の文だけを見る。値は下で全部を比べる。
    assert!(!text.contains("--cwd の実体パスを解決できない"), "{text}");
    let step = [b"/".as_slice(), &vec![b'x'; os::PATH_MAX / 20]].concat();
    assert_eq!(context.excl_cwd, [bytes(&root), step.repeat(24)].concat());
    println!("CHILD-OK");
}

#[test]
fn folder_closed_after_moving_stops_on_mac() {
    // 読めるフォルダを fd で持った後に、検索の権限を外された(2026-12-26 の決定の b)。Mac だけが止まる。
    let name = "folder_closed_after_moving_stops_on_mac";
    if !in_child_at(name, "closed-later", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let place = root.join("place");
    std::fs::create_dir(&place).unwrap();
    let mac = cfg!(target_os = "macos");
    let label = "--log-file の置き場 'x'";
    for (action, label) in [
        ("getcwd", None),
        ("getcwd", Some(label)),
        ("child", None),
        ("child", Some(label)),
    ] {
        if action == "child" && !mac {
            continue;
        }
        let (mut shell, out, _guard) = shell_with(None);
        let _context = ready(&mut shell);
        shell.place_label = label.map(|label| label.as_bytes().to_vec());
        let ended = if action == "getcwd" {
            let moved = shell.world.place.here.descend(&bytes(&place), true);
            set_mode(&place, 0o600);
            let value = moved.unwrap().path();
            assert_eq!(value.ok(), (!mac).then(|| bytes(&place)));
            shell.placed().err()
        } else {
            shell.world.place.here.return_to(&bytes(&place)).unwrap();
            set_mode(&place, 0o600);
            let argv = [b"mkdir".to_vec(), b"made".to_vec()];
            state::launch_captured(&mut shell, 1, &argv, None).err()
        };
        set_mode(&place, 0o755);
        let code = if label.is_some() { 2 } else { 20 };
        assert_eq!(ended, mac.then_some(Exit::Code(code)), "{action}");
        let want = if mac {
            replaced_text(label, &place)
        } else {
            String::new()
        };
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
        assert_eq!(std::fs::read_dir(&place).unwrap().count(), 0);
        assert_eq!(std::fs::read_dir(&root).unwrap().count(), 1);
    }
    println!("CHILD-OK");
}

#[test]
fn signal_keeps_its_code_and_text_when_the_folder_was_swapped() {
    // 信号で終わる途中の後片付けで、差し替えに気付く。終了値も文も信号のまま、差し替え先の保護領域は消さない。
    let name = "signal_keeps_its_code_and_text_when_the_folder_was_swapped";
    if !in_child_at(name, "signal-swap", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let place = root.join("place");
    for (signal, want) in [
        (os::SIGTERM, Exit::Code(143)),
        (os::SIGHUP, Exit::Code(129)),
        (os::SIGINT, Exit::Code(130)),
        (os::SIGPIPE, Exit::Signal(os::SIGPIPE)),
    ] {
        // 後片付けで初めて気付くときと、始まる前に気付いていたとき。
        for known in [false, true] {
            let _ = std::fs::remove_dir_all(&place);
            std::fs::create_dir(&place).unwrap();
            set_mode(&place, 0o333);
            let (mut shell, out, _guard) = shell_with(None);
            let _context = ready(&mut shell);
            shell.world.place.here.return_to(&bytes(&place)).unwrap();
            let moved = swap(&place, 0o755);
            shell.state_dir = b"st".to_vec();
            if known {
                shell.world.place.here.set_fault(os::CwdFault::Replaced);
                assert!(shell.world.place.here.descend(b"st", true).is_err());
                assert!(shell.world.place.here.trouble().is_some());
            }
            let ended = if signal == os::SIGPIPE {
                shell.die_by(signal)
            } else {
                shell.on_signal(signal)
            };
            assert_eq!(ended, want, "{signal} {known}");
            let text = String::from_utf8(written(&out, 2)).unwrap();
            let lines = usize::from(signal != os::SIGPIPE);
            assert_eq!(text.lines().count(), lines, "{text}");
            assert!(text.is_empty() || text.starts_with("ERROR [aborted] "));
            assert!(place.join("st/keep").exists());
            set_mode(&moved, 0o755);
            std::fs::remove_dir_all(moved).unwrap();
        }
    }
    if cfg!(target_os = "macos") {
        // fd で持つフォルダの検索の権限を外され、起動する `rm`(文字コードが UTF-8 でも ASCII でもない)の子が入れない。
        // `rm` は動いていないので、その終了値で終わり方を替えない。
        set_mode(&place, 0o755);
        let (mut shell, out, _guard) = shell_with(None);
        let _context = ready(&mut shell);
        shell.world.startup.raw = vec![b"LC_ALL=ja_JP.eucJP".to_vec()];
        if let Ok(locpath) = std::env::var("LOCPATH") {
            let entry = format!("LOCPATH={locpath}").into_bytes();
            shell.world.startup.raw.push(entry);
        }
        shell.world.place.here.return_to(&bytes(&place)).unwrap();
        shell.state_dir = b"st".to_vec();
        set_mode(&place, 0o600);
        let ended = shell.on_signal(os::SIGTERM);
        set_mode(&place, 0o755);
        assert!(shell.world.place.here.trouble().is_some());
        assert_eq!(ended, Exit::Code(143));
        let text = String::from_utf8(written(&out, 2)).unwrap();
        assert_eq!(text.lines().count(), 1, "{text}");
        assert!(place.join("st/keep").exists());
    }
    println!("CHILD-OK");
}

/// 後始末の `rm` の知らせの行は、INT で止まった後(`silent`)と、`rm` を待つ間に罠のある INT が届いたときだけ出ない。
/// 罠を外した後の INT と、TERM では出る(どれも基準の容器で測った)。
#[test]
fn the_rm_notice_is_dropped_only_after_a_trapped_int() {
    for (silent, trapped, signal, shown) in [
        (false, false, None, true),
        (false, true, None, true),
        (false, false, Some(os::SIGINT), true),
        (false, true, Some(os::SIGINT), false),
        (false, true, Some(os::SIGTERM), true),
        (true, false, None, false),
        (true, true, None, false),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        if trapped {
            shell.set_signal_traps();
        }
        shell.silent = silent;
        if let Some(signal) = signal {
            os::simulate_signal(signal);
        }
        shell.tool_died(os::SIGXFSZ);
        os::clear_all_pending();
        let text = String::from_utf8(written(&out, 2)).unwrap();
        let what = format!("{silent} {trapped} {signal:?}: {text}");
        assert_eq!(text.lines().count(), usize::from(shown), "{what}");
        assert!(!shown || text.contains(": line 150: "), "{what}");
    }
}

/// 子の終わりと同時に届いた信号: 罠の無い信号なら、終了値を返さずにその信号で終わる。罠のある信号と前面の INT では、
/// 終了値を返す。
#[test]
fn a_signal_that_came_with_the_end_of_a_child_wins() {
    for (trapped, signal, dies) in [
        (false, os::SIGTERM, true),
        (false, os::SIGHUP, true),
        (false, os::SIGINT, false),
        (true, os::SIGTERM, false),
        (true, os::SIGHUP, false),
        (true, os::SIGINT, false),
    ] {
        let (mut shell, _, _guard) = shell_with(None);
        shell.world = World::new(vec![b"PATH=/usr/bin:/bin".to_vec()]);
        if trapped {
            shell.set_signal_traps();
        }
        let argv: Vec<Vec<u8>> = [b"sh".as_slice(), b"-c", b"kill -KILL $$"]
            .into_iter()
            .map(<[u8]>::to_vec)
            .collect();
        let started = launch::start(
            &mut shell,
            &launch::Command {
                name: b"sh",
                argv: &argv,
                line: 150,
                temporary: &[],
                stdout: os::ChildOut::Inherit,
                stderr: os::ChildErr::Inherit,
                stdin: None,
            },
        );
        // 待つ前に届いているので、待ちが EINTR で戻ることは無い。
        os::simulate_signal(signal);
        let ended = launch::wait(&mut shell, started, launch::Kind::Foreground);
        os::clear_all_pending();
        match ended {
            Ok(status) => {
                assert!(!dies, "{trapped} {signal}");
                assert_eq!(status.code(), Some(137));
            }
            Err(exit) => {
                assert!(dies, "{trapped} {signal}");
                assert_eq!(exit, Exit::Signal(signal));
            }
        }
    }
}

#[test]
fn thread_count_hook_is_used_only_by_tests() {
    // スレッドの数を差し替える口を、製品のソースが使わないこと。
    fn look(dir: &std::path::Path, found: &mut Vec<String>) {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                look(&path, found);
            } else if path.extension().is_some_and(|ext| ext == "rs")
                && std::fs::read_to_string(&path)
                    .unwrap()
                    .contains("test_threads")
            {
                found.push(path.display().to_string());
            }
        }
    }
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut found = Vec::new();
    for dir in ["src", "examples", "../core/src", "../platform/src"] {
        look(&root.join(dir), &mut found);
    }
    found.sort();
    // 口の定義と、`#[cfg(test)]` のときだけ組み込むテストのファイル。足すときは名前を 1 つずつ書く。
    let mut allowed = [
        "../platform/src/implement_agent.rs",
        "src/commands/implement_agent/tests.rs",
        "src/commands/review_agent/tests.rs",
    ]
    .map(|name| root.join(name).display().to_string());
    allowed.sort();
    assert_eq!(found, allowed);
}

#[test]
fn state_below_a_regular_file_counts_as_missing_only_for_gnu_rm() {
    // GNU rm の `-f` は ENOTDIR も黙って成功にし、Mac の BSD の rm は失敗にする。
    let dir = tempdir("rm-notdir");
    std::fs::write(dir.join("f"), b"x").unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    let mut locale = shell.tool_locale(150, b"rm");
    let status = remove::remove(&mut shell, &mut locale, &bytes(&dir.join("f/implement-x")));
    let expected = i32::from(cfg!(target_os = "macos"));
    assert_eq!(status, expected);
    assert_eq!(written(&out, 2).is_empty(), expected == 0);
    assert_eq!(
        remove::remove(&mut shell, &mut locale, &bytes(&dir.join("none"))),
        0
    );
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn entering_a_folder_needs_only_search_permission() {
    let dir = tempdir("enter");
    let mut here = os::Cwd::startup();
    for (mode, enters) in [(0o333, true), (0o111, true), (0o444, false), (0o000, false)] {
        let place = dir.join(format!("{mode:o}"));
        std::fs::create_dir(&place).unwrap();
        set_mode(&place, mode);
        assert_eq!(here.enter(&bytes(&place)).is_ok(), enters, "{mode:o}");
        if enters {
            assert!(here.moved());
        }
        here.release().unwrap();
        assert!(!here.moved());
        set_mode(&place, 0o755);
    }
    drop(here);
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn pinning_does_not_move_the_process_cwd() {
    // 固定している間も、別のスレッドから見たプロセスの cwd は変わらない。外した後の子の cwd も、元のまま。
    let dir = tempdir("process-cwd");
    let before = std::env::current_dir().unwrap();
    let mut here = os::Cwd::startup();
    here.enter(&bytes(&dir)).unwrap();
    assert_eq!(here.path().unwrap(), bytes(&dir));
    here.mkdir(b"made", 0o700).unwrap();
    assert!(dir.join("made").is_dir());
    let seen = std::thread::spawn(|| std::env::current_dir().unwrap())
        .join()
        .unwrap();
    assert_eq!(seen, before);
    here.release().unwrap();
    assert_eq!(std::env::current_dir().unwrap(), before);
    let child = os::spawn(&os::Spawn {
        path: b"/bin/pwd",
        argv: &[b"pwd".to_vec(), b"-P".to_vec()],
        env: &[],
        stdout: os::ChildOut::Pipe,
        stderr: os::ChildErr::Inherit,
        stdin: None,
        directory: Some(&here),
    })
    .unwrap();
    let mut text = Vec::new();
    std::io::Read::read_to_end(&mut std::fs::File::from(child.stdout.unwrap()), &mut text).unwrap();
    assert_eq!(
        os::wait_once(child.pid).unwrap(),
        os::ChildStatus::Exited(0)
    );
    let mut want = bytes(&before.canonicalize().unwrap());
    want.push(b'\n');
    assert_eq!(text, want);
    std::fs::remove_dir_all(dir).unwrap();
}

/// ログの置き場を開くところまでの準備(起動時の cwd は、今のフォルダ)。
fn ready(shell: &mut Shell) -> Context {
    shell.set_signal_traps();
    let cwd = bytes(&std::env::current_dir().unwrap());
    shell.world.args.runner = b"codex".to_vec();
    shell.world.args.cwd.clone_from(&cwd);
    shell.world.args.prompt_file = b"p.md".to_vec();
    shell.world.place.pwd = Some(cwd.clone());
    shell.world.place.logical.cwd = Some(cwd.clone());
    let mut context = Context::new(&shell.world);
    context.phys_pwd.clone_from(&cwd);
    context.excl_cwd = cwd;
    context.table = state::lookup(b"codex");
    context
}

#[test]
fn missing_pin_function_stops_before_writing() {
    let name = "missing_pin_function_stops_before_writing";
    if !in_child_at(name, "missing", |dir| dir.to_path_buf()) {
        return;
    }
    for (log_file, label) in [
        (false, "既定のログ置き場 '.claude/reviews'".to_owned()),
        (
            true,
            format!(
                "--log-file の置き場 '{}/logs'",
                std::env::current_dir().unwrap().display()
            ),
        ),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Missing);
        if log_file {
            shell.world.args.log_file = b"logs/x.md".to_vec();
            context.log_dir = [context.phys_pwd.as_slice(), b"/logs"].concat();
            context.log_name = b"x.md".to_vec();
            context.log_norm = [context.log_dir.as_slice(), b"/x.md"].concat();
        }
        assert_eq!(
            log_place::open(&mut shell, &context).err(),
            Some(Exit::Code(2))
        );
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "ERROR [usage] {label} を固定できない。この macOS にフォルダを固定する関数が無い\n"
            )
        );
        assert_eq!(std::fs::read_dir(".").unwrap().count(), 0, "何も作らない");
    }
    println!("CHILD-OK");
}

#[test]
fn stuck_cwd_stops_with_20_and_leaves_relative_state() {
    let name = "stuck_cwd_stops_with_20_and_leaves_relative_state";
    if !in_child_at(name, "stuck", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    // 成功して戻るとき(861 行)と、固定したまま終わるとき(EXIT の罠)。
    // 1 回だけ外せないとき、`cd` の移り直しで 2 回目に外せても、先へ進まない。
    for (label, early, fault) in [
        ("戻るとき", false, os::CwdFault::Stuck),
        ("固定したまま", true, os::CwdFault::Stuck),
        ("戻るとき(1 回だけ)", false, os::CwdFault::StuckOnce),
        ("固定したまま(1 回だけ)", true, os::CwdFault::StuckOnce),
    ] {
        for absolute in [true, false] {
            let _ = std::fs::remove_dir_all(".claude");
            std::fs::create_dir_all("st/keep").unwrap();
            if early {
                std::fs::create_dir(".claude").unwrap();
                std::fs::write(".claude/reviews", b"x").unwrap();
            }
            let (mut shell, out, _guard) = shell_with(None);
            let context = ready(&mut shell);
            shell.state_dir = if absolute {
                bytes(&root.join("st"))
            } else {
                b"st".to_vec()
            };
            shell.world.place.here.set_fault(fault);
            assert_eq!(
                log_place::open(&mut shell, &context).err(),
                Some(Exit::Code(20)),
                "{label}"
            );
            let text = String::from_utf8(written(&out, 2)).unwrap();
            assert!(
                text.ends_with(
                    "ERROR [internal] 起動時のフォルダへ戻せない(スレッドの cwd を外せない)\n"
                ),
                "{label}: {text}"
            );
            assert!(shell.world.place.here.is_stuck());
            // 固定したまま終わるときの `rm -rf` は、固定したフォルダから相対の名前を探す(起動時の cwd の物は残る)。
            assert_eq!(root.join("st").exists(), !absolute, "{label}");
            // 以後は、子を起動せず、相対のパスに触れない。
            assert!(shell.world.place.here.mkdir(b"after", 0o700).is_err());
            assert!(!root.join("after").exists());
            assert!(
                os::spawn(&os::Spawn {
                    path: b"/bin/pwd",
                    argv: &[b"pwd".to_vec()],
                    env: &[],
                    stdout: os::ChildOut::Inherit,
                    stderr: os::ChildErr::Inherit,
                    stdin: None,
                    directory: Some(&shell.world.place.here),
                })
                .is_err()
            );
            let _ = std::fs::remove_dir_all(root.join("st"));
        }
    }
    println!("CHILD-OK");
}

#[test]
fn cleanup_runs_inside_the_pinned_folder_and_then_releases() {
    let name = "cleanup_runs_inside_the_pinned_folder_and_then_releases";
    if !in_child_at(name, "pinned", |dir| dir.to_path_buf()) {
        return;
    }
    let (mut shell, _, _guard) = shell_with(None);
    shell.set_signal_traps();
    for place in ["pin/st/x", "st/x"] {
        std::fs::create_dir_all(place).unwrap();
    }
    shell.state_dir = b"st".to_vec();
    shell.world.place.here.enter(b"pin").unwrap();
    shell.pinned = true;
    assert_eq!(shell.exit(2), Exit::Code(2));
    // 終わる時点のフォルダ(固定したフォルダ)の中の `st` だけが消え、その後で外れる。
    assert!(!std::path::Path::new("pin/st").exists());
    assert!(std::path::Path::new("st/x").exists());
    assert!(!shell.world.place.here.moved());
    println!("CHILD-OK");
}

#[test]
fn link_placed_between_stat_and_open_is_not_followed() {
    // 旧版をこの隙間で止める手段が無いので、差し込み点で差し替える。
    let name = "link_placed_between_stat_and_open_is_not_followed";
    if !in_child_at(name, "gap", |dir| dir.to_path_buf()) {
        return;
    }
    std::fs::write("outside", b"keep\n").unwrap();
    std::fs::create_dir_all(".claude/reviews").unwrap();
    // Mac は固定の間、このスレッドの cwd が移るので、起動時の cwd からの絶対パスで触れる。
    let root = std::env::current_dir().unwrap();
    let outside = root.join("outside");
    let log = root.join(".claude/reviews/implementer-codex-iter1.md");
    let (mut shell, _, _guard) = shell_with(None);
    let context = ready(&mut shell);
    let mut placed = false;
    let (target, link) = (outside.clone(), log.clone());
    shell.hook = Some(Box::new(move |point| {
        if point == "open-gap" && !placed {
            placed = true;
            std::os::unix::fs::symlink(&target, &link).unwrap();
        }
        None
    }));
    log_place::open(&mut shell, &context).unwrap();
    assert_eq!(std::fs::read(&outside).unwrap(), b"keep\n");
    assert!(log.is_symlink());
    // 次の番号へ進む。
    assert!(shell.log.file.ends_with(b"implementer-codex-iter2.md"));
    // `--log-file` の経路: 何も無い所へ置かれたリンクも辿らず、次の番号は探さずに止まる。
    std::fs::remove_file(&log).unwrap();
    drop(shell);
    drop(_guard);
    let (mut shell, _, _guard) = shell_with(None);
    let mut context = ready(&mut shell);
    context.log_dir = [context.phys_pwd.as_slice(), b"/.claude/reviews"].concat();
    context.log_name = b"implementer-codex-iter1.md".to_vec();
    context.log_norm = [context.log_dir.as_slice(), b"/implementer-codex-iter1.md"].concat();
    shell.world.args.log_file.clone_from(&context.log_norm);
    let (target, link) = (outside.clone(), log.clone());
    shell.hook = Some(Box::new(move |point| {
        if point == "open-gap" {
            std::os::unix::fs::symlink(&target, &link).unwrap();
        }
        None
    }));
    assert_eq!(
        log_place::open(&mut shell, &context).err(),
        Some(Exit::Code(2))
    );
    assert_eq!(std::fs::read(&outside).unwrap(), b"keep\n");
    drop(shell);
    drop(_guard);
    // 逆向き: 調べた時は通常ファイルでない物(`O_EXCL` なしで開く)が、開くまでに通常ファイルか別の物へ替わった。
    // 開いた物を調べた物と照らして閉じる。`O_TRUNC` を付けないので、開いた先の中身も変わらない。
    for replacement in [outside.as_path(), std::path::Path::new("/dev/zero")] {
        for named in [false, true] {
            let label = format!("{} {named}", replacement.display());
            std::fs::remove_dir_all(root.join(".claude/reviews")).unwrap();
            std::fs::create_dir(root.join(".claude/reviews")).unwrap();
            let (mut shell, out, _guard) = shell_with(None);
            let mut context = ready(&mut shell);
            if named {
                context.log_dir = bytes(&root.join(".claude/reviews"));
                context.log_name = b"implementer-codex-iter1.md".to_vec();
                context.log_norm = bytes(&log);
                shell.world.args.log_file.clone_from(&context.log_norm);
            }
            let (target, link) = (replacement.to_path_buf(), log.clone());
            let mut step = 0;
            shell.hook = Some(Box::new(move |point| {
                if point == Point::OpenBefore.name() && step == 0 {
                    step = 1;
                    std::os::unix::fs::symlink("/dev/null", &link).unwrap();
                } else if point == "open-gap" && step == 1 {
                    step = 2;
                    std::fs::remove_file(&link).unwrap();
                    std::os::unix::fs::symlink(&target, &link).unwrap();
                }
                None
            }));
            let result = log_place::open(&mut shell, &context);
            let text = String::from_utf8(written(&out, 2)).unwrap();
            if named {
                assert_eq!(result.err(), Some(Exit::Code(2)), "{label}");
                assert!(
                    text.contains("検査と作成の間に同じ名前が置かれた"),
                    "{label}: {text}"
                );
            } else {
                assert!(result.is_ok(), "{label}: {text}");
                assert!(
                    shell.log.file.ends_with(b"implementer-codex-iter2.md"),
                    "{label}"
                );
            }
            assert_eq!(std::fs::read(&outside).unwrap(), b"keep\n", "{label}");
            // 差し替えまで進み、置かれたリンクはそのまま残る。
            assert_eq!(std::fs::read_link(&log).unwrap(), replacement, "{label}");
        }
    }
    println!("CHILD-OK");
}

#[test]
fn boundary_always_ends_with_99_unless_a_signal_arrives() {
    let name = "boundary_always_ends_with_99_unless_a_signal_arrives";
    if !in_child_at(name, "boundary", |dir| dir.to_path_buf()) {
        return;
    }
    // 保護領域を消せなくても、終了値は 99 のまま(旧版に無い `on_err` の行も出さない)。
    std::fs::create_dir_all("st/k").unwrap();
    std::fs::write("st/k/f", b"x").unwrap();
    set_mode(std::path::Path::new("st/k"), 0o555);
    let (mut shell, out, _guard) = shell_with(None);
    shell.set_signal_traps();
    shell.state_dir = b"st".to_vec();
    shell.world.args = args::Args::default();
    assert_eq!(boundary(&mut shell), Exit::Code(99));
    let text = String::from_utf8(written(&out, 2)).unwrap();
    assert!(
        text.starts_with(&format!("{BOUNDARY_TEXT}\nrm: ")),
        "{text}"
    );
    assert_eq!(text.lines().count(), 2, "{text}");
    set_mode(std::path::Path::new("st/k"), 0o755);
    drop(_guard);
    // 境界で信号を受けたら、中止の処理(境界の行は出ない)。
    for (signal, code) in [(os::SIGTERM, 143), (os::SIGHUP, 129), (os::SIGINT, 130)] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        shell.hook = Some(Box::new(move |point| {
            (point == Point::Boundary.name()).then_some(signal)
        }));
        assert_eq!(boundary(&mut shell), Exit::Code(code));
        let text = String::from_utf8(written(&out, 2)).unwrap();
        assert!(text.starts_with("ERROR [aborted] "), "{text}");
        assert!(!text.contains("r4x-2-boundary"), "{text}");
        os::clear_all_pending();
    }
    println!("CHILD-OK");
}

#[test]
fn rm_reports_what_it_cannot_remove() {
    let dir = tempdir("rm");
    std::fs::create_dir_all(dir.join("st/k")).unwrap();
    std::fs::create_dir_all(dir.join("st/gone")).unwrap();
    std::fs::write(dir.join("st/k/f"), b"x").unwrap();
    std::fs::write(dir.join("keep"), b"x").unwrap();
    std::os::unix::fs::symlink(dir.join("keep"), dir.join("st/l")).unwrap();
    set_mode(&dir.join("st/k"), 0o555);
    let (mut shell, out, _guard) = shell_with(None);
    let mut locale = ToolLocale::fixed(b"C", &[], Codeset::Ascii);
    let target = bytes(&dir.join("st"));
    assert_eq!(remove::remove(&mut shell, &mut locale, &target), 1);
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        format!(
            "rm: cannot remove '{}/st/k/f': {}\n",
            dir.display(),
            strerror(os::errno::EACCES)
        )
    );
    assert!(!dir.join("st/gone").exists() && !dir.join("st/l").is_symlink());
    assert!(dir.join("keep").exists(), "symlink の先は消さない");
    // 無ければ黙って成功。
    let missing = bytes(&dir.join("none"));
    assert_eq!(remove::remove(&mut shell, &mut locale, &missing), 0);
    set_mode(&dir.join("st/k"), 0o755);
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn log_printf_write_error_names_the_old_line() {
    // ログ(fd 7)と stdout の `printf` の失敗は、行の番号と文を出して ERR の罠へ進む。
    let (mut shell, out, _guard) = shell_with(Some((super::stdio::LOG_FD, 1, 28)));
    shell.set_signal_traps();
    shell.log.open = true;
    let result = shell.printf(
        sites::HEAD_TITLE,
        super::stdio::LOG_FD,
        &[shell::Part::Text(b"x\n")],
    );
    assert_eq!(result.err(), Some(Exit::Code(20)));
    let text = String::from_utf8(written(&out, 2)).unwrap();
    assert!(
        text.starts_with(
            "implement-agent.sh: line 878: printf: write error: No space left on device\nERROR [internal] 予期しない失敗(終了コード 1・行 878)\n"
        ),
        "{text}"
    );
    drop(_guard);
    let (mut shell, out, _guard) = shell_with(Some((1, 1, 28)));
    shell.set_signal_traps();
    assert_eq!(judge::dry_run(&mut shell, b"codex"), Exit::Code(20));
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "implement-agent.sh: line 972: printf: write error: No space left on device\nERROR [internal] 予期しない失敗(終了コード 1・行 972)\n"
    );
}

#[test]
fn argv_without_the_write_flag_dies_11() {
    // 今の既定表では入力から届かない分岐(934 行)。
    let (mut shell, out, _guard) = shell_with(None);
    shell.set_signal_traps();
    let mut context = Context::new(&shell.world);
    context.table = state::lookup(b"codex");
    context.shape = state::check_shape(&mut shell, &state::TABLE[0]).unwrap();
    let cmd = state::build_cmd(b"codex exec", b"", b"x");
    assert_eq!(
        judge::argv_check(&mut shell, &context, &cmd).err(),
        Some(Exit::Code(11))
    );
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "ERROR [no-writemode] 起動コマンドの argv に書き込みフラグ '--sandbox workspace-write' が無い(実装用既定表の退行。書き込み範囲が確立できないため起動しない)\n"
    );
}

#[test]
fn signal_between_two_substitutions_ends_with_2() {
    // 868 行の 1 つ目のコマンド置換の間の信号(bash 5.2.21 は、2 つ目の `$(` を読む間に罠を走らせ、構文の誤りになる)。
    for (signal, name) in [
        (os::SIGTERM, "trap"),
        (os::SIGHUP, "trap"),
        (os::SIGINT, "interrupt trap"),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        shell.state_dir = b"/nonexistent-r4x2".to_vec();
        assert!(shell.trap_inside_word().is_ok());
        os::simulate_signal(signal);
        assert_eq!(shell.trap_inside_word().err(), Some(Exit::Code(2)));
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "implement-agent.sh: {name}: line 2: unexpected EOF while looking for matching `)'\n"
            )
        );
        os::clear_all_pending();
    }
}

/// 遷移の無い版 2 の TZif。types は (差の秒, 夏時間か, 略称の位置)。
#[cfg(not(target_os = "macos"))]
fn tzif(types: &[(i32, u8, u8)], names: &[u8], footer: &str) -> Vec<u8> {
    let mut block = b"TZif2".to_vec();
    block.extend_from_slice(&[0; 15]);
    for count in [0, 0, 0, 0, types.len() as u32, names.len() as u32] {
        block.extend_from_slice(&count.to_be_bytes());
    }
    for (offset, dst, index) in types {
        block.extend_from_slice(&offset.to_be_bytes());
        block.extend_from_slice(&[*dst, *index]);
    }
    block.extend_from_slice(names);
    let mut data = block.clone();
    data.extend_from_slice(&block);
    data.extend_from_slice(format!("\n{footer}\n").as_bytes());
    data
}

#[cfg(not(target_os = "macos"))]
#[test]
fn undefined_glibc_time_zones_have_fixed_dates() {
    // 2026-12-25 の時刻帯の決定の 3 種類(旧版と比べられない入力)。止まらず、範囲の外を読まない。
    const NOW: i64 = 1_800_000_000; // 2027-01-15 08:00:00 UTC
    let dir = tempdir("tz");
    let file = |name: &str, data: Vec<u8>| {
        let path = dir.join(name);
        std::fs::write(&path, data).unwrap();
        bytes(&path)
    };
    let text = |tz: &[u8]| String::from_utf8(record::date_text(Some(tz), None, NOW)).unwrap();
    assert_eq!(text(b"UTC"), "2027-01-15 08:00:00");
    // 型が 0 個のファイル: 日時の値だけが空。
    assert_eq!(text(&file("zero", tzif(&[], b"", ""))), "");
    // 略称の並びの外を指すファイル: 日時に略称は出ない。
    assert_eq!(
        text(&file("names", tzif(&[(32400, 0, 4)], b"JST\0", ""))),
        "2027-01-15 17:00:00"
    );
    // 月の番号が表を越える規則: 表の外は 0。14 月の 5 週目の土曜は 1 月 30 日、15 月の 1 週目の日曜は 1 月 3 日に当たる。
    assert_eq!(text(b"EST5EDT,M14.5.6,M15.1.0"), "2027-01-15 03:00:00");
    assert_eq!(text(b"EST5EDT,M3.2.0,M14.5.6"), "2027-01-15 04:00:00");
    std::fs::remove_dir_all(dir).unwrap();
}

#[cfg(not(target_os = "macos"))]
#[test]
fn file_without_types_keeps_the_log_line() {
    // 型が 0 個の時刻帯のファイル: 日時の行は残り、値だけが空。stderr には何も出さない。
    let dir = tempdir("tz-line");
    let zone = dir.join("zero");
    std::fs::write(&zone, tzif(&[], b"", "")).unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    shell.world = World::new(vec![[b"TZ=".to_vec(), bytes(&zone)].concat()]);
    shell.set_signal_traps();
    let mut context = Context::new(&shell.world);
    context.table = state::lookup(b"codex");
    record::head(&mut shell, &context).unwrap();
    let log = String::from_utf8(written(&out, super::stdio::LOG_FD)).unwrap();
    assert_eq!(log.lines().nth(2), Some("- 実行日時: "));
    assert!(log.lines().nth(3).unwrap().starts_with("- ランナー: "));
    assert_eq!(written(&out, 2), "NOTE: ログ: \n".as_bytes());
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn child_environment_follows_bash_rules() {
    let startup = childenv::Startup {
        raw: vec![
            b"A=1".to_vec(),
            b"A=2".to_vec(),
            b"=x".to_vec(),
            b"noeq".to_vec(),
            b"POSIXLY_CORRECT=y".to_vec(),
            b"CDPATH=/c".to_vec(),
            b"CMD=arr".to_vec(),
            b"RUNNER=old".to_vec(),
            b"LOG_SWAP_PY=/py".to_vec(),
            b"LC_ALL=ja_JP.UTF-8".to_vec(),
            b"a-b=3".to_vec(),
            b"IFS=x".to_vec(),
            b"LINENO=7".to_vec(),
        ],
        shell_level: 2,
        pwd: Some(b"/w".to_vec()),
        oldpwd: None,
        bash: b"/usr/bin/bash".to_vec(),
        root: false,
    };
    let mut script = childenv::ScriptValues::default();
    script.set("RUNNER", b"codex");
    let env = childenv::child_environment(
        &startup,
        &script,
        352,
        b"/o/grep",
        &[("LC_ALL", b"C")],
        (0, 0),
    );
    let text: Vec<String> = env
        .iter()
        .map(|e| String::from_utf8_lossy(e).into_owned())
        .collect();
    assert_eq!(
        text,
        [
            "A=2",
            "IFS= \t\n",
            "LC_ALL=C",
            "LINENO=352",
            "LOG_SWAP_PY=/py",
            "PWD=/w",
            "RUNNER=codex",
            "SHLVL=2",
            "_=/o/grep",
            "a-b=3"
        ]
    );
}

/// 引数の検査から先を、決めた文字コードで流す(cwd は今のフォルダ)。終わり方と、stderr と stdout。
fn run_in(
    codeset: Result<BashText, UnsupportedCodeset>,
    argv: &[&str],
) -> (Option<Exit>, String, Vec<u8>) {
    let (mut shell, out, _guard) = shell_with(None);
    let cwd = std::env::current_dir().unwrap();
    let entry = |name: &str, value: &std::path::Path| [name.as_bytes(), &bytes(value)].concat();
    shell.world = World::new(vec![
        entry("HOME=", &cwd.join("home")),
        entry("PATH=", &cwd.join("none")),
    ]);
    shell.world.bash_codeset = codeset;
    startup(&mut shell);
    let mut context = Context::new(&shell.world);
    let argv: Vec<OsString> = argv.iter().map(OsString::from).collect();
    let ended = run(&mut shell, &mut context, &argv).err();
    let text = String::from_utf8(written(&out, 2)).unwrap();
    (ended, text, written(&out, 1))
}

/// 448 行の所: 動かさない文字コードと合わないデータは、文の 1 行と終了値 20 だけで、何も作らずに終わる。使い方の
/// 誤りは、その前に出る。
#[test]
fn unusable_codesets_stop_before_anything_is_made() {
    let name = "unusable_codesets_stop_before_anything_is_made";
    if !in_child_at(name, "codeset", |dir| dir.to_path_buf()) {
        return;
    }
    std::fs::write("p.md", "x\n").unwrap();
    let stopped = |name: &[u8], unusable| UnsupportedCodeset {
        name: name.to_vec(),
        unusable,
    };
    let valid = ["--runner", "codex", "--prompt-file", "p.md", "--cwd", "."];
    for (codeset, want) in [
        (
            stopped(b"GBK", false),
            "ERROR [codeset] この地域設定の文字コード 'GBK' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)\n",
        ),
        (
            stopped(b"", true),
            "ERROR [codeset] 地域設定のデータが壊れているか、この機械の glibc に合わないので動かない。機械に合う地域設定を /usr/lib/locale に入れて LOCPATH を外すか、LC_ALL=C を付けて実行する\n",
        ),
    ] {
        for more in [
            &["--dry-run"][..],
            &[],
            &["--dry-run", "--log-file", "logs/x.md"],
        ] {
            let ended = run_in(Err(codeset.clone()), &[&valid[..], more].concat());
            assert_eq!(
                ended,
                (Some(Exit::Code(20)), want.to_owned(), Vec::new()),
                "{more:?}"
            );
        }
        let (ended, text, _) = run_in(
            Err(codeset),
            &["--runner", "x", "--prompt-file", "p.md", "--cwd", "."],
        );
        assert_eq!(ended, Some(Exit::Code(2)));
        assert!(
            text.starts_with("ERROR [usage] ランナー 'x' は実装用既定表に無い"),
            "{text}"
        );
    }
    let left: Vec<_> = std::fs::read_dir(".")
        .unwrap()
        .map(|entry| entry.unwrap().file_name())
        .collect();
    assert_eq!(left, ["p.md"], "ログも保護領域も作らない");
    println!("CHILD-OK");
}

/// データが機械に合うかを確かめられないだけなら、ASCII でない値が在っても止めない(照らす値の一覧は空)。
#[test]
fn unverified_locale_data_does_not_stop() {
    let (mut shell, out, _guard) = shell_with(None);
    let text = BashText::fixed(bash_text::BashCodeset::Utf8).into_unverified();
    assert!(
        text.unverified_message(&["読む".as_bytes()]).is_some(),
        "前提: 値を渡せば止まる"
    );
    shell.world.bash_codeset = Ok(text);
    shell.world.args.runner = b"codex".to_vec();
    shell.world.args.model = "読む".as_bytes().to_vec();
    let mut context = Context::new(&shell.world);
    state::default_table(&mut shell, &mut context).unwrap();
    assert!(written(&out, 2).is_empty());
}

/// `DEV_WORKFLOW_HOST_CLI` の、途中で切れた字の直後の改行も行の区切りと読む(認めた差。自分自身を起動しないための
/// 判定なので、測った bash のうち最も厳しい側に固定する)。UTF-8 の 20 通りと EUC-JP の 10 通り。
#[test]
fn a_newline_after_a_cut_character_still_separates_host_names() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempdir("host-cli");
    std::fs::write(dir.join("codex"), "#!/bin/sh\n").unwrap();
    std::fs::set_permissions(dir.join("codex"), std::fs::Permissions::from_mode(0o755)).unwrap();
    let forms: [&[&[u8]]; 5] = [
        &[b"", b"\ncodex"],
        &[b"x", b"\ncodex"],
        &[b"other", b"\ncodex\nfoo"],
        &[b"other\n", b"\ncodex"],
        &[b"", b"\n", b"\ncodex"],
    ];
    let mut count = 0;
    for (codeset, cuts) in [
        (
            bash_text::BashCodeset::Utf8,
            &[&b"\xe3"[..], b"\xe3\x81", b"\xc3", b"\xf0\x9f"][..],
        ),
        (
            bash_text::BashCodeset::EucJp,
            &[&b"\xa4"[..], b"\x8f\xb0"][..],
        ),
    ] {
        for (form, cut) in forms
            .iter()
            .flat_map(|form| cuts.iter().map(move |cut| (form, cut)))
        {
            // Mac は EUC-JP を動かさないので、文字コードの部品は作らない(行の分け方には使わない)。
            let Some(text) = BashText::fixed_if_supported(codeset) else {
                continue;
            };
            let value = form.join(*cut);
            let (mut shell, out, _guard) = shell_with(None);
            shell.world = World::new(vec![
                [b"PATH=".as_slice(), &bytes(&dir)].concat(),
                [b"DEV_WORKFLOW_HOST_CLI=".as_slice(), &value].concat(),
            ]);
            shell.world.bash_codeset = Ok(text);
            shell.world.args.runner = b"codex".to_vec();
            let mut context = Context::new(&shell.world);
            state::default_table(&mut shell, &mut context).unwrap();
            assert_eq!(
                judge::run(&mut shell, &context).err(),
                Some(Exit::Code(4)),
                "{value:x?}"
            );
            assert_eq!(
                String::from_utf8(written(&out, 2)).unwrap(),
                "ERROR [self-host] ホスト自身と同じ CLI('codex')はランナーにできない(二重課金の回避。ホストのエージェント機構を使う)\n"
            );
            count += 1;
        }
    }
    assert_eq!(count, if cfg!(target_os = "macos") { 20 } else { 30 });
    std::fs::remove_dir_all(dir).unwrap();
}

/// `\` と切れた字の並びを含むログの場所: 照らす・作る・表示する・記録する場所が、渡した 1 つの値のまま。
#[test]
fn a_log_place_with_a_cut_character_is_one_value() {
    let name = "a_log_place_with_a_cut_character_is_one_value";
    if !in_child_at(name, "cut-place", |dir| dir.to_path_buf()) {
        return;
    }
    let cwd = bytes(&std::env::current_dir().unwrap());
    for (index, segment) in [
        &b"\\\xe3\\"[..],
        b"aa\\\xe3\x81\\zz",
        b"\xe3\\",
        b"\\\xa4\\",
        b"\\\x8f\xb0\\",
    ]
    .into_iter()
    .enumerate()
    {
        for absolute in [false, true] {
            let (mut shell, out, _guard) = shell_with(None);
            let mut context = ready(&mut shell);
            let relative = [
                format!("l{index}{absolute}/").as_bytes(),
                segment,
                b"/./m/x.md",
            ]
            .concat();
            let dir = [
                cwd.as_slice(),
                format!("/l{index}{absolute}/").as_bytes(),
                segment,
                b"/m",
            ]
            .concat();
            let file = [dir.as_slice(), b"/x.md"].concat();
            shell.world.args.log_file = if absolute {
                [cwd.as_slice(), b"/", &relative].concat()
            } else {
                relative
            };
            state::log_file(&mut shell, &mut context).unwrap();
            assert_eq!((&context.log_dir, &context.log_norm), (&dir, &file));
            // Mac の置き場は、UTF-8 でない名前を受けないので、作る所は Linux だけで見る。
            if cfg!(target_os = "macos") {
                continue;
            }
            log_place::open(&mut shell, &context).unwrap();
            assert_eq!(
                (&shell.log.file, &shell.world.args.log_file),
                (&file, &file)
            );
            record::head(&mut shell, &context).unwrap();
            assert_eq!(
                written(&out, 2),
                ["NOTE: ログ: ".as_bytes(), &file, b"\n"].concat()
            );
            assert!(paths::non_empty(&file), "その場所に記録が在る");
        }
    }
    println!("CHILD-OK");
}

/// 失敗する前に道具へ任せるかは、errno の文が全部 Rust の中で作れるかで決まる。
#[test]
fn every_errno_text_must_be_ready_for_ascii() {
    let dir = tempdir("errno");
    let place = dir.join("xx/LC_MESSAGES");
    std::fs::create_dir_all(&place).unwrap();
    let ready = |translated: &str, codeset: Codeset| {
        // 試すのは最後の番号(133)の文だけ。EACCES の文は、どれも作れる。
        let last = super::strerror(if cfg!(target_os = "macos") { 100 } else { 133 });
        let table: [(&[u8], &[u8]); 2] = [
            (b"Permission denied", "許可がありません".as_bytes()),
            (last.as_bytes(), translated.as_bytes()),
        ];
        std::fs::write(place.join("libc.mo"), mo("UTF-8", &table)).unwrap();
        let mut locale = ToolLocale::fixed(b"xx", &[b"xx"], codeset);
        locale.dirs = vec![dir.clone()];
        assert!(locale.strerror(os::errno::EACCES).is_ok());
        locale.strerror_ready()
    };
    assert!(ready("壊れています", Codeset::Ascii));
    assert!(!ready("mémoire", Codeset::Ascii));
    assert!(ready("mémoire", Codeset::Utf8));
    std::fs::remove_dir_all(dir).unwrap();
}

/// `wc` を任せるときは、読み位置を先頭へ戻し、道具の終了値と数を使う(Rust が読めた所までの数を使わない)。
#[test]
fn a_delegated_count_starts_over_and_uses_the_result_of_the_tool() {
    use std::io::Read;
    let dir = tempdir("wc");
    std::fs::write(dir.join("p.md"), [b'a'; 1234]).unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    shell.world = World::new(vec![b"PATH=/usr/bin:/bin".to_vec()]);
    // Rust が途中まで読んだ後でも、読み取りが成功した道具の値は、全部の数と終了値 0。
    let mut file = std::fs::File::open(dir.join("p.md")).unwrap();
    file.read_exact(&mut [0; 1000]).unwrap();
    let done = record::count_with_tool(&mut shell, 899, file.into()).unwrap();
    assert_eq!(done, Some((0, b"1234".to_vec())));
    // 道具も失敗したら、その終了値と、道具が出した数(フォルダは 0)。
    let folder = std::fs::File::open(&dir).unwrap();
    let (status, text) = record::count_with_tool(&mut shell, 899, folder.into())
        .unwrap()
        .unwrap();
    assert_eq!(status, 1);
    assert!(matches!(text.as_slice(), b"0" | b""), "{text:?}");
    // 読み位置を戻せない物では、残りだけを数えさせないように起動しない。
    let (end, _other) = std::io::pipe().unwrap();
    assert_eq!(
        record::count_with_tool(&mut shell, 899, end.into()).unwrap(),
        None
    );
    assert!(written(&out, 2).is_empty(), "文は道具が出す");
    std::fs::remove_dir_all(dir).unwrap();
}

/// 訳を任せるしかなく、読み位置も戻せないとき: 道具を起動せず、文を英語の原文で出し、読み取りの失敗のまま止まる。
#[test]
fn a_count_that_cannot_start_over_stops_with_the_english_text() {
    let run = |tool: bool| {
        let dir = tempdir("wc-english");
        let place = dir.join("xx/LC_MESSAGES");
        std::fs::create_dir_all(&place).unwrap();
        // `é` は ASCII への変え方を決めていない字なので、道具に任せる。
        std::fs::write(
            place.join("coreutils.mo"),
            mo(
                "UTF-8",
                &[(b"standard input", "entrée standard".as_bytes())],
            ),
        )
        .unwrap();
        let mut locale = ToolLocale::fixed(b"xx", &[b"xx"], Codeset::Ascii);
        if tool {
            locale.dirs = vec![dir.clone()];
        }
        assert_eq!(tools::wc_error(&mut locale, os::errno::EIO).is_err(), tool);
        let (mut shell, out, _guard) = shell_with(None);
        // `wc` を起動すれば、このフォルダの `wc` が印を残す。
        let mark = dir.join("launched");
        let bin = dir.join("bin");
        std::fs::create_dir(&bin).unwrap();
        std::fs::write(
            bin.join("wc"),
            format!("#!/bin/sh\n: >'{}'\n", mark.display()),
        )
        .unwrap();
        set_mode(&bin.join("wc"), 0o755);
        shell.world = World::new(vec![[b"PATH=", bytes(&bin).as_slice()].concat()]);
        let (end, _other) = std::io::pipe().unwrap();
        let ended =
            record::finish_length(&mut shell, end.into(), 7, Some((os::errno::EIO, locale)));
        assert!(!mark.exists(), "起動しない");
        std::fs::remove_dir_all(dir).unwrap();
        (ended, String::from_utf8(written(&out, 2)).unwrap())
    };
    let (ended, text) = run(true);
    assert!(
        text.starts_with("wc: 'standard input': Input/output error\n"),
        "{text}"
    );
    // 任せずに文を作れたとき(訳が無い)と、終了値も文も同じ。
    assert!(matches!(ended, Err(Exit::Code(code)) if code != 0));
    assert_eq!((ended, text), run(false));
}
