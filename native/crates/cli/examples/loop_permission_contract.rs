#![forbid(unsafe_code)]
//! R4P(#601)専用の検査入口。製品の登録表(`commands/mod.rs`)を変えず、旧版 `loop-permission.py` と同じ引数・環境変数・
//! 標準入力を受けて、判定と `--is-protected` を動かす。
//!
//! # 差し込み(比較だけに使う。この入口だけが読む。指定の読み取りの失敗は、終了 97 で止まる)
//!
//! - `LOOP_PERMISSION_CONTRACT_NOW`: 記録の時刻(UNIX 時刻の整数の秒)。
//! - `LOOP_PERMISSION_CONTRACT_PANIC`: わざと異常終了を起こす地点(`decide`・`record`・`is-protected`)。
//! - `LOOP_PERMISSION_CONTRACT_BATCH=1`: 標準入力の 1 行 1 件の JSON を読み、1 件ごとに 1 行の JSON を返す。バイト列は 16 進。
//!   - 入力: `{"id": <名前>, "env": {<変数>: <値の 16 進>}, "stdin": <16 進>}`。`env` は、その件の環境変数の全部
//!     (プロセスの環境変数は使わない)。`TZ`・`TZDIR` は、プロセスの環境と同じでなければ終了 97
//!     (Mac の時刻の部品が、プロセスの環境から読むため)。
//!   - 出力: `{"id": <名前>, "exit": <数>, "stdout": <16 進>, "stderr": <16 進>, "record": <書いた行の 16 進か null>}`。
//!
//! 上の 3 つの変数は、判定が起動する子の環境に入れない。`argv[0]` が `origin-repo.py` なら、`main` の最初で確かめの子の
//! 入口へ入る(判定が、自分の実行物を子として起動したとき)。
#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;

#[allow(dead_code)]
#[path = "../src/commands/host_check/mod.rs"]
mod host_check;

#[path = "../src/commands/loop_permission/mod.rs"]
mod loop_permission;

#[allow(dead_code)]
#[path = "../src/commands/publish_guard/mod.rs"]
mod publish_guard;

// 製品の `commands` の形を、この入口の中に作る(登録表には載せない。R4C・R4H と同じ形)。
mod commands {
    pub(crate) use super::environment_guard;
    pub(crate) use super::host_check;
    pub(crate) use super::publish_guard;
}

use dev_workflow_platform::adopt_candidate::own_executable_path;
use dev_workflow_platform::environment_guard::process_environ;
use loop_permission::input::Environ;
use loop_permission::{Plain, Point, Probe, judge, run_process};
use publish_guard::helper::Helper;
use serde_json::{Value, json};
use std::ffi::OsString;
use std::io::{BufRead, Write};
use std::os::unix::ffi::OsStringExt;
use std::process::ExitCode;

/// 差し込みの失敗の終了値。
const INJECTION_FAILED: i32 = 97;

fn fail(message: &str) -> ! {
    let text = format!("loop_permission_contract: {message}\n");
    let _ = std::io::stderr().write_all(text.as_bytes());
    std::process::exit(INJECTION_FAILED);
}

struct Contract {
    now: Option<i64>,
    panic: Option<Point>,
}

impl Probe for Contract {
    fn now(&self) -> i64 {
        self.now.unwrap_or_else(|| Plain.now())
    }

    fn at(&self, point: Point) {
        assert!(self.panic != Some(point), "検査のための異常終了");
    }

    fn environ(&self) -> Environ {
        let mut entries = process_environ();
        entries.retain(|(name, _)| !name.starts_with(b"LOOP_PERMISSION_CONTRACT_"));
        Environ::new(entries, own_executable_path().ok())
    }
}

fn setting(name: &str) -> Option<String> {
    std::env::var_os(name).map(|value| {
        value
            .into_string()
            .unwrap_or_else(|_| fail(&format!("{name} が UTF-8 でない")))
    })
}

fn contract() -> Contract {
    Contract {
        now: setting("LOOP_PERMISSION_CONTRACT_NOW").map(|text| {
            text.parse()
                .unwrap_or_else(|_| fail("LOOP_PERMISSION_CONTRACT_NOW が整数でない"))
        }),
        panic: setting("LOOP_PERMISSION_CONTRACT_PANIC").map(|text| match text.as_str() {
            "decide" => Point::Decide,
            "record" => Point::Record,
            "is-protected" => Point::IsProtected,
            _ => fail("LOOP_PERMISSION_CONTRACT_PANIC の地点を知らない"),
        }),
    }
}

fn from_hex(text: &str) -> Vec<u8> {
    let digit = |byte: u8| match char::from(byte).to_digit(16) {
        Some(value) => value as u8,
        None => fail("16 進でない"),
    };
    let (pairs, rest) = text.as_bytes().as_chunks::<2>();
    if !rest.is_empty() {
        fail("16 進の長さが奇数");
    }
    pairs
        .iter()
        .map(|[high, low]| digit(*high) << 4 | digit(*low))
        .collect()
}

fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn text(value: &Value) -> &str {
    value.as_str().unwrap_or_else(|| fail("文字列でない値"))
}

fn run_case(line: &str, probe: &Contract) -> Value {
    let case: Value = serde_json::from_str(line).unwrap_or_else(|_| fail("入力の行が JSON でない"));
    let entries: Vec<(Vec<u8>, Vec<u8>)> = case["env"]
        .as_object()
        .unwrap_or_else(|| fail("env がオブジェクトでない"))
        .iter()
        .map(|(name, value)| (name.clone().into_bytes(), from_hex(text(value))))
        .collect();
    for name in ["TZ", "TZDIR"] {
        let found = entries.iter().find(|(key, _)| key == name.as_bytes());
        let process = std::env::var_os(name).map(OsString::into_vec);
        if found.map(|(_, value)| value) != process.as_ref() {
            fail(&format!("{name} がプロセスの環境と違う"));
        }
    }
    let environ = Environ::new(entries, own_executable_path().ok());
    let judged = judge(Ok(&from_hex(text(&case["stdin"]))), &environ, probe);
    json!({
        "id": text(&case["id"]),
        "exit": judged.exit,
        "stdout": to_hex(&judged.stdout),
        "stderr": to_hex(&judged.stderr),
        "record": judged.record.as_deref().map(to_hex),
    })
}

fn run_batch(probe: &Contract) -> std::io::Result<()> {
    std::panic::set_hook(Box::new(|_| {}));
    let _ = dev_workflow_platform::environment_guard::ignore_parent_signals();
    let mut out = std::io::stdout().lock();
    for line in std::io::stdin().lock().lines() {
        writeln!(out, "{}", run_case(&line?, probe))?;
    }
    Ok(())
}

fn main() -> ExitCode {
    if let Some(helper) = std::env::args_os()
        .next()
        .and_then(|name| Helper::from_argv0(&name))
    {
        let args: Vec<OsString> = std::env::args_os().skip(1).collect();
        return ExitCode::from(publish_guard::helper::run(helper, &args).as_u8());
    }
    let probe = contract();
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    match setting("LOOP_PERMISSION_CONTRACT_BATCH").as_deref() {
        None => ExitCode::from(run_process(&args, &probe)),
        Some("1") if args.is_empty() => match run_batch(&probe) {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => fail(&format!("標準入出力の失敗: {error}")),
        },
        Some(_) => fail("LOOP_PERMISSION_CONTRACT_BATCH は 1 だけ(引数は受けない)"),
    }
}
