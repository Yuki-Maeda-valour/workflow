//! `run-checks`(旧版 1179〜1299 行)。レビューした集合だけを写したコピーで品質コマンドを流し、受領書を書く。
//!
//! 順序は旧版のまま: 集合を確かめる → 写す → 流す → コピーを消す → もう一度確かめる → 失敗の出力を残す → 受領書。
//! 旧版に無い動きは、監督の起動の前と、返った後に、自分の実行ファイルの控えを照らすことだけ(違えば止まる)。
use super::args::Args;
use super::check::{check_current, is};
use super::files::{create_bytes, read_regular};
use super::inject::sites::{self, r4v3};
use super::mask::{KEEP_OUTPUT_BYTES, Table, kept_part, mask_table};
use super::paths::{absolute, fs_bytes, is_below, is_dir, public_path, resolve};
use super::precheck::Executable;
use super::seal::{Context, read_context};
use super::state::{get, in_set, item, join_value};
use super::store::{load_json, output_json, safe_output};
use super::{
    CHECK_PROCESS_ARGUMENT, Cps, Guard, exception, frame, guard_error, json_context, lossy,
};
use crate::commands::check_process::loop_supervisor::ops::{Ops, Real};
use crate::commands::check_process::loop_supervisor::r4q_python::number::PyNumber;
use crate::commands::check_process::loop_supervisor::r4q_python::value::{self, PyValue as Raw};
use crate::commands::check_process::run_command::{
    Monitor, PYTHON_RECURSION_LIMIT, RunError, RunRequest, StopSignals, WRAP_PREFIX, run_command,
};
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
use crate::commands::environment_guard::pyops::{
    as_text, concat, iterate, lit, sha_hex, text, text_of,
};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{cps, decode_fs, encode_error, encode_fs, repr};
use crate::commands::environment_guard::pyvalue::{PyDict, PyInt, PyValue};
use dev_workflow_platform::environment_guard::{Stat, fstat, lstat_at, open_dir_at};
use dev_workflow_platform::implement_guard::{TreeKind, tree_list};
use dev_workflow_platform::loop_state::{OpenFlags, open_file, write_once};
use dev_workflow_platform::publish_guard::{
    ChildCommand, ExecStage, PythonEnviron, RunError as ChildError, SpawnError, run,
};
use dev_workflow_platform::restore_taskmd::{random_bytes, rmdir_at, unlink_at};
use std::ffi::{OsStr, OsString};
use std::fs::File;
use std::io::Write;
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, PermissionsExt};
use std::path::PathBuf;

/// 旧 `check-process.py` の `RecoveryError`。実行ファイルの変化も、この型で「コピーを残して止まる」へ進める。
const RECOVERY_ERROR: &str = "RecoveryError";

fn raise<T>(message: &str) -> Result<T, PyException> {
    Err(guard_error(message))
}

fn os_path(path: &PyPath) -> Result<PathBuf, PyException> {
    Ok(PathBuf::from(OsString::from_vec(fs_bytes(&path.to_cps())?)))
}

// ---------------------------------------------------------------- 一時フォルダ(旧 `tempfile.mkdtemp`)

/// 旧 `tempfile.TMP_MAX`(旧 Python を作った libc の `TMP_MAX`)。
const TMP_MAX: usize = if cfg!(target_os = "macos") {
    308_915_776
} else {
    238_328
};

/// 名前に使う 8 文字(旧 `_RandomNameSequence`)。
fn random_name(guard: &mut Guard<'_>) -> Result<String, PyException> {
    const CHARACTERS: &[u8; 37] = b"abcdefghijklmnopqrstuvwxyz0123456789_";
    let mut raw = [0; 8];
    let mut filled = 0;
    while filled < raw.len() {
        filled += guard.os(None, || random_bytes(&mut raw[filled..]))?;
    }
    let mut number = u64::from_ne_bytes(raw);
    let next = |_| {
        let letter = CHARACTERS[(number % 37) as usize];
        number /= 37;
        char::from(letter)
    };
    Ok((0..8).map(next).collect())
}

/// `os.path.join(directory, name)`。
fn joined(directory: &[u32], name: &str) -> Cps {
    let slash = u32::from('/');
    let separator: &[u32] = if directory.ends_with(&[slash]) {
        &[]
    } else {
        &[slash]
    };
    concat(&[directory, separator, &lit(name)])
}

/// `os.path.abspath(text)`。
fn abspath(text: &[u32]) -> Result<Cps, PyException> {
    let mut path = PyPath::new(&lit("/"));
    let parts = absolute(&PyPath::new(text))?.parts();
    for (index, part) in parts.iter().enumerate() {
        // 先頭は根(`/` か `//`)。`..` は字面で消す。
        path = match index {
            0 => PyPath::new(part),
            _ if *part == lit("..") => path.parent(),
            _ => path.join(part),
        };
    }
    Ok(path.to_cps())
}

/// 置き場を試す(旧 `_get_default_tempdir`)。使える最初の候補。
fn usable_directory(guard: &mut Guard<'_>) -> Result<Cps, PyException> {
    let named = [&b"TMPDIR"[..], b"TEMP", b"TMP"];
    let mut candidates: Vec<Cps> = named
        .iter()
        .filter_map(|name| guard.environ.get(name).filter(|value| !value.is_empty()))
        .map(decode_fs)
        .collect();
    candidates.extend(["/tmp", "/var/tmp", "/usr/tmp"].map(cps));
    candidates.push(match std::env::current_dir() {
        Ok(place) => decode_fs(place.as_os_str().as_bytes()),
        Err(_) => lit("."),
    });
    for candidate in &candidates {
        let directory = if *candidate == lit(".") {
            candidate.clone()
        } else {
            abspath(candidate)?
        };
        for _ in 0..100 {
            let name = random_name(guard)?;
            let file = PathBuf::from(OsString::from_vec(fs_bytes(&joined(&directory, &name))?));
            let flags = OpenFlags {
                read: true,
                create_exclusive: true,
                truncate: false,
                nofollow: true,
            };
            guard.check()?;
            let found = match open_file(&file, flags) {
                Ok(opened) => {
                    let written = write_once(&opened, b"blat");
                    drop(opened);
                    // 書けなくても消す。どちらかに失敗した置き場は使わない。
                    std::fs::remove_file(&file).and(written).is_ok()
                }
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(_) => false,
            };
            guard.check()?;
            if found {
                return Ok(directory);
            }
            break;
        }
    }
    let shown: Vec<Cps> = candidates.iter().map(|path| repr(path)).collect();
    let message = [
        lit("[Errno 2] No usable temporary directory found in ["),
        shown.join(&lit(", ")[..]),
        lit("]"),
    ];
    Err(exception("FileNotFoundError", message.concat()))
}

/// 旧 `tempfile.mkdtemp(prefix=prefix)`。`directory` は、1 回だけ決める置き場(旧 `tempfile.tempdir`)。
fn mkdtemp(
    guard: &mut Guard<'_>,
    directory: &mut Option<Cps>,
    prefix: &str,
) -> Result<PyPath, PyException> {
    guard.through(r4v3::MKDTEMP, None, |guard| {
        let place = match directory {
            Some(place) => place.clone(),
            None => directory.insert(usable_directory(guard)?).clone(),
        };
        for _ in 0..TMP_MAX {
            let name = match guard.inject.temp_name() {
                Some(name) => name,
                None => random_name(guard)?,
            };
            let file = joined(&place, &format!("{prefix}{name}"));
            let bytes = fs_bytes(&file)?;
            let made = guard.os(Some(&file), || {
                std::fs::DirBuilder::new()
                    .mode(0o700)
                    .create(OsStr::from_bytes(&bytes))
            });
            match made {
                Ok(()) => return Ok(PyPath::new(&file)),
                Err(error) if error.type_name == "FileExistsError" => {}
                Err(error) => return Err(error),
            }
        }
        Err(PyException::new(
            "FileExistsError",
            "[Errno 17] No usable temporary directory name found",
        ))
    })
}

// ---------------------------------------------------------------- 削除(旧 `shutil.rmtree`)

/// 旧版は、この深さのフォルダの項目を扱う所で、再帰の上限に当たる(根が 0。旧 3.10.11 で実測)。
const RMTREE_DEPTH: usize = 993;

fn recursion_error() -> PyException {
    PyException::recursion(" while calling a Python object")
}

/// 調べた後に、フォルダがほかの物へ替わった。
fn replaced() -> PyException {
    PyException::new("OSError", "Cannot call rmtree on a symbolic link")
}

/// 旧 `shutil.rmtree(path)` の、フォルダの fd を使う方式。リンクの先へは入らず、最初の誤りで止まる。
fn rmtree(guard: &mut Guard<'_>, path: &PyPath) -> Result<(), PyException> {
    guard.through(r4v3::RMTREE, None, |guard| {
        let shown = path.to_cps();
        let place = os_path(path)?;
        let first = guard.os(Some(&shown), || std::fs::symlink_metadata(&place))?;
        let held = guard.os(Some(&shown), || File::open(&place))?;
        let now = guard.os(None, || held.metadata())?;
        if (first.dev(), first.ino()) != (now.dev(), now.ino()) {
            return Err(replaced());
        }
        remove_contents(guard, held.as_fd(), &shown, 0)?;
        drop(held);
        guard.os(Some(&shown), || std::fs::remove_dir(&place))
    })
}

/// 旧 `_rmtree_safe_fd`。`path` は、誤りの文に出すフォルダのパス。
fn remove_contents(
    guard: &mut Guard<'_>,
    directory: BorrowedFd<'_>,
    path: &[u32],
    depth: usize,
) -> Result<(), PyException> {
    let listed = guard.os(None, || tree_list(directory));
    let entries = listed.map_err(|error| {
        // 旧版は、根の一覧の誤りにだけ、文字でなく `Path` を付ける。
        let (head, tail) = if depth == 0 {
            (": PosixPath(", ")")
        } else {
            (": ", "")
        };
        with_name(error, &concat(&[&lit(head), &repr(path), &lit(tail)]))
    })?;
    for (name, kind) in entries {
        if depth >= RMTREE_DEPTH {
            return Err(recursion_error());
        }
        let shown = decode_fs(&name);
        let look = |guard: &mut Guard<'_>| guard.os(Some(&shown), || lstat_at(directory, &name));
        let is_folder =
            |found: &Stat| found.kind() == dev_workflow_platform::environment_guard::S_IFDIR;
        let folder = match kind {
            TreeKind::Directory => Some(look(guard)?).filter(is_folder),
            TreeKind::Unknown => match look(guard) {
                Ok(found) => Some(found).filter(is_folder),
                Err(error) if error.is_instance("OSError") => None,
                Err(error) => return Err(error),
            },
            TreeKind::Other => None,
        };
        let Some(first) = folder else {
            guard.os(Some(&shown), || unlink_at(directory, &name))?;
            continue;
        };
        // 旧版はリンクをたどって開いてから照らす。こちらは開かずに、同じ文で止まる。
        let held = guard.os(Some(&shown), || open_dir_at(directory, &name));
        let held = match held {
            Err(_) if !look(guard).is_ok_and(|now| is_folder(&now)) => return Err(replaced()),
            held => held?,
        };
        let now = guard.os(None, || fstat(held.as_fd()))?;
        if (first.dev, first.ino) != (now.dev, now.ino) {
            return Err(replaced());
        }
        remove_contents(
            guard,
            held.as_fd(),
            &concat(&[path, &lit("/"), &shown]),
            depth + 1,
        )?;
        drop(held);
        guard.os(Some(&shown), || rmdir_at(directory, &name))?;
    }
    Ok(())
}

/// `OSError` の文の後ろに、名前を足す。
fn with_name(error: PyException, name: &[u32]) -> PyException {
    if !error.is_instance("OSError") {
        return error;
    }
    let text = concat(&[error.message.as_codepoints(), name]);
    exception(&error.type_name, text)
}

// ---------------------------------------------------------------- 検証用のコピー(1212〜1233 行)

/// 旧版は、この段の `Path.mkdir` の途中で、再帰の上限に当たる(1 回目が 1。旧 3.10.11 で実測)。
const MKDIR_DEPTH: usize = 991;

/// `Path.mkdir(parents=parents, exist_ok=exist_ok)`。
fn mkdir(
    guard: &mut Guard<'_>,
    path: &PyPath,
    parents: bool,
    exist_ok: bool,
    depth: usize,
) -> Result<(), PyException> {
    if depth >= MKDIR_DEPTH {
        return Err(recursion_error());
    }
    let place = os_path(path)?;
    let made = guard.os(Some(&path.to_cps()), || std::fs::create_dir(&place));
    let Err(error) = made else { return Ok(()) };
    if error.type_name == "FileNotFoundError" {
        let parent = path.parent();
        if !parents || parent == *path {
            return Err(error);
        }
        mkdir(guard, &parent, true, true, depth + 1)?;
        return mkdir(guard, path, false, exist_ok, depth + 1);
    }
    if error.is_instance("OSError") && exist_ok && is_dir(guard, path)? {
        return Ok(());
    }
    Err(error)
}

/// `value in saved["commit_paths"]`。
fn listed(paths: &PyValue, value: &PyValue) -> Result<bool, PyException> {
    match paths {
        PyValue::List(items) => Ok(items.iter().any(|entry| entry.eq_in_container(value))),
        PyValue::Dict(items) => in_set(items, value),
        PyValue::Str(all) => {
            let part = as_text(value).ok_or_else(|| {
                PyException::type_error(&format!(
                    "'in <string>' requires string as left operand, not {}",
                    value.type_name()
                ))
            })?;
            let all = all.as_codepoints();
            Ok(part.is_empty() || all.windows(part.len()).any(|found| found == part))
        }
        other => Err(PyException::type_error(&format!(
            "argument of type '{}' is not iterable",
            other.type_name()
        ))),
    }
}

/// 記録の `worktree` のうち、`commit_paths` にある物を順に渡す。
fn each_committed(
    saved: &PyDict,
    mut call: impl FnMut(&PyValue) -> Result<(), PyException>,
) -> Result<(), PyException> {
    for entry in iterate(get(saved, "worktree")?)? {
        let path = item(&entry, "path")?;
        if listed(get(saved, "commit_paths")?, path)? {
            call(&entry)?;
        }
    }
    Ok(())
}

/// 1 件を写す。
fn copy_entry(
    guard: &mut Guard<'_>,
    context: &Context,
    clean: &PyPath,
    entry: &PyValue,
) -> Result<(), PyException> {
    let path = item(entry, "path")?;
    let source = join_value(&context.root, path)?;
    let target = join_value(clean, path)?;
    guard.through(r4v3::COPY, Some(&source), |guard| {
        let parent = target.parent();
        mkdir(guard, &parent, true, true, 1)?;
        if is(item(entry, "kind")?, "gitlink") {
            return mkdir(guard, &target, false, true, 1);
        }
        let place = os_path(&target)?;
        let shown = target.to_cps();
        if is(item(entry, "kind")?, "symlink") {
            // checkout の外へ向くリンクを、品質コマンドに渡さない。
            let link = item(entry, "link")?;
            let resolved = resolve(guard, &join_value(&parent, link)?, false)?;
            if !is_below(clean, &resolved) {
                return raise("clean checkout の外を指す symlink");
            }
            let text = as_text(link).expect("つなげた値は文字列");
            let raw = OsString::from_vec(fs_bytes(text)?);
            let made = guard.os(Some(text), || std::os::unix::fs::symlink(&raw, &place));
            // `os.symlink` の誤りは、名前を 2 つ出す。
            return made.map_err(|error| with_name(error, &concat(&[&lit(" -> "), &repr(&shown)])));
        }
        let raw = read_regular(guard, &source, "clean checkout 入力")?;
        if text_of(&sha_hex(&raw)).py_ne(item(entry, "sha256")?) {
            return raise("clean checkout 作成中に入力が変わった");
        }
        let mut file = guard.os(Some(&shown), || File::create(&place))?;
        guard.os(None, || file.write_all(&raw))?;
        drop(file);
        let mode = as_text(item(entry, "mode")?).map(lossy);
        let mode = mode
            .and_then(|mode| u32::from_str_radix(mode.trim_start_matches("0o"), 8).ok())
            .ok_or_else(|| PyException::value_error("invalid literal for int() with base 8"))?;
        guard.os(Some(&shown), || {
            std::fs::set_permissions(&place, std::fs::Permissions::from_mode(mode))
        })
    })
}

// ---------------------------------------------------------------- `git`(1234〜1251 行)

/// `git` と品質コマンドの環境。
fn clean_environment(environ: &PythonEnviron) -> PythonEnviron {
    let mut env = environ.clone();
    for (name, _) in environ.iter().filter(|(name, _)| name.starts_with(b"GIT_")) {
        env.remove(name);
    }
    env.insert(b"GIT_CONFIG_NOSYSTEM", b"1");
    env.insert(b"GIT_CONFIG_GLOBAL", b"/dev/null");
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    env
}

/// 旧 `signal.Signals(number).name`。
fn signal_name(number: i32) -> Option<&'static str> {
    const LINUX: [&str; 31] = [
        "HUP", "INT", "QUIT", "ILL", "TRAP", "ABRT", "BUS", "FPE", "KILL", "USR1", "SEGV", "USR2",
        "PIPE", "ALRM", "TERM", "", "CHLD", "CONT", "STOP", "TSTP", "TTIN", "TTOU", "URG", "XCPU",
        "XFSZ", "VTALRM", "PROF", "WINCH", "IO", "PWR", "SYS",
    ];
    const MAC: [&str; 31] = [
        "HUP", "INT", "QUIT", "ILL", "TRAP", "ABRT", "EMT", "FPE", "KILL", "BUS", "SEGV", "SYS",
        "PIPE", "ALRM", "TERM", "URG", "STOP", "TSTP", "CONT", "CHLD", "TTIN", "TTOU", "IO",
        "XCPU", "XFSZ", "VTALRM", "PROF", "WINCH", "INFO", "USR1", "USR2",
    ];
    let mac = cfg!(target_os = "macos");
    match number {
        34 if !mac => Some("RTMIN"),
        64 if !mac => Some("RTMAX"),
        _ => {
            let index = usize::try_from(number).ok()?.checked_sub(1)?;
            let name = if mac { &MAC } else { &LINUX }.get(index)?;
            (!name.is_empty()).then_some(*name)
        }
    }
}

/// `str(CalledProcessError)`。`shown` は `str(cmd)`。
fn called_process_error(shown: &str, returncode: i32) -> PyException {
    let end = match returncode {
        code if code >= 0 => format!("returned non-zero exit status {code}."),
        code => match signal_name(-code) {
            Some(name) => format!("died with <Signals.SIG{name}: {}>.", -code),
            None => format!("died with unknown signal {}.", -code),
        },
    };
    PyException::new("CalledProcessError", &format!("Command '{shown}' {end}"))
}

/// 旧 `subprocess.run([…], env=env, check=True, stdout=PIPE, stderr=PIPE)`。時間の上限は無い。
fn git(
    guard: &mut Guard<'_>,
    env: &PythonEnviron,
    arguments: &[&[u32]],
) -> Result<(), PyException> {
    let shown: Vec<Cps> = std::iter::once(&lit("git")[..])
        .chain(arguments.iter().copied())
        .map(repr)
        .collect();
    let shown = concat(&[&lit("["), &shown.join(&lit(", ")[..]), &lit("]")]);
    guard.through(r4v3::GIT, None, |_| {
        let mut args = vec![b"git".to_vec()];
        for argument in arguments {
            args.push(fs_bytes(argument)?);
        }
        let command = ChildCommand {
            args: &args,
            env,
            executable: None,
            input: None,
        };
        // 停止の信号は `StopSignals` が記録する。旧版と同じく、`git` は最後まで待つ。
        let done = run(&command, None, &mut || false).map_err(|error| match error {
            ChildError::Spawn(SpawnError::Child(failure)) => {
                let name = lit("git");
                let file = (failure.stage == ExecStage::Exec).then_some(&name[..]);
                from_io(&failure.errno.into(), file)
            }
            ChildError::Spawn(SpawnError::DevNull(errno)) => {
                from_io(&errno.into(), Some(&lit("/dev/null")))
            }
            ChildError::Spawn(SpawnError::Os(errno)) | ChildError::Os(errno) => {
                from_io(&errno.into(), None)
            }
            ChildError::Spawn(SpawnError::Value(_)) => {
                PyException::value_error("embedded null byte")
            }
            ChildError::Interrupted | ChildError::Timeout { .. } => {
                unreachable!("割込みも時間の上限も渡していない")
            }
        })?;
        match done.returncode {
            0 => Ok(()),
            code => Err(called_process_error(&lossy(&shown), code)),
        }
    })
}

/// コピーの中に、写した物だけの index と HEAD を作る。
fn build_repository(
    guard: &mut Guard<'_>,
    env: &PythonEnviron,
    saved: &PyDict,
    clean: &PyPath,
) -> Result<(), PyException> {
    let place = clean.to_cps();
    let words = |list: &[&str]| -> Vec<Cps> { list.iter().map(|word| cps(word)).collect() };
    let in_clean = |list: &[Cps]| {
        let mut line = vec![lit("-C"), place.clone()];
        line.extend_from_slice(list);
        line
    };
    let start = [words(&["init", "-q"]), vec![place.clone()]].concat();
    let add = in_clean(&words(&["add", "-f", "--all"]));
    // `commit` の裏の保守の処理は、親から離れてコピーへ書き、削除と重なる(#292)。だから起動させない。
    let commit = in_clean(&words(&[
        "-c",
        "user.name=review-guard",
        "-c",
        "user.email=review-guard@example.invalid",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "maintenance.auto=false",
        "-c",
        "gc.auto=0",
        "commit",
        "-qm",
        "reviewed tree",
    ]));
    let mut call = |line: &[Cps]| {
        let line: Vec<&[u32]> = line.iter().map(Vec::as_slice).collect();
        git(guard, env, &line)
    };
    call(&start)?;
    call(&add)?;
    for entry in iterate(get(saved, "worktree")?)? {
        // 旧版は、種類を先に見る。
        if !is(item(&entry, "kind")?, "gitlink")
            || !listed(get(saved, "commit_paths")?, item(&entry, "path")?)?
        {
            continue;
        }
        let mut list = words(&["update-index", "--add", "--cacheinfo", "160000"]);
        for key in ["oid", "path"] {
            let value = item(&entry, key)?;
            list.push(as_text(value).map(<[u32]>::to_vec).ok_or_else(|| {
                PyException::type_error(&format!(
                    "expected str, bytes or os.PathLike object, not {}",
                    value.type_name()
                ))
            })?);
        }
        call(&in_clean(&list))?;
    }
    call(&commit)
}

// ---------------------------------------------------------------- 品質コマンド(1252〜1272 行)

/// 監督が返した値(`outcome`)のうち、受領書と残す出力に使う物。
struct Outcome {
    returncode: PyValue,
    timed_out: bool,
    /// 出力ごとの、全体の sha256・全体の長さ・末尾。`stdout`・`stderr` の順。
    streams: [(String, usize, Vec<u8>); 2],
    method: PyValue,
    scope: PyValue,
}

const STREAMS: [&str; 2] = ["stdout", "stderr"];

impl Outcome {
    /// 型は、監督の部品が確かめている。
    fn new(pairs: &[(Raw, Raw)]) -> Self {
        let field = |name: &str| {
            value::dict_get(pairs, &Raw::str(name))
                .unwrap_or_else(|| unreachable!("監督の結果に {name} が無い"))
        };
        let shown = |name: &str| match field(name) {
            Raw::Str(codes) => codes.clone(),
            _ => unreachable!("監督の結果の {name} が文字列でない"),
        };
        let number = |name: &str| match field(name) {
            Raw::Int(digits) => match digits.strip_prefix('-') {
                Some(digits) => PyInt::from_decimal(true, digits),
                None => PyInt::from_decimal(false, digits),
            },
            _ => unreachable!("監督の結果の {name} が整数でない"),
        };
        let stream = |name: &str| {
            let Raw::Bytes(tail) = field(&format!("{name}_tail")) else {
                unreachable!("監督の結果の {name} の末尾がバイト列でない");
            };
            (
                lossy(&shown(&format!("{name}_sha256"))),
                number(&format!("{name}_bytes")).to_usize_saturating(),
                tail.clone(),
            )
        };
        Self {
            returncode: PyValue::Int(number("returncode")),
            timed_out: matches!(field("timed_out"), Raw::Bool(true)),
            streams: STREAMS.map(stream),
            method: text_of(&lossy(&shown("recovery_method"))),
            scope: text_of(&lossy(&shown("recovery_scope"))),
        }
    }

    /// 受領書の `results` の 1 件(1259〜1264 行)。
    fn result(&self, name: &PyValue, argv: &PyValue) -> PyDict {
        let mut result = PyDict::new();
        result.insert_str("name", name.clone());
        result.insert_str("argv", argv.clone());
        result.insert_str("exit_code", self.returncode.clone());
        for (stream, (sum, _, _)) in STREAMS.iter().zip(&self.streams) {
            result.insert_str(&format!("{stream}_sha256"), text_of(sum));
        }
        result.insert_str("recovery_method", self.method.clone());
        result.insert_str("recovery_scope", self.scope.clone());
        if self.timed_out {
            result.insert_str("exit_code", PyValue::None);
            result.insert_str("error", text_of("timeout"));
        }
        result
    }

    fn succeeded(&self) -> bool {
        !self.timed_out && self.returncode.py_eq(&PyValue::from(0))
    }
}

/// 計画の 1 件の `name` と `argv`。形は、流す直前に見る(1254 行)。
fn command_parts(command: &PyValue) -> Result<(&PyValue, &PyValue, Vec<&[u32]>), PyException> {
    let parts = || {
        let command = command.as_dict()?;
        let name = command.get_str("name")?;
        let argv = command.get_str("argv")?;
        let words: Option<Vec<&[u32]>> = argv.as_list()?.iter().map(as_text).collect();
        let words = words?;
        let valid = !as_text(name)?.is_empty()
            && !words.is_empty()
            && !words.iter().any(|word| word.contains(&0));
        valid.then_some((name, argv, words))
    };
    parts().ok_or_else(|| guard_error("品質コマンドの name/argv が不正"))
}

fn recovery_error(message: &[u32]) -> PyException {
    exception(RECOVERY_ERROR, message.to_vec())
}

fn run_error(error: RunError) -> PyException {
    match error {
        RunError::Recovery(message) | RunError::Interrupted(message) => {
            recovery_error(&cps(&message))
        }
        RunError::Unwrapped { kind, message } => PyException::new(&kind, &message),
    }
}

/// 品質コマンド 1 件を流す所が使う物。
struct Runner<'a> {
    executable: &'a Executable,
    timeout: PyNumber,
    clean: PathBuf,
    env: Vec<(OsString, OsString)>,
}

impl Runner<'_> {
    /// 自分の実行ファイルが、起動の直後と同じか。違えば、コピーを残して止まる。
    fn verified(&self, guard: &mut Guard<'_>, site: &'static str) -> Result<OsString, PyException> {
        guard.through(site, None, |_| {
            let path = self.executable.verified();
            path.map(|path| OsString::from_vec(path.to_vec()))
                .map_err(|error| recovery_error(error.message.as_codepoints()))
        })
    }

    /// 旧 `helper.run_command(argv, clean, env, timeout, record, stop, keep=KEEP_OUTPUT_BYTES)`。
    fn run(
        &self,
        guard: &mut Guard<'_>,
        words: &[&[u32]],
        record: &PyPath,
        stop: &StopSignals,
    ) -> Result<Outcome, PyException> {
        guard.through(r4v3::COMMAND, None, |guard| {
            let program = self.verified(guard, sites::EXE_BEFORE_MONITOR)?;
            let mut argv = Vec::with_capacity(words.len());
            for word in words {
                match encode_fs(word) {
                    Ok(word) => argv.push(OsString::from_vec(word)),
                    Err(failure) => {
                        return Err(unencodable(record, stop, encode_error(&failure)));
                    }
                }
            }
            let monitor = Monitor {
                program,
                prefix: vec![OsString::from(CHECK_PROCESS_ARGUMENT)],
            };
            let context = json_context();
            let request = RunRequest {
                argv: &argv,
                cwd: Some(&self.clean),
                env: Some(&self.env),
                timeout: self.timeout.clone(),
                directory: &os_path(record)?,
                grace: PyNumber::Float(0.2),
                method: None,
                keep: KEEP_OUTPUT_BYTES,
                monitor: &monitor,
                int_max_str_digits: context.max_str_digits,
                caller_frames: context.depth,
                recursion_limit: PYTHON_RECURSION_LIMIT,
            };
            let pairs = run_command(&request, stop).map_err(run_error)?;
            // 監督の子と孫は、ここまでに回収されている。
            self.verified(guard, sites::EXE_AFTER_MONITOR)?;
            Ok(Outcome::new(&pairs))
        })
    }
}

/// バイトへ直せない引数。監督の部品はバイトの列だけを受けるので、旧版が起動の途中で止まるまでの動きを写す。
fn unencodable(record: &PyPath, stop: &StopSignals, error: PyException) -> PyException {
    if let Err(stopped) = stop.check() {
        return run_error(stopped);
    }
    let wrapped = |error: PyException| {
        recovery_error(&concat(&[&lit(WRAP_PREFIX), error.message.as_codepoints()]))
    };
    for stream in STREAMS {
        let path = record.join(&lit(stream));
        let made = os_path(&path).and_then(|place| {
            File::create(place).map_err(|error| from_io(&error, Some(&path.to_cps())))
        });
        if let Err(error) = made {
            return wrapped(error);
        }
    }
    wrapped(error)
}

/// 流した結果。止まっても、その前までに分かったことを後始末が使う。
struct Progress {
    /// 監督の子と孫の回収を確かめたか(旧版の `confirmed`)。
    confirmed: bool,
    results: Vec<PyDict>,
    failed: Vec<(usize, Outcome)>,
    table: Table,
}

struct Workspace {
    clean: PyPath,
    control: PyPath,
}

/// 流す対象。
struct Job<'a> {
    executable: &'a Executable,
    context: &'a Context,
    commands: &'a [PyValue],
    timeout: PyNumber,
    place: Workspace,
}

/// 停止の信号を記録している間の処理(1213〜1272 行)。
fn run_all(
    guard: &mut Guard<'_>,
    job: &Job<'_>,
    stop: &StopSignals,
    progress: &mut Progress,
) -> Result<(), PyException> {
    // 記録に入る前に届いた `SIGINT`。
    guard.check()?;
    let Job { context, place, .. } = job;
    let clean = &place.clean;
    each_committed(&context.saved, |entry| {
        copy_entry(guard, context, clean, entry)
    })?;
    let env = clean_environment(&guard.environ);
    let real = resolve(guard, clean, false)?;
    let copies = [fs_bytes(&clean.to_cps())?, fs_bytes(&real.to_cps())?];
    progress.table = mask_table(&guard.environ, &copies);
    build_repository(guard, &env, &context.saved, clean)?;
    let owned = |raw: &[u8]| OsString::from_vec(raw.to_vec());
    let runner = Runner {
        executable: job.executable,
        timeout: job.timeout.clone(),
        clean: os_path(clean)?,
        env: env
            .iter()
            .map(|(name, value)| (owned(name), owned(value)))
            .collect(),
    };
    for (index, command) in job.commands.iter().enumerate() {
        stop.check().map_err(run_error)?;
        let (name, argv, words) = command_parts(command)?;
        let record = place.control.join(&lit(&index.to_string()));
        mkdir(guard, &record, false, false, 1)?;
        progress.confirmed = false;
        let outcome = runner.run(guard, &words, &record, stop)?;
        progress.confirmed = true;
        stop.check().map_err(run_error)?;
        progress.results.push(outcome.result(name, argv));
        let timed_out = outcome.timed_out;
        if !outcome.succeeded() {
            progress.failed.push((index, outcome));
        }
        if timed_out {
            break;
        }
    }
    stop.check().map_err(run_error)
}

/// `except` の 2 つ(1273〜1278 行)。コピーを残すときは、場所を文に足す。
fn explained(error: PyException, confirmed: bool, signal: i32, place: &Workspace) -> PyException {
    let common = ["OSError", "ValueError", "SubprocessError"];
    let unsure = !confirmed || signal != 0;
    if error.type_name != RECOVERY_ERROR
        && !(unsure && common.iter().any(|base| error.is_instance(base)))
    {
        return error;
    }
    let message = concat(&[
        error.message.as_codepoints(),
        &lit("; 検証用コピーを保持: "),
        &place.clean.to_cps(),
        &lit("; 診断: "),
        &place.control.to_cps(),
    ]);
    let mut kept = exception(super::GUARD_ERROR, message).during(error);
    kept.explicit_cause = true;
    kept
}

/// 停止の信号を記録しながら流し、後始末までする(1211〜1281 行)。
fn run_in_copy(guard: &mut Guard<'_>, job: &Job<'_>) -> Result<Progress, PyException> {
    let mut progress = Progress {
        confirmed: true,
        results: Vec::new(),
        failed: Vec::new(),
        table: Table::default(),
    };
    let stop = StopSignals::enter();
    let result = run_all(guard, job, &stop, &mut progress);
    let left = guard.through(r4v3::SIGNALS, None, |_| {
        drop(stop);
        Ok(())
    });
    // 最後の確かめの後に届いた信号も拾うため、記録をやめた後の番号だけを使う。
    let signal = Real::new().first_signal();
    let result = match (result, left) {
        (Err(first), Err(second)) => Err(second.during(first)),
        (result, left) => result.and(left),
    };
    let result = result.map_err(|error| explained(error, progress.confirmed, signal, &job.place));
    if progress.confirmed && signal == 0 {
        let removed =
            rmtree(guard, &job.place.clean).and_then(|()| rmtree(guard, &job.place.control));
        if let Err(error) = removed {
            return Err(match result {
                Err(first) => error.during(first),
                Ok(()) => error,
            });
        }
    }
    result.map(|()| progress)
}

// ---------------------------------------------------------------- 入口

/// 旧版の `timeout` の確かめ(1184〜1189 行)。
fn valid_timeout(value: &PyValue) -> Option<PyNumber> {
    let PyValue::Int(value) = value else {
        return None;
    };
    // 大きすぎる整数は `float` にできない(旧版の `OverflowError`)。
    let positive = !value.is_negative() && !value.is_zero() && value.to_f64().is_ok();
    let digits = value.to_decimal(0).ok()?;
    positive.then_some(PyNumber::Int(digits))
}

/// 旧版 `kept_path`(1179 行)。`out` には名前がある(無ければ `safe_output` が先に止める)。
fn kept_path(out: &PyPath, index: usize, stream: &str) -> PyPath {
    let name = concat(&[&out.name(), &lit(&format!(".{index}.{stream}"))]);
    out.parent().join(&name)
}

/// 失敗した 1 件の出力を、伏せ字にして残す(1284〜1295 行)。
fn keep_output(
    guard: &mut Guard<'_>,
    root: &PyPath,
    out: &PyPath,
    index: usize,
    outcome: &Outcome,
    table: &Table,
    result: &mut PyDict,
) -> Result<(), PyException> {
    let shown = |value: &PyValue| dumps(value, DumpOptions::RECEIPT, json_context());
    let mut kept = PyDict::new();
    for (stream, (_, total, tail)) in STREAMS.iter().zip(&outcome.streams) {
        let (data, start) = guard.through(r4v3::KEPT_PART, None, |_| {
            Ok(kept_part(tail, *total, table))
        })?;
        let path = kept_path(out, index, stream);
        safe_output(guard, &path, root)?;
        create_bytes(guard, &path, &data)?;
        let mut entry = PyDict::new();
        entry.insert_str("file", text(path.name()));
        entry.insert_str("sha256", text_of(&sha_hex(&data)));
        entry.insert_str("total_bytes", PyValue::from(*total as i64));
        entry.insert_str("kept_from_byte", PyValue::from(start as i64));
        kept.insert_str(stream, PyValue::Dict(entry));
        let line = concat(&[
            &lit("品質コマンドの出力を残した: "),
            &shown(get(result, "name")?)?,
            &lit(&format!(" {stream} ")),
            &shown(&text(path.to_cps()))?,
        ]);
        guard.print_error(&line)?;
    }
    result.insert_str("kept_output", PyValue::Dict(kept));
    Ok(())
}

/// 旧版 `run_checks`(1183 行)。
pub fn run_checks(
    guard: &mut Guard<'_>,
    executable: &Executable,
    args: &Args,
) -> Result<i64, PyException> {
    let _frame = frame();
    let Some(timeout) = valid_timeout(&args.value("timeout")) else {
        return raise("timeout は有限の正の整数が必要");
    };
    let context = read_context(guard, args)?;
    let root = &context.root;
    let unchanged = |guard: &mut Guard<'_>| {
        guard.through(r4v3::CHECK_CURRENT, None, |guard| {
            check_current(guard, args, &context)
        })
    };
    if !unchanged(guard)? {
        return raise("品質実行前に集合が変わった");
    }
    let label = "品質コマンド計画";
    let plan = args.path("checks_file")?;
    public_path(guard, root, &plan, &context.patterns[1..], label)?;
    let expected = args.value("expect_checks_sha256");
    let plan = load_json(guard, &absolute(&plan)?, &expected, label)?;
    let commands = plan.get_str("commands").and_then(PyValue::as_list);
    let Some(commands) = commands.filter(|commands| !commands.is_empty()) else {
        return raise("品質コマンド計画が空");
    };
    let out = absolute(&args.path("out")?)?;
    safe_output(guard, &out, root)?;
    for index in 0..commands.len() {
        for stream in STREAMS {
            safe_output(guard, &kept_path(&out, index, stream), root)?;
        }
    }
    let mut directory = None;
    let job = Job {
        executable,
        context: &context,
        commands,
        timeout,
        place: Workspace {
            clean: mkdtemp(guard, &mut directory, "review-guard-clean-")?,
            control: mkdtemp(guard, &mut directory, "review-guard-checks-")?,
        },
    };
    let progress = run_in_copy(guard, &job)?;
    let Progress {
        mut results,
        failed,
        table,
        ..
    } = progress;
    if !unchanged(guard)? {
        return raise("品質実行中に集合が変わった");
    }
    for (index, outcome) in &failed {
        let result = &mut results[*index];
        keep_output(guard, root, &out, *index, outcome, &table, result)?;
    }
    let mut passed = true;
    for result in &results {
        passed &= get(result, "exit_code")?.py_eq(&PyValue::from(0));
    }
    let mut receipt = PyDict::new();
    receipt.insert_str("kind", text_of("direct-checks"));
    let binding = get(&context.saved, "review_binding_sha256")?;
    receipt.insert_str("review_binding_sha256", binding.clone());
    receipt.insert_str("clean_checkout", PyValue::from(true));
    receipt.insert_str("plan_sha256", expected);
    let results = results.into_iter().map(PyValue::Dict).collect();
    receipt.insert_str("results", PyValue::List(results));
    guard.through(r4v3::OUTPUT_JSON, None, |guard| {
        output_json(guard, &out, &receipt, root, "CHECKS")
    })?;
    Ok(if passed { 0 } else { 1 })
}

#[cfg(test)]
mod tests {
    use super::super::inject::Inject;
    use super::super::testing::{Scratch, args, guard, message, pypath};
    use super::*;
    use dev_workflow_platform::environment_guard as os;
    use std::os::unix::fs::symlink;

    /// 決まった名前を順に渡す。
    struct Names(Vec<&'static str>);

    impl Inject for Names {
        fn temp_name(&mut self) -> Option<String> {
            Some(self.0.remove(0).to_owned())
        }
    }

    fn guard_in(dir: &Scratch) -> Guard<'static> {
        let mut held = guard();
        held.environ.insert(b"TMPDIR", dir.0.as_os_str().as_bytes());
        held
    }

    #[test]
    fn temporary_folders_are_new_private_and_random() {
        let dir = Scratch::new();
        let mut held = guard_in(&dir);
        let mut place = None;
        let first = mkdtemp(&mut held, &mut place, "a-").unwrap();
        // 置き場は 1 回だけ決める。
        held.environ.insert(b"TMPDIR", b"/nonexistent");
        let second = mkdtemp(&mut held, &mut place, "a-").unwrap();
        assert_ne!(first, second);
        for made in [&first, &second] {
            assert_eq!(made.parent(), pypath(&dir.0));
            let name = lossy(&made.name());
            let name = name.strip_prefix("a-").unwrap();
            assert!(
                name.len() == 8
                    && name
                        .bytes()
                        .all(|b| b"_".contains(&b) || b.is_ascii_alphanumeric())
            );
            let mode = os_path(made).unwrap().metadata().unwrap().mode();
            assert_eq!(mode & 0o7777, 0o700);
        }
        // 試しのファイルは残らない。
        assert_eq!(std::fs::read_dir(&dir.0).unwrap().count(), 2);
    }

    #[test]
    fn a_taken_name_is_skipped_and_never_reused() {
        let dir = Scratch::new();
        dir.write("a-aaaaaaaa/kept", b"x");
        symlink("elsewhere", dir.0.join("a-bbbbbbbb")).unwrap();
        let mut held = guard_in(&dir);
        held.inject = Box::new(Names(vec!["aaaaaaaa", "bbbbbbbb", "cccccccc"]));
        let made = mkdtemp(&mut held, &mut None, "a-").unwrap();
        assert_eq!(made, dir.path("a-cccccccc"));
        assert!(!dir.0.join("elsewhere").exists() && dir.0.join("a-aaaaaaaa/kept").exists());
    }

    #[test]
    fn unusable_places_are_skipped_in_the_legacy_order() {
        let dir = Scratch::new();
        dir.write("file", b"");
        std::fs::create_dir(dir.0.join("good")).unwrap();
        let mut held = guard();
        let set = |held: &mut Guard<'_>, name: &[u8], value: &str| {
            let value = dir.0.join(value);
            held.environ.insert(name, value.as_os_str().as_bytes());
        };
        set(&mut held, b"TMPDIR", "file");
        set(&mut held, b"TEMP", "missing");
        set(&mut held, b"TMP", "x/..//good/.");
        assert_eq!(
            usable_directory(&mut held).unwrap(),
            dir.path("good").to_cps()
        );
        assert_eq!(lossy(&abspath(&cps("//a/../..//b/")).unwrap()), "//b");
        assert_eq!(lossy(&joined(&cps("/"), "n")), "/n");
    }

    #[test]
    fn removal_never_follows_links_and_stops_at_the_first_error() {
        let dir = Scratch::new();
        dir.write("outside/kept", b"x");
        dir.write("root/a/b/f", b"x");
        symlink(dir.0.join("outside"), dir.0.join("root/a/link")).unwrap();
        symlink("outside", dir.0.join("top")).unwrap();
        // 根がリンクなら、先もリンクも消さない。
        let found = message(rmtree(&mut guard(), &dir.path("top")));
        assert_eq!(found, "Cannot call rmtree on a symbolic link");
        rmtree(&mut guard(), &dir.path("root")).unwrap();
        assert!(!dir.0.join("root").exists() && dir.0.join("outside/kept").exists());
        let found = message(rmtree(&mut guard(), &dir.path("outside/kept")));
        let shown = dir.0.join("outside/kept");
        let expected = format!(
            "[Errno 20] Not a directory: PosixPath('{}')",
            shown.display()
        );
        assert_eq!(found, expected);
        let mode = |mode| {
            std::fs::set_permissions(dir.0.join("outside"), std::fs::Permissions::from_mode(mode))
                .unwrap()
        };
        mode(0o500);
        let found = message(rmtree(&mut guard(), &dir.path("outside")));
        mode(0o700);
        assert_eq!(found, "[Errno 13] Permission denied: 'kept'");
        assert!(shown.exists());
    }

    #[test]
    fn removal_and_creation_stop_at_the_legacy_depth() {
        // 検査のスレッドのスタックは、本体のスレッドより小さい。
        let thread = std::thread::Builder::new().stack_size(super::super::STACK_BYTES);
        thread
            .spawn(stop_at_the_legacy_depth)
            .unwrap()
            .join()
            .unwrap();
    }

    /// `root` の下へ `d` を 1 段ずつ `count` 段たどり、たどれた段の数を返す。`make` なら、作りながらたどる。
    /// 全体のパスは Mac の上限(1,024 バイト)を超えるので、1 段ずつ fd で開く。
    fn walk(root: &std::path::Path, count: usize, make: bool) -> usize {
        let mut held = std::os::fd::OwnedFd::from(File::open(root).unwrap());
        for depth in 0..count {
            if make {
                os::mkdir_at(held.as_fd(), b"d", 0o755).unwrap();
            }
            match open_dir_at(held.as_fd(), b"d") {
                Ok(next) => held = next,
                Err(error) => {
                    assert_eq!(error.kind(), std::io::ErrorKind::NotFound);
                    return depth;
                }
            }
        }
        count
    }

    fn stop_at_the_legacy_depth() {
        let dir = Scratch::new();
        // 根から数えて `RMTREE_DEPTH` 段のフォルダは、空なら消せる。
        for (count, removed) in [(RMTREE_DEPTH, true), (RMTREE_DEPTH + 1, false)] {
            let root = dir.0.join("r");
            std::fs::create_dir(&root).unwrap();
            assert_eq!(walk(&root, count, true), count);
            let result = rmtree(&mut guard(), &dir.path("r"));
            assert_eq!(
                result.is_ok(),
                removed,
                "{:?}",
                result.map_err(|e| e.type_name)
            );
            if let Err(error) = result {
                assert_eq!(error.type_name, "RecursionError");
                assert_eq!(walk(&root, count, false), count);
                std::fs::remove_dir_all(&root).unwrap();
            }
            assert!(!root.exists());
        }
        for (count, made) in [(MKDIR_DEPTH - 1, true), (MKDIR_DEPTH, false)] {
            let root = dir.0.join("m");
            std::fs::create_dir(&root).unwrap();
            let path = pypath(&root.join(vec!["d"; count].join("/")));
            let result = mkdir(&mut guard(), &path, true, true, 1);
            if cfg!(target_os = "macos") {
                // Mac では、この段の数に届く前にパスの上限に当たる。親を作らずに、1 回目の誤りで止まる。
                let found = message(result);
                assert!(
                    found.starts_with("[Errno 63] File name too long: '"),
                    "{found}"
                );
                assert_eq!(walk(&root, count, false), 0);
            } else {
                assert_eq!(result.is_ok(), made);
                assert_eq!(walk(&root, count, false), if made { count } else { 0 });
            }
            std::fs::remove_dir_all(&root).unwrap();
        }
        let found = message(mkdir(&mut guard(), &dir.path(""), false, false, 1));
        assert!(found.starts_with("[Errno 17] File exists: '"), "{found}");
    }

    #[test]
    fn the_place_is_shown_only_when_the_copy_is_kept() {
        let place = Workspace {
            clean: PyPath::new(&cps("/t/c")),
            control: PyPath::new(&cps("/t/k")),
        };
        let told = "; 検証用コピーを保持: /t/c; 診断: /t/k";
        for (name, confirmed, signal, shown) in [
            (RECOVERY_ERROR, true, 0, true),
            (RECOVERY_ERROR, false, 0, true),
            ("FileNotFoundError", true, 0, false),
            ("FileNotFoundError", false, 0, true),
            ("CalledProcessError", true, 15, true),
            ("UnicodeEncodeError", true, 2, true),
            ("GuardError", true, 2, false),
            ("KeyError", false, 2, false),
            ("OverflowError", false, 0, false),
        ] {
            let error = explained(PyException::new(name, "x"), confirmed, signal, &place);
            let text = lossy(error.message.as_codepoints());
            assert_eq!(
                text,
                format!("x{}", if shown { told } else { "" }),
                "{name}"
            );
            assert_eq!(error.type_name, if shown { "GuardError" } else { name });
        }
        let error = run_error(RunError::Interrupted("終了通知 2 を受けた".to_owned()));
        assert_eq!(error.type_name, RECOVERY_ERROR);
    }

    #[test]
    fn the_timeout_is_a_positive_integer_that_fits_in_a_float() {
        let zeros = |count: usize| format!("1{}", "0".repeat(count));
        for (text, valid) in [
            ("1", true),
            ("0", false),
            ("-1", false),
            (&zeros(308)[..], true),
            (&zeros(309)[..], false),
        ] {
            let line = [
                "run-checks",
                "--cwd",
                "/",
                "--state",
                "/s",
                "--exclude-ere",
                "x",
                "--expect-state-sha256",
                "x",
                "--checks-file",
                "/c",
                "--expect-checks-sha256",
                "x",
                "--out",
                "/o",
                "--timeout",
                text,
            ];
            assert_eq!(
                valid_timeout(&args(&line).value("timeout")).is_some(),
                valid,
                "{text}"
            );
        }
        assert!(valid_timeout(&PyValue::from(true)).is_none());
    }

    #[test]
    fn a_plan_entry_needs_a_name_and_words() {
        let entry = |name: PyValue, argv: PyValue| {
            let mut entry = PyDict::new();
            entry.insert_str("name", name);
            entry.insert_str("argv", argv);
            PyValue::Dict(entry)
        };
        let words = |list: &[&str]| PyValue::List(list.iter().map(|word| text_of(word)).collect());
        assert!(command_parts(&entry(text_of("a"), words(&["x", ""]))).is_ok());
        for bad in [
            PyValue::from(1),
            PyValue::Dict(PyDict::new()),
            entry(text_of(""), words(&["x"])),
            entry(PyValue::from(1), words(&["x"])),
            entry(text_of("a"), words(&[])),
            entry(text_of("a"), text_of("x")),
            entry(text_of("a"), words(&["x\0"])),
            entry(text_of("a"), PyValue::List(vec![PyValue::from(1)])),
        ] {
            assert_eq!(
                message(command_parts(&bad)),
                "品質コマンドの name/argv が不正"
            );
        }
    }

    #[test]
    fn git_failures_read_like_the_legacy_text() {
        let error = called_process_error("['git', 'x']", 128);
        assert_eq!(
            lossy(error.message.as_codepoints()),
            "Command '['git', 'x']' returned non-zero exit status 128."
        );
        let error = called_process_error("c", -9);
        assert_eq!(
            lossy(error.message.as_codepoints()),
            "Command 'c' died with <Signals.SIGKILL: 9>."
        );
        let error = called_process_error("c", -50);
        assert_eq!(
            lossy(error.message.as_codepoints()),
            "Command 'c' died with unknown signal 50."
        );
        assert!(error.is_instance("SubprocessError"));
    }

    #[test]
    fn only_the_git_variables_are_removed() {
        let mut environ = PythonEnviron::from_entries(Vec::<Vec<u8>>::new());
        for name in ["GIT_DIR", "GIT_CONFIG_COUNT", "GITHUB", "A"] {
            environ.insert(name.as_bytes(), b"x");
        }
        let env = clean_environment(&environ);
        let names: Vec<_> = env
            .iter()
            .map(|(name, _)| String::from_utf8_lossy(name))
            .collect();
        let added = [
            "GIT_CONFIG_NOSYSTEM",
            "GIT_CONFIG_GLOBAL",
            "GIT_NO_LAZY_FETCH",
        ];
        assert_eq!(names, [&["GITHUB", "A"][..], &added].concat());
        assert_eq!(environ.len(), 4);
    }

    const CHILD: &str = "R4V3_UNIT_IGNORED_CHILD_SIGNAL";

    /// `SIGCHLD` を無視した起動でも、`git` の本当の終了値で止まる。プロセス全体の扱いを変えるので、子で確かめる。
    #[test]
    fn an_ignored_child_signal_does_not_hide_a_failure() {
        let number = dev_workflow_platform::implement_guard::SIGCHLD;
        if std::env::var_os(CHILD).is_none() {
            let (_, name) = module_path!().split_once("::").unwrap();
            let name = format!("{name}::an_ignored_child_signal_does_not_hide_a_failure");
            let output = std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", &name, "--nocapture"])
                .env(CHILD, "1")
                .output()
                .unwrap();
            let shown = String::from_utf8_lossy(&output.stdout);
            assert!(
                output.status.success() && shown.contains("1 passed"),
                "{output:?}"
            );
            return;
        }
        os::ignore_signal(number).unwrap();
        assert_eq!(
            super::super::run_process(&["unknown".into()], super::super::Hooks::default()),
            2
        );
        let dir = Scratch::new();
        let stub = dir.write("git", b"#!/bin/sh\nexit 3\n");
        std::fs::set_permissions(&stub, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut held = guard();
        held.environ.insert(b"PATH", dir.0.as_os_str().as_bytes());
        let env = held.environ.clone();
        let found = message(git(&mut held, &env, &[&cps("init")]));
        assert_eq!(
            found,
            "Command '['git', 'init']' returned non-zero exit status 3."
        );
    }
}
