//! R4J(#498)専用の OS 部品。旧版 issue-body.py(本家 CPython 3.10.11)と同じ OS 呼出しを行う。
//!
//! 単位 1 で置いたもの:
//! - C の標準入出力(`fprintf(stderr, …)`・`fputs(…, stderr)`)と同じ書き方の書込み([`write_c_stderr`])。
//!   旧 Python は、地域設定の書き換えの警告を `fprintf(stderr, …)` で、C のままである警告を書けなかったときの
//!   代わりを `fputs(…, stderr)` で書く。glibc の標準入出力は、libc の中の `__write` を直接呼ぶので、共有ライブラリの
//!   差し込み(`LD_PRELOAD` の `write`)を通らない。Linux は同じく libc を通らない rustix(linux_raw)で書く。
//!   Mac: PR #564 の Mac の CI で、旧版の C の標準入出力(地域設定の警告)は `write` の差し替えを通らないと分かった。
//!   内部で `__write_nocancel` を使うと推測し、同じ関数で書く(実機では未確認)。
//!
//! stdout と stderr への Python の書込み(`sys.stdout`・`sys.stderr`)と信号の印は、R4U の
//! `platform::check_links` の公開関数を使う(印を 1 つにそろえるため)。
//!
//! 単位 3 で置いたもの: 旧 `subprocess.run`(gh・git・`ssh -G`)と同じ子の起動と待ち([`run`])。
//!
//! 本体は R4G の `platform::r4g::process` の `subprocess_run` の 1 つだけで、ここには薄い包みを置く(#615)。
//! 包みが決めるのは、次の 2 つである。
//!
//! - `PATH` を探さずに実行するファイルを渡す口は、使わない。
//! - 起動の間の SIGINT は見ない(`StartInterrupt::Ignore`)。印は残り、起動の後の最初の確かめで見る。
//!
//! 標準入力の本文・時間の上限なし・生の環境の項目の列(旧 `env=None`)は、[`Command`] の欄で本体へ渡す。
#![deny(unsafe_op_in_unsafe_fn)]

pub use crate::r4g::process::{
    Completed, Environment, ExecFailure, ExecStage, PythonEnviron, RunError, SpawnError, Status,
    TimeoutStage, ValueError, environ_entries, python_executable_list,
};
use crate::r4g::process::{StartInterrupt, Subprocess, subprocess_run};
use std::time::Duration;

/// OS エラーの番号。
pub type Errno = i32;

#[cfg(target_os = "linux")]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    use rustix::fd::BorrowedFd;
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // SAFETY: 0〜2 は実行中ずっと開いている(Rust の起動処理が、閉じていた番号へ /dev/null を開く)。
    // ここでは閉じない。
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    rustix::io::write(borrowed, data).map_err(|error| error.raw_os_error())
}

#[cfg(target_os = "macos")]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // PR #564 の Mac の CI で、旧版の C の標準入出力(fprintf・fputs)は、共有ライブラリの差し込み
    // (DYLD_INSERT_LIBRARIES の write の差し替え)を通らないと分かった。内部で __write_nocancel を使うと推測し、
    // 同じ関数で書く(実機では未確認)。
    unsafe extern "C" {
        fn __write_nocancel(fd: i32, buf: *const libc::c_void, count: usize) -> isize;
    }
    // SAFETY: data は呼出しの間だけ有効な読取り専用の領域で、長さも data から取る。
    let written = unsafe { __write_nocancel(fd, data.as_ptr().cast(), data.len()) };
    if written < 0 {
        Err(std::io::Error::last_os_error().raw_os_error().unwrap_or(0))
    } else {
        Ok(written.unsigned_abs())
    }
}

/// バッファなしの C の標準エラー(`fprintf`・`fputs`)と同じ書き方: 全部を書くまで繰り返し、失敗したら止める
/// (glibc の `_IO_new_file_write`。EINTR も繰り返さない)。失敗は捨てる(旧 Python は戻り値を見ない)。
/// 書けた長さを返す(単体検査のため)。
pub fn write_c_stderr(data: &[u8]) -> usize {
    let mut done = 0;
    while done < data.len() {
        match write_once(2, &data[done..]) {
            Ok(0) | Err(_) => break,
            Ok(count) => done += count,
        }
    }
    done
}

/// 旧 `subprocess.run(args, env=…, input=…, stdout=PIPE, stderr=PIPE, timeout=…)` へ渡す内容。
#[derive(Clone, Copy, Debug)]
pub struct Command<'a> {
    /// `args`。先頭が実行するプログラムの名前で、子の `argv[0]` にもなる。
    pub args: &'a [Vec<u8>],
    pub env: Environment<'a>,
    /// `input=`。`None` なら `stdin=DEVNULL`。
    pub input: Option<&'a [u8]>,
    /// `timeout=`。`None` なら上限なし。
    pub timeout: Option<Duration>,
}

/// 旧 `subprocess.run` と同じ子の起動と待ち。R4G の `subprocess_run` の薄い包み。
///
/// `interrupted` の決まりは `subprocess_run` と同じ。起動の間は呼ばない。
pub fn run(
    command: &Command<'_>,
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Completed, RunError> {
    subprocess_run(
        &Subprocess {
            args: command.args,
            env: command.env,
            executable: None,
            input: command.input,
            timeout: command.timeout,
            start_interrupt: StartInterrupt::Ignore,
        },
        interrupted,
    )
}

#[cfg(test)]
mod tests {
    //! R4G の `python_run` の単体検査(`r4g/process.rs` の `python_run_*`・`interrupts_*`・`scenario_child`)を
    //! 写したもの(上限あり・`/dev/null`・`Environment::Mapping` の経路)と、Task 3.1b の 3 点の検査。
    use super::*;
    use crate::r4g::process::{
        BashLookup, TEST_CLOSE_PATH, TEST_LAST_CLOSE, TEST_WRITES, bash_find_command,
    };
    use crate::r4g::startup::Disposition;
    use std::os::raw::c_int;
    use std::os::unix::ffi::OsStrExt;
    use std::os::unix::fs::PermissionsExt;
    use std::path::{Path, PathBuf};
    use std::process::Command as Std;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::Instant;

    struct Tree(PathBuf);
    impl Tree {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4j-process-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir(&path).unwrap();
            Self(path.canonicalize().unwrap())
        }
        fn bytes(&self, name: &str) -> Vec<u8> {
            self.0.join(name).as_os_str().as_bytes().to_vec()
        }
        fn file(&self, name: &str, body: &[u8], mode: u32) {
            let path = self.0.join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, body).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
        }
    }
    impl Drop for Tree {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn os(bytes: &[u8]) -> &std::ffi::OsStr {
        std::ffi::OsStr::from_bytes(bytes)
    }

    fn which(name: &str) -> PathBuf {
        let path = std::env::var_os("PATH").unwrap_or_default();
        match bash_find_command(name.as_bytes(), Some(path.as_bytes()), &mut |_| None) {
            BashLookup::Found(found) => PathBuf::from(os(&found)),
            other => panic!("{name}: {other:?}"),
        }
    }

    /// 旧 Python(PATH の python3。CI は比較用の 3.10.11)で script を動かし、標準出力を返す。
    fn python(script: &str, args: &[&[u8]], input: &[u8]) -> Vec<u8> {
        let mut command = Std::new(which("python3"));
        command.arg("-I").arg("-c").arg(script);
        command.args(args.iter().map(|arg| os(arg)));
        command.stdin(std::process::Stdio::piped());
        command.stdout(std::process::Stdio::piped());
        let mut child = command.spawn().unwrap();
        std::io::Write::write_all(&mut child.stdin.take().unwrap(), input).unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success(), "{output:?}");
        output.stdout
    }

    fn never() -> bool {
        false
    }

    fn mapping(pairs: &[(&str, &[u8])]) -> PythonEnviron {
        let mut env = PythonEnviron::default();
        for (key, value) in pairs {
            env.insert(key.as_bytes(), value);
        }
        env
    }

    /// 元の `python_run` の呼び方(標準入力 `/dev/null`・上限あり・辞書の環境)。
    fn python_run(
        args: &[Vec<u8>],
        env: &PythonEnviron,
        timeout: Duration,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<Completed, RunError> {
        run(
            &Command {
                args,
                env: Environment::Mapping(env),
                input: None,
                timeout: Some(timeout),
            },
            interrupted,
        )
    }

    fn words(items: &[&str]) -> Vec<Vec<u8>> {
        items.iter().map(|item| item.as_bytes().to_vec()).collect()
    }

    /// `SigBlk`・`SigIgn`・`SigCgt`の行から、libcの内部用の信号(32〜34)の印を消す(R4G と同じ)。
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

    /// 印字できるASCIIと改行だけを含む bytes の、旧Pythonの repr。
    fn bytes_repr(bytes: &[u8]) -> String {
        let mut text = String::from("b'");
        for byte in bytes {
            match byte {
                b'\n' => text.push_str("\\n"),
                b'\'' => text.push_str("\\'"),
                b'\\' => text.push_str("\\\\"),
                0x20..=0x7e => text.push(char::from(*byte)),
                other => text.push_str(&format!("\\x{other:02x}")),
            }
        }
        text.push('\'');
        text
    }

    const CHILD: &str = "R4J_PROCESS_CHILD";
    const REPORT: &str = "R4J_PROCESS_REPORT";

    /// 自分自身のテスト1件を、旧版の比較元と同じ起動の状態で動かす。
    fn launch_child(launcher: &[&str], action: &str, report: &Path) {
        let exe = std::env::current_exe().unwrap();
        let output = Std::new(which("python3"))
            .args(["-I", "-c", LAUNCHER])
            .args(launcher)
            .arg(&exe)
            .args([
                "--exact",
                "issue_body::tests::scenario_child",
                "--nocapture",
                "--test-threads=1",
            ])
            .env(CHILD, action)
            .env(REPORT, report)
            .output()
            .unwrap();
        assert!(output.status.success(), "{action}: {output:?}");
    }

    /// 比較元と子のテストを同じ状態で起動する。引数は SIGPIPE・SIGINT・SIGCHLD の扱い、
    /// SIGUSR1 を止めるか、fd 7 を開いて渡すか。その後に exec するコマンドが続く。
    const LAUNCHER: &str = "import os, signal, sys\n\
signal.signal(signal.SIGPIPE, getattr(signal, sys.argv[1]))\n\
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)\n\
signal.signal(signal.SIGINT, getattr(signal, sys.argv[2]))\n\
signal.signal(signal.SIGCHLD, getattr(signal, sys.argv[3]))\n\
if sys.argv[4] == '1':\n    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})\n\
if sys.argv[5] == '1':\n    fd = os.open('/dev/null', os.O_RDONLY)\n    os.dup2(fd, 7)\n    os.close(fd)\n\
os.execvp(sys.argv[6], sys.argv[6:])\n";

    /// 旧Pythonの比較元。各調べ方を subprocess.run で動かし、終了値・標準出力・標準エラーを書く。
    /// 調べ方の頭が `input:` なら、残りを本文として渡す(Task 3.1b)。`inherit:` なら `env=None`。
    const PYTHON_ORACLE: &str = "import subprocess, sys\n\
out = open(sys.argv[1], 'wb')\n\
env = {'PATH': '/usr/bin:/bin', 'B': '2', 'A': '1', 'LC_ALL': 'C'}\n\
for probe in sys.argv[2:]:\n    args = probe.split('\\x1f')\n    r = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";

    fn probes() -> Vec<Vec<&'static str>> {
        let mut probes = vec![
            vec!["ls", "/dev/fd"],
            vec!["env"],
            vec!["sh", "-c", "echo out; echo err >&2; exit 3"],
            vec!["sh", "-c", "kill -TERM $$"],
        ];
        if cfg!(target_os = "linux") {
            probes.push(vec![
                "grep",
                "-E",
                "^(SigBlk|SigIgn|SigCgt)",
                "/proc/self/status",
            ]);
            probes.push(vec!["cat", "/proc/self/cmdline"]);
        }
        probes
    }

    /// 報告のための子。環境変数が無い通常の実行では何もしない。
    #[test]
    fn scenario_child() {
        let Some(action) = std::env::var_os(CHILD) else {
            return;
        };
        let report = PathBuf::from(std::env::var_os(REPORT).unwrap());
        let action = action.to_str().unwrap();
        if let Some(path) = action.strip_prefix("python-close-") {
            // テスト専用の切替えで、close_range が使えない経路と、列挙にも失敗する経路を流す。
            TEST_CLOSE_PATH.store(path.parse().unwrap(), Ordering::SeqCst);
        }
        // 旧Pythonは起動時に SIGPIPE と SIGXFSZ を無視する。
        crate::r4g::process::set_disposition(libc::SIGXFSZ, Disposition::Ignore).unwrap();
        let env = mapping(&[
            ("PATH", b"/usr/bin:/bin"),
            ("B", b"2"),
            ("A", b"1"),
            ("LC_ALL", b"C"),
        ]);
        let mut text = Vec::new();
        for probe in &probes() {
            let result =
                python_run(&words(probe), &env, Duration::from_secs(30), &mut never).unwrap();
            text.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            text.extend_from_slice(&result.stdout);
            text.push(0);
            text.extend_from_slice(&result.stderr);
            text.push(0);
        }
        std::fs::write(&report, text).unwrap();
        let kind = TEST_LAST_CLOSE.load(Ordering::SeqCst);
        std::fs::write(report.with_extension("close"), kind.to_string()).unwrap();
    }

    #[test]
    fn run_matches_subprocess_for_fds_signals_env_and_argv() {
        let tree = Tree::new("python-scenarios");
        let joined: Vec<String> = probes().iter().map(|probe| probe.join("\x1f")).collect();
        for (launcher, action) in [
            (["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "0"], "python"),
            (["SIG_IGN", "SIG_IGN", "SIG_DFL", "1", "1"], "python"),
            (["SIG_DFL", "SIG_IGN", "SIG_IGN", "1", "0"], "python"),
            (
                ["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"],
                "python-close-1",
            ),
            (
                ["SIG_DFL", "SIG_DFL", "SIG_DFL", "0", "1"],
                "python-close-2",
            ),
        ] {
            let oracle = tree
                .0
                .join(format!("oracle-{}-{action}", launcher.join("-")));
            let ours = tree.0.join(format!("ours-{}-{action}", launcher.join("-")));
            let output = Std::new(which("python3"))
                .args(["-I", "-c", LAUNCHER])
                .args(launcher)
                .arg(which("python3"))
                .args(["-I", "-c", PYTHON_ORACLE])
                .arg(&oracle)
                .args(&joined)
                .output()
                .unwrap();
            assert!(output.status.success(), "{output:?}");
            launch_child(&launcher, action, &ours);
            let expected =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&oracle).unwrap()));
            let actual =
                mask_internal_signals(&String::from_utf8_lossy(&std::fs::read(&ours).unwrap()));
            assert_eq!(actual, expected, "{launcher:?} {action}");
            // 切替えが効いて、意図した閉じ方を通った(Mac は close_range が無く、いつも列挙)。
            let kind = std::fs::read_to_string(ours.with_extension("close")).unwrap();
            let expected_kind = match action {
                "python-close-1" => "2",
                "python-close-2" => "3",
                _ if cfg!(target_os = "linux") => "1",
                _ => "2",
            };
            assert_eq!(kind, expected_kind, "{action}");
            // 調べ方が空振りしていない(fd 7 を渡しても子には無い・環境の順・終了値)。
            let text = actual;
            assert!(text.starts_with("0\0"), "{text}");
            assert!(!text.contains("\n7\n"), "{text}");
            assert!(
                text.contains("PATH=/usr/bin:/bin\nB=2\nA=1\nLC_ALL=C\n"),
                "{text}"
            );
            if launcher[2] == "SIG_DFL" || !cfg!(target_os = "linux") {
                assert!(text.contains("3\0out\n\0err\n\0-15\0\0\0"), "{text}");
            } else {
                assert!(
                    text.contains(concat!("0\0out\n\0err\n\0", "0\0\0\0")),
                    "{text}"
                );
            }
        }
    }

    #[test]
    fn run_reports_the_same_exec_errno_as_subprocess() {
        let tree = Tree::new("exec-errno");
        std::fs::create_dir_all(tree.0.join("d_dir/prog")).unwrap();
        tree.file("d_noexec/prog", b"#!/bin/sh\necho noexec\n", 0o644);
        tree.file("d_exec/prog", b"#!/bin/sh\necho ran\n", 0o755);
        tree.file("d_noshebang/prog", b"\x7fELF\x00garbage", 0o755);
        tree.file("plain", b"", 0o644);
        let dir = |name: &str| String::from_utf8(tree.bytes(name)).unwrap();
        let cases = [
            format!("{}:{}", dir("d_dir"), dir("d_exec")),
            format!("{}:{}", dir("d_noexec"), dir("d_exec")),
            dir("d_noexec"),
            format!("{}:{}", dir("d_dir"), dir("missing")),
            format!("{}:{}", dir("missing"), dir("plain")),
            format!("{}:{}", dir("plain"), dir("missing")),
            dir("d_noshebang"),
            dir("missing"),
        ];
        let script = "import os, subprocess, sys\nfor path in sys.argv[1:]:\n    try:\n        r = subprocess.run(['prog'], env={'PATH': path}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n        sys.stdout.write('ok %d %r\\n' % (r.returncode, r.stdout))\n    except OSError as e:\n        sys.stdout.write('err %d %r\\n' % (e.errno, e.filename))\n";
        let args: Vec<&[u8]> = cases.iter().map(|case| case.as_bytes()).collect();
        let expected = String::from_utf8(python(script, &args, b"")).unwrap();
        let mut ours = String::new();
        for case in &cases {
            let env = mapping(&[("PATH", case.as_bytes())]);
            match python_run(
                &[b"prog".to_vec()],
                &env,
                Duration::from_secs(30),
                &mut never,
            ) {
                Ok(done) => ours.push_str(&format!(
                    "ok {} {}\n",
                    done.returncode,
                    bytes_repr(&done.stdout)
                )),
                Err(RunError::Spawn(SpawnError::Child(failure))) => {
                    assert_eq!(failure.stage, ExecStage::Exec);
                    ours.push_str(&format!("err {} 'prog'\n", failure.errno.raw_os_error()));
                }
                Err(other) => panic!("{other:?}"),
            }
        }
        assert_eq!(ours, expected);
        // 空振りしていない: 成功・EACCES・ENOENT・ENOTDIR・ENOEXEC がそろう。
        for errno in [13, 2, 20, 8] {
            assert!(expected.contains(&format!("err {errno} ")), "{expected}");
        }
        assert!(expected.contains("ok 0 b'ran\\n'"), "{expected}");
    }

    #[test]
    fn run_value_errors_precede_the_fork() {
        let mut env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        assert_eq!(
            python_run(
                &[b"tr\0ue".to_vec()],
                &env,
                Duration::from_secs(5),
                &mut never
            ),
            Err(RunError::Spawn(SpawnError::Value(ValueError::EmbeddedNull)))
        );
        env.insert(b"BAD=NAME", b"1");
        assert_eq!(
            python_run(
                &[b"true".to_vec()],
                &env,
                Duration::from_secs(5),
                &mut never
            ),
            Err(RunError::Spawn(SpawnError::Value(
                ValueError::IllegalEnvironmentName
            )))
        );
        // 生の環境(env=None)は名前を確かめない。引数の NUL は同じく ValueError。
        let entries = [b"PATH=/usr/bin:/bin".to_vec(), b"BAD=NAME=1".to_vec()];
        let inherit = |args: &[Vec<u8>]| {
            run(
                &Command {
                    args,
                    env: Environment::Inherit(&entries),
                    input: None,
                    timeout: None,
                },
                &mut never,
            )
        };
        assert_eq!(inherit(&[b"true".to_vec()]).unwrap().returncode, 0);
        assert_eq!(
            inherit(&[b"true".to_vec(), b"a\0b".to_vec()]),
            Err(RunError::Spawn(SpawnError::Value(ValueError::EmbeddedNull)))
        );
    }

    #[test]
    fn run_timeout_stages_match_subprocess() {
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        crate::test_timing::assert_timeout_stages(
            |script, args| python(script, args, b""),
            |case, limit| match python_run(&words(&["sh", "-c", case]), &env, limit, &mut never) {
                Err(RunError::Timeout { stage, stdout, .. }) => {
                    if let TimeoutStage::Waiting { remaining_seconds } = stage {
                        assert!(
                            remaining_seconds > 0.0 && remaining_seconds <= limit.as_secs_f64()
                        );
                    }
                    let waiting = matches!(stage, TimeoutStage::Waiting { .. });
                    crate::test_timing::stage_line(waiting, stdout)
                }
                other => panic!("{other:?}"),
            },
        );
    }

    static INTERRUPTED: AtomicBool = AtomicBool::new(false);

    extern "C" fn record_interrupt(_: c_int) {
        INTERRUPTED.store(true, Ordering::SeqCst);
    }

    /// 待っているスレッドへだけ信号を送り、poll などを EINTR で戻す。信号は SIGURG にする(信号の扱いは
    /// プロセスで 1 つなので、同じ crate の R4G の検査が使う SIGUSR2・SIGUSR1 と重ねない)。
    // pthread_t の整数型は Linux と Mac で違う。
    #[allow(clippy::unnecessary_cast)]
    fn interrupt_later(thread: libc::pthread_t, after: Duration) -> std::thread::JoinHandle<()> {
        let thread = thread as usize;
        std::thread::spawn(move || {
            std::thread::sleep(after);
            // SAFETY: 生きているテストのスレッドへ、関数を登録した信号を送る。
            unsafe { libc::pthread_kill(thread as libc::pthread_t, libc::SIGURG) };
        })
    }

    fn install_record_interrupt() {
        // SAFETY: SA_RESTART を付けず、記録だけをする関数を登録する。
        unsafe {
            let mut action: libc::sigaction = std::mem::zeroed();
            action.sa_sigaction = record_interrupt as extern "C" fn(c_int) as libc::sighandler_t;
            assert_eq!(
                libc::sigaction(libc::SIGURG, &action, std::ptr::null_mut()),
                0
            );
        }
    }

    /// 割込みの検査は SIGURG の印を共有するので、1 本ずつ流す。
    static INTERRUPT_TESTS: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[test]
    fn interrupts_follow_the_keyboard_interrupt_flow_only_when_requested() {
        let _serial = INTERRUPT_TESTS.lock().unwrap_or_else(|e| e.into_inner());
        install_record_interrupt();
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        // SAFETY: 自分のスレッドの識別子を読むだけである。
        let me = unsafe { libc::pthread_self() };
        // 割込みを求めない中断は、読取りを続ける。
        let args = words(&["sh", "-c", "sleep 0.5; echo done"]);
        let sender = interrupt_later(me, Duration::from_millis(100));
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || false);
        sender.join().unwrap();
        assert_eq!(
            result,
            Ok(Completed {
                returncode: 0,
                stdout: b"done\n".to_vec(),
                stderr: Vec::new()
            })
        );
        // 割込みを求める中断は、0.25 秒まで待ってから SIGKILL を送り、回収せずに返す。
        INTERRUPTED.store(false, Ordering::SeqCst);
        let args = words(&["sleep", "5"]);
        let started = Instant::now();
        let sender = interrupt_later(me, Duration::from_millis(100));
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || {
            INTERRUPTED.swap(false, Ordering::SeqCst)
        });
        sender.join().unwrap();
        assert_eq!(result, Err(RunError::Interrupted));
        let elapsed = started.elapsed();
        assert!(
            elapsed >= Duration::from_millis(300) && elapsed < Duration::from_secs(2),
            "{elapsed:?}"
        );
        // poll の前に届いていた信号(印が立っている)も、待つ前の確かめで取りこぼさない。
        // 印は1回だけ真を返して消えるので、その後の0.25秒の待ちは打ち切られない。
        INTERRUPTED.store(true, Ordering::SeqCst);
        let mut calls = 0;
        let started = Instant::now();
        let result = python_run(&args, &env, Duration::from_secs(10), &mut || {
            calls += 1;
            INTERRUPTED.swap(false, Ordering::SeqCst)
        });
        assert_eq!(result, Err(RunError::Interrupted));
        let elapsed = started.elapsed();
        assert!(
            elapsed >= Duration::from_millis(240) && elapsed < Duration::from_secs(2),
            "{elapsed:?}"
        );
        assert!(calls > 1, "{calls}");
    }

    // ------------------------------------------------------------ Task 3.1b の 3 点

    /// 本文のパイプ: 旧 `subprocess.run(input=…)` と同じ結果(全部を読む子・途中で閉じる子・空の本文)。
    /// 書込みは `PIPE_BUF` バイトずつ。
    #[test]
    fn input_pipe_matches_subprocess_and_writes_pipe_buf_chunks() {
        let script = "import subprocess, sys\ndata = sys.stdin.buffer.read()\nfor case in sys.argv[1:]:\n    body = b'' if case.endswith('#empty') else data\n    r = subprocess.run(['sh', '-c', case], input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={'PATH': '/usr/bin:/bin'}, timeout=30)\n    sys.stdout.buffer.write(b'%d\\0' % r.returncode + r.stdout + b'\\0' + r.stderr + b'\\0')\n";
        let body: Vec<u8> = (0..100_000u32).map(|i| (i % 251) as u8).collect();
        let cases = [
            "cat",
            "wc -c",
            "exec 0<&-; echo closed",
            "head -c 10",
            "cat #empty",
            "wc -c #empty",
        ];
        let args: Vec<&[u8]> = cases.iter().map(|case| case.as_bytes()).collect();
        let expected = python(script, &args, &body);
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        let mut ours = Vec::new();
        for case in cases {
            let input: &[u8] = if case.ends_with("#empty") { b"" } else { &body };
            let result = run(
                &Command {
                    args: &words(&["sh", "-c", case]),
                    env: Environment::Mapping(&env),
                    input: Some(input),
                    timeout: Some(Duration::from_secs(30)),
                },
                &mut never,
            )
            .unwrap();
            ours.extend_from_slice(format!("{}\0", result.returncode).as_bytes());
            ours.extend_from_slice(&result.stdout);
            ours.push(0);
            ours.extend_from_slice(&result.stderr);
            ours.push(0);
            let writes = TEST_WRITES.with_borrow(Vec::clone);
            match case {
                // 全部を読む子: 各回は PIPE_BUF(最後だけ残り)。
                "cat" | "wc -c" => {
                    assert_eq!(writes.iter().sum::<usize>(), body.len(), "{case}");
                    assert!(
                        writes.iter().all(|count| *count <= libc::PIPE_BUF),
                        "{case}"
                    );
                    assert_eq!(writes.len(), body.len().div_ceil(libc::PIPE_BUF), "{case}");
                }
                // 空の本文は書かずに閉じる。
                "cat #empty" | "wc -c #empty" => assert!(writes.is_empty(), "{case}"),
                _ => {}
            }
        }
        assert_eq!(ours, expected);
        // 空振りしていない: 全部が届き、閉じた子でも止まらない。
        let text = String::from_utf8_lossy(&expected);
        assert!(text.contains("100000"), "{text}");
        assert!(text.contains("closed"), "{text}");
    }

    /// 時間の上限なし: 孫が出力を持ち続ける間は待ち続け、割込みでは 0.25 秒待って SIGKILL を送る。
    #[test]
    fn no_timeout_waits_for_grandchildren_and_follows_the_interrupt_flow() {
        let env = mapping(&[("PATH", b"/usr/bin:/bin")]);
        let started = Instant::now();
        let result = run(
            &Command {
                args: &words(&["sh", "-c", "sleep 1.2 & echo started"]),
                env: Environment::Mapping(&env),
                input: None,
                timeout: None,
            },
            &mut never,
        );
        let elapsed = started.elapsed();
        assert_eq!(
            result,
            Ok(Completed {
                returncode: 0,
                stdout: b"started\n".to_vec(),
                stderr: Vec::new()
            })
        );
        assert!(elapsed >= Duration::from_millis(1100), "{elapsed:?}");
        let _serial = INTERRUPT_TESTS.lock().unwrap_or_else(|e| e.into_inner());
        install_record_interrupt();
        // SAFETY: 自分のスレッドの識別子を読むだけである。
        let me = unsafe { libc::pthread_self() };
        for script in ["sleep 5", "exec >&- 2>&-; sleep 5"] {
            INTERRUPTED.store(false, Ordering::SeqCst);
            let started = Instant::now();
            let sender = interrupt_later(me, Duration::from_millis(100));
            let result = run(
                &Command {
                    args: &words(&["sh", "-c", script]),
                    env: Environment::Mapping(&env),
                    input: None,
                    timeout: None,
                },
                &mut || INTERRUPTED.swap(false, Ordering::SeqCst),
            );
            sender.join().unwrap();
            assert_eq!(result, Err(RunError::Interrupted), "{script}");
            let elapsed = started.elapsed();
            assert!(
                elapsed >= Duration::from_millis(300) && elapsed < Duration::from_secs(2),
                "{script}: {elapsed:?}"
            );
        }
    }

    /// 生の環境: 旧 `subprocess.run(env=None)` と同じく、項目をそのまま渡し(重複・`=` の無い項目・
    /// `=` で始まる項目を残す)、実行ファイルは `os.environ` の `PATH`(最初の値)で探す。
    #[test]
    fn inherited_environment_is_passed_as_is() {
        let tree = Tree::new("inherit");
        tree.file("bin1/prog", b"#!/bin/sh\necho one\n", 0o755);
        tree.file("bin2/prog", b"#!/bin/sh\necho two\n", 0o755);
        let path1 = [b"PATH=".as_slice(), &tree.bytes("bin1"), b":/usr/bin:/bin"].concat();
        let path2 = [b"PATH=".as_slice(), &tree.bytes("bin2"), b":/usr/bin:/bin"].concat();
        let entries = vec![
            path1,
            b"A=1".to_vec(),
            b"A=2".to_vec(),
            b"no-equals".to_vec(),
            b"=leading".to_vec(),
            b"C=x=y".to_vec(),
            b"raw\xff=\xfe".to_vec(),
            path2,
        ];
        // 旧 Python を同じ生の環境で起動し(R4G の bash_spawn は生の項目を渡す)、env=None の子の
        // 環境(/proc/self/environ か env の出力)と、選ばれた prog を書かせる。
        let report = tree.0.join("report");
        let python3 = which("python3").as_os_str().as_bytes().to_vec();
        let script = b"import subprocess, sys\nout = open(sys.argv[1], 'wb')\nprobes = [['prog']]\nif sys.platform.startswith('linux'):\n    probes.append([sys.executable, '-I', '-c', 'import os,sys; sys.stdout.buffer.write(os.read(os.open(\"/proc/self/environ\", 0), 1 << 20))'])\nfor args in probes:\n    r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n    out.write(b'%d\\0' % r.returncode + r.stdout + b'\\0')\n".to_vec();
        let mut launch_env = entries.clone();
        launch_env.push(b"LC_ALL=C.UTF-8".to_vec());
        let result = run(
            &Command {
                args: &[
                    python3.clone(),
                    b"-I".to_vec(),
                    b"-c".to_vec(),
                    script,
                    report.as_os_str().as_bytes().to_vec(),
                ],
                env: Environment::Inherit(&launch_env),
                input: None,
                timeout: Some(Duration::from_secs(30)),
            },
            &mut never,
        )
        .unwrap();
        assert_eq!(result.returncode, 0, "{result:?}");
        let expected = std::fs::read(&report).unwrap();
        let mut ours = Vec::new();
        let mut probes = vec![words(&["prog"])];
        if cfg!(target_os = "linux") {
            probes.push(vec![
                python3.clone(),
                b"-I".to_vec(),
                b"-c".to_vec(),
                b"import os,sys; sys.stdout.buffer.write(os.read(os.open(\"/proc/self/environ\", 0), 1 << 20))".to_vec(),
            ]);
        }
        for args in &probes {
            let done = run(
                &Command {
                    args,
                    env: Environment::Inherit(&launch_env),
                    input: None,
                    timeout: None,
                },
                &mut never,
            )
            .unwrap();
            ours.extend_from_slice(format!("{}\0", done.returncode).as_bytes());
            ours.extend_from_slice(&done.stdout);
            ours.push(0);
        }
        // 旧 Python の子は、Python が起動の時に足す物(LC_CTYPE の書き換えは LC_ALL があるので無い)を除けば同じ。
        assert_eq!(
            String::from_utf8_lossy(&ours),
            String::from_utf8_lossy(&expected)
        );
        assert!(ours.starts_with(b"0\0one\n\0"), "{ours:?}");
        if cfg!(target_os = "linux") {
            let mut wanted = Vec::new();
            for entry in &launch_env {
                wanted.extend_from_slice(entry);
                wanted.push(0);
            }
            assert!(
                ours.windows(wanted.len()).any(|window| window == wanted),
                "{ours:?}"
            );
        }
    }

    // ------------------------------------------------------------ 止め方と標準入力(#615)

    /// 子が番号を書いた後に1行を出し、眠り続ける(呼出側は、その1行で待ちから起きる)。
    const STOPPED_CHILD: &str =
        "echo $$ > \"$1.tmp\"; mv \"$1.tmp\" \"$1\"; echo ready; exec sleep 30";

    fn run_to_stop(
        mark: &Path,
        timeout: Duration,
        interrupted: &mut dyn FnMut() -> bool,
    ) -> Result<Completed, RunError> {
        let mut args = words(&["sh", "-c", STOPPED_CHILD, "sh"]);
        args.push(mark.as_os_str().as_bytes().to_vec());
        python_run(
            &args,
            &mapping(&[("PATH", b"/usr/bin:/bin")]),
            timeout,
            interrupted,
        )
    }

    fn run_plain(args: &[Vec<u8>]) -> Result<Completed, RunError> {
        python_run(
            args,
            &mapping(&[("PATH", b"/usr/bin:/bin")]),
            Duration::from_secs(20),
            &mut never,
        )
    }

    /// 子の番号を読み、回収済みか(`reaped`)・回収されずに終わったか(終わり方)・生きているかを返す。
    /// 残っていた子は、ここで止めて回収する。
    fn child_state(mark: &Path) -> String {
        let pid: libc::pid_t = std::fs::read_to_string(mark)
            .unwrap()
            .trim()
            .parse()
            .unwrap();
        let mut raw = 0;
        // 送った SIGKILL が届くまでの短い間を待つ(5秒たっても終わらなければ、生きている)。
        let until = Instant::now() + Duration::from_secs(5);
        loop {
            // SAFETY: このテストが起動した子の番号を、待たずに確かめるだけである。
            let reaped = unsafe { libc::waitpid(pid, &mut raw, libc::WNOHANG) };
            if reaped < 0 {
                return "reaped".to_owned();
            }
            if reaped == pid {
                return format!("zombie:{raw}");
            }
            if Instant::now() >= until {
                // SAFETY: このテストが起動し、まだ回収していない子を止めて回収する。
                unsafe {
                    libc::kill(pid, libc::SIGKILL);
                    libc::waitpid(pid, &mut raw, 0);
                }
                return "alive".to_owned();
            }
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    /// 期限切れでは、子へ SIGKILL を送り、回収してから返す。
    #[test]
    fn a_timeout_kills_and_reaps_the_child() {
        let tree = Tree::new("timeout-state");
        // 子が番号を書く前に期限が切れた回だけ、延ばした期限で流し直す。
        for (index, limit) in [1, 4, 12].into_iter().enumerate() {
            let mark = tree.0.join(format!("mark-{index}"));
            let started = Instant::now();
            let result = run_to_stop(&mark, Duration::from_secs(limit), &mut never);
            assert!(
                matches!(result, Err(RunError::Timeout { .. })),
                "{result:?}"
            );
            // 子の眠り(30秒)の終わりを待っていない。
            assert!(started.elapsed() < Duration::from_secs(25));
            if mark.exists() {
                assert_eq!(child_state(&mark), "reaped");
                return;
            }
        }
        panic!("子が期限の中で番号を書けなかった");
    }

    /// 割込みでは、子へ SIGKILL を送り、回収せずに返す。
    #[test]
    fn an_interrupt_kills_the_child_without_reaping_it() {
        let tree = Tree::new("interrupt-state");
        let mark = tree.0.join("mark");
        let mut fired = false;
        let result = run_to_stop(&mark, Duration::from_secs(25), &mut || {
            // 子が番号を書いた後の、最初の確かめでだけ真を返す。
            let now = !fired && mark.exists();
            fired |= now;
            now
        });
        assert_eq!(result, Err(RunError::Interrupted));
        assert_eq!(child_state(&mark), format!("zombie:{}", libc::SIGKILL));
    }

    const OWN_STDIN: &str = "R4J_PROCESS_OWN_STDIN";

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
        let output = Std::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "issue_body::tests::a_child_without_input_never_reads_our_own_stdin",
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
