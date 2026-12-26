#![deny(unsafe_code)]
//! R4L専用の検査入口。製品の登録表を変更しない。旧 `loop-startup.py` と同じ引数・標準入出力・終了コードで動く。
//!
//! 受け継いだ`SIGPIPE`の扱いを`main`より前に控える登録(起動の失敗の診断を、旧版と同じ信号の扱いで書くため)は、
//! この検査専用の入口だけが持つ(製品には入れない)。登録の`static`だけが、このファイルで唯一の`unsafe`の項目。
//!
//! 環境変数 `DEV_WORKFLOW_R4L_TEST_HOOKS`(差し込みの内容を書いたファイルのパス)があるときだけ、台本の時計と
//! 故障・差し替えの規則をそのファイルから読む(形は `loop_startup::faults` の文書)。本体の公開の入口は、この変数を読まない。
//! 環境変数 `DEV_WORKFLOW_R4L_TEST_PADDING`(`main:<数>`・`body:<数>`・`none:<数>`)があるときは、そのスレッドが、動きを変えない系呼出しを先に行う
//! (`strace` の注入の回数をずらす。`loop_startup::Padding`)。`none` は何もしない(環境変数の大きさだけをそろえる)。この 2 つは一緒に使わない。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(target_os = "macos", unsafe(link_section = "__DATA,__mod_init_func"))]
static RECORD_STARTUP_SIGPIPE: extern "C" fn() =
    dev_workflow_platform::loop_startup::record_startup_sigpipe;

// R4G の Python の入出力と起動の再現(変更せず使う)。`allow` は、この宣言にだけ付ける。
#[allow(dead_code, clippy::duplicate_mod)]
#[path = "../src/commands/r4g_support/mod.rs"]
pub mod r4g_support;

// S2E の Python の値・JSON・文字列・パス(変更せず使う)。要るファイルだけを、薄い親のモジュールで取り込む。
#[allow(dead_code, clippy::duplicate_mod)]
#[path = "../src/commands/environment_guard"]
pub mod environment_guard {
    #[path = "errno_table.rs"]
    mod errno_table;
    #[path = "error.rs"]
    pub mod error;
    #[path = "pyjson.rs"]
    pub mod pyjson;
    #[path = "pypath.rs"]
    pub mod pypath;
    #[path = "pystr.rs"]
    pub mod pystr;
    #[path = "pyvalue.rs"]
    pub mod pyvalue;
    #[path = "unicode_tables.rs"]
    mod unicode_tables;

    // 取り込んだファイル自身の単体テストが使う補助。S2E の `testing` は S2E の大半を連れてくるので、
    // 要る関数だけをコピーした補助(`loop_startup/env_testing.rs`。理由と元は、そのファイルの冒頭)を、同じ名前で取り込む。
    #[cfg(test)]
    #[path = "../loop_startup/env_testing.rs"]
    pub mod testing;
}

#[path = "../src/commands/loop_startup/mod.rs"]
mod loop_startup;

use std::ffi::OsString;

/// 検査専用の差し込みの内容(環境変数が指すファイル)を読む。無ければ `None`。誤りは、準備の誤りなので止める。
fn hooks() -> Option<loop_startup::TestHooks> {
    let path = std::env::var_os("DEV_WORKFLOW_R4L_TEST_HOOKS")?;
    let json = std::fs::read(&path).expect("差し込みのファイルを読める");
    Some(loop_startup::faults::parse_hooks(&json).expect("差し込みのファイルの形が正しい"))
}

fn padding() -> Option<loop_startup::TestHooks> {
    let value = std::env::var_os("DEV_WORKFLOW_R4L_TEST_PADDING")?;
    let (thread, count) = value
        .to_str()
        .and_then(|text| text.split_once(':'))
        .expect("回数をずらす指定の形が正しい");
    let count = count.parse().expect("回数が数である");
    let mut hooks = loop_startup::TestHooks::default();
    match thread {
        "main" => hooks.padding.main = count,
        "body" => hooks.padding.body = count,
        "none" => (),
        _ => panic!("回数をずらすスレッドの名前が正しい"),
    }
    Some(hooks)
}

fn main() -> std::process::ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    let code = match hooks().or_else(padding) {
        Some(hooks) => loop_startup::main_with_hooks(&args, hooks),
        None => loop_startup::main(&args),
    };
    std::process::ExitCode::from(code)
}
