//! `git` と `grep` の起動(旧版 218〜239・269〜313・1482〜1485 行)。
use super::inject::sites;
use super::paths::fs_bytes;
use super::{Cps, DEFAULT_EXCLUDE, Guard, Limit, SAFE_GIT, caused, guard_error, interrupt};
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyops::{as_text, lit};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{cps, decode_fs, repr};
use crate::commands::environment_guard::pyvalue::PyValue;
use dev_workflow_core::git_env::{self, Pair, Refusal};
use dev_workflow_platform::environment_guard::take_sigint;
use dev_workflow_platform::publish_guard::{
    ChildCommand, Completed, ExecStage, PythonEnviron, RunError, SpawnError, run,
};
use std::collections::HashSet;

/// `TimeoutExpired` の文。`shown` は `str(cmd)`。
pub fn timeout_error(shown: &str, limit: Limit) -> PyException {
    PyException::new(
        "TimeoutExpired",
        &format!("Command '{shown}' timed out after {limit} seconds"),
    )
}

/// 旧 `subprocess.run((…), stdout=PIPE, stderr=…, env=env, timeout=30, check=False)`。
fn run_child(
    guard: &mut Guard<'_>,
    site: &'static str,
    args: &[Vec<u8>],
    env: &PythonEnviron,
    input: Option<&[u8]>,
) -> Result<Completed, PyException> {
    let limit = guard.limits.child_timeout;
    guard.through(site, None, |guard| {
        let command = ChildCommand {
            args,
            env,
            executable: None,
            input,
        };
        let name = decode_fs(&args[0]);
        let result = run(&command, Some(limit.duration()), &mut take_sigint);
        guard.check()?;
        result.map_err(|error| match error {
            RunError::Interrupted => interrupt(),
            RunError::Timeout { .. } => {
                let shown: Vec<String> = args
                    .iter()
                    .map(|arg| super::lossy(&repr(&decode_fs(arg))))
                    .collect();
                timeout_error(&format!("({})", shown.join(", ")), limit)
            }
            RunError::Spawn(SpawnError::Value(_)) => PyException::value_error("embedded null byte"),
            RunError::Spawn(SpawnError::Child(failure)) => {
                let file = (failure.stage == ExecStage::Exec).then_some(&name[..]);
                from_io(&failure.errno.into(), file)
            }
            RunError::Spawn(SpawnError::DevNull(errno)) => {
                from_io(&errno.into(), Some(&cps("/dev/null")))
            }
            RunError::Spawn(SpawnError::Os(errno)) | RunError::Os(errno) => {
                from_io(&errno.into(), None)
            }
        })
    })
}

/// `except (OSError, subprocess.TimeoutExpired) as exc: raise GuardError(message) from exc`。
fn unavailable(message: &'static str) -> impl Fn(PyException) -> PyException {
    move |error| {
        if error.is_instance("OSError") || error.is_instance("TimeoutExpired") {
            caused(message, error)
        } else {
            error
        }
    }
}

/// 旧版 `git_env_for`。`env` に足す組。事前検査が足した組の続きの番号で作る。
fn git_env_for(
    guard: &mut Guard<'_>,
    cwd: &[u8],
    env: &PythonEnviron,
) -> Result<Vec<Pair>, PyException> {
    #[cfg(test)]
    if guard.without_git_env {
        return Ok(Vec::new());
    }
    if let Some(held) = guard.git_envs.get(cwd, env, &[]) {
        return Ok(held.to_vec());
    }
    let path = guard.executable.verified()?;
    let made = git_env::from_child(path, cwd, env, &[], &mut take_sigint);
    guard.check()?;
    let pairs = made.map_err(|refusal| match refusal {
        Refusal::Interrupted => interrupt(),
        Refusal::Refused => guard_error("git に渡す環境を作れない"),
    })?;
    guard.executable.verified()?;
    guard.git_envs.keep(cwd, env, &[], pairs.clone());
    Ok(pairs)
}

/// 旧版 218 行。`args` は `git -C <cwd> <安全用のオプション>` の後ろ。
pub fn git(
    guard: &mut Guard<'_>,
    cwd: &PyPath,
    args: &[&str],
    input: Option<&[u8]>,
    missing_ok: bool,
) -> Result<Vec<u8>, PyException> {
    let mut env = guard.environ.clone();
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    let place = fs_bytes(&cwd.to_cps())?;
    // `config` は組の無い元の設定を読む。`hash-object --stdin` は渡した中身だけを読み、リポジトリの外でも動く。
    if args.first() != Some(&"config") && args.get(..2) != Some(&["hash-object", "--stdin"]) {
        for (name, value) in git_env_for(guard, &place, &env)? {
            env.insert(&name, &value);
        }
    }
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), place];
    argv.extend(
        SAFE_GIT
            .iter()
            .chain(args)
            .map(|arg| arg.as_bytes().to_vec()),
    );
    let done = run_child(guard, sites::GIT, &argv, &env, input)
        .map_err(unavailable("git を安全に実行できない"))?;
    if missing_ok && done.returncode == 1 {
        return Ok(Vec::new());
    }
    if done.returncode != 0 {
        let shown = args[..args.len().min(2)].join(" ");
        let shown = if shown.is_empty() { "command" } else { &shown };
        return Err(guard_error(&format!("git {shown} が失敗")));
    }
    Ok(done.stdout)
}

/// 旧版 269 行(`count` の無い形)。
pub fn nul_fields(data: &[u8]) -> Result<Vec<&[u8]>, PyException> {
    let mut values: Vec<&[u8]> = data.split(|&byte| byte == 0).collect();
    if values.pop() != Some(b"") {
        return Err(guard_error("git の NUL 出力が壊れている"));
    }
    Ok(values)
}

/// 旧版 281 行。
pub fn decode_path(raw: &[u8]) -> Result<Cps, PyException> {
    let value = decode_fs(raw);
    let pure = PyPath::new(&value);
    if pure.is_absolute() || pure.has_part(&lit("..")) || raw.is_empty() || raw == b"." {
        return Err(guard_error("git が不正なパスを返した"));
    }
    Ok(value)
}

/// 旧版 241 行。`diff-snapshot` と同じ GNU の ERE・`LC_ALL=C`・大文字小文字の無視で、一度に分類する。
pub fn excluded_paths(
    guard: &mut Guard<'_>,
    paths: &[Cps],
    patterns: &[Cps],
) -> Result<HashSet<Cps>, PyException> {
    let known: HashSet<&Cps> = paths.iter().collect();
    if known.len() != paths.len() {
        return Err(guard_error("除外判定の path 集合に重複がある"));
    }
    if paths.iter().any(|path| path.contains(&0)) {
        return Err(guard_error("除外判定の path に NUL がある"));
    }
    let mut expression = Vec::new();
    for pattern in patterns {
        if !expression.is_empty() {
            expression.push(u32::from('|'));
        }
        expression.push(u32::from('('));
        expression.extend_from_slice(pattern);
        expression.push(u32::from(')'));
    }
    let mut env = guard.environ.clone();
    env.insert(b"LC_ALL", b"C");
    let mut input = Vec::new();
    for path in paths {
        input.extend(fs_bytes(path)?);
        input.push(0);
    }
    let argv = [
        b"grep".to_vec(),
        b"-Eiz".to_vec(),
        b"--".to_vec(),
        fs_bytes(&expression)?,
    ];
    let done = run_child(guard, sites::GREP, &argv, &env, Some(&input))
        .map_err(unavailable("機密除外 ERE を実行できない"))?;
    if !matches!(done.returncode, 0 | 1) {
        return Err(guard_error("機密除外 ERE が不正"));
    }
    let Some((b"", values)) = done
        .stdout
        .split(|&byte| byte == 0)
        .collect::<Vec<_>>()
        .split_last()
        .map(|(last, values)| (*last, values.to_vec()))
    else {
        return Err(guard_error("機密除外 ERE の NUL 出力が不正"));
    };
    let found = values
        .into_iter()
        .map(decode_path)
        .collect::<Result<HashSet<Cps>, _>>()?;
    if !found.iter().all(|path| known.contains(path)) {
        return Err(guard_error("機密除外 ERE が未知の path を返した"));
    }
    Ok(found)
}

/// `excluded_paths(paths, [DEFAULT_EXCLUDE])`。
pub fn state_paths(guard: &mut Guard<'_>, paths: &[Cps]) -> Result<HashSet<Cps>, PyException> {
    excluded_paths(guard, paths, &[cps(DEFAULT_EXCLUDE)])
}

/// 旧版 1482 行。空の一覧で 1 回流して、式の誤りを見つける。
pub fn compile_excludes(
    guard: &mut Guard<'_>,
    values: &[PyValue],
) -> Result<Vec<Cps>, PyException> {
    let mut patterns = vec![cps(DEFAULT_EXCLUDE)];
    // `--exclude-ere=--` の値は空の一覧で、式の中の表記は `[]`。
    patterns.extend(
        values
            .iter()
            .map(|value| as_text(value).map_or_else(|| cps("[]"), <[u32]>::to_vec)),
    );
    excluded_paths(guard, &[], &patterns)?;
    Ok(patterns)
}
