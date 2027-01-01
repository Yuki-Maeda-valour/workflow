//! 子の起動(旧版 148〜181・184〜189 行)。外部のプログラムは `git` と `grep` だけで、旧版が起動する 3 つのスクリプトの
//! 代わりに、自分の実行ファイルを `argv[0]` を変えて起動する。
//!
//! 子の標準エラーは、認証の入った URL を含みうるので、どの経路でも利用者へ出さない。
use super::inject::{Inject, Phase, sites};
use super::{Failure, Guard, Result, fail, fail_from};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pystr::cps;
use crate::commands::secret_profiles::NAME as SECRET_PROFILES;
use crate::commands::secret_profiles::process::{Launch, is_child_failure, launch, point, through};
use dev_workflow_core::git_env::{self, Pair, Refusal};
use dev_workflow_platform::adopt_candidate::own_executable_path;
use dev_workflow_platform::environment_guard::take_sigint;
use dev_workflow_platform::publish_guard::{Completed, PythonEnviron};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

/// 事前検査と ERE への変換の子の `argv[0]`。検査専用の入口は、これに完全に一致するときだけ S3D の入口へ入る。
pub const DIFF_SNAPSHOT: &str = "diff-snapshot.sh";
/// origin の確かめの子の `argv[0]`。同じく、完全に一致するときだけ R4N の部品の入口へ入る。
pub const ORIGIN_REPO: &str = "origin-repo.py";
/// 設定の確認値の子の `argv[0]`。同じく R4N の部品の入口へ入る。
pub const CONFIG_DIGEST: &str = "git-config-digest.py";

/// 旧版の `SAFE_GIT_PREFIX`(51 行)。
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
/// 旧版の `FS_FLAGS`(71 行)。
pub const FS_FLAGS: [&str; 4] = ["-c", "core.filemode=true", "-c", "core.symlinks=true"];
/// 旧版の `MERGE_FLAGS`(67 行)。覚えた解決を使わず、読める印を残し、保守を動かさない。
pub const MERGE_FLAGS: [&str; 8] = [
    "-c",
    "rerere.enabled=false",
    "-c",
    "merge.conflictStyle=diff3",
    "-c",
    "maintenance.auto=false",
    "-c",
    "gc.auto=0",
];

const CHANGED: &str = "自分の実行ファイルが起動の後に変わった";

// ---------------------------------------------------------------- 自分の実行ファイル

/// 装置・番号・大きさ・更新時刻(秒・ナノ秒)・変更時刻(秒・ナノ秒)。リンクはたどる。
type Identity = (u64, u64, u64, (i64, i64), (i64, i64));

fn identity(path: &Path) -> std::io::Result<Identity> {
    let found = std::fs::metadata(path)?;
    Ok((
        found.dev(),
        found.ino(),
        found.size(),
        (found.mtime(), found.mtime_nsec()),
        (found.ctime(), found.ctime_nsec()),
    ))
}

/// 起動の直後に控えた、自分の実行ファイル。控えられなかった理由は、最初に子を起動する所で出す。
pub struct Executable(std::result::Result<(Vec<u8>, Identity), &'static str>);

const UNKNOWN: &str = "自分の実行ファイルを確かめられない";

impl Executable {
    pub fn capture(inject: &mut dyn Inject) -> Self {
        inject.at(sites::EXE_FIRST, Phase::Before, None);
        let result = own_executable_path().map_err(|_| UNKNOWN).and_then(|path| {
            let found = identity(Path::new(OsStr::from_bytes(&path))).map_err(|_| UNKNOWN)?;
            running_file_matches(&found)?;
            Ok((path, found))
        });
        inject.at(sites::EXE_FIRST, Phase::After, None);
        Self(result)
    }

    /// 決まったファイルの控え。
    #[cfg(test)]
    pub fn of(path: &[u8]) -> Self {
        let found = identity(Path::new(OsStr::from_bytes(path))).unwrap();
        Self(Ok((path.to_vec(), found)))
    }

    /// 控えと今の実体を比べ、同じならパスを返す。差し替わった実行ファイルの結果を、合格にしない。
    fn verified(&self) -> Result<Vec<u8>> {
        let (path, first) = self.0.as_ref().map_err(|message| fail(message))?;
        match identity(Path::new(OsStr::from_bytes(path))) {
            Ok(now) if now == *first => Ok(path.clone()),
            Ok(_) => Err(fail(CHANGED)),
            Err(_) => Err(fail(UNKNOWN)),
        }
    }
}

/// Linux では、控えた実体が、動いている実体と同じかも確かめる。`/proc` が無ければ省く。
fn running_file_matches(found: &Identity) -> std::result::Result<(), &'static str> {
    if !cfg!(target_os = "linux") {
        return Ok(());
    }
    match std::fs::metadata("/proc/self/exe") {
        Ok(running) if (running.dev(), running.ino()) == (found.0, found.1) => Ok(()),
        Ok(_) => Err(CHANGED),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err(UNKNOWN),
    }
}

// ---------------------------------------------------------------- 起動

/// `run` を通す子の環境(152 行)。
fn child_environ(environ: &PythonEnviron) -> PythonEnviron {
    let mut env = environ.clone();
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    env.insert(b"GIT_TERMINAL_PROMPT", b"0");
    env.insert(b"GIT_LITERAL_PATHSPECS", b"1");
    env
}

/// 組を作れたか、作れなかったか。
const GIT_ENV_FAILED: &str = "git に渡す環境を作れない";

/// 旧版 `git_env`。作れなければ `None`。前後で、自分の実行ファイルの実体を照らす。
fn make_git_env(
    executable: &Executable,
    env: &PythonEnviron,
    root: &[u8],
    flags: &[&[u8]],
) -> Result<Option<Vec<Pair>>> {
    let path = executable.verified()?;
    let made = git_env::from_child(&path, root, env, flags, &mut take_sigint);
    crate::commands::secret_profiles::process::check()?;
    let pairs = match made {
        Ok(pairs) => Some(pairs),
        Err(Refusal::Refused) => None,
        Err(Refusal::Interrupted) => {
            return Err(crate::commands::secret_profiles::process::interrupt().into());
        }
    };
    executable.verified()?;
    Ok(pairs)
}

/// 旧版 `git_env_for`。`run` の環境に足す組。
fn git_env_for(guard: &mut Guard<'_>, env: &PythonEnviron, flags: &[&[u8]]) -> Result<Vec<Pair>> {
    #[cfg(test)]
    if guard.without_git_env {
        return Ok(Vec::new());
    }
    if let Some(held) = guard.git_envs.get(&guard.root, env, flags) {
        return Ok(held.to_vec());
    }
    let pairs = make_git_env(&guard.executable, env, &guard.root, flags)?
        .ok_or_else(|| fail(GIT_ENV_FAILED))?;
    guard.git_envs.keep(&guard.root, env, flags, pairs.clone());
    Ok(pairs)
}

/// 組を先に作って控える。
pub fn prepare_git_env(guard: &mut Guard<'_>, flags: &[&[u8]]) -> Result<()> {
    let env = child_environ(&guard.environ);
    git_env_for(guard, &env, flags).map(drop)
}

/// 旧版 `git_env_unchanged`。組は git を動かす前の設定の名前なので、後で変わっていれば止まる。
pub fn git_env_unchanged(guard: &mut Guard<'_>) -> Result<()> {
    let env = child_environ(&guard.environ);
    let make = |root: &[u8], flags: &[&[u8]]| make_git_env(&guard.executable, &env, root, flags);
    if guard.git_envs.unchanged(make)? {
        Ok(())
    } else {
        Err(fail("git の設定が取り込みの間に変わった"))
    }
}

/// 旧版 `run`(89 行)の `except`。
fn run_failure(error: PyException) -> Failure {
    if error.is_instance("TimeoutExpired") {
        fail_from("外部コマンドが時間切れ", error)
    } else if is_child_failure(&error) {
        fail_from("外部コマンドを起動できない", error)
    } else {
        error.into()
    }
}

/// 旧版 `git_rc`(160 行)。`extra` は安全用のオプションの後に足す引数。
pub fn git_rc<A: AsRef<[u8]>>(
    guard: &mut Guard<'_>,
    extra: &[&str],
    args: &[A],
    seconds: f64,
) -> Result<(i32, Vec<u8>)> {
    git_rc_with(guard, extra, args, seconds, &[])
}

/// `git_rc` の、組を作る子に `flags` を渡す形。`config` は、組の無い元の設定を読む。
fn git_rc_with<A: AsRef<[u8]>>(
    guard: &mut Guard<'_>,
    extra: &[&str],
    args: &[A],
    seconds: f64,
    flags: &[&[u8]],
) -> Result<(i32, Vec<u8>)> {
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), guard.root.clone()];
    let options = SAFE_GIT_PREFIX.iter().chain(extra);
    argv.extend(options.map(|arg| arg.as_bytes().to_vec()));
    argv.extend(args.iter().map(|arg| arg.as_ref().to_vec()));
    let mut env = child_environ(&guard.environ);
    if args.first().map(AsRef::as_ref) != Some(b"config") {
        for (name, value) in git_env_for(guard, &env, flags)? {
            env.insert(&name, &value);
        }
    }
    let spec = Launch {
        args: &argv,
        env: &env,
        executable: None,
        input: None,
        seconds,
    };
    let subject = cps(&command_name(args));
    let inject = guard.inject.as_mut();
    let done =
        through(inject, sites::RUN, Some(&subject), || launch(&spec)).map_err(run_failure)?;
    Ok((done.returncode, done.stdout))
}

fn command_name<A: AsRef<[u8]>>(args: &[A]) -> String {
    let name = args.first().map(AsRef::as_ref).unwrap_or_default();
    String::from_utf8_lossy(name).into_owned()
}

/// 旧版 `git`(169 行)。0 でない終了値は失敗。
pub fn git<A: AsRef<[u8]>>(guard: &mut Guard<'_>, extra: &[&str], args: &[A]) -> Result<Vec<u8>> {
    let done = git_rc(guard, extra, args, guard.limits.git)?;
    succeeded(args, done)
}

fn succeeded<A: AsRef<[u8]>>(args: &[A], (code, out): (i32, Vec<u8>)) -> Result<Vec<u8>> {
    if code != 0 {
        return Err(fail(&format!("git {} が失敗した", command_name(args))));
    }
    Ok(out)
}

/// 通信の上限と `MERGE_FLAGS` を使う `git_rc`(取り込みと、その中断)。
pub fn net_rc<A: AsRef<[u8]>>(guard: &mut Guard<'_>, args: &[A], flags: &[&[u8]]) -> Result<i32> {
    let (code, _) = git_rc_with(guard, &MERGE_FLAGS, args, guard.limits.net, flags)?;
    Ok(code)
}

/// 通信の上限と `MERGE_FLAGS` を使う `git`(fetch と commit)。
pub fn net<A: AsRef<[u8]>>(guard: &mut Guard<'_>, args: &[A], flags: &[&[u8]]) -> Result<()> {
    let done = git_rc_with(guard, &MERGE_FLAGS, args, guard.limits.net, flags)?;
    succeeded(args, done).map(drop)
}

/// 自分の実行ファイルを、`argv[0]` を `name` にして動かす。前後で実体を照らす。
pub fn own(guard: &mut Guard<'_>, name: &str, args: &[&[u8]], seconds: f64) -> Result<Completed> {
    let mut argv = vec![name.as_bytes().to_vec()];
    argv.extend(args.iter().map(|arg| arg.to_vec()));
    let env = child_environ(&guard.environ);
    let subject = cps(name);
    let subject = Some(&subject[..]);
    let inject = guard.inject.as_mut();
    point(inject, sites::RUN, Phase::Before, subject).map_err(run_failure)?;
    point(inject, sites::EXE_BEFORE_SPAWN, Phase::Before, subject)?;
    let path = guard.executable.verified()?;
    let spec = Launch {
        args: &argv,
        env: &env,
        executable: Some(&path),
        input: None,
        seconds,
    };
    let done = launch(&spec).map_err(run_failure)?;
    point(inject, sites::EXE_BEFORE_SPAWN, Phase::After, subject)?;
    point(inject, sites::RUN, Phase::After, subject)?;
    point(inject, sites::EXE_AFTER_WAIT, Phase::Before, subject)?;
    guard.executable.verified()?;
    point(inject, sites::EXE_AFTER_WAIT, Phase::After, subject)?;
    Ok(done)
}

/// 旧版 `precheck`(184 行)。承認の要る物が 1 つでもあれば止まる。
pub fn precheck(guard: &mut Guard<'_>) -> Result<()> {
    let root = guard.root.clone();
    let args = [&b"--cwd"[..], &root, b"--precheck"];
    let done = own(guard, DIFF_SNAPSHOT, &args, guard.limits.precheck)?;
    if done.returncode != 0 || !done.stdout.is_empty() {
        return Err(fail(
            "事前検査が止めた(filter・include・textconv・インデックスの印など、承認が要る設定がある。人が取り込む)",
        ));
    }
    Ok(())
}

/// `git-config-digest.py --dir <root> --expect <digest>`。設定が、控えた値のままかを確かめる。
pub fn config_digest(guard: &mut Guard<'_>, expected: &[u8]) -> Result<()> {
    let root = guard.root.clone();
    let args = [&b"--dir"[..], &root, b"--expect", expected];
    let done = own(guard, CONFIG_DIGEST, &args, guard.limits.tool)?;
    if done.returncode != 0 {
        return Err(fail("git の設定が控えた値と違うか、確かめられない"));
    }
    Ok(())
}

/// `diff-snapshot.sh --print-exclude-ere --exclude-glob <glob>`(212 行)。
pub fn print_exclude_ere(guard: &mut Guard<'_>, glob: &[u8]) -> Result<Completed> {
    let args = [&b"--print-exclude-ere"[..], b"--exclude-glob", glob];
    own(guard, DIFF_SNAPSHOT, &args, guard.limits.tool)
}

/// `secret-profiles.py --cwd <root> [--ref <commit>]`(201〜204 行)。
pub fn secret_profiles(guard: &mut Guard<'_>, commit: Option<&str>) -> Result<Completed> {
    let root = guard.root.clone();
    let mut args = vec![&b"--cwd"[..], &root];
    if let Some(commit) = commit {
        args.extend([&b"--ref"[..], commit.as_bytes()]);
    }
    own(guard, SECRET_PROFILES, &args, guard.limits.tool)
}

/// `origin-repo.py --dir <root>`(旧版の `tool`〈114 行〉)。
pub fn origin_repo(guard: &mut Guard<'_>) -> Result<Vec<u8>> {
    let root = guard.root.clone();
    let args = [&b"--dir"[..], &root];
    let done = own(guard, ORIGIN_REPO, &args, guard.limits.tool)?;
    if done.returncode != 0 {
        return Err(fail("ローカル照合が失敗した"));
    }
    Ok(done.stdout)
}

/// `grep -Eiz -- <expression>`(246 行)。子の環境には `LC_ALL=C` だけを足す。
pub fn grep(guard: &mut Guard<'_>, expression: Vec<u8>, input: &[u8]) -> Result<Completed> {
    let argv = [
        b"grep".to_vec(),
        b"-Eiz".to_vec(),
        b"--".to_vec(),
        expression,
    ];
    let mut env = guard.environ.clone();
    env.insert(b"LC_ALL", b"C");
    let spec = Launch {
        args: &argv,
        env: &env,
        executable: None,
        input: Some(input),
        seconds: guard.limits.grep,
    };
    let subject = cps("grep");
    let site = sites::EXCLUDED_PATHS_RUN;
    through(guard.inject.as_mut(), site, Some(&subject), || {
        launch(&spec)
    })
    .map_err(|error| {
        if is_child_failure(&error) {
            fail_from("機密除外 ERE を実行できない", error)
        } else {
            error.into()
        }
    })
}

#[cfg(test)]
mod tests {
    use super::super::testing::{Once, Scratch, message};
    use super::*;
    use dev_workflow_platform::environment_guard as os;

    const NAMES: [&str; 3] = [
        "GIT_NO_LAZY_FETCH",
        "GIT_TERMINAL_PROMPT",
        "GIT_LITERAL_PATHSPECS",
    ];

    /// 受け取った環境・引数・標準入力を `seen` へ書く `name` を作り、`PATH` の先頭に置く。
    fn recorder(dir: &Scratch, guard: &mut Guard<'_>, name: &str, tail: &str) {
        let seen = dir.0.join("seen");
        let script = format!(
            "#!/bin/sh\n{{ printf '%s|' \"$GIT_NO_LAZY_FETCH\" \"$GIT_TERMINAL_PROMPT\" \"$GIT_LITERAL_PATHSPECS\" \"$LC_ALL\" \"$KEEP\"; for a; do printf '%s,' \"$a\"; done; echo; cat; }} > '{}'\n{tail}\n",
            seen.display()
        );
        dir.executable(&format!("bin/{name}"), &script);
        let path = format!("{}:/usr/bin:/bin", dir.0.join("bin").display());
        guard.environ.insert(b"PATH", path.as_bytes());
        guard.environ.insert(b"KEEP", b"kept");
        guard.environ.remove(b"LC_ALL");
        for name in NAMES {
            guard.environ.insert(name.as_bytes(), b"parent");
        }
    }

    fn seen(dir: &Scratch) -> String {
        std::fs::read_to_string(dir.0.join("seen")).unwrap()
    }

    #[test]
    fn git_gets_the_safe_options_the_three_names_and_no_input() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        recorder(&dir, &mut guard, "git", "echo out; echo secret >&2; exit 7");
        let (code, out) = git_rc(&mut guard, &FS_FLAGS, &["show", "x"], 30.0).unwrap();
        assert_eq!((code, &out[..]), (7, &b"out\n"[..]));
        let options = [&SAFE_GIT_PREFIX[..], &FS_FLAGS].concat().join(",");
        let root = dir.0.join("repo");
        let expected = format!("1|0|1||kept|-C,{},{options},show,x,\n", root.display());
        assert_eq!(seen(&dir), expected);
        let failure = message(git(&mut guard, &[], &["show", "x"]));
        assert_eq!(failure, "git show が失敗した");
        assert_eq!(message(net(&mut guard, &["show", "x"], &[])), failure);
        let options = [&SAFE_GIT_PREFIX[..], &MERGE_FLAGS].concat().join(",");
        let expected = format!("1|0|1||kept|-C,{},{options},show,x,\n", root.display());
        assert_eq!(seen(&dir), expected);
    }

    #[test]
    fn grep_gets_only_the_locale_and_its_input() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        recorder(&dir, &mut guard, "grep", "");
        grep(&mut guard, b"(x)".to_vec(), b"a\nb").unwrap();
        assert_eq!(seen(&dir), "parent|parent|parent|C|kept|-Eiz,--,(x),\na\nb");
    }

    #[test]
    fn our_own_children_get_the_name_the_three_names_and_no_input() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        recorder(&dir, &mut guard, "self", "");
        guard.executable = dir.executable_of("bin/self");
        precheck(&mut guard).unwrap();
        let root = dir.0.join("repo").display().to_string();
        assert_eq!(
            seen(&dir),
            format!("1|0|1||kept|--cwd,{root},--precheck,\n")
        );
        secret_profiles(&mut guard, Some("abc")).unwrap();
        assert_eq!(seen(&dir), format!("1|0|1||kept|--cwd,{root},--ref,abc,\n"));
        origin_repo(&mut guard).unwrap();
        assert_eq!(seen(&dir), format!("1|0|1||kept|--dir,{root},\n"));
        print_exclude_ere(&mut guard, b"*.x").unwrap();
        assert_eq!(
            seen(&dir),
            "1|0|1||kept|--print-exclude-ere,--exclude-glob,*.x,\n"
        );
    }

    #[test]
    fn a_precheck_with_output_or_a_failure_is_refused() {
        let dir = Scratch::new();
        for tail in ["exit 1", "printf x", "exec kill -9 $$"] {
            let mut guard = dir.guard();
            recorder(&dir, &mut guard, "self", tail);
            guard.executable = dir.executable_of("bin/self");
            let failure = message(precheck(&mut guard));
            assert!(failure.starts_with("事前検査が止めた("), "{failure}");
        }
    }

    #[test]
    fn every_child_stops_at_its_own_limit() {
        let dir = Scratch::new();
        let sleeper =
            |name: &str| dir.executable(&format!("bin/{name}"), "#!/bin/sh\nexec sleep 20\n");
        for name in ["git", "grep", "self"] {
            sleeper(name);
        }
        let started = std::time::Instant::now();
        let guard = || {
            let mut guard = dir.guard();
            let path = format!("{}:/usr/bin:/bin", dir.0.join("bin").display());
            guard.environ.insert(b"PATH", path.as_bytes());
            guard.executable = dir.executable_of("bin/self");
            guard
        };
        let late = "外部コマンドが時間切れ";
        let mut held = guard();
        held.limits.git = 0.2;
        assert_eq!(message(git(&mut held, &[], &["x"])), late);
        let mut held = guard();
        held.limits.precheck = 0.2;
        assert_eq!(message(precheck(&mut held)), late);
        let mut held = guard();
        held.limits.tool = 0.2;
        assert_eq!(message(secret_profiles(&mut held, None)), late);
        assert_eq!(message(print_exclude_ere(&mut held, b"x")), late);
        assert_eq!(message(origin_repo(&mut held)), late);
        let mut held = guard();
        held.limits.net = 0.2;
        assert_eq!(message(net(&mut held, &["x"], &[])), late);
        assert_eq!(message(net_rc(&mut held, &["x"], &[])), late);
        let mut held = guard();
        held.limits.grep = 0.2;
        let failure = message(grep(&mut held, b"x".to_vec(), b"x"));
        assert_eq!(failure, "機密除外 ERE を実行できない");
        assert!(started.elapsed().as_secs() < 15);
    }

    #[test]
    fn a_missing_program_cannot_start() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        guard.environ.insert(b"PATH", b"/nonexistent");
        let failure = message(git(&mut guard, &[], &["x"]));
        assert_eq!(failure, "外部コマンドを起動できない");
        let failure = message(grep(&mut guard, b"x".to_vec(), b"x"));
        assert_eq!(failure, "機密除外 ERE を実行できない");
    }

    #[test]
    fn a_changed_or_missing_executable_is_refused_before_and_after_the_child() {
        let dir = Scratch::new();
        fn at(
            site: &'static str,
            mut act: impl FnMut() + Send + 'static,
        ) -> Box<dyn Inject + Send> {
            Box::new(Once {
                site,
                phase: Phase::Before,
                n: 1,
                act: move || {
                    act();
                    None
                },
            })
        }
        let script = "#!/bin/sh\necho ran >> \"$(dirname \"$0\")/ran\"\n";
        let ran = || std::fs::read_to_string(dir.0.join("bin/ran")).is_ok();
        for (site, starts) in [
            (sites::EXE_BEFORE_SPAWN, false),
            (sites::EXE_AFTER_WAIT, true),
        ] {
            let path = dir.executable("bin/self", script);
            let other = dir.executable("bin/other", script);
            let mut guard = dir.guard();
            guard.executable = dir.executable_of("bin/self");
            let swapped = path.clone();
            guard.inject = at(site, move || std::fs::rename(&other, &swapped).unwrap());
            assert_eq!(message(precheck(&mut guard)), CHANGED, "{site}");
            assert_eq!(ran(), starts, "{site}");
            guard.executable = dir.executable_of("bin/self");
            guard.inject = at(site, move || std::fs::remove_file(&path).unwrap());
            assert_eq!(message(precheck(&mut guard)), UNKNOWN, "{site}");
        }
        if cfg!(target_os = "linux") {
            // 動いている実体と違う控えは、最初から使わない。
            let other = dir.executable("bin/third", script);
            assert_eq!(
                running_file_matches(&identity(&other).unwrap()),
                Err(CHANGED)
            );
        }
    }

    #[test]
    fn an_interrupt_is_not_a_failure_of_the_child() {
        let dir = Scratch::new();
        let mut guard = dir.guard();
        // 自分のスレッドだけに印を立てる代わりに、地点の後の確かめと同じ型になることを見る。
        let error = run_failure(crate::commands::secret_profiles::process::interrupt());
        assert!(matches!(error, Failure::Py(error) if error.type_name == "KeyboardInterrupt"));
        assert!(git(&mut guard, &[], &["--version"]).is_ok());
        assert!(!os::sigint_pending());
    }
}
