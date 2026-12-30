//! 機密のパスの型を集める子(旧版が子の Python として起動する `secret-profiles.py --cwd <フォルダ>` の代わり)。
//!
//! - 親は、自分の実行物を、`argv[0]` を `secret-profiles.py` にして起動する(PATH を探さない)。検査入口は、`argv[0]` が
//!   この名前に完全に一致するときだけ、`main` の最初でここへ入る。
//! - 引数は `--cwd <フォルダ>` だけを受ける(`--ref` の形は、この単位の外)。
//! - 終了値は旧版と同じ。0 は成功、1 は捕まえない例外(対のないサロゲートの符号化・`is_dir` の権限の失敗)、2 は使い方の
//!   誤り、20 は profile か git の失敗。親は標準エラーを捨てるので、文は書かない。
//! - git は、旧版の `subprocess.run(timeout=10)` と同じく、親のセッションのまま起動する。親が群を止めると一緒に止まる。
use super::args::negative_number_like;
use super::part::{self, OnTimeout, Outcome, Plan, Trouble};
use super::pyjson::chars::PyStr;
use super::text::{decode_os, lit};
use dev_workflow_core::ExitCode;
use dev_workflow_core::loop_state::{CodepointString, LegacyIntLimit};
use dev_workflow_core::s3d_profile::codec::strict_utf8;
use dev_workflow_core::s3d_profile::{SnapshotYamlPolicy, snapshot_patterns};
use dev_workflow_platform::check_links as signals;
use dev_workflow_platform::diff_snapshot::{NativeOperations, fs::current_profile};
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::path::Path;
use std::time::Duration;

/// 子の `argv[0]`。
pub const SECRET_PROFILES: &str = "secret-profiles.py";
/// 既定の型(`DEFAULT_PATHS`)。
const DEFAULT_PATHS: [&str; 3] = [".env", ".env.*", ".dev.vars"];
/// git の打ち切り(`GIT_TIMEOUT`)。
const GIT_TIMEOUT: Duration = Duration::from_secs(10);
/// 知っている名前(省略形の判定に使う)。
const OPTIONS: [&str; 4] = ["-h", "--help", "--cwd", "--ref"];

const UNCAUGHT: u8 = 1;
const USAGE: u8 = 2;
const PROFILE_ERROR: u8 = 20;

/// 子の終わり方。
enum Exit {
    Code(u8),
    Interrupted,
}

/// 子の入口。`args` は `argv[0]` の後の引数、`scrub` は環境の写しから消す名前。
pub fn run(args: &[OsString], scrub: &[&str]) -> ExitCode {
    if !super::reset_child_signal() {
        return ExitCode::new(PROFILE_ERROR);
    }
    // _PySignal_Init: SIGPIPE と SIGXFSZ を無視にし、SIGINT が既定なら捕まえる。
    signals::ignore_sigpipe_and_sigxfsz();
    signals::install_sigint();
    let mut env = PythonEnviron::from_process();
    for name in scrub {
        env.remove(name.as_bytes());
    }
    let args: Vec<Vec<u8>> = args.iter().cloned().map(OsString::into_vec).collect();
    let outcome = profiles(&args, &env).and_then(|out| {
        if signals::take_interrupt() {
            Err(Exit::Interrupted)
        } else {
            Ok(out)
        }
    });
    match outcome {
        // 旧 Python は、終わりの書き出しの失敗で 120 にする。
        Ok(out) if write_all(&out) => ExitCode::SUCCESS,
        Ok(_) => ExitCode::new(120),
        Err(Exit::Code(code)) => ExitCode::new(code),
        Err(Exit::Interrupted) => ExitCode::new(signals::exit_by_sigint()),
    }
}

fn write_all(mut data: &[u8]) -> bool {
    while !data.is_empty() {
        match signals::write(1, data) {
            Ok(0) => return false,
            Ok(count) => data = &data[count..],
            // EINTR(4)は書き直す。
            Err(4) => {}
            Err(_) => return false,
        }
    }
    true
}

/// `main`。型を NUL で終えて並べた出力を返す。
fn profiles(args: &[Vec<u8>], env: &PythonEnviron) -> Result<Vec<u8>, Exit> {
    let [option, cwd] = args else {
        return Err(Exit::Code(USAGE));
    };
    if option != b"--cwd" || !is_value(&decode_os(cwd)) {
        return Err(Exit::Code(USAGE));
    }
    let root = pathlib_text(cwd);
    let path = Path::new(OsStr::from_bytes(&root));
    match std::fs::metadata(path) {
        Ok(meta) if meta.is_dir() => {}
        Ok(_) => return Err(Exit::Code(USAGE)),
        Err(error) if ignored_by_is_dir(&error) => return Err(Exit::Code(USAGE)),
        Err(_) => return Err(Exit::Code(UNCAUGHT)),
    }
    check_object_format(&root, env)?;
    let mut values: Vec<CodepointString> = DEFAULT_PATHS
        .into_iter()
        .map(CodepointString::from)
        .collect();
    let profile =
        current_profile(path, &mut NativeOperations).map_err(|_| Exit::Code(PROFILE_ERROR))?;
    if let Some(raw) = profile {
        let policy = SnapshotYamlPolicy::python_3_10(integer_limit(env));
        values.extend(snapshot_patterns(&raw, policy).map_err(|_| Exit::Code(PROFILE_ERROR))?);
    }
    let mut unique: Vec<CodepointString> = Vec::new();
    for value in values {
        if !unique.contains(&value) {
            unique.push(value);
        }
    }
    let mut out = Vec::new();
    for value in &unique {
        // 対のないサロゲートは UTF-8 にできない(旧版は捕まえない例外で終了 1)。
        out.extend(strict_utf8(value).map_err(|_| Exit::Code(UNCAUGHT))?);
        out.push(0);
    }
    Ok(out)
}

/// `PYTHONINTMAXSTRDIGITS`(親の起動の判定を通った値)。
fn integer_limit(env: &PythonEnviron) -> LegacyIntLimit {
    let value = env
        .get(b"PYTHONINTMAXSTRDIGITS")
        .filter(|value| !value.is_empty());
    i64::try_from(super::int_max_str_digits(value))
        .ok()
        .and_then(|limit| LegacyIntLimit::from_python_value(limit).ok())
        .unwrap_or_else(|| LegacyIntLimit::from_python_value(4300).expect("既定の上限は受ける値"))
}

/// `hash_length`(`git rev-parse --show-object-format` が `sha1` か `sha256`)。
fn check_object_format(root: &[u8], env: &PythonEnviron) -> Result<(), Exit> {
    const ARGS: [&str; 8] = [
        "--no-pager",
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=",
        "-c",
        "core.hooksPath=/dev/null",
        "rev-parse",
        "--show-object-format",
    ];
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), root.to_vec()];
    argv.extend(ARGS.iter().map(|word| word.as_bytes().to_vec()));
    let mut env = env.clone();
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    let outcome = part::run(&Plan {
        argv: &argv,
        executable: None,
        env: &env,
        input: None,
        limit: GIT_TIMEOUT,
        on_timeout: OnTimeout::DirectOnly,
    });
    match outcome {
        Ok(Outcome::Done(0, out)) if matches!(out.trim_ascii(), b"sha1" | b"sha256") => Ok(()),
        Ok(_) | Err(Trouble::Launch(_) | Trouble::Os(_)) => Err(Exit::Code(PROFILE_ERROR)),
        Err(Trouble::Interrupt) => Err(Exit::Interrupted),
    }
}

/// `pathlib` の `_ignore_error`(ENOENT・ENOTDIR・EBADF・ELOOP は、フォルダでないとみなす)。
fn ignored_by_is_dir(error: &std::io::Error) -> bool {
    use dev_workflow_platform::r4q_process::errno;
    matches!(
        error.raw_os_error(),
        Some(errno::ENOENT | errno::ENOTDIR | errno::EBADF | errno::ELOOP)
    )
}

/// `--cwd` の後ろの引数を、旧 `argparse` が値と見なすか(S3D の `helper_args.rs` の `kind` と同じ順)。
/// 渡されたままの文字列で決める。
pub fn is_value(text: &[u32]) -> bool {
    const DASH: u32 = b'-' as u32;
    let known = |text: &[u32]| OPTIONS.iter().any(|option| lit(option) == text);
    if text.first() != Some(&DASH) {
        return true;
    }
    if known(text) {
        return false;
    }
    if text.len() == 1 {
        return true;
    }
    let prefix = text
        .iter()
        .position(|&code| code == u32::from(b'='))
        .map(|at| &text[..at]);
    if prefix.is_some_and(known) {
        return false;
    }
    if abbreviates(text, prefix.unwrap_or(text)) {
        return false;
    }
    negative_number_like(text) || text.contains(&u32::from(b' '))
}

/// 省略形(`--c`)か、短い名前に続く値(`-hx`)か。`--` も、全部の長い名前の省略形に当たる。
fn abbreviates(text: &[u32], prefix: &[u32]) -> bool {
    let options: Vec<PyStr> = OPTIONS.iter().map(|option| lit(option)).collect();
    if text[1] == u32::from(b'-') {
        return options.iter().any(|option| option.starts_with(prefix));
    }
    options
        .iter()
        .any(|option| *option == text[..2] || option.starts_with(text))
}

/// `str(pathlib.Path(raw))`。重なる `/` と `.` の段と終わりの `/` を消す。先頭のちょうど 2 つの `/` は残す。
pub fn pathlib_text(raw: &[u8]) -> Vec<u8> {
    let slashes = raw.iter().take_while(|&&byte| byte == b'/').count();
    let mut out = match slashes {
        0 => Vec::new(),
        2 => b"//".to_vec(),
        _ => b"/".to_vec(),
    };
    let parts: Vec<&[u8]> = raw
        .split(|&byte| byte == b'/')
        .filter(|part| !part.is_empty() && *part != b".")
        .collect();
    out.extend_from_slice(&parts.join(&b'/'));
    if out.is_empty() {
        out.push(b'.');
    }
    out
}
