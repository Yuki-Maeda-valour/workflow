//! 旧版の `run`・`git`(publish-guard.py:54-72)。
//!
//! - 子は platform の `publish_guard::run`(旧 `subprocess.run` の写し)で起動する。環境は `os.environ` の写しに
//!   `GIT_NO_LAZY_FETCH=1`・`GIT_TERMINAL_PROMPT=0` を足したもの(既にあれば値だけ替える)。
//! - 出力は厳密な UTF-8 で読み(2026-11-11 22:24 の決定)、`\r\n` と `\r` を `\n` に替える(`text=True`)。
//!   復号は標準出力を先に、標準エラーを後に行い、終了値の確かめより先にある。失敗は `UnicodeDecodeError` の呼出履歴。
//! - 時間切れは `外部コマンドが時間切れ`、起動の失敗(と待つ間の `OSError`)は `外部コマンドを起動できない`。
//! - git は `git -C <dir> <SAFE_GIT_PREFIX の 26 語> <引数>`。終了値が 0 でなければ
//!   `Git の公開前後の照合または送信が失敗した`(標準エラーは出さない)。
//! - SIGINT の印は R4U の 1 つ(`check_links::take_interrupt`)を、子の待ちでも見る。起動の前にも見る
//!   (旧 Python は、次の命令の境目で `KeyboardInterrupt` になる)。
use super::legacy::Context;
use super::pyjson::chars::PyStr;
use super::pyjson::text as pytext;
use super::traceback::{CallSite, Exception, Raised, Site, Stream};
use dev_workflow_platform::check_links as signals;
use dev_workflow_platform::publish_guard as os;
use std::time::Duration;

pub const GIT_FAILED: &str = "Git の公開前後の照合または送信が失敗した";
pub const TIMEOUT: &str = "外部コマンドが時間切れ";
pub const LAUNCH_FAILED: &str = "外部コマンドを起動できない";

/// 旧版の `SAFE_GIT_PREFIX`(publish-guard.py:33-47。`core.quotePath=false` を含む 26 語)。
pub const SAFE_GIT_PREFIX: [&str; 26] = [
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

/// 本処理(`publish`)を止めるもの。
#[derive(Debug)]
pub enum Stop {
    /// `Failed(文)`(main が標準エラーへ 1 行を出して終了 1)。
    Failed(&'static str),
    /// 文に PR の URL を含む `Failed(f"…")`(標準エラーの符号化は main の print で行う)。
    FailedText(PyStr),
    /// 捕まえない例外(呼出履歴と終了 1。KeyboardInterrupt なら SIGINT で終わる)。
    Raised(Raised),
}

/// 子の結果(`text=True` で読んだ標準出力)。標準エラーは復号の確かめだけをし、旧版も使わない。
#[derive(Debug)]
pub struct Done {
    pub returncode: i32,
    pub stdout: PyStr,
}

/// `KeyboardInterrupt` の呼出履歴(比べるのは最初の行と最後の行だけ)。
fn interrupt(call: CallSite) -> Stop {
    Stop::Raised(Raised::single(
        Site::Interrupt(call),
        Exception::keyboard_interrupt(),
    ))
}

/// `data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")`。
fn translate(data: &[u8], call: CallSite, stream: Stream) -> Result<PyStr, Stop> {
    let text = pytext::decode_strict(data).map_err(|error| {
        Stop::Raised(Raised::single(
            Site::Decode(call, stream),
            Exception {
                type_name: "UnicodeDecodeError",
                value: error.message(),
            },
        ))
    })?;
    let mut out = Vec::with_capacity(text.len());
    let mut at = 0;
    while at < text.len() {
        if text[at] == 13 {
            out.push(10);
            if text.get(at + 1) == Some(&10) {
                at += 1;
            }
        } else {
            out.push(text[at]);
        }
        at += 1;
    }
    Ok(out)
}

/// 旧版の `run(argv, timeout=…, input_data=…)`(:54-64)。`executable` は確かめの子(`tool`)だけが渡す。
pub fn run(
    context: &Context,
    args: &[Vec<u8>],
    timeout: Duration,
    input: Option<&[u8]>,
    executable: Option<&[u8]>,
    call: CallSite,
) -> Result<Done, Stop> {
    // 前の処理の間に届いた SIGINT(旧 Python は、子を起動する前の命令の境目で KeyboardInterrupt になる)。
    if signals::take_interrupt() {
        return Err(interrupt(call));
    }
    let mut env = context.environ.clone();
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    env.insert(b"GIT_TERMINAL_PROMPT", b"0");
    // 確かめの子(自分の実行物)へだけ、検査の上限の後の 2 つの秒を渡す(検査入口が R4N_TEST_LIMITS を受けたときだけ)。
    if let (Some(_), Some(limits)) = (executable, context.child_limits) {
        env.insert(
            super::helper::CHILD_LIMITS_NAME.as_bytes(),
            limits.test_value().as_bytes(),
        );
    }
    let command = os::ChildCommand {
        args,
        env: &env,
        executable,
        input,
    };
    match os::run(&command, Some(timeout), &mut signals::take_interrupt) {
        Ok(completed) => {
            let stdout = translate(&completed.stdout, call, Stream::Stdout)?;
            translate(&completed.stderr, call, Stream::Stderr)?;
            Ok(Done {
                returncode: completed.returncode,
                stdout,
            })
        }
        Err(os::RunError::Timeout { .. }) => Err(Stop::Failed(TIMEOUT)),
        Err(os::RunError::Interrupted) => Err(interrupt(call)),
        // 起動の失敗(`OSError`)と、待つ間の `OSError`。`ValueError`(NUL を含む引数・`=` を含む名前)は、
        // 引数と `os.environ` からは起きない(旧版でも起きない)。
        Err(os::RunError::Spawn(_) | os::RunError::Os(_)) => Err(Stop::Failed(LAUNCH_FAILED)),
    }
}

/// 旧版の `git(directory, *args)`(:67-72)。標準出力(改行を変えた後)を返す。
pub fn git(
    context: &Context,
    directory: &[u8],
    args: &[Vec<u8>],
    call: CallSite,
) -> Result<PyStr, Stop> {
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), directory.to_vec()];
    argv.extend(SAFE_GIT_PREFIX.iter().map(|word| word.as_bytes().to_vec()));
    argv.extend(args.iter().cloned());
    let done = run(context, &argv, context.limits.git, None, None, call)?;
    if done.returncode != 0 {
        // 標準エラーには認証つきの URL が入りうるので、出さない。
        return Err(Stop::Failed(GIT_FAILED));
    }
    Ok(done.stdout)
}
