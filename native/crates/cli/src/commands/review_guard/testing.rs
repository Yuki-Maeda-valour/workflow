//! 単体テストの補助: 使い捨てのフォルダとリポジトリ・`Guard`・引数。
use super::args::Args;
use super::{Cps, Guard, Limits, inject};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{cps, decode_fs, to_string};
use crate::commands::environment_guard::runtime::{PyStream, StreamKind};
use crate::commands::environment_guard::subcommand_args::ArgEnv;
use dev_workflow_platform::publish_guard::PythonEnviron;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};

/// 自分だけのフォルダ。落とすときに消す。
pub struct Scratch(pub PathBuf);

impl Scratch {
    pub fn new() -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let number = NEXT.fetch_add(1, Ordering::Relaxed);
        let name = format!("r4v-unit-{}-{number}", std::process::id());
        let base = std::env::temp_dir().canonicalize().unwrap();
        let path = base.join(name);
        std::fs::create_dir(&path).unwrap();
        Self(path)
    }

    pub fn write(&self, name: &str, raw: &[u8]) -> PathBuf {
        let path = self.0.join(name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(&path, raw).unwrap();
        path
    }

    pub fn path(&self, name: &str) -> PyPath {
        pypath(&self.0.join(name))
    }

    pub fn git(&self, args: &[&str]) {
        let output = std::process::Command::new("git")
            .arg("-C")
            .arg(self.0.join("repo"))
            .args(["-c", "user.name=u", "-c", "user.email=u@example.invalid"])
            .args(["-c", "commit.gpgSign=false"])
            .args(["-c", "maintenance.auto=false", "-c", "gc.auto=0"])
            .args(["-c", "maintenance.autoDetach=false"])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .output()
            .unwrap();
        assert!(output.status.success(), "{args:?}: {output:?}");
    }

    /// `repo/` に、対象の MD と追跡したファイル 1 個を持つリポジトリを作る。
    pub fn with_repository() -> Self {
        let dir = Self::new();
        std::fs::create_dir(dir.0.join("home")).unwrap();
        dir.write("repo/tasks/進行中_t.md", TASK.as_bytes());
        dir.write("repo/source.txt", b"one\n");
        dir.write("repo/.gitignore", b"*.ign\n");
        dir.write("repo/.claude/reviews/input.md", b"diff\n");
        dir.git(&["init", "-q"]);
        dir.git(&["add", "."]);
        dir.git(&["commit", "-q", "-m", "first"]);
        dir
    }

    /// 利用者の設定を読まない環境の `Guard`。
    pub fn guard(&self) -> Guard<'static> {
        let mut guard = guard();
        let home = self.0.join("home");
        guard.environ.insert(b"HOME", home.as_os_str().as_bytes());
        guard.environ.insert(b"GIT_CONFIG_NOSYSTEM", b"1");
        guard.environ.insert(b"GIT_CONFIG_GLOBAL", b"/dev/null");
        guard
    }

    pub fn args(&self, line: &[&str]) -> Args {
        let line: Vec<String> = line
            .iter()
            .map(|word| word.replace("@", self.0.to_str().unwrap()))
            .collect();
        args(&line.iter().map(String::as_str).collect::<Vec<_>>())
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

pub const TASK: &str = "# t\n\n> **ステータス**: 🚧 進行中\n\n## 本文\nx\n\n## 追加修正記録\n";

pub fn pypath(path: &Path) -> PyPath {
    PyPath::new(&decode_fs(path.as_os_str().as_bytes()))
}

/// 出力を捨てる `Guard`。
pub fn guard<'a>() -> Guard<'a> {
    let sink = |kind| {
        let out: &'static mut std::io::Sink = Box::leak(Box::new(std::io::sink()));
        PyStream::new(out, kind, false, 4096, false)
    };
    Guard {
        inject: Box::new(inject::Plain),
        limits: Limits::LEGACY,
        environ: PythonEnviron::from_process(),
        task_source: None,
        task_root: None,
        stdout: sink(StreamKind::Stdout),
        stderr: sink(StreamKind::Stderr),
        executable: Box::leak(Box::new(super::precheck::Executable::capture(
            &mut inject::Plain,
        ))),
        git_envs: Default::default(),
        without_git_env: true,
    }
}

pub fn args(line: &[&str]) -> Args {
    let line: Vec<Cps> = line.iter().map(|word| cps(word)).collect();
    let env = ArgEnv {
        columns: None,
        terminal_columns: 80,
        max_str_digits: 4300,
    };
    Args::parse(&line, &env, true).expect("正しい引数")
}

/// 失敗の文。
pub fn message<T>(result: Result<T, PyException>) -> String {
    match result {
        Ok(_) => panic!("失敗するはず"),
        Err(error) => to_string(error.message.as_codepoints()),
    }
}
