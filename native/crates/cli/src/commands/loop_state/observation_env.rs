//! 作業ツリーと中のリポジトリを読む git に渡す環境(旧 observation_env)。
//!
//! 旧版は `diff-snapshot.sh --git-env --with-submodules` を子として起動し、出力の形を確かめる。
//! こちらは同じ手順の部品(`dev_workflow_core::git_env`)を、このプロセスの中で動かす。
//! 作れなければ止まる。対象の git を、組の無いまま起動しない。
use super::{
    budget::Budget,
    error::{LegacyException, Result},
    interrupt,
};
use dev_workflow_core::git_env::{self, Answer, Fail, Kind, Options, Pair, Reader};
use dev_workflow_platform::loop_state::LoopChild;
use std::{
    ffi::{OsStr, OsString},
    os::unix::ffi::{OsStrExt, OsStringExt},
    process::Command,
    time::{Duration, Instant},
};
/// この場所を環境で決めてあると、対象の場所と中のリポジトリの設定を読めない。
const PLACES: [&str; 4] = [
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
];
/// 1 つの git の出力の上限。超えたら読めなかったと見なす。
const OUTPUT: usize = 64 << 20;

struct Observer {
    end: Instant,
}
impl Observer {
    /// 出力を最後まで読み、終了値を待つ。`None` は時間か大きさの上限。
    fn finish(&self, child: &mut LoopChild) -> Result<Option<(i32, Vec<u8>)>> {
        let mut out = Vec::new();
        let mut buffer = [0; 65536];
        loop {
            if interrupt::pending() {
                return Err(reading_interrupt());
            }
            let left = self.end.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Ok(None);
            }
            match child.poll(left) {
                Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
                other => {
                    if !other? {
                        continue;
                    }
                }
            }
            let count = child.read(&mut buffer)?;
            if count == 0 {
                break;
            }
            if out.len() + count > OUTPUT {
                return Ok(None);
            }
            out.extend_from_slice(&buffer[..count]);
        }
        loop {
            if interrupt::pending() {
                return Err(reading_interrupt());
            }
            if let Some(code) = child.try_wait()? {
                return Ok(Some((code, out)));
            }
            if Instant::now() >= self.end {
                return Ok(None);
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }
}
impl Reader<LegacyException> for Observer {
    fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Result<Answer> {
        if self.expired() {
            return Ok(None);
        }
        let mut command = Command::new("git");
        command
            .args(git_env::PREFIX)
            .arg("-C")
            .arg(OsStr::from_bytes(dir))
            .args(args.iter().map(|a| OsStr::from_bytes(a)))
            .env("LC_ALL", "C")
            .env("GIT_NO_LAZY_FETCH", "1")
            .env("GIT_ALLOW_PROTOCOL", "none");
        for (key, value) in extra {
            command.env(OsStr::from_bytes(key), OsStr::from_bytes(value));
        }
        let Ok(mut child) = LoopChild::spawn(command, &[], &[]) else {
            return Ok(None);
        };
        let done = self.finish(&mut child);
        // 終わっていない子は、理由に依らず止めて回収する。
        if !matches!(done, Ok(Some(_))) {
            child.kill_wait()?;
        }
        child.close_stdout();
        Ok(done?.and_then(|(code, out)| (code == 0).then_some(out)))
    }
    fn exists(&mut self, path: &[u8]) -> bool {
        std::path::Path::new(OsStr::from_bytes(path)).exists()
    }
    fn expired(&mut self) -> bool {
        Instant::now() >= self.end
    }
    fn note(&mut self, _: Kind, _: &[u8]) -> Result<()> {
        // 旧版は、補助の標準エラーを捨てる。
        Ok(())
    }
}
/// subprocess.run の読み取りの待ちで受けた SIGINT。
fn reading_interrupt() -> LegacyException {
    interrupt::exception()
        .external(
            "selectors.py",
            "select",
            416,
            "fd_event_list = self._selector.poll(timeout)",
        )
        .external(
            "subprocess.py",
            "_communicate",
            2021,
            "ready = selector.select(timeout)",
        )
        .external(
            "subprocess.py",
            "communicate",
            1154,
            "stdout, stderr = self._communicate(input, endtime, timeout)",
        )
        .external(
            "subprocess.py",
            "run",
            505,
            "stdout, stderr = process.communicate(input, timeout=timeout)",
        )
        .trace(
            "observation_env",
            1705,
            r#"proc = subprocess.run(["bash", str(script), "--git-env", "--cwd", worktree,"#,
        )
        .trace(
            "index_snapshot",
            1740,
            r#"env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", **observation_env(worktree, budget)}"#,
        )
}
pub fn build(top: &OsStr, budget: &Budget) -> Result<Vec<(OsString, OsString)>> {
    // timeout=min(15, budget.remaining()) と、補助の中の上限の、短い方。
    let seconds = budget.remaining()?.min(git_env::SECONDS as f64);
    let refused = || LegacyException::stop("git に渡す環境を作れない");
    if PLACES.iter().any(|name| std::env::var_os(name).is_some()) {
        return Err(refused());
    }
    let count = std::env::var_os("GIT_CONFIG_COUNT");
    let options = Options {
        filters: false,
        submodules: true,
        start: git_env::start_number(count.as_deref().map(OsStr::as_bytes)).ok_or_else(refused)?,
        ..Options::default()
    };
    let mut observer = Observer {
        end: Instant::now() + Duration::from_secs_f64(seconds.max(0.0)),
    };
    match git_env::build(&mut observer, top.as_bytes(), options) {
        Ok(pairs) => Ok(pairs
            .into_iter()
            .map(|(key, value)| (OsString::from_vec(key), OsString::from_vec(value)))
            .collect()),
        Err(Fail::Stop(_)) => Err(refused()),
        Err(Fail::Reader(error)) if interrupt::is_interrupt(&error) => Err(error),
        Err(Fail::Reader(_)) => Err(refused()),
    }
}
