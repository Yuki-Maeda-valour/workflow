#![forbid(unsafe_code)]
//! R4H-1(#550)専用の検査入口。製品の登録表(`commands/mod.rs`)を変えず、旧版 `host-check.py` と同じ argv
//! (プログラム名の後ろ)を受ける。6 コマンド(`identity`・`same`・`proof-get`・`proof-match`・`probe-judge`・
//! `proof-write`)を動かし、`grants`・`component-policy`・`init-sanitize` は引数の解析の後に
//! `ERROR [r4h-1-boundary] <名> の本体は R4H-2・R4H-3 で移す` と終了 99 で止まる。
//!
//! 旧版が起動時に読む環境変数(`COLUMNS`・`LINES`・`TZ`・`TZDIR`)は、この入口だけが読み、値の構造体で部品へ渡す。
//! `PYTHON*` は読まない(旧版の起動の形は `python3 -I -B`)。
//!
//! # 差し込み(比較だけに使う。部品は既定で何もしない)
//!
//! - `R4H_CONTRACT_NOW`: `probe.date` の時刻(UNIX 時刻の整数の秒。旧版の `time(NULL)` に当たる)。
//! - `R4H_CONTRACT_MONOTONIC`: `time.monotonic()` が返す値を `,` で区切った並び(呼ぶたびに先頭から 1 つずつ返し、
//!   最後の値の後は最後の値を返し続ける)。`identity` は、期限を決めるときに 1 回と、各 `os.read` の前に 1 回読む。
//! - `R4H_CONTRACT_MAX_SECONDS`: 期限の長さ(旧版の `MAX_SECONDS`。時計は実時間のまま)。
//! - `R4H_CONTRACT_AT`: 決まった地点での動作の JSON の配列。各要素は
//!   `{"phase": "before"|"after", "site": <地点>, "n": <何回目か(1 から)>, "action": <動作>, …}`。
//!   - 地点(旧版の比較用の起動が包む Python の呼出し): `parse`(`ArgumentParser.parse_args`)・`usage`
//!     (`ArgumentParser.error`)・`help`(`ArgumentParser.print_help`)・`print`(`print`)・`open`・`read`・`write`・
//!     `stat`(`os.stat(…, dir_fd=…, follow_symlinks=False)`)・`fstat`・`fsync`・`rename`・`mkdir`・`lstat`
//!     (`os.lstat`)・`readlink`・`getcwd`。`after` は呼出しが成功したときだけ通る。回は地点と前後の組ごとに数える。
//!   - 動作: `sigint`(自分へ `SIGINT`)・`sigterm`(自分へ `SIGTERM`)・`append`(`path` の末尾へ `data_hex` を足す)・
//!     `write`(`path` を `data_hex` で置き換える)・`truncate`(`path` を `len` バイトにする)・`remove`(`path` を消す)・
//!     `rename`(`path` を `to` へ改名する)・`chmod`(`path` の権限を `mode` にする)・`touch`(`path` の更新時刻を
//!     `mtime_ns` にする)・`symlink`(`to` を指すリンクを `path` に作る)・`mkdir`(`path` を作る)。
//!   - 動作の失敗は、標準エラーへ `r4h_contract: ` で始まる 1 行を書き、終了コード 97 で止まる(旧版と Rust の
//!     どちらも返さない値)。指定の読み取りの失敗も同じ。
//! - `R4H_CONTRACT_PARTS=3`: コマンドを動かさず、R4H-3(#549)の部品を 1 つずつ呼ぶ(`r4h3/parts.rs`)。
#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;

#[allow(dead_code)]
#[path = "../src/commands/host_check/mod.rs"]
mod host_check;

// 製品の `commands` の形を、この入口の中に作る(登録表には載せない。R4C の `adopt_candidate_contract` と同じ形)。
mod commands {
    pub(crate) use super::environment_guard;
}

#[path = "r4h3/parts.rs"]
mod r4h3_parts;

use host_check::runtime::{HostEnv, Inject, Phase, Plain, Site};
use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::OsString;
use std::os::unix::ffi::{OsStrExt, OsStringExt};

/// 差し込みの失敗の終了コード。
const INJECTION_FAILED: u8 = 97;

fn fail(message: &str) -> ! {
    let _ = std::io::Write::write_all(
        &mut std::io::stderr(),
        format!("r4h_contract: {message}\n").as_bytes(),
    );
    std::process::exit(i32::from(INJECTION_FAILED));
}

/// 決まった地点での動作。
#[derive(Debug)]
enum Action {
    Sigint,
    Sigterm,
    Append(OsString, Vec<u8>),
    Write(OsString, Vec<u8>),
    Truncate(OsString, u64),
    Remove(OsString),
    Rename(OsString, OsString),
    Chmod(OsString, u32),
    Touch(OsString, i128),
    Symlink(OsString, OsString),
    Mkdir(OsString),
}

struct Point {
    site: Site,
    phase: Phase,
    n: usize,
    action: Action,
}

struct Contract {
    now: Option<i64>,
    monotonic: RefCell<Vec<f64>>,
    max_seconds: Option<f64>,
    points: Vec<Point>,
    seen: RefCell<HashMap<(Site, Phase), usize>>,
}

fn hex(text: &str) -> Vec<u8> {
    if !text.len().is_multiple_of(2) {
        fail("data_hex の長さが奇数");
    }
    (0..text.len() / 2)
        .map(|i| {
            u8::from_str_radix(&text[i * 2..i * 2 + 2], 16)
                .unwrap_or_else(|_| fail("data_hex が 16 進でない"))
        })
        .collect()
}

fn text_field<'a>(item: &'a serde_json::Value, key: &str) -> &'a str {
    item[key]
        .as_str()
        .unwrap_or_else(|| fail(&format!("{key} が文字列でない")))
}

fn path_field(item: &serde_json::Value, key: &str) -> OsString {
    OsString::from(text_field(item, key))
}

fn parse_point(item: &serde_json::Value) -> Point {
    let site_name = text_field(item, "site");
    let site = Site::ALL
        .into_iter()
        .find(|site| site.name() == site_name)
        .unwrap_or_else(|| fail(&format!("未知の地点: {site_name}")));
    let phase = match text_field(item, "phase") {
        "before" => Phase::Before,
        "after" => Phase::After,
        other => fail(&format!("未知の前後: {other}")),
    };
    let n = item["n"]
        .as_u64()
        .filter(|n| *n >= 1)
        .unwrap_or_else(|| fail("n が 1 以上の整数でない")) as usize;
    let action = match text_field(item, "action") {
        "sigint" => Action::Sigint,
        "sigterm" => Action::Sigterm,
        "append" => Action::Append(path_field(item, "path"), hex(text_field(item, "data_hex"))),
        "write" => Action::Write(path_field(item, "path"), hex(text_field(item, "data_hex"))),
        "truncate" => Action::Truncate(
            path_field(item, "path"),
            item["len"]
                .as_u64()
                .unwrap_or_else(|| fail("len が整数でない")),
        ),
        "remove" => Action::Remove(path_field(item, "path")),
        "rename" => Action::Rename(path_field(item, "path"), path_field(item, "to")),
        "chmod" => Action::Chmod(
            path_field(item, "path"),
            item["mode"]
                .as_u64()
                .and_then(|m| u32::try_from(m).ok())
                .unwrap_or_else(|| fail("mode が整数でない")),
        ),
        "touch" => Action::Touch(
            path_field(item, "path"),
            item["mtime_ns"]
                .as_i64()
                .map(i128::from)
                .unwrap_or_else(|| fail("mtime_ns が整数でない")),
        ),
        "symlink" => Action::Symlink(path_field(item, "to"), path_field(item, "path")),
        "mkdir" => Action::Mkdir(path_field(item, "path")),
        other => fail(&format!("未知の動作: {other}")),
    };
    Point {
        site,
        phase,
        n,
        action,
    }
}

fn perform(action: &Action) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::PermissionsExt;
    match action {
        Action::Sigint => dev_workflow_platform::loop_state::signal::raise_interrupt(),
        Action::Sigterm => dev_workflow_platform::r4h::raise_terminate()?,
        Action::Append(path, data) => std::fs::OpenOptions::new()
            .append(true)
            .open(path)?
            .write_all(data)?,
        Action::Write(path, data) => std::fs::write(path, data)?,
        Action::Truncate(path, len) => std::fs::OpenOptions::new()
            .write(true)
            .open(path)?
            .set_len(*len)?,
        Action::Remove(path) => std::fs::remove_file(path)?,
        Action::Rename(from, to) => std::fs::rename(from, to)?,
        Action::Chmod(path, mode) => {
            std::fs::set_permissions(path, std::fs::Permissions::from_mode(*mode))?
        }
        Action::Touch(path, mtime_ns) => {
            let at = if *mtime_ns >= 0 {
                std::time::UNIX_EPOCH
                    + std::time::Duration::from_nanos(u64::try_from(*mtime_ns).unwrap_or(u64::MAX))
            } else {
                std::time::UNIX_EPOCH
                    - std::time::Duration::from_nanos(u64::try_from(-*mtime_ns).unwrap_or(u64::MAX))
            };
            std::fs::OpenOptions::new()
                .write(true)
                .open(path)?
                .set_modified(at)?
        }
        Action::Symlink(target, path) => std::os::unix::fs::symlink(target, path)?,
        Action::Mkdir(path) => std::fs::create_dir(path)?,
    }
    Ok(())
}

impl Inject for Contract {
    fn now(&self) -> i64 {
        self.now.unwrap_or_else(|| Plain.now())
    }

    fn monotonic(&self) -> f64 {
        let mut values = self.monotonic.borrow_mut();
        match values.len() {
            0 => Plain.monotonic(),
            1 => values[0],
            _ => values.remove(0),
        }
    }

    fn max_seconds(&self) -> f64 {
        self.max_seconds.unwrap_or_else(|| Plain.max_seconds())
    }

    fn at(&self, site: Site, phase: Phase) {
        let count = {
            let mut seen = self.seen.borrow_mut();
            let count = seen.entry((site, phase)).or_insert(0);
            *count += 1;
            *count
        };
        for point in &self.points {
            if point.site == site
                && point.phase == phase
                && point.n == count
                && let Err(error) = perform(&point.action)
            {
                fail(&format!(
                    "{}-{} の {count} 回目の {:?} に失敗した: {error}",
                    match phase {
                        Phase::Before => "before",
                        Phase::After => "after",
                    },
                    site.name(),
                    point.action
                ));
            }
        }
    }
}

fn var_text(name: &str) -> Option<String> {
    std::env::var_os(name).map(|value| {
        value
            .into_string()
            .unwrap_or_else(|_| fail(&format!("{name} が UTF-8 でない")))
    })
}

fn contract() -> Contract {
    let now = var_text("R4H_CONTRACT_NOW").map(|text| {
        text.parse::<i64>()
            .unwrap_or_else(|_| fail("R4H_CONTRACT_NOW が整数でない"))
    });
    let monotonic = var_text("R4H_CONTRACT_MONOTONIC")
        .map(|text| {
            text.split(',')
                .map(|v| {
                    v.trim()
                        .parse::<f64>()
                        .unwrap_or_else(|_| fail("R4H_CONTRACT_MONOTONIC が数の並びでない"))
                })
                .collect()
        })
        .unwrap_or_default();
    let max_seconds = var_text("R4H_CONTRACT_MAX_SECONDS").map(|text| {
        text.parse::<f64>()
            .unwrap_or_else(|_| fail("R4H_CONTRACT_MAX_SECONDS が数でない"))
    });
    let points = var_text("R4H_CONTRACT_AT")
        .map(|text| {
            let value: serde_json::Value = serde_json::from_str(&text)
                .unwrap_or_else(|_| fail("R4H_CONTRACT_AT が JSON でない"));
            value
                .as_array()
                .unwrap_or_else(|| fail("R4H_CONTRACT_AT が配列でない"))
                .iter()
                .map(parse_point)
                .collect()
        })
        .unwrap_or_default();
    Contract {
        now,
        monotonic: RefCell::new(monotonic),
        max_seconds,
        points,
        seen: RefCell::new(HashMap::new()),
    }
}

fn host_env() -> HostEnv {
    let codepoints = |name: &str| {
        std::env::var_os(name).map(|value| environment_guard::pystr::decode_fs(value.as_bytes()))
    };
    let bytes = |name: &str| std::env::var_os(name).map(OsStringExt::into_vec);
    HostEnv {
        columns: codepoints("COLUMNS"),
        lines: codepoints("LINES"),
        terminal_columns: dev_workflow_platform::r4b_process::stdout_columns(),
        tz: bytes("TZ"),
        tzdir: bytes("TZDIR"),
    }
}

fn main() -> std::process::ExitCode {
    if std::env::var_os("R4H_CONTRACT_PARTS").is_some_and(|value| value == "3") {
        return r4h3_parts::run();
    }
    let inject = contract();
    let env = host_env();
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    std::process::ExitCode::from(host_check::run_process(&args, &env, &inject))
}
