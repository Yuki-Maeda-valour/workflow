//! R4J(#498)の専用の処理。旧版 do-task/scripts/issue-body.py(本家 CPython 3.10.11)と同じ結果を返す部品を集める。
//! 製品 CLI の登録表(commands/mod.rs)には接続しない(未登録・未配布)。
//! - 入口 `run`: 生の引数(名前を含めない)を受けて、旧 Python の起動・本処理・終了の処理を同じ順で行い、終了値を返す。
//!   gh は 60 秒、`ssh -G` は 10 秒で時間切れにする。検査の入口だけが `run_with_limits` へ短い時間を渡す。
//! - R4U の部品(`check_links/` の `pyio.rs`・`oserror.rs`・`startup.rs`)と、R4U が使う `resolve_task_dir/` の
//!   `bytes.rs`・`unicode.rs` は `#[path]` で読み込む(元のファイルは変えない)。`display.rs` は写して足した。
//! - 単位 1: 起動・出力・例外の表示・終了([`run_with_limits`]・[`display`]・[`coerce`])と引数の解析([`args`])。
//! - 単位 2: 文字列・JSON・等価・日時([`values`]・[`pyjson`])、本文の読取り([`files`])、控えの確かめ
//!   ([`snapshot`])、`check-checkboxes`([`checkbox`])。ほかのコマンドの本処理は単位 3〜5 で足す([`legacy`])。
//! - 単位 3: 子の起動([`subprocess`]。platform の `issue_body::run`)・gh の呼出しと権限の確かめ([`gh`])・
//!   origin の判定([`origin`])・`preflight`。R4U の `path.rs`・`posix.rs` も `#[path]` で読み込む。
//! - 単位 4: `fetch`([`fetch`])・出力先の確かめと保存([`files`])・`snapshot` と実行の確かめ([`legacy`])。
//! - フェンスの判定と本文ダイジェストは `crate::commands::task_digest::normalize` を使う(検査の入口が
//!   `mod commands` の木を作る。R4A の残りの candidate_keys と同じ)。
#![forbid(unsafe_code)]

pub mod args;
pub mod checkbox;
pub mod coerce;
pub mod display;
pub mod errors;
pub mod fetch;
pub mod files;
pub mod gh;
pub mod legacy;
pub mod origin;
pub mod pyjson;
pub mod snapshot;
pub mod subprocess;
pub mod traceback;
pub mod url;
pub mod values;

/// R4A の残り(#471)の JSON と Python の文字列の部品(`json.rs` が `super::chars` を読むので、1 つの子に並べる)。
/// 2 本の `#[cfg(test)] mod tests` は `use super::*` だけで自己完結している。harness=false の入口では
/// `#[test]` が外れて import が使われなくなるので、`unused_imports` を許す。
#[allow(dead_code, unused_imports)]
pub mod r4a;

#[path = "../check_links/oserror.rs"]
pub mod oserror;
#[path = "../check_links/pyio.rs"]
pub mod pyio;
#[path = "../check_links/startup.rs"]
pub mod startup;
// `PurePosixPath` の整え方(`Path(directory)`)と `posixpath.normpath`(`ssh -G` の保存先の確かめ)だけを使う。
#[path = "../check_links/path.rs"]
#[allow(dead_code)]
mod path;
#[path = "../check_links/posix.rs"]
#[allow(dead_code)]
mod posix;

#[path = "../resolve_task_dir/bytes.rs"]
// surrogateescape の符号位置・repr・標準エラーの backslashreplace だけを使う。JSON の表記などの関数と、
// harness=false では走らない既存の単体テストの import は使わない。
#[allow(dead_code, unused_imports)]
mod bytes;
#[path = "../resolve_task_dir/unicode.rs"]
// str.isprintable と 10 進の数字(Python 3.10 の Unicode 13.0.0)の表。
#[allow(dead_code)]
mod unicode;

use dev_workflow_core::ExitCode;
use dev_workflow_platform::check_links as os;
use display::Stage;
use pyio::{Py, Stream};
use std::ffi::OsString;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::time::Duration;
use traceback::{Exception, Raised};

const EISDIR: i32 = 21;

/// Python の文字列(surrogateescape で復号したもの)の符号位置の列。
pub fn code_points(raw: &[u8]) -> Vec<u32> {
    bytes::characters(raw)
}

/// Python 3.10 の repr(str)。引数は surrogateescape で符号化したバイト列。
pub fn repr(raw: &[u8]) -> String {
    String::from_utf8(bytes::repr(raw))
        .expect("repr は surrogate を \\udcXX にするので UTF-8 になる")
}

/// Python 3.10(Unicode 13.0.0)の `str.isprintable`(1 字)。
pub fn printable(code: u32) -> bool {
    unicode::printable(code)
}

/// Python 3.10(Unicode 13.0.0)の 10 進の数字の値(`Py_UNICODE_TODECIMAL`。正規表現の `\d` も同じ表)。
pub fn decimal(code: u32) -> Option<u8> {
    unicode::decimal(code)
}

/// Python 3.10 の `str.isspace()`(`Py_UNICODE_ISSPACE`。Unicode 13.0.0 で 29 字)。
pub fn unicode_space(code: u32) -> bool {
    matches!(
        code,
        0x09..=0x0d
            | 0x1c..=0x20
            | 0x85
            | 0xa0
            | 0x1680
            | 0x2000..=0x200a
            | 0x2028
            | 0x2029
            | 0x202f
            | 0x205f
            | 0x3000
    )
}

/// OS エラーの文。Linux は glibc の固定表(配布物の musl の文を使わない)、Mac は OS の文。
pub fn strerror(errno: i32) -> String {
    if cfg!(target_os = "macos") {
        os::os_strerror(errno)
    } else {
        oserror::glibc_strerror(errno)
    }
}

/// gh と `ssh -G` の時間の上限。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    pub gh: Duration,
    pub ssh: Duration,
}

impl Limits {
    /// 旧版の `TIMEOUT = 60` と旧 `origin-repo.py` の `SSH_TIMEOUT = 10`。製品はいつもこれを使う。
    pub const PRODUCT: Limits = Limits {
        gh: Duration::from_secs(60),
        ssh: Duration::from_secs(10),
    };

    /// 検査の入口の `R4J_TEST_LIMITS=<gh の秒>,<ssh の秒>` を読む。形が違う・0・製品の既定より短くないときは None。
    pub fn from_test_value(value: &[u8]) -> Option<Limits> {
        let text = std::str::from_utf8(value).ok()?;
        let (gh, ssh) = text.split_once(',')?;
        let limits = Limits {
            gh: test_seconds(gh)?,
            ssh: test_seconds(ssh)?,
        };
        (limits.gh < Self::PRODUCT.gh && limits.ssh < Self::PRODUCT.ssh).then_some(limits)
    }
}

/// 拒否したときの診断(標準エラーの 1 行。改行を足して書く)。
pub const TEST_LIMITS_ERROR: &str = "R4J_TEST_LIMITS は gh の秒,ssh の秒 の形で書く。\
秒は小数点以下 3 桁までの正の数(整数の部分に余分な 0 を付けない)で、gh は 60 秒未満、ssh は 10 秒未満";

/// `(0|[1-9][0-9]*)(\.[0-9]{1,3})?` に一致する 0 より大きい秒。
fn test_seconds(text: &str) -> Option<Duration> {
    let (whole, fraction) = match text.split_once('.') {
        Some((whole, fraction)) => (whole, Some(fraction)),
        None => (text, None),
    };
    let whole_ok = whole == "0"
        || (whole.starts_with(|c: char| ('1'..='9').contains(&c))
            && whole.bytes().all(|b| b.is_ascii_digit()));
    let fraction_ok = fraction
        .is_none_or(|f| (1..=3).contains(&f.len()) && f.bytes().all(|b| b.is_ascii_digit()));
    if !whole_ok || !fraction_ok {
        return None;
    }
    let seconds: f64 = text.parse().ok()?;
    let duration = Duration::try_from_secs_f64(seconds).ok()?;
    (!duration.is_zero()).then_some(duration)
}

/// 標準出力・標準エラーを `create_stdio` と同じ順で作る。ディレクトリなら起動の失敗の例外を返す。
/// 起動の前に閉じていた fd は、Rust の起動処理が `/dev/null` で開き直したものをそのまま使う(2026-11-12 08:55 の決定)。
fn open_stream(fd: i32, unbuffered: bool) -> Result<Stream, Exception> {
    match os::fstat_std(fd) {
        Ok(meta) if meta.kind == os::Kind::Directory => Err(Exception::new(
            oserror::exception_type(EISDIR),
            format!("[Errno {EISDIR}] {}: {fd}", strerror(EISDIR)),
        )),
        Ok(meta) => Ok(Stream::new(
            fd,
            unbuffered,
            os::isatty_std(fd),
            meta.blksize,
        )),
        Err(_) => Ok(Stream::new(fd, unbuffered, os::isatty_std(fd), 0)),
    }
}

/// 控えの無い呼出しの診断(呼出元の誤り)。
pub const NOT_CAPTURED: &str = "R4J の入口: main の前の控えが無い。\
    呼出元の実行物に dev_workflow_platform::check_links::capture_before_main を main の前に呼ぶ static を置く";

/// 旧版を `python3 issue-body.py <引数…>` で起動したときと同じ動作をして、終了値を返す。
/// SIGINT で中断したときは、自分へ SIGINT を送って終わる(終わらなければ 130)。
///
/// # Panics
/// main の前の控え(`capture_before_main`)が無いときは、何も書かずに panic する(呼出元の誤り)。
pub fn run(args: &[OsString]) -> ExitCode {
    run_with_limits(args, Limits::PRODUCT)
}

/// [`run`] と同じ。gh と `ssh -G` の時間の上限だけを `limits` にする(検査の入口だけが使う)。
pub fn run_with_limits(args: &[OsString], limits: Limits) -> ExitCode {
    assert!(os::captured_before_main(), "{NOT_CAPTURED}");
    // 旧 Python は SIGPIPE を無視にする前の診断を、親から受け継いだ扱いのまま書く。
    os::restore_start_sigpipe();
    // PEP 538 の地域設定の強制(preconfig。PYTHONHASHSEED の確かめより前)。
    let coerced = coerce::at_start();
    let config = startup::Config::from_env();
    if !startup::hash_seed_valid(config.hash_seed.as_deref()) {
        display::fatal(
            Stage::Preinitialized,
            "config_init_hash_seed",
            "PYTHONHASHSEED must be \"random\" or an integer in range [0; 4294967295]",
            None,
        );
        return ExitCode::RUNTIME;
    }
    if !startup::int_max_str_digits_valid(config.int_max_str_digits.as_deref()) {
        display::fatal(
            Stage::Preinitialized,
            "config_init_int_max_str_digits",
            "PYTHONINTMAXSTRDIGITS: invalid limit; must be >= 640 or 0 for unlimited.",
            None,
        );
        return ExitCode::RUNTIME;
    }
    let int_max_digits = match config.int_max_str_digits.as_deref() {
        None => 4300,
        Some(text) => startup::str_to_int(text).map_or(4300, |value| value as u64),
    };
    // _PySignal_Init: SIGPIPE と SIGXFSZ を無視にし、SIGINT が既定なら捕まえる。
    os::ignore_sigpipe_and_sigxfsz();
    os::install_sigint();
    // init_sys_streams: 標準入力がディレクトリか → stdin・stdout・stderr の順に作る。
    if os::fstat_std(0).is_ok_and(|meta| meta.kind == os::Kind::Directory) {
        display::fatal(
            Stage::CoreInitialized,
            "init_sys_streams",
            "<stdin> is a directory, cannot continue",
            None,
        );
        return ExitCode::RUNTIME;
    }
    let unbuffered = config.unbuffered();
    let streams = open_stream(1, unbuffered)
        .and_then(|stdout| open_stream(2, unbuffered).map(|stderr| (stdout, stderr)));
    let (stdout, stderr) = match streams {
        Ok(streams) => streams,
        Err(exception) => {
            display::fatal(
                Stage::CoreInitialized,
                "init_sys_streams",
                "can't initialize sys standard streams",
                Some(exception),
            );
            return ExitCode::RUNTIME;
        }
    };
    let mut py = Py {
        stdout: Some(stdout),
        stderr: Some(stderr),
        err: None,
    };
    // emit_stderr_warning_for_legacy_locale(標準入出力を作った後、本処理の前)。
    if coerced.warn_c_locale {
        coerce::warn_c_locale(&mut py);
    }
    let width = args::terminal_columns(
        std::env::var_os("COLUMNS").as_deref().map(|v| v.as_bytes()),
        int_max_digits,
        stdout_terminal_columns(),
    ) - 2;
    let settings = legacy::Settings {
        doc: config.doc(),
        int_max_digits,
        width,
        limits,
    };
    let argv: Vec<Vec<u8>> = args.iter().cloned().map(OsStringExt::into_vec).collect();
    let outcome = legacy::main(&mut py, &argv, settings);
    ExitCode::new(finish(&mut py, outcome))
}

/// `os.get_terminal_size(sys.__stdout__.fileno()).columns`(取れなければ None)。
fn stdout_terminal_columns() -> Option<u16> {
    use std::os::fd::AsFd;
    dev_workflow_platform::r4g::fs::terminal_columns(std::io::stdout().as_fd()).ok()
}

/// 本処理の後の順(`_PyRun_SimpleFileObject` の flush_io → 呼出履歴 → `Py_FinalizeEx` → `exit_sigint`)。
fn finish(py: &mut Py, outcome: Result<u8, Raised>) -> u8 {
    py.flush_io();
    let (code, interrupted) = match outcome {
        Ok(code) => (code, false),
        Err(raised) => {
            display::display(py, &raised.0);
            (1, raised.is_interrupt())
        }
    };
    let flushed = display::flush_std_files(py);
    os::finish_sigint();
    py.close_all();
    let code = if flushed { code } else { 120 };
    if interrupted {
        return os::exit_by_sigint();
    }
    code
}
