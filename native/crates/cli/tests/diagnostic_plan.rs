#![forbid(unsafe_code)]
//! R4D-4(#486): 引数と依頼の検査・機密指定の読み取り・式の検査・除外の計画を、旧版(Python)と比べる入口。
//! 製品への登録は行わない。登録しない内部部品を `#[path]` で読み込む。
//!
//! - 引数なし(素の `cargo test --locked`): 比較を流していないことと流し方を 1 行出して終了 0
//!   (比較の合格とは数えない)。
//! - `--r4d4-compare`: `native/ci/check_diagnostic_plan.py` を、自分のパスを渡して起動し、終了値をそのまま返す。
//!   Python は環境変数 `R4D4_PYTHON`(無ければ `python3`)。
//! - `--driver <条件の JSON> <結果の JSON>`: 比較器が起動する。1 つの条件を実行し、結果を書く。
//! - ほかの引数は失敗にする。
#[path = "../src/commands/diagnostic_git/mod.rs"]
// `harness = false` では `#[test]` の関数が外れるので、検査だけが使う import が余る。
#[allow(dead_code, unused_imports)]
mod diagnostic_git;

use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_core::s3d_profile::validate_glob;
use dev_workflow_platform::diagnostic_process as os;
use dev_workflow_platform::restore_taskmd::coerce_c_locale;
use diagnostic_git::args::{Args, Mode, Operation, Stop, Word, parse};
use diagnostic_git::budget::{Budget, Kind};
use diagnostic_git::json::{self as legacy_json, Dict, Value as Item, digest};
use diagnostic_git::matcher::{Matcher, glob_ere};
use diagnostic_git::plan::{self, Plan, Privates};
use diagnostic_git::profile::{self, ProfileError};
use diagnostic_git::reader::Reader;
use diagnostic_git::request;
use diagnostic_git::runtime::{Runtime, Supervised};
use diagnostic_git::state::{Error, State};
use serde_json::{Map, Value, json};
use std::cell::Cell;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::rc::Rc;

const COMPARE_FLAG: &str = "--r4d4-compare";
const DRIVER_FLAG: &str = "--driver";
/// 引数が無いときに出す 1 行。比較器の結果の行の頭(`R4D-4 の比較: `)とは別の文字列にする。
const NOT_RUN: &str = "R4D-4 の比較は流していない: 流すときは cargo test --locked -p dev-workflow-cli \
     --test diagnostic_plan -- --r4d4-compare(Python 3.10 系と PyYAML 6.0.3。CI はジョブ r4d4 の \
     python3 -B native/ci/build.py r4d4 --platform <機械>)";
/// 差し込んだ時計が、期限の後に返す時刻(期限は、どの条件でもこれより前にする)。
const EXPIRED: f64 = 1e9;
/// 計画の字面を、そのまま結果に入れる長さの上限。
const WHOLE: usize = 300_000;
/// 旧版で、入口から直接呼ぶ `load` の深さ(`<module>` → `main` → `load`)。
const LOAD_DEPTH: usize = 3;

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
    let python = std::env::var_os("R4D4_PYTHON").unwrap_or_else(|| "python3".into());
    let status = Command::new(&python)
        .arg("-B")
        .arg(root.join("native/ci/check_diagnostic_plan.py"))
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

/// 結果に入れる JSON の字面を、旧版と同じ読み方で値にする。
fn item(value: &Value) -> Item {
    legacy_json::decode(text(value).as_bytes(), 1).expect("条件の中の JSON")
}

fn word(value: &Value) -> CodepointString {
    match item(value) {
        Item::Str(text) => text,
        other => panic!("文字列でない: {other:?}"),
    }
}

// ---------------------------------------------------------------- 結果の形

/// 失敗。`Skipped` は、前の操作の失敗で、使う値が無いとき。
enum Fail {
    Stop(Stop),
    Invalid,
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
        Err(Fail::Invalid) => json!({"invalid": true}),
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

/// `ProfileError` を、`profile-invalid` に直さずに出す。
fn unread(error: ProfileError) -> Fail {
    match error {
        ProfileError::Invalid => Fail::Invalid,
        ProfileError::Other(error) => error.into(),
    }
}

/// 旧版の `encoded` と同じ字面。
fn encoded(value: &Item) -> Value {
    let raw = legacy_json::encoded(value).expect("JSON");
    String::from_utf8(raw).expect("ASCII").into()
}

/// 計画の字面。長ければ確認用の値だけにする。
fn whole(plan: &Plan) -> Value {
    let raw = legacy_json::encoded(plan.value()).expect("JSON");
    let text = (raw.len() <= WHOLE).then(|| String::from_utf8_lossy(&raw).into_owned());
    json!({"len": raw.len(), "sha": digest(&raw), "text": text})
}

fn word_item(word: &Word) -> Item {
    match word {
        Word::Text(text) => Item::Str(text.clone()),
        Word::Empty => Item::List(Vec::new()),
    }
}

fn dict(rows: Vec<(&str, Item)>) -> Item {
    let mut out = Dict::new();
    for (name, value) in rows {
        out.insert_str(name, value);
    }
    Item::Dict(out)
}

fn operation(operation: &Operation) -> Item {
    let words = |words: &[Word]| Item::List(words.iter().map(word_item).collect());
    let mut rows = vec![
        ("operation", Item::str(operation.name)),
        ("path", words(&operation.path)),
        ("under", words(&operation.under)),
    ];
    rows.extend(
        operation
            .values
            .iter()
            .map(|(name, value)| (*name, value.clone())),
    );
    dict(rows)
}

/// 解析した引数の全部。
fn arguments(args: &Args) -> Value {
    let bytes = |value: &Option<Vec<u8>>| {
        value
            .as_ref()
            .map_or(Item::Null, |raw| Item::str(&hex(raw)))
    };
    let one = |value: &Option<Word>| value.as_ref().map_or(Item::Null, word_item);
    let texts =
        |values: &[CodepointString]| Item::List(values.iter().cloned().map(Item::Str).collect());
    let mode = match args.mode {
        Mode::Plan => "plan",
        Mode::ExtendPlan => "extend-plan",
        Mode::Run => "run",
    };
    let carry = args.carry_plan.as_ref().map_or(Item::Null, |(path, sha)| {
        Item::List(vec![Item::str(&hex(path)), Item::str(sha)])
    });
    encoded(&dict(vec![
        ("mode", Item::str(mode)),
        ("cwd", Item::str(&hex(&args.cwd))),
        ("state", Item::str(&hex(&args.state))),
        ("manifest_sha256", Item::str(&args.manifest_sha256)),
        ("snapshot_sha256", Item::str(&args.snapshot_sha256)),
        ("context_id", Item::Int(args.context_id.clone())),
        ("plan", bytes(&args.plan)),
        (
            "plan_sha256",
            args.plan_sha256.as_deref().map_or(Item::Null, Item::str),
        ),
        ("out", bytes(&args.out)),
        ("base_ref", one(&args.base_ref)),
        ("start_ref", one(&args.start_ref)),
        ("start_kind", one(&args.start_kind)),
        ("branch_ref", one(&args.branch_ref)),
        ("exclude_root", one(&args.exclude_root)),
        ("context_start", Item::Bool(args.context_start)),
        ("carry_plan", carry),
        (
            "profile_ref",
            Item::List(args.profile_ref.iter().map(word_item).collect()),
        ),
        ("exclude_glob", texts(&args.exclude_glob)),
        ("exclude", texts(&args.exclude)),
        (
            "operation",
            args.operation.as_ref().map_or(Item::Null, operation),
        ),
    ]))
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
    args: Option<Args>,
    state: Option<State>,
    privates: Privates,
    plan: Option<Plan>,
    request: Option<Item>,
    matcher: Option<Matcher>,
    /// `sweep` の回の番号。
    turn: u64,
    /// 失敗の値を `{:?}` で書いた字面。指定の字面や中身を持たないことを、比較器が確かめる。
    debug: Vec<String>,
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
        runtime.grep = Some(unhex(&case["grep"]));
        // 予算を作るときの呼出しは数えない。
        if let Some(clock) = &clock {
            clock.restart(None);
        }
        Self {
            case,
            clock,
            runtime,
            args: None,
            state: None,
            privates: Privates::new(list(&case["safe"], unhex)),
            plan: None,
            request: None,
            matcher: None,
            turn: 0,
            debug: Vec::new(),
            old_limit: None,
        }
    }

    fn run(&mut self, op: &Value) -> Value {
        match text(&op["op"]) {
            "change" => change(op),
            "stop" => self.runtime.budget.request_stop(),
            "git-path" => self.runtime.git = Some(unhex(&op["path"])),
            "grep-path" => self.runtime.grep = Some(unhex(&op["path"])),
            "file-size" => self.file_size(op["limit"].as_u64()),
            "sweep" => return self.sweep(op),
            name => {
                // 入力ごとに 1 つの結果を書く操作。
                if let Some(inputs) = op["inputs"].as_array() {
                    let mut rows = Vec::new();
                    for input in inputs {
                        let result = self.one(name, input);
                        rows.push(self.record(result));
                    }
                    return json!({"rows": rows});
                }
                let result = self.call(name, op);
                return self.record(result);
            }
        }
        Value::Null
    }

    fn record(&mut self, result: Outcome) -> Value {
        match &result {
            Err(Fail::Stop(stop)) => self.debug.push(format!("{stop:?}")),
            Err(Fail::Invalid) => self.debug.push(format!("{:?}", ProfileError::Invalid)),
            _ => {}
        }
        outcome(result)
    }

    /// 入力だけで決まる操作。
    fn one(&mut self, name: &str, input: &Value) -> Outcome {
        Ok(match name {
            "parse" => arguments(&parse(&list(input, unhex))?),
            "options" => {
                let args = parse(&list(input, unhex))?;
                encoded(&request::options(args.operation.as_ref().expect("操作"))?)
            }
            "validate-options" => {
                request::validate_options(&word(&input[0]), &item(&input[1]))?;
                Value::Null
            }
            "validate-request" => {
                request::validate_request(&item(&input[0]), number(&input[1]) as usize)?;
                Value::Null
            }
            "same" => request::same(&item(&input[0]), &item(&input[1])).into(),
            "glob-ere" => {
                let raw = diagnostic_git::paths::encode_utf8(&word(input))?;
                hex(&glob_ere(&raw)).into()
            }
            "glob-check" => {
                validate_glob(&word(input)).map_err(|_| Fail::Invalid)?;
                Value::Null
            }
            "patterns" => {
                let found = profile::patterns(&unhex(input)).map_err(unread)?;
                encoded(&Item::List(found.into_iter().map(Item::Str).collect()))
            }
            // 保護記録と結び付けた後に、計画のファイルを 1 つずつ読む。
            "load" => self.load(&unhex(&input[0]), text(&input[1]))?,
            other => panic!("知らない操作: {other}"),
        })
    }

    fn load(&mut self, path: &[u8], sha: &str) -> Outcome {
        self.plan = None;
        let state = self.state.as_ref().ok_or(Fail::Skipped)?;
        let plan = plan::load(&mut self.runtime, state, path, sha, LOAD_DEPTH)?;
        let value = whole(&plan);
        self.plan = Some(plan);
        Ok(value)
    }

    /// 材料を使う操作。
    fn call(&mut self, name: &str, op: &Value) -> Outcome {
        if name == "command" {
            return Ok(command(self.case, &list(&op["argv"], unhex)));
        }
        if name == "args" {
            self.args = None;
            self.args = Some(parse(&list(&op["argv"], unhex))?);
            return Ok(Value::Null);
        }
        let args = self.args.as_ref().ok_or(Fail::Skipped)?;
        let runtime = &mut self.runtime;
        if name == "state" {
            self.state = None;
            self.state = Some(State::new(
                &args.state,
                &args.cwd,
                &args.manifest_sha256,
                &args.snapshot_sha256,
                args.context_id
                    .to_i64()
                    .and_then(|id| u64::try_from(id).ok()),
                runtime,
            )?);
            return Ok(Value::Null);
        }
        if name == "verify" {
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
        let context = args
            .context_id
            .to_i64()
            .and_then(|id| usize::try_from(id).ok());
        if name == "load" {
            let path = args.plan.clone().ok_or(Fail::Skipped)?;
            let sha = args.plan_sha256.clone().ok_or(Fail::Skipped)?;
            return self.load(&path, &sha);
        }
        let state = self.state.as_ref().ok_or(Fail::Skipped)?;
        Ok(match name {
            "current" => {
                let policy = &self.plan.as_ref().ok_or(Fail::Skipped)?.policies()
                    [number(&op["policy"]) as usize];
                let (raw, record) = plan::current(runtime, state, policy)?;
                json!({"sha": raw.map(|raw| digest(&raw)), "record": encoded(&record)})
            }
            "prepare" => {
                self.plan = None;
                let plan = plan::prepare_initial(runtime, state, &mut self.privates, args)?;
                let value = whole(&plan);
                self.plan = Some(plan);
                value
            }
            "resolve" => {
                self.request = None;
                let operation = args.operation.as_ref().ok_or(Fail::Skipped)?;
                let private = self
                    .privates
                    .get(runtime, state, context.ok_or(Fail::Skipped)?)?;
                let options = request::options(operation)?;
                let request = request::resolve(runtime, private, operation.name, options)?;
                let value = encoded(&request);
                self.request = Some(request);
                value
            }
            "extend" => {
                self.plan = None;
                let request = self.request.as_ref().ok_or(Fail::Skipped)?;
                let plan = plan::extend(runtime, state, &mut self.privates, args, request)?;
                let value = whole(&plan);
                self.plan = Some(plan);
                value
            }
            "verify-prepared" => {
                let plan = self.plan.as_ref().ok_or(Fail::Skipped)?;
                let context = context.ok_or(Fail::Skipped)?;
                encoded(&plan::verify_prepared(
                    runtime,
                    state,
                    &mut self.privates,
                    plan,
                    context,
                )?)
            }
            "matcher" => {
                self.matcher = None;
                let plan = self.plan.clone().ok_or(Fail::Skipped)?;
                let matcher = Matcher::new(runtime, state, plan)?;
                let rows = matcher
                    .compiled()
                    .iter()
                    .map(|one| [&one.relative, &one.prefix, &one.expression].map(|raw| hex(raw)));
                let value = json!(rows.collect::<Vec<_>>());
                self.matcher = Some(matcher);
                value
            }
            "effective" => plan::effective(self.plan.as_ref().ok_or(Fail::Skipped)?)?.into(),
            "publish" => {
                let matcher = self.matcher.as_ref().ok_or(Fail::Skipped)?;
                let mut out = args.out.clone().ok_or(Fail::Skipped)?;
                if op["each"].as_bool() == Some(true) {
                    // 回ごとの別のフォルダ。
                    out.extend_from_slice(format!("/{}/plan.json", self.turn).as_bytes());
                }
                let (path, sha) = plan::publish(runtime, state, matcher, &out)?;
                json!([hex(&path), sha])
            }
            other => panic!("知らない操作: {other}"),
        })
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
            driver.turn = n;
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

/// 旧版の入口(`diagnostic-git.py` の `main`)と同じ順で部品を呼び、終了値・標準出力・標準エラーに当たる値を返す。
/// 検査だけの物で、`plan` と `extend-plan` だけを受ける。
fn command(case: &Value, argv: &[Vec<u8>]) -> Value {
    let mut runtime = Runtime::new(Budget::new()).expect("Runtime");
    let result = entry(case, argv, &mut runtime);
    let (code, raw) = match result {
        Ok(raw) => (0, raw),
        Err(stop) => {
            let (code, reason, about) = match stop {
                Stop::Error(Error::Failure(failure)) => (failure.code, failure.reason, "診断を"),
                Stop::Error(_) => (20, "io", "診断の入出力を"),
                Stop::Internal => (20, "internal", "診断を"),
            };
            let line = format!("ERROR [diagnostic:{reason}] {about}完了できません。\n");
            (code, line.into_bytes())
        }
    };
    if code != 0 {
        runtime.cleanup().expect("後始末");
    }
    let (stdout, stderr) = if code == 0 {
        (raw, Vec::new())
    } else {
        (Vec::new(), raw)
    };
    json!({"exit": code, "stdout": hex(&stdout), "stderr": hex(&stderr)})
}

fn entry(case: &Value, argv: &[Vec<u8>], runtime: &mut Runtime) -> Result<Vec<u8>, Stop> {
    let args = parse(argv)?;
    let id = args
        .context_id
        .to_i64()
        .and_then(|id| u64::try_from(id).ok());
    let (manifest, snapshot) = (&args.manifest_sha256, &args.snapshot_sha256);
    let mut state = State::new(&args.state, &args.cwd, manifest, snapshot, id, runtime)?;
    let places = state
        .contexts()
        .iter()
        .flat_map(|context| [&context.wt, &context.gd, &context.common])
        .filter(|place| place.starts_with(b"/"));
    runtime.protected_roots = std::iter::once(&state.path)
        .chain(places)
        .cloned()
        .collect();
    runtime.check_runtime()?;
    let mut privates = Privates::new(list(&case["safe"], unhex));
    let out = args.out.as_ref().expect("出力先");
    let value = match args.mode {
        Mode::Plan => {
            let plan = plan::prepare_initial(runtime, &state, &mut privates, &args)?;
            let matcher = Matcher::new(runtime, &state, plan)?;
            let (path, sha) = plan::publish(runtime, &state, &matcher, out)?;
            plan::created_response(&state, matcher.plan(), &path, &sha)
        }
        Mode::ExtendPlan => {
            let (path, sha) = (args.plan.as_ref().expect("計画"), args.plan_sha256.as_ref());
            let sha = sha.expect("確認用の値");
            plan::load(runtime, &state, path, sha, LOAD_DEPTH)?;
            let operation = args.operation.as_ref().expect("操作");
            let context = usize::try_from(id.expect("番号")).expect("番号");
            let private = privates.get(runtime, &state, context)?;
            let options = request::options(operation)?;
            let request = request::resolve(runtime, private, operation.name, options)?;
            let plan = plan::extend(runtime, &state, &mut privates, &args, &request)?;
            let matcher = Matcher::new(runtime, &state, plan)?;
            let (path, made) = plan::publish(runtime, &state, &matcher, out)?;
            plan::extended_response(&state, matcher.plan(), &path, &made, sha)?
        }
        Mode::Run => panic!("run は R4D-5 の範囲"),
    };
    let raw =
        legacy_json::response_bytes(&value, &mut runtime.budget).map_err(|error| match error {
            legacy_json::ResponseError::Budget(failure) => Stop::from(failure),
            legacy_json::ResponseError::Value => Error::Value.into(),
        })?;
    let origins = state.origin_bytes.clone();
    state.origins(runtime, &origins)?;
    let Runtime { budget, reader, .. } = &mut *runtime;
    reader.verify(budget)?;
    runtime.cleanup()?;
    Ok(raw)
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
        "used": used(&driver.runtime.budget),
        "clocks": driver.clock.as_ref().map(|clock| clock.calls.get()),
        "children": codes,
        "pids": pids,
        "reader": reader_records(&driver.runtime.reader),
        "debug": driver.debug,
    });
    std::fs::write(report, value.to_string()).expect("結果を書く");
}
