#![deny(unsafe_code)]
//! R4N(#546)専用の検査入口。製品の登録表を変えず、`publish_guard` を `#[path]` で取り込む。
//!
//! - 引数は、旧版を `python3 publish-guard.py <引数…>` で起動したときの `<引数…>` と同じ。
//! - `argv[0]` が `origin-repo.py` か `git-config-digest.py` に完全に一致するときだけ、`main` の最初で確かめの子の
//!   入口へ入る(親が自分の実行物を確かめの子として起動したとき)。`R4N_TEST_CHILD_LIMITS` があれば検査用の入口
//!   (その値を上限にし、写しから消す)、無ければ固定の上限の入口を使う。
//! - `argv[0]` が `diff-snapshot.sh` に完全に一致するときは、S3D の入口へ入る(git に渡す組を作る子)。
//! - `R4N_TEST_LIMITS`(検査だけの短い時間の上限)があれば `run_with_limits`、無ければ `run` を呼ぶ。
//!   形が違えば `run` を呼ばずに、標準出力なし・終了 2・標準エラーに 1 行で止まる。
//! - `R4N_FAULT`(検査だけの故障の規則)があれば、書込み・読込み・`fstat` の包みへ渡す。形が違えば同じく 1 行と終了 2。
//! - 読んだ 2 つの名前は、`os.environ` の写しから消す(プロセスの環境は書き換えない)。子の環境を旧版と同じにするため。
//! - `R4N_CONTRACT_FRAMES` があれば、呼出履歴の段の表を出して終わる(比較器の照らし。製品には無い)。
//! - main の前の控え(R4U の `capture_before_main`)を呼ぶ static を 1 つだけ置く。置く属性(`link_section`)は
//!   unsafe の属性なので、このファイルは `forbid` ではなく `deny(unsafe_code)` にし、その static だけを許す。
//!   この example は製品とは別の実行ファイルなので、製品の `dev-workflow` の起動前の関数は増えない。

#[allow(dead_code)]
#[path = "../src/commands/diff_snapshot/mod.rs"]
mod diff_snapshot;
#[path = "../src/commands/publish_guard/mod.rs"]
mod publish_guard;

use dev_workflow_platform::check_links::capture_before_main;
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;

#[cfg(not(any(target_os = "linux", target_os = "macos")))]
compile_error!("R4N の検査入口は Linux と Mac だけに対応する");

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

// `diff-snapshot.sh` の子(git に渡す組を作る)のための、S3D の example と同じ控え。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(target_os = "macos", unsafe(link_section = "__DATA,__mod_init_func"))]
static REMEMBER_STARTUP_STATE: extern "C" fn() =
    dev_workflow_platform::diff_snapshot::signals::remember_startup_state;

const LIMITS_NAME: &str = "R4N_TEST_LIMITS";
const FAULT_NAME: &str = "R4N_FAULT";
/// 検査専用の隠しの切り替え。値があるときだけ、呼出履歴の段の表(固定名・行番号・関数・ソースの行)を
/// JSON の行で標準出力へ出して終わる(比較器が旧版と標準ライブラリのソースと照らす。R4E と同じ形)。
const FRAMES_PROBE: &str = "R4N_CONTRACT_FRAMES";

/// 呼出履歴の段の表を JSON の行で書く。
fn frames_probe() -> std::process::ExitCode {
    use std::io::Write;
    let mut text = String::new();
    for frame in publish_guard::traceback::ALL {
        let line = serde_json::json!({
            "file": frame.file,
            "line": frame.line,
            "function": frame.name,
            "source": frame.source,
        });
        text.push_str(&line.to_string());
        text.push('\n');
    }
    let mut out = std::io::stdout();
    match out.write_all(text.as_bytes()).and_then(|()| out.flush()) {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(_) => std::process::ExitCode::from(1),
    }
}

/// 検査入口の誤りの 1 行を標準エラーへ書いて、終了 2 にする(標準出力には書かない)。
fn refuse(message: &str) -> std::process::ExitCode {
    use std::io::Write;
    let mut line = message.as_bytes().to_vec();
    line.push(b'\n');
    let _ = std::io::stderr().write_all(&line);
    std::process::ExitCode::from(2)
}

fn main() -> std::process::ExitCode {
    if std::env::args_os()
        .next()
        .is_some_and(|name| name == "diff-snapshot.sh")
    {
        return diff_snapshot::main_entry().into();
    }
    let mut all = std::env::args_os();
    if let Some(helper) = all
        .next()
        .as_deref()
        .and_then(publish_guard::helper::Helper::from_argv0)
    {
        let args = all.collect::<Vec<_>>();
        return match std::env::var_os(publish_guard::helper::CHILD_LIMITS_NAME) {
            None => publish_guard::helper::run(helper, &args),
            Some(value) => {
                publish_guard::helper::run_with_test_limits(helper, &args, value.as_bytes())
            }
        }
        .into();
    }
    if std::env::var_os(FRAMES_PROBE).is_some() {
        return frames_probe();
    }
    let limits = match std::env::var_os(LIMITS_NAME) {
        None => None,
        Some(value) => match publish_guard::Limits::parse_test(value.as_bytes()) {
            Some(limits) => Some(limits),
            None => return refuse(publish_guard::TEST_LIMITS_MESSAGE),
        },
    };
    let faults = match std::env::var_os(FAULT_NAME) {
        None => Vec::new(),
        Some(value) => match publish_guard::fault::parse(value.as_bytes()) {
            Some(rules) => rules,
            None => return refuse(publish_guard::fault::MESSAGE),
        },
    };
    let scrub = [LIMITS_NAME, FAULT_NAME]
        .into_iter()
        .filter(|name| std::env::var_os(name).is_some())
        .map(|name| OsStr::new(name).as_bytes().to_vec())
        .collect();
    publish_guard::install_test_hooks(publish_guard::TestHooks { faults, scrub });
    let args = std::env::args_os().skip(1).collect::<Vec<_>>();
    match limits {
        None => publish_guard::run(&args).into(),
        Some(limits) => publish_guard::run_with_limits(&args, limits).into(),
    }
}
