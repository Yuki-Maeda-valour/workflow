//! R4L: `loop-startup.py`(Git を起動せず、起動先と状態の置き場を解決する)の Rust 版。開発用ソースで、製品の登録表にはつなげない。
//!
//! 製品へつなぐのは配布の段階 D4。今は、検査専用の入口 `examples/loop_startup_contract.rs` だけがこのモジュールを `#[path]` で取り込む。
//! 旧版との差は、全コマンド共通の決定と、Issue #547 の「R4L だけの決定」で認めたものだけにする。
//!
//! # 構成
//!
//! | ファイル | 受け持ち | 旧版の行 |
//! |---|---|---|
//! | `args.rs` | argparse(引数・help・usage・端末の幅) | LS:303-311 |
//! | `observe.rs` | `Observation`(1 段ずつ開く・刻み・期限・`check`) | LS:18-20,35-116 |
//! | `resolve.rs` | `pointer_path`・`kind`・`lock_is_held`・`binding_path`・`read_binding`・`stamp`・`held_entry`・`resolve`・`bind` | LS:119-300 |
//! | `runtime.rs` | `main` の振り分け・終わりの順・本物の標準入出力 | LS:303-336 |
//! | `pathops.rs` | `os.path` の再現と再帰の深さ(`RecursionError` の境目) | (標準ライブラリ) |
//! | `system.rs` | `os`・`fcntl`・`time` の呼出し 1 回ずつの層 | (標準ライブラリ) |
//! | `error.rs` | 例外・呼出履歴・連鎖の書き出し | (標準ライブラリ) |
//! | `early.rs` | `main` の前の警告の書き直しと、残った `SIGINT` の後始末。設定の失敗の診断の書き出し | (処理系) |
//! | `marks.rs` | 届いた `SIGINT` の印を、立った時(`write` の前・間)で分けて持つ | (処理系) |
//! | `stream.rs` | `sys.stdout`・`sys.stderr` の書き方(待たずに書くパイプの `EAGAIN` を含む) | (標準ライブラリ) |
//! | `finalize.rs` | 終了の処理の書き出し | (処理系) |
//! | `jsonmap.rs` | `json` の誤りから呼出履歴のフレームへの対応表 | (標準ライブラリ) |
//! | `sources.rs` | 呼出履歴のソースの行(`gen_sources.py` が旧版と本家 3.10.11 からコピーする) | — |
//! | `faults.rs` | 検査専用の故障と差し替え(example だけが渡す) | — |
//!
//! 旧版の各行と Rust の関数の対応は、[`CORRESPONDENCE`] にある(単体テストが旧版の行と照らす)。
pub mod args;
pub mod early;
pub mod error;
pub mod faults;
pub mod finalize;
pub mod jsonmap;
pub mod marks;
pub mod observe;
pub mod pathops;
pub mod resolve;
pub mod runtime;
pub mod sources;
pub mod stream;
pub mod system;
#[cfg(test)]
mod test_support;

use crate::r4g_support::python_io::Raw;
use crate::r4g_support::python_startup as startup_py;
use crate::r4g_support::{Clock, MonotonicClock};
use dev_workflow_platform::r4g::{fs, process};
use std::ffi::OsString;
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;
use stream::PythonStdio;

/// 旧版の各行(`loop-startup.py`)と Rust の関数の対応(LS の行の範囲・LS の先頭行の始まり・Rust の関数)。
/// 単体テストと文書だけが使う(本体の流れは使わない)。
#[allow(dead_code)]
pub const CORRESPONDENCE: &[(u32, u32, &str, &str)] = &[
    (
        18,
        20,
        "MAX_POINTER = 65536",
        "observe::MAX_POINTER・MAX_COMPONENTS・dir_flags",
    ),
    (
        23,
        24,
        "class Stop(RuntimeError):",
        "error::Exc::stop(class Stop)",
    ),
    (27, 28, "def identity(st):", "observe::identity"),
    (31, 32, "def version(st):", "observe::version"),
    (35, 41, "class Observation:", "observe::Observation::new"),
    (43, 46, "def tick(self):", "observe::Observation::tick"),
    (48, 50, "def close(self):", "observe::Observation::close"),
    (
        52,
        75,
        "def directory(self, path, missing=False):",
        "observe::Observation::directory",
    ),
    (
        77,
        84,
        "def entry(self, parent, name):",
        "observe::Observation::entry",
    ),
    (
        86,
        104,
        "def pointer(self, parent, name, before):",
        "observe::Observation::pointer",
    ),
    (106, 116, "def check(self):", "observe::Observation::check"),
    (
        119,
        128,
        "def pointer_path(raw, base, prefix=b\"\"):",
        "resolve::pointer_path",
    ),
    (131, 138, "def kind(st):", "resolve::kind"),
    (
        141,
        157,
        "def lock_is_held(parent, item):",
        "resolve::lock_is_held",
    ),
    (
        160,
        161,
        "def binding_path(input_path, state_base):",
        "resolve::binding_path",
    ),
    (
        164,
        180,
        "def read_binding(observation, path):",
        "resolve::read_binding",
    ),
    (183, 186, "def stamp(st):", "resolve::stamp"),
    (
        189,
        193,
        "def held_entry(held, name, st):",
        "resolve::held_entry",
    ),
    (
        196,
        266,
        "def resolve(repo, state_base):",
        "resolve::resolve・resolve_body",
    ),
    (
        269,
        300,
        "def bind(repo, state_base, expected=None):",
        "resolve::bind・bind_body",
    ),
    (
        303,
        332,
        "def main():",
        "args::parse・runtime::python_main・error_line",
    ),
    (
        335,
        336,
        "if __name__ == \"__main__\":",
        "runtime::finish(sys.exit(main()) の終わり)",
    ),
];

/// 検査専用の差し込み(example だけが渡す。本体の公開の入口 [`main`] は受け付けない)。
#[derive(Default)]
pub struct TestHooks {
    /// 台本の時計(決めた時刻を順に返す)。
    pub clock: Option<Vec<f64>>,
    /// 故障と差し替えの規則。
    pub faults: Option<faults::Plan>,
    /// 時計を読んだ回数を書き込むファイル(終了時)。
    pub clock_log: Option<std::path::PathBuf>,
    /// `strace` の注入の回数(スレッドごとに数える)が、主スレッドと本体のスレッドで重ならないようにする、動きに影響しない系呼出しの数。
    /// 主スレッドと本体のスレッドのそれぞれが、`mmap`・`munmap`・`rt_sigaction`(読むだけ)を、この回数だけ先に行う(`shift_call_counts`)。
    pub padding: Padding,
}

/// 検査専用の、回数をずらす系呼出しの数(スレッドごと)。
#[derive(Clone, Copy, Default)]
pub struct Padding {
    pub main: usize,
    pub body: usize,
}

/// 旧スクリプトの `python3 loop-startup.py <args>`。本体の公開の入口は、実時間の時計と本物のファイルだけを使う。
pub fn main(args: &[OsString]) -> u8 {
    run_process(args, TestHooks::default())
}

/// 検査専用の入口(example だけが使う)。台本の時計と、故障・差し替えを渡せる。
pub fn main_with_hooks(args: &[OsString], hooks: TestHooks) -> u8 {
    run_process(args, hooks)
}

/// 起動の時点の環境(`environ` の順)。`=` の前が名前。
fn environ_of(entries: &[Vec<u8>]) -> Vec<(Vec<u8>, Vec<u8>)> {
    entries
        .iter()
        .filter_map(|entry| {
            let index = entry.iter().position(|byte| *byte == b'=')?;
            Some((entry[..index].to_vec(), entry[index + 1..].to_vec()))
        })
        .collect()
}

/// `_Py_GetEnv`(空の値は無いとみなす。同じ名前は最初の値)。
fn env_get<'a>(environ: &'a [(Vec<u8>, Vec<u8>)], name: &[u8]) -> Option<&'a [u8]> {
    environ
        .iter()
        .find(|(key, _)| key == name)
        .map(|(_, value)| value.as_slice())
        .filter(|value| !value.is_empty())
}

/// Cの `strtol(text, &end, 10)` が全体を読み、`int` に収まる値(`_Py_str_to_int`)。
fn str_to_int(text: &[u8]) -> Option<i32> {
    let mut index = 0;
    while index < text.len() && matches!(text[index], b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r') {
        index += 1;
    }
    let mut negative = false;
    if index < text.len() && (text[index] == b'+' || text[index] == b'-') {
        negative = text[index] == b'-';
        index += 1;
    }
    let start = index;
    let mut value: i128 = 0;
    while index < text.len() && text[index].is_ascii_digit() {
        value = (value * 10 + i128::from(text[index] - b'0')).min(i128::from(i64::MAX) + 1);
        index += 1;
    }
    if index == start || index != text.len() {
        return None;
    }
    i32::try_from(if negative { -value } else { value }).ok()
}

/// `_Py_get_env_flag`(`PYTHONOPTIMIZE`): 整数として読めないか負なら 1、ほかはその値(空・未設定は 0)。
/// R4G の `python_startup` の同じ名前の関数は非公開で、`PYTHONUNBUFFERED` 専用なので、この単位にコピーした。
fn optimize_level(environ: &[(Vec<u8>, Vec<u8>)]) -> i32 {
    match env_get(environ, b"PYTHONOPTIMIZE") {
        None => 0,
        Some(value) => match str_to_int(value) {
            Some(number) if number >= 0 => number,
            _ => 1,
        },
    }
}

/// 起動の時点の fd 2 へ直接書く(旧 Python の C の `stderr`。溜めない)。失敗は表に出さず、全部を書けたかだけを返す。
/// `EINTR` でも呼び直さず、`SIGINT` の印にも触れない(C の `fputs` と同じ)。
fn raw_stderr(bytes: &[u8]) -> bool {
    early::c_write(bytes, &mut |rest| {
        marks::around_write(|| fs::write(std::io::stderr().as_fd(), rest, &mut || true))?.ok()
    })
}

/// 設定の段階の失敗の診断を、起動の時点の fd 2 へ書く(小片ごとの `write`。`EINTR` は呼び直す)。
fn raw_fatal(diagnostic: &[u8]) {
    early::fatal_error(diagnostic, &mut |bytes, interrupted| {
        fs::write(std::io::stderr().as_fd(), bytes, interrupted)
    });
}

/// 旧 Python は、`SIGPIPE` を無視にする前の診断(地域設定の警告と設定の段階の失敗の 2 か所だけ)を、受け継いだ扱いのまま書く
/// (既定なら、読む側の閉じたパイプで信号で終わる)。
/// Rust の標準ライブラリは `main` の前に無視へ変えるので、控えた扱いが無視でないときだけ既定へ戻して書き、書いた後に無視へ戻す。
///
/// 起動前の控えが無いとき(`startup_sigpipe()` が `None`。登録の無い実行ファイル)は、受け継いだ扱いが分からないので、
/// 無視でないものとして扱い、既定へ戻して書く(ふつうの利用者の起動は既定で受け継ぐため)。
/// 検査入口の example は登録を持つ。製品の `main.rs` は、S2E の控え(`s2e_record_startup_state!`)だけを持つ。D4 で製品へつなぐときは、
/// その控えを読む形にするか、R4L の登録を足すかを決める。どちらも入れないと、無視で受け継いだ起動が旧版と変わる。
fn with_inherited_sigpipe(write: impl FnOnce()) {
    use dev_workflow_platform::environment_guard as os;
    let restore =
        dev_workflow_platform::loop_startup::startup_sigpipe() != Some(os::Disposition::Ignore);
    if restore {
        let _ = os::signal_set_default(os::SIGPIPE);
    }
    write();
    if restore {
        let _ = os::ignore_signal(os::SIGPIPE);
    }
}

/// `Current thread` の値(実行ごとに変わる。比較では位置と形式だけを見る)。
fn thread_value() -> usize {
    dev_workflow_platform::loop_state::signal::current_thread()
}

/// 旧版の `python3 <script>` の起動から終了まで。
///
/// 仮想の呼出しの深さ(`RecursionError` の境目。リンクの連鎖の 993 段・JSON の入れ子の 993 段)を数える再帰は、
/// Rust の本物の再帰で動く。デバッグ版の枠は大きいので、主スレッドの既定の大きさでは足りない。
/// 仮想の深さで数えるのは変えず(Rust 自身のスタックの深さで決めない)、足りないスタックだけを、大きい別スレッドで補う。
fn run_process(args: &[OsString], hooks: TestHooks) -> u8 {
    use dev_workflow_platform::loop_startup as os;
    os::shift_call_counts(hooks.padding.main);
    // 本体のスレッドで`SIGINT`を受ける。CPython は単一スレッドなので、プロセスへ送られた`SIGINT`は本体の待つ系呼出し(パイプへの
    // `write`など)を`EINTR`で戻す。別スレッドで動かすと、`join`で待つ主スレッドへ届きうるので、主スレッドで止め
    // (作るスレッドが止めを受け継ぐ)、本体のスレッドの先頭で、起動時に受け継いだマスクへ戻す。
    let inherited = os::block_interrupt_in_this_thread();
    let restore = move || {
        if let Some(mask) = &inherited {
            os::restore_signal_mask_in_this_thread(mask);
        }
    };
    // 別スレッドを作れない環境(仮想メモリの上限など)では、今のスレッドで動かす。
    let hooks = std::sync::Arc::new(std::sync::Mutex::new(Some(hooks)));
    let owned = args.to_vec();
    let for_thread = std::sync::Arc::clone(&hooks);
    let spawned = std::thread::Builder::new()
        .name("loop-startup".to_owned())
        .stack_size(STACK_BYTES)
        .spawn(move || {
            restore();
            let hooks = for_thread.lock().ok().and_then(|mut slot| slot.take())?;
            Some(run_process_inner(&owned, hooks))
        });
    let code = match spawned.map(std::thread::JoinHandle::join) {
        Ok(Ok(Some(code))) => code,
        Ok(Ok(None) | Err(_)) => 1,
        Err(_) => {
            restore();
            match hooks.lock().ok().and_then(|mut slot| slot.take()) {
                Some(hooks) => run_process_inner(args, hooks),
                None => 1,
            }
        }
    };
    // 本体のスレッドが終わってから今までに届いた`SIGINT`は、主スレッドの保留になっている。旧版は、`SIGINT`を既定に戻した後に
    // 届けば信号で終わるので、受け継いだマスクへ戻して届かせる(受け継いだマスクが止めていれば、止まったまま終わる)。
    restore();
    code
}

/// 本体を動かすスレッドのスタックの大きさ(予約するだけで、使った分だけ確保される)。
const STACK_BYTES: usize = 128 * 1024 * 1024;

fn run_process_inner(args: &[OsString], hooks: TestHooks) -> u8 {
    dev_workflow_platform::loop_startup::shift_call_counts(hooks.padding.body);
    // 旧 Python の起動の順: 地域設定の強制の警告・環境の設定・信号・標準入出力・C のままの警告。
    let states = startup_py::standard_states();
    let entries = process::environ_entries();
    let environ = environ_of(&entries);
    let coercion = startup_py::coercion(&environ);
    if let startup_py::Coercion::Coerce { warn: true } = coercion
        && let Some(warning) = startup_py::coercion_warning(&coercion)
    {
        // この警告だけは `fprintf` で書く(`Python/pylifecycle.c` の `_coerce_default_locale_settings`)。ほかの C の `stderr` への文は `fputs`。
        with_inherited_sigpipe(|| {
            early::c_printf(warning.as_bytes(), early::PRINTF_STAGE, &mut raw_stderr);
        });
    }
    let config = match startup_py::config(&environ) {
        Ok(config) => config,
        Err(failure) => {
            with_inherited_sigpipe(|| raw_fatal(&failure.diagnostic(thread_value())));
            return 1;
        }
    };
    // SIGXFSZ を無視にし、受け継いだ SIGINT が既定のときだけ自分の処理へ替える(R4L 専用の信号の処理。S2L の部品は使わない)。
    let _ = dev_workflow_platform::loop_startup::signal::startup();
    let raws: [Box<dyn Raw>; 2] = [
        Box::new(marks::Watched(runtime::StdRaw { fd: 1 })),
        Box::new(marks::Watched(runtime::StdRaw { fd: 2 })),
    ];
    let mut stdio: PythonStdio = match stream::stdio(config, states, raws) {
        Ok(stdio) => stdio,
        Err(failure) => {
            // 旧 Python は `_PySignal_Init` で `SIGPIPE` を無視にした後に `init_sys_streams` を呼ぶので、
            // この診断は無視のまま書く(読み手のいないパイプでも信号で終わらない)。
            raw_fatal(&failure.diagnostic(thread_value()));
            return 1;
        }
    };
    // 起動の後の、LC_CTYPE が C のままの警告(sys.stderr へ書く)。書き出しが失敗したら(溜める形では、書いた後の確かめの
    // `KeyboardInterrupt` も)、同じ文を fd 2 へ直接もう 1 度書く。それでもその書き出しの間に立って残った `SIGINT` の印は、
    // 旧スクリプトを動かす前の確かめで `KeyboardInterrupt` になり、書いてから続ける(か、終了コード 1 で終わる)。
    let warning = match coercion {
        startup_py::Coercion::None { warn: true } => startup_py::coercion_warning(&coercion),
        _ => None,
    };
    let mut c_stderr = |text: &[u8]| {
        raw_stderr(text);
    };
    if let Some(code) = early::before_script(&mut stdio.stderr, &mut c_stderr, warning.as_deref()) {
        return finalize::finalize(&mut stdio, u8::try_from(code).unwrap_or(1));
    }
    let settings = runtime::Settings {
        max_str_digits: config.int_max_str_digits,
        columns: env_get(&environ, b"COLUMNS").map(<[u8]>::to_vec),
        lines: env_get(&environ, b"LINES").map(<[u8]>::to_vec),
        optimize: optimize_level(&environ),
    };
    let argv: Vec<Vec<u8>> = args.iter().map(|arg| arg.as_bytes().to_vec()).collect();
    let clock: Box<dyn Clock> = match hooks.clock {
        Some(values) => Box::new(
            crate::r4g_support::ScriptedClock::new(values)
                .expect("台本の時計は空でなく有限の値だけ"),
        ),
        None => Box::new(MonotonicClock::default()),
    };
    let real = system::RealSystem::new(clock);
    let mut terminal = || dev_workflow_platform::r4b_process::stdout_columns();
    let result = if hooks.faults.is_some() || hooks.clock_log.is_some() {
        let mut faulty = faults::FaultSystem::new(real, hooks.faults.unwrap_or_default());
        let result = runtime::python_main(&argv, &settings, &mut terminal, &mut faulty, &mut stdio);
        if let Some(path) = &hooks.clock_log {
            let _ = std::fs::write(
                path,
                format!("{} {}\n", faulty.clock_reads(), faulty.fired()),
            );
        }
        result
    } else {
        let mut real = real;
        runtime::python_main(&argv, &settings, &mut terminal, &mut real, &mut stdio)
    };
    match runtime::finish(result, &mut stdio) {
        runtime::End::Exit(code) => code,
        runtime::End::Interrupt => dev_workflow_platform::loop_startup::signal::exit_by_interrupt(),
    }
}

#[cfg(test)]
mod tests;
