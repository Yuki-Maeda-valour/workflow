//! R4N(#546)の専用の処理。旧版 ship-task/scripts/publish-guard.py と同じ結果を返す部品を集める。
//! 製品 CLI の登録表(commands/mod.rs)には接続しない(未登録・未配布)。検査入口 `examples/publish_guard_contract.rs`
//! だけが `#[path]` で読み込む。
//!
//! - 入口 `run`: 生の引数を受けて、旧 Python の起動・本処理・終了の処理を同じ順で行い、終了値を返す。製品の時間の上限
//!   (git と gh と確かめの子は 30 秒、`ssh -G` と設定の確認値の git は 10 秒)を使い、検査用の環境変数を読まない。
//! - 入口 `run_with_limits`: 検査入口が `R4N_TEST_LIMITS` を受けたときだけ使う。短い上限を渡す。
//! - 起動・出力・例外の表示は R4U(#480)の部品を使う。`startup.rs`・`oserror.rs` は `#[path]` で読み込む。
//!   `pyio.rs` は R4U の `check_links/pyio.rs` の写しで、`raw_write` の `os::write` の 1 か所だけを、検査入口が当てる
//!   故障の包み(`fault::write`。規則が無ければ platform の `check_links::write` をそのまま呼ぶ)へ替えた。
//!   原本の `os::write` は platform の `check_links::write` へ固定で向き、差し替えの口が無く、Linux の CI の検査入口は
//!   musl の静的な実行物で共有ライブラリの差し込みも効かないため(2026-11-27 の管理担当の判断。設計の「参考実装」の
//!   「`#[path]` で読み込む」とは読み込み方だけが違う)。写しが原本とずれないことは単体検査が確かめる。
//! - `traceback.rs`・`display.rs` は旧版の段の表が違うので、同じ形の部品をここに作った(`display.rs` の書込みも包みを通す)。
//! - 子は platform の `publish_guard::run`(旧 `subprocess.run` の写し)で起動する(`child.rs`)。
//! - 単位 3 までで、`publish` のうち `local_checked_sha` と、送る前の確かめ(確かめの子による origin の判定と
//!   設定の確認値・push URL の確認値)までを作る(`publish.rs`)。確かめの子は自分の実行物で、入口は `helper.rs`、
//!   手順は `origin.rs`・`digest.rs`(R4B の写し)。その後の段へ入ると、標準エラーに `R4N の未実装の段: <段の名前>`
//!   と改行を出して終了 99 にする(単位 5 で無くす)。
#![forbid(unsafe_code)]

pub mod args;
pub mod child;
pub mod digest;
pub mod display;
pub mod fault;
pub mod help;
pub mod helper;
pub mod legacy;
pub mod locale;
pub mod origin;
pub mod publish;
// `Py::print`(旧版の `print()` を標準出力へ)は、単位 4・5 の `PUSH_ONLY` と URL の出力で使う。写しは原本と字面を同じに保つので、
// ここで許す。
#[allow(dead_code)]
pub mod pyio;
pub mod text;
pub mod traceback;

#[path = "../check_links/oserror.rs"]
pub mod oserror;
#[path = "../check_links/startup.rs"]
pub mod startup;

pub mod pyjson;

// R4B の子の argparse の判定(`args::parse`)・`SAFE_GIT`・JSON の字面・Python の `splitlines` を、確かめの子が使う。
// 使わない関数(std の `Command` で子を起動する `git`・`capture` など)のために警告を許す。
#[allow(dead_code, unused_imports)]
#[path = "../r4b_support/mod.rs"]
mod r4b_support;

use dev_workflow_core::ExitCode;
use dev_workflow_platform::check_links as os;
use dev_workflow_platform::r4g::process::PythonEnviron;
use pyio::{Py, Stream};
use std::ffi::OsString;
use std::os::unix::ffi::OsStringExt;
use std::sync::OnceLock;
use std::time::Duration;
use traceback::{Exception, Raised};

/// Python 3.10 の repr(str)。引数は surrogateescape で符号化したバイト列(`oserror.rs` が使う)。
pub fn repr(raw: &[u8]) -> String {
    text::to_string(&pyjson::chars::repr(&pyjson::chars::from_os_bytes(raw)))
}

/// OS エラーの文。Linux は glibc の固定表(配布物の musl の文を使わない)、Mac は OS の文。
pub fn strerror(errno: i32) -> String {
    if cfg!(target_os = "macos") {
        os::os_strerror(errno)
    } else {
        oserror::glibc_strerror(errno)
    }
}

/// 時間の上限(旧版の `GIT_TIMEOUT`・`GH_TIMEOUT`・`origin-repo.py` の `SSH_TIMEOUT`・`git-config-digest.py` の `GIT_TIMEOUT`)。
/// 単位 2〜5 の子の起動が読む。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Limits {
    pub git: Duration,
    pub gh: Duration,
    pub ssh: Duration,
    pub digest_git: Duration,
}

impl Limits {
    /// 製品の上限(publish-guard.py:24-25・origin-repo.py:20・git-config-digest.py:20)。
    pub const PRODUCT: Self = Self {
        git: Duration::from_secs(30),
        gh: Duration::from_secs(30),
        ssh: Duration::from_secs(10),
        digest_git: Duration::from_secs(10),
    };

    /// `R4N_TEST_LIMITS` の値を読む(検査入口だけが呼ぶ)。形・範囲が違えば None。
    ///
    /// 形は `<git の秒>,<gh の秒>,<ssh の秒>,<設定の確認値の git の秒>`。各秒は `(0|[1-9][0-9]*)(\.[0-9]{1,3})?` に
    /// 一致する 0 より大きい数で、製品の上限より短いこと。変換は `Duration::try_from_secs_f64`(失敗も None)。
    pub fn parse_test(value: &[u8]) -> Option<Self> {
        let fields: Vec<&[u8]> = value.split(|&byte| byte == b',').collect();
        let [git, gh, ssh, digest_git] = fields.as_slice() else {
            return None;
        };
        Some(Self {
            git: test_seconds(git, Self::PRODUCT.git)?,
            gh: test_seconds(gh, Self::PRODUCT.gh)?,
            ssh: test_seconds(ssh, Self::PRODUCT.ssh)?,
            digest_git: test_seconds(digest_git, Self::PRODUCT.digest_git)?,
        })
    }

    /// 確かめの子へ渡す後の 2 つの秒。
    pub fn child(self) -> helper::ChildLimits {
        helper::ChildLimits {
            ssh: self.ssh,
            digest_git: self.digest_git,
        }
    }
}

/// 検査の上限の 1 つの秒(`(0|[1-9][0-9]*)(\.[0-9]{1,3})?` に一致する 0 より大きい数で、製品の上限より短いこと)。
fn test_seconds(field: &[u8], product: Duration) -> Option<Duration> {
    let text = std::str::from_utf8(field).ok()?;
    let (whole, fraction) = match text.split_once('.') {
        Some((whole, fraction)) => (whole, Some(fraction)),
        None => (text, None),
    };
    let whole_ok = whole == "0"
        || (!whole.is_empty()
            && whole.bytes().all(|byte| byte.is_ascii_digit())
            && !whole.starts_with('0'));
    let fraction_ok = fraction.is_none_or(|fraction| {
        (1..=3).contains(&fraction.len()) && fraction.bytes().all(|byte| byte.is_ascii_digit())
    });
    if !whole_ok || !fraction_ok {
        return None;
    }
    let number: f64 = text.parse().ok()?;
    if !(number > 0.0 && number < product.as_secs_f64()) {
        return None;
    }
    Duration::try_from_secs_f64(number).ok()
}

/// `R4N_TEST_LIMITS` の誤りの 1 行(改行を含まない)。検査入口が標準エラーへ出して終了 2 にする。
pub const TEST_LIMITS_MESSAGE: &str = "R4N_TEST_LIMITS は git の秒,gh の秒,ssh の秒,設定の確認値の git の秒 の形で書く。秒は小数点以下 3 桁までの正の数(整数の部分に余分な 0 を付けない)で、git と gh は 30 秒未満、ssh と設定の確認値の git は 10 秒未満";

/// 検査入口だけが渡す物(製品の入口は渡さない)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TestHooks {
    /// `R4N_FAULT` の規則。
    pub faults: Vec<fault::Rule>,
    /// `os.environ` の写しから消す名前(検査入口が読んだ `R4N_TEST_LIMITS`・`R4N_FAULT`)。プロセスの環境は書き換えない。
    pub scrub: Vec<Vec<u8>>,
}

static HOOKS: OnceLock<TestHooks> = OnceLock::new();

/// 検査入口が、`run`・`run_with_limits` の前に 1 回だけ呼ぶ。2 回目は何もせず偽を返す。
pub fn install_test_hooks(hooks: TestHooks) -> bool {
    fault::install(hooks.faults.clone());
    HOOKS.set(hooks).is_ok()
}

/// 控えの無い呼出しの診断(呼出元の誤り)。
pub const NOT_CAPTURED: &str = "R4N の入口: main の前の控えが無い。\
    呼出元の実行物に dev_workflow_platform::check_links::capture_before_main を main の前に呼ぶ static を置く";

/// 旧版を `python3 publish-guard.py <引数…>` で起動したときと同じ動作をして、終了値を返す(製品の上限)。
///
/// # Panics
/// main の前の控え(`capture_before_main`)が無いときは、何も書かずに panic する(呼出元の誤り)。
pub fn run(args: &[OsString]) -> ExitCode {
    run_inner(args, Limits::PRODUCT, None)
}

/// `run` と同じ。子の時間の上限だけを `limits` にする(検査入口が `R4N_TEST_LIMITS` を受けたときだけ使う)。
/// 確かめの子へは、後の 2 つの秒を `R4N_TEST_CHILD_LIMITS` で渡す(確かめの子の検査用の入口が読む)。
///
/// # Panics
/// main の前の控え(`capture_before_main`)が無いときは、何も書かずに panic する(呼出元の誤り)。
pub fn run_with_limits(args: &[OsString], limits: Limits) -> ExitCode {
    run_inner(args, limits, Some(limits.child()))
}

fn run_inner(
    args: &[OsString],
    limits: Limits,
    child_limits: Option<helper::ChildLimits>,
) -> ExitCode {
    assert!(os::captured_before_main(), "{NOT_CAPTURED}");
    // 確かめの子として起動する自分の実行物のパスは、起動した直後(子を起動する前)に決めて持つ。
    let executable = dev_workflow_platform::adopt_candidate::own_executable_path().ok();
    // 旧 Python は SIGPIPE を無視にする前(起動の判定)の診断を、親から受け継いだ扱いのまま書く。
    os::restore_start_sigpipe();
    let config = startup::Config::from_env();
    // 地域設定の強制(PEP 538。`_PyPreConfig_Write` の `_Py_CoerceLegacyLocale`)は、起動の判定の前に行う。
    let coercion = locale::coerce();
    if !startup::hash_seed_valid(config.hash_seed.as_deref()) {
        display::fatal(
            display::Stage::Preinitialized,
            "config_init_hash_seed",
            "PYTHONHASHSEED must be \"random\" or an integer in range [0; 4294967295]",
            None,
        );
        return ExitCode::RUNTIME;
    }
    if !startup::int_max_str_digits_valid(config.int_max_str_digits.as_deref()) {
        display::fatal(
            display::Stage::Preinitialized,
            "config_init_int_max_str_digits",
            "PYTHONINTMAXSTRDIGITS: invalid limit; must be >= 640 or 0 for unlimited.",
            None,
        );
        return ExitCode::RUNTIME;
    }
    // _PySignal_Init: SIGPIPE と SIGXFSZ を無視にし、SIGINT が既定なら捕まえる。
    os::ignore_sigpipe_and_sigxfsz();
    os::install_sigint();
    // init_sys_streams: 標準入力がディレクトリか → stdout・stderr の順に作る。
    // 起動の時点で閉じていた fd 0〜2 は、Rust の標準の初期化が開いた /dev/null のまま使う(2026-11-12 08:55 の決定)。
    if os::fstat_std(0).is_ok_and(|meta| meta.kind == os::Kind::Directory) {
        display::fatal(
            display::Stage::CoreInitialized,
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
                display::Stage::CoreInitialized,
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
    // init_interp_main の、LC_CTYPE が C のままの警告(sys.stderr へ書く)。
    locale::warn_after_streams(&mut py, &coercion);
    // os.environ(起動の後の環境。地域設定の強制で書き換えた LC_CTYPE を含む)。検査入口が読んだ名前は写しから消す。
    let mut environ = PythonEnviron::from_process();
    if let Some(hooks) = HOOKS.get() {
        for name in &hooks.scrub {
            environ.remove(name);
        }
    }
    let context = legacy::Context {
        environ,
        int_max_str_digits: int_max_str_digits(config.int_max_str_digits.as_deref()),
        doc: config.doc(),
        limits,
        child_limits,
        executable,
    };
    let argv: Vec<Vec<u8>> = args.iter().cloned().map(OsString::into_vec).collect();
    let outcome = legacy::main(&mut py, &context, &argv);
    ExitCode::new(finish(&mut py, outcome))
}

/// `sys.flags.int_max_str_digits`(起動の判定を通った値。無ければ既定の 4300、0 は上限なし)。
fn int_max_str_digits(value: Option<&[u8]>) -> usize {
    value
        .and_then(startup::str_to_int)
        .and_then(|number| usize::try_from(number).ok())
        .unwrap_or(4300)
}

/// 標準入出力の 1 つを `create_stdio` と同じ順で確かめる。ディレクトリなら起動の失敗の例外を返す。
fn open_stream(fd: i32, unbuffered: bool) -> Result<Stream, Exception> {
    match os::fstat_std(fd) {
        // FileIO(fd) の EISDIR。ファイル名は fd の番号(int の repr)。
        Ok(meta) if meta.kind == os::Kind::Directory => Err(Exception {
            type_name: oserror::exception_type(EISDIR),
            value: format!("[Errno {EISDIR}] {}: {fd}", strerror(EISDIR)),
        }),
        Ok(meta) => Ok(Stream::new(
            fd,
            unbuffered,
            os::isatty_std(fd),
            meta.blksize,
        )),
        Err(_) => Ok(Stream::new(fd, unbuffered, os::isatty_std(fd), 0)),
    }
}

const EISDIR: i32 = 21;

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

#[cfg(test)]
mod tests;
