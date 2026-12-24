#![forbid(unsafe_code)]
//! R4D-2b(#541): 診断の子の監督・一時フォルダと道具の確かめ・後始末・応答の送出を、旧版(Python)と比べる入口。
//! 製品への登録は行わない。登録しない内部部品を `#[path]` で読み込む。
//!
//! - 引数なし(素の `cargo test --locked`): 比較を流していないことと流し方を 1 行出して終了 0
//!   (比較の合格とは数えない)。
//! - `--r4d2b-compare`: `native/ci/check_diagnostic_supervise.py` を、自分のパスを渡して起動し、終了値をそのまま返す。
//!   Python は環境変数 `R4D2B_PYTHON`(無ければ `python3`)。
//! - `--driver <条件の JSON> <結果の JSON>`: 比較器が起動する。1 つの条件を実行し、結果を書く。
//!   標準出力と標準エラーには、部品が書いた物のほかに何も書かない。
//! - `--writer <引数…>`: 書く役の子の本体として動く。
//! - ほかの引数は失敗にする。
#[path = "../src/commands/diagnostic_git/mod.rs"]
// `harness = false` では `#[test]` の関数が外れるので、検査だけが使う import が余る。
#[allow(dead_code, unused_imports)]
mod diagnostic_git;

use dev_workflow_platform::diagnostic_process::{self as os, StopSignal};
use dev_workflow_platform::restore_taskmd::coerce_c_locale;
use diagnostic_git::budget::{Budget, Kind};
use diagnostic_git::json::digest;
use diagnostic_git::reader::ReaderError;
use diagnostic_git::runtime::{CommitFault, Request, Runtime, Scripted, Supervised};
use serde_json::{Map, Value, json};
use std::cell::{Cell, RefCell};
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::rc::Rc;
use std::time::{Duration, Instant};

const COMPARE_FLAG: &str = "--r4d2b-compare";
const DRIVER_FLAG: &str = "--driver";
const WRITER_FLAG: &str = "--writer";
/// 引数が無いときに出す 1 行。比較器の結果の行の頭(`R4D-2b の比較: `)とは別の文字列にする。
const NOT_RUN: &str = "R4D-2b の比較は流していない: 流すときは cargo test --locked -p dev-workflow-cli \
     --test diagnostic_supervise -- --r4d2b-compare(Python 3.10 系。CI はジョブ r4d2b の \
     python3 -B native/ci/build.py r4d2b --platform <機械>)";
/// 結果に中身をそのまま入れる長さの上限。
const INLINE: usize = 65536;

fn main() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    let Some(first) = args.first() else {
        println!("{NOT_RUN}");
        return ExitCode::SUCCESS;
    };
    if first == COMPARE_FLAG && args.len() == 1 {
        return compare();
    }
    if first == DRIVER_FLAG && args.len() == 3 {
        // Python の起動時と同じ時点(ほかのスレッドが無い時)に、地域設定の環境変数をそろえる。
        coerce_c_locale();
        return ExitCode::from(drive(Path::new(&args[1]), Path::new(&args[2])));
    }
    if first == WRITER_FLAG {
        let rest: Vec<Vec<u8>> = args[1..]
            .iter()
            .map(|arg| arg.as_bytes().to_vec())
            .collect();
        return ExitCode::from(diagnostic_git::output::run(&rest));
    }
    eprintln!("知らない引数です: {args:?}");
    ExitCode::from(2)
}

fn compare() -> ExitCode {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .expect("リポジトリの根");
    let python = std::env::var_os("R4D2B_PYTHON").unwrap_or_else(|| "python3".into());
    let status = Command::new(&python)
        .arg("-B")
        .arg(root.join("native/ci/check_diagnostic_supervise.py"))
        .arg("--native")
        .arg(std::env::current_exe().expect("自分のパス"))
        .current_dir(root)
        .status()
        .unwrap_or_else(|error| panic!("比較器を起動できない({python:?}): {error}"));
    // 信号で終わった比較器は、失敗にする。
    ExitCode::from(status.code().map_or(1, |code| code as u8))
}

// ---------------------------------------------------------------- 条件の読み取り

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn unhex(value: &Value) -> Vec<u8> {
    let text = value.as_str().expect("16 進の字面");
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).expect("16 進"))
        .collect()
}

fn optional<T>(value: &Value, read: impl FnOnce(&Value) -> T) -> Option<T> {
    (!value.is_null()).then(|| read(value))
}

fn list<T>(value: &Value, read: impl Fn(&Value) -> T) -> Vec<T> {
    value.as_array().expect("並び").iter().map(read).collect()
}

fn float(value: &Value) -> f64 {
    value.as_f64().expect("数")
}

fn size(value: &Value) -> usize {
    value.as_u64().expect("0 以上の整数") as usize
}

/// 決めた並びの中身(比較器と同じ。251 は 65536 と互いに素なので、塊の入れ替わりも分かる)。
fn pattern(length: usize) -> Vec<u8> {
    let block: Vec<u8> = (0..251u8).collect();
    let mut out = block.repeat(length / 251 + 1);
    out.truncate(length);
    out
}

fn kind(value: &Value) -> Kind {
    Kind::from_name(value.as_str().expect("量の名前")).expect("知らない量")
}

fn path(bytes: Vec<u8>) -> PathBuf {
    PathBuf::from(OsString::from_vec(bytes))
}

// ---------------------------------------------------------------- 差し込んだ時計と子

/// 差し込んだ時計と、その記録。
struct Fake {
    now: Cell<f64>,
    step: f64,
    /// この時刻で進むのを止め、記録もやめる(本物の子を止める間の列は、毎回変わるため)。
    until: Option<f64>,
    clocks: RefCell<Vec<f64>>,
    sleeps: RefCell<Vec<f64>>,
    signals: RefCell<Vec<(&'static str, f64)>>,
}

impl Fake {
    fn running(&self) -> bool {
        self.until.is_none_or(|until| self.now.get() < until)
    }
}

fn signal_name(signal: StopSignal) -> &'static str {
    match signal {
        StopSignal::Term => "TERM",
        StopSignal::Kill => "KILL",
    }
}

/// 終わり方を決めた子。
struct FakeChild {
    fake: Rc<Fake>,
    status: Option<i32>,
    ends_at: Option<f64>,
    ends_on: Option<String>,
    code: i32,
}

impl Scripted for FakeChild {
    fn poll(&mut self) -> Option<i32> {
        if self.status.is_none() && self.ends_at.is_some_and(|at| self.fake.now.get() >= at) {
            self.status = Some(self.code);
        }
        self.status
    }

    fn signal(&mut self, signal: StopSignal) {
        if self.ends_on.as_deref() == Some(signal_name(signal)) {
            self.status = Some(self.code);
        }
    }
}

// ---------------------------------------------------------------- 1 つの条件の実行

fn error_value(error: &ReaderError) -> Value {
    match error {
        ReaderError::Failure(failure) => json!({"failure": [failure.reason, failure.code]}),
        ReaderError::Os(number) => json!({"os": number}),
        ReaderError::Nul => json!({"nul": true}),
    }
}

fn outcome(result: Result<Value, ReaderError>) -> Value {
    match result {
        Ok(value) => json!({"ok": value}),
        Err(error) => error_value(&error),
    }
}

fn budget(case: &Value, fake: Option<&Rc<Fake>>) -> Budget {
    let mut limits = Kind::ALL.map(Kind::default_limit);
    for (name, limit) in case["limits"].as_object().expect("上限") {
        let kind = Kind::from_name(name).expect("知らない量");
        limits[kind as usize] = limit.as_u64().expect("上限");
    }
    let seconds = float(&case["seconds"]);
    match fake {
        Some(fake) => {
            let fake = Rc::clone(fake);
            let clock = move || {
                let now = fake.now.get();
                if fake.running() {
                    fake.clocks.borrow_mut().push(now);
                    fake.now.set(now + fake.step);
                }
                now
            };
            Budget::for_test(seconds, Box::new(clock), limits)
        }
        None => {
            let start = Instant::now();
            let clock = move || start.elapsed().as_secs_f64();
            Budget::for_test(seconds, Box::new(clock), limits)
        }
    }
}

fn process(runtime: &mut Runtime, op: &Value) -> Result<Value, ReaderError> {
    let argv = list(&op["argv"], unhex);
    let input = pattern(size(&op["input"]));
    let env = optional(&op["env"], |env| {
        list(env, |pair| (unhex(&pair[0]), unhex(&pair[1])))
    });
    let cwd = optional(&op["cwd"], unhex);
    let mut request = Request::new(&argv);
    request.input = &input;
    request.env = env.as_deref();
    request.cwd = cwd.as_deref();
    if let Some(timeout) = optional(&op["timeout"], float) {
        request.timeout = timeout;
    }
    if let Some(kind) = optional(&op["kind"], kind) {
        request.output_kind = kind;
    }
    request.output_limit = optional(&op["limit"], |limit| size(limit) as u64);
    let (code, out) = runtime.process(&request)?;
    let mut value = json!({"rc": code, "len": out.len(), "sha": digest(&out)});
    if out.len() <= INLINE {
        value["hex"] = hex(&out).into();
    }
    Ok(value)
}

fn check_runtime(runtime: &mut Runtime) -> Result<Value, ReaderError> {
    runtime.check_runtime()?;
    let temp = path(runtime.temp.clone().expect("一時フォルダ"));
    let mode = std::fs::symlink_metadata(&temp)
        .expect("一時フォルダ")
        .permissions()
        .mode();
    let names = std::fs::read_dir(&temp).expect("一時フォルダ").count();
    Ok(json!({
        "mode": mode & 0o7777,
        "names": names,
        "git": runtime.git.as_deref().map(hex),
        "grep": runtime.grep.as_deref().map(hex),
    }))
}

fn emit(runtime: &mut Runtime, op: &Value) -> u8 {
    let raw = pattern(size(&op["size"]));
    let writer = optional(&op["writer"], |writer| {
        // 旧版が起動する並び(`sys.executable -I -B <書く役> <送出先>`)と同じにする。
        vec![
            unhex(&writer["exe"]),
            b"-I".to_vec(),
            b"-B".to_vec(),
            unhex(&writer["role"]),
        ]
    })
    .unwrap_or_else(|| {
        let own = std::env::current_exe().expect("自分のパス");
        vec![own.into_os_string().into_vec(), WRITER_FLAG.into()]
    });
    runtime.hooks.commit = match op["phase"].as_str() {
        None => None,
        Some("before") => Some(CommitFault::StopBeforeBlock),
        Some("block-error") => Some(CommitFault::BlockError),
        Some("after") => Some(CommitFault::StopAfterRestore),
        Some("restore-error") => Some(CommitFault::RestoreError),
        Some(other) => panic!("知らない時点: {other}"),
    };
    let old = optional(&op["fsize"], |limit| {
        os::set_file_size_limit(Some(size(limit) as u64)).expect("上限を下げる")
    });
    let code = runtime.emit(&raw, size(&op["code"]) as u8, &writer);
    if let Some(old) = old {
        os::set_file_size_limit(old).expect("上限を戻す");
    }
    code
}

/// 条件を実行し、結果を書いて、終了値を返す。
fn drive(case: &Path, report: &Path) -> u8 {
    let case: Value =
        serde_json::from_slice(&std::fs::read(case).expect("条件を読む")).expect("条件の JSON");
    let fake = optional(&case["clock"], |clock| {
        Rc::new(Fake {
            now: Cell::new(float(&clock["start"])),
            step: float(&clock["step"]),
            until: clock.get("until").map(float),
            clocks: RefCell::default(),
            sleeps: RefCell::default(),
            signals: RefCell::default(),
        })
    });
    let mut runtime = Runtime::new(budget(&case, fake.as_ref())).expect("Runtime");
    if let Some(fake) = &fake {
        let clock = Rc::clone(fake);
        runtime.hooks.sleep = Some(Box::new(move |seconds| {
            if clock.running() {
                clock.sleeps.borrow_mut().push(seconds);
            } else {
                // 本物の子を止める間は、本当に休む(終わりを待てるように)。
                std::thread::sleep(Duration::from_secs_f64(seconds));
            }
            clock.now.set(clock.now.get() + seconds);
        }));
        let clock = Rc::clone(fake);
        runtime.hooks.signalled = Some(Box::new(move |signal| {
            if clock.running() {
                clock
                    .signals
                    .borrow_mut()
                    .push((signal_name(signal), clock.now.get()));
            }
        }));
    }
    runtime.protected_roots = list(&case["protected"], unhex);
    runtime.temp = optional(&case["temp"], unhex);
    let mut exit = 0;
    let mut results = Vec::new();
    for op in case["ops"].as_array().expect("操作の並び") {
        let result = match op["op"].as_str().expect("操作の名前") {
            "process" => outcome(process(&mut runtime, op)),
            "check_runtime" => outcome(check_runtime(&mut runtime)),
            "reap" => outcome(runtime.reap(size(&op["child"])).map(|()| Value::Null)),
            "cleanup" => {
                runtime.hooks.rmdir_error = optional(&op["rmdir_error"], |v| size(v) as i32);
                let result = runtime.cleanup().map(|()| Value::Null);
                runtime.hooks.rmdir_error = None;
                outcome(result)
            }
            "emit" => {
                exit = emit(&mut runtime, op);
                json!({"ok": exit})
            }
            "fake" => {
                let child = FakeChild {
                    fake: Rc::clone(fake.as_ref().expect("差し込んだ時計")),
                    status: None,
                    ends_at: optional(&op["ends_at"], float),
                    ends_on: op["ends_on"].as_str().map(str::to_owned),
                    code: op["code"].as_i64().expect("終了値") as i32,
                };
                runtime.children.push(Supervised::Scripted(Box::new(child)));
                Value::Null
            }
            "set_clock" => {
                let fake = fake.as_ref().expect("差し込んだ時計");
                fake.now.set(float(&op["time"]));
                Value::Null
            }
            "stop" => {
                runtime.budget.request_stop();
                Value::Null
            }
            "vanish" => {
                let folder = path(unhex(&op["path"]));
                std::env::set_current_dir(&folder).expect("移る");
                std::fs::remove_dir(&folder).expect("消す");
                Value::Null
            }
            other => panic!("知らない操作: {other}"),
        };
        results.push(result);
    }
    let used: Map<String, Value> = Kind::ALL
        .into_iter()
        .filter(|kind| runtime.budget.used(*kind) > 0)
        .map(|kind| (kind.name().to_owned(), runtime.budget.used(kind).into()))
        .collect();
    let pids: Vec<i32> = runtime
        .children
        .iter()
        .filter_map(|child| match child {
            Supervised::Process(child) => Some(child.id()),
            Supervised::Scripted(_) => None,
        })
        .collect();
    let children: Vec<Option<i32>> = runtime.children.iter_mut().map(Supervised::poll).collect();
    let masks = &runtime.hooks.masks;
    let temp_exists = runtime
        .temp
        .as_deref()
        .is_some_and(|temp| Path::new(OsStr::from_bytes(temp)).is_dir());
    let value = json!({
        "ops": results,
        "children": children,
        "pids": pids,
        "unreaped": runtime.unreaped,
        "output_started": runtime.output_started,
        "used": used,
        "temp": runtime.temp.as_deref().map(hex),
        "temp_exists": temp_exists,
        "sleeps": fake.as_ref().map(|fake| fake.sleeps.borrow().clone()),
        "clocks": fake.as_ref().map(|fake| fake.clocks.borrow().clone()),
        "signals": fake.as_ref().map(|fake| fake.signals.borrow().clone()),
        "mask_commit": masks.last(),
        "mask_before": masks.split_last().map(|(_, rest)| rest.iter().flatten().any(|on| *on)),
        "mask_after": os::stop_signals_blocked(),
        "dirs": runtime.reader.dirs().iter().map(|(path, _)| hex(path)).collect::<Vec<_>>(),
    });
    std::fs::write(report, value.to_string()).expect("結果を書く");
    exit
}
