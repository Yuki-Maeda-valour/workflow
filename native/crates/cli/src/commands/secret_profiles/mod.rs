//! `secret-profiles.py --cwd <フォルダ> [--ref <SHA>]…`(機密のパスの和集合を作る)の移植(R4M-1・#605)。
//! 製品の登録表には載せず、検査専用の入口 `examples/integrate_guard_contract.rs` だけが使う。
//!
//! `integrate_guard` を参照しない。旧版の `inspected` と `check` の差し込み口は、別の呼出元(診断)のための物なので移さない。
pub mod args;
mod git;
pub mod process;

use crate::commands::environment_guard::error::{PyException, from_io, strerror};
use crate::commands::environment_guard::pyjson::{DumpOptions, PyCtx, dumps};
use crate::commands::environment_guard::pyops::{as_text, lit};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{cps, encode_error, encode_fs};
use crate::commands::environment_guard::pyvalue::PyValue;
use dev_workflow_core::loop_state::{CodepointString, LegacyIntLimit};
use dev_workflow_core::s3d_profile::codec::strict_utf8;
use dev_workflow_core::s3d_profile::{SnapshotYamlPolicy, snapshot_patterns};
use dev_workflow_platform::diff_snapshot::fs::{ProfileError, current_profile as read_profile};
use dev_workflow_platform::diff_snapshot::{Operations, SyncPoint};
use dev_workflow_platform::publish_guard::PythonEnviron;
use process::{Cps, Inject, Phase, Plain, Startup, Streams, check, point, through};
use std::collections::HashSet;
use std::ffi::OsString;
use std::os::unix::ffi::OsStringExt;
use std::path::{Path, PathBuf};

/// 旧スクリプトの名前。検査専用の入口は、`argv[0]` がこれに完全に一致するときだけ、この部品へ入る。
pub const NAME: &str = "secret-profiles.py";
/// 旧版の `DEFAULT_PATHS`(20 行)。
const DEFAULT_PATHS: [&str; 3] = [".env", ".env.*", ".dev.vars"];
/// 旧版の `PROFILE_PATH`(21 行)。
const PROFILE_PATH: &str = ".claude/project-profile.yml";
const PROFILE_DIR: &str = ".claude";
const PROFILE_NAME: &str = "project-profile.yml";
/// 旧版の `MAX_PROFILE_BYTES`(24 行)。
const MAX_PROFILE_BYTES: usize = 1024 * 1024;
/// 旧版の `GIT_TIMEOUT`(25 行)。
pub const GIT_TIMEOUT: f64 = 10.0;
/// 旧版の `ProfileError` の型名。
const PROFILE_ERROR: &str = "ProfileError";

/// 差し込みの地点。名前は「旧版の関数名:中の呼出し」、右の番号は旧版の行。
pub mod sites {
    pub const SECRET_GIT: &str = "secret_git:run"; // 34
    pub const ROOT_OPEN: &str = "current_profile:open"; // 80
    pub const PROFILE_OPEN: &str = "current_profile_fd:open"; // 96・113
    pub const PROFILE_LSTAT: &str = "current_profile_fd:lstat"; // 103
    pub const PROFILE_FSTAT: &str = "current_profile_fd:fstat"; // 117・136
    pub const PROFILE_READ: &str = "current_profile_fd:read"; // 129

    pub use super::process::{MAIN_RETURN, PRINT}; // 返った直後は 287、`print` は 258・282

    /// この部品だけの地点(`PRINT` と `MAIN_RETURN` は `integrate_guard` の一覧にもある)。
    pub const ALL: [&str; 6] = [
        SECRET_GIT,
        ROOT_OPEN,
        PROFILE_OPEN,
        PROFILE_LSTAT,
        PROFILE_FSTAT,
        PROFILE_READ,
    ];
}

fn profile_error(message: &str) -> PyException {
    PyException::new(PROFILE_ERROR, message)
}

/// `raise ProfileError(message) from cause`。
fn caused(message: &str, cause: PyException) -> PyException {
    let mut error = profile_error(message).during(cause);
    error.explicit_cause = true;
    error
}

/// 検査専用の入口が変える所。製品の経路は [`Hooks::default`]。
pub struct Hooks {
    pub inject: Box<dyn Inject + Send>,
    /// `git` 1 回の上限(秒)。
    pub git_timeout: f64,
    /// 解析の結果だけを出して終わるか。
    pub show_arguments: bool,
}

impl Default for Hooks {
    fn default() -> Self {
        Self {
            inject: Box::new(Plain),
            git_timeout: GIT_TIMEOUT,
            show_arguments: false,
        }
    }
}

/// 1 回の実行の状態。
struct Component<'a> {
    inject: &'a mut dyn Inject,
    environ: &'a PythonEnviron,
    git_timeout: f64,
    /// `str(Path(args.cwd))`。
    root: Cps,
}

/// `root.is_dir()`。無いことを表す誤り(ENOENT・ENOTDIR・EBADF・ELOOP)だけを偽にする。
fn is_dir(root: &[u32], path: &Path) -> Result<bool, PyException> {
    let eloop = dev_workflow_platform::diagnostic::ELOOP;
    match std::fs::metadata(path) {
        Ok(found) => Ok(found.is_dir()),
        Err(error) => match error.raw_os_error() {
            Some(2 | 9 | 20) => Ok(false),
            Some(number) if number == eloop => Ok(false),
            _ => Err(from_io(&error, Some(root))),
        },
    }
}

/// `platform` の読み取りの途中で、旧版の呼出しに当たる地点を通る。
struct Points<'a>(&'a mut dyn Inject, u32);

impl Operations for Points<'_> {
    fn sync(&mut self, at: SyncPoint) -> std::io::Result<()> {
        use Phase::{After, Before};
        let (directory, name) = (cps(PROFILE_DIR), cps(PROFILE_NAME));
        let subject = Some(&name[..]);
        let inject = &mut *self.0;
        let failure = match at {
            SyncPoint::ProfileInspected => {
                inject.skip(sites::PROFILE_OPEN, After, Some(&directory));
                inject.skip(sites::PROFILE_LSTAT, Before, subject);
                inject.at(sites::PROFILE_LSTAT, After, subject);
                inject.at(sites::PROFILE_OPEN, Before, subject)
            }
            SyncPoint::ProfileOpened => {
                inject.skip(sites::PROFILE_OPEN, After, subject);
                inject.skip(sites::PROFILE_FSTAT, Before, subject);
                // 戻った後の地点なので、失敗は起こせない。
                inject.at(sites::PROFILE_FSTAT, After, subject);
                None
            }
            SyncPoint::ProfileReading => {
                if self.1 > 0 {
                    inject.at(sites::PROFILE_READ, After, subject);
                }
                self.1 += 1;
                inject.at(sites::PROFILE_READ, Before, subject)
            }
            SyncPoint::ProfileRead => {
                inject.at(sites::PROFILE_READ, After, subject);
                inject.at(sites::PROFILE_FSTAT, Before, subject)
            }
            _ => None,
        };
        failure.map_or(Ok(()), |errno| {
            Err(std::io::Error::from_raw_os_error(errno))
        })
    }
}

/// 旧版 `current_profile`(75 行)。無ければ `None`。
fn current_profile(run: &mut Component<'_>, root: &Path) -> Result<Option<Vec<u8>>, PyException> {
    let parent = "profile の親を安全に開けない";
    let name = run.root.clone();
    let directory = cps(PROFILE_DIR);
    // 2 つのフォルダを開く所の間に口は無いので、両方の地点を、開く前にまとめて通る。どちらの失敗も同じ文になる。
    let points = [
        (sites::ROOT_OPEN, Phase::Before, &name),
        (sites::ROOT_OPEN, Phase::After, &name),
        (sites::PROFILE_OPEN, Phase::Before, &directory),
    ];
    for (site, phase, subject) in points {
        let failure = run.inject.at(site, phase, Some(subject));
        check()?;
        match failure.map(std::io::Error::from_raw_os_error) {
            None => {}
            Some(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Some(error) => return Err(read_failure(&ProfileError::Os(parent, error))),
        }
    }
    let result = read_profile(root, &mut Points(run.inject, 0));
    check()?;
    let raw = result.map_err(|error| read_failure(&error))?;
    if raw.is_some() {
        let subject = cps(PROFILE_NAME);
        let site = sites::PROFILE_FSTAT;
        point(run.inject, site, Phase::After, Some(&subject))?;
    }
    Ok(raw)
}

fn read_failure(error: &ProfileError) -> PyException {
    let text = |error: &std::io::Error| strerror(error.raw_os_error().unwrap_or(0));
    let failure = profile_error(&error.text(text));
    match error {
        ProfileError::Text(_) => failure,
        ProfileError::Os(_, cause) | ProfileError::Bare(cause) => {
            let mut failure = failure.during(from_io(cause, None));
            failure.explicit_cause = true;
            failure
        }
    }
}

/// 旧版 `paths_from_yaml`(188 行)。
fn paths_from_yaml(
    raw: &[u8],
    source: &str,
    max_str_digits: usize,
) -> Result<Vec<CodepointString>, PyException> {
    let limit = i64::try_from(max_str_digits).unwrap_or(i64::MAX);
    let limit = LegacyIntLimit::from_python_value(limit).expect("起動時に確かめた値");
    snapshot_patterns(raw, SnapshotYamlPolicy::python_3_10(limit))
        .map_err(|error| profile_error(&format!("{source} {}", error.message())))
}

/// 旧版の `main` の `try` の中。戻り値は NUL で終わる一覧。
fn union(
    run: &mut Component<'_>,
    root: &Path,
    refs: &[PyValue],
    max_str_digits: usize,
) -> Result<Vec<u8>, PyException> {
    let length = git::hash_length(run)?;
    let mut commits = Vec::new();
    for value in refs {
        let Some(value) = as_text(value) else {
            // 旧 `re.fullmatch` に一覧を渡した形。
            return Err(PyException::type_error(
                "expected string or bytes-like object",
            ));
        };
        commits.extend(git::commit_ref(run, value, length)?);
    }
    let mut values: Vec<CodepointString> = DEFAULT_PATHS
        .into_iter()
        .map(CodepointString::from)
        .collect();
    if let Some(raw) = current_profile(run, root)? {
        values.extend(paths_from_yaml(&raw, "現在", max_str_digits)?);
    }
    for commit in &commits {
        if let Some(raw) = git::ref_profile(run, commit)? {
            let source = format!("参照 {commit}");
            values.extend(paths_from_yaml(&raw, &source, max_str_digits)?);
        }
    }
    let mut seen = HashSet::new();
    values.retain(|value| seen.insert(value.clone()));
    let mut out = Vec::new();
    for value in &values {
        let raw = strict_utf8(value)
            .map_err(|error| PyException::new("UnicodeEncodeError", &error.message()))?;
        out.extend(raw);
        out.push(0);
    }
    Ok(out)
}

/// 旧版 `main`(251 行)。
fn main(startup: Startup, streams: &mut Streams, mut hooks: Hooks) -> Result<i64, PyException> {
    let code = body(&startup, streams, &mut hooks)?;
    let inject = hooks.inject.as_mut();
    point(inject, sites::MAIN_RETURN, Phase::Before, None)?;
    Ok(code)
}

/// `print(line, file=sys.stderr)`。
fn print(inject: &mut dyn Inject, streams: &mut Streams, line: &[u32]) -> Result<(), PyException> {
    through(inject, sites::PRINT, None, || streams.print_error(line))
}

fn body(startup: &Startup, streams: &mut Streams, hooks: &mut Hooks) -> Result<i64, PyException> {
    let args = match args::parse(&startup.arguments, &startup.arg_env) {
        Ok(args) => args,
        Err(exit) => return streams.show_exit(&exit),
    };
    if hooks.show_arguments {
        let shown = PyValue::Dict(args.to_dict());
        let mut line = dumps(&shown, DumpOptions::SORT_KEY, PyCtx::new(2))?;
        line.push(0x0a);
        streams.write(&line)?;
        return Ok(0);
    }
    let Some(cwd) = as_text(&args.cwd) else {
        return Err(PyException::type_error(
            "expected str, bytes or os.PathLike object, not list",
        ));
    };
    let root = PyPath::new(cwd).to_cps();
    let raw = encode_fs(&root).map_err(|failure| encode_error(&failure))?;
    let path = PathBuf::from(OsString::from_vec(raw));
    if !is_dir(&root, &path)? {
        let line = cps("ERROR [secret-profile] --cwd がディレクトリでない");
        print(hooks.inject.as_mut(), streams, &line)?;
        return Ok(2);
    }
    let mut run = Component {
        inject: hooks.inject.as_mut(),
        environ: &startup.environ,
        git_timeout: hooks.git_timeout,
        root,
    };
    let result = union(&mut run, &path, &args.refs, startup.max_str_digits)
        .and_then(|raw| streams.write_buffer(&raw));
    match result {
        Ok(()) => Ok(0),
        Err(error) if error.type_name == PROFILE_ERROR => {
            let line = [
                &lit("ERROR [secret-profile] "),
                error.message.as_codepoints(),
            ]
            .concat();
            print(run.inject, streams, &line).map_err(|failure| failure.during(error))?;
            Ok(20)
        }
        Err(error) => Err(error),
    }
}

/// 旧版を `python3 -B secret-profiles.py <arguments>` で起動したときと同じ流れ。戻り値は終了値。
pub fn run_process(arguments: &[OsString], hooks: Hooks) -> u8 {
    let main = move |startup: Startup, streams: &mut Streams| main(startup, streams, hooks);
    process::run_process(NAME, arguments, Box::new(main))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::subcommand_args::ArgEnv;
    use std::process::Command;
    use std::sync::atomic::{AtomicU32, Ordering};

    struct Scratch(PathBuf);

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    impl Scratch {
        fn new() -> Self {
            static NEXT: AtomicU32 = AtomicU32::new(0);
            let number = NEXT.fetch_add(1, Ordering::Relaxed);
            let name = format!("r4m-secret-{}-{number}", std::process::id());
            let base = std::env::temp_dir().join(name);
            std::fs::create_dir_all(&base).unwrap();
            let dir = Self(base);
            dir.git(&["init", "-q"]);
            dir
        }

        fn git(&self, args: &[&str]) -> String {
            let done = Command::new("git")
                .arg("-C")
                .arg(&self.0)
                .args(["-c", "user.name=t", "-c", "user.email=t@example.invalid"])
                .args(args)
                .env("GIT_CONFIG_GLOBAL", "/dev/null")
                .output()
                .unwrap();
            assert!(done.status.success(), "{args:?}");
            String::from_utf8(done.stdout).unwrap().trim().to_owned()
        }

        fn profile(&self, text: &str) {
            std::fs::create_dir_all(self.0.join(PROFILE_DIR)).unwrap();
            std::fs::write(self.0.join(PROFILE_PATH), text).unwrap();
        }

        fn commit(&self) -> String {
            self.git(&["add", "-A"]);
            self.git(&["commit", "-q", "--allow-empty", "-m", "c"]);
            self.git(&["rev-parse", "HEAD"])
        }

        /// 終了値と標準出力。
        fn run(&self, refs: &[&str]) -> Result<(i64, String), PyException> {
            self.started(refs, b"UTC0")
        }

        fn started(&self, refs: &[&str], zone: &[u8]) -> Result<(i64, String), PyException> {
            let path = self.0.with_extension("out");
            let file = std::fs::File::create(&path).unwrap();
            let mut arguments = vec!["--cwd", self.0.to_str().unwrap()];
            for name in refs {
                arguments.extend(["--ref", name]);
            }
            let mut startup = Startup {
                environ: PythonEnviron::from_process(),
                arg_env: ArgEnv {
                    columns: None,
                    terminal_columns: 80,
                    max_str_digits: 4300,
                },
                max_str_digits: 4300,
                docstrings: true,
                child_status_lost: false,
                arguments: arguments.into_iter().map(cps).collect(),
            };
            startup.environ.insert(b"TZ", zone);
            let mut streams = Streams::capture(Box::leak(Box::new(file)));
            let run =
                |startup: Startup, streams: &mut Streams| main(startup, streams, Hooks::default());
            let code = process::start(startup, &mut streams, Box::new(run));
            let out = std::fs::read_to_string(&path).unwrap();
            std::fs::remove_file(&path).unwrap();
            Ok((code?, out.replace('\0', "|")))
        }
    }

    fn answer(code: i64, out: &str) -> Result<(i64, String), PyException> {
        Ok((code, out.to_owned()))
    }

    #[test]
    fn the_union_keeps_the_order_and_drops_repeats() {
        let dir = Scratch::new();
        assert_eq!(dir.run(&[]), answer(0, ".env|.env.*|.dev.vars|"));
        dir.profile("secret_paths: [b, .env]\n");
        let first = dir.commit();
        dir.profile("secret_paths: [c, b]\n");
        let second = dir.commit();
        dir.profile("secret_paths: [a, a]\n");
        let empty = dir.git(&["hash-object", "-t", "tree", "/dev/null"]);
        assert_eq!(
            dir.run(&[&second, &empty, &first]),
            answer(0, ".env|.env.*|.dev.vars|a|c|b|")
        );
    }

    #[test]
    fn unreadable_input_is_refused_without_output() {
        let dir = Scratch::new();
        let head = dir.commit();
        for name in [
            "HEAD",
            "",
            &head[1..],
            &head.to_uppercase(),
            &"1".repeat(40),
        ] {
            assert_eq!(dir.run(&[name]), answer(20, ""), "{name}");
        }
        dir.profile("secret_paths: [\n");
        assert_eq!(dir.run(&[]), answer(20, ""));
        std::fs::remove_file(dir.0.join(PROFILE_PATH)).unwrap();
        std::os::unix::fs::symlink("x", dir.0.join(PROFILE_PATH)).unwrap();
        assert_eq!(dir.run(&[]), answer(20, ""));
        std::fs::remove_dir_all(&dir.0).unwrap();
        assert_eq!(dir.run(&[]), answer(2, ""));
        std::fs::create_dir(&dir.0).unwrap();
    }

    #[test]
    fn a_glob_that_is_not_utf_8_stops_everything() {
        let dir = Scratch::new();
        dir.profile("secret_paths: [good, \"\\uD800\"]\n");
        assert_eq!(dir.run(&[]).unwrap_err().type_name, "UnicodeEncodeError");
    }

    // Mac は、libc がプロセスの環境の `TZ` を読む。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_broken_time_zone_stops_before_the_arguments() {
        let dir = Scratch::new();
        let mut raw = b"TZif".to_vec();
        raw.extend([0; 40]);
        let zone = dir.0.join("zone");
        std::fs::write(&zone, raw).unwrap();
        let found = dir.started(&["bad"], zone.to_str().unwrap().as_bytes());
        assert_eq!(found.unwrap_err().type_name, "RuntimeError");
    }
}
