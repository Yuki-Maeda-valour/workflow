//! 旧 Python の起動の時の `LC_CTYPE` の書き換え(PEP 538)と、2 つの警告(2026-11-12 08:55 の決定)。
//!
//! - 書き換えは platform の `restore_taskmd::coerce_c_locale` を呼ぶ(Linux は環境変数だけ、Mac は libc で決める)。
//!   `coerce_c_locale` は `PYTHONCOERCECLOCALE` を見ないので、`0` のときは呼ばない。
//! - 判定のうち、`PYTHONCOERCECLOCALE=0` と `LC_ALL` の分かれ道と、`warn` のときの警告の種類は、
//!   `r4g_support/python_startup.rs` の `coercion` から写した(兄弟の部品に頼るので読み込まない)。
//!   書き換えたかと Mac の名前は、`coerce_c_locale` の戻り値と、それが書いた環境の値で決める。
//!   名前が C でも POSIX でもない場合(入っている地域設定で決まる場合)は、書き換えず、警告も出さない。
//! - 書き換えの警告は `fprintf(stderr, …)`(本家 3.10.11 の `_coerce_default_locale_settings`)、C のままである
//!   警告は `PySys_FormatStderr`(`emit_stderr_warning_for_legacy_locale`)と同じ所と書き方で書く。
use super::pyio::Py;
use dev_workflow_platform::issue_body as os;
use std::os::unix::ffi::OsStringExt;

/// 書き換えの警告(`C_LOCALE_COERCION_WARNING`)。`%.20s` に書き換えた名前が入る。
pub fn coercion_warning(name: &[u8]) -> Vec<u8> {
    let name = &name[..name.len().min(20)];
    let mut text = b"Python detected LC_CTYPE=C: LC_CTYPE coerced to ".to_vec();
    text.extend_from_slice(name);
    text.extend_from_slice(
        b" (set another locale or PYTHONCOERCECLOCALE=0 to disable this locale coercion behavior).\n",
    );
    text
}

/// C のままである警告(`_C_LOCALE_WARNING`)。
pub const C_LOCALE_WARNING: &[u8] = b"Python runtime initialized with LC_CTYPE=C (a locale with default ASCII encoding), \
which may cause Unicode compatibility problems. Using C.UTF-8, C.utf8, or UTF-8 (if available) as alternative \
Unicode-compatible locales is recommended.\n";

/// 環境変数の値(旧 Python の `_Py_GetEnv` と同じく、空なら無いとみなす)。
fn get(name: &str) -> Option<Vec<u8>> {
    std::env::var_os(name)
        .map(OsStringExt::into_vec)
        .filter(|value| !value.is_empty())
}

/// 起動の時の判定の結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Coerced {
    /// 標準入出力を作った後に、C のままである警告を出すか。
    pub warn_c_locale: bool,
}

/// `PYTHONCOERCECLOCALE` と地域設定の環境変数から、書き換えるかと警告を決める(書き換えは呼ばない)。
/// 戻り値の `None` は「書き換えを試す」(`coerce_c_locale` の結果で決める)。
pub fn decide(
    setting: Option<&[u8]>,
    all: Option<&[u8]>,
    ctype: Option<&[u8]>,
    linux: bool,
) -> Decision {
    if setting == Some(b"0".as_slice()) {
        return Decision::Keep {
            warn_c_locale: false,
        };
    }
    let warn = setting == Some(b"warn".as_slice());
    let is_c = |name: &[u8]| name == b"C" || (linux && name == b"POSIX");
    let posix_kept = |name: &[u8]| !linux && name == b"POSIX";
    if let Some(all) = all {
        // LC_ALL があれば書き換えない。警告は、その名前が C(Linux は POSIX も)のときだけ。
        return Decision::Keep {
            warn_c_locale: warn && is_c(all) && !posix_kept(all),
        };
    }
    match ctype {
        Some(name) if posix_kept(name) || !is_c(name) => Decision::Keep {
            warn_c_locale: false,
        },
        _ => Decision::Try { warn },
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Decision {
    /// 書き換えない。
    Keep { warn_c_locale: bool },
    /// `coerce_c_locale` を呼ぶ。書き換えなければ(Mac で試す名前をどれも受け入れないとき)、C のまま。
    Try { warn: bool },
}

/// 起動の時に 1 回だけ、ほかのスレッドが無い時に呼ぶ(`restore_start_sigpipe` の直後)。
/// 書き換えたら、`warn` のときに書き換えの警告を C の標準エラーへ書く。
pub fn at_start() -> Coerced {
    let setting = get("PYTHONCOERCECLOCALE");
    let all = get("LC_ALL");
    let ctype = get("LC_CTYPE").or_else(|| get("LANG"));
    let linux = cfg!(target_os = "linux");
    match decide(setting.as_deref(), all.as_deref(), ctype.as_deref(), linux) {
        Decision::Keep { warn_c_locale } => Coerced { warn_c_locale },
        Decision::Try { warn } => {
            if dev_workflow_platform::restore_taskmd::coerce_c_locale() {
                if warn {
                    let name = get("LC_CTYPE").unwrap_or_default();
                    os::write_c_stderr(&coercion_warning(&name));
                }
                Coerced {
                    warn_c_locale: false,
                }
            } else {
                Coerced {
                    warn_c_locale: warn,
                }
            }
        }
    }
}

/// `PySys_FormatStderr`: `sys.stderr.write` が失敗したら(`sys.stderr` が無いときも)、例外を消して
/// C の標準エラーへ `fputs` する。
pub fn warn_c_locale(py: &mut Py) {
    let written = match py.stderr.as_mut() {
        Some(stream) => stream.write(C_LOCALE_WARNING).is_ok(),
        None => false,
    };
    if !written {
        os::write_c_stderr(C_LOCALE_WARNING);
    }
}
