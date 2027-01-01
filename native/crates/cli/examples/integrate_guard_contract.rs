#![deny(unsafe_code)]
//! R4M(#605・#606)専用の検査入口。製品の登録表を変えず、`integrate_guard`・`secret_profiles`・`publish_guard` を
//! `#[path]` で取り込む。
//!
//! - 引数は、旧版を `python3 -B <スクリプト> <引数…>` で起動したときの `<引数…>` と同じ。
//! - 動かす物は `argv[0]` で決める。完全に一致するときだけ、子の入口へ入る。
//!   - `diff-snapshot.sh`: S3D の入口(事前検査と、glob から ERE への変換の子)。
//!   - `secret-profiles.py`: 機密指定の部品(`exclude` の子。旧版との直接の比べにも使う)。
//!   - `origin-repo.py`: R4N の origin の判定(`merge` の子)。
//!   - ほか: `integrate-guard.py`。
//! - 検査だけの環境変数(どれも、製品の入口には無い。旧版の側は `native/ci/integrate_guard_fixtures/guard_wrap.py` が読む):
//!   - `R4M_CONTRACT_INJECT`・`R4M_CONTRACT_LOG`: 決まった地点で変化を起こす差し込みの一覧のファイルと、その記録(下の [`Actions`])。
//!   - `R4M_CONTRACT_OPENED`: 作業ツリーのファイルを開く直前と、リンクを読む直前に、名前を書き足すファイル。
//!   - `R4M_CONTRACT_FILE_LIMIT`・`_JSON_LIMIT`・`_GIT_TIMEOUT`・`_PRECHECK_TIMEOUT`・`_TOOL_TIMEOUT`・`_GREP_TIMEOUT`・
//!     `_SECRET_GIT_TIMEOUT`: 上限の値。
//!   - `R4M_CONTRACT_NET_TIMEOUT`: fetch・取り込み・中断・commit の `git` の上限。`INTEGRATE_GUARD_NET_TIMEOUT` より先に効く。
//!   - `R4M_CONTRACT_PRECHECK_STUB`・`_ERE_STUB`・`_SECRET_STUB`・`_ORIGIN_STUB`: 子が、部品の代わりに実行するファイルの絶対パス。
//!   - `R4M_CONTRACT_ARGS=1`: 解析の結果を JSON の 1 行で出して終わる。
//!   - 値の形が違えば、本体を動かさずに終了 97 で止まる。

#[allow(dead_code)]
#[path = "../src/commands/diff_snapshot/mod.rs"]
mod diff_snapshot;
#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;
#[allow(dead_code)]
#[path = "../src/commands/host_check/mod.rs"]
mod host_check;
#[path = "../src/commands/integrate_guard/mod.rs"]
mod integrate_guard;
#[allow(dead_code)]
#[path = "../src/commands/publish_guard/mod.rs"]
mod publish_guard;
#[path = "../src/commands/secret_profiles/mod.rs"]
mod secret_profiles;

// 製品の `commands` の形を、この入口の中に作る(登録表には載せない)。
mod commands {
    pub(crate) use super::environment_guard;
    pub(crate) use super::host_check;
    pub(crate) use super::secret_profiles;
}

use environment_guard::pyjson::{DumpOptions, Hooks as JsonHooks, PyCtx, dumps, loads_bytes};
use environment_guard::pyops::{as_text, text, text_of};
use environment_guard::pystr::{encode_fs, to_string};
use environment_guard::pyvalue::{PyDict, PyValue};
use integrate_guard::Limits;
use integrate_guard::child::{CONFIG_DIGEST, DIFF_SNAPSHOT, ORIGIN_REPO};
use integrate_guard::inject::{Inject, Phase, known, sites};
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
    let _ = std::io::stderr().write_all(format!("r4m_inject: {message}\n").as_bytes());
    std::process::exit(97);
}

fn variable(name: &str) -> Option<OsString> {
    std::env::var_os(format!("R4M_CONTRACT_{name}"))
}

/// 上限の値。無ければ旧版の値。
fn number<T: std::str::FromStr>(name: &str, default: T) -> T {
    let Some(value) = variable(name) else {
        return default;
    };
    let parsed = value.to_str().and_then(|value| value.parse().ok());
    parsed.unwrap_or_else(|| fail(&format!("R4M_CONTRACT_{name} の値が不正")))
}

// ---------------------------------------------------------------- 差し込み

/// 地点 1 つ分の指定。`actions` は `inject_actions.py` と同じ辞書の並び。
struct Point {
    id: PyValue,
    site: String,
    phase: String,
    n: i64,
    subject: Option<Vec<u32>>,
    actions: Vec<PyDict>,
    count: i64,
}

/// `R4M_CONTRACT_INJECT` の差し込みと、開いた名前の記録。
struct Actions {
    points: Vec<Point>,
    log: Option<PathBuf>,
    opened: Option<PathBuf>,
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
    if !known(&site) {
        fail(&format!("知らない地点: {site}"));
    }
    let phase = string(data, "phase");
    if ![Phase::Before, Phase::After]
        .iter()
        .any(|known| known.name() == phase)
    {
        fail(&format!("知らない側: {phase}"));
    }
    let subject = data.get_str("subject").and_then(as_text);
    let actions = field(data, "actions").as_list();
    let actions = actions.unwrap_or_else(|| fail("差し込みの動作が一覧でない"));
    Point {
        id: field(data, "id").clone(),
        site,
        phase,
        n: integer(data, "n"),
        subject: subject.map(<[u32]>::to_vec),
        actions: actions
            .iter()
            .map(|action| {
                let action = action.as_dict().cloned();
                action.unwrap_or_else(|| fail("差し込みの動作が辞書でない"))
            })
            .collect(),
        count: 0,
    }
}

/// 1 行の JSON を書き足す。
fn append(path: &Path, line: PyDict) {
    let line = dumps(&PyValue::Dict(line), DumpOptions::SORT_KEY, PyCtx::new(1))
        .unwrap_or_else(|_| fail("記録を JSON にできない"));
    let written = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(path)
        .and_then(|mut file| file.write_all(format!("{}\n", to_string(&line)).as_bytes()));
    if let Err(error) = written {
        fail(&format!("記録を書けない: {error}"));
    }
}

fn text_or_none(value: Option<&[u32]>) -> PyValue {
    value.map_or(PyValue::None, |value| text(value.to_vec()))
}

impl Actions {
    fn from_environment() -> Self {
        let points = variable("INJECT").filter(|value| !value.is_empty());
        let points = points.map_or_else(Vec::new, |path| {
            let raw = std::fs::read(path)
                .unwrap_or_else(|error| fail(&format!("R4M_CONTRACT_INJECT を読めない: {error}")));
            match loads_bytes(&raw, JsonHooks::None, PyCtx::new(1)) {
                Ok(PyValue::List(items)) => items.iter().map(point).collect(),
                _ => fail("R4M_CONTRACT_INJECT が JSON の配列でない"),
            }
        });
        Self {
            points,
            log: variable("LOG").map(PathBuf::from),
            opened: variable("OPENED").map(PathBuf::from),
        }
    }

    /// 地点に当たり、今が指定の回である指定の番号。
    fn due(&mut self, site: &str, phase: Phase, subject: Option<&[u32]>) -> Vec<usize> {
        let mut due = Vec::new();
        for (index, point) in self.points.iter_mut().enumerate() {
            let same = point.subject.is_none() || point.subject.as_deref() == subject;
            if point.site == site && point.phase == phase.name() && same {
                point.count += 1;
                if point.count == point.n {
                    due.push(index);
                }
            }
        }
        due
    }

    fn record(&self, index: usize, subject: Option<&[u32]>, values: Vec<PyValue>) {
        let Some(log) = &self.log else { return };
        let point = &self.points[index];
        let mut line = PyDict::new();
        line.insert_str("id", point.id.clone());
        line.insert_str("site", text_of(&point.site));
        line.insert_str("phase", text_of(&point.phase));
        line.insert_str("n", PyValue::from(point.n));
        line.insert_str("subject", text_or_none(subject));
        line.insert_str("values", PyValue::List(values));
        append(log, line);
    }
}

impl Inject for Actions {
    fn at(&mut self, site: &'static str, phase: Phase, subject: Option<&[u32]>) -> Option<i32> {
        let opens = matches!(site, sites::READ_ENTRY_OPEN | sites::READ_ENTRY_READLINK);
        if let Some(opened) = self
            .opened
            .as_ref()
            .filter(|_| opens && phase == Phase::Before)
        {
            let mut line = PyDict::new();
            line.insert_str("site", text_of(site));
            line.insert_str("subject", text_or_none(subject));
            append(opened, line);
        }
        let mut failure = None;
        for index in self.due(site, phase, subject) {
            let actions = self.points[index].actions.clone();
            let (mut values, mut signals) = (Vec::new(), Vec::new());
            for action in &actions {
                let kind = string(action, "action");
                let before = value_of(&kind, action);
                match kind.as_str() {
                    "errno" => failure = Some(errno(&string(action, "name"))),
                    "sigint" => signals.push(dev_workflow_platform::environment_guard::SIGINT),
                    // POSIX の SIGTERM。Linux と Mac で同じ番号。
                    "sigterm" => signals.push(15),
                    _ => {
                        if let Err(error) = perform(&kind, action) {
                            let phase = phase.name();
                            fail(&format!("{phase} {site} の動作に失敗した: {error}"));
                        }
                    }
                }
                let after = value_of(&kind, action);
                values.push(PyValue::List(vec![text_of(&before), text_of(&after)]));
            }
            if failure.is_some() && phase == Phase::After {
                fail(&format!("{site} の後では失敗を起こせない"));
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

    fn skip(&mut self, site: &'static str, phase: Phase, subject: Option<&[u32]>) {
        if !self.due(site, phase, subject).is_empty() {
            fail(&format!("{} {site} では変化を起こせない", phase.name()));
        }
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
    if matches!(kind, "errno" | "sigint" | "sigterm") {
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

/// 部品の代わりの指定があれば、同じ引数で実行する。
fn replaced(stub: &str, arguments: &[OsString]) {
    use std::os::unix::process::CommandExt;
    if let Some(stub) = variable(stub) {
        let error = std::process::Command::new(&stub).args(arguments).exec();
        fail(&format!("部品の代わりを実行できない: {error}"));
    }
}

fn main() -> std::process::ExitCode {
    let mut arguments = std::env::args_os();
    let name = arguments.next().unwrap_or_default();
    let arguments: Vec<OsString> = arguments.collect();
    if name == DIFF_SNAPSHOT {
        if arguments.iter().any(|argument| argument == "--git-env") {
            return diff_snapshot::main_entry().into();
        }
        let precheck = arguments.iter().any(|argument| argument == "--precheck");
        replaced(
            if precheck {
                "PRECHECK_STUB"
            } else {
                "ERE_STUB"
            },
            &arguments,
        );
        return diff_snapshot::main_entry().into();
    }
    if name == ORIGIN_REPO {
        replaced("ORIGIN_STUB", &arguments);
        let helper = publish_guard::helper::Helper::Origin;
        return publish_guard::helper::run(helper, &arguments).into();
    }
    if name == CONFIG_DIGEST {
        let helper = publish_guard::helper::Helper::Digest;
        return publish_guard::helper::run(helper, &arguments).into();
    }
    let show_arguments = variable("ARGS").is_some_and(|value| value == "1");
    if name == secret_profiles::NAME {
        replaced("SECRET_STUB", &arguments);
        let hooks = secret_profiles::Hooks {
            inject: Box::new(Actions::from_environment()),
            git_timeout: number("SECRET_GIT_TIMEOUT", secret_profiles::GIT_TIMEOUT),
            show_arguments,
        };
        return secret_profiles::run_process(&arguments, hooks).into();
    }
    let legacy = Limits::LEGACY;
    let limits = Limits {
        git: number("GIT_TIMEOUT", legacy.git),
        precheck: number("PRECHECK_TIMEOUT", legacy.precheck),
        tool: number("TOOL_TIMEOUT", legacy.tool),
        grep: number("GREP_TIMEOUT", legacy.grep),
        json_bytes: number("JSON_LIMIT", legacy.json_bytes),
        file_bytes: number("FILE_LIMIT", legacy.file_bytes),
        net: legacy.net,
        fixed_net: variable("NET_TIMEOUT").map(|_| number("NET_TIMEOUT", legacy.net)),
    };
    let hooks = integrate_guard::Hooks {
        inject: Box::new(Actions::from_environment()),
        limits,
        show_arguments,
    };
    integrate_guard::run_process(&arguments, hooks).into()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn actions(spec: &str, log: Option<PathBuf>, opened: Option<PathBuf>) -> Actions {
        let value = loads_bytes(spec.as_bytes(), JsonHooks::None, PyCtx::new(1)).unwrap();
        Actions {
            points: vec![point(&value)],
            log,
            opened,
        }
    }

    #[test]
    fn a_point_fires_once_and_reports_the_values_before_and_after() {
        let base = std::env::temp_dir().join(format!("r4m-inject-{}", std::process::id()));
        std::fs::create_dir(&base).unwrap();
        let (file, log) = (base.join("f"), base.join("log"));
        let spec = format!(
            r#"{{"id":"a","site":"run","phase":"before","n":2,"subject":"show","actions":[{{"action":"write","path":"{}","data_hex":"41"}},{{"action":"errno","name":"EIO"}}]}}"#,
            file.display()
        );
        let mut held = actions(&spec, Some(log.clone()), None);
        let show = environment_guard::pystr::cps("show");
        let show = Some(&show[..]);
        assert_eq!(held.at(sites::RUN, Phase::Before, show), None);
        assert_eq!(held.at(sites::RUN, Phase::After, show), None);
        assert_eq!(held.at(sites::RUN, Phase::Before, None), None);
        assert_eq!(held.at(sites::RUN, Phase::Before, show), Some(5));
        assert_eq!(held.at(sites::RUN, Phase::Before, show), None);
        assert_eq!(std::fs::read(&file).unwrap(), b"A");
        let line = std::fs::read_to_string(&log).unwrap();
        std::fs::remove_dir_all(&base).unwrap();
        assert_eq!(line.lines().count(), 1);
        assert!(line.contains(r#""values": [["absent", "file:0"#), "{line}");
        assert!(
            line.contains(r#"["-", "-"]"#) && line.contains(r#""subject": "show""#),
            "{line}"
        );
    }

    #[test]
    fn only_the_names_about_to_be_opened_are_recorded() {
        let opened = std::env::temp_dir().join(format!("r4m-opened-{}", std::process::id()));
        let spec = r#"{"id":"a","site":"emit","phase":"before","n":1,"actions":[]}"#;
        let mut held = actions(spec, None, Some(opened.clone()));
        let name = [0x61, 0xdcff];
        for site in [
            sites::READ_ENTRY_STAT,
            sites::READ_ENTRY_OPEN,
            sites::READ_ENTRY_READLINK,
        ] {
            held.at(site, Phase::Before, Some(&name));
            held.at(site, Phase::After, Some(&name));
        }
        let lines = std::fs::read_to_string(&opened).unwrap();
        std::fs::remove_file(&opened).unwrap();
        assert_eq!(
            lines,
            "{\"site\": \"read_entry:open\", \"subject\": \"a\\udcff\"}\n{\"site\": \"read_entry:readlink\", \"subject\": \"a\\udcff\"}\n"
        );
    }
}
