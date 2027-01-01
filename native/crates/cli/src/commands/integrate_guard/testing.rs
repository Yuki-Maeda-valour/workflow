//! 単体テストの共通の補助。
use super::child::Executable;
use super::inject::{Inject, Phase, Plain};
use super::{Cps, Failure, Guard, Limits, PyDict, PythonEnviron, Result, Streams, sites};
use crate::commands::environment_guard::subcommand_args::ArgEnv;
use std::io::Write;
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};

pub const ARG_ENV: ArgEnv = ArgEnv {
    columns: None,
    terminal_columns: 80,
    max_str_digits: 4300,
};

/// 使い捨てのフォルダ。中の `repo` を、照らすリポジトリに使う。
pub struct Scratch(pub PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn output(command: &mut Command, input: &[u8]) -> Vec<u8> {
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(input).unwrap();
    let done = child.wait_with_output().unwrap();
    assert!(done.status.success(), "{command:?}");
    done.stdout
}

impl Scratch {
    pub fn new() -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let number = NEXT.fetch_add(1, Ordering::Relaxed);
        let name = format!("r4m-unit-{}-{number}", std::process::id());
        let base = std::env::temp_dir().canonicalize().unwrap().join(name);
        std::fs::create_dir_all(base.join("repo")).unwrap();
        Self(base)
    }

    /// commit が 1 つある `repo`。
    pub fn with_repository() -> Self {
        let dir = Self::new();
        dir.git(&["init", "-q", "-b", "work"]);
        dir.commit(&[("source.txt", "one\n")]);
        dir
    }

    pub fn repo(&self) -> PathBuf {
        self.0.join("repo")
    }

    pub fn git_input(&self, args: &[&str], input: &[u8]) -> String {
        let mut command = Command::new("git");
        command
            .arg("-C")
            .arg(self.repo())
            .args(["-c", "user.name=t", "-c", "user.email=t@example.invalid"])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1");
        let out = output(&mut command, input);
        String::from_utf8(out).unwrap().trim().to_owned()
    }

    pub fn git(&self, args: &[&str]) -> String {
        self.git_input(args, b"")
    }

    /// `files` を書いて全部を commit し、その番号を返す。
    pub fn commit(&self, files: &[(&str, &str)]) -> String {
        for (name, text) in files {
            let path = self.repo().join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, text).unwrap();
        }
        self.git(&["add", "-A"]);
        self.git(&["commit", "-q", "--allow-empty", "-m", "c"]);
        self.git(&["rev-parse", "HEAD"])
    }

    /// 実行できるファイルを作る。書いた fd を、並ぶテストの子が持って起動が失敗しないように、別のプロセスが書く。
    pub fn executable(&self, name: &str, text: &str) -> PathBuf {
        let path = self.0.join(name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        let mut command = Command::new("sh");
        command
            .args([
                "-c",
                "cat > \"$1.new\" && chmod 755 \"$1.new\" && mv \"$1.new\" \"$1\"",
                "sh",
            ])
            .arg(&path);
        output(&mut command, text.as_bytes());
        path
    }

    /// `name` を、自分の実行ファイルとして控えた値。
    pub fn executable_of(&self, name: &str) -> Executable {
        Executable::of(self.0.join(name).as_os_str().as_bytes())
    }

    pub fn guard(&self) -> Guard<'static> {
        self.guard_with(Box::leak(Box::new(Streams::discard([false; 2]))))
    }

    pub fn guard_with<'a>(&self, streams: &'a mut Streams) -> Guard<'a> {
        Guard {
            inject: Box::new(Plain),
            limits: Limits::LEGACY,
            environ: PythonEnviron::from_process(),
            streams,
            state: PyDict::new(),
            executable: Executable::capture(&mut Plain),
            child_status_lost: false,
            max_str_digits: 4300,
            depth: 3,
            root: self.repo().into_os_string().into_encoded_bytes(),
            git_envs: Default::default(),
            without_git_env: true,
        }
    }
}

/// `Stop` の文。
pub fn message<T>(result: Result<T>) -> String {
    match result {
        Err(Failure::Stop(stop)) => stop.message,
        Err(Failure::Py(error)) => panic!("Stop でない: {error:?}"),
        Ok(_) => panic!("止まらない"),
    }
}

/// `Stop` でない例外の型。
pub fn unexpected<T>(result: Result<T>) -> String {
    match result {
        Err(Failure::Py(error)) => error.type_name,
        Err(Failure::Stop(stop)) => panic!("Stop: {}", stop.message),
        Ok(_) => panic!("止まらない"),
    }
}

/// 地点の `n` 回目の、決まった側で 1 回だけ動かす。
pub struct Once<F> {
    pub site: &'static str,
    pub phase: Phase,
    pub n: u32,
    pub act: F,
}

impl<F: FnMut() -> Option<i32>> Inject for Once<F> {
    fn at(&mut self, site: &'static str, phase: Phase, _: Option<&[u32]>) -> Option<i32> {
        assert!(sites::ALL.contains(&site), "{site}");
        if site != self.site || phase != self.phase {
            return None;
        }
        self.n = self.n.wrapping_sub(1);
        if self.n == 0 { (self.act)() } else { None }
    }
}

pub fn strings(items: &[Cps]) -> Vec<String> {
    let shown = crate::commands::environment_guard::pystr::to_string;
    items.iter().map(|item| shown(item)).collect()
}

/// 大きな入れ子の値を、足りるスタックの上で扱う。
pub fn with_big_stack(test: impl FnOnce() + Send + 'static) {
    let thread = std::thread::Builder::new().stack_size(64 * 1024 * 1024);
    thread.spawn(test).unwrap().join().unwrap();
}
