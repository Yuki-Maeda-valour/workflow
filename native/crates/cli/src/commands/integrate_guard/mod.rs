//! `integrate-guard.py`(取り込みの照合の補助)の 6 コマンドの移植。土台と `check`・`exclude`・`worktree` は
//! R4M-1(#605)、リポジトリを変える `merge`・`stage-resolved`・`commit` は R4M-2(#606)。
//! 製品の登録表には載せず、検査専用の入口 `examples/integrate_guard_contract.rs` だけが使う。
pub mod args;
mod check;
pub mod child;
mod exclude;
mod files;
mod index;
pub mod inject;
mod merge;
mod origin;
mod readers;
mod resolve;
mod secrets;
mod sha1;
mod state;
mod worktree;

use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, PyCtx, dumps};
use crate::commands::environment_guard::pyops::{as_text, text, text_of};
use crate::commands::environment_guard::pystr::{cps, encode_fs, to_string};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::realpath::realpath;
use crate::commands::host_check::runtime::{Cx, HostEnv, Plain as HostPlain};
use crate::commands::secret_profiles::process::{self, Cps, Startup, Streams, point, through};
use args::Args;
use child::Executable;
use dev_workflow_platform::publish_guard::{PythonEnviron, is_dir};
use inject::{Inject, Phase, Plain, sites};
use std::ffi::OsString;

/// 旧スクリプトの名前。
const NAME: &str = "integrate-guard.py";
/// 旧版の `FIELDS`(42 行)。出力の欄の順。
const FIELDS: [&str; 16] = [
    "result",
    "reason",
    "base",
    "base_sha",
    "reviewed_sha",
    "merge_base",
    "head",
    "overlap",
    "problem_paths",
    "binary_conflicts",
    "index_sha256",
    "changed_paths",
    "untracked",
    "exclude_ere",
    "exclude_globs",
    "added_globs",
];
/// 旧版の `LIST_FIELDS`(45 行)。
const LIST_FIELDS: [&str; 8] = [
    "overlap",
    "problem_paths",
    "binary_conflicts",
    "changed_paths",
    "untracked",
    "exclude_ere",
    "exclude_globs",
    "added_globs",
];

/// 失敗を答える `emit` の、旧 Python の呼出しの深さ(`main` から直に呼ばれる)。
const FAILURE_DEPTH: usize = 3;

// ---------------------------------------------------------------- 失敗

/// 旧版の `Stop`(77 行)。
#[derive(Clone, Debug)]
pub struct Stop {
    pub code: i64,
    pub message: String,
    pub result: &'static str,
    pub reason: Option<&'static str>,
    pub fields: Vec<(&'static str, PyValue)>,
    /// `raise … from exc` の `exc` か、別の例外の処理中に起きたときの元の例外。
    context: Option<PyException>,
    /// `from` で明示したか。
    explicit_cause: bool,
}

impl Stop {
    pub fn new(code: i64, message: &str, result: &'static str) -> Self {
        Self {
            code,
            message: message.to_owned(),
            result,
            reason: None,
            fields: Vec::new(),
            context: None,
            explicit_cause: false,
        }
    }

    /// 旧版の `fail(message, …)`(83 行)。
    pub fn refused(message: &str) -> Self {
        Self::new(1, message, "error")
    }

    pub fn paths(self, paths: Vec<Cps>) -> Self {
        self.field("problem_paths", texts(paths))
    }

    pub fn field(mut self, name: &'static str, value: PyValue) -> Self {
        self.fields.push((name, value));
        self
    }

    /// 呼出履歴に出す形。
    fn exception(self) -> PyException {
        let mut error = PyException::new("Stop", &self.message);
        if let Some(context) = self.context {
            error = error.during(context);
            error.explicit_cause = self.explicit_cause;
        }
        error
    }
}

/// 本体の失敗。`Stop` と、旧版のほかの例外。
#[derive(Clone, Debug)]
pub enum Failure {
    Stop(Box<Stop>),
    Py(PyException),
}

impl Failure {
    /// `original` の処理中に起きた失敗にする。呼出履歴の最も古い所につなぐ。
    pub fn during(self, original: PyException) -> Self {
        fn append(error: &mut PyException, original: PyException) {
            match &mut error.context {
                Some(context) => append(context, original),
                None => error.context = Some(Box::new(original)),
            }
        }
        match self {
            Self::Stop(mut stop) => {
                match &mut stop.context {
                    Some(context) => append(context, original),
                    None => stop.context = Some(original),
                }
                Self::Stop(stop)
            }
            Self::Py(mut error) => {
                append(&mut error, original);
                Self::Py(error)
            }
        }
    }

    /// 呼出履歴に出す形。
    pub fn exception(self) -> PyException {
        match self {
            Self::Stop(stop) => stop.exception(),
            Self::Py(error) => error,
        }
    }
}

impl From<PyException> for Failure {
    fn from(error: PyException) -> Self {
        Self::Py(error)
    }
}

impl From<Stop> for Failure {
    fn from(stop: Stop) -> Self {
        Self::Stop(Box::new(stop))
    }
}

pub type Result<T> = std::result::Result<T, Failure>;

/// `raise fail(message)`。
pub fn fail(message: &str) -> Failure {
    Stop::refused(message).into()
}

/// `raise fail(message) from cause`。
pub fn fail_from(message: &str, cause: PyException) -> Failure {
    let mut stop = Stop::refused(message);
    stop.context = Some(cause);
    stop.explicit_cause = true;
    stop.into()
}

/// 旧版の `main` が「予期しない失敗」として捕まえる型(1070 行)。
fn is_unexpected(error: &PyException) -> bool {
    ["OSError", "ValueError", "KeyError", "IndexError"]
        .iter()
        .any(|base| error.is_instance(base))
}

// ---------------------------------------------------------------- 1 回の実行の状態

/// 上限。時間は秒、大きさはバイト。
#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub git: f64,
    pub precheck: f64,
    /// ERE への変換・機密指定・origin の確かめの子。
    pub tool: f64,
    pub grep: f64,
    /// fetch・取り込み・中断・commit の `git`。
    pub net: f64,
    /// 検査専用の入口が決めた `net`。環境変数より先に効く。
    pub fixed_net: Option<f64>,
    pub json_bytes: i64,
    pub file_bytes: i64,
}

impl Limits {
    pub const LEGACY: Self = Self {
        git: 30.0,
        precheck: 120.0,
        tool: 30.0,
        grep: 30.0,
        net: 120.0,
        fixed_net: None,
        json_bytes: 16 * 1024 * 1024,
        file_bytes: 64 * 1024 * 1024,
    };
}

/// 1 回の実行の状態。
pub struct Guard<'a> {
    pub inject: Box<dyn Inject + Send>,
    pub limits: Limits,
    /// 旧 `os.environ`。
    pub environ: PythonEnviron,
    pub streams: &'a mut Streams,
    /// 旧版の `STATE`(73 行)。
    pub state: PyDict,
    pub executable: Executable,
    /// Linux で `SIGCHLD` を無視して起動された。旧版は子の終了値を全部 0 と読む。
    pub child_status_lost: bool,
    pub max_str_digits: usize,
    /// コマンドの関数の、旧 Python の呼出しの深さ。`json.loads` の入れ子の上限に使う。
    pub depth: usize,
    /// 解決した `--dir`。
    pub root: Vec<u8>,
    /// git に渡す組の控え(旧 `GIT_ENVS`)。
    pub git_envs: dev_workflow_core::git_env::Held,
    /// 単体検査だけ: 組を作る子を起動しない。
    #[cfg(test)]
    pub without_git_env: bool,
}

impl Guard<'_> {
    /// 地点の無い OS の呼出し。`EINTR` は、`SIGINT` が来ていなければ繰り返す。
    pub fn call<T>(
        &mut self,
        site: &'static str,
        subject: &[u32],
        call: impl FnMut() -> std::io::Result<T>,
    ) -> std::result::Result<T, PyException> {
        use crate::commands::environment_guard::error::from_io;
        use dev_workflow_platform::environment_guard::retry;
        through(self.inject.as_mut(), site, Some(subject), || {
            let result = retry(call);
            process::check()?;
            result.map_err(|error| from_io(&error, Some(subject)))
        })
    }

    /// `STATE[key] = value`。
    pub fn set(&mut self, key: &str, value: PyValue) {
        self.state.insert_str(key, value);
    }

    /// `print(message, file=sys.stderr)`。
    fn print_error(&mut self, message: &str) -> std::result::Result<(), PyException> {
        let streams = &mut *self.streams;
        through(self.inject.as_mut(), sites::PRINT, None, || {
            streams.print_error(&cps(message))
        })
    }

    /// 旧版 `emit`(1009 行)。`depth` は `emit` 自身の呼出しの深さ。`merge` の結果のファイルから来た値は、
    /// 深い入れ子や大きな数を含みうるので、書けるかどうかが深さと桁の上限で決まる。
    fn emit(
        &mut self,
        depth: usize,
        result: &'static str,
        reason: Option<&'static str>,
        fields: &[(&'static str, PyValue)],
    ) -> std::result::Result<(), PyException> {
        let mut data = PyDict::new();
        for key in FIELDS {
            let empty = LIST_FIELDS
                .contains(&key)
                .then(|| PyValue::List(Vec::new()));
            let held = self.state.get_str(key).cloned();
            data.insert_str(key, held.or(empty).unwrap_or(PyValue::None));
        }
        for (key, value) in fields {
            if !matches!(value, PyValue::None) || *key == "merge_base" {
                data.insert_str(key, value.clone());
            }
        }
        data.insert_str("result", text_of(result));
        data.insert_str("reason", reason.map_or(PyValue::None, text_of));
        let context = PyCtx {
            depth,
            max_str_digits: self.max_str_digits,
        };
        let mut line = dumps(&PyValue::Dict(data), DumpOptions::RECEIPT, context)?;
        line.push(0x0a);
        let streams = &mut *self.streams;
        through(self.inject.as_mut(), sites::EMIT, None, || {
            streams.write(&line)
        })
    }

    /// 旧版 `finish`(1004 行)。
    pub fn finish(
        &mut self,
        code: i64,
        result: &'static str,
        fields: &[(&'static str, PyValue)],
    ) -> Result<i64> {
        // コマンドの関数 → `finish` → `emit`。
        self.emit(self.depth + 2, result, None, fields)?;
        Ok(code)
    }
}

/// 文字列の一覧の値。
pub fn texts(items: Vec<Cps>) -> PyValue {
    PyValue::List(items.into_iter().map(text).collect())
}

/// `data.get(key) == value`。
pub fn holds(data: &PyDict, key: &str, value: &str) -> bool {
    data.get_str(key).and_then(as_text) == Some(&cps(value)[..])
}

// ---------------------------------------------------------------- 引数の形

/// 旧版 `valid_ref_name`(201 行)。
fn valid_ref_name(name: &[u32]) -> bool {
    let is = |item: Option<&u32>, set: &str| {
        item.and_then(|&code| char::from_u32(code))
            .is_some_and(|c| set.contains(c))
    };
    let pair = |found: &str| {
        let found = cps(found);
        name.windows(2).any(|two| two == found)
    };
    !name.is_empty()
        && !is(name.first(), "/")
        && !is(name.last(), "/.")
        && !pair("..")
        && !pair("@{")
        && !name
            .iter()
            .any(|code| *code < 32 || *code == 127 || is(Some(code), " ~^:?*[\\"))
}

/// 完全な object ID か(小文字の 16 進の 40 字か 64 字)。
pub fn is_oid(value: &[u32]) -> bool {
    matches!(value.len(), 40 | 64) && is_lower_hex(value)
}

fn is_lower_hex(value: &[u32]) -> bool {
    let digit = |code: &u32| matches!(code, 0x30..=0x39 | 0x61..=0x66);
    value.iter().all(digit)
}

/// 旧版 `check_oids`(207 行)。渡した順に確かめて返す。
pub fn check_oids<const N: usize>(args: &Args, names: [&str; N]) -> Result<[String; N]> {
    let mut found = [const { String::new() }; N];
    for (slot, name) in found.iter_mut().zip(names) {
        let value = args.pattern_text(name)?;
        if !is_oid(&value) {
            let option = name.replace('_', "-");
            return Err(fail(&format!("--{option} が完全な object ID でない")));
        }
        *slot = to_string(&value);
    }
    Ok(found)
}

/// 旧版 `check_names`(213 行)の 1 つ分。`name` は `branch` か `base`。
pub fn check_name(args: &Args, name: &str) -> Result<Cps> {
    as_text(&args.value(name))
        .filter(|value| valid_ref_name(value))
        .map(<[u32]>::to_vec)
        .ok_or_else(|| fail(&format!("--{name} が参照の名前の形でない")))
}

/// 旧版 `check_eres`(220 行)。
pub fn check_eres(args: &Args) -> Result<Vec<Cps>> {
    let values = args.values("exclude_ere");
    let good = |value: &[u32]| !value.is_empty() && !value.contains(&0) && !value.contains(&0x0a);
    let found: Option<Vec<Cps>> = values
        .iter()
        .map(|value| {
            as_text(value)
                .filter(|value| good(value))
                .map(<[u32]>::to_vec)
        })
        .collect();
    found
        .filter(|found| !found.is_empty())
        .ok_or_else(|| fail("--exclude-ere の形が不正"))
}

// ---------------------------------------------------------------- main

/// 検査専用の入口が変える所。製品の経路は [`Hooks::default`]。
pub struct Hooks {
    pub inject: Box<dyn Inject + Send>,
    pub limits: Limits,
    /// 解析の結果だけを出して終わるか。
    pub show_arguments: bool,
}

impl Default for Hooks {
    fn default() -> Self {
        Self {
            inject: Box::new(Plain),
            limits: Limits::LEGACY,
            show_arguments: false,
        }
    }
}

/// `INTEGRATE_GUARD_NET_TIMEOUT` の値。形か範囲が違えば `None`。
fn net_timeout(raw: &[u8]) -> Option<f64> {
    let digits = matches!(raw.len(), 1..=3) && raw.iter().all(u8::is_ascii_digit);
    let value: u8 = std::str::from_utf8(raw)
        .ok()
        .filter(|_| digits)?
        .parse()
        .ok()?;
    (1..=120).contains(&value).then(|| f64::from(value))
}

fn dispatch(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    match args.command() {
        "check" => check::run(guard, args),
        "exclude" => exclude::run(guard, args),
        "worktree" => worktree::run(guard, args),
        "merge" => merge::run(guard, args),
        "stage-resolved" => resolve::stage_resolved(guard, args),
        _ => resolve::commit(guard, args),
    }
}

/// 旧版の `main` の `except`(1066〜1073 行)。
fn report(guard: &mut Guard<'_>, failure: Failure) -> std::result::Result<i64, PyException> {
    let (stop, original) = match failure {
        Failure::Stop(stop) => ((*stop).clone(), stop.exception()),
        Failure::Py(error) if is_unexpected(&error) => {
            (Stop::refused("予期しない失敗(診断は出さない)"), error)
        }
        Failure::Py(error) => return Err(error),
    };
    guard
        .print_error(&stop.message)
        .and_then(|()| guard.emit(FAILURE_DEPTH, stop.result, stop.reason, &stop.fields))
        .map_err(|error| error.during(original))?;
    Ok(stop.code)
}

/// 旧版 `main`(1045 行)の、`--dir` の確かめから後。
fn guarded(guard: &mut Guard<'_>, args: &Args) -> std::result::Result<i64, PyException> {
    let dir = args.value("dir");
    let Some(dir) = as_text(&dir) else {
        return Err(PyException::type_error(
            "stat: path should be string, bytes, os.PathLike or integer, not list",
        ));
    };
    if !encode_fs(dir).is_ok_and(|raw| is_dir(&raw)) {
        guard.print_error("usage: --dir がディレクトリでない")?;
        return Ok(2);
    }
    let env = HostEnv::default();
    let cx = Cx {
        inject: &HostPlain,
        env: &env,
    };
    let root = realpath(&cx, dir, 2)?;
    guard.root = encode_fs(&root).expect("OS から読んだ名前");
    if let Some(raw) = guard.environ.get(b"INTEGRATE_GUARD_NET_TIMEOUT") {
        let Some(seconds) = net_timeout(raw) else {
            guard.print_error("usage: INTEGRATE_GUARD_NET_TIMEOUT は 1〜120 の整数")?;
            return Ok(2);
        };
        guard.limits.net = seconds;
    }
    if let Some(seconds) = guard.limits.fixed_net {
        guard.limits.net = seconds;
    }
    dispatch(guard, args).or_else(|failure| report(guard, failure))
}

/// 旧版 `main`(1045 行)。
fn main(
    startup: Startup,
    streams: &mut Streams,
    mut hooks: Hooks,
) -> std::result::Result<i64, PyException> {
    let executable = Executable::capture(hooks.inject.as_mut());
    let env = &startup.arg_env;
    let parsed = Args::parse(&startup.arguments, env, startup.docstrings);
    let code = match parsed {
        Err(exit) => streams.show_exit(&exit)?,
        Ok(args) if hooks.show_arguments => {
            let shown = PyValue::Dict(args.to_dict());
            let mut line = dumps(&shown, DumpOptions::SORT_KEY, PyCtx::new(2))?;
            line.push(0x0a);
            streams.write(&line)?;
            return Ok(0);
        }
        Ok(args) => {
            // `parser.error` は `main` の外へ抜けるので、返った直後の地点を通らない。
            if let Some(exit) = args.half_baseline(env) {
                return streams.show_exit(&exit);
            }
            let mut guard = Guard {
                inject: hooks.inject,
                limits: hooks.limits,
                environ: startup.environ,
                streams,
                state: PyDict::new(),
                executable,
                child_status_lost: startup.child_status_lost,
                max_str_digits: startup.max_str_digits,
                depth: 3,
                root: Vec::new(),
                git_envs: Default::default(),
                #[cfg(test)]
                without_git_env: false,
            };
            let code = guarded(&mut guard, &args)?;
            hooks.inject = guard.inject;
            code
        }
    };
    let inject = hooks.inject.as_mut();
    point(inject, sites::MAIN_RETURN, Phase::Before, None)?;
    Ok(code)
}

/// 旧版を `python3 -B integrate-guard.py <arguments>` で起動したときと同じ流れ。戻り値は終了値。
pub fn run_process(arguments: &[OsString], hooks: Hooks) -> u8 {
    let main = move |startup: Startup, streams: &mut Streams| main(startup, streams, hooks);
    process::run_process(NAME, arguments, Box::new(main))
}

#[cfg(test)]
mod testing;
#[cfg(test)]
mod tests;
