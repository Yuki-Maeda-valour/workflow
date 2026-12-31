//! R4N(#546)専用の OS 部品。旧版 publish-guard.py(本家 CPython 3.10.11)と同じ OS の呼び出しを、1 回ずつ行う。
//!
//! - 単位 1: `os.path.isdir`(リンクを辿る `stat`)と、`shutil.get_terminal_size` が調べる標準出力の端末の幅。
//! - 単位 2: 旧 `subprocess.run`(Python 3.10)と同じ子の起動と待ち([`run`])。本体は R4G の
//!   `r4g::process::subprocess_run` の 1 つだけで、ここには薄い包みを置く(#615)。包みが決めるのは、起動の間の
//!   SIGINT を見ること(`StartInterrupt::Watch`)と、環境を辞書で渡すことの 2 つである。
//!   - 標準入力の本文・実行するパスと `argv[0]` を分けて渡す口(確かめの子のため)・時間の上限は、引数で本体へ渡す。
//!   - 割込み(SIGINT)の印は、呼出元が渡す関数で読む(R4N は R4U の印 1 つを使う)。
//! - 単位 5: PR の本文の読み込み(旧版の `read_body`)の、開く・`fstat`・`read` の 1 回ずつ。順と文は cli の `body.rs` が持つ。
//! - 書込みは platform の `check_links::write`(libc の `write` を 1 回)を使い、ここには置かない。
//!   検査入口だけが当てる故障の規則は、cli の側の包みが持つ。

/// `os.path.isdir(path)`(genericpath.py:39-45)。リンクを辿る `stat` が失敗すれば、理由を問わず偽。
/// 旧版の引数は NUL を含まないが、含むときも `os.stat` の `ValueError` と同じく偽になる。
pub fn is_dir(path: &[u8]) -> bool {
    use std::os::unix::ffi::OsStrExt;
    rustix::fs::stat(std::ffi::OsStr::from_bytes(path)).is_ok_and(|stat| {
        rustix::fs::FileType::from_raw_mode(stat.st_mode) == rustix::fs::FileType::Directory
    })
}

/// `os.get_terminal_size(1)`(`ioctl(1, TIOCGWINSZ)`)の列の数。端末でない・取れないときは None。
/// 0 はそのまま返す(本家 3.10.11 の `shutil.get_terminal_size` も 0 のまま使う)。
pub fn stdout_terminal_columns() -> Option<u16> {
    rustix::termios::tcgetwinsize(std::io::stdout())
        .ok()
        .map(|size| size.ws_col)
}

// ---------------------------------------------------------------- 子の起動(R4G の部品の薄い包み)

pub use crate::r4g::Errno;
pub use crate::r4g::process::{
    Completed, ExecFailure, ExecStage, PythonEnviron, RunError, SpawnError, TimeoutStage,
    ValueError, python_executable_list,
};
use crate::r4g::process::{Environment, StartInterrupt, Subprocess, subprocess_run};
#[cfg(not(target_os = "macos"))]
use rustix::fd::AsRawFd;
use rustix::fd::OwnedFd;
use std::time::Duration;

/// 旧 `subprocess.run` へ渡す内容。
pub struct ChildCommand<'a> {
    /// `args`。先頭が子の `argv[0]`。
    pub args: &'a [Vec<u8>],
    pub env: &'a PythonEnviron,
    /// 実行するファイル。None なら旧 `subprocess` と同じく `args[0]` を子の環境の `PATH` で探す
    /// (`/` を含めばそのまま)。Some ならそのパスだけを `execve` する(確かめの子。PATH を探さない)。
    pub executable: Option<&'a [u8]>,
    /// 標準入力の本文(`input=`)。None なら標準入力は `/dev/null`。
    pub input: Option<&'a [u8]>,
}

/// 旧 `subprocess.run(args, input=…, stdin=…, stdout=PIPE, stderr=PIPE, env=env, timeout=timeout)`
/// (`text=True` の復号は呼出元が行う。ここは生のバイト列を返す)。R4G の `subprocess_run` の薄い包み。
///
/// `timeout` が None なら旧版の `timeout=None` と同じく期限なしで待つ(確かめの子の中の origin の git)。
/// `interrupted` の決まりは `subprocess_run` と同じ。起動の間(起動の報告を待つ間と、exec が済んだ直後)にも呼び、
/// 真なら旧版の `with` に入る前の `KeyboardInterrupt` と同じく、子を止めず、待たず、回収せずに返す。
pub fn run(
    command: &ChildCommand<'_>,
    timeout: Option<Duration>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Completed, RunError> {
    subprocess_run(
        &Subprocess {
            args: command.args,
            env: Environment::Mapping(command.env),
            executable: command.executable,
            input: command.input,
            timeout,
            start_interrupt: StartInterrupt::Watch,
        },
        interrupted,
    )
}

// ---------------------------------------------------------------- 本文の読み込み(旧版の read_body の OS の呼び出し)

/// 本文の `os.fstat` のうち、旧版が見る値。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BodyStat {
    /// `stat.S_ISREG(st_mode)`。
    pub regular: bool,
    pub size: i128,
    pub mtime_ns: i128,
    pub ctime_ns: i128,
}

fn body_name(name: &[u8]) -> &std::ffi::OsStr {
    use std::os::unix::ffi::OsStrExt;
    std::ffi::OsStr::from_bytes(name)
}

/// 途中のフォルダの flags(`O_RDONLY|O_DIRECTORY|O_NOFOLLOW`。`O_CLOEXEC` は `os.open` が足す)。
fn body_directory_flags() -> rustix::fs::OFlags {
    use rustix::fs::OFlags;
    OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC
}

/// `os.open(directory, O_RDONLY|O_DIRECTORY|O_NOFOLLOW)`。`openat` を 1 回だけ呼ぶ(EINTR もそのまま返す)。
pub fn open_body_root(directory: &[u8]) -> Result<OwnedFd, Errno> {
    rustix::fs::open(
        body_name(directory),
        body_directory_flags(),
        rustix::fs::Mode::empty(),
    )
}

/// `os.open(part, O_RDONLY|O_DIRECTORY|O_NOFOLLOW, dir_fd=parent)`。
pub fn open_body_directory(parent: &OwnedFd, name: &[u8]) -> Result<OwnedFd, Errno> {
    rustix::fs::openat(
        parent,
        body_name(name),
        body_directory_flags(),
        rustix::fs::Mode::empty(),
    )
}

/// `os.open(leaf, O_RDONLY|O_NONBLOCK|O_NOFOLLOW, dir_fd=parent)`。
pub fn open_body_file(parent: &OwnedFd, name: &[u8]) -> Result<OwnedFd, Errno> {
    use rustix::fs::OFlags;
    rustix::fs::openat(
        parent,
        body_name(name),
        OFlags::RDONLY | OFlags::NONBLOCK | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        rustix::fs::Mode::empty(),
    )
}

/// 本文の `os.fstat`。
pub fn fstat_body(file: &OwnedFd) -> Result<BodyStat, Errno> {
    let stat = rustix::fs::fstat(file)?;
    let nanoseconds = |seconds: i128, rest: i128| seconds * 1_000_000_000 + rest;
    Ok(BodyStat {
        regular: rustix::fs::FileType::from_raw_mode(stat.st_mode)
            == rustix::fs::FileType::RegularFile,
        size: stat.st_size as i128,
        mtime_ns: nanoseconds(stat.st_mtime as i128, stat.st_mtime_nsec as i128),
        ctime_ns: nanoseconds(stat.st_ctime as i128, stat.st_ctime_nsec as i128),
    })
}

/// 本文の `os.read`(`read` を 1 回だけ呼ぶ。EINTR もそのまま返す)。
pub fn read_body(file: &OwnedFd, buffer: &mut [u8]) -> Result<usize, Errno> {
    rustix::io::read(file, buffer)
}

/// 開いている本文のファイルの末尾へ改行を 1 つ足す(検査入口の故障の規則 `read:change:N` だけが使う。
/// 旧版の側は `native/ci/r4n_fault_shim.c` の `append_newline`)。
pub fn append_newline_to_body(file: &OwnedFd) -> std::io::Result<()> {
    use std::io::Write;
    #[cfg(target_os = "macos")]
    let path = {
        use std::os::unix::ffi::OsStringExt;
        let path = rustix::fs::getpath(file).map_err(std::io::Error::from)?;
        std::path::PathBuf::from(std::ffi::OsString::from_vec(path.into_bytes()))
    };
    #[cfg(not(target_os = "macos"))]
    let path = std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd()))?;
    std::fs::OpenOptions::new()
        .append(true)
        .open(path)?
        .write_all(b"\n")
}

/// 自分を SIGSTOP で止める(検査入口の故障の規則 `read:pause:N` だけが使う。旧版の側は `raise(SIGSTOP)`)。
pub fn stop_self() {
    // SAFETY: 自分へ信号を送るだけで、メモリに触れない。
    unsafe {
        libc::raise(libc::SIGSTOP);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn is_dir_follows_links_and_treats_every_failure_as_false() {
        let base = std::env::temp_dir().join(format!("r4n-isdir-{}", std::process::id()));
        std::fs::create_dir_all(base.join("d")).unwrap();
        std::fs::write(base.join("f"), b"").unwrap();
        std::os::unix::fs::symlink(base.join("d"), base.join("link")).unwrap();
        std::os::unix::fs::symlink(base.join("none"), base.join("dangling")).unwrap();
        let path = |name: &str| {
            use std::os::unix::ffi::OsStrExt;
            base.join(name).as_os_str().as_bytes().to_vec()
        };
        assert!(is_dir(&path("d")));
        assert!(is_dir(&path("link")));
        assert!(!is_dir(&path("f")));
        assert!(!is_dir(&path("dangling")));
        assert!(!is_dir(&path("none")));
        assert!(!is_dir(b""));
        assert!(!is_dir(b"a\0b"));
        std::fs::remove_dir_all(&base).unwrap();
    }

    // ------------------------------------------------------------ 子の起動と待ち(旧 subprocess との照合)

    use crate::r4g::process::{TEST_CLOSE_PATH, TEST_LAST_CLOSE, returncode_of};
    use std::os::unix::fs::PermissionsExt;
    use std::path::{Path, PathBuf};
    use std::process::Command;
    use std::time::Instant;

    /// `select.PIPE_BUF`(旧 `_communicate` が 1 回に書く本文の大きさ)。
    const PIPE_BUF: usize = libc::PIPE_BUF;

    struct Tree(PathBuf);
    impl Tree {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4n-process-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir(&path).unwrap();
            Self(path.canonicalize().unwrap())
        }
        fn file(&self, name: &str, body: &[u8], mode: u32) -> PathBuf {
            let path = self.0.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, body).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
            path
        }
    }
    impl Drop for Tree {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// テストを動かしている PATH の python3(CI では比較用の本家 3.10.11)。
    fn python3() -> PathBuf {
        let path = std::env::var_os("PATH").unwrap_or_default();
        std::env::split_paths(&path)
            .map(|dir| dir.join("python3"))
            .find(|candidate| candidate.is_file())
            .expect("PATH に python3 が無い")
    }

    fn never() -> bool {
        false
    }

    /// `SigBlk`・`SigIgn`・`SigCgt` の行から、libc の内部用の信号(32〜34)の印を消す(R4G と同じ)。
    fn mask_internal_signals(text: &str) -> String {
        text.split_inclusive('\n')
            .map(|line| {
                let Some((name, value)) = line.trim_end().split_once(":\t") else {
                    return line.to_string();
                };
                if !name.starts_with("Sig") {
                    return line.to_string();
                }
                let bits = u64::from_str_radix(value, 16).unwrap() & !(0b111 << 31);
                format!("{name}:\t{bits:016x}\n")
            })
            .collect()
    }

    const CHILD: &str = "R4N_PROCESS_CHILD";
    const REPORT: &str = "R4N_PROCESS_REPORT";
    const PROBES: &str = "R4N_PROCESS_PROBES";

    /// 比較元と子のテストを同じ状態で起動する(R4G と同じ形)。引数は SIGPIPE・SIGINT・SIGCHLD の扱い、
    /// SIGUSR1 を止めるか、fd 7 を開いて渡すか。その後に exec するコマンドが続く。
    const LAUNCHER: &str = "import os, signal, sys\n\
signal.signal(signal.SIGPIPE, getattr(signal, sys.argv[1]))\n\
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)\n\
signal.signal(signal.SIGINT, getattr(signal, sys.argv[2]))\n\
signal.signal(signal.SIGCHLD, getattr(signal, sys.argv[3]))\n\
if sys.argv[4] == '1':\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})\n\
if sys.argv[5] == '1':\n    fd = os.open('/dev/null', os.O_RDONLY)\n    os.dup2(fd, 7)\n    os.close(fd)\n\
os.execvp(sys.argv[6], sys.argv[6:])\n";

    /// 旧 Python の比較元。各調べ方(実行ファイル・argv・本文)を subprocess.run で動かし、終了値・標準出力・
    /// 標準エラーを書く。実行ファイルが空でなければ `executable=` で渡す(argv[0] と分ける)。
    const PYTHON_ORACLE: &str = "import json, subprocess, sys\n\
out = open(sys.argv[1], 'wb')\n\
env = json.loads(sys.argv[2])\n\
for probe in json.loads(sys.argv[3]):\n    executable, args, body = probe\n    data = None if body is None else bytes.fromhex(body)\n    kwargs = {'stdin': subprocess.DEVNULL} if data is None else {'input': data}\n    r = subprocess.run(args, executable=executable or None, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, **kwargs)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";

    /// 調べ方 1 つ(実行ファイル〈空なら PATH で探す〉・argv・本文の 16 進〈None は /dev/null〉)。
    type Probe = (String, Vec<String>, Option<String>);
    /// 子の環境(並びのまま)。
    type ProbeEnv = Vec<(String, String)>;

    /// 調べ方の一覧(実行ファイル・argv・本文の 16 進)。
    fn probes(tree: &Tree) -> (Vec<Probe>, ProbeEnv) {
        // 起動された時の状態の記録係(比較器の偽の道具と同じ。信号の扱い・mask・fd を、Linux と Mac が同じ経路で書く)。
        let recorder = tree.0.join("r4n_state_probe");
        let built = Command::new("cc")
            .args(["-O1", "-Wall", "-Wextra", "-Werror", "-o"])
            .arg(&recorder)
            .arg(concat!(
                env!("CARGO_MANIFEST_DIR"),
                "/../../ci/r4n_state_probe.c"
            ))
            .output()
            .expect("cc が無い(記録係を作れない)");
        assert!(built.status.success(), "{built:?}");
        // PATH の探し方: 先の候補は実行権の無いファイル(EACCES は覚えて次へ)と、フォルダ。
        tree.file("first/tool", b"#!/bin/sh\necho first\n", 0o644);
        std::fs::create_dir_all(tree.0.join("second/tool")).unwrap();
        tree.file("third/tool", b"#!/bin/sh\necho third \"$0\"\n", 0o755);
        let path = format!(
            "{}:{}:{}:/usr/bin:/bin",
            tree.0.join("first").display(),
            tree.0.join("second").display(),
            tree.0.join("third").display()
        );
        let env = vec![
            ("PATH".to_owned(), path),
            ("B".to_owned(), "2".to_owned()),
            ("A".to_owned(), "1".to_owned()),
            ("LC_ALL".to_owned(), "C".to_owned()),
        ];
        let words = |items: &[&str]| {
            items
                .iter()
                .map(|item| (*item).to_owned())
                .collect::<Vec<_>>()
        };
        let big: Vec<u8> = (0..(PIPE_BUF * 3 + 7))
            .map(|index| (index * 7 % 251) as u8)
            .collect();
        let hex = |data: &[u8]| {
            data.iter()
                .map(|byte| format!("{byte:02x}"))
                .collect::<String>()
        };
        let mut probes = vec![
            (
                String::new(),
                vec![recorder.display().to_string(), "-".to_owned()],
                None,
            ),
            (String::new(), words(&["ls", "/dev/fd"]), None),
            (String::new(), words(&["env"]), None),
            (
                String::new(),
                words(&["sh", "-c", "echo out; echo err >&2; exit 3"]),
                None,
            ),
            (String::new(), words(&["sh", "-c", "kill -TERM $$"]), None),
            (String::new(), words(&["tool"]), None),
            (
                "/bin/sh".to_owned(),
                words(&["renamed", "-c", "echo \"$0\""]),
                None,
            ),
            (String::new(), words(&["cat"]), Some(hex(b"body\n"))),
            (String::new(), words(&["cat"]), Some(String::new())),
            (String::new(), words(&["cat"]), Some(hex(&big))),
            (String::new(), words(&["head", "-c", "3"]), Some(hex(&big))),
            (
                String::new(),
                words(&["sh", "-c", "exec 0<&-; echo closed"]),
                Some(hex(&big)),
            ),
        ];
        if cfg!(target_os = "linux") {
            probes.push((
                String::new(),
                words(&["grep", "-E", "^(SigBlk|SigIgn|SigCgt)", "/proc/self/status"]),
                None,
            ));
            probes.push((String::new(), words(&["cat", "/proc/self/cmdline"]), None));
        }
        (probes, env)
    }

    /// 自分自身のテスト 1 件を、比較元と同じ起動の状態で動かす。
    fn launch_child(launcher: &[&str], action: &str, report: &Path, probes: &str) {
        let exe = std::env::current_exe().unwrap();
        let output = Command::new(python3())
            .args(["-I", "-c", LAUNCHER])
            .args(launcher)
            .arg(&exe)
            .args([
                "--exact",
                "publish_guard::tests::scenario_child",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, action)
            .env(REPORT, report)
            .env(PROBES, probes)
            .output()
            .unwrap();
        assert!(output.status.success(), "{action}: {output:?}");
    }

    #[test]
    fn scenario_child() {
        let Some(action) = std::env::var_os(CHILD) else {
            return;
        };
        let report = PathBuf::from(std::env::var_os(REPORT).unwrap());
        let action = action.to_str().unwrap().to_owned();
        if action.starts_with("sigint") {
            sigint_scenario(&action, &report);
            return;
        }
        if let Some(path) = action.strip_prefix("close-") {
            TEST_CLOSE_PATH.store(path.parse().unwrap(), std::sync::atomic::Ordering::SeqCst);
        }
        // 旧 Python は起動時に SIGPIPE と SIGXFSZ を無視する。
        crate::check_links::ignore_sigpipe_and_sigxfsz();
        let (probes, env): (Vec<Probe>, ProbeEnv) =
            serde_json::from_str(&std::env::var(PROBES).unwrap()).unwrap();
        let mut environ = PythonEnviron::default();
        for (key, value) in &env {
            environ.insert(key.as_bytes(), value.as_bytes());
        }
        let mut text = Vec::new();
        for (executable, args, body) in &probes {
            let args: Vec<Vec<u8>> = args.iter().map(|word| word.as_bytes().to_vec()).collect();
            let body = body.as_ref().map(|hex| {
                (0..hex.len())
                    .step_by(2)
                    .map(|at| u8::from_str_radix(&hex[at..at + 2], 16).unwrap())
                    .collect::<Vec<u8>>()
            });
            let result = run(
                &ChildCommand {
                    args: &args,
                    env: &environ,
                    executable: (!executable.is_empty()).then_some(executable.as_bytes()),
                    input: body.as_deref(),
                },
                Some(Duration::from_secs(30)),
                &mut never,
            )
            .unwrap();
            text.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            text.extend_from_slice(&result.stdout);
            text.push(0);
            text.extend_from_slice(&result.stderr);
            text.push(0);
        }
        std::fs::write(&report, text).unwrap();
        let kind = TEST_LAST_CLOSE.load(std::sync::atomic::Ordering::SeqCst);
        std::fs::write(report.with_extension("close"), kind.to_string()).unwrap();
    }

    #[test]
    fn run_matches_subprocess_for_fds_signals_env_argv_and_input() {
        let tree = Tree::new("scenarios");
        let (probes, env) = probes(&tree);
        let probes_json = serde_json::to_string(&(&probes, &env)).unwrap();
        let ordered_env = format!(
            "{{{}}}",
            env.iter()
                .map(|(key, value)| format!(
                    "{}:{}",
                    serde_json::to_string(key).unwrap(),
                    serde_json::to_string(value).unwrap()
                ))
                .collect::<Vec<_>>()
                .join(",")
        );
        let only_probes = serde_json::to_string(&probes).unwrap();
        for (launcher, action) in [
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"], "plain"),
            (["SIG_IGN", "SIG_IGN", "SIG_DFL", "1", "1"], "plain"),
            (["SIG_DFL", "SIG_IGN", "SIG_IGN", "1", "0"], "plain"),
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"], "close-1"),
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"], "close-2"),
        ] {
            let oracle = tree
                .0
                .join(format!("oracle-{}-{action}", launcher.join("-")));
            let ours = tree.0.join(format!("ours-{}-{action}", launcher.join("-")));
            let output = Command::new(python3())
                .args(["-I", "-c", LAUNCHER])
                .args(launcher)
                .arg(python3())
                .args(["-I", "-c", PYTHON_ORACLE])
                .arg(&oracle)
                .arg(&ordered_env)
                .arg(&only_probes)
                .output()
                .unwrap();
            assert!(output.status.success(), "{output:?}");
            launch_child(&launcher, action, &ours, &probes_json);
            let expected =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&oracle).unwrap()));
            let actual =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&ours).unwrap()));
            assert_eq!(actual, expected, "{launcher:?} {action}");
            // 切替えが効いて、意図した閉じ方を通った(Mac は close_range が無く、いつも列挙)。
            let kind = std::fs::read_to_string(ours.with_extension("close")).unwrap();
            let expected_kind = match action {
                "close-1" => "2",
                "close-2" => "3",
                _ if cfg!(target_os = "linux") => "1",
                _ => "2",
            };
            assert_eq!(kind, expected_kind, "{action}");
            // 調べ方が空振りしていない(fd 7 を渡しても子には無い・環境の順・PATH の探し方・argv[0]・本文)。
            // 記録係が、継いだ SIGINT の扱いと mask を書いた(Mac も同じ経路。空振りしていない)。
            let sigint = if launcher[1] == "SIG_IGN" {
                "ign"
            } else {
                "dfl"
            };
            assert!(
                actual.starts_with(&format!("0\0{{\"signals\":[\"dfl\",\"{sigint}\"")),
                "{actual}"
            );
            let blocked = format!("\"mask\":[{}]", libc::SIGUSR1);
            assert_eq!(actual.contains(&blocked), launcher[3] == "1", "{actual}");
            let actual = actual
                .split_once('\0')
                .unwrap()
                .1
                .split_once('\0')
                .unwrap()
                .1;
            let actual = actual.split_once('\0').unwrap().1;
            assert!(actual.starts_with("0\0"), "{actual}");
            assert!(!actual.contains("\n7\n"), "{actual}");
            assert!(actual.contains("B=2\nA=1\nLC_ALL=C\n"), "{actual}");
            assert!(
                actual.contains(&format!(
                    "0\0third {}\n",
                    tree.0.join("third/tool").display()
                )),
                "{actual}"
            );
            assert!(actual.contains("0\0renamed\n\0"), "{actual}");
            assert!(actual.contains("0\0body\n\0\0"), "{actual}");
            assert!(actual.contains("0\0closed\n\0"), "{actual}");
        }
    }

    /// 旧 Python の比較元(時間切れ・割込み)。子の pid と孫の pid を印のファイルで受け取り、戻った後の
    /// 結果の種類と、割込みでは最初の SIGINT から戻るまでの秒を書く。
    const TIMING_ORACLE: &str = "import json, os, signal, subprocess, sys, threading, time\n\
report, mode, script, mark = sys.argv[1:5]\n\
first = []\n\
spawned = []\n\
if mode == 'sigint-exec':\n    original = subprocess.Popen._execute_child\n    def patched(self, *args, **kwargs):\n        original(self, *args, **kwargs)\n        spawned.append(self.pid)\n        first.append(time.monotonic())\n        raise KeyboardInterrupt\n    subprocess.Popen._execute_child = patched\n\
def send(count):\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})\n    while not os.path.exists(mark):\n        time.sleep(0.005)\n    for index in range(count):\n        if index:\n            time.sleep(0.05)\n        first.append(time.monotonic())\n        os.kill(os.getpid(), signal.SIGINT)\n\
outcome = 'done'\n\
if mode in ('sigint', 'sigint2', 'sigint-none'):\n    threading.Thread(target=send, args=(2 if mode == 'sigint2' else 1,), daemon=True).start()\n\
started = time.monotonic()\n\
try:\n    subprocess.run(['sh', '-c', script], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=None if mode == 'sigint-none' else float(mode[8:]) if mode.startswith('timeout-') else 30)\n\
except subprocess.TimeoutExpired:\n    outcome = 'timeout'\n\
except KeyboardInterrupt:\n    outcome = 'interrupted'\n\
ended = time.monotonic()\n\
state = ''\n\
if spawned:\n    pid, status = os.waitpid(spawned[0], os.WNOHANG)\n    state = 'alive' if pid == 0 else 'ended'\n    os.kill(spawned[0], signal.SIGKILL)\n    os.waitpid(spawned[0], 0)\n\
open(report, 'w').write(json.dumps([outcome, ended - (first[0] if first else started), state]))\n";

    /// 子と孫の状態(子: 呼出しの前に回収済みか・回収されずに終わったか〈終了値〉・生きているか。孫: 生きているか)。
    /// 調べた後に、子と孫を片付ける。
    fn residue(child: i32, grandchild: Option<i32>) -> (String, bool) {
        let mut raw = 0;
        // 送った SIGKILL が届くまでの短い間を待つ(届かずに 2 秒たてば、生きている)。
        let until = Instant::now() + Duration::from_secs(2);
        let reaped = loop {
            // SAFETY: 自分の子(または既に回収された番号)を WNOHANG で確かめるだけ。
            let reaped = unsafe { libc::waitpid(child, &mut raw, libc::WNOHANG) };
            if reaped != 0 || Instant::now() >= until {
                break reaped;
            }
            std::thread::sleep(Duration::from_millis(5));
        };
        let state = if reaped < 0 {
            "reaped".to_owned()
        } else if reaped == 0 {
            // SAFETY: 試験が作った子を止めて回収する。
            unsafe {
                libc::kill(child, libc::SIGKILL);
                libc::waitpid(child, &mut raw, 0);
            }
            "alive".to_owned()
        } else {
            format!("zombie:{}", returncode_of(raw))
        };
        let alive = grandchild.is_some_and(|pid| {
            // SAFETY: 番号へ 0 を送って有無を見る。
            let alive = unsafe { libc::kill(pid, 0) } == 0;
            // SAFETY: 試験が作った孫を止める。
            unsafe { libc::kill(pid, libc::SIGKILL) };
            alive
        });
        (state, alive)
    }

    fn read_pids(mark: &Path) -> (i32, Option<i32>) {
        let text = std::fs::read_to_string(mark).unwrap();
        let mut parts = text
            .split_whitespace()
            .map(|part| part.parse::<i32>().unwrap());
        (parts.next().unwrap(), parts.next())
    }

    fn run_oracle(mode: &str, script: &str, mark: &Path, report: &Path) -> (String, f64, String) {
        let script_text = script.replace("$MARK", &mark.display().to_string());
        let output = Command::new(python3())
            .args(["-I", "-c", TIMING_ORACLE])
            .arg(report)
            .arg(mode)
            .arg(&script_text)
            .arg(mark)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        // exec の直後の割込みでは、比較元が子を止めて回収した後なので、印が無いこともある。
        if mark.exists() {
            let (_, grandchild) = read_pids(mark);
            if let Some(pid) = grandchild {
                // SAFETY: 比較元の試験が作った孫を止める。
                unsafe { libc::kill(pid, libc::SIGKILL) };
            }
        }
        serde_json::from_str(&std::fs::read_to_string(report).unwrap()).unwrap()
    }

    const SLEEPER: &str = "echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30";
    /// 割込みの照合(communicate の待ちの間)の子。印を書く前に少し眠る。比較元の Python が `Popen.__init__` を抜けて
    /// `communicate` の待ちに入ってから SIGINT を受けるようにするため(exec が済むまでと直後の SIGINT は、`with` に
    /// 入る前の KeyboardInterrupt で、子を止めずに戻る別の経路。その経路は sigint-exec の照合で別に比べる)。
    const LATE_SLEEPER: &str =
        "sleep 0.2; echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30";

    /// 子のプロセスで、SIGINT の印(R4U の 1 つ)を置き、別のスレッドから本当の SIGINT を送る。
    fn sigint_scenario(action: &str, report: &Path) {
        assert!(crate::check_links::install_sigint());
        let mark = report.with_extension("mark");
        if action == "sigint-exec" {
            // 起動の前に印を立てる: exec が済んだ直後に印を見て、子を止めず・待たず・回収せずに戻る。
            // SAFETY: 自分のスレッドへ SIGINT を送る(処理は印を立てるだけ)。
            unsafe { libc::raise(libc::SIGINT) };
            let script = SLEEPER.replace("$MARK", &mark.display().to_string());
            let args = vec![b"sh".to_vec(), b"-c".to_vec(), script.into_bytes()];
            let mut env = PythonEnviron::default();
            env.insert(b"PATH", b"/usr/bin:/bin");
            let started = Instant::now();
            let result = run(
                &ChildCommand {
                    args: &args,
                    env: &env,
                    executable: None,
                    input: None,
                },
                Some(Duration::from_secs(30)),
                &mut crate::check_links::take_interrupt,
            );
            let waited = started.elapsed().as_secs_f64();
            let outcome = match result {
                Err(RunError::Interrupted) => "interrupted",
                _ => "other",
            };
            let until = Instant::now() + Duration::from_secs(5);
            while !mark.exists() && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(5));
            }
            let (child, _) = read_pids(&mark);
            let (state, _) = residue(child, None);
            std::fs::write(
                report,
                serde_json::to_string(&(outcome, waited, state)).unwrap(),
            )
            .unwrap();
            return;
        }
        let script = LATE_SLEEPER.replace("$MARK", &mark.display().to_string());
        let count = if action == "sigint2" { 2 } else { 1 };
        let first = std::sync::Arc::new(std::sync::Mutex::new(None::<Instant>));
        // 検査の枠(libtest)の別のスレッドに届かないよう、子を待つこのスレッドへ直接送る(本物の入口は
        // スレッドが 1 つなので、プロセスへ送った SIGINT は待っているスレッドに届く)。
        // SAFETY: 呼んだスレッドの識別子を返すだけ。
        let waiter = unsafe { libc::pthread_self() } as usize;
        let sender = {
            let first = std::sync::Arc::clone(&first);
            let mark = mark.clone();
            std::thread::spawn(move || {
                // SAFETY: このスレッドだけ SIGINT を止め、本処理のスレッドへ届ける。
                unsafe {
                    let mut set: libc::sigset_t = std::mem::zeroed();
                    libc::sigemptyset(&mut set);
                    libc::sigaddset(&mut set, libc::SIGINT);
                    libc::pthread_sigmask(libc::SIG_BLOCK, &set, std::ptr::null_mut());
                }
                while !mark.exists() {
                    std::thread::sleep(Duration::from_millis(5));
                }
                for index in 0..count {
                    if index > 0 {
                        std::thread::sleep(Duration::from_millis(50));
                    }
                    first.lock().unwrap().get_or_insert_with(Instant::now);
                    // SAFETY: 生きている待ちのスレッドへ SIGINT を送る(待ちのスレッドは join まで終わらない)。
                    unsafe { libc::pthread_kill(waiter as libc::pthread_t, libc::SIGINT) };
                }
            })
        };
        let args = vec![b"sh".to_vec(), b"-c".to_vec(), script.into_bytes()];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let result = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            // sigint-none は期限なし(旧 `subprocess.run(…)` の `timeout=None`。待ちは期限なしの poll と waitpid)。
            (action != "sigint-none").then_some(Duration::from_secs(30)),
            &mut crate::check_links::take_interrupt,
        );
        let ended = Instant::now();
        sender.join().unwrap();
        let outcome = match result {
            Err(RunError::Interrupted) => "interrupted",
            Err(RunError::Timeout { .. }) => "timeout",
            Ok(_) => "done",
            Err(_) => "error",
        };
        let waited = ended
            .duration_since(first.lock().unwrap().unwrap())
            .as_secs_f64();
        let (child, _) = read_pids(&mark);
        let (state, _) = residue(child, None);
        std::fs::write(
            report,
            serde_json::to_string(&(outcome, waited, state)).unwrap(),
        )
        .unwrap();
    }

    #[test]
    fn timeouts_match_subprocess() {
        // 子の形: 孫が出力を持ったまま子が終わる・子が眠る・子が出力を閉じてから眠る。
        let shapes = [
            (
                "holder",
                "sleep 30 & echo $$ $! > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"",
            ),
            ("sleeper", SLEEPER),
            (
                "closed",
                "exec >/dev/null 2>&1; echo $$ > \"$MARK.tmp\"; mv \"$MARK.tmp\" \"$MARK\"; exec sleep 30",
            ),
        ];
        // 子が番号を書く前に上限が切れた回だけ、比較元と Rust の両方を、延ばした上限で流し直す(3 回まで。#618)。
        for (shape, script) in shapes {
            let mut reasons = Vec::new();
            for limit in [0.5, 2.5, 10.0] {
                match timeout_attempt(shape, script, limit) {
                    Ok(()) => break,
                    Err(reason) => {
                        crate::test_timing::remeasured(&reason);
                        reasons.push(reason);
                    }
                }
            }
            assert!(reasons.len() < 3, "{reasons:?}");
        }
    }

    /// 時間切れの 1 回の照合。結果の種類・時間・子の状態の違いは、その場で落ちる。子が番号を書けなかった回だけ Err(理由)。
    fn timeout_attempt(shape: &str, script: &str, limit: f64) -> Result<(), String> {
        let tree = Tree::new(&format!("timeout-{shape}-{limit}"));
        let oracle_mark = tree.0.join("oracle.mark");
        let (oracle, oracle_elapsed, _) = run_oracle(
            &format!("timeout-{limit}"),
            script,
            &oracle_mark,
            &tree.0.join("oracle.json"),
        );
        let mark = tree.0.join("ours.mark");
        let args = vec![
            b"sh".to_vec(),
            b"-c".to_vec(),
            script
                .replace("$MARK", &mark.display().to_string())
                .into_bytes(),
        ];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let started = Instant::now();
        let result = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            Some(Duration::from_secs_f64(limit)),
            &mut never,
        );
        let elapsed = started.elapsed().as_secs_f64();
        let stage = match result {
            Err(RunError::Timeout { stage, .. }) => stage,
            other => panic!("{shape}: {other:?}"),
        };
        assert_eq!(oracle, "timeout", "{shape}");
        let waiting = matches!(stage, TimeoutStage::Waiting { .. });
        assert!(!waiting || shape == "closed", "{shape}");
        let window = limit - 0.05..limit + 9.5;
        assert!(window.contains(&elapsed), "{elapsed}");
        assert!(window.contains(&oracle_elapsed), "{oracle_elapsed}");
        if !mark.exists() || !oracle_mark.exists() {
            return Err(format!(
                "{shape}: 上限 {limit} 秒の中で、子が番号を書けなかった(比較元 {}・Rust {})",
                oracle_mark.exists(),
                mark.exists()
            ));
        }
        // 出力を閉じた子は、読み終えた後の待ちで時間切れになる(番号を書くのは、出力を閉じた後)。
        assert_eq!(waiting, shape == "closed", "{shape}");
        let (child, grandchild) = read_pids(&mark);
        let (state, alive) = residue(child, grandchild);
        // 子は SIGKILL を受けて回収済み(か、先に終わって回収済み)。孫は残る。
        assert_eq!(state, "reaped", "{shape}");
        assert_eq!(alive, grandchild.is_some(), "{shape}");
        Ok(())
    }

    /// 1 回の照合(比較元と Rust)。時間の区分が負荷で崩れたときだけ Err(理由) を返す(結果の種類と子の状態は必ず比べる)。
    fn interrupt_attempt(mode: &str, attempt: usize) -> Result<(), String> {
        let tree = Tree::new(&format!("interrupt-{mode}-{attempt}"));
        let script = if mode == "sigint-exec" {
            SLEEPER
        } else {
            LATE_SLEEPER
        };
        let (oracle, oracle_waited, oracle_state) = run_oracle(
            mode,
            script,
            &tree.0.join("oracle.mark"),
            &tree.0.join("oracle.json"),
        );
        let report = tree.0.join("ours.json");
        launch_child(
            &["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"],
            mode,
            &report,
            "",
        );
        let (outcome, waited, state): (String, f64, String) =
            serde_json::from_str(&std::fs::read_to_string(&report).unwrap()).unwrap();
        assert_eq!(outcome, oracle, "{mode}");
        assert_eq!(outcome, "interrupted", "{mode}");
        let ok = if mode == "sigint-exec" {
            // exec が済んだ直後の SIGINT: `with` に入る前なので、子は止めず(生きて残る)、待たない。
            assert_eq!(state, "alive", "{mode}");
            assert_eq!(oracle_state, "alive", "{mode}");
            waited < 0.24 && oracle_waited < 0.24
        } else {
            // 子は SIGKILL を受け、回収されずに残る(旧 run の except は kill だけ。__exit__ も待たない)。
            assert_eq!(state, "zombie:-9", "{mode}");
            if mode == "sigint" || mode == "sigint-none" {
                // 1 回の SIGINT: 0.25 秒待ってから SIGKILL を送る(待ちすぎない。上限は 1 秒)。期限なしでも同じ。
                (0.24..1.0).contains(&waited) && (0.24..1.0).contains(&oracle_waited)
            } else {
                // 0.25 秒の間の 2 回目の SIGINT(0.05 秒後): 待ちを打ち切って、すぐに SIGKILL を送る。
                waited < 0.24 && oracle_waited < 0.24
            }
        };
        if ok {
            Ok(())
        } else {
            Err(format!(
                "{mode}: Rust {waited:.3} 秒・比較元 {oracle_waited:.3} 秒"
            ))
        }
    }

    #[test]
    fn run_without_a_timeout_waits_for_the_outputs_and_the_child() {
        // 期限なし(確かめの子の中の origin の git): 孫が出力を持つ間も待ち、子の終わりを waitpid で待つ。
        let args = vec![
            b"sh".to_vec(),
            b"-c".to_vec(),
            b"(sleep 0.3; printf late) & printf early; exit 3".to_vec(),
        ];
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        let started = Instant::now();
        let done = run(
            &ChildCommand {
                args: &args,
                env: &env,
                executable: None,
                input: None,
            },
            None,
            &mut || false,
        )
        .unwrap();
        assert!(started.elapsed() >= Duration::from_millis(250));
        assert_eq!(done.returncode, 3);
        assert_eq!(done.stdout, b"earlylate");
        assert_eq!(done.stderr, b"");
    }

    #[test]
    fn interrupts_match_subprocess() {
        // 時間の区分は、機械が混むと送る側のスレッドの眠りが延びて崩れうる(2 回目が 0.25 秒の後になるなど)。
        // そのときだけ、3 回まで流し直す(結果の種類と子の状態は毎回比べる)。
        for mode in ["sigint", "sigint2", "sigint-exec", "sigint-none"] {
            let mut reasons = Vec::new();
            for attempt in 0..3 {
                match interrupt_attempt(mode, attempt) {
                    Ok(()) => break,
                    Err(reason) => {
                        crate::test_timing::remeasured(&reason);
                        reasons.push(reason);
                    }
                }
            }
            assert!(reasons.len() < 3, "{reasons:?}");
        }
    }

    /// 単体検査ごとの一時フォルダ(成功でも失敗でも消す)。
    struct BodyFolder(std::path::PathBuf);

    impl BodyFolder {
        fn new(name: &str) -> Self {
            let path = std::env::temp_dir().join(format!("r4n-body-{name}-{}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn bytes(&self) -> &[u8] {
            use std::os::unix::ffi::OsStrExt;
            self.0.as_os_str().as_bytes()
        }
    }

    impl Drop for BodyFolder {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn body_opens_do_not_follow_links_and_do_not_wait_for_a_fifo() {
        let folder = BodyFolder::new("open");
        std::fs::create_dir(folder.0.join("d")).unwrap();
        std::fs::write(folder.0.join("d/file"), b"x").unwrap();
        std::os::unix::fs::symlink("d", folder.0.join("link")).unwrap();
        std::os::unix::fs::symlink("file", folder.0.join("d/leaf-link")).unwrap();
        let root = open_body_root(folder.bytes()).unwrap();
        assert!(open_body_directory(&root, b"link").is_err());
        assert_eq!(
            open_body_directory(&root, b"missing").unwrap_err(),
            Errno::NOENT
        );
        let directory = open_body_directory(&root, b"d").unwrap();
        assert_eq!(
            open_body_file(&directory, b"leaf-link").unwrap_err(),
            Errno::LOOP
        );
        assert!(fstat_body(&open_body_file(&directory, b"file").unwrap()).is_ok_and(|s| s.regular));
        let fifo = std::ffi::CString::new([folder.bytes(), b"/d/fifo"].concat()).unwrap();
        // SAFETY: NUL で終わるパスを渡すだけ。
        assert_eq!(unsafe { libc::mkfifo(fifo.as_ptr(), 0o600) }, 0);
        let opened = open_body_file(&directory, b"fifo").unwrap();
        assert!(!fstat_body(&opened).unwrap().regular);
        assert!(
            !fstat_body(&open_body_file(&root, b"d").unwrap())
                .unwrap()
                .regular
        );
    }

    #[test]
    fn body_reads_and_the_test_append_change_the_observed_size() {
        let folder = BodyFolder::new("read");
        std::fs::write(folder.0.join("file"), b"abc").unwrap();
        let root = open_body_root(folder.bytes()).unwrap();
        let file = open_body_file(&root, b"file").unwrap();
        let before = fstat_body(&file).unwrap();
        assert_eq!(before.size, 3);
        let mut buffer = [0_u8; 8];
        assert_eq!(read_body(&file, &mut buffer), Ok(3));
        assert_eq!(&buffer[..3], b"abc");
        append_newline_to_body(&file).unwrap();
        assert_eq!(read_body(&file, &mut buffer), Ok(1));
        assert_eq!(read_body(&file, &mut buffer), Ok(0));
        assert_eq!(fstat_body(&file).unwrap().size, 4);
    }

    // ------------------------------------------------------------ 標準入力と起動の失敗(#615)

    fn run_plain(args: &[Vec<u8>]) -> Result<Completed, RunError> {
        let mut env = PythonEnviron::default();
        env.insert(b"PATH", b"/usr/bin:/bin");
        run(
            &ChildCommand {
                args,
                env: &env,
                executable: None,
                input: None,
            },
            Some(Duration::from_secs(20)),
            &mut never,
        )
    }

    /// `execve` の失敗は `Exec`(旧版は例外に `args[0]` を添える)として返す。
    #[test]
    fn a_missing_program_is_reported_as_an_exec_failure() {
        let failure = match run_plain(&[b"/nonexistent/r4n-program".to_vec()]) {
            Err(RunError::Spawn(SpawnError::Child(failure))) => failure,
            other => panic!("{other:?}"),
        };
        assert_eq!(failure.stage, ExecStage::Exec);
        assert_eq!(failure.errno, Errno::NOENT);
    }

    const OWN_STDIN: &str = "R4N_PROCESS_OWN_STDIN";

    /// 本文を渡さない子の標準入力は、いつも`/dev/null`にする(自分の標準入力を継がせない)。
    #[test]
    fn a_child_without_input_never_reads_our_own_stdin() {
        if std::env::var_os(OWN_STDIN).is_some() {
            let result = run_plain(&[b"cat".to_vec()]);
            assert_eq!(
                result,
                Ok(Completed {
                    returncode: 0,
                    stdout: Vec::new(),
                    stderr: Vec::new()
                })
            );
            println!("own stdin was not read");
            return;
        }
        let tree = Tree::new("own-stdin");
        let data = tree.0.join("data");
        std::fs::write(&data, b"must not be read\n").unwrap();
        // 中身のあるファイルを標準入力にして、自分自身のこのテストだけを動かす。
        let output = Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "publish_guard::tests::a_child_without_input_never_reads_our_own_stdin",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(OWN_STDIN, "1")
            .stdin(std::fs::File::open(&data).unwrap())
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        let text = String::from_utf8_lossy(&output.stdout);
        assert!(text.contains("own stdin was not read"), "{text}");
    }
}
