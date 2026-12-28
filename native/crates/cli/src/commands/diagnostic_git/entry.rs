//! 診断の入口(R4D-5)。旧版 `diagnostic-git.py` の `main`(:164-220)と同じ順で部品を呼び、失敗を文と終了値に直し、
//! 完成した応答を書く役の子に渡す。製品のコマンドの表には、まだ載せない(登録は D4)。
//!
//! 失敗の文には、パスと指定の字面を入れない。入れるのは、後始末に失敗したときの一時フォルダの名前だけである。
use super::args::{Args, Mode, Stop, parse};
use super::budget::Budget;
use super::json::{Dict, Int, ResponseError, Value, b64, response_bytes};
use super::matcher::Matcher;
use super::plan::{self, Privates};
use super::request::{options, resolve};
use super::runtime::Runtime;
use super::selection::scope;
use super::state::{Error, State};
use super::views::{self, SETTINGS_NOT_APPLIED};
use dev_workflow_platform::restore_taskmd::coerce_c_locale;

/// 失敗の終了値。
const FAILED: u8 = 20;
/// 旧版で、入口から直接呼ぶ `load` の深さ(`<module>` → `main` → `load`)。
const LOAD_DEPTH: usize = 3;

const HELP: &str = "使用方法: diagnostic-git.py plan|extend-plan|run --cwd ROOT --state STATE \
--manifest-sha256 HEX --snapshot-sha256 HEX --context-id N ...\n設定を戻さず、保持した除外計画の範囲で\
読取り専用診断を行います。成功も実装再開の承認ではありません。\n";

/// Git の安全用のオプション(旧版 `implementation-git.py` の `SAFE_GIT`)。
pub const SAFE_GIT: [&str; 26] = [
    "--no-pager",
    "--no-replace-objects",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.ignoreCase=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.ignoreStat=false",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "push.gpgSign=false",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.clean=",
    "-c",
    "filter.lfs.process=",
    "-c",
    "filter.lfs.required=false",
];

/// 診断を 1 回行い、応答を送って、終了値を返す。
///
/// `argv` は、実行ファイルの名前と副命令の名前を除いた引数。`writer` は、書く役の子を起動する引数の列で、
/// 自分自身のパスと `diagnostic-output`([`super::output::run`] を呼ぶ名前)を渡す。
/// ほかのスレッドが無い時に、1 つのプロセスで 1 回だけ呼ぶ。
pub fn run(argv: &[Vec<u8>], writer: &[Vec<u8>]) -> u8 {
    // Python の起動時と同じく、C の地域設定を UTF-8 に直す(子の環境に現れる)。
    coerce_c_locale();
    let Ok(mut runtime) = Runtime::new(Budget::new()) else {
        return FAILED;
    };
    let result = match argv {
        [only] if only == b"--help" => Ok(HELP.as_bytes().to_vec()),
        _ => diagnose(argv, &mut runtime),
    };
    let (code, raw) = match result {
        Ok(raw) => (0, raw),
        Err(stop) => {
            let (code, mut raw) = failure(stop);
            if runtime.cleanup().is_ok() {
                (code, raw)
            } else {
                raw.extend(leftover(runtime.temp.as_deref()));
                (FAILED, raw)
            }
        }
    };
    runtime.emit(&raw, code, writer)
}

/// 失敗の終了値と文。
fn failure(stop: Stop) -> (u8, Vec<u8>) {
    let (code, reason, about) = match stop {
        Stop::Error(Error::Failure(failure)) => (failure.code, failure.reason, "診断を"),
        Stop::Error(Error::Os(_) | Error::Value | Error::Unicode) => {
            (FAILED, "io", "診断の入出力を")
        }
        Stop::Internal => (FAILED, "internal", "診断を"),
    };
    let line = format!("ERROR [diagnostic:{reason}] {about}完了できません。\n");
    (code, line.into_bytes())
}

/// 後始末に失敗したときに足す行。
fn leftover(temp: Option<&[u8]>) -> Vec<u8> {
    match temp {
        Some(temp) => format!("TEMP_PATH_B64={}\n", b64(temp)).into_bytes(),
        None => b"TEMP_PATH_UNKNOWN=1\n".to_vec(),
    }
}

/// 応答を作り、読んだ物を照らし直し、一時フォルダを消す。全部が通ったときだけ、応答を返す。
fn diagnose(argv: &[Vec<u8>], runtime: &mut Runtime) -> Result<Vec<u8>, Stop> {
    let args = parse(argv)?;
    let id = args.context_id.to_i64();
    let id = id.and_then(|id| u64::try_from(id).ok());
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
    // `State::new` が、番号が context の数より小さいことを確かめている。
    let context = id
        .and_then(|id| usize::try_from(id).ok())
        .ok_or(Stop::Internal)?;
    let value = respond(&args, context, &state, runtime)?;
    let raw = response_bytes(&value, &mut runtime.budget).map_err(|error| match error {
        ResponseError::Budget(failure) => Stop::from(failure),
        ResponseError::Value => Error::Value.into(),
    })?;
    let origins = state.origin_bytes.clone();
    state.origins(runtime, &origins)?;
    let Runtime { budget, reader, .. } = &mut *runtime;
    reader.verify(budget)?;
    runtime.cleanup()?;
    Ok(raw)
}

/// 副命令ごとの処理。値は、応答の値。
fn respond(
    args: &Args,
    context: usize,
    state: &State,
    runtime: &mut Runtime,
) -> Result<Value, Stop> {
    let safe = SAFE_GIT.iter().map(|option| option.as_bytes().to_vec());
    let mut privates = Privates::new(safe.collect());
    // `extend-plan` と `run` では、引数の解析が在ることを確かめている。
    let given = || (args.plan.as_ref()).zip(args.plan_sha256.as_ref());
    let out = || args.out.as_ref().ok_or(Stop::Internal);
    match args.mode {
        Mode::Plan => {
            let plan = plan::prepare_initial(runtime, state, &mut privates, args)?;
            let matcher = Matcher::new(runtime, state, plan)?;
            let (path, sha) = plan::publish(runtime, state, &matcher, out()?)?;
            Ok(plan::created_response(state, matcher.plan(), &path, &sha))
        }
        Mode::ExtendPlan => {
            let (path, given_sha) = given().ok_or(Stop::Internal)?;
            // 渡された計画の検査を、最初の Git より前に行う。
            plan::load(runtime, state, path, given_sha, LOAD_DEPTH)?;
            let operation = args.operation.as_ref().ok_or(Stop::Internal)?;
            let private = privates.get(runtime, state, context)?;
            let options = options(operation)?;
            let request = resolve(runtime, private, operation.name, options)?;
            let plan = plan::extend(runtime, state, &mut privates, args, &request)?;
            let matcher = Matcher::new(runtime, state, plan)?;
            let (path, sha) = plan::publish(runtime, state, &matcher, out()?)?;
            plan::extended_response(state, matcher.plan(), &path, &sha, given_sha)
        }
        Mode::Run => {
            let (path, sha) = given().ok_or(Stop::Internal)?;
            let plan = plan::load(runtime, state, path, sha, LOAD_DEPTH)?;
            let verified = views::verify(runtime, state, &mut privates, &plan, context)?;
            let mut matcher = Matcher::new(runtime, state, plan)?;
            let private = privates.get(runtime, state, context)?;
            let (data, mut warnings) = views::observe(runtime, private, &mut matcher, &verified)?;
            warnings.insert(SETTINGS_NOT_APPLIED);
            let warnings = warnings.into_iter().map(Value::str).collect();
            let mut value = Dict::new();
            for (key, one) in [
                ("version", Value::Int(Int::from(1_u64))),
                ("status", Value::str("observed")),
                ("operation", Value::str(verified.operation())),
                ("context_id", Value::Int(args.context_id.clone())),
                ("view_policy", Value::str("raw-selected-v1")),
                ("scope", scope(&mut matcher, runtime, verified.options())?),
                ("data", data),
                ("warnings", Value::List(warnings)),
                (
                    "effective_exclusions_sha256",
                    Value::str(&plan::effective(matcher.plan())?),
                ),
                ("plan_sha256", Value::str(sha)),
                ("baseline_record_updated", Value::Bool(false)),
                ("resume_authorized", Value::Bool(false)),
            ] {
                value.insert_str(key, one);
            }
            Ok(Value::Dict(value))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::budget::Failure;
    use super::*;

    #[test]
    fn failures_become_one_fixed_line() {
        let io = "ERROR [diagnostic:io] 診断の入出力を完了できません。\n";
        for (stop, code, line) in [
            (
                Failure::new("plan-binding", 22).into(),
                22,
                "ERROR [diagnostic:plan-binding] 診断を完了できません。\n",
            ),
            (Error::Os(2).into(), 20, io),
            (Error::Value.into(), 20, io),
            (Error::Unicode.into(), 20, io),
            (
                Stop::Internal,
                20,
                "ERROR [diagnostic:internal] 診断を完了できません。\n",
            ),
        ] {
            assert_eq!(failure(stop), (code, line.as_bytes().to_vec()));
        }
    }

    #[test]
    fn the_left_folder_is_named_only_when_it_is_known() {
        assert_eq!(leftover(Some(b"/t/\xff")), b"TEMP_PATH_B64=L3Qv/w==\n");
        assert_eq!(leftover(None), b"TEMP_PATH_UNKNOWN=1\n");
    }

    #[test]
    fn help_is_the_legacy_text() {
        let legacy = concat!(
            "使用方法: diagnostic-git.py plan|extend-plan|run --cwd ROOT --state STATE ",
            "--manifest-sha256 HEX --snapshot-sha256 HEX --context-id N ...\n",
            "設定を戻さず、保持した除外計画の範囲で読取り専用診断を行います。",
            "成功も実装再開の承認ではありません。\n",
        );
        assert_eq!(HELP, legacy);
    }
}
