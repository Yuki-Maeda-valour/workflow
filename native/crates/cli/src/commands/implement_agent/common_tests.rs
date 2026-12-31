//! 両側の単体テストの補助と、両側で同じテスト。`implement_agent` と `review_agent` で 1 回ずつコンパイルする。
//! 側ごとに違う値と動きは、各側の `tests.rs` から読む。
use super::log_place;
use super::shell::{Exit, Phase, Shell};
use super::stdio::Io;
use super::tests::{CHILD, OLD, REPLACED_FIRST, TEMPORARY, head_context, ready, size_of_prompt};
use super::{World, common_record, common_state, record, sites};
use dev_workflow_platform::implement_agent as os;
use std::cell::RefCell;
use std::path::{Path, PathBuf};
use std::rc::Rc;

/// 受けた信号の印はプロセスの全体で1つなので、Shell を使う単体テストは1つずつ流す。
static SIGNALS: std::sync::Mutex<()> = std::sync::Mutex::new(());

pub(super) fn lock() -> std::sync::MutexGuard<'static, ()> {
    let guard = SIGNALS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    os::clear_all_pending();
    guard
}

/// 書き込みを覚える偽の書き先。`fail` は (fd, 何回目の write から失敗するか, errno)。`raise` は、書くたびに
/// 受けたことにする信号。
#[derive(Default)]
pub(super) struct Capture {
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

pub(super) type Written = Rc<RefCell<Vec<(i32, Vec<u8>)>>>;

pub(super) fn shell_with(
    fail: Option<(i32, usize, i32)>,
) -> (Shell, Written, std::sync::MutexGuard<'static, ()>) {
    shell_raising(fail, None)
}

pub(super) fn shell_raising(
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

pub(super) fn written(out: &Rc<RefCell<Vec<(i32, Vec<u8>)>>>, fd: i32) -> Vec<u8> {
    out.borrow()
        .iter()
        .filter(|(f, _)| *f == fd)
        .flat_map(|(_, d)| d.clone())
        .collect()
}

/// 作業フォルダ。Mac の getcwd の子は、スレッドが 1 つのときだけ作られる。テストの枠組みのスレッドは数えない
/// ことにする(このテストのスレッドだけに効く)。
pub(super) fn tempdir(label: &str) -> PathBuf {
    os::test_threads::pretend(Some(1));
    let base = std::env::temp_dir().canonicalize().unwrap();
    let dir = base.join(format!("{TEMPORARY}-{label}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// `in_child` と同じ。作業フォルダは親だけが作り、子が終わったら消す(子は自分の cwd から知る)。`prepare` は、中の用意を
/// して、子の cwd を返す。
pub(super) fn in_child_at(
    module: &str,
    name: &str,
    label: &str,
    prepare: impl FnOnce(&Path) -> PathBuf,
) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        os::test_threads::pretend(Some(1));
        return true;
    }
    let dir = tempdir(label);
    let inside = in_child(module, name, Some(&prepare(&dir)));
    std::fs::remove_dir_all(dir).unwrap();
    inside
}

/// プロセスの umask・cwd に触れるテストを、cwd を `dir` にした子のテスト実行物の中で流す。子の中なら真。
/// `module` には、呼ぶテストが `module_path!()` を渡す(始めの crate の名前は、ここで除く)。
fn in_child(module: &str, name: &str, dir: Option<&Path>) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        return true;
    }
    let (_, module) = module.split_once("::").unwrap();
    let mut command = std::process::Command::new(std::env::current_exe().unwrap());
    if let Some(dir) = dir {
        command.current_dir(dir);
    }
    let output = command
        .env(CHILD, name)
        .args([
            format!("{module}::{name}").as_str(),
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

fn mode(path: &Path) -> u32 {
    use std::os::unix::fs::MetadataExt;
    std::fs::symlink_metadata(path).unwrap().mode() & 0o7777
}

pub(super) fn set_mode(path: &Path, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

pub(super) fn bytes(path: &Path) -> Vec<u8> {
    path.as_os_str().as_encoded_bytes().to_vec()
}

/// ログの置き場を開くところまでの準備(起動時の cwd は、今のフォルダ)。その cwd を返す。
pub(super) fn ready_shell(shell: &mut Shell) -> Vec<u8> {
    shell.set_signal_traps();
    let cwd = bytes(&std::env::current_dir().unwrap());
    shell.world.args.runner = b"codex".to_vec();
    shell.world.args.cwd.clone_from(&cwd);
    shell.world.args.prompt_file = b"p.md".to_vec();
    shell.world.place.pwd = Some(cwd.clone());
    shell.world.place.logical.cwd = Some(cwd.clone());
    cwd
}

/// `closed` を、字は同じで別のフォルダ(中身は `st/keep` と `f`)に差し替える。元のフォルダの新しい場所を返す。
pub(super) fn swap(place: &Path, mode: u32) -> PathBuf {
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

/// 書き手(別のスレッド)が閉じる時点をずらしながら、`read` で FIFO を終わりまで繰り返し読む(#599)。`read` だけで待つと、
/// macOS ではまれに止まる(#589)。止まったら、見張りが何回目かを書いて、このプロセスを不合格で終わらせる。
/// `in_child_at` の子の中で呼ぶ(ほかのテストの子が、FIFO の端を受け継がないように)。`data` が書く中身を決め、`read` は、
/// 開いて読んで確かめて閉じる。
pub(super) fn read_many_fifos(data: fn(u64) -> Vec<u8>, mut read: impl FnMut(&Path, u64)) {
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{Duration, Instant};
    static TURN: AtomicU64 = AtomicU64::new(0);
    let rounds = std::env::var("R4X_FIFO_ROUNDS").map_or(20_000, |text| text.parse().unwrap());
    let fifo = Path::new("fifo");
    dev_workflow_platform::implement_guard::make_fifo(b"fifo", 0o600).unwrap();
    let writer = std::thread::spawn(move || {
        for round in 0..rounds {
            let mut file = std::fs::OpenOptions::new().write(true).open(fifo).unwrap();
            std::io::Write::write_all(&mut file, &data(round)).unwrap();
            let start = Instant::now();
            while start.elapsed() < Duration::from_nanos((round * 7919) % 30_000) {}
            drop(file);
            // 読み手がこの回の FIFO を閉じるまで、次を開かない。
            while TURN.load(Ordering::SeqCst) <= round {
                std::thread::yield_now();
            }
        }
    });
    std::thread::spawn(|| {
        let mut last = u64::MAX;
        loop {
            let turn = TURN.load(Ordering::SeqCst);
            if turn == last {
                // テストの出力の取り込みを通さずに書く。
                let text = format!("FIFO を待ったまま止まった({turn} 回目)\n");
                let _ = std::io::Write::write_all(&mut std::io::stderr(), text.as_bytes());
                std::process::exit(101);
            }
            last = turn;
            std::thread::sleep(Duration::from_secs(30));
        }
    });
    for round in 0..rounds {
        read(fifo, round);
        TURN.store(round + 1, Ordering::SeqCst);
    }
    writer.join().unwrap();
    println!("CHILD-OK");
}

/// 書く中身: 何も書かない形と、短い中身(500 回に 1 回は、FIFO に入りきらない量)。
pub(super) fn no_data(_round: u64) -> Vec<u8> {
    Vec::new()
}

pub(super) fn some_data(round: u64) -> Vec<u8> {
    vec![b'a'; if round % 500 == 499 { 200_000 } else { 13 }]
}

/// 2 つの項目(見出しと訳)を持つ小さな `.mo` を組む。
pub(super) fn mo(charset: &str, pairs: &[(&[u8], &[u8])]) -> Vec<u8> {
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

/// 遷移の無い版 2 の TZif。types は (差の秒, 夏時間か, 略称の位置)。
#[cfg(not(target_os = "macos"))]
pub(super) fn tzif(types: &[(i32, u8, u8)], names: &[u8], footer: &str) -> Vec<u8> {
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
fn mkdir_parents_modes_follow_gnu() {
    // 途中の階層は u+wx が残り、最後の階層だけが umask のとおりになる(GNU の mkdir -p)。
    if !in_child(module_path!(), "mkdir_parents_modes_follow_gnu", None) {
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
        let made = common_state::mkdir_parents(&mut shell, &bytes(&base.join("b/./c//")));
        assert_eq!(os::replace_umask(0o022), umask, "umask が元に戻る");
        assert!(made);
        assert_eq!(mode(&base), middle, "{umask:o}");
        assert_eq!(mode(&base.join("b")), middle, "{umask:o}");
        set_mode(&base, 0o755);
        set_mode(&base.join("b"), 0o755);
        assert_eq!(mode(&base.join("b/c")), last, "{umask:o}");
        set_mode(&base.join("b/c"), 0o755);
        // 既にあるフォルダは成功し、mode を変えない。
        assert!(common_state::mkdir_parents(
            &mut shell,
            &bytes(&base.join("b/c"))
        ));
    }
    std::fs::write(dir.join("f"), b"x").unwrap();
    assert!(!common_state::mkdir_parents(
        &mut shell,
        &bytes(&dir.join("f"))
    ));
    assert!(!common_state::mkdir_parents(
        &mut shell,
        &bytes(&dir.join("f/x"))
    ));
    std::fs::remove_dir_all(dir).unwrap();
    println!("CHILD-OK");
}

#[test]
fn link_placed_on_a_folder_just_made_is_not_followed() {
    // 旧版をこの隙間(作った直後から、そこへ下るまで)で止める手段が無いので、差し込み点で差し替える。
    let name = "link_placed_on_a_folder_just_made_is_not_followed";
    if !in_child_at(module_path!(), name, "mkdir-gap", |dir| dir.to_path_buf()) {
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
                if point == "mkdir-gap" && !done && Path::new(made).is_dir() {
                    done = true;
                    std::fs::rename("new", "moved").unwrap();
                    std::os::unix::fs::symlink(&target, "new").unwrap();
                }
                None
            }));
            os::replace_umask(umask);
            let ok = common_state::mkdir_parents(&mut shell, &path);
            os::replace_umask(0o022);
            assert_eq!(ok, passes, "{umask:o} {made}");
            assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
            set_mode(Path::new("moved"), 0o755);
            assert_eq!(Path::new("moved/a/b").is_dir(), passes);
            std::fs::remove_file("new").unwrap();
            std::fs::remove_dir_all("moved").unwrap();
        }
    }
    // もとから在る階層のリンクは、旧版と同じく辿る。
    std::os::unix::fs::symlink("outside", "link").unwrap();
    let mut shell = Shell::new(Box::new(Capture::default()));
    assert!(common_state::mkdir_parents(&mut shell, b"link/x/y"));
    assert!(outside.join("x/y").is_dir());
    println!("CHILD-OK");
}

#[test]
fn unreadable_folder_swapped_while_making_folders_stops() {
    // `--log-file` の置き場(基点の外)の途中に、読めないフォルダがある。その中へ下る前に、上の階層を差し替える。
    let name = "unreadable_folder_swapped_while_making_folders_stops";
    if !in_child_at(module_path!(), name, "swap-mkdir", |dir| dir.to_path_buf()) {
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
    // `cd "$ORIG_PWD"` の先が、起動時とは別のフォルダ(パスの字は同じなので、次の行の照合は通る)。その後で
    // もう一度差し替える。Mac で読めないフォルダなら止まる。読めるフォルダと Linux は、旧版と同じく元の物を使う。
    let name = "folder_swapped_after_going_back_stops";
    if !in_child_at(module_path!(), name, "swap-back", |dir| dir.to_path_buf()) {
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
                let done = common_record::absolute_prompt(&mut shell);
                assert_eq!(
                    shell.world.args.prompt_file,
                    bytes(&work.join("p.md")),
                    "{label}"
                );
                done.err()
            }
            "read" => {
                shell.world.args.prompt_file = b"f".to_vec();
                size_of_prompt(&mut shell, &context)
            }
            "child" => {
                let argv = [b"mkdir".to_vec(), b"made".to_vec()];
                let done = common_state::launch_captured(&mut shell, 1, &argv, None);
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
fn missing_pin_function_stops_before_writing() {
    let name = "missing_pin_function_stops_before_writing";
    if !in_child_at(module_path!(), name, "missing", |dir| dir.to_path_buf()) {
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
fn replaced_folder_is_not_taken_for_a_missing_one() {
    // 移る先の差し替えに気付いたら、`real_dir` の「無い」や `cd` の失敗のまま先へ進まない(どの OS でも同じ形)。
    let name = "replaced_folder_is_not_taken_for_a_missing_one";
    if !in_child_at(module_path!(), name, "replaced", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let tail = "(検査の後に差し替えられたか、同じフォルダと確かめられない)\n";
    let internal = "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: ";
    let common = [
        ("prompt", 20, format!("{internal}{}{tail}", root.display())),
        (
            "log",
            2,
            format!(
                "ERROR [usage] --log-file の置き場 '{}/logs' を固定できない。置き場の経路が symlink か差し替えられた: /{tail}",
                root.display()
            ),
        ),
    ];
    // 片方の側にだけ在る道は、その側の `tests.rs` が足す。
    let first = REPLACED_FIRST
        .iter()
        .map(|(action, _)| (*action, 20, format!("{internal}/tmp{tail}")));
    for (action, code, want) in first.chain(common) {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Replaced);
        let ended = match action {
            "prompt" => common_record::absolute_prompt(&mut shell).err(),
            "log" => {
                context.log_dir = bytes(&root.join("logs"));
                context.log_name = b"x.md".to_vec();
                context.log_norm = bytes(&root.join("logs/x.md"));
                shell.world.args.log_file.clone_from(&context.log_norm);
                log_place::open(&mut shell, &context).err()
            }
            _ => REPLACED_FIRST
                .iter()
                .find(|(name, _)| *name == action)
                .and_then(|(_, run)| run(&mut shell, &mut context, &root)),
        };
        assert_eq!(ended, Some(Exit::Code(code)), "{action}");
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
        assert_eq!(std::fs::read_dir(".").unwrap().count(), 0, "何も作らない");
    }
    println!("CHILD-OK");
}

#[test]
fn stuck_cwd_stops_with_20_and_leaves_relative_state() {
    let name = "stuck_cwd_stops_with_20_and_leaves_relative_state";
    if !in_child_at(module_path!(), name, "stuck", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    // 成功して戻るとき(`cd "$ORIG_PWD"`)と、固定したまま終わるとき(EXIT の罠)。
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
    let text =
        |tz: &[u8]| String::from_utf8(common_record::date_text(Some(tz), None, NOW)).unwrap();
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
    let context = head_context(&shell.world);
    record::head(&mut shell, &context).unwrap();
    let log = String::from_utf8(written(&out, super::stdio::LOG_FD)).unwrap();
    assert_eq!(log.lines().nth(2), Some("- 実行日時: "));
    assert!(log.lines().nth(3).unwrap().starts_with("- ランナー: "));
    assert_eq!(written(&out, 2), "NOTE: ログ: \n".as_bytes());
    std::fs::remove_dir_all(dir).unwrap();
}
