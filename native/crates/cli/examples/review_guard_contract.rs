#![deny(unsafe_code)]
//! R4V(#590)専用の検査入口。製品の登録表を変えず、`review_guard` を `#[path]` で取り込む。
//!
//! - 引数は、旧版を `python3 -B review-guard.py <引数…>` で起動したときの `<引数…>` と同じ。
//! - `argv[0]` が `diff-snapshot.sh` に完全に一致するときだけ、`main` の最初で S3D の入口へ入る(事前検査の子)。
//! - 先頭の引数が `--review-guard-check-process` に完全に一致するときだけ、`main` の最初で監督の子の入口へ入る。
//! - 検査だけの環境変数(どれも、製品の入口には無い。旧版の側は `native/ci/review_guard_fixtures/wrap.py` が読む):
//!   - `R4V_CONTRACT_AT`・`R4V_CONTRACT_LOG`: 決まった地点で変化を起こす差し込みと、その記録(下の [`Actions`])。
//!   - `R4V_CONTRACT_MAX_FILE_BYTES`・`_MAX_READ_SECONDS`・`_PRECHECK_TIMEOUT`・`_CHILD_TIMEOUT`: 上限の値。
//!   - `R4V_CONTRACT_PRECHECK_STUB`: 事前検査の子が、S3D の代わりに実行するファイルの絶対パス。
//!   - `R4V_CONTRACT_NO_PASSWD=1`: 利用者の登録情報が無いことにする。
//!   - `R4V_CONTRACT_TEMP_NAMES`: 一時フォルダの名前の 8 文字の並び(JSON の配列)。使い切ったら終了 97。
//!   - `R4V_CONTRACT_ARGS=1`: 解析の結果を JSON の 1 行で出して終わる。
//!   - 値の形が違えば、本体を動かさずに終了 97 で止まる。

#[allow(dead_code)]
#[path = "../src/commands/diff_snapshot/mod.rs"]
mod diff_snapshot;
#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;
#[allow(dead_code)]
#[path = "../src/commands/host_check/mod.rs"]
mod host_check;
#[path = "../src/commands/review_guard/mod.rs"]
mod review_guard;
#[allow(dead_code, clippy::duplicate_mod)]
#[path = "../src/commands/task_digest/mod.rs"]
mod task_digest_definition;

// 製品の `commands` の形を、この入口の中に作る(登録表には載せない)。
mod commands {
    pub(crate) use super::check_process;
    pub(crate) use super::environment_guard;
    pub(crate) use super::host_check;
    pub(crate) use super::task_digest_definition as task_digest;
}

use environment_guard::error::PyException;
use environment_guard::pyjson::{DumpOptions, Hooks as JsonHooks, PyCtx, dumps, loads_bytes};
use environment_guard::pyops::{as_text, text, text_of};
use environment_guard::pystr::{encode_fs, to_string};
use environment_guard::pyvalue::{PyDict, PyValue};
use review_guard::args::Args;
use review_guard::inject::{Inject, Phase, sites};
use review_guard::{Cps, Guard, Hooks, Limit, Limits};
use std::collections::VecDeque;
use std::ffi::OsString;
use std::io::Write;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{FileTypeExt, PermissionsExt};
use std::path::{Path, PathBuf};

// 受け継いだ `SIGPIPE` の扱いを、`main` より前に控える(S2E)。
dev_workflow_platform::s2e_record_startup_state!();

// この実行物だけが、`main` より前の SIGPIPE と fd の状態を記録する(S3D の example と同じ)。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(target_os = "macos", unsafe(link_section = "__DATA,__mod_init_func"))]
static REMEMBER_STARTUP_STATE: extern "C" fn() =
    dev_workflow_platform::diff_snapshot::signals::remember_startup_state;

/// 差し込みの失敗。比較を続けない。
fn fail(message: &str) -> ! {
    let _ = std::io::stderr().write_all(format!("r4v_inject: {message}\n").as_bytes());
    std::process::exit(97);
}

fn variable(name: &str) -> Option<OsString> {
    std::env::var_os(format!("R4V_CONTRACT_{name}"))
}

fn number<T: std::str::FromStr>(name: &str) -> Option<T> {
    let value = variable(name)?;
    let parsed = value.to_str().and_then(|value| value.parse().ok());
    Some(parsed.unwrap_or_else(|| fail(&format!("R4V_CONTRACT_{name} の値が不正"))))
}

fn enabled(name: &str) -> bool {
    variable(name).is_some_and(|value| value == "1")
}

// ---------------------------------------------------------------- 差し込み

/// 地点 1 つ分の指定。`actions` は `inject_actions.py` と同じ辞書の並び。
struct Point {
    id: PyValue,
    site: String,
    phase: String,
    n: i64,
    subject: Option<Cps>,
    actions: Vec<PyDict>,
    count: i64,
}

/// `R4V_CONTRACT_AT` の差し込み。
struct Actions {
    points: Vec<Point>,
    log: Option<PathBuf>,
    clock: f64,
    no_passwd: bool,
    temp_names: Option<VecDeque<String>>,
}

fn field<'a>(data: &'a PyDict, key: &str) -> &'a PyValue {
    data.get_str(key)
        .unwrap_or_else(|| fail(&format!("差し込みの欄 {key} が無い")))
}

fn string(data: &PyDict, key: &str) -> String {
    let value = as_text(field(data, key));
    to_string(value.unwrap_or_else(|| fail(&format!("差し込みの欄 {key} が文字でない"))))
}

fn integer(data: &PyDict, key: &str) -> i64 {
    match field(data, key) {
        PyValue::Int(value) => value.to_i64(),
        _ => None,
    }
    .unwrap_or_else(|| fail(&format!("差し込みの欄 {key} が整数でない")))
}

fn path(data: &PyDict, key: &str) -> PathBuf {
    let value = as_text(field(data, key)).and_then(|value| encode_fs(value).ok());
    let bytes = value.unwrap_or_else(|| fail(&format!("差し込みの欄 {key} がパスでない")));
    PathBuf::from(OsString::from_vec(bytes))
}

fn point(value: &PyValue) -> Point {
    let data = value
        .as_dict()
        .unwrap_or_else(|| fail("差し込みの要素が辞書でない"));
    let site = string(data, "site");
    if !sites::known(&site) {
        fail(&format!("知らない地点: {site}"));
    }
    let subject = data.get_str("subject").and_then(as_text);
    Point {
        id: field(data, "id").clone(),
        site,
        phase: string(data, "phase"),
        n: integer(data, "n"),
        subject: subject.map(<[u32]>::to_vec),
        actions: field(data, "actions")
            .as_list()
            .unwrap_or_default()
            .iter()
            .map(|action| {
                let action = action.as_dict().cloned();
                action.unwrap_or_else(|| fail("差し込みの動作が辞書でない"))
            })
            .collect(),
        count: 0,
    }
}

/// `R4V_CONTRACT_TEMP_NAMES`。
fn temp_names(raw: &[u8]) -> VecDeque<String> {
    let Ok(PyValue::List(items)) = loads_bytes(raw, JsonHooks::None, PyCtx::new(1)) else {
        fail("R4V_CONTRACT_TEMP_NAMES が JSON の配列でない");
    };
    let names = items.iter().map(|item| as_text(item).map(to_string));
    names
        .map(|name| match name {
            // パスの区切りを通さない。
            Some(name) if name.len() == 8 && !name.contains('/') => name,
            _ => fail("R4V_CONTRACT_TEMP_NAMES の名前が 8 文字でない"),
        })
        .collect()
}

impl Actions {
    fn from_environment() -> Self {
        let points = variable("AT").filter(|value| !value.is_empty());
        let points = points.map_or_else(Vec::new, |value| {
            match loads_bytes(value.as_bytes(), JsonHooks::None, PyCtx::new(1)) {
                Ok(PyValue::List(items)) => items.iter().map(point).collect(),
                _ => fail("R4V_CONTRACT_AT が JSON の配列でない"),
            }
        });
        Self {
            points,
            log: variable("LOG").map(PathBuf::from),
            clock: 0.0,
            no_passwd: enabled("NO_PASSWD"),
            temp_names: variable("TEMP_NAMES").map(|value| temp_names(value.as_bytes())),
        }
    }

    fn record(&self, index: usize, subject: Option<&Cps>, values: Vec<PyValue>) {
        let Some(log) = &self.log else { return };
        let point = &self.points[index];
        let mut line = PyDict::new();
        line.insert_str("id", point.id.clone());
        line.insert_str("site", text_of(&point.site));
        line.insert_str("phase", text_of(&point.phase));
        line.insert_str("n", PyValue::from(point.n));
        line.insert_str("subject", subject.cloned().map_or(PyValue::None, text));
        line.insert_str("values", PyValue::List(values));
        let line = dumps(&PyValue::Dict(line), DumpOptions::SORT_KEY, PyCtx::new(1))
            .unwrap_or_else(|_| fail("記録を JSON にできない"));
        let written = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(log)
            .and_then(|mut file| file.write_all(format!("{}\n", to_string(&line)).as_bytes()));
        if let Err(error) = written {
            fail(&format!("記録を書けない: {error}"));
        }
    }
}

impl Inject for Actions {
    fn active(&self) -> bool {
        !self.points.is_empty()
    }

    fn at(&mut self, site: &'static str, phase: Phase, subject: Option<&Cps>) -> Option<i32> {
        let mut failure = None;
        for index in 0..self.points.len() {
            let point = &mut self.points[index];
            if point.site != site || point.phase != phase.name() {
                continue;
            }
            if point.subject.is_some() && point.subject.as_ref() != subject {
                continue;
            }
            point.count += 1;
            if point.count != point.n {
                continue;
            }
            let actions = point.actions.clone();
            let (mut values, mut signals) = (Vec::new(), Vec::new());
            for action in &actions {
                let kind = string(action, "action");
                let before = value_of(&kind, action);
                match kind.as_str() {
                    "errno" => failure = Some(errno(&string(action, "name"))),
                    "clock" => {
                        self.clock += match field(action, "add") {
                            PyValue::Float(value) => *value,
                            _ => integer(action, "add") as f64,
                        }
                    }
                    "sigint" => signals.push(dev_workflow_platform::environment_guard::SIGINT),
                    // POSIX の SIGTERM。Linux と Mac で同じ番号。
                    "sigterm" => signals.push(15),
                    _ => {
                        if let Err(error) = perform(&kind, action) {
                            fail(&format!(
                                "{} {site} の動作に失敗した: {error}",
                                phase.name()
                            ));
                        }
                    }
                }
                let after = value_of(&kind, action);
                values.push(PyValue::List(vec![text_of(&before), text_of(&after)]));
            }
            self.record(index, subject, values);
            for signal in signals {
                if let Err(error) =
                    dev_workflow_platform::restore_taskmd::signal_current_thread(signal)
                {
                    fail(&format!("信号を送れない: {error}"));
                }
            }
        }
        failure
    }

    fn clock(&self) -> f64 {
        self.clock
    }

    fn no_passwd(&self) -> bool {
        self.no_passwd
    }

    fn temp_name(&mut self) -> Option<String> {
        let name = self.temp_names.as_mut()?.pop_front();
        Some(name.unwrap_or_else(|| fail("R4V_CONTRACT_TEMP_NAMES の名前を使い切った")))
    }
}

/// `errno` モジュールの名前から番号へ(比較の場面が使う物だけ)。
fn errno(name: &str) -> i32 {
    let mac = cfg!(target_os = "macos");
    match name {
        "EPERM" => 1,
        "ENOENT" => 2,
        "EINTR" => 4,
        "EIO" => 5,
        "EBADF" => 9,
        "EACCES" => 13,
        "EEXIST" => 17,
        "EXDEV" => 18,
        "ENOTDIR" => 20,
        "EISDIR" => 21,
        "EINVAL" => 22,
        "ENFILE" => 23,
        "EMFILE" => 24,
        "EFBIG" => 27,
        "ENOSPC" => 28,
        "EROFS" => 30,
        "EPIPE" => 32,
        "EAGAIN" => {
            if mac {
                35
            } else {
                11
            }
        }
        "ELOOP" => {
            if mac {
                62
            } else {
                40
            }
        }
        _ => fail(&format!("知らない errno: {name}")),
    }
}

fn fingerprint(path: &Path) -> String {
    let Ok(info) = path.symlink_metadata() else {
        return "absent".to_owned();
    };
    let mode = format!("{:04o}", info.permissions().mode() & 0o7777);
    let kind = info.file_type();
    if kind.is_file() {
        let sum = std::fs::read(path).map(|raw| environment_guard::pyops::sha_hex(&raw));
        format!("file:{mode}:{}", sum.as_deref().unwrap_or("unreadable"))
    } else if kind.is_symlink() {
        let link = std::fs::read_link(path).unwrap_or_default();
        let hex: Vec<String> = link
            .as_os_str()
            .as_bytes()
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        format!("symlink:{}", hex.concat())
    } else if kind.is_dir() {
        match std::fs::read_dir(path) {
            Ok(entries) => format!("dir:{mode}:{}", entries.count()),
            Err(_) => format!("dir:{mode}:unreadable"),
        }
    } else if kind.is_fifo() {
        format!("fifo:{mode}")
    } else {
        "other".to_owned()
    }
}

fn value_of(kind: &str, action: &PyDict) -> String {
    if matches!(kind, "errno" | "clock" | "sigint" | "sigterm") {
        return "-".to_owned();
    }
    let shown = fingerprint(&path(action, "path"));
    if kind == "rename" {
        return format!("{shown}|{}", fingerprint(&path(action, "to")));
    }
    shown
}

fn data(action: &PyDict) -> Vec<u8> {
    let hex = string(action, "data_hex");
    hex.as_bytes()
        .chunks(2)
        .map(|pair| {
            let pair = std::str::from_utf8(pair).unwrap_or_default();
            u8::from_str_radix(pair, 16).unwrap_or_else(|_| fail("data_hex が 16 進でない"))
        })
        .collect()
}

fn perform(kind: &str, action: &PyDict) -> std::io::Result<()> {
    let place = path(action, "path");
    match kind {
        "write" => std::fs::write(&place, data(action)),
        "append" => std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(&place)?
            .write_all(&data(action)),
        "remove" => std::fs::remove_file(&place),
        "rmtree" => std::fs::remove_dir_all(&place),
        "rename" => std::fs::rename(&place, path(action, "to")),
        "chmod" => {
            let mode = u32::try_from(integer(action, "mode")).unwrap_or_default();
            std::fs::set_permissions(&place, std::fs::Permissions::from_mode(mode))
        }
        "symlink" => std::os::unix::fs::symlink(path(action, "to"), &place),
        "mkdir" => std::fs::create_dir(&place),
        "mkfifo" => {
            dev_workflow_platform::implement_guard::make_fifo(place.as_os_str().as_bytes(), 0o666)
        }
        "utime" => {
            let elapsed = u64::try_from(integer(action, "mtime_ns")).unwrap_or_default();
            let time = std::time::UNIX_EPOCH + std::time::Duration::from_nanos(elapsed);
            let times = std::fs::FileTimes::new()
                .set_accessed(time)
                .set_modified(time);
            std::fs::File::open(&place)?.set_times(times)
        }
        _ => fail(&format!("未知の動作: {kind}")),
    }
}

// ---------------------------------------------------------------- 検査専用の口

/// `R4V_CONTRACT_ARGS`: 解析の結果だけを出す。
fn print_arguments(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let shown = dumps(
        &PyValue::Dict(args.to_dict()),
        DumpOptions::SORT_KEY,
        PyCtx::new(2),
    )?;
    guard.print(&shown)?;
    Ok(0)
}

/// 事前検査の子。`R4V_CONTRACT_PRECHECK_STUB` があれば、S3D の代わりにそれを実行する。git に渡す組を作る子
/// (`--git-env`)には当てない。
fn precheck_child(arguments: Vec<OsString>) -> std::process::ExitCode {
    use std::os::unix::process::CommandExt;
    let environment = arguments.iter().any(|argument| argument == "--git-env");
    let Some(stub) = variable("PRECHECK_STUB").filter(|_| !environment) else {
        return diff_snapshot::main_entry().into();
    };
    let error = std::process::Command::new(&stub).args(arguments).exec();
    fail(&format!("事前検査の代わりを実行できない: {error}"))
}

fn main() -> std::process::ExitCode {
    let mut arguments = std::env::args_os();
    let name = arguments.next();
    let arguments: Vec<OsString> = arguments.collect();
    if name.is_some_and(|name| name == review_guard::CHILD_NAME) {
        return precheck_child(arguments);
    }
    if let Some(rest) = review_guard::check_process_arguments(&arguments) {
        return review_guard::check_process_child(rest, check_process::run).into();
    }
    let limits = Limits {
        max_file_bytes: number("MAX_FILE_BYTES").unwrap_or(Limits::LEGACY.max_file_bytes),
        max_read_seconds: number("MAX_READ_SECONDS").unwrap_or(Limits::LEGACY.max_read_seconds),
        precheck_timeout: number("PRECHECK_TIMEOUT")
            .map_or(Limits::LEGACY.precheck_timeout, Limit::new),
        child_timeout: number("CHILD_TIMEOUT").map_or(Limits::LEGACY.child_timeout, Limit::new),
    };
    let hooks = Hooks {
        inject: Box::new(Actions::from_environment()),
        limits,
        parsed: enabled("ARGS").then_some(print_arguments as review_guard::Handler),
    };
    review_guard::run_process(&arguments, hooks).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_point_fires_once_and_reports_the_values_before_and_after() {
        let base = std::env::temp_dir().join(format!("r4v-inject-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        let (file, log) = (base.join("f"), base.join("log"));
        let spec = format!(
            r#"{{"id":"a","site":"git","phase":"before","n":2,"actions":[{{"action":"write","path":"{}","data_hex":"41"}},{{"action":"errno","name":"EIO"}}]}}"#,
            file.display()
        );
        let value = loads_bytes(spec.as_bytes(), JsonHooks::None, PyCtx::new(1)).unwrap();
        let mut actions = Actions {
            points: vec![point(&value)],
            log: Some(log.clone()),
            clock: 0.0,
            no_passwd: false,
            temp_names: None,
        };
        assert_eq!(actions.at(sites::GIT, Phase::Before, None), None);
        assert_eq!(actions.at(sites::GIT, Phase::After, None), None);
        assert_eq!(actions.at(sites::GIT, Phase::Before, None), Some(5));
        assert_eq!(actions.at(sites::GIT, Phase::Before, None), None);
        assert_eq!(std::fs::read(&file).unwrap(), b"A");
        let line = std::fs::read_to_string(&log).unwrap();
        std::fs::remove_dir_all(&base).unwrap();
        assert_eq!(line.lines().count(), 1);
        assert!(line.contains(r#""values": [["absent", "file:0"#), "{line}");
        assert!(
            line.contains(r#"["-", "-"]"#) && line.contains(r#""subject": null"#),
            "{line}"
        );
    }
}

// ---------------------------------------------------------------- R4V-3 の取り込み(R4V-3〈#592〉が、この下に足す)

#[allow(dead_code, unused_imports, clippy::duplicate_mod)]
#[path = "../src/commands/check_process/mod.rs"]
mod check_process;

// 監督の子の入口(R4Q)が読む、`main` より前の標準の入出力の状態。読むだけで変えない(R4Q の検査の入口と同じ)。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(
    target_os = "macos",
    unsafe(link_section = "__DATA,__mod_init_func,mod_init_funcs")
)]
static CAPTURE_BEFORE_MAIN: unsafe extern "C" fn() =
    dev_workflow_platform::check_links::capture_before_main;
