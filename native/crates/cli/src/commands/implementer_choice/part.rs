//! 子(git・自分の実行物・grep)の起動と打ち切り(旧版の `part_timeout`・`clean_env`・`run_part`・`run_git`・`git_path`)。
//!
//! - 子は R4Q の `r4q_process::spawn` で、新しいセッションとして起動する。標準エラーは `/dev/null` にする。
//! - 旧 `subprocess` の `communicate` に当たる輪を、ここに安全なコードだけで書く。期限は、標準出力の終わりと、直接の子の
//!   終わりの両方にかける。孫が標準出力を持ち続けても、子が標準出力を閉じて動き続けても、期限で止まる。
//! - 期限が来たら、群へ `SIGKILL` → 直接の子を回収していなければ `SIGKILL` → 終わりまで読む → 回収、の順にする。
//! - 回収した番号は、ほかのプロセスが使い回す。番号を持つ [`Unreaped`] は複製できず、回収する関数が値を受け取って
//!   手放すので、回収した後に信号を送るコードは書けない。
//! - SIGINT では、旧版と同じく最大 0.25 秒だけ子を待ってから終わる(子は止めない)。
use super::hooks::Hooks;
use super::{Context, Stop, checkpoint, joined, oserror, strerror};
use dev_workflow_platform::check_links::take_interrupt;
use dev_workflow_platform::diagnostic_process::{self as pipes, Interest};
use dev_workflow_platform::r4g::process::PythonEnviron;
use dev_workflow_platform::r4q_process::{self as process, PidWait, SpawnError, Termination};
use std::os::fd::{AsFd, OwnedFd};
use std::time::{Duration, Instant};

/// 打ち切りの既定の秒数(`PART_TIMEOUT`)。
const PART_TIMEOUT: u64 = 60;
/// 打ち切りの秒数を短くする環境変数(`TIMEOUT_ENV`)。
const TIMEOUT_ENV: &[u8] = b"DEV_WORKFLOW_IMPLEMENTER_CHOICE_TIMEOUT";
/// SIGINT の後に子を待つ時間(`Popen._sigint_wait_secs`)。
const SIGINT_WAIT: Duration = Duration::from_millis(250);
/// `_PIPE_BUF`(`select.PIPE_BUF`)。
#[cfg(target_os = "macos")]
const PIPE_BUF: usize = 512;
#[cfg(not(target_os = "macos"))]
const PIPE_BUF: usize = 4096;
const EINTR: i32 = 4;
const EPIPE: i32 = 32;

/// base-commit.md の Git の安全用のオプション(旧版の `SAFE_GIT`。R4N の `SAFE_GIT_PREFIX` と同じ 26 語)。
pub const SAFE_GIT: [&str; 26] = [
    "--no-pager",
    "--no-replace-objects",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.ignoreCase=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.ignoreStat=false",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "push.gpgSign=false",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.clean=",
    "-c",
    "filter.lfs.process=",
    "-c",
    "filter.lfs.required=false",
];

/// 子の環境から外す名前(`PATHSPEC_ENV`・`TARGET_ENV` と、設定の注入の 2 つ)。
const REMOVED_ENV: [&str; 12] = [
    "GIT_LITERAL_PATHSPECS",
    "GIT_GLOB_PATHSPECS",
    "GIT_NOGLOB_PATHSPECS",
    "GIT_ICASE_PATHSPECS",
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
];
/// 子の環境から外す名前の始まり。
const REMOVED_ENV_PREFIXES: [&str; 2] = ["GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"];
/// 子の環境へ足す値(遅延取得・任意のロック・入力の催促を止める)。
const ADDED_ENV: [(&str, &str); 4] = [
    ("GIT_NO_LAZY_FETCH", "1"),
    ("GIT_ALLOW_PROTOCOL", "none"),
    ("GIT_OPTIONAL_LOCKS", "0"),
    ("GIT_TERMINAL_PROMPT", "0"),
];

/// `part_timeout`。1〜2 桁の数字で 1〜60 のときだけ、環境変数の秒数にする。
pub fn part_timeout(environ: &PythonEnviron) -> u64 {
    environ
        .get(TIMEOUT_ENV)
        .filter(|raw| (1..=2).contains(&raw.len()) && raw.iter().all(u8::is_ascii_digit))
        .and_then(|raw| std::str::from_utf8(raw).ok()?.parse().ok())
        .filter(|seconds| (1..=PART_TIMEOUT).contains(seconds))
        .unwrap_or(PART_TIMEOUT)
}

/// `clean_env`。継いだ Git の対象の指定と設定の注入を外す。
pub fn clean_env(environ: &PythonEnviron) -> PythonEnviron {
    let mut env = environ.clone();
    let injected: Vec<Vec<u8>> = environ
        .iter()
        .map(|(name, _)| name)
        .filter(|name| {
            REMOVED_ENV_PREFIXES
                .iter()
                .any(|prefix| name.starts_with(prefix.as_bytes()))
        })
        .map(<[u8]>::to_vec)
        .collect();
    for name in &injected {
        env.remove(name);
    }
    for name in REMOVED_ENV {
        env.remove(name.as_bytes());
    }
    for (name, value) in ADDED_ENV {
        env.insert(name.as_bytes(), value.as_bytes());
    }
    env
}

/// 起動する子。
pub struct Plan<'a> {
    pub argv: &'a [Vec<u8>],
    /// 実行するパス(PATH を探さない)。None なら `argv[0]` を子の環境の PATH で探す。
    pub executable: Option<&'a [u8]>,
    pub env: &'a PythonEnviron,
    /// 標準入力へ書く本文。None なら `/dev/null`。
    pub input: Option<&'a [u8]>,
    pub limit: Duration,
    pub on_timeout: OnTimeout,
}

impl Plan<'_> {
    /// 新しいセッションで起動するか。起動と、検査の記録が、同じこの値を使う。
    pub fn new_session(&self) -> bool {
        self.on_timeout == OnTimeout::GroupThenDrain
    }
}

/// 子のセッションと、期限が来たときの止め方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OnTimeout {
    /// 新しいセッションで起動し、群ごと止めて、終わりまで読む(旧版の `run_part`)。
    GroupThenDrain,
    /// 親のセッションのまま起動し、直接の子だけを止めて回収し、読み切らない(旧 `subprocess.run(timeout=…)`)。
    DirectOnly,
}

/// 子の終わり方。
#[derive(Debug, PartialEq, Eq)]
pub enum Outcome {
    /// 終了値(信号なら負の番号)と標準出力。
    Done(i32, Vec<u8>),
    TimedOut,
    /// 終了値を受け取れなかった(成功とは読まない)。
    Lost,
}

/// 子を使えなかった理由。
#[derive(Debug)]
pub enum Trouble {
    /// 起動の失敗(例外の型の名前)。
    Launch(&'static str),
    /// 待つ間の `OSError`。
    Os(i32),
    Interrupt,
}

/// 回収の結果。
pub enum Reap {
    /// まだ動いている(番号は、まだ自分の物)。
    Alive(Unreaped),
    /// 回収した。番号は手放した。
    Exited(i32),
    /// ほかで回収されていた。番号は手放した。
    Lost,
}

/// まだ回収していない直接の子。複製できない。信号を送る関数は、この値を持つ間だけ呼べる。
pub struct Unreaped {
    pid: i32,
}

impl Unreaped {
    pub fn new(pid: i32) -> Self {
        Self { pid }
    }

    /// 群へ `SIGKILL` を送る(失敗は捨てる)。
    fn kill_group(&self) {
        let _ = process::killpg(self.pid, process::SIGKILL);
    }

    /// 直接の子へ `SIGKILL` を送る(失敗は捨てる)。
    fn kill(&self) {
        let _ = process::kill(self.pid, process::SIGKILL);
    }

    /// `waitpid` を 1 回。終わっていれば番号を手放す。
    pub fn reap(self, block: bool) -> Result<Reap, i32> {
        match process::wait_pid(self.pid, block) {
            Ok(PidWait::Running) => Ok(Reap::Alive(self)),
            Ok(PidWait::Exited(Termination::Exited(code))) => Ok(Reap::Exited(i32::from(code))),
            Ok(PidWait::Exited(Termination::Signaled(number))) => Ok(Reap::Exited(-number)),
            Ok(PidWait::Exited(Termination::Unknown(_)) | PidWait::NoChild) => Ok(Reap::Lost),
            Err(error) if error.raw_os_error() == Some(EINTR) => Ok(Reap::Alive(self)),
            Err(error) => Err(error.raw_os_error().unwrap_or(0)),
        }
    }

    /// `_wait(timeout)`。`until` が None なら期限なし。`interruptible` なら、SIGINT で戻る。
    fn wait(self, until: Option<Instant>, interruptible: bool) -> Result<Reap, i32> {
        let mut child = self;
        let mut delay = Duration::from_micros(500);
        loop {
            // 期限の無い待ちも、SIGINT を見るために短く区切る。
            match child.reap(false)? {
                Reap::Alive(alive) => child = alive,
                ended => return Ok(ended),
            }
            if interruptible && dev_workflow_platform::check_links::interrupt_pending() {
                return Ok(Reap::Alive(child));
            }
            let remaining = match until {
                None => Duration::MAX,
                Some(until) => match until.checked_duration_since(Instant::now()) {
                    Some(left) if !left.is_zero() => left,
                    _ => return Ok(Reap::Alive(child)),
                },
            };
            delay = (delay * 2).min(remaining).min(Duration::from_millis(50));
            std::thread::sleep(delay);
        }
    }
}

/// 子の標準入力への書込みの残り。
struct Feed<'a> {
    pipe: OwnedFd,
    data: &'a [u8],
}

/// 読む輪の終わり方。
enum Pump {
    /// 標準出力が終わった(と、本文を書き終えた)。
    Ended,
    TimedOut,
    Interrupted,
}

/// `communicate` の輪。`until` が None なら期限なし。本文が無ければ標準出力だけを読む。
fn pump(
    stdout: &OwnedFd,
    feed: &mut Option<Feed<'_>>,
    out: &mut Vec<u8>,
    until: Option<Instant>,
) -> Result<Pump, i32> {
    let mut buffer = vec![0_u8; 32768];
    let mut open = true;
    while open || feed.is_some() {
        if take_interrupt() {
            return Ok(Pump::Interrupted);
        }
        let seconds = match until {
            None => f64::MAX,
            Some(until) => match until.checked_duration_since(Instant::now()) {
                Some(left) => left.as_secs_f64(),
                None => return Ok(Pump::TimedOut),
            },
        };
        let mut waits = Vec::with_capacity(2);
        if open {
            waits.push((stdout.as_fd(), Interest::Read));
        }
        if let Some(feed) = feed.as_ref() {
            waits.push((feed.pipe.as_fd(), Interest::Write));
        }
        let ready = pipes::wait_ready(&waits, seconds)?;
        let readable = open && ready[0];
        let writable = feed.is_some() && ready.last() == Some(&true);
        if until.is_some_and(|until| Instant::now() > until) {
            return Ok(Pump::TimedOut);
        }
        if readable {
            match pipes::read(stdout.as_fd(), &mut buffer) {
                Ok(0) => open = false,
                Ok(count) => out.extend_from_slice(&buffer[..count]),
                Err(EINTR) => {}
                Err(errno) => return Err(errno),
            }
        }
        if writable && let Some(mut current) = feed.take() {
            let size = current.data.len().min(PIPE_BUF);
            match pipes::write(current.pipe.as_fd(), &current.data[..size]) {
                Ok(count) => {
                    current.data = &current.data[count..];
                    if !current.data.is_empty() {
                        *feed = Some(current);
                    }
                }
                Err(EINTR) => *feed = Some(current),
                // 読み手がいない。旧版と同じく、残りを捨てて閉じる。
                Err(EPIPE) => {}
                Err(errno) => return Err(errno),
            }
        }
    }
    Ok(Pump::Ended)
}

fn launch_error(error: &SpawnError) -> &'static str {
    let named = |error: &std::io::Error| oserror::exception_type(error.raw_os_error().unwrap_or(0));
    match error {
        SpawnError::IllegalEnvironmentName | SpawnError::EmbeddedNull => "ValueError",
        SpawnError::Parent(error) => named(error),
        SpawnError::Child { errno, .. } => oserror::exception_type(*errno),
        SpawnError::BadChildData(_) => "OSError",
    }
}

/// 子を起動し、終わりか期限まで待つ。
pub fn run(plan: &Plan<'_>) -> Result<Outcome, Trouble> {
    if take_interrupt() {
        return Err(Trouble::Interrupt);
    }
    let parent = |error: std::io::Error| Trouble::Launch(launch_error(&SpawnError::Parent(error)));
    let (reader, writer) = process::pipe().map_err(parent)?;
    let null = process::open_dev_null().map_err(parent)?;
    let input = match plan.input {
        None => None,
        Some(data) => {
            let (reader, writer) = process::pipe().map_err(parent)?;
            Some((reader, Feed { pipe: writer, data }))
        }
    };
    let candidates = match plan.executable {
        Some(path) => vec![path.to_vec()],
        None => process::exec_candidates(&plan.argv[0], plan.env.get(b"PATH")),
    };
    let argv: Vec<&[u8]> = plan.argv.iter().map(Vec::as_slice).collect();
    let executables: Vec<&[u8]> = candidates.iter().map(Vec::as_slice).collect();
    let env: Vec<(&[u8], &[u8])> = plan.env.iter().collect();
    let pid = process::spawn(&process::Spawn {
        argv: &argv,
        executables: &executables,
        env: Some(&env),
        cwd: None,
        stdin: Some(input.as_ref().map_or(null.as_fd(), |(end, _)| end.as_fd())),
        stdout: Some(writer.as_fd()),
        stderr: Some(null.as_fd()),
        pass_fds: &[],
        new_session: plan.new_session(),
    })
    .map_err(|error| Trouble::Launch(launch_error(&error)))?;
    let child = Unreaped::new(pid);
    drop(writer);
    let mut feed = input.map(|(_, feed)| feed);
    supervise(child, &reader, &mut feed, plan.limit, plan.on_timeout)
}

/// 起動した子の `communicate(timeout=…)` と、期限が来たときの後始末。
fn supervise(
    child: Unreaped,
    stdout: &OwnedFd,
    feed: &mut Option<Feed<'_>>,
    limit: Duration,
    on_timeout: OnTimeout,
) -> Result<Outcome, Trouble> {
    let until = Instant::now() + limit;
    let mut out = Vec::new();
    let child = match pump(stdout, feed, &mut out, Some(until)).map_err(Trouble::Os)? {
        Pump::Interrupted => return Err(interrupted(child, until, on_timeout)),
        Pump::TimedOut => child,
        // 標準出力が終わった後も、直接の子の終わりを、残りの時間だけ待つ。
        Pump::Ended => match child.wait(Some(until), true).map_err(Trouble::Os)? {
            Reap::Exited(code) => return Ok(Outcome::Done(code, out)),
            Reap::Lost => return Ok(Outcome::Lost),
            Reap::Alive(child) if take_interrupt() => {
                return Err(interrupted(child, until, on_timeout));
            }
            Reap::Alive(child) => child,
        },
    };
    if on_timeout == OnTimeout::GroupThenDrain {
        child.kill_group();
    }
    // `Popen.kill` は、終わっていれば回収して、信号を送らない。
    let child = match child.reap(false).map_err(Trouble::Os)? {
        Reap::Alive(child) => {
            child.kill();
            Some(child)
        }
        Reap::Exited(_) | Reap::Lost => None,
    };
    if on_timeout == OnTimeout::GroupThenDrain
        && let Pump::Interrupted = pump(stdout, &mut None, &mut out, None).map_err(Trouble::Os)?
    {
        return Err(Trouble::Interrupt);
    }
    if let Some(child) = child {
        child.wait(None, false).map_err(Trouble::Os)?;
    }
    Ok(Outcome::TimedOut)
}

/// SIGINT の後の待ち。`run_part` は子を止めず、`subprocess.run` は直接の子を止める。
fn interrupted(child: Unreaped, until: Instant, on_timeout: OnTimeout) -> Trouble {
    let limit = (Instant::now() + SIGINT_WAIT).min(until);
    if let Ok(Reap::Alive(child)) = child.wait(Some(limit), true)
        && on_timeout == OnTimeout::DirectOnly
    {
        child.kill();
        let _ = child.wait(Some(Instant::now() + SIGINT_WAIT), false);
    }
    let _ = take_interrupt();
    Trouble::Interrupt
}

/// `run_part`。子の終了値と標準出力を返す。期限・起動の失敗・受け取れない終了値は、どれも終了 20 にする。
pub fn run_part(
    context: &Context,
    argv: &[Vec<u8>],
    executable: Option<&[u8]>,
    label: &str,
    env: &PythonEnviron,
    input: Option<&[u8]>,
) -> Result<(i32, Vec<u8>), Stop> {
    finish_part(label, &part_plan(context, argv, executable, env, input))
}

/// `run_part` の起動の指定。
fn part_plan<'a>(
    context: &Context,
    argv: &'a [Vec<u8>],
    executable: Option<&'a [u8]>,
    env: &'a PythonEnviron,
    input: Option<&'a [u8]>,
) -> Plan<'a> {
    Plan {
        argv,
        executable,
        env,
        input,
        limit: Duration::from_secs(part_timeout(&context.environ)),
        on_timeout: OnTimeout::GroupThenDrain,
    }
}

/// 指定のとおりに流し、終わり方を `run_part` の結果にする。
fn finish_part(label: &str, plan: &Plan<'_>) -> Result<(i32, Vec<u8>), Stop> {
    let seconds = plan.limit.as_secs();
    match run(plan) {
        Ok(Outcome::Done(code, out)) => Ok((code, out)),
        Ok(Outcome::TimedOut) => Err(Stop::failure(format!(
            "{label} が {seconds} 秒で終わらないので打ち切った"
        ))),
        Ok(Outcome::Lost) => Err(Stop::failure(format!("{label} の終了コードを受け取れない"))),
        Err(Trouble::Launch(name)) => Err(Stop::failure(format!("{label} を起動できない({name})"))),
        Err(Trouble::Os(errno)) => Err(Stop::Os(errno)),
        Err(Trouble::Interrupt) => Err(Stop::Interrupt),
    }
}

/// 自分の実行物を、`argv[0]` を旧版の補助の名前にした子として流す(旧版の `python3 -B <補助>`・`bash <補助>`)。
pub fn run_self(
    context: &Context,
    name: &str,
    args: &[Vec<u8>],
    env: &PythonEnviron,
) -> Result<(i32, Vec<u8>), Stop> {
    checkpoint()?;
    let Some(executable) = context.executable.as_deref() else {
        return Err(Stop::failure(format!(
            "{name} を起動できない(自分の実行ファイルのパスを決められない)"
        )));
    };
    let mut argv = vec![name.as_bytes().to_vec()];
    argv.extend_from_slice(args);
    let mut env = env.clone();
    let hooks: &dyn Hooks = context.hooks;
    hooks.child_env(&mut env);
    let plan = part_plan(context, &argv, Some(executable), &env, None);
    hooks.record_child(name, &plan);
    finish_part(name, &plan)
}

/// `run_git`。Git の唯一の起動点(型の子の中の 1 回を除く)。
pub fn run_git(
    context: &Context,
    cwd: &[u8],
    env: &PythonEnviron,
    args: &[&str],
) -> Result<Vec<u8>, Stop> {
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), cwd.to_vec()];
    argv.extend(SAFE_GIT.iter().map(|word| word.as_bytes().to_vec()));
    argv.extend(args.iter().map(|word| word.as_bytes().to_vec()));
    let (code, out) = run_part(context, &argv, None, "git", env, None)?;
    if code != 0 {
        return Err(Stop::failure(format!(
            "git {} が失敗した(終了コード {code}。git のリポジトリでないか、壊れている)",
            args[0]
        )));
    }
    Ok(out)
}

/// `git_path`。改行がちょうど 1 つ、終わりにある絶対パスだけを受ける。
pub fn git_path(
    context: &Context,
    cwd: &[u8],
    env: &PythonEnviron,
    args: &[&str],
) -> Result<Vec<u8>, Stop> {
    let mut out = run_git(context, cwd, env, args)?;
    if !single_line(&out) {
        return Err(Stop::failure("git の出力の形が違う"));
    }
    out.pop();
    if !out.starts_with(b"/") {
        return Err(Stop::failure("git が絶対パスを返さない"));
    }
    Ok(out)
}

/// 改行がちょうど 1 つで、終わりにあるか。
pub fn single_line(out: &[u8]) -> bool {
    out.ends_with(b"\n") && out.iter().filter(|&&byte| byte == b'\n').count() == 1
}

/// `<文>(<OSError の文>)`。
pub fn with_reason(prefix: &str, errno: i32) -> Vec<u8> {
    joined(&[
        prefix.as_bytes(),
        "(".as_bytes(),
        strerror(errno).as_bytes(),
        ")".as_bytes(),
    ])
}
