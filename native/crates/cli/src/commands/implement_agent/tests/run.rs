//! R4X-3(ヘルプ照合から最後まで)の単体テスト。

use super::*;
use common_run::{Word, WordSearch};
use execute::probe_argv;
use output::{Wanted, disp_val, matched, probe_read};
use runner::{Redirect, Sample, classify, normalize, run_timeout, wait_worker};
use shell::Wait;
use std::time::{Duration, Instant};
use stdio::Io;

/// 書き込みフラグの名前と値を、ヘルプの中から探す(`help_check` と同じ渡し方)。
fn flag_in_help(shell: &mut Shell, context: &Context, line: u32, path: &[u8]) -> shell::Flow<bool> {
    let shape = &context.shape;
    common_run::help_has(shell, line, &shape.write_name, &shape.write_value, path)
}

fn words(list: &[&str]) -> Vec<Vec<u8>> {
    list.iter().map(|word| word.as_bytes().to_vec()).collect()
}

/// 今のフォルダの `out`・`err` へ向けて `run_timeout` を流す。
fn timed(shell: &mut Shell, seconds: &str, command: &[Vec<u8>]) -> Result<i32, Exit> {
    run_timeout(
        shell,
        seconds.as_bytes(),
        command,
        &Redirect {
            line: 996,
            stdout: b"out",
            append: false,
            stderr: Some(b"err"),
        },
    )
}

/// 待ちの記録(秒数と、代わりの子の番号)を取る呼び返しを付ける。
fn record_waits(shell: &mut Shell) -> Rc<RefCell<Vec<(u32, i32)>>> {
    let waits = Rc::new(RefCell::new(Vec::new()));
    let copy = waits.clone();
    shell.run.wait = Some(Box::new(move |seconds, pid| {
        copy.borrow_mut().push((seconds, pid));
    }));
    waits
}

fn alive(pid: i32) -> bool {
    std::process::Command::new("kill")
        .args(["-0", &pid.to_string()])
        .stderr(std::process::Stdio::null())
        .status()
        .unwrap()
        .success()
}

fn noted_pid(name: &str) -> i32 {
    let end = Instant::now() + Duration::from_secs(60);
    loop {
        if let Ok(text) = std::fs::read_to_string(name)
            && let Some(line) = text.strip_suffix('\n')
        {
            return line.parse().unwrap();
        }
        assert!(Instant::now() < end, "{name} が書かれない");
        std::thread::sleep(Duration::from_millis(5));
    }
}

#[test]
fn kill_statuses_become_124_only_after_the_whole_seconds() {
    for (status, start, end, seconds, want) in [
        (137, 100, 102, "2", 124),
        (143, 100, 102, "2", 124),
        (137, 100, 103, "2", 124),
        (137, 100, 101, "2", 137),
        (143, 100, 101, "2", 143),
        (136, 100, 200, "2", 136),
        (138, 100, 200, "2", 138),
        (0, 100, 200, "2", 0),
        (124, 100, 100, "2", 124),
        // 時計が戻った回は、旧版と同じく読み替えない。
        (137, 100, 90, "2", 137),
    ] {
        assert_eq!(
            normalize(status, start, end, seconds.as_bytes()),
            want,
            "{status} {start} {end}"
        );
    }
}

#[test]
fn executable_text_is_told_from_binary_like_bash() {
    for (sample, want) in [
        (b"".as_slice(), Sample::Empty),
        (b"echo 1\n", Sample::Text),
        (b"echo 1", Sample::Text),
        (b"a\0b\n", Sample::Binary),
        (b"echo\na\0b\n", Sample::Text),
        (b"#!x\na\0b\n", Sample::Binary),
        (b"#!x\nab\n\0", Sample::Text),
        (b"\x7fELFxxxx\n", Sample::Binary),
        (b"\x7fELG\n", Sample::Text),
        (b"echo \xff\xfe\n", Sample::Text),
    ] {
        assert_eq!(classify(sample), want, "{sample:?}");
    }
}

/// `size` バイトずつ読ませた答え。
fn search(data: &[u8], word: &[u8], size: usize) -> Word {
    let mut search = WordSearch::new(word);
    for piece in data.chunks(size) {
        search.feed(piece);
    }
    search.end()
}

/// 1 度に全部・1 バイトずつなど、どの区切りで読んでも同じ答え。
fn find_word(data: &[u8], word: &[u8]) -> Word {
    let whole = search(data, word, data.len().max(1));
    for size in 1..=data.len() {
        assert_eq!(search(data, word, size), whole, "{size} {data:?}");
    }
    whole
}

#[test]
fn help_words_need_ascii_neighbours() {
    for (data, want) in [
        ("--sandbox", Word::Found),
        ("  --sandbox <x>\n", Word::Found),
        ("--sandbox=x", Word::Found),
        ("--sandboxes", Word::Missing),
        ("--sandbox_x", Word::Missing),
        ("--sandbox1", Word::Missing),
        ("a--sandbox", Word::Missing),
        ("---sandbox", Word::Found),
        ("--sandboxes --sandbox", Word::Found),
        ("--sand\nbox", Word::Missing),
        ("", Word::Missing),
        ("の--sandbox ", Word::Unsure),
        (" --sandboxの", Word::Unsure),
        // 離れた所の ASCII でない字は、結果を変えない。
        ("範囲 --sandbox 値", Word::Found),
        ("の --sandboxes", Word::Missing),
        // 1 つでも隣が ASCII でなければ、本物の grep に聞く。
        (" --sandbox の--sandbox", Word::Unsure),
    ] {
        assert_eq!(find_word(data.as_bytes(), b"--sandbox"), want, "{data:?}");
    }
    // EUC-JP と Shift_JIS の字も ASCII でないバイトなので、同じ分け方になる(Shift_JIS の 2 バイト目の `\\` は ASCII)。
    assert_eq!(find_word(b"\xc6\xfc--sandbox", b"--sandbox"), Word::Unsure);
    assert_eq!(find_word(b"--sandbox\xc6\xfc", b"--sandbox"), Word::Unsure);
    assert_eq!(find_word(b"\x95\\--sandbox", b"--sandbox"), Word::Found);
}

/// 照合は、読んだ物をためない。当たりのある行を読み終えるか、本物に聞くと決まれば、続きを読まない。
#[test]
fn the_word_search_keeps_little_and_stops_early() {
    let mut search = WordSearch::new(b"--sandbox");
    for _ in 0..100 {
        search.feed(&[b'-'; 65536]);
        assert!(search.kept() <= b"--sandbox".len() + 1);
        assert!(search.wants_more(false) && search.wants_more(true));
    }
    assert_eq!(search.end(), Word::Missing);
    for (pieces, other, want) in [
        // 当たりのある行の終わりまでは読む。
        (vec!["--sandbox x"], false, true),
        (vec!["--sandbox x", "y\nz"], false, false),
        (vec!["--sandbox x\n"], false, false),
        (vec!["x\n--sandbox x"], false, true),
        // 隣がまだ分からない。
        (vec!["--sandbox"], false, true),
        (vec!["--sandboxes\n"], false, true),
        (vec!["の--sandbox x"], false, false),
        (vec!["の\n"], false, true),
        (vec!["の\n"], true, false),
        (vec!["--sandbox x\n"], true, false),
    ] {
        let mut search = WordSearch::new(b"--sandbox");
        for piece in &pieces {
            search.feed(piece.as_bytes());
        }
        assert_eq!(search.wants_more(other), want, "{pieces:?} {other}");
    }
}

/// 当たりのある行を書いた後も FIFO を開いたままの書き手を、待ち続けない(本物の `grep -q` と同じ)。
#[test]
fn the_help_search_does_not_wait_for_an_open_writer() {
    let name = "the_help_search_does_not_wait_for_an_open_writer";
    if !in_child_at(
        module_path!(),
        name,
        "help-fifo",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let (mut shell, _out, _guard) = shell_with(None);
    let mut context = Context::new(&shell.world);
    context.shape.write_name = b"--sandbox".to_vec();
    context.shape.write_value = b"workspace-write".to_vec();
    dev_workflow_platform::implement_guard::make_fifo(b"help.txt", 0o600).unwrap();
    use std::os::unix::process::CommandExt;
    // 1 行だけ書いて開いたままの書き手と、書き続ける書き手。
    let spawn = |script: &str| {
        std::process::Command::new("/bin/sh")
            .args(["-c", script])
            .stderr(std::process::Stdio::null())
            .process_group(0)
            .spawn()
            .unwrap()
    };
    let stop = |mut writer: std::process::Child| {
        dev_workflow_platform::runner_process::send(-(writer.id() as i32), os::SIGKILL);
        writer.wait().unwrap();
    };
    let writer = spawn("{ echo '--sandbox workspace-write'; sleep 600; } >help.txt");
    let begun = Instant::now();
    let read = output::take(
        &mut shell,
        b"help.txt",
        None,
        dev_workflow_platform::runner_process::Orphan::Dies,
        &mut |data| {
            assert_eq!(data, b"--sandbox workspace-write\n");
            false
        },
    );
    assert!(matches!(read, Ok(output::End::Done)));
    assert!(begun.elapsed() < Duration::from_secs(300), "書き手を待った");
    stop(writer);
    // 止めた書き手の子は、少し遅れて FIFO を閉じる。その閉じを次の照合が「書き手が終わった」と読まないように、FIFO を作り直す。
    std::fs::remove_file("help.txt").unwrap();
    dev_workflow_platform::implement_guard::make_fifo(b"help.txt", 0o600).unwrap();
    // 書き手は、書き直す間も 3 番で FIFO を開いたままにする(2 つの照合の間に、書き手の居ない時を作らない)。
    // 照合が最後まで読めば、書き手は書き終えて `read-all` を作る。そのときは FIFO を閉じる前に普通のファイルへ替え、次の
    // 照合が書き手を待ち続けないようにする。
    let writer = spawn(
        "while :; do { yes 'usage --sandbox workspace-write' | head -c 5000000 && { : >read-all; echo '--sandbox workspace-write' >plain; mv plain help.txt; exit; }; } >help.txt; done 3>help.txt",
    );
    let found = flag_in_help(&mut shell, &context, 946, b"help.txt");
    stop(writer);
    assert_eq!(found, Ok(true));
    assert!(!std::path::Path::new("read-all").exists(), "最後まで読んだ");
    println!("CHILD-OK");
}

/// `cat` の「入力と書き先が同じ」の文(訳と、文字コードが違うときに本物へ任せる形)。
#[test]
fn the_same_file_message_is_formatted_like_cat() {
    let mut plain = ToolLocale::fixed(b"C", &[], Codeset::Ascii);
    for (path, want) in [
        (
            b"/s/raw.txt".as_slice(),
            "cat: /s/raw.txt: input file is output file\n",
        ),
        (b"a b", "cat: 'a b': input file is output file\n"),
    ] {
        let text = tools::cat_same(&mut plain, path).unwrap().concat();
        assert_eq!(String::from_utf8(text).unwrap(), want);
    }
    let mut other = ToolLocale::fixed(b"ja_JP.eucJP", &[b"ja"], Codeset::Other(b"EUC-JP".to_vec()));
    assert!(tools::cat_same(&mut other, b"x").is_err());
}

/// 標準出力が本物のファイルの書き先。
struct ToFile {
    out: Written,
    file: std::fs::File,
}

impl Io for ToFile {
    fn attach_log(&mut self, _fd: std::os::fd::OwnedFd) {}

    fn raw(&self, fd: i32) -> Option<std::os::fd::BorrowedFd<'_>> {
        (fd == 1).then(|| std::os::fd::AsFd::as_fd(&self.file))
    }

    fn write(&mut self, fd: i32, data: &[u8]) -> std::io::Result<usize> {
        self.out.borrow_mut().push((fd, data.to_vec()));
        Ok(data.len())
    }

    fn blksize(&mut self, _fd: i32) -> Option<i64> {
        Some(4096)
    }
}

/// Mac では、文を作れない文字コードでも `cat` を起動しない(Mac の `cat` は、同じファイルなら書き続ける)。`cat_on` の
/// `mac` を直に渡すので、Linux でも Mac の枝を確かめられる。
#[test]
fn mac_never_starts_the_real_cat() {
    let name = "mac_never_starts_the_real_cat";
    if !in_child_at(
        module_path!(),
        name,
        "mac-cat",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let here = std::env::current_dir().unwrap();
    std::fs::write("cat", "#!/bin/sh\n: >started\n").unwrap();
    set_mode(std::path::Path::new("cat"), 0o755);
    std::fs::create_dir("folder").unwrap();
    let raw = b"RAW \xff\0 no newline";
    std::fs::write("raw.txt", raw).unwrap();
    std::os::unix::fs::symlink("raw.txt", "linked").unwrap();
    if !cfg!(target_os = "macos") {
        // 機械に無い文字コードの地域設定を作る(`C.UTF-8` の複製の、文字コードの名前だけを替える)。
        fn copy(from: &std::path::Path, to: &std::path::Path) {
            std::fs::create_dir_all(to).unwrap();
            for entry in std::fs::read_dir(from).unwrap() {
                let (entry, to) = (
                    entry.as_ref().unwrap(),
                    to.join(entry.as_ref().unwrap().file_name()),
                );
                if entry.file_type().unwrap().is_dir() {
                    copy(&entry.path(), &to);
                } else {
                    // glibc は、どの分類のデータでも文字コードの名前を照らす(#583)。全部のファイルの名前を替える。
                    let mut data = std::fs::read(entry.path()).unwrap();
                    for at in 0..data.len().saturating_sub(5) {
                        if data[at..at + 6] == *b"UTF-8\0" {
                            data[at..at + 5].copy_from_slice(b"EUCJP");
                        }
                    }
                    std::fs::write(to, data).unwrap();
                }
            }
        }
        let made = here.join("locales/ja_JP.eucJP");
        copy(std::path::Path::new("/usr/lib/locale/C.utf8"), &made);
    }
    for charset in ["ja_JP.eucJP", "C"] {
        for (path, reason) in [
            ("raw.txt", "input file is output file"),
            ("linked", "input file is output file"),
            ("gone", "No such file or directory"),
            ("folder", "Is a directory"),
        ] {
            let (mut shell, out, _guard) = shell_with(None);
            shell.world = World::new(vec![
                [b"PATH=", bytes(&here).as_slice()].concat(),
                format!("LC_ALL={charset}").into_bytes(),
                b"LANGUAGE=ja".to_vec(),
                [b"LOCPATH=", bytes(&here.join("locales")).as_slice()].concat(),
            ]);
            let file = std::fs::OpenOptions::new()
                .append(true)
                .open("raw.txt")
                .unwrap();
            shell.io = Box::new(ToFile {
                out: out.clone(),
                file,
            });
            let spec = output::Cat {
                path: path.as_bytes(),
                to: 1,
                quiet: false,
                line: 1054,
                notice: sites::OUT_CAT_OK_NOTICE,
                point: None,
            };
            let label = format!("{charset} {path}");
            let other = matches!(shell.tool_locale(1054, b"cat").codeset, Codeset::Other(_));
            assert_eq!(other, charset != "C", "{label}");
            assert_eq!(output::cat_on(&mut shell, &spec, true), Ok(1), "{label}");
            assert_eq!(
                String::from_utf8(written(&out, 2)).unwrap(),
                format!("cat: {path}: {reason}\n"),
                "{label}"
            );
            assert!(!std::path::Path::new("started").exists(), "{label}");
            assert_eq!(std::fs::read("raw.txt").unwrap(), raw, "{label}");
            // Linux の枝は、今までどおり、文を作れない文字コードのときだけ本物に任せる。
            let _ = output::cat_on(&mut shell, &spec, false).unwrap();
            let started = std::fs::remove_file("started").is_ok();
            assert_eq!(started, other, "{label}");
        }
    }
    println!("CHILD-OK");
}

/// 読み取りは、本体の決めた大きさの区切りで渡し、ためない。`read -r` の 1 行は NUL をためない。
#[test]
fn readers_hand_over_pieces_without_keeping_them() {
    let dir = tempdir("pieces");
    let path = dir.join("big");
    let file = std::fs::File::create(&path).unwrap();
    file.set_len(3_000_000).unwrap();
    let (mut shell, _out, _guard) = shell_with(None);
    let (mut total, mut most) = (0, 0);
    let end = output::take(
        &mut shell,
        &bytes(&path),
        None,
        dev_workflow_platform::runner_process::Orphan::Drains,
        &mut |data| {
            total += data.len();
            most = most.max(data.len());
            true
        },
    );
    assert!(matches!(end, Ok(output::End::Done)));
    assert_eq!(total, 3_000_000);
    assert!(most <= 65536);
    let mut reader = std::io::BufReader::new(std::fs::File::open(&path).unwrap());
    let mut line = Vec::new();
    assert_eq!(output::read_line(&mut reader, &mut line).ok(), Some(false));
    assert_eq!(line.capacity(), 0);
    let mut reader = std::io::BufReader::with_capacity(2, b"a\0b\n\nc".as_slice());
    for want in [(true, "ab"), (true, ""), (false, "c"), (false, "")] {
        let mut line = Vec::new();
        let ended = output::read_line(&mut reader, &mut line).unwrap();
        assert_eq!((ended, String::from_utf8(line).unwrap().as_str()), want);
    }
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn model_and_version_follow_the_table_patterns() {
    for (line, want) in [
        (b"model: gpt-1 x".as_slice(), Some(b"gpt-1".as_slice())),
        (b"model: gpt-1", Some(b"gpt-1")),
        (b"model:  gpt", None),
        (b"model: ", None),
        (b" model: gpt", None),
        (b"model: a\tb", Some(b"a")),
        (b"model: a\x0bb", Some(b"a")),
        (b"model: \xe3\x81", Some(b"\xe3\x81")),
        (b"model: a\x01b", Some(b"a\x01b")),
        // 切れた字の後ろの空白でも切る(LC_ALL=C)。
        (b"model: \xe3 b", Some(b"\xe3")),
    ] {
        assert_eq!(matched(Wanted::Model, line), want, "{line:?}");
    }
    for (line, want) in [
        (
            b"OpenAI Codex v1.2.3-beta+4 (x)".as_slice(),
            Some(b"1.2.3-beta+4".as_slice()),
        ),
        (b"OpenAI Codex v1", Some(b"1")),
        (b"OpenAI Codex v1_2", Some(b"1")),
        (b"OpenAI Codex va", None),
        (b"OpenAI Codex v", None),
        (b">OpenAI Codex v1", None),
    ] {
        assert_eq!(matched(Wanted::Version, line), want, "{line:?}");
    }
}

#[test]
fn shown_values_are_cleaned_and_cut_at_200_characters() {
    assert_eq!(disp_val(b"a\x01b\x7fc"), b"a?b?c");
    assert_eq!(disp_val(b"a\xc2\x85b\xc2\xa0"), b"a?b\xc2\xa0");
    assert_eq!(disp_val(b"a\xc2"), b"a\xc2");
    let wide = "あ".repeat(199);
    for (value, want) in [
        ("x".repeat(200), "x".repeat(200)),
        ("x".repeat(201), "x".repeat(200)),
        (format!("{wide}い"), format!("{wide}い")),
        (format!("{wide}いう"), format!("{wide}い")),
        (format!("{wide}😀う"), format!("{wide}😀")),
    ] {
        assert_eq!(disp_val(value.as_bytes()), want.as_bytes());
    }
}

#[test]
fn probe_values_are_read_from_the_first_200_lines_of_stderr_then_stdout() {
    let name = "probe_values_are_read_from_the_first_200_lines_of_stderr_then_stdout";
    if !in_child_at(
        module_path!(),
        name,
        "probe-read",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let read = |err: &[u8], out: &[u8]| {
        std::fs::write("e", err).unwrap();
        std::fs::write("o", out).unwrap();
        let (mut shell, _, _guard) = shell_with(None);
        shell.outputs.probe_err = b"e".to_vec();
        shell.outputs.probe_out = b"o".to_vec();
        probe_read(&mut shell, Wanted::Model)
    };
    let from_err = "プローブの標準エラー";
    let from_out = "プローブの標準出力";
    let line = b"model: m\n".as_slice();
    assert_eq!(read(line, b"model: n\n"), Some((b"m".to_vec(), from_err)));
    assert_eq!(read(b"x\n", line), Some((b"m".to_vec(), from_out)));
    assert_eq!(read(b"", b""), None);
    for (before, want) in [(199, Some((b"m".to_vec(), from_err))), (200, None)] {
        assert_eq!(read(&[&b"\n".repeat(before), line].concat(), b""), want);
    }
    // 改行の無い最後の行・行の中の NUL・切れた字の直後の改行。
    assert_eq!(read(b"model: m", b""), Some((b"m".to_vec(), from_err)));
    assert_eq!(
        read(b"mo\0del: m\0\n", b""),
        Some((b"m".to_vec(), from_err))
    );
    assert_eq!(
        read(b"\xe3\x81\nmodel: m\n", b""),
        Some((b"m".to_vec(), from_err))
    );
    println!("CHILD-OK");
}

#[test]
fn probe_command_swaps_the_flag_and_value_together() {
    let (mut shell, _, _guard) = shell_with(None);
    let mut context = Context::new(&shell.world);
    shell.world.args.runner = b"codex".to_vec();
    context.shape =
        state::check_shape(&mut shell, common_state::lookup(b"codex").unwrap()).unwrap();
    for (cmd, want, done) in [
        (
            words(&["codex", "exec", "--sandbox", "workspace-write", "p"]),
            words(&["codex", "exec", "--sandbox", "read-only", "p"]),
            true,
        ),
        (
            words(&["codex", "--sandbox=workspace-write", "p"]),
            words(&["codex", "--sandbox=read-only", "p"]),
            true,
        ),
        // 値が別の語なら、替えない。
        (
            words(&["codex", "--sandbox", "x", "workspace-write"]),
            words(&["codex", "--sandbox", "x", "workspace-write"]),
            false,
        ),
        (
            words(&["codex", "--sandbox"]),
            words(&["codex", "--sandbox"]),
            false,
        ),
    ] {
        assert_eq!(probe_argv(&context.shape, &cmd), (want, done), "{cmd:?}");
    }
}

#[test]
fn quotef_quotes_only_what_the_shell_would_change() {
    for (value, want) in [
        ("a/b.txt", "a/b.txt"),
        ("a b", "'a b'"),
        ("it's", "\"it's\""),
        ("#a", "'#a'"),
        ("a#", "a#"),
        ("~", "'~'"),
        ("a~", "a~"),
        ("{", "'{'"),
        ("{}", "{}"),
        ("", "''"),
        ("あ", "あ"),
    ] {
        assert_eq!(
            String::from_utf8(quoting::quotef(value.as_bytes(), &Codeset::Utf8)).unwrap(),
            want,
            "{value:?}"
        );
    }
}

/// ASCII の記号の全部の引用。期待は、基準の coreutils 9.4 の `cat` に無いファイルを渡して測った(2026-12-28。`C` と `C.UTF-8`
/// で同じ)。字は、順に `a□b`・`□b`・`a□`・`□` の形。`-` は囲まない、`q` は `'…'`、`d` は `"…"`、`x` は測れない(`cat -` は標準入力)。
#[test]
fn quotef_matches_the_measured_cat_for_every_ascii_symbol() {
    let measured = [
        (' ', "qqqq"),
        ('!', "qqqq"),
        ('"', "qqqq"),
        ('#', "-q-q"),
        ('$', "qqqq"),
        ('%', "----"),
        ('&', "qqqq"),
        ('\'', "dddd"),
        ('(', "qqqq"),
        (')', "qqqq"),
        ('*', "qqqq"),
        ('+', "----"),
        (',', "----"),
        ('-', "---x"),
        ('.', "----"),
        (':', "qqqq"),
        (';', "qqqq"),
        ('<', "qqqq"),
        ('=', "qqqq"),
        ('>', "qqqq"),
        ('?', "qqqq"),
        ('@', "----"),
        ('[', "qqqq"),
        ('\\', "qqqq"),
        (']', "----"),
        ('^', "qqqq"),
        ('_', "----"),
        ('`', "qqqq"),
        ('{', "---q"),
        ('|', "qqqq"),
        ('}', "---q"),
        ('~', "-q-q"),
    ];
    let symbols: Vec<char> = (b' '..=b'~')
        .map(char::from)
        .filter(|c| !c.is_ascii_alphanumeric() && *c != '/')
        .collect();
    assert_eq!(measured.map(|row| row.0).to_vec(), symbols);
    for (symbol, marks) in measured {
        let forms = [
            format!("a{symbol}b"),
            format!("{symbol}b"),
            format!("a{symbol}"),
            symbol.to_string(),
        ];
        assert_eq!(marks.len(), forms.len());
        for (value, mark) in forms.iter().zip(marks.chars()) {
            let want = match mark {
                '-' => value.clone(),
                'q' => format!("'{value}'"),
                'd' => format!("\"{value}\""),
                _ => continue,
            };
            for codeset in [Codeset::Ascii, Codeset::Utf8] {
                let shown = quoting::quotef(value.as_bytes(), &codeset);
                assert_eq!(String::from_utf8(shown).unwrap(), want, "{value:?}");
            }
        }
    }
}

/// 道 1: `timeout` に渡す引数・fd・終了値(Mac でも流す。小さなスクリプトを `timeout` の代わりに置く)。
#[test]
fn road_one_passes_the_exact_arguments_and_status() {
    let name = "road_one_passes_the_exact_arguments_and_status";
    if !in_child_at(module_path!(), name, "road-1", std::path::Path::to_path_buf) {
        return;
    }
    let here = std::env::current_dir().unwrap();
    std::fs::create_dir("bin").unwrap();
    std::fs::write(
        "bin/timeout",
        "#!/bin/sh\n[ \"$2\" = 1 ] && exit 0\nfor a; do printf '[%s]' \"$a\"; done\necho e >&2\nexit 7\n",
    )
    .unwrap();
    set_mode(&here.join("bin/timeout"), 0o755);
    let (mut shell, _, _guard) = shell_with(None);
    let path = [here.join("bin").to_str().unwrap(), ":/usr/bin:/bin"].concat();
    shell.world = World::new(vec![[b"PATH=", path.as_bytes()].concat()]);
    assert_eq!(runner::find_tool(&mut shell).unwrap(), b"timeout");
    let command = words(&["codex", "a b", ""]);
    assert_eq!(timed(&mut shell, "60", &command).unwrap(), 7);
    assert_eq!(
        String::from_utf8(std::fs::read("out").unwrap()).unwrap(),
        "[-k][5][60][codex][a b][]"
    );
    assert_eq!(std::fs::read("err").unwrap(), b"e\n");
    assert_eq!(shell.run.child, None);
    println!("CHILD-OK");
}

/// 道 2 は、ランナーの終了値をそのまま返す(137・143 も読み替えない)。
#[test]
fn road_two_returns_the_status_as_it_is() {
    let name = "road_two_returns_the_status_as_it_is";
    if !in_child_at(module_path!(), name, "road-2", std::path::Path::to_path_buf) {
        return;
    }
    for code in [0, 5, 124, 137, 143] {
        let (mut shell, _, _guard) = shell_with(None);
        let command = words(&["/bin/sh", "-c", &format!("exit {code}")]);
        assert_eq!(timed(&mut shell, "60", &command).unwrap(), code);
        assert_eq!(shell.run.child, None);
    }
    println!("CHILD-OK");
}

/// 開けない出力先なら、起動せずに終了値 1。
#[test]
fn unopenable_output_does_not_start_the_runner() {
    let name = "unopenable_output_does_not_start_the_runner";
    if !in_child_at(
        module_path!(),
        name,
        "no-output",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    std::fs::create_dir("out").unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    let command = words(&["/bin/sh", "-c", "echo > started"]);
    assert_eq!(timed(&mut shell, "60", &command).unwrap(), 1);
    assert!(!std::path::Path::new("started").exists());
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "implement-agent.sh: line 996: out: Is a directory\n"
    );
    println!("CHILD-OK");
}

/// 道 2 の期限: 1 秒の待ちを期限の回数だけ行い、TERM → 5 秒 → KILL で止めて 124。
#[test]
fn road_two_counts_the_waits_and_stops_the_group() {
    let name = "road_two_counts_the_waits_and_stops_the_group";
    if !in_child_at(
        module_path!(),
        name,
        "road-2-limit",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let (mut shell, _, _guard) = shell_with(None);
    let waits = record_waits(&mut shell);
    let begun = Instant::now();
    // 本体も孫も TERM を無視する。
    let command = words(&[
        "/bin/sh",
        "-c",
        "trap '' TERM; sleep 600 & echo $! > kin.tmp; mv kin.tmp kin; echo $$ > pid; wait",
    ]);
    assert_eq!(timed(&mut shell, "2", &command).unwrap(), 124);
    assert!(begun.elapsed() >= Duration::from_secs(7));
    let seconds: Vec<u32> = waits.borrow().iter().map(|(seconds, _)| *seconds).collect();
    assert_eq!(seconds, [1, 1, 5]);
    assert_eq!(shell.run.child, None);
    assert!(!alive(noted_pid("pid")), "本体が残った");
    let end = Instant::now() + Duration::from_secs(30);
    while alive(noted_pid("kin")) {
        assert!(Instant::now() < end, "孫が残った");
        std::thread::sleep(Duration::from_millis(20));
    }
    println!("CHILD-OK");
}

/// 1 秒の待ちは、代わりの子が終わるとすぐ戻る(待ちの区切りの時間を足さないので、遅れが積み重ならない)。子の眠りが
/// 何秒延びるか(Mac は 1 割ほど延びうる)には頼らず、子が終わった後の本体の動きだけを見る。
#[test]
fn ten_waits_do_not_add_up_delays() {
    let name = "ten_waits_do_not_add_up_delays";
    if !in_child_at(
        module_path!(),
        name,
        "ten-waits",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let (mut shell, _, _guard) = shell_with(None);
    let (mut extra, mut lasts) = (Vec::new(), Vec::new());
    for round in 0..10 {
        let worker = dev_workflow_platform::runner_process::start_nap(1).unwrap();
        let pid = worker.pid;
        // 子が終わった後に区切りへ入った回数と、最後に区切りへ入った時刻。
        let seen = Rc::new(RefCell::new((0u32, None)));
        let copy = seen.clone();
        shell.hook = Some(Box::new(move |point| {
            if point == "worker-after" {
                let mut seen = copy.borrow_mut();
                if seen.1.is_none() {
                    // 子が、区切りの中のどの時点で終わるかを、回ごとにずらす。
                    std::thread::sleep(Duration::from_millis(5 * round));
                }
                seen.0 += u32::from(dev_workflow_platform::runner_process::has_ended(pid));
                seen.1 = Some(Instant::now());
            }
            None
        }));
        let status = wait_worker(&mut shell, &worker, Wait::Foreground).unwrap();
        assert_eq!(status.code(), Some(0));
        let (after, last) = *seen.borrow();
        extra.push(after);
        lasts.push(last.unwrap().elapsed());
    }
    // 区切りが切れてから入り直すまでの間に終わった子は、1 回だけ数に入る。毎回そうなるのは、子の終わりで起きていないとき。
    assert!(extra.iter().all(|count| *count <= 1), "{extra:?}");
    assert!(extra.contains(&0), "{extra:?}");
    // 最後の区切りは、途中で切り上がる。どの回も丸 1 区切りかかるのは、時間が切れるまで待っているとき。
    assert!(lasts.iter().any(|last| *last < runner::TICK), "{lasts:?}");
    println!("CHILD-OK");
}

/// 子が、待ちに入る直前(印を見た直後)に終わっていても、待ち続けない。
#[test]
fn a_child_that_ended_just_before_the_wait_is_noticed() {
    let name = "a_child_that_ended_just_before_the_wait_is_noticed";
    if !in_child_at(module_path!(), name, "ended", std::path::Path::to_path_buf) {
        return;
    }
    for at in ["worker-before", "worker-after"] {
        let (mut shell, _, _guard) = shell_with(None);
        let worker = dev_workflow_platform::runner_process::start_nap(0).unwrap();
        let pid = worker.pid;
        let count = Rc::new(RefCell::new(0u32));
        let copy = count.clone();
        shell.hook = Some(Box::new(move |point| {
            if point == at {
                let end = Instant::now() + Duration::from_secs(60);
                while !dev_workflow_platform::runner_process::has_ended(pid) {
                    assert!(Instant::now() < end);
                    std::thread::sleep(Duration::from_millis(1));
                }
                *copy.borrow_mut() += 1;
            }
            None
        }));
        let status = wait_worker(&mut shell, &worker, Wait::Foreground).unwrap();
        assert_eq!(status.code(), Some(0));
        assert_eq!(*count.borrow(), 1, "{at}");
    }
    println!("CHILD-OK");
}

/// 起動の直後・印を見る直前・直後に届いた信号で、走っている子を止めてから中止の処理をする。
#[test]
fn a_signal_near_the_wait_stops_the_runner() {
    let name = "a_signal_near_the_wait_stops_the_runner";
    if !in_child_at(
        module_path!(),
        name,
        "signal-wait",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let here = std::env::current_dir().unwrap();
    std::fs::create_dir("bin").unwrap();
    // 道 1 の `timeout` の代わり: 確かめには成功し、後は命令をそのまま起動する。
    std::fs::write(
        "bin/timeout",
        "#!/bin/sh\n[ \"$2\" = 1 ] && exit 0\nshift 3\nexec \"$@\"\n",
    )
    .unwrap();
    set_mode(&here.join("bin/timeout"), 0o755);
    let path = [here.join("bin").to_str().unwrap(), ":/usr/bin:/bin"].concat();
    for (road, at, signal, code) in [
        (1, "run-started", os::SIGTERM, 143),
        (1, "wait-before", os::SIGHUP, 129),
        (1, "wait-after", os::SIGINT, 130),
        (2, "run-started", os::SIGTERM, 143),
    ] {
        let _ = std::fs::remove_file("pid");
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        if road == 1 {
            shell.world = World::new(vec![[b"PATH=", path.as_bytes()].concat()]);
            assert_eq!(runner::find_tool(&mut shell).unwrap(), b"timeout");
        }
        let waits = record_waits(&mut shell);
        let mut sent = false;
        shell.hook = Some(Box::new(move |point| {
            (point == at && !std::mem::replace(&mut sent, true)).then(|| {
                noted_pid("pid");
                signal
            })
        }));
        let command = words(&["/bin/sh", "-c", "echo $$ > pid; exec sleep 600"]);
        assert_eq!(
            timed(&mut shell, "60", &command),
            Err(Exit::Code(code)),
            "{road} {at}"
        );
        // 旧版と同じく回収はしないので、終わったかで見る。
        assert!(
            dev_workflow_platform::runner_process::has_ended(noted_pid("pid")),
            "{road} {at}: ランナーが残った"
        );
        assert_eq!(shell.run.child, None);
        assert_eq!(waits.borrow().last().map(|(seconds, _)| *seconds), Some(5));
        let text = String::from_utf8(written(&out, 2)).unwrap();
        let text = [
            text,
            String::from_utf8(written(&out, stdio::RUN_ERR_FD)).unwrap(),
        ]
        .concat();
        assert!(text.contains("ERROR [aborted] "), "{road} {at}: {text}");
        os::clear_all_pending();
    }
    println!("CHILD-OK");
}

/// 罠のある信号は、前面の子(1 秒の待ち)が終わるまで効かない。
#[test]
fn a_trapped_signal_waits_for_the_foreground_child() {
    let name = "a_trapped_signal_waits_for_the_foreground_child";
    if !in_child_at(
        module_path!(),
        name,
        "foreground",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let (mut shell, _, _guard) = shell_with(None);
    shell.set_signal_traps();
    let begun = Instant::now();
    let worker = dev_workflow_platform::runner_process::start_nap(1).unwrap();
    let mut sent = false;
    shell.hook = Some(Box::new(move |point| {
        (point == "worker-after" && !std::mem::replace(&mut sent, true)).then_some(os::SIGTERM)
    }));
    let status = wait_worker(&mut shell, &worker, Wait::Foreground).unwrap();
    assert_eq!(status.code(), Some(0));
    assert!(begun.elapsed() >= Duration::from_millis(900));
    shell.hook = None;
    assert_eq!(shell.checkpoint(), Err(Exit::Code(143)));
    os::clear_all_pending();
    println!("CHILD-OK");
}

/// 起動時に止められた(block された)信号は、送られても届かず、待ちは子の終わりまで戻らない(背景の子と、代わりの子)。
#[test]
fn a_blocked_signal_does_not_end_the_waits() {
    let name = "a_blocked_signal_does_not_end_the_waits";
    if std::env::var(CHILD).as_deref() != Ok(name) {
        // 止めは起動の前に置く(試験の枠組みのスレッドも受け継ぐ)。
        let dir = tempdir("blocked");
        let output = std::process::Command::new("perl")
            .args([
                "-e",
                "use POSIX; sigprocmask(SIG_BLOCK, POSIX::SigSet->new(SIGTERM)) or die; exec @ARGV or die",
            ])
            .arg(std::env::current_exe().unwrap())
            .args([
                &format!("implement_agent::tests::run::{name}"),
                "--exact",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, name)
            .current_dir(&dir)
            .output()
            .unwrap();
        std::fs::remove_dir_all(dir).unwrap();
        let text = String::from_utf8_lossy(&output.stdout);
        assert!(
            output.status.success() && text.contains("CHILD-OK"),
            "{text}\n{}",
            String::from_utf8_lossy(&output.stderr)
        );
        return;
    }
    // 子の中なので、スレッドの数の用意だけをして真を返す。
    assert!(in_child_at(
        module_path!(),
        name,
        "blocked",
        std::path::Path::to_path_buf
    ));
    let (mut shell, _, _guard) = shell_with(None);
    os::install_recorder(os::SIGTERM).unwrap();
    shell.set_signal_traps();
    let sent = Rc::new(RefCell::new(Vec::new()));
    let copy = sent.clone();
    // 待ちの中の、信号を見た直後に、本物の TERM を自分へ送る(それぞれの待ちで 1 回)。
    shell.hook = Some(Box::new(move |point| {
        let mut sent = copy.borrow_mut();
        let known = ["wait-after", "worker-after"]
            .into_iter()
            .find(|name| *name == point);
        if let Some(point) = known.filter(|name| !sent.contains(name)) {
            let me = std::process::id().to_string();
            let done = std::process::Command::new("kill")
                .args(["-TERM", &me])
                .status()
                .unwrap();
            assert!(done.success());
            sent.push(point);
        }
        None
    }));

    std::fs::write("tool", "#!/bin/sh\nsleep 1\nexit 4\n").unwrap();
    set_mode(std::path::Path::new("tool"), 0o755);
    let here = std::env::current_dir().unwrap();
    shell.run.tool = Some(runner::Tool {
        name: b"timeout",
        path: bytes(&here.join("tool")),
        recheck: false,
    });
    let begun = Instant::now();
    assert_eq!(timed(&mut shell, "60", &words(&["true"])), Ok(4));
    assert!(begun.elapsed() >= Duration::from_secs(1));

    let begun = Instant::now();
    let worker = dev_workflow_platform::runner_process::start_nap(1).unwrap();
    let status = wait_worker(&mut shell, &worker, Wait::Foreground).unwrap();
    assert_eq!(status.code(), Some(0));
    assert!(begun.elapsed() >= Duration::from_millis(900));

    assert_eq!(sent.borrow().len(), 2);
    assert_eq!(os::pending(), 0);
    assert_eq!(shell.checkpoint(), Ok(()));
    println!("CHILD-OK");
}

/// 想定外の失敗(ERR の罠)でも、走っている子を止める。
#[test]
fn an_unexpected_failure_stops_the_runner() {
    let name = "an_unexpected_failure_stops_the_runner";
    if !in_child_at(module_path!(), name, "on-err", std::path::Path::to_path_buf) {
        return;
    }
    use std::os::unix::process::CommandExt;
    let mut child = std::process::Command::new("/bin/sh")
        .args(["-c", "sleep 600 & wait"])
        .process_group(0)
        .spawn()
        .unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    shell.run.child = Some(i32::try_from(child.id()).unwrap());
    assert_eq!(shell.fail(1, 996), Exit::Code(20));
    assert_eq!(shell.run.child, None);
    let status = child.wait().unwrap();
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(os::SIGTERM)
    );
    let text = String::from_utf8(written(&out, 2)).unwrap();
    assert!(text.starts_with("ERROR [internal] "), "{text}");
    println!("CHILD-OK");
}

/// 受け継いだ `LINENO` は、bash が環境を最後に作り直した行になる(測定: 受け継いだ名前の代入の有無で変わる)。
#[test]
fn exported_line_numbers_follow_the_last_rebuild() {
    for (names, want) in [
        (&["LINENO"][..], 354),
        (&["LINENO", "PHYS_PWD"], 445),
        (&["LINENO", "TMPL"], 446),
        (&["LINENO", "WRITE_FLAG"], 447),
        (&["LINENO", "PROBE_FLAG"], 473),
        (&["LINENO", "TIMEOUT_BIN"], 473),
        (&["LINENO", "CWD"], 354),
    ] {
        let (mut shell, _, _guard) = shell_with(None);
        let raw = names.iter().map(|n| [n.as_bytes(), b"=1"].concat());
        shell.world = World::new(raw.collect());
        shell.world.args.runner = b"codex".to_vec();
        let mut context = Context::new(&shell.world);
        shell.world.place.logical.cwd = Some(b"/".to_vec());
        common_state::log_file(&mut shell, &mut context).unwrap();
        shell.world.args.dry_run = true;
        state::default_table(&mut shell, &mut context).unwrap();
        // `--dry-run` では道具の確かめを流さないので、確かめの行で作り直したときの値を見る。
        assert_eq!(shell.world.rebuild_environment(473), want, "{names:?}");
    }
}

/// ヘルプ照合の `grep` が信号で死んだときの知らせの行は、1 回目が 967 行・2 回目が 949 行(基準の容器の bash 5.2.21 で
/// 測った値。フラグ名の照合でも値の照合でも同じ)。
#[test]
fn a_killed_help_grep_is_noticed_on_the_measured_lines() {
    let dir = tempdir("help-grep-notice");
    let tool = dir.join("grep");
    std::fs::write(
        &tool,
        "#!/bin/sh\ncase \"$3\" in \"$DIES\") kill -KILL $$ ;; esac\n",
    )
    .unwrap();
    set_mode(&tool, 0o755);
    // 語の隣に ASCII でない字があるので、本物の道具に任せる。
    let help = dir.join("help.txt");
    std::fs::write(&help, "あ--sandbox あworkspace-write\n").unwrap();
    for (dies, command) in [
        ("--sandbox", "$WRITE_NAME"),
        ("workspace-write", "$WRITE_VALUE"),
    ] {
        for (line, shown) in [(946, 967), (957, 949)] {
            let (mut shell, out, _guard) = shell_with(None);
            shell.world = World::new(vec![
                [b"PATH=", bytes(&dir).as_slice()].concat(),
                format!("DIES={dies}").into_bytes(),
            ]);
            let mut context = Context::new(&shell.world);
            context.shape.write_name = b"--sandbox".to_vec();
            context.shape.write_value = b"workspace-write".to_vec();
            let found = flag_in_help(&mut shell, &context, line, &bytes(&help));
            assert_eq!(found, Ok(false));
            let text = String::from_utf8(written(&out, 2)).unwrap();
            let start = format!("implement-agent.sh: line {shown}: ");
            let end = format!(
                " Killed                  grep -qw -- \"{command}\" \"$HELP_OUT\" 2> /dev/null\n"
            );
            assert!(text.starts_with(&start) && text.ends_with(&end), "{text}");
            assert_eq!(text.lines().count(), 1, "{text}");
        }
    }
    std::fs::remove_dir_all(dir).unwrap();
}

/// プロンプトを読む道具を起動したときは、その終わり方が終了値になる(測定: `wc` が KILL で死ぬと 137)。0 で終わっても、
/// 本体の読み取りは失敗しているので、成功にはしない。
#[test]
fn a_started_reader_gives_its_own_status() {
    for (script, want) in [
        ("kill -TERM $$", 143),
        ("kill -KILL $$", 137),
        ("kill -XFSZ $$", 153),
        ("exit 3", 3),
        ("exit 1", 1),
        ("exit 0", 1),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.world = World::new(vec![b"PATH=/usr/bin:/bin".to_vec()]);
        let status = execute::finish(
            &mut shell,
            sites::PROMPT_RAW_BYTES,
            b"p.md",
            output::End::Read(21, None),
            true,
            &[b"sh", b"-c", script.as_bytes()],
            &|_, _| Err(locale::NeedTool),
        );
        assert_eq!(status, Ok(want), "{script}");
        // コマンド置換の中の道具なので、知らせの行は出ない。
        assert_eq!(written(&out, 2), b"", "{script}");
    }
}

/// stdout への書き込みの間に起きること: 1 回目に本体へ信号が届き、`cat` が大きさの上限で死ぬ。
struct Limited {
    out: Written,
    signal: i32,
    /// 1 回目の `cat` も上限で死ぬか。
    first_dies: bool,
    count: usize,
}

impl Io for Limited {
    fn attach_log(&mut self, _fd: std::os::fd::OwnedFd) {}

    fn write(&mut self, fd: i32, data: &[u8]) -> std::io::Result<usize> {
        if fd == 1 {
            self.count += 1;
            if self.count == 1 {
                os::simulate_signal(self.signal);
            }
            if self.count > 1 || self.first_dies {
                os::simulate_signal(os::SIGXFSZ);
                return Err(std::io::Error::from_raw_os_error(27));
            }
        }
        self.out.borrow_mut().push((fd, data.to_vec()));
        Ok(data.len())
    }

    fn blksize(&mut self, _fd: i32) -> Option<i64> {
        Some(4096)
    }
}

/// 前面の `cat` の間に INT が届くと、その `cat` の知らせの行も、中止の処理の `cat` の知らせの行も出ない。TERM と HUP では
/// 出る(どちらも基準の容器で測った)。
#[test]
fn an_int_during_cat_silences_the_notices() {
    let name = "an_int_during_cat_silences_the_notices";
    if !in_child_at(
        module_path!(),
        name,
        "silent-cat",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    std::fs::write("raw.txt", "RAWX\n").unwrap();
    for (signal, code) in [(os::SIGINT, 130), (os::SIGTERM, 143), (os::SIGHUP, 129)] {
        for first_dies in [true, false] {
            let (mut shell, out, _guard) = shell_with(None);
            shell.io = Box::new(Limited {
                out: out.clone(),
                signal,
                first_dies,
                count: 0,
            });
            shell.set_signal_traps();
            shell.outputs.raw_out = b"raw.txt".to_vec();
            let ended = output::cat(
                &mut shell,
                &output::Cat {
                    path: b"raw.txt",
                    to: 1,
                    quiet: false,
                    line: 1054,
                    notice: sites::OUT_CAT_OK_NOTICE,
                    point: None,
                },
            );
            assert_eq!(ended, Err(Exit::Code(code)));
            let text = String::from_utf8(written(&out, 2)).unwrap();
            let lines: Vec<&str> = text
                .lines()
                .filter(|line| line.starts_with("implement-agent.sh: line "))
                .collect();
            let mut want = Vec::new();
            if signal != os::SIGINT {
                if first_dies {
                    want.push("implement-agent.sh: line 1054: ");
                }
                want.push("implement-agent.sh: line 496: ");
            }
            assert_eq!(lines.len(), want.len(), "{text}");
            for (line, start) in lines.iter().zip(want) {
                assert!(line.starts_with(start), "{line}");
                // 罠の中の行の字面は、罠の前に最後に動いた命令。
                assert!(
                    line.ends_with("File size limit exceededcat \"$RAW_OUT\""),
                    "{line}"
                );
            }
            assert!(text.contains("ERROR [aborted] "), "{text}");
            os::clear_all_pending();
        }
    }
    println!("CHILD-OK");
}

/// 道 2 の 1 秒の待ちの間の INT でも、この後の知らせの行は出ない(基準の容器で測った)。
#[test]
fn an_int_during_a_foreground_wait_is_remembered() {
    let killed = launch::Status {
        pid: 20,
        status: os::ChildStatus::Signaled(9, false),
        stdout: Vec::new(),
    };
    for (signal, silent) in [(os::SIGINT, true), (os::SIGTERM, false)] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        os::simulate_signal(signal);
        runner::notify_waited(&mut shell, 568, &killed, b"sleep 1");
        os::clear_all_pending();
        runner::notify_waited(&mut shell, 496, &killed, b"x");
        // 後始末の `rm` の行も、同じ印で決まる。
        shell.tool_died(os::SIGXFSZ);
        assert_eq!(shell.silent, silent);
        assert_eq!(written(&out, 2).is_empty(), silent);
    }
}

/// ヘルプ照合の `grep` を待つ間に INT が届くと、死んだ `grep` の知らせの行は出ない。TERM では出る(測定)。
#[test]
fn an_int_during_the_help_grep_drops_its_notice() {
    let name = "an_int_during_the_help_grep_drops_its_notice";
    if !in_child_at(
        module_path!(),
        name,
        "grep-int",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    std::fs::write("grep", "#!/bin/sh\nkill -KILL $$\n").unwrap();
    set_mode(std::path::Path::new("grep"), 0o755);
    std::fs::write("help.txt", "あ--sandbox\n").unwrap();
    for (signal, code, count) in [(os::SIGINT, 130, 0), (os::SIGTERM, 143, 1)] {
        let (mut shell, out, _guard) = shell_with(None);
        let here = std::env::current_dir().unwrap();
        shell.world = World::new(vec![[b"PATH=", bytes(&here).as_slice()].concat()]);
        shell.set_signal_traps();
        let mut context = Context::new(&shell.world);
        context.shape.write_name = b"--sandbox".to_vec();
        context.shape.write_value = b"x".to_vec();
        os::simulate_signal(signal);
        let ended = flag_in_help(&mut shell, &context, 946, b"help.txt");
        assert_eq!(ended, Err(Exit::Code(code)));
        os::clear_all_pending();
        let text = String::from_utf8(written(&out, 2)).unwrap();
        assert_eq!(text.matches(": line 967: ").count(), count, "{text}");
        assert!(text.contains("ERROR [aborted] "), "{text}");
    }
    println!("CHILD-OK");
}

fn group_leader(script: &str) -> std::process::Child {
    use std::os::unix::process::CommandExt;
    std::process::Command::new("/bin/sh")
        .args(["-c", script])
        .process_group(0)
        .spawn()
        .unwrap()
}

/// 中止の処理で止めた子の知らせの行(478 行)は、TERM のほかの信号で死んだときだけ出る。道 1・道 2 で字面が違い、
/// 道 2 の待ちの INT の後は出ない(道 1・道 2 × INT・TERM・HUP を基準の容器で測った)。
#[test]
fn a_stopped_runner_is_noticed_like_bash() {
    const TOOL: &str = "\"$TIMEOUT_BIN\" -k \"$KILL_GRACE\" \"$rt_secs\" \"$@\" 7>&- 8>&- 9>&-";
    const DIRECT: &str = "\"$@\" 7>&- 8>&- 9>&-";
    for (script, said) in [
        ("kill -KILL $$", Some("Killed")),
        ("kill -ALRM $$", Some("Alarm clock")),
        ("kill -TERM $$", None),
        ("exit 3", None),
        ("exit 0", None),
    ] {
        for road in [1, 2] {
            for silent in [false, true] {
                let mut child = group_leader(script);
                let pid = i32::try_from(child.id()).unwrap();
                let (mut shell, out, _guard) = shell_with(None);
                shell.silent = silent;
                shell.run.tool = (road == 1).then(|| runner::Tool {
                    name: b"timeout",
                    path: b"/usr/bin/timeout".to_vec(),
                    recheck: false,
                });
                runner::notify_stopped(&mut shell, pid);
                let text = String::from_utf8(written(&out, 2)).unwrap();
                let want = said.filter(|_| !silent).map_or(String::new(), |said| {
                    let command = if road == 1 { TOOL } else { DIRECT };
                    format!("implement-agent.sh: line 478: {pid:5} {said:<24}{command}\n")
                });
                assert_eq!(text, want, "{script} {road} {silent}");
                // 読むだけで、回収はしていない。
                assert!(child.wait().is_ok());
            }
        }
    }
}

/// TERM を無視するランナーは、中止の処理の 5 秒の後の KILL で止まり、知らせの行は「中止」の行より先に出る。
#[test]
fn an_abort_kills_a_stubborn_runner_and_notices_it() {
    let name = "an_abort_kills_a_stubborn_runner_and_notices_it";
    if !in_child_at(
        module_path!(),
        name,
        "stubborn",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    let mut child = group_leader("trap '' TERM; : >ready; while :; do sleep 1; done");
    while !std::path::Path::new("ready").exists() {
        std::thread::sleep(Duration::from_millis(5));
    }
    let pid = i32::try_from(child.id()).unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    shell.set_signal_traps();
    shell.run.child = Some(pid);
    let begun = Instant::now();
    assert_eq!(shell.on_signal(os::SIGTERM), Exit::Code(143));
    assert!(begun.elapsed() >= Duration::from_secs(5));
    let status = child.wait().unwrap();
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(9)
    );
    let text = String::from_utf8(written(&out, 2)).unwrap();
    let start = format!("implement-agent.sh: line 478: {pid:5} Killed ");
    assert!(text.starts_with(&start), "{text}");
    assert_eq!(text.lines().count(), 2, "{text}");
    println!("CHILD-OK");
}

/// ヘルプ照合の手前で信号を受けたら、中止の処理(#565 の境界の印のテストの続き)。
#[test]
fn a_signal_before_the_help_check_is_an_abort() {
    let name = "a_signal_before_the_help_check_is_an_abort";
    if !in_child_at(
        module_path!(),
        name,
        "boundary",
        std::path::Path::to_path_buf,
    ) {
        return;
    }
    for (signal, code) in [(os::SIGTERM, 143), (os::SIGHUP, 129), (os::SIGINT, 130)] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        shell.hook = Some(Box::new(move |point| {
            (point == shell::Point::Boundary.name()).then_some(signal)
        }));
        assert_eq!(
            shell.stop_point(shell::Point::Boundary, false),
            Err(Exit::Code(code))
        );
        let text = String::from_utf8(written(&out, 2)).unwrap();
        assert!(text.starts_with("ERROR [aborted] "), "{text}");
        assert!(!text.contains("boundary"), "{text}");
        os::clear_all_pending();
    }
    println!("CHILD-OK");
}
