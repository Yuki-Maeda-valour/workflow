//! Git の判定のために起動する子(書き込みの対象の照らしと、origin の確かめ)。
//!
//! - 起動するのは、`git` の 3 つの形と、自分の実行物を `argv[0]` = `origin-repo.py` で動かす子だけ。
//! - 時間切れ・起動の失敗・読めない出力は、旧版と同じく「合わない」にする。`SIGINT` は、子を止めてから上へ返す。
use super::input::EnvList;
use super::paths::{Ctx, Outcome, Stop, eq, exists, is_protected, join, lexists, one_of};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::fsio::enc;
use crate::commands::environment_guard::gitconfig::SAFE_GIT_PREFIX;
use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, decode_utf8, loads_str};
use crate::commands::environment_guard::pyops::{lit, starts_with};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::runtime::int_max_str_digits_from;
use crate::commands::environment_guard::startup::hash_seed_is_valid;
use crate::commands::publish_guard::helper::Helper;
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::publish_guard::{self as origin_os, ChildCommand, RunError};
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::io;
use std::os::fd::AsFd;
use std::time::{Duration, Instant};

const GIT_TIMEOUT: Duration = Duration::from_secs(3);
const ORIGIN_TIMEOUT: Duration = Duration::from_secs(10);
/// `SIGINT` の後に、子が自分で終わるのを待つ時間(旧 `subprocess.run`)。
const INTERRUPT_WAIT: Duration = Duration::from_millis(250);
/// 1 回の待ちの長さ。印を見てから待ちに入るまでの間に届いた `SIGINT` も、この長さで気づく。
const POLL_SLICE: Duration = Duration::from_millis(100);

/// 子の待ちが終わらなかった理由。
enum Failure {
    /// 時間切れか `OSError`。
    Gone,
    Interrupted,
}

impl From<io::Error> for Failure {
    fn from(error: io::Error) -> Self {
        if error.raw_os_error() == Some(os::EINTR) && os::take_sigint() {
            Failure::Interrupted
        } else {
            Failure::Gone
        }
    }
}

/// `git` を 1 回動かす。起動できない・時間切れなら `None`。
fn run_git(env: &EnvList, argv: &[Vec<u8>], stdout: os::Stdio) -> Outcome<Option<(i32, Vec<u8>)>> {
    let spawned = os::spawn(&os::SpawnSpec {
        argv,
        env,
        cwd: None,
        stdin: os::Stdio::DevNull,
        stdout,
        stderr: os::Stdio::DevNull,
    });
    let mut child = match spawned {
        Ok(child) => child,
        Err(os::SpawnError::EmbeddedNul) => {
            return Err(PyException::value_error("embedded null byte").into());
        }
        Err(os::SpawnError::IllegalEnvName) => {
            return Err(PyException::value_error("illegal environment variable name").into());
        }
        Err(_) => return Ok(None),
    };
    match exchange(&mut child, Instant::now() + GIT_TIMEOUT) {
        Ok(done) => Ok(Some(done)),
        Err(Failure::Gone) => {
            let _ = child.finish();
            Ok(None)
        }
        Err(Failure::Interrupted) => {
            let _ = child.wait_timeout(INTERRUPT_WAIT);
            let _ = child.finish();
            Err(Stop::Interrupt)
        }
    }
}

/// 標準出力の終わりまで読み、終了値を待つ。
fn exchange(child: &mut os::Child, deadline: Instant) -> Result<(i32, Vec<u8>), Failure> {
    let mut output = Vec::new();
    let mut buffer = vec![0; 65536];
    if let Some(stdout) = &child.stdout {
        os::set_nonblocking(stdout.as_fd())?;
        loop {
            if os::take_sigint() {
                return Err(Failure::Interrupted);
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err(Failure::Gone);
            }
            let wait = left.min(POLL_SLICE).as_micros().div_ceil(1000);
            let interest = os::Interest {
                read: true,
                write: false,
            };
            let fds = [(stdout.as_fd(), interest)];
            let ready = os::retry(|| os::poll_fds(&fds, i64::try_from(wait).unwrap_or(1)))?;
            if !ready.contains(&true) {
                continue;
            }
            match os::retry(|| os::read(stdout.as_fd(), &mut buffer))? {
                0 => break,
                count => output.extend_from_slice(&buffer[..count]),
            }
        }
    }
    child.close_stdout();
    let left = deadline.saturating_duration_since(Instant::now());
    let code = child.wait_timeout(left)?.ok_or(Failure::Gone)?;
    Ok((code, output))
}

/// NUL で区切った列の、空でない項目。
fn records(output: &[u8]) -> impl Iterator<Item = &[u8]> {
    output.split(|c| *c == 0).filter(|item| !item.is_empty())
}

/// 受け取った環境に、欠けた物を取りに行かない指定を入れた物。
fn without_lazy_fetch(ctx: &Ctx<'_>) -> EnvList {
    let mut env = ctx.settings.environ.clone();
    let name = b"GIT_NO_LAZY_FETCH";
    match env.iter_mut().find(|(key, _)| key == name) {
        Some(slot) => slot.1 = b"1".to_vec(),
        None => env.push((name.to_vec(), b"1".to_vec())),
    }
    env
}

/// `git -C <root> <安全用のオプション> <query>`。
fn git_argv(root: &[u8], query: &[&str]) -> Vec<Vec<u8>> {
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), root.to_vec()];
    let words = SAFE_GIT_PREFIX.iter().chain(query);
    argv.extend(words.map(|word| word.as_bytes().to_vec()));
    argv
}

/// `format-patch` の出力先を、設定が決めているか。「設定なし」の答え(終了値 1)のほかは、決めていると見る。
pub fn configures_patch_folder(ctx: &Ctx<'_>) -> Outcome<bool> {
    let query = ["config", "--get", "format.outputDirectory"];
    let argv = git_argv(&enc(&ctx.cwd)?, &query);
    let done = run_git(&without_lazy_fetch(ctx), &argv, os::Stdio::DevNull)?;
    Ok(done.is_none_or(|(code, _)| code != 1))
}

/// Git の pathspec が、索引と HEAD の 1 ファイルだけを指すか(旧版の `git_source_pathspec_safe`)。
///
/// 無いフォルダの名前を、Git は中身の全部と読む。今はファイルでも、索引か HEAD にその下のファイルが残れば、
/// 保護パスを消すか戻せる。`placed` は、作業ツリーへ置く操作か。リンクとして記録された物は、後ろとパイプの相手が
/// ファイルに触らない物だけのときに受け付ける(戻ったリンクを、同じ行のほかの部分が通らないようにする)。
pub fn is_single_source(ctx: &Ctx<'_>, loc: &[u32], placed: bool) -> Outcome<bool> {
    let rel = ctx.rel(loc);
    // 下の照合で、Git が名前を記号として読む。
    if starts_with(&rel, ":") {
        return Ok(false);
    }
    if !exists(&join(&ctx.wt, &lit(".git")))? {
        // Git の作業ツリーでなければ、実行時の Git 自身が失敗する。
        return Ok(true);
    }
    let env = without_lazy_fetch(ctx);
    let (root, target) = (enc(&ctx.wt)?, enc(&rel)?);
    let argv = |query: &[&str]| -> Vec<Vec<u8>> {
        let mut argv = git_argv(&root, query);
        argv.push(target.clone());
        argv
    };
    // 2 つとも動かしてから、結果を見る(旧版と同じ順)。
    let Some(index) = run_git(
        &env,
        &argv(&["ls-files", "--stage", "-z", "--"]),
        os::Stdio::Pipe,
    )?
    else {
        return Ok(false);
    };
    let tree = ["ls-tree", "-r", "-z", "HEAD", "--"];
    let Some(tree) = run_git(&env, &argv(&tree), os::Stdio::Pipe)? else {
        return Ok(false);
    };
    if index.0 != 0 {
        return Ok(false);
    }
    // まだ commit の無い HEAD では `ls-tree` が失敗する。そのときは、戻す元が無い。
    let mut found = index.1;
    if tree.0 == 0 {
        found.extend(tree.1);
    }
    let links = !placed || ctx.track.may_place;
    let mut seen = false;
    for record in records(&found) {
        let tab = record.iter().position(|c| *c == b'\t');
        if tab.is_none_or(|at| record[at + 1..] != target[..]) {
            return Ok(false);
        }
        if !links && record.starts_with(b"120000 ") {
            return Ok(false);
        }
        seen = true;
    }
    // 旧版は、名前を厳密な UTF-8 で読む。読めない名前は、合わない。
    if seen && std::str::from_utf8(&target).is_err() {
        return Ok(false);
    }
    Ok(lexists(loc)? || (seen && (!is_protected(&rel) || ctx.in_w(&rel, true))))
}

/// 今の origin が、親の固定した `repo` だけを指すか(旧版の `check_git` の push の子)。
pub fn origin_is(ctx: &Ctx<'_>, repo: &[u32]) -> Outcome<bool> {
    let settings = ctx.settings;
    let entries = settings.environ.iter();
    let env =
        PythonEnviron::from_entries(entries.map(|(name, value)| [&name[..], value].join(&b'=')));
    if !legacy_child_starts(ctx, &env)? {
        return Ok(false);
    }
    let Some(executable) = settings.executable.as_deref() else {
        return Ok(false);
    };
    let args = [
        Helper::Origin.argv0().as_bytes().to_vec(),
        b"--dir".to_vec(),
        enc(&ctx.wt)?,
    ];
    let command = ChildCommand {
        args: &args,
        env: &env,
        executable: Some(executable),
        input: None,
    };
    let done = match origin_os::run(&command, Some(ORIGIN_TIMEOUT), &mut os::take_sigint) {
        Ok(done) => done,
        Err(RunError::Interrupted) => return Err(Stop::Interrupt),
        Err(_) => return Ok(false),
    };
    if done.returncode != 0 || std::str::from_utf8(&done.stderr).is_err() {
        return Ok(false);
    }
    Ok(read_answer(&done.stdout).is_some_and(|answer| {
        let is = |name: &str, value: bool| {
            matches!(answer.get_str(name), Some(PyValue::Bool(found)) if *found == value)
        };
        let same = answer.get_str("repo").and_then(PyValue::as_str);
        is("origin", true)
            && is("same", true)
            && is("vcs", false)
            && same.is_some_and(|same| same.as_codepoints() == repo)
    }))
}

fn read_answer(raw: &[u8]) -> Option<PyDict> {
    let text = decode_utf8(raw, false).ok()?;
    match loads_str(&text, Hooks::None, PyCtx::new(0)) {
        Ok(PyValue::Dict(answer)) => Some(answer),
        _ => None,
    }
}

/// 旧版の子(`python3 -B <プラグイン>/…/origin-repo.py`)が、起動できる環境と配置か。
fn legacy_child_starts(ctx: &Ctx<'_>, env: &PythonEnviron) -> Outcome<bool> {
    let script = Helper::Origin.argv0();
    let script = join(&ctx.pr, &lit(&format!("skills/ship-task/scripts/{script}")));
    let path = {
        use std::os::unix::ffi::OsStringExt;
        std::ffi::OsString::from_vec(enc(&script)?)
    };
    let readable = std::fs::File::open(path)
        .and_then(|file| file.metadata())
        .is_ok_and(|meta| meta.is_file());
    Ok(readable
        && hash_seed_is_valid(env.get(b"PYTHONHASHSEED"))
        && int_max_str_digits_from(env.get(b"PYTHONINTMAXSTRDIGITS")).is_ok())
}

/// push の前置きの単語が、固定の形か。
pub fn is_safe_prefix(words: &[&[u32]]) -> bool {
    words.len() == SAFE_GIT_PREFIX.len()
        && words
            .iter()
            .zip(SAFE_GIT_PREFIX)
            .all(|(word, fixed)| eq(word, fixed))
}

/// `-c` の値として受け付ける設定。
const SAFE_GIT_CONFIGS: [&str; 20] = [
    "core.quotePath=false",
    "core.fsmonitor=",
    "core.hooksPath=/dev/null",
    "core.ignoreCase=false",
    "core.splitIndex=false",
    "core.filemode=true",
    "core.symlinks=true",
    "core.ignoreStat=false",
    "diff.autoRefreshIndex=false",
    "core.autocrlf=false",
    "core.eol=lf",
    "apply.whitespace=nowarn",
    "core.sparseCheckout=false",
    "core.sparseCheckoutCone=false",
    "filter.lfs.smudge=",
    "filter.lfs.clean=",
    "filter.lfs.process=",
    "filter.lfs.required=false",
    "commit.gpgSign=false",
    "push.gpgSign=false",
];

pub fn is_safe_config(value: &[u32]) -> bool {
    one_of(value, &SAFE_GIT_CONFIGS)
}
