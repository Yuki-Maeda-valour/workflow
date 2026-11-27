//! 地域設定の強制(PEP 538)と、その 2 つの警告(`PYTHONCOERCECLOCALE=warn`)。
//!
//! - 判定と文は、R4G の `r4g_support/python_startup.rs` の `coercion`・`coercion_warning` を写した(環境変数だけで
//!   決まる場合の再現。2026-11-12 08:55 の決定)。入っている地域設定で決まる場合(`LANG` が C でない名前など)は、
//!   書き換えも警告もしない(差として記録する)。
//! - 書き換えは main の `platform::restore_taskmd::coerce_c_locale`(プロセスの環境の `LC_CTYPE`)が行う。
//!   書き換えの警告の名前は、`coerce_c_locale` が書いた値で組む。書き換えられなかったときは C のままの扱いにする。
//! - 書き換えの警告は、旧 Python が C の `fprintf(stderr, …)` で fd 2 へ直接書く(起動の判定より前)。glibc の stdio の
//!   書込みは差し込みの共有ライブラリを通らないので、Rust も故障の包みを通さずに書く。
//! - C のままの警告は、標準入出力を作った後に sys.stderr へ書く(`init_interp_main` の `PySys_FormatStderr`)。
use super::pyio::{Py, Which};
use dev_workflow_platform::check_links as os;
use dev_workflow_platform::r4g::process::PythonEnviron;

/// 強制の判定の結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Coercion {
    /// 強制しない。`warn` なら、標準入出力を作った後に C のままである警告を出す。
    None { warn: bool },
    /// `LC_CTYPE` を書き換えた(値は書いた名前)。
    Coerced,
    /// 入っている地域設定で決まる(環境変数だけでは決まらない)。書き換えも警告もしない。
    DependsOnInstalledLocale,
}

/// 旧 Python の `_Py_GetEnv`(空の値は無いとみなす。同じ名前は最初の値)。
fn get<'a>(env: &'a PythonEnviron, name: &[u8]) -> Option<&'a [u8]> {
    env.get(name).filter(|value| !value.is_empty())
}

/// 旧 Python の `_Py_LegacyLocaleDetected` と `_Py_CoerceLegacyLocale` の、環境変数だけで決まる部分の判定
/// (R4G の `coercion` と同じ。Mac の `POSIX` は強制も警告もしない)。真の `Some(warn)` は強制を試すこと。
fn decide(env: &PythonEnviron) -> Result<bool, Coercion> {
    let setting = get(env, b"PYTHONCOERCECLOCALE");
    if setting == Some(b"0".as_slice()) {
        return Err(Coercion::None { warn: false });
    }
    let warn = setting == Some(b"warn".as_slice());
    let linux = cfg!(target_os = "linux");
    let is_c = |name: &[u8]| name == b"C" || (linux && name == b"POSIX");
    let posix_kept = |name: &[u8]| !linux && name == b"POSIX";
    if let Some(all) = get(env, b"LC_ALL") {
        return Err(match (warn, is_c(all)) {
            (false, _) => Coercion::None { warn: false },
            (true, true) => Coercion::None { warn: true },
            (true, false) if posix_kept(all) => Coercion::None { warn: false },
            (true, false) => Coercion::DependsOnInstalledLocale,
        });
    }
    match get(env, b"LC_CTYPE").or_else(|| get(env, b"LANG")) {
        Some(name) if posix_kept(name) => Err(Coercion::None { warn: false }),
        Some(name) if !is_c(name) => Err(Coercion::DependsOnInstalledLocale),
        _ => Ok(warn),
    }
}

/// 起動の判定より前に呼ぶ。強制を試し、`warn` なら書き換えの警告を fd 2 へ直接書く。
/// ほかのスレッドが無い時に 1 回だけ呼ぶ(`coerce_c_locale` がプロセスの環境を書き換えるため)。
pub fn coerce() -> Coercion {
    let env = PythonEnviron::from_process();
    let warn = match decide(&env) {
        Ok(warn) => warn,
        Err(coercion) => return coercion,
    };
    if !dev_workflow_platform::restore_taskmd::coerce_c_locale() {
        // 試す名前をどれも受け入れなかった: 強制せず、`warn` なら C のままである警告を出す。
        return Coercion::None { warn };
    }
    if warn {
        let after = PythonEnviron::from_process();
        let name = after.get(b"LC_CTYPE").unwrap_or_default();
        let mut line = b"Python detected LC_CTYPE=C: LC_CTYPE coerced to ".to_vec();
        line.extend_from_slice(name);
        line.extend_from_slice(b" (set another locale or PYTHONCOERCECLOCALE=0 to disable this locale coercion behavior).\n");
        raw_stderr(&line);
    }
    Coercion::Coerced
}

/// C の stderr(バッファなし)の書込み。EINTR だけ繰り返し、失敗は捨てる。
fn raw_stderr(mut data: &[u8]) {
    while !data.is_empty() {
        match os::write(2, data) {
            Ok(0) => return,
            Ok(count) => data = &data[count..],
            Err(4) => {}
            Err(_) => return,
        }
    }
}

const C_LOCALE_WARNING: &[u8] = b"Python runtime initialized with LC_CTYPE=C (a locale with default ASCII encoding), which may cause Unicode compatibility problems. Using C.UTF-8, C.utf8, or UTF-8 (if available) as alternative Unicode-compatible locales is recommended.\n";

/// 標準入出力を作った後の、LC_CTYPE が C のままの警告(`warn` のとき)。
///
/// 旧 Python の `sys_format` は `sys.stderr.write(文)` を直接呼び(信号の印は見ない)、失敗したら例外を消して
/// 同じ文を C の stderr へ `fputs` で書く。
pub fn warn_after_streams(py: &mut Py, coercion: &Coercion) {
    if *coercion != (Coercion::None { warn: true }) {
        return;
    }
    let failed = py
        .stream(Which::Stderr)
        .is_some_and(|stream| stream.write(C_LOCALE_WARNING).is_err());
    if failed {
        raw_stderr(C_LOCALE_WARNING);
    }
}
