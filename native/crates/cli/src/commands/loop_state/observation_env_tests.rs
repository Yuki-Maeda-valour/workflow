//! 作業ツリーを読む git に組が渡ることの検査。本物の git と、中のリポジトリの設定を使う。
use super::{
    budget::{Budget, Limits},
    observation_env, process,
};
use std::{
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
    process::Command,
    sync::atomic::{AtomicU64, Ordering},
    time::{Duration, SystemTime},
};
static NEXT: AtomicU64 = AtomicU64::new(0);

struct World {
    base: PathBuf,
}
impl Drop for World {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.base);
    }
}
impl World {
    fn new() -> Self {
        let base = std::fs::canonicalize(std::env::temp_dir())
            .unwrap()
            .join(format!(
                "loop-env-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
        std::fs::create_dir(&base).unwrap();
        let program = base.join("program");
        let text = format!(
            "#!/bin/sh\necho x >>'{}'\ncat\n",
            base.join("mark").display()
        );
        std::fs::write(&program, text).unwrap();
        std::fs::set_permissions(&program, std::fs::Permissions::from_mode(0o755)).unwrap();
        Self { base }
    }
    fn git(&self, cwd: &Path, args: &[&str]) -> String {
        let done = Command::new("git")
            .arg("-C")
            .arg(cwd)
            .args(["-c", "maintenance.auto=false", "-c", "gc.auto=0"])
            .args(["-c", "protocol.file.allow=always"])
            .args(["-c", "user.name=t", "-c", "user.email=t@example.invalid"])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .output()
            .unwrap();
        assert!(
            done.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&done.stderr)
        );
        String::from_utf8(done.stdout).unwrap().trim_end().into()
    }
    fn repo(&self, name: &str) -> PathBuf {
        let path = self.base.join(name);
        std::fs::create_dir(&path).unwrap();
        self.git(&path, &["init", "-q", "-b", "main"]);
        std::fs::write(path.join("s"), b"aaa\n").unwrap();
        self.git(&path, &["add", "s"]);
        self.git(&path, &["commit", "-qm", "s"]);
        path
    }
    /// 中のリポジトリを持つ親と、いちばん内側のリポジトリ。内側の filter と hook は印を残す。
    fn nested(&self, deep: bool) -> (PathBuf, PathBuf) {
        let (lib, top) = (self.repo("lib"), self.repo("top"));
        let mut inner = top.join("sub");
        let add = |repo: &Path, from: &Path, to: &str| {
            let from = from.to_str().unwrap();
            self.git(repo, &["submodule", "--quiet", "add", from, to]);
            self.git(repo, &["commit", "-qm", "sub"]);
        };
        if deep {
            add(&lib, &self.repo("deep"), "d");
            inner = inner.join("d");
        }
        add(&top, &lib, "sub");
        self.git(
            &top,
            &["submodule", "--quiet", "update", "--init", "--recursive"],
        );
        let program = self.base.join("program");
        let program = program.to_str().unwrap();
        self.git(&inner, &["config", "filter.a=b.c.clean", program]);
        self.git(&inner, &["config", "hook.a=b.c.command", program]);
        self.git(&inner, &["config", "hook.a=b.c.event", "post-index-change"]);
        let admin = PathBuf::from(self.git(&inner, &["rev-parse", "--absolute-git-dir"]));
        std::fs::create_dir_all(admin.join("info")).unwrap();
        std::fs::write(admin.join("info/attributes"), b"* filter=a=b.c\n").unwrap();
        (top, inner)
    }
    /// git が中身を読み直すように、ファイルの日時を変えて印を消す。
    fn stale(&self, file: &Path) {
        let at = 946_684_800 + 60 * NEXT.fetch_add(1, Ordering::Relaxed);
        std::fs::File::options()
            .write(true)
            .open(file)
            .unwrap()
            .set_modified(SystemTime::UNIX_EPOCH + Duration::from_secs(at))
            .unwrap();
        let _ = std::fs::remove_file(self.base.join("mark"));
    }
    fn ran(&self) -> bool {
        self.base.join("mark").exists()
    }
}
fn index(top: &Path) -> bool {
    let budget = Budget::new(Limits::default()).unwrap();
    process::index(top.as_os_str(), &budget).unwrap()
}
fn keys(top: &Path) -> Vec<String> {
    let budget = Budget::new(Limits::default()).unwrap();
    observation_env::build(top.as_os_str(), &budget)
        .unwrap()
        .into_iter()
        .filter(|(name, _)| name.to_string_lossy().starts_with("GIT_CONFIG_KEY_"))
        .map(|(_, value)| value.into_string().unwrap())
        .collect()
}

#[test]
fn the_index_check_never_runs_programs_of_inner_repositories() {
    for deep in [false, true] {
        let world = World::new();
        let (top, inner) = world.nested(deep);
        world.stale(&inner.join("s"));
        world.git(&top, &["diff-index", "--quiet", "HEAD", "--"]);
        assert!(world.ran(), "対照が動かない(deep={deep})");
        world.stale(&inner.join("s"));
        assert!(index(&top), "deep={deep}");
        assert!(!world.ran(), "deep={deep}");
        std::fs::write(inner.join("s"), b"changed\n").unwrap();
        assert!(!index(&top), "deep={deep}");
        assert!(!world.ran(), "変更あり deep={deep}");
    }
}

/// 親の filter を切ると、変えていないファイルが変更に見える。
#[test]
fn filters_of_the_worktree_itself_stay() {
    let world = World::new();
    let top = world.repo("own");
    world.git(&top, &["config", "filter.up.clean", "tr a-z A-Z"]);
    world.git(&top, &["config", "hook.own.command", "false"]);
    std::fs::write(top.join(".gitattributes"), b"u filter=up\n").unwrap();
    std::fs::write(top.join("u"), b"abc\n").unwrap();
    world.git(&top, &["add", "."]);
    world.git(&top, &["commit", "-qm", "u"]);
    // index をファイルより古い日時にして、git に中身を読ませる(チェックアウトした直後と同じ形)。
    world.stale(&top.join(".git/index"));
    assert!(index(&top));
    let keys = keys(&top);
    assert!(keys.iter().any(|key| key == "hook.own.enabled"), "{keys:?}");
    assert!(
        !keys.iter().any(|key| key.starts_with("filter.up.")),
        "{keys:?}"
    );
}

/// 組を作れなければ、組の無い git を起動せずに止まる。
#[test]
fn unreadable_settings_stop_before_the_index_check() {
    let world = World::new();
    let (top, inner) = world.nested(false);
    let config =
        PathBuf::from(world.git(&inner, &["rev-parse", "--absolute-git-dir"])).join("config");
    let mut text = std::fs::read(&config).unwrap();
    text.extend_from_slice(b"[broken\n");
    std::fs::write(&config, text).unwrap();
    world.stale(&inner.join("s"));
    let budget = Budget::new(Limits::default()).unwrap();
    let error = process::index(top.as_os_str(), &budget).unwrap_err();
    assert!(
        format!("{error:?}").contains("git に渡す環境を作れない"),
        "{error:?}"
    );
    assert!(!world.ran());
}
