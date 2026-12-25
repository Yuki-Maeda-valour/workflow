#![forbid(unsafe_code)]
//! R4H-1(#550)と R4H-2(#548)専用の検査入口。製品の登録表(`commands/mod.rs`)を変えず、旧版 `host-check.py` と同じ argv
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
//!
//! # 部品の検査(R4H-2。`R4H_CONTRACT_PARTS=1` のときだけ)
//!
//! 標準入力の JSON の行(`{"id": …, "op": <名前>, "args": {…}}`)を 1 行ずつ読み、`{"id": …, "ok": …}` か
//! `{"id": …, "error": [型, 文]}` を 1 行ずつ書く。引数(argv)がある・`op` を知らない・引数が足りないか余る・形が違うときは、
//! 差し込みの失敗と同じ終了コード 97 で止まる。
//!
//! - 文字列は文字番号の配列、バイト列は 16 進の文字列で渡す(単独のサロゲートを JSON の文字列では渡せないため)。
//! - 設定の値は `null`・真偽と、`{"i": <10 進>}`・`{"s": <文字列>}`・`{"l": [値…]}`・`{"d": [[値, 値]…]}` で渡す。
//! - `op` は `frontmatter`・`rules` の公開の関数の名前と、全部の文字番号を調べる `scan`。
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

/// 部品の検査(`R4H_CONTRACT_PARTS=1`)。
mod parts {
    use super::environment_guard::pystr::is_space;
    use super::environment_guard::pyvalue::{PyDict, PyInt, PyValue};
    use super::environment_guard::settings::split_rules;
    use super::host_check::frontmatter::{self as fm, CrossCheck, Refusal};
    use super::host_check::rules::{self, Rule};
    use super::{fail, hex};
    use dev_workflow_core::loop_state::CodepointString;
    use serde_json::{Value, json};
    use std::io::{BufRead, Write};

    type Cps = Vec<u32>;
    type Outcome = Result<Value, Refusal>;

    /// 引数。使った数を数え、余りがあれば止める。
    struct Args<'a> {
        fields: &'a serde_json::Map<String, Value>,
        used: std::cell::Cell<usize>,
    }
    impl Args<'_> {
        fn field(&self, name: &str) -> &Value {
            self.used.set(self.used.get() + 1);
            self.fields
                .get(name)
                .unwrap_or_else(|| fail(&format!("引数 {name} が無い")))
        }
        fn text(&self, name: &str) -> Cps {
            text(self.field(name))
        }
        fn texts(&self, name: &str) -> Vec<Cps> {
            array(self.field(name)).iter().map(text).collect()
        }
        fn flag(&self, name: &str) -> bool {
            self.field(name)
                .as_bool()
                .unwrap_or_else(|| fail(&format!("{name} が真偽でない")))
        }
        fn number(&self, name: &str) -> usize {
            self.field(name)
                .as_u64()
                .and_then(|n| usize::try_from(n).ok())
                .unwrap_or_else(|| fail(&format!("{name} が 0 以上の整数でない")))
        }
    }

    fn array(value: &Value) -> &[Value] {
        value.as_array().unwrap_or_else(|| fail("引数が配列でない"))
    }

    fn text(value: &Value) -> Cps {
        array(value)
            .iter()
            .map(|c| {
                c.as_u64()
                    .and_then(|c| u32::try_from(c).ok())
                    .filter(|&c| c <= 0x10ffff)
                    .unwrap_or_else(|| fail("文字番号でない"))
            })
            .collect()
    }

    fn py_text(points: Cps) -> PyValue {
        PyValue::Str(
            CodepointString::try_from_codepoints(points).unwrap_or_else(|_| fail("文字番号でない")),
        )
    }

    fn value_in(value: &Value) -> PyValue {
        match value {
            Value::Null => return PyValue::None,
            Value::Bool(b) => return PyValue::Bool(*b),
            _ => {}
        }
        let (kind, inner) = value
            .as_object()
            .filter(|map| map.len() == 1)
            .and_then(|map| map.iter().next())
            .unwrap_or_else(|| fail("値の形が違う"));
        match kind.as_str() {
            "i" => {
                let digits = inner
                    .as_str()
                    .filter(|text| {
                        let body = text.strip_prefix('-').unwrap_or(text);
                        !body.is_empty() && body.bytes().all(|b| b.is_ascii_digit())
                    })
                    .unwrap_or_else(|| fail("整数の値でない"));
                PyValue::Int(PyInt::from_decimal(
                    digits.starts_with('-'),
                    digits.trim_start_matches('-'),
                ))
            }
            "s" => py_text(text(inner)),
            "l" => PyValue::List(array(inner).iter().map(value_in).collect()),
            "d" => {
                let mut dict = PyDict::new();
                for pair in array(inner) {
                    let [key, value] = array(pair) else {
                        fail("対応表の組が 2 つでない")
                    };
                    if dict.insert(value_in(key), value_in(value)).is_err() {
                        fail("対応表の鍵にできない値")
                    }
                }
                PyValue::Dict(dict)
            }
            _ => fail("値の種類を知らない"),
        }
    }

    fn value_out(value: &PyValue) -> Value {
        match value {
            PyValue::None => Value::Null,
            PyValue::Bool(b) => json!(b),
            PyValue::Int(int) => match int.to_i64() {
                Some(int) => json!({"i": int.to_string()}),
                None => fail("大きすぎる整数を返した"),
            },
            PyValue::Str(text) => json!({"s": text.as_codepoints()}),
            PyValue::List(items) => json!({"l": items.iter().map(value_out).collect::<Vec<_>>()}),
            PyValue::Dict(dict) => {
                json!({"d": dict.iter().map(|(k, v)| [value_out(k), value_out(v)]).collect::<Vec<_>>()})
            }
            PyValue::Float(_) | PyValue::Bytes(_) => fail("返さない種類の値"),
        }
    }

    fn rule_out(rule: &Rule) -> Value {
        match rule {
            Rule::Unknown(text) => json!(["unknown", text]),
            Rule::All(tool) => json!(["all", tool]),
            Rule::Exact(tool, text) => json!(["exact", tool, text]),
            Rule::Prefix(tool, head) => json!(["prefix", tool, head]),
            Rule::Tool(tool) => json!(["tool", tool]),
            Rule::Scoped(tool, spec) => json!(["scoped", tool, spec]),
        }
    }

    /// 全部の文字番号のうち、`name` の判定が真になる物。
    fn scan(name: &str) -> Value {
        let test: Box<dyn Fn(u32) -> bool> = match name {
            "space" => Box::new(is_space),
            "leading_blank" => Box::new(fm::leading_blank),
            "key_guard" => Box::new(fm::key_guard_letter),
            "name_start" => Box::new(rules::name_start),
            "name_part" => Box::new(rules::name_part),
            "bash_word" => Box::new(rules::bash_word_char),
            _ => {
                let index = name
                    .strip_prefix("key_letter_")
                    .and_then(|index| index.parse::<usize>().ok())
                    .filter(|&index| index < 12)
                    .unwrap_or_else(|| fail("scan の名前を知らない"));
                Box::new(move |c| fm::key_letter(index, c))
            }
        };
        json!((0..=0x10ffff).filter(|&c| test(c)).collect::<Vec<u32>>())
    }

    fn run_op(op: &str, args: &Args<'_>) -> Outcome {
        Ok(match op {
            "key_guard_count" => json!(fm::key_guard_count(&args.text("text"))),
            "has_key_text" => json!(fm::has_key_text(&args.text("text"))),
            "split_rules" => json!(split_rules(&args.text("value"))),
            "host_split" => json!(fm::host_split(&args.text("value"))),
            "split_both" => json!(fm::split_both(&args.text("value"))?),
            "scalar" => json!(fm::scalar(&args.text("text"))?),
            "flow_items" => json!(fm::flow_items(&args.text("text"))?),
            "normalize_region" => json!(fm::normalize_region(&args.text("region"))),
            "frontmatter_region" => json!(fm::frontmatter_region(&args.text("text"))),
            "repair_like_host" => json!(fm::repair_like_host(&args.text("region"))),
            "parse_frontmatter_lines" => json!(fm::parse_frontmatter_lines(&args.text("text"))?),
            "cross_check_yaml" => {
                let found = match args.field("found") {
                    Value::Null => None,
                    found => Some(array(found).iter().map(text).collect::<Vec<_>>()),
                };
                fm::cross_check_yaml(&args.text("region"), found.as_deref(), args.number("depth"))?;
                Value::Null
            }
            "frontmatter_grants" => {
                let raw = hex(args
                    .field("raw")
                    .as_str()
                    .unwrap_or_else(|| fail("raw が文字列でない")));
                let depth = args.number("depth");
                json!(if args.flag("cross_check") {
                    fm::frontmatter_grants(&raw, depth)?
                } else {
                    fm::frontmatter_grants_for_comparison(&raw, depth, CrossCheck::Skip)?
                })
            }
            "validate_direct_allow_rules" => json!(rules::validate_direct_allow_rules(
                &value_in(args.field("rules")),
                &args.text("kind"),
            )?),
            "permission_allow" => json!(rules::permission_allow(
                &value_in(args.field("settings")),
                &args.text("kind"),
            )?),
            "direct_allow_policy" => {
                let PyValue::Dict(settings) = value_in(args.field("settings")) else {
                    fail("settings が対応表でない")
                };
                let policy = rules::direct_allow_policy(&settings, &args.texts("allowed_tools"))?;
                json!([value_out(&PyValue::Dict(policy.binding)), policy.allow])
            }
            "known_tool" => json!(rules::known_tool(&args.text("tool"))),
            "parse_rule" => rule_out(&rules::parse_rule(&args.text("rule"))),
            "word_prefix" => json!(rules::word_prefix(&args.text("text"), &args.text("prefix"),)),
            "effective_allow" => {
                let (parsed, raw) =
                    rules::effective_allow(&args.texts("allow"), args.flag("classifier"));
                let mut raw: Vec<Cps> = raw.into_iter().collect();
                raw.sort();
                json!([parsed.iter().map(rule_out).collect::<Vec<_>>(), raw])
            }
            "covered" => json!(rules::covered(
                &args.text("rule"),
                &args.texts("allow"),
                args.flag("classifier"),
            )),
            "judge_rules" => json!(rules::judge_rules(
                &args.texts("rules"),
                &args.texts("allow"),
                args.flag("classifier"),
            )?),
            "scan" => scan(
                args.field("name")
                    .as_str()
                    .unwrap_or_else(|| fail("name が文字列でない")),
            ),
            _ => fail(&format!("op を知らない: {op}")),
        })
    }

    pub fn run() {
        let mut out = std::io::BufWriter::new(std::io::stdout().lock());
        for line in std::io::stdin().lock().lines() {
            let line = line.unwrap_or_else(|_| fail("標準入力を読めない"));
            let row: Value =
                serde_json::from_str(&line).unwrap_or_else(|_| fail("入力の行が JSON でない"));
            let fields = row
                .as_object()
                .filter(|row| row.len() == 3)
                .unwrap_or_else(|| fail("入力の行の形が違う"));
            let (Some(id), Some(Value::String(op)), Some(Value::Object(args))) =
                (fields.get("id"), fields.get("op"), fields.get("args"))
            else {
                fail("入力の行の形が違う")
            };
            let args = Args {
                fields: args,
                used: std::cell::Cell::new(0),
            };
            let outcome = run_op(op, &args);
            if args.used.get() != args.fields.len() {
                fail(&format!("{op} の引数が余る"));
            }
            let reply = match outcome {
                Ok(value) => json!({"id": id, "ok": value}),
                Err(refusal) => {
                    json!({"id": id, "error": [refusal.type_name(), refusal.message()]})
                }
            };
            if writeln!(out, "{reply}").is_err() {
                fail("標準出力へ書けない");
            }
        }
        if out.flush().is_err() {
            fail("標準出力へ書けない");
        }
    }
}

fn main() -> std::process::ExitCode {
    if std::env::var_os("R4H_CONTRACT_PARTS").is_some_and(|value| value == "3") {
        return r4h3_parts::run();
    }
    if std::env::var_os("R4H_CONTRACT_PARTS").is_some_and(|value| value == "1") {
        if std::env::args_os().len() > 1 {
            fail("R4H_CONTRACT_PARTS=1 の回は引数を受けない");
        }
        parts::run();
        return std::process::ExitCode::SUCCESS;
    }
    let inject = contract();
    let env = host_env();
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    std::process::ExitCode::from(host_check::run_process(&args, &env, &inject))
}
