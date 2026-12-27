#![deny(unsafe_code)]
//! R4K(#588)専用の検査入口。製品の登録表を変えず、`implementer_choice` を `#[path]` で取り込む。
//!
//! - 引数は、旧版を `python3 implementer-choice.py <引数…>` で起動したときの `<引数…>` と同じ。
//! - `argv[0]` が `secret-profiles.py` か `diff-snapshot.sh` に完全に一致するときだけ、`main` の最初で子の入口へ入る
//!   (親が自分の実行物を子として起動したとき)。`diff-snapshot.sh` の子は、S3D の `diff_snapshot::main_entry` で動く。
//! - 親と 2 つの子は、最初に `SIGCHLD` を既定の扱いへ戻す(無視のままでは、子の終了値を受け取れない)。
//! - main の前の控え(R4U の `capture_before_main`)を呼ぶ static を 1 つだけ置く。置く属性(`link_section`)は
//!   unsafe の属性なので、このファイルは `forbid` ではなく `deny(unsafe_code)` にし、その static だけを許す。
//!   S3D の控えは要らない(子は、起動の部品が信号の扱いを既定へ戻し、標準の fd を全部開いて起動するため)。
//!
//! # 差し込み(比較だけに使う。製品には無い)
//!
//! `DEV_WORKFLOW_R4K_TEST_HOOKS` は、次の JSON を書いたファイルの絶対パス。鍵はどれも省ける。知らない鍵・違う形・読めない
//! ファイルは終了 97 にする。読んだ名前は、`os.environ` の写しから消す(子の環境を旧版と同じにするため)。
//!
//! - `now`: `approved_at` に使う UTC の秒。`euid_offset`: 実行者の番号に足す数。
//! - `realpath`: `"abspath"` なら、symlink を解かずに正規化だけする。
//! - `record`: 2 つの子を起動する直前に、起動の指定(引数・環境・新しいセッションか)を 1 行の JSON で足すファイル。
//! - `child_hooks`: 真なら、2 つの子へ同じパスを `DEV_WORKFLOW_R4K_TEST_HOOKS_CHILD` で渡す。子は形だけを確かめ、
//!   自分の子(git・grep)の環境から消す。
//! - `stop`(`at`・`ready`・`go`): その点で `ready` に自分の番号を書き、`go` ができるまで待つ(上限 60 秒)。
//! - `fail`(`at`・`errno`): その点の操作を行わずに失敗させる。

#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;

#[path = "../src/commands/diff_snapshot/mod.rs"]
mod diff_snapshot;

#[path = "../src/commands/implementer_choice/mod.rs"]
mod implementer_choice;

use dev_workflow_platform::check_links::{capture_before_main, interrupt_pending};
use dev_workflow_platform::r4g::process::PythonEnviron;
use implementer_choice::helper::{self, SECRET_PROFILES};
use implementer_choice::hooks::{Hooks, Point};
use implementer_choice::part::Plan;
use implementer_choice::secret_set::DIFF_SNAPSHOT;
use serde_json::{Map, Value};
use std::cell::Cell;
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{Duration, Instant};

#[cfg(not(any(target_os = "linux", target_os = "macos")))]
compile_error!("R4K の検査入口は Linux と Mac だけに対応する");

/// main の前に、親から受け継いだ SIGPIPE の扱いと fd 0〜2 が使えるかを控える(旧 Python の起動の判定のため)。
// link_section は unsafe な属性。この static のためだけに許す。
#[cfg(target_os = "linux")]
#[allow(unsafe_code)]
#[used]
#[unsafe(link_section = ".init_array")]
static CAPTURE_BEFORE_MAIN: unsafe extern "C" fn() = capture_before_main;

// link_section は unsafe な属性。この static のためだけに許す。
#[cfg(target_os = "macos")]
#[allow(unsafe_code)]
#[used]
#[unsafe(link_section = "__DATA,__mod_init_func,mod_init_funcs")]
static CAPTURE_BEFORE_MAIN: unsafe extern "C" fn() = capture_before_main;

const HOOKS_NAME: &str = "DEV_WORKFLOW_R4K_TEST_HOOKS";
const CHILD_HOOKS_NAME: &str = "DEV_WORKFLOW_R4K_TEST_HOOKS_CHILD";
/// 差し込みの失敗の終了値(旧版と Rust のどちらも返さない値)。
const HOOKS_FAILED: i32 = 97;
/// `stop` で `go` を待つ上限。
const STOP_LIMIT: Duration = Duration::from_secs(60);

fn fail(message: &str) -> ! {
    let _ = std::io::Write::write_all(
        &mut std::io::stderr(),
        format!("implementer_choice_contract: {message}\n").as_bytes(),
    );
    std::process::exit(HOOKS_FAILED);
}

struct Stop {
    at: Point,
    ready: PathBuf,
    go: PathBuf,
}

/// 差し込みの中身。
#[derive(Default)]
struct TestHooks {
    /// 差し込みのファイルのパス(無ければ、差し込みなし)。
    source: Option<Vec<u8>>,
    now: Option<i64>,
    euid_offset: i64,
    abspath: bool,
    record: Option<PathBuf>,
    child_hooks: bool,
    stop: Option<Stop>,
    fail: Option<(Point, i32)>,
    stopped: Cell<bool>,
}

fn known_keys(map: &Map<String, Value>, known: &[&str]) -> Option<()> {
    map.keys()
        .all(|key| known.contains(&key.as_str()))
        .then_some(())
}

fn absolute(value: &Value) -> Option<PathBuf> {
    let path = PathBuf::from(value.as_str()?);
    path.is_absolute().then_some(path)
}

impl TestHooks {
    fn read(path: &OsStr) -> Option<Self> {
        if !Path::new(path).is_absolute() {
            return None;
        }
        let raw = std::fs::read(path).ok()?;
        let value: Value = serde_json::from_slice(&raw).ok()?;
        let mut hooks = Self::parse(value.as_object()?)?;
        hooks.source = Some(path.as_bytes().to_vec());
        Some(hooks)
    }

    /// 形が違えば None。
    fn parse(map: &Map<String, Value>) -> Option<Self> {
        let mut hooks = Self::default();
        for (key, value) in map {
            match key.as_str() {
                "now" => hooks.now = Some(value.as_i64()?),
                "euid_offset" => {
                    hooks.euid_offset = i64::from(i32::try_from(value.as_i64()?).ok()?)
                }
                "realpath" => hooks.abspath = (value.as_str()? == "abspath").then_some(true)?,
                "record" => hooks.record = Some(absolute(value)?),
                "child_hooks" => hooks.child_hooks = value.as_bool()?,
                "stop" => {
                    let stop = value.as_object()?;
                    known_keys(stop, &["at", "ready", "go"])?;
                    hooks.stop = Some(Stop {
                        at: Point::from_name(stop.get("at")?.as_str()?)?,
                        ready: absolute(stop.get("ready")?)?,
                        go: absolute(stop.get("go")?)?,
                    });
                }
                "fail" => {
                    let fail = value.as_object()?;
                    known_keys(fail, &["at", "errno"])?;
                    let at = Point::from_name(fail.get("at")?.as_str()?)?;
                    let errno = i32::try_from(fail.get("errno")?.as_i64()?).ok()?;
                    hooks.fail = (at.can_fail() && errno > 0).then_some(Some((at, errno)))?;
                }
                _ => return None,
            }
        }
        Some(hooks)
    }
}

fn hex(raw: &[u8]) -> String {
    raw.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// 印のファイルを作る(読み手が途中の中身を見ないように、別の名前で書いてから改名する)。
fn announce(path: &Path) -> std::io::Result<()> {
    let mut temporary = path.as_os_str().to_owned();
    temporary.push(".part");
    std::fs::write(&temporary, std::process::id().to_string())?;
    std::fs::rename(&temporary, path)
}

impl Hooks for TestHooks {
    fn scrub(&self) -> &[&'static str] {
        &[HOOKS_NAME]
    }

    fn now(&self) -> Option<i64> {
        self.now
    }

    fn euid_offset(&self) -> i64 {
        self.euid_offset
    }

    fn realpath_is_abspath(&self) -> bool {
        self.abspath
    }

    fn child_env(&self, env: &mut PythonEnviron) {
        if let (true, Some(source)) = (self.child_hooks, &self.source) {
            env.insert(CHILD_HOOKS_NAME.as_bytes(), source);
        }
    }

    fn record_child(&self, label: &str, plan: &Plan<'_>) {
        let Some(path) = &self.record else { return };
        let env: Map<String, Value> = plan
            .env
            .iter()
            .map(|(name, value)| (hex(name), Value::from(hex(value))))
            .collect();
        let argv: Vec<String> = plan.argv.iter().map(|arg| hex(arg)).collect();
        let line = serde_json::json!({
            "label": label,
            "argv_hex": argv,
            "env_hex": env,
            "new_session": plan.new_session(),
        });
        let written = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(path)
            .and_then(|mut file| {
                std::io::Write::write_all(&mut file, format!("{line}\n").as_bytes())
            });
        if written.is_err() {
            fail("record のファイルへ書けない");
        }
    }

    fn at(&self, point: Point) {
        let Some(stop) = self.stop.as_ref().filter(|stop| stop.at == point) else {
            return;
        };
        if self.stopped.replace(true) {
            return;
        }
        if announce(&stop.ready).is_err() {
            fail("stop の ready を作れない");
        }
        let until = Instant::now() + STOP_LIMIT;
        while !stop.go.exists() {
            // 待つ間の SIGINT は、呼出元が次の区切りで見る。
            if interrupt_pending() {
                return;
            }
            if Instant::now() > until {
                fail("stop の go を 60 秒待ってもできない");
            }
            std::thread::sleep(Duration::from_millis(2));
        }
    }

    fn failure(&self, point: Point) -> Option<i32> {
        self.fail
            .filter(|(at, _)| *at == point)
            .map(|(_, errno)| errno)
    }

    fn splits_write(&self) -> bool {
        self.stop
            .as_ref()
            .is_some_and(|stop| stop.at == Point::WriteHalf)
    }
}

/// `diff-snapshot.sh` の子。差し込みの名前があれば、形を確かめてから、それを消した環境で自分を起動し直す
/// (S3D の入口はプロセスの環境をそのまま使うため。普通の件では起動し直さない)。
fn diff_snapshot_child() -> ExitCode {
    if !implementer_choice::reset_child_signal() {
        return ExitCode::from(20);
    }
    if std::env::var_os(CHILD_HOOKS_NAME).is_none() {
        return diff_snapshot::main_entry().into();
    }
    use std::os::unix::process::CommandExt;
    let Ok(executable) = dev_workflow_platform::adopt_candidate::own_executable_path() else {
        fail("自分の実行ファイルのパスを決められない");
    };
    let error = std::process::Command::new(OsStr::from_bytes(&executable))
        .arg0(DIFF_SNAPSHOT)
        .args(std::env::args_os().skip(1))
        .env_remove(CHILD_HOOKS_NAME)
        .exec();
    fail(&format!("子を起動し直せない({error})"));
}

fn main() -> ExitCode {
    let mut args = std::env::args_os();
    let name = args.next().unwrap_or_default();
    let is_helper = [SECRET_PROFILES, DIFF_SNAPSHOT]
        .iter()
        .any(|helper| name.as_bytes() == helper.as_bytes());
    if is_helper {
        // 子に渡された差し込みは、形だけを確かめる(子の中に、差し込みの点は無い)。
        if let Some(path) = std::env::var_os(CHILD_HOOKS_NAME)
            && TestHooks::read(&path).is_none()
        {
            fail("子の差し込みの形が違う");
        }
        if name.as_bytes() == DIFF_SNAPSHOT.as_bytes() {
            return diff_snapshot_child();
        }
        let args = args.collect::<Vec<_>>();
        return helper::run(&args, &[CHILD_HOOKS_NAME]).into();
    }
    let hooks = match std::env::var_os(HOOKS_NAME) {
        None => TestHooks::default(),
        Some(path) => match TestHooks::read(&path) {
            Some(hooks) => hooks,
            None => fail("差し込みの形が違う"),
        },
    };
    let args = args.collect::<Vec<_>>();
    implementer_choice::run(&args, &hooks).into()
}
