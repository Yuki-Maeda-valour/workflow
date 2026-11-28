//! 旧版 issue-body.py の `main`(:471-515)と `run`(:450-462)の写し。
//!
//! - 単位 1: 引数の解析(`parser.parse_args()`)。
//! - 単位 2: `check-checkboxes`(`run_update` の :367-371)と、`main` の `except`・「停止:」・成功の出力。
//! - 単位 3: `preflight`(`run` の :453-456。`resolve_repo` → `permission`)。
//! - `snapshot`・`update`・`create` の本処理は単位 4〜5 で写す。それまでは、解析に成功したら
//!   [`UNIMPLEMENTED`] の 1 行を標準エラーへ書いて終了 70 にする(検査用の入口だけの仮の動き。製品には登録しない)。
use super::Limits;
use super::args::{self, Abort, Namespace};
use super::checkbox::check_checkboxes;
use super::display::io_exception;
use super::errors::{Catch, PyError};
use super::pyio::{IoError, Py, Which};
use super::r4a::json::{self as r4a_json, PyJson};
use super::snapshot::read_snapshot;
use super::traceback::{Exception, Frame, Raised, frames as f};

/// 旧版の docstring(`main` が `ArgumentParser(description=__doc__)` に渡す)。
pub const DOC: &str = "GitHub Issue 本文を控え、競合を確かめてから書き換える。\n\
\n\
本文の機密検査、公開作成の承認、承認済み設計の値の保持は呼出元の責務。\n\
取得から書込までを原子的にする API ではない。競合時は再試行も自動統合もしない。\n";

/// 本処理をまだ写していないコマンドの仮の動き(解析に成功した後)の文と終了値。
pub const UNIMPLEMENTED: &str = "R4J の入口: このコマンドの本処理は単位 4〜5 で写す(未実装)\n";
pub const UNIMPLEMENTED_CODE: u8 = 70;

/// `main` の `except` が、`IssueError` でない例外に出す文(:511)。
pub const IO_MESSAGE: &str =
    "ファイルまたは応答を読み書きできない。入力の形式と出力先を確認してください";

/// 旧版を起動したときの設定。
#[derive(Clone, Copy, Debug)]
pub struct Settings {
    /// `__doc__`(`PYTHONOPTIMIZE` が 2 以上なら None)。
    pub doc: Option<&'static str>,
    /// `int()` の桁数の上限(0 は上限なし)。
    pub int_max_digits: u64,
    /// `HelpFormatter` の幅(端末の列の数 − 2)。
    pub width: i64,
    /// gh と `ssh -G` の時間の上限。
    pub limits: Limits,
}

/// `print(text, file=…)`(本文と改行を別々の write で渡し、呼出しの後に印を見る)。
fn print_to(py: &mut Py, which: Which, text: &[u8]) -> Result<(), IoError> {
    if py.has(which) && (!py.write_object(which, text) || !py.write_string(which, b"\n")) {
        return Err(py.err.take().expect("失敗した書込みは例外を残す"));
    }
    py.eval_breaker()
}

fn interrupt(frames: Vec<Frame>) -> Raised {
    Raised::single(frames, Exception::keyboard_interrupt())
}

/// `sys.exit(main())`。終了値か、捕まえない例外を返す。
pub fn main(py: &mut Py, argv: &[Vec<u8>], settings: Settings) -> Result<u8, Raised> {
    if py.eval_breaker().is_err() {
        return Err(interrupt(vec![f::MODULE]));
    }
    let namespace = match args::parse_args(
        py,
        argv,
        settings.doc,
        settings.int_max_digits,
        settings.width,
    ) {
        Ok(namespace) => namespace,
        Err(Abort::Exit(code)) => return Ok(code),
        Err(Abort::Raised(raised)) => return Err(raised),
    };
    let outcome = match namespace.command.as_str() {
        "check-checkboxes" => run_check_checkboxes(&namespace, settings),
        "preflight" => run_preflight(&namespace, settings),
        _ => {
            if !py.write_object(Which::Stderr, UNIMPLEMENTED.as_bytes()) {
                py.err = None;
            }
            return Ok(UNIMPLEMENTED_CODE);
        }
    };
    if py.eval_breaker().is_err() {
        return Err(interrupt(vec![f::MODULE, f::MAIN_RUN]));
    }
    match outcome {
        Ok(result) => {
            // print(json.dumps(result, ensure_ascii=False))(:514)。結果の値は ASCII の数と鍵だけ。
            let text: String = r4a_json::dumps(&result, false)
                .into_iter()
                .filter_map(char::from_u32)
                .collect();
            match print_to(py, Which::Stdout, text.as_bytes()) {
                Ok(()) => Ok(0),
                Err(error) => Err(written(error, vec![f::MODULE, f::MAIN_PRINT_RESULT], None)),
            }
        }
        Err(error) => stop(py, error),
    }
}

/// 書込みの失敗の例外(`except` の中なら前の例外につなぐ)。
fn written(error: IoError, frames: Vec<Frame>, context: Option<Raised>) -> Raised {
    let exception = io_exception(error);
    match context {
        Some(chain) => chain.during(frames, exception),
        None => Raised::single(frames, exception),
    }
}

/// `main` の `except (IssueError, OSError, UnicodeError)`(:504-513)。ほかの例外は捕まえない。
fn stop(py: &mut Py, error: PyError) -> Result<u8, Raised> {
    let message = match &error.catch {
        Catch::Uncaught => return Err(error.chain),
        Catch::Issue(message) => message.clone(),
        Catch::Os | Catch::Unicode => IO_MESSAGE.to_owned(),
    };
    let text = super::bytes::stderr(format!("停止: {message}").as_bytes());
    match print_to(py, Which::Stderr, &text) {
        Ok(()) => Ok(1),
        Err(write) => Err(written(
            write,
            vec![f::MODULE, f::MAIN_STOP],
            Some(error.caught_chain()),
        )),
    }
}

/// `run`(:453-456)の `preflight` の分: `resolve_repo(args.dir)` → `permission(repo)`。
fn run_preflight(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let repo = super::origin::resolve_repo(
        namespace.get("dir"),
        &[f::MODULE, f::MAIN_RUN, f::RUN_RESOLVE],
        settings.limits.ssh,
    )?;
    let result = super::gh::permission(
        &repo,
        settings.limits.gh,
        &[f::MODULE, f::MAIN_RUN, f::RUN_PERMISSION],
        super::pyjson::PREFLIGHT_PERMISSION_DEPTH,
        settings.int_max_digits,
    )?;
    Ok(result.to_json())
}

/// `run_update`(:367-371)の `check-checkboxes` の分。
fn run_check_checkboxes(namespace: &Namespace, settings: Settings) -> Result<PyJson, PyError> {
    let outer = [f::MODULE, f::MAIN_RUN, f::RUN_UPDATE_CALL];
    let with = |site: Frame| [&outer[..], &[site]].concat();
    let before = read_snapshot(
        namespace.get("snapshot"),
        namespace.get("expect_body_sha256"),
        &with(f::RUN_UPDATE_SNAPSHOT),
        settings.int_max_digits,
    )?;
    let body = super::files::read_text(namespace.get("body_file"), &with(f::RUN_UPDATE_BODY))?;
    let Some(PyJson::String(before_body)) = super::pyjson::get(&before, "body") else {
        unreachable!("read_snapshot が本文の型を確かめた")
    };
    let counts = check_checkboxes(before_body, &body, &with(f::RUN_UPDATE_CHECK))?;
    Ok(counts.to_json())
}
