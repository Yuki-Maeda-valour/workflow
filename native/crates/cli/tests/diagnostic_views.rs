#![forbid(unsafe_code)]
//! R4D-5(#487): 除外の判定・7 つの操作の観測・診断の入口を、旧版(Python)と比べる入口。
//! 製品への登録は行わない。登録しない内部部品を `#[path]` で読み込む。
//!
//! - 引数なし(素の `cargo test --locked`): 比較を流していないことと流し方を 1 行出して終了 0
//!   (比較の合格とは数えない)。
//! - `--r4d5-compare`: `native/ci/check_diagnostic_views.py` を、自分のパスを渡して起動し、終了値をそのまま返す。
//!   Python は環境変数 `R4D5_PYTHON`(無ければ `python3`)。
//! - `diagnostic-git <引数…>`: 本物の入口([`diagnostic_git::entry::run`])を動かす。D4 で登録する形と同じである。
//! - `diagnostic-output <stdout|stderr>`: 書く役の子の本体を動かす。
//! - `--driver <条件の JSON> <結果の JSON>`: 比較器が起動する。1 つの条件を実行し、結果を書く。
//! - ほかの引数は失敗にする。
#[path = "../src/commands/diagnostic_git/mod.rs"]
// `harness = false` では `#[test]` の関数が外れるので、検査だけが使う import が余る。
#[allow(dead_code, unused_imports)]
mod diagnostic_git;

use dev_workflow_platform::restore_taskmd::coerce_c_locale;
use diagnostic_git::args::{Args, Stop, parse};
use diagnostic_git::budget::{Budget, Kind};
use diagnostic_git::json::{self as legacy_json, Value as Item, digest};
use diagnostic_git::matcher::Matcher;
use diagnostic_git::plan::{self, Plan, Privates};
use diagnostic_git::reader::Reader;
use diagnostic_git::request;
use diagnostic_git::runtime::{Runtime, Supervised};
use diagnostic_git::selection::{self, Scopes};
use diagnostic_git::state::{Error, State};
use diagnostic_git::{entry, output, views};
use serde_json::{Map, Value, json};
use std::cell::Cell;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::rc::Rc;

const COMPARE_FLAG: &str = "--r4d5-compare";
const DRIVER_FLAG: &str = "--driver";
const ENTRY_NAME: &str = "diagnostic-git";
const WRITER_NAME: &str = "diagnostic-output";
/// 引数が無いときに出す 1 行。比較器の結果の行の頭(`R4D-5 の比較: `)とは別の文字列にする。
const NOT_RUN: &str = "R4D-5 の比較は流していない: 流すときは cargo test --locked -p dev-workflow-cli \
     --test diagnostic_views -- --r4d5-compare(Python 3.10 系と PyYAML 6.0.3。CI はジョブ r4d5 の \
     python3 -B native/ci/build.py r4d5 --platform <機械>)";
/// 差し込んだ時計が、期限の後に返す時刻(期限は、どの条件でもこれより前にする)。
const EXPIRED: f64 = 1e9;
/// 旧版で、入口から直接呼ぶ `load` の深さ(`<module>` → `main` → `load`)。
const LOAD_DEPTH: usize = 3;

fn main() -> ExitCode {
    let args: Vec<OsString> = std::env::args_os().skip(1).collect();
    let Some(first) = args.first() else {
        println!("{NOT_RUN}");
        return ExitCode::SUCCESS;
    };
    let rest = || -> Vec<Vec<u8>> {
        args[1..]
            .iter()
            .map(|arg| arg.as_bytes().to_vec())
            .collect()
    };
    if first == ENTRY_NAME {
        let writer = [own_program(), WRITER_NAME.into()];
        return ExitCode::from(entry::run(&rest(), &writer));
    }
    if first == WRITER_NAME {
        return ExitCode::from(output::run(&rest()));
    }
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

/// 書く役の子として起動する、自分自身の場所。Linux では、ファイル名の無い実行物でも同じ中身を指す形にする。
fn own_program() -> Vec<u8> {
    if cfg!(target_os = "linux") {
        return b"/proc/self/exe".to_vec();
    }
    let own = std::env::current_exe().expect("自分のパス");
    own.into_os_string().into_vec()
}

fn compare() -> ExitCode {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .expect("リポジトリの根");
    let python = std::env::var_os("R4D5_PYTHON").unwrap_or_else(|| "python3".into());
    let status = Command::new(&python)
        .arg("-B")
        .arg(root.join("native/ci/check_diagnostic_views.py"))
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

fn list(value: &Value) -> impl Iterator<Item = &Value> {
    value.as_array().expect("並び").iter()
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

// ---------------------------------------------------------------- 結果の形

/// 失敗。`Skipped` は、前の操作の失敗で、使う値が無いとき。
enum Fail {
    Stop(Stop),
    Skipped,
}

impl<T: Into<Stop>> From<T> for Fail {
    fn from(error: T) -> Self {
        Fail::Stop(error.into())
    }
}

type Outcome = Result<Value, Fail>;

fn outcome(result: Outcome) -> Value {
    match result {
        Ok(value) => json!({"ok": value}),
        Err(Fail::Skipped) => json!({"skipped": true}),
        Err(Fail::Stop(Stop::Internal)) => json!({"internal": true}),
        Err(Fail::Stop(Stop::Error(error))) => match error {
            Error::Failure(failure) => json!({"failure": [failure.reason, failure.code]}),
            Error::Os(number) => json!({"os": number}),
            Error::Value => json!({"value": true}),
            Error::Unicode => json!({"unicode": true}),
        },
    }
}

/// 旧版の `encoded` と同じ字面。
fn encoded(value: &Item) -> Value {
    let raw = legacy_json::encoded(value).expect("JSON");
    String::from_utf8(raw).expect("ASCII").into()
}

fn hexes<'a>(names: impl IntoIterator<Item = &'a Vec<u8>>) -> Value {
    names.into_iter().map(|name| hex(name)).collect()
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

// ---------------------------------------------------------------- 1 つの観測の実行

/// 差し込んだ時計。`expire` 回目の呼出しから、期限の後の時刻を返す。
struct Clock {
    calls: Cell<u64>,
    expire: u64,
}

/// 1 つの観測。入口の 1 回の起動と同じく、予算も一時フォルダも、これだけの物を使う。
struct Driver {
    runtime: Runtime,
    args: Option<Args>,
    state: Option<State>,
    privates: Privates,
    plan: Option<Plan>,
    matcher: Option<Matcher>,
    options: Option<Item>,
    /// 最後の観測の値。
    data: Option<Item>,
    /// 失敗の値を `{:?}` で書いた字面。指定の字面や中身を持たないことを、比較器が確かめる。
    debug: Vec<String>,
}

impl Driver {
    fn new(case: &Value, view: &Value, clock: Option<Rc<Clock>>, temp: Vec<u8>) -> Self {
        let mut limits = Kind::ALL.map(Kind::default_limit);
        for (name, limit) in view["limits"].as_object().expect("上限") {
            limits[Kind::from_name(name).expect("知らない量") as usize] = number(limit);
        }
        let seconds = view["seconds"].as_f64().expect("期限の秒数");
        let budget = match clock {
            Some(clock) => {
                let now = move || {
                    clock.calls.set(clock.calls.get() + 1);
                    if clock.calls.get() > clock.expire {
                        EXPIRED
                    } else {
                        0.0
                    }
                };
                Budget::for_test(seconds, Box::new(now), limits)
            }
            None => {
                let start = std::time::Instant::now();
                let now = move || start.elapsed().as_secs_f64();
                Budget::for_test(seconds, Box::new(now), limits)
            }
        };
        let mut runtime = Runtime::new(budget).expect("Runtime");
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(OsStr::from_bytes(&temp))
            .expect("一時フォルダ");
        runtime.temp = Some(temp);
        runtime.git = Some(unhex(&case["git"]));
        runtime.grep = Some(unhex(&case["grep"]));
        let safe = entry::SAFE_GIT.iter().map(|one| one.as_bytes().to_vec());
        Self {
            runtime,
            args: None,
            state: None,
            privates: Privates::new(safe.collect()),
            plan: None,
            matcher: None,
            options: None,
            data: None,
            debug: Vec::new(),
        }
    }

    fn run(&mut self, op: &Value) -> Value {
        match text(&op["op"]) {
            "change" => change(op),
            "stop" => self.runtime.budget.request_stop(),
            "git-path" => self.runtime.git = Some(unhex(&op["path"])),
            "grep-path" => self.runtime.grep = Some(unhex(&op["path"])),
            name => {
                let result = self.call(name, op);
                if let Err(Fail::Stop(stop)) = &result {
                    self.debug.push(format!("{stop:?}"));
                }
                return outcome(result);
            }
        }
        Value::Null
    }

    fn call(&mut self, name: &str, op: &Value) -> Outcome {
        let runtime = &mut self.runtime;
        if name == "args" {
            self.args = Some(parse(&list(&op["argv"]).map(unhex).collect::<Vec<_>>())?);
            return Ok(Value::Null);
        }
        let args = self.args.as_ref().ok_or(Fail::Skipped)?;
        let id = args.context_id.to_i64();
        let id = id.and_then(|id| u64::try_from(id).ok());
        if name == "state" {
            let (manifest, snapshot) = (&args.manifest_sha256, &args.snapshot_sha256);
            let state = State::new(&args.state, &args.cwd, manifest, snapshot, id, runtime)?;
            self.state = Some(state);
            return Ok(Value::Null);
        }
        if name == "reader-verify" {
            let Runtime { budget, reader, .. } = runtime;
            reader.verify(budget)?;
            return Ok(Value::Null);
        }
        if name == "origins" {
            let state = self.state.as_mut().ok_or(Fail::Skipped)?;
            let raw = state.origin_bytes.clone();
            state.origins(runtime, &raw)?;
            return Ok(Value::Null);
        }
        let state = self.state.as_ref().ok_or(Fail::Skipped)?;
        let context = usize::try_from(id.ok_or(Fail::Skipped)?).expect("番号");
        Ok(match name {
            "load" => {
                let path = args.plan.as_ref().ok_or(Fail::Skipped)?;
                let sha = args.plan_sha256.as_ref().ok_or(Fail::Skipped)?;
                self.plan = Some(plan::load(runtime, state, path, sha, LOAD_DEPTH)?);
                Value::Null
            }
            "matcher" => {
                let plan = self.plan.clone().ok_or(Fail::Skipped)?;
                self.matcher = Some(Matcher::new(runtime, state, plan)?);
                Value::Null
            }
            "excluded" => {
                let matcher = self.matcher.as_mut().ok_or(Fail::Skipped)?;
                let names: Vec<Vec<u8>> = list(&op["names"]).map(unhex).collect();
                hexes(&selection::excluded(matcher, runtime, &names)?)
            }
            "scope" => {
                let matcher = self.matcher.as_mut().ok_or(Fail::Skipped)?;
                let options = self.options.as_ref().ok_or(Fail::Skipped)?;
                encoded(&selection::scope(matcher, runtime, options)?)
            }
            "options" => {
                let operation = args.operation.as_ref().ok_or(Fail::Skipped)?;
                self.options = Some(request::options(operation)?);
                Value::Null
            }
            "selected" => {
                let scopes = Scopes::new(self.options.as_ref().ok_or(Fail::Skipped)?)?;
                list(&op["names"])
                    .map(|name| selection::selected(&unhex(name), &scopes))
                    .collect()
            }
            "observe" => {
                let plan = self.plan.as_ref().ok_or(Fail::Skipped)?;
                let verified = views::verify(runtime, state, &mut self.privates, plan, context)?;
                self.options = Some(verified.options().clone());
                let matcher = Matcher::new(runtime, state, plan.clone())?;
                let matcher = self.matcher.insert(matcher);
                let private = self.privates.get(runtime, state, context)?;
                let (data, warnings) = views::observe(runtime, private, matcher, &verified)?;
                let shown = json!({"data": encoded(&data), "warnings": warnings});
                self.data = Some(data);
                shown
            }
            "response" => {
                let data = self.data.as_ref().ok_or(Fail::Skipped)?;
                let raw = legacy_json::response_bytes(data, &mut runtime.budget);
                let raw = raw.map_err(|error| match error {
                    legacy_json::ResponseError::Budget(failure) => Stop::from(failure),
                    legacy_json::ResponseError::Value => Error::Value.into(),
                })?;
                digest(&raw).into()
            }
            other => panic!("知らない操作: {other}"),
        })
    }

    /// 予算の量・子の終了値・`Reader` の記録。
    fn finish(mut self, ops: Vec<Value>) -> Value {
        let children = &mut self.runtime.children;
        let pids: Vec<i32> = children
            .iter()
            .map(|child| match child {
                Supervised::Process(child) => child.id(),
                Supervised::Scripted(_) => unreachable!("本物の子だけを起動する"),
            })
            .collect();
        let codes: Vec<Option<i32>> = children.iter_mut().map(Supervised::poll).collect();
        json!({
            "ops": ops,
            "used": used(&self.runtime.budget),
            "children": codes,
            "pids": pids,
            "reader": reader_records(&self.runtime.reader),
            "debug": self.debug,
        })
    }
}

/// 1 つの観測を、新しい予算と一時フォルダで流す。
fn view(case: &Value, view: &Value, turn: usize) -> Value {
    let mut temp = unhex(&case["temp"]);
    temp.extend_from_slice(format!("/{turn}").as_bytes());
    let Some(most) = view["sweep"].as_u64() else {
        let mut driver = Driver::new(case, view, None, temp);
        let ops = list(&view["ops"]).map(|op| driver.run(op)).collect();
        return driver.finish(ops);
    };
    // N 回目の時計の呼出しで期限が切れるようにして、N = 1 から、期限に当たらなくなるまで繰り返す。
    std::fs::create_dir(OsStr::from_bytes(&temp)).expect("一時フォルダ");
    let mut rows = Vec::new();
    for n in 1..=most {
        // 予算を作るときの 1 回は、期限を決めるための呼出しである。
        let clock = Rc::new(Clock {
            calls: Cell::new(0),
            expire: n,
        });
        let own = [temp.as_slice(), format!("/{n}").as_bytes()].concat();
        let mut driver = Driver::new(case, view, Some(Rc::clone(&clock)), own);
        let mut result = Value::Null;
        for op in list(&view["ops"]) {
            result = driver.run(op);
            if result.is_object() && result.get("ok").is_none() {
                break;
            }
        }
        let calls = clock.calls.get() - 1;
        let records = Value::from(reader_records(&driver.runtime.reader)).to_string();
        rows.push(json!({
            "n": n, "result": result, "used": used(&driver.runtime.budget), "clocks": calls,
            "reader": digest(records.as_bytes()), "children": driver.runtime.children.len(),
        }));
        if calls < n {
            return json!({"rows": rows});
        }
    }
    panic!("期限の回数が上限を超えた: {most}");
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
    let results: Vec<Value> = list(&case["views"])
        .enumerate()
        .map(|(turn, one)| view(&case, one, turn))
        .collect();
    std::fs::write(report, json!({"views": results}).to_string()).expect("結果を書く");
}
