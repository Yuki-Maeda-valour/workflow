#![deny(unsafe_code)]
//! R4J(#498)の専用比較の入口。比較は `--r4j-compare` を受けたときだけ流す(CI はジョブ `r4j`。単位 6 で足す)。
//! 製品への登録は行わない。
//! - `--issue-body-fixture <引数…>` を受けたときだけ、実際の標準入出力で検査対象として動く
//!   (旧版を `python3 issue-body.py <引数…>` で起動したときと同じ動作)。環境に `R4J_TEST_LIMITS` があるときだけ、
//!   gh と `ssh -G` の時間の上限を短くした `run_with_limits` を呼ぶ。値の形が違えば、`run` を呼ばずに、
//!   標準出力なし・終了 2・標準エラーに診断の 1 行で止まる。
//! - `--issue-body-frames` を受けたときは、呼出履歴の段の表を JSON で出す(比較器が、旧版と本家 3.10.11 の
//!   標準ライブラリの行と照らす)。
//! - テストの引数 `--r4j-compare`(`cargo test … --test issue_body -- --r4j-compare`)を受けたときは、
//!   `native/ci/check_r4j.py`(自分を検査対象として渡す)と `native/ci/test_r4j.py`(比較器の自己検査)を
//!   同時に起動する。どちらかの失敗・未実行・時間切れ(全体 1200 秒)でテストを落とす。
//! - 引数が無いとき(素の `cargo test --locked`)は、比較を流していないことと流し方を 1 行出して終了 0 にする
//!   (比較の合格とは数えない)。
#[path = "../src/commands/issue_body/mod.rs"]
// 部品のうち、単体検査(tests/issue_body_units.rs)と後の単位だけが使う関数がある。
#[allow(dead_code, clippy::duplicate_mod)]
mod issue_body;

#[path = "../src/commands/task_digest/mod.rs"]
// フェンスの判定と本文ダイジェスト(normalize)だけを使う。task-digest の入口の部品は使わない。
// issue_body と同じ resolve_task_dir の bytes.rs・unicode.rs を読み込む(R4A の残りの example と同じ)。
#[allow(dead_code, unused_imports, clippy::duplicate_mod)]
pub mod task_digest_definition;

// 製品の `commands` の形を、検査の入口の中に作る(登録表には載せない)。issue_body は
// `crate::commands::task_digest::normalize` を使う(R4A の残りの candidate_keys と同じ経路)。
mod commands {
    pub use super::task_digest_definition as task_digest;
}

use dev_workflow_platform::check_links::{capture_before_main, captured_before_main};
use issue_body::Limits;
use std::ffi::OsStr;
use std::io::Write;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command};
use std::time::{Duration, Instant};

const FIXTURE_FLAG: &str = "--issue-body-fixture";
const FRAMES_FLAG: &str = "--issue-body-frames";
/// 比較器と自己検査を起動するテストの引数。
const COMPARE_FLAG: &str = "--r4j-compare";
/// 引数が無いときに出す 1 行。比較器の結果の行の頭(`R4J の比較: `)とは別の文字列にする。
const NOT_RUN: &str = "R4J の比較は流していない: 流すときは R4J_PYTHON=<本家 3.10.11 の Python> を渡して \
     cargo test --locked -p dev-workflow-cli --test issue_body -- --r4j-compare";
/// 比較全体の上限 = R4U の全体 900 秒 + 実時間の 2 件を直列に流した合計 280 秒 + 余裕 20 秒。
const DEADLINE: Duration = Duration::from_secs(1200);
const TEST_LIMITS: &str = "R4J_TEST_LIMITS";

/// main の前に、親から受け継いだ SIGPIPE の扱いと fd 0〜2 が使えるかを控える(旧 Python の起動の判定のため)。
/// 製品の実行物には置かない。製品へつなぐときは、配布の担当が入口に同じ static を置く。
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

struct Checker {
    name: &'static str,
    child: Child,
    done: bool,
}

impl Drop for Checker {
    fn drop(&mut self) {
        if !self.done {
            let _ = self.child.kill();
            self.child.wait().expect("専用比較器を回収できない");
        }
    }
}

fn spawn(name: &'static str, root: &Path, script: &str, args: &[&OsStr]) -> Checker {
    let path = root.join(script);
    assert!(path.is_file(), "{name} がない: {}", path.display());
    let child = Command::new("python3")
        .arg("-B")
        .arg(&path)
        .args(args)
        .current_dir(root)
        .spawn()
        .unwrap_or_else(|error| panic!("{name} を起動できない: {error}"));
    Checker {
        name,
        child,
        done: false,
    }
}

/// 検査対象として動く。`R4J_TEST_LIMITS` があれば、その値で時間の上限を決める。
fn fixture(args: &[std::ffi::OsString]) -> std::process::ExitCode {
    match std::env::var_os(TEST_LIMITS) {
        None => issue_body::run(args).into(),
        Some(value) => match Limits::from_test_value(value.as_bytes()) {
            Some(limits) => issue_body::run_with_limits(args, limits).into(),
            None => {
                let mut stderr = std::io::stderr().lock();
                let _ = writeln!(stderr, "{}", issue_body::TEST_LIMITS_ERROR);
                std::process::ExitCode::from(2)
            }
        },
    }
}

/// 呼出履歴の段の表を JSON で出す。
fn frames() -> std::process::ExitCode {
    let table: Vec<serde_json::Value> = issue_body::traceback::frames::ALL
        .iter()
        .map(|frame| serde_json::json!([frame.file, frame.line, frame.name, frame.source]))
        .collect();
    let mut out = std::io::stdout().lock();
    serde_json::to_writer(&mut out, &table).expect("表を書けない");
    out.write_all(b"\n").expect("表を書けない");
    std::process::ExitCode::SUCCESS
}

fn main() -> std::process::ExitCode {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if args.first().map(|arg| arg.as_os_str()) == Some(OsStr::new(FIXTURE_FLAG)) {
        return fixture(&args[1..]);
    }
    if args.len() == 1 && args[0] == FRAMES_FLAG {
        return frames();
    }
    if args.is_empty() {
        println!("{NOT_RUN}");
        return std::process::ExitCode::SUCCESS;
    }
    assert!(
        args.len() == 1 && args[0] == COMPARE_FLAG,
        "受け付ける引数は {COMPARE_FLAG} だけ: {args:?}"
    );
    assert!(
        captured_before_main(),
        "main の前の控えが実行物に入っていない"
    );
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .canonicalize()
        .expect("リポジトリの直下を求められない");
    let exe = std::env::current_exe().expect("自分の実行物のパスを得られない");
    let mut checkers = [
        spawn(
            "R4J の比較器",
            &root,
            "native/ci/check_r4j.py",
            &[OsStr::new("--fixture"), exe.as_os_str()],
        ),
        spawn(
            "R4J の比較器の自己検査",
            &root,
            "native/ci/test_r4j.py",
            &[],
        ),
    ];
    // 片方が落ちても、もう片方の結果まで待ってから判定する。
    let deadline = Instant::now() + DEADLINE;
    let mut failures = Vec::new();
    while checkers.iter().any(|checker| !checker.done) {
        for checker in checkers.iter_mut().filter(|checker| !checker.done) {
            if let Some(status) = checker.child.try_wait().expect("専用比較器の待機に失敗")
            {
                checker.done = true;
                if !status.success() {
                    failures.push(format!("{} が不合格: {status}", checker.name));
                }
            }
        }
        assert!(
            Instant::now() < deadline,
            "R4J の比較が時間切れ(全体 {} 秒){}",
            DEADLINE.as_secs(),
            failures.join("・")
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(failures.is_empty(), "{}", failures.join("・"));
    std::process::ExitCode::SUCCESS
}
