#![forbid(unsafe_code)]
//! R4D-3b(#544): 保護記録の結び付けと専用の管理領域を、旧版(Python)と比べる入口。
//! 製品への登録は行わない。登録しない内部部品を `#[path]` で読み込む。
//!
//! - 引数なし(素の `cargo test --locked`): 比較を流していないことと流し方を 1 行出して終了 0
//!   (比較の合格とは数えない)。
//! - `--r4d3b-compare`: `native/ci/check_diagnostic_private.py` を、自分のパスを渡して起動し、終了値をそのまま返す。
//!   Python は環境変数 `R4D3B_PYTHON`(無ければ `python3`)。
//! - `--driver <条件の JSON> <結果の JSON>`: 比較器が起動する。1 つの条件を実行し、結果を書く。
//! - ほかの引数は失敗にする。
#[path = "../src/commands/diagnostic_git/mod.rs"]
// `harness = false` では `#[test]` の関数が外れるので、検査だけが使う import が余る。
#[allow(dead_code, unused_imports)]
mod diagnostic_git;

use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_platform::diagnostic_process as os;
use dev_workflow_platform::restore_taskmd::coerce_c_locale;
use diagnostic_git::budget::{Budget, Kind};
use diagnostic_git::json::{self as legacy_json, digest};
use diagnostic_git::private::Private;
use diagnostic_git::reader::Reader;
use diagnostic_git::runtime::{Runtime, Supervised};
use diagnostic_git::state::{Backend, Context, Error, HashFormat, State};
use serde_json::{Map, Value, json};
use std::cell::Cell;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::rc::Rc;

const COMPARE_FLAG: &str = "--r4d3b-compare";
const DRIVER_FLAG: &str = "--driver";
/// 引数が無いときに出す 1 行。比較器の結果の行の頭(`R4D-3b の比較: `)とは別の文字列にする。
const NOT_RUN: &str = "R4D-3b の比較は流していない: 流すときは cargo test --locked -p dev-workflow-cli \
     --test diagnostic_private -- --r4d3b-compare(Python 3.10 系。CI はジョブ r4d3b の \
     python3 -B native/ci/build.py r4d3b --platform <機械>)";
/// 差し込んだ時計が、期限の後に返す時刻(期限は、どの条件でもこれより前にする)。
const EXPIRED: f64 = 1e9;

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
        drive(Path::new(&args[1]), Path::new(&args[2]));
        return ExitCode::SUCCESS;
    }
    eprintln!("知らない引数です: {args:?}");
    ExitCode::from(2)
}

fn compare() -> ExitCode {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .expect("リポジトリの根");
    let python = std::env::var_os("R4D3B_PYTHON").unwrap_or_else(|| "python3".into());
    let status = Command::new(&python)
        .arg("-B")
        .arg(root.join("native/ci/check_diagnostic_private.py"))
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

fn list<T>(value: &Value, read: impl Fn(&Value) -> T) -> Vec<T> {
    value.as_array().expect("並び").iter().map(read).collect()
}

fn text(value: &Value) -> &str {
    value.as_str().expect("字面")
}

fn number(value: &Value) -> u64 {
    value.as_u64().expect("0 以上の整数")
}

fn path(value: &Value) -> PathBuf {
    PathBuf::from(OsString::from_vec(unhex(value)))
}

/// 直接書いた context(記録を通らないので、使用中とする)。
fn direct_context(value: &Value) -> Context {
    Context {
        id: number(&value["id"]) as usize,
        parent: -1,
        depth: 0,
        active: true,
        wt: unhex(&value["wt"]),
        gd: unhex(&value["gd"]),
        common: unhex(&value["common"]),
        format: match text(&value["format"]) {
            "sha1" => HashFormat::Sha1,
            "sha256" => HashFormat::Sha256,
            other => panic!("知らない形式: {other}"),
        },
        backend: match text(&value["backend"]) {
            "files" => Backend::Files,
            "reftable" => Backend::Reftable,
            other => panic!("知らない保存形式: {other}"),
        },
        held: None,
    }
}

// ---------------------------------------------------------------- 結果の形

fn outcome(result: Result<Value, Error>) -> Value {
    match result {
        Ok(value) => json!({"ok": value}),
        Err(Error::Failure(failure)) => json!({"failure": [failure.reason, failure.code]}),
        Err(Error::Os(number)) => json!({"os": number}),
        Err(Error::Value) => json!({"value": true}),
        Err(Error::Unicode) => json!({"unicode": true}),
    }
}

/// 旧版の `encoded` と同じ字面。
fn encoded(value: &legacy_json::Value) -> Value {
    let raw = legacy_json::encoded(value).expect("JSON");
    String::from_utf8(raw).expect("ASCII").into()
}

fn output(raw: &[u8]) -> Value {
    let head = hex(&raw[..raw.len().min(4096)]);
    json!({"len": raw.len(), "sha": digest(raw), "head": head})
}

fn contexts(state: &State) -> Value {
    let rows = state.contexts().iter().map(|context| {
        json!({
            "id": context.id, "parent": context.parent, "depth": context.depth, "active": context.active,
            "wt": hex(&context.wt), "gd": hex(&context.gd), "common": hex(&context.common),
            "format": context.format.name(), "backend": context.backend.name(), "held": context.held,
        })
    });
    Value::Array(rows.collect())
}

/// `Reader` の 5 つの記録。入れた順は比べないので、並べ替えた字面にする。
fn reader_records(reader: &Reader) -> Map<String, Value> {
    let sorted = |mut rows: Vec<String>| {
        rows.sort();
        Value::from(rows)
    };
    let files = reader.files().iter().map(|(path, (print, sha))| {
        format!(
            "{} {} {} {} {} {} {} {sha}",
            hex(path),
            print.dev,
            print.ino,
            print.mode,
            print.size,
            print.mtime_ns,
            print.ctime_ns
        )
    });
    let dirs = reader
        .dirs()
        .iter()
        .map(|(path, (dev, ino, format))| format!("{} {dev} {ino} {format}", hex(path)));
    let sets = reader.sets().iter().map(|(path, names)| {
        let names: Vec<String> = names.iter().map(|name| hex(name)).collect();
        format!("{} {}", hex(path), names.join(","))
    });
    let owners = reader
        .owners()
        .iter()
        .map(|(path, (uid, code))| format!("{} {uid} {code}", hex(path)));
    Map::from_iter([
        ("files".to_owned(), sorted(files.collect())),
        ("dirs".to_owned(), sorted(dirs.collect())),
        (
            "missing".to_owned(),
            sorted(reader.missing().map(hex).collect()),
        ),
        ("sets".to_owned(), sorted(sets.collect())),
        ("owners".to_owned(), sorted(owners.collect())),
    ])
}

/// 0 でない量。
fn used(budget: &Budget) -> Map<String, Value> {
    Kind::ALL
        .into_iter()
        .filter(|kind| budget.used(*kind) > 0)
        .map(|kind| (kind.name().to_owned(), budget.used(kind).into()))
        .collect()
}

// ---------------------------------------------------------------- 1 つの条件の実行

/// 差し込んだ時計。`expire` 回目の呼出しから、期限の後の時刻を返す。
#[derive(Default)]
struct Clock {
    calls: Cell<u64>,
    expire: Cell<Option<u64>>,
}

impl Clock {
    fn restart(&self, expire: Option<u64>) {
        self.calls.set(0);
        self.expire.set(expire);
    }
}

struct Driver<'a> {
    case: &'a Value,
    clock: Option<Rc<Clock>>,
    runtime: Runtime,
    state: Option<State>,
    private: Option<Private>,
    old_limit: Option<Option<u64>>,
}

impl<'a> Driver<'a> {
    fn new(case: &'a Value, clock: Option<Rc<Clock>>, temp: Vec<u8>) -> Self {
        let mut limits = Kind::ALL.map(Kind::default_limit);
        for (name, limit) in case["limits"].as_object().expect("上限") {
            limits[Kind::from_name(name).expect("知らない量") as usize] = number(limit);
        }
        let budget = match &clock {
            Some(clock) => {
                let clock = Rc::clone(clock);
                let now = move || {
                    clock.calls.set(clock.calls.get() + 1);
                    let expired = clock.expire.get().is_some_and(|at| clock.calls.get() >= at);
                    if expired { EXPIRED } else { 0.0 }
                };
                Budget::for_test(300.0, Box::new(now), limits)
            }
            None => {
                let start = std::time::Instant::now();
                let now = move || start.elapsed().as_secs_f64();
                Budget::for_test(300.0, Box::new(now), limits)
            }
        };
        let mut runtime = Runtime::new(budget).expect("Runtime");
        runtime.temp = Some(temp);
        runtime.git = Some(unhex(&case["git"]));
        // 予算を作るときの呼出しは数えない。
        if let Some(clock) = &clock {
            clock.restart(None);
        }
        Self {
            case,
            clock,
            runtime,
            state: None,
            private: None,
            old_limit: None,
        }
    }

    fn private(&mut self) -> (&mut Runtime, &mut Private) {
        (
            &mut self.runtime,
            self.private.as_mut().expect("専用の管理領域"),
        )
    }

    fn run(&mut self, op: &Value) -> Value {
        match text(&op["op"]) {
            "state" => outcome(self.bind(op)),
            "origins" => outcome(self.origins()),
            "private" => outcome(self.build(op)),
            "refs" => {
                let (runtime, private) = self.private();
                outcome(private.refs(runtime).map(|value| encoded(&value.to_json())))
            }
            "head" => {
                let (runtime, private) = self.private();
                outcome(private.head(runtime).map(|value| encoded(&value.to_json())))
            }
            "oid" => {
                let points = list(&op["value"], |point| number(point) as u32);
                let value = CodepointString::try_from_codepoints(points).expect("文字の番号");
                let unborn = op["unborn"].as_bool().expect("真偽");
                let (runtime, private) = self.private();
                outcome(private.oid(runtime, &value, unborn).map(Value::from))
            }
            name @ ("git" | "profile_backend") => {
                let args = list(&op["args"], unhex);
                let args: Vec<&[u8]> = args.iter().map(Vec::as_slice).collect();
                let limit = op["limit"].as_u64();
                let (runtime, private) = self.private();
                let result = if name == "git" {
                    private.git(runtime, &args, limit)
                } else {
                    private.profile_backend(runtime, &args)
                };
                outcome(result.map(|raw| output(&raw)))
            }
            "write" => {
                let raw = vec![b'x'; number(&op["size"]) as usize];
                let target = unhex(&op["path"]);
                let (runtime, private) = self.private();
                outcome(private.write(runtime, &target, &raw).map(|()| Value::Null))
            }
            "verify" => {
                let Runtime { budget, reader, .. } = &mut self.runtime;
                let result = reader.verify(budget);
                outcome(result.map(|()| Value::Null).map_err(Error::from))
            }
            "change" => {
                change(op);
                Value::Null
            }
            "stop" => {
                self.runtime.budget.request_stop();
                Value::Null
            }
            "git-path" => {
                self.runtime.git = Some(unhex(&op["path"]));
                Value::Null
            }
            "file-size" => {
                self.file_size(op["limit"].as_u64());
                Value::Null
            }
            "sweep" => self.sweep(op),
            other => panic!("知らない操作: {other}"),
        }
    }

    fn bind(&mut self, op: &Value) -> Result<Value, Error> {
        let id = op["context"].as_i64().expect("番号");
        let state = State::new(
            &unhex(&op["state"]),
            &unhex(&op["cwd"]),
            text(&op["manifest"]),
            text(&op["snapshot"]),
            u64::try_from(id).ok(),
            &mut self.runtime,
        )?;
        let value = json!({
            "path": hex(&state.path),
            "cwd": hex(&state.cwd),
            "binding": [state.manifest_sha256, state.snapshot_sha256],
            "contexts": contexts(&state),
            "management": encoded(&state.management.to_json()),
            "origin_sha": digest(&state.origin_bytes),
            "ancestors": (0..state.contexts().len()).map(|n| state.ancestors(n)).collect::<Vec<_>>(),
        });
        self.state = Some(state);
        Ok(value)
    }

    fn origins(&mut self) -> Result<Value, Error> {
        let state = self.state.as_mut().expect("保護記録");
        let raw = state.origin_bytes.clone();
        state.origins(&mut self.runtime, &raw)?;
        Ok(Value::Null)
    }

    fn build(&mut self, op: &Value) -> Result<Value, Error> {
        let context = match op["context"].as_u64() {
            Some(id) => self.state.as_ref().expect("保護記録").contexts()[id as usize].clone(),
            None => direct_context(&op["direct"]),
        };
        let safe = list(&self.case["safe"], unhex);
        let private = Private::new(&mut self.runtime, &context, &safe)?;
        let mut env: Vec<[String; 2]> = private
            .env
            .iter()
            .map(|(name, value)| [hex(name), hex(value)])
            .collect();
        env.sort();
        let paths = [
            &private.path,
            &private.gd,
            &private.common,
            &private.work,
            &private.home,
        ]
        .map(|path| hex(path));
        let value = json!({
            "paths": paths,
            "env": env,
            "safe": private.safe.iter().map(|arg| hex(arg)).collect::<Vec<_>>(),
            "width": private.width,
            "context": private.context.id,
            "odb": private.odb.iter().map(|place| hex(place)).collect::<Vec<_>>(),
        });
        self.private = Some(private);
        Ok(value)
    }

    fn file_size(&mut self, limit: Option<u64>) {
        match (limit, self.old_limit.take()) {
            (Some(limit), None) => {
                self.old_limit = Some(os::set_file_size_limit(Some(limit)).expect("上限を下げる"));
            }
            (None, Some(old)) => {
                os::set_file_size_limit(old).expect("上限を戻す");
            }
            _ => panic!("ファイルの大きさの上限の並びが違う"),
        }
    }

    /// N 回目の時計の呼出しで期限が切れるようにして、N = 1 から、期限に当たらなくなるまで繰り返す。
    fn sweep(&mut self, op: &Value) -> Value {
        let clock = Rc::clone(self.clock.as_ref().expect("差し込んだ時計"));
        let ops = op["ops"].as_array().expect("操作の並び");
        let most = number(&op["most"]);
        let fresh = op["fresh"].as_bool().expect("真偽");
        let mut rows = Vec::new();
        for n in 1..=most {
            let mut own = None;
            let driver = if fresh {
                // 前の回の期限切れの時計で、新しい予算の期限を決めない。
                clock.restart(None);
                let mut temp = unhex(&self.case["temp"]);
                temp.extend_from_slice(format!("/{n}").as_bytes());
                std::fs::DirBuilder::new()
                    .mode(0o700)
                    .create(OsStr::from_bytes(&temp))
                    .expect("一時フォルダ");
                own.insert(Driver::new(self.case, Some(Rc::clone(&clock)), temp))
            } else {
                &mut *self
            };
            clock.restart(Some(n));
            let mut result = Value::Null;
            for op in ops {
                result = driver.run(op);
                if result.get("ok").is_none() {
                    break;
                }
            }
            // 成功の中身は長いので、確認用の値にする。
            if let Some(ok) = result.get("ok") {
                result = json!({"ok": digest(ok.to_string().as_bytes())});
            }
            let calls = clock.calls.get();
            let records = Value::from(reader_records(&driver.runtime.reader)).to_string();
            rows.push(json!({
                "n": n, "result": result, "used": used(&driver.runtime.budget), "clocks": calls,
                "reader": digest(records.as_bytes()),
            }));
            if calls < n {
                clock.restart(None);
                return Value::Array(rows);
            }
        }
        panic!("期限の回数が上限を超えた: {most}");
    }
}

/// 比較器が渡した場所の物を変える。
fn change(op: &Value) {
    let target = path(&op["path"]);
    let result = match text(&op["do"]) {
        "write" => std::fs::write(&target, unhex(&op["data"])),
        "rename" => std::fs::rename(&target, path(&op["to"])),
        "remove" => std::fs::remove_file(&target),
        "mkdir" => std::fs::create_dir(&target),
        "symlink" => symlink(path(&op["to"]), &target),
        "chmod" => {
            let mode = number(&op["mode"]) as u32;
            std::fs::set_permissions(&target, std::fs::Permissions::from_mode(mode))
        }
        other => panic!("知らない変え方: {other}"),
    };
    result.unwrap_or_else(|error| panic!("変えられない({target:?}): {error}"));
}

fn drive(case: &Path, report: &Path) {
    let case: Value =
        serde_json::from_slice(&std::fs::read(case).expect("条件を読む")).expect("条件の JSON");
    let clock = case["clock"]
        .as_bool()
        .expect("真偽")
        .then(|| Rc::new(Clock::default()));
    let mut driver = Driver::new(&case, clock, unhex(&case["temp"]));
    let mut results = Vec::new();
    for op in case["ops"].as_array().expect("操作の並び") {
        results.push(driver.run(op));
    }
    if driver.old_limit.is_some() {
        driver.file_size(None);
    }
    let children = &mut driver.runtime.children;
    let pids: Vec<i32> = children
        .iter()
        .map(|child| match child {
            Supervised::Process(child) => child.id(),
            Supervised::Scripted(_) => unreachable!("本物の子だけを起動する"),
        })
        .collect();
    let codes: Vec<Option<i32>> = children.iter_mut().map(Supervised::poll).collect();
    let value = json!({
        "ops": results,
        "contexts": driver.state.as_ref().map(contexts),
        "used": used(&driver.runtime.budget),
        "clocks": driver.clock.as_ref().map(|clock| clock.calls.get()),
        "children": codes,
        "pids": pids,
        "reader": reader_records(&driver.runtime.reader),
    });
    std::fs::write(report, value.to_string()).expect("結果を書く");
}
