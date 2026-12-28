//! 環境変数と標準入力の読み取り(旧版の `load_env`〈1636 行〉と `main` の先頭)。
//! 環境変数は、入口が [`Environ`] にまとめて渡す。判定の部品は、プロセスの環境を読まない。
use super::paths::Stop;
use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, decode_utf8, loads_str};
use crate::commands::environment_guard::pyops::Cps;
use crate::commands::environment_guard::pystr::decode_fs;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::runtime::HostEnv;
use dev_workflow_platform::environment_guard as os;
use std::os::fd::AsFd;

/// 旧版が読む環境変数の値(生バイト。無いものと空のものは、どちらも空)。
#[derive(Clone, Debug, Default)]
pub struct Environ {
    worktree: Vec<u8>,
    pub permlog: Vec<u8>,
    plugin_root: Vec<u8>,
    allow: Vec<u8>,
    home: Vec<u8>,
    /// 環境の照合の 4 つの変数(控え・その SHA-256・照合器・その SHA-256 の順)。
    environment: [Vec<u8>; 4],
    /// 時刻帯(`TZ`・`TZDIR`)。
    pub host: HostEnv,
}

impl Environ {
    /// `lookup` は、環境変数の名前から値を返す。
    pub fn from_lookup(lookup: impl Fn(&str) -> Option<Vec<u8>>) -> Self {
        let value = |name: &str| lookup(name).unwrap_or_default();
        Self {
            worktree: value("DEV_WORKFLOW_LOOP_WORKTREE"),
            permlog: value("DEV_WORKFLOW_LOOP_PERMLOG"),
            plugin_root: value("DEV_WORKFLOW_LOOP_PLUGIN_ROOT"),
            allow: value("DEV_WORKFLOW_LOOP_ALLOW"),
            home: value("HOME"),
            environment: [
                value("DEV_WORKFLOW_ENV_STATE"),
                value("DEV_WORKFLOW_ENV_SHA256"),
                value("DEV_WORKFLOW_ENV_GUARD"),
                value("DEV_WORKFLOW_ENV_GUARD_SHA256"),
            ],
            host: HostEnv {
                tz: lookup("TZ"),
                tzdir: lookup("TZDIR"),
                ..HostEnv::default()
            },
        }
    }

    /// 今のプロセスの環境。
    pub fn from_process() -> Self {
        use std::os::unix::ffi::OsStringExt;
        Self::from_lookup(|name| std::env::var_os(name).map(OsStringExt::into_vec))
    }
}

/// 判定に使う設定(旧版の `env`)。
#[derive(Clone, Debug)]
pub struct Settings {
    pub worktree: Cps,
    pub plugin_root: Cps,
    pub allow: Vec<PyDict>,
    pub home: Cps,
    /// 環境の照合器のパス。4 つの変数がそろうときだけ持つ。
    pub environment_guard: Option<Cps>,
}

/// 旧版の `load_env`(1636 行)。変数が足りないか、許可リストが読めなければ `None`。
/// `d` は、この関数のフレームの深さ。
pub fn load_env(environ: &Environ, d: usize) -> Result<Option<Settings>, Stop> {
    let required = [
        &environ.worktree,
        &environ.permlog,
        &environ.plugin_root,
        &environ.allow,
    ];
    if required.iter().any(|value| value.is_empty()) {
        return Ok(None);
    }
    let rules = match read_json(&decode_fs(&environ.allow), d)? {
        Some(PyValue::List(rules)) => rules,
        _ => return Ok(None),
    };
    let mut allow = Vec::with_capacity(rules.len());
    for rule in rules {
        let PyValue::Dict(rule) = rule else {
            return Ok(None);
        };
        allow.push(rule);
    }
    let guarded = environ.environment.iter().all(|value| !value.is_empty());
    Ok(Some(Settings {
        worktree: decode_fs(&environ.worktree),
        plugin_root: decode_fs(&environ.plugin_root),
        allow,
        home: decode_fs(&environ.home),
        environment_guard: guarded.then(|| decode_fs(&environ.environment[2])),
    }))
}

/// 標準入力の JSON(厳密な UTF-8 のオブジェクト)。読めなければ `None`。`d` は `json.loads` を呼ぶフレームの深さ。
pub fn load_input(raw: &[u8], d: usize) -> Result<Option<PyDict>, Stop> {
    let Ok(text) = decode_utf8(raw, false) else {
        return Ok(None);
    };
    Ok(match read_json(&text, d)? {
        Some(PyValue::Dict(input)) => Some(input),
        _ => None,
    })
}

/// `json.loads(text)`。`ValueError` は `None`、入れ子が深すぎるときは旧版が落ちるので `Crash`。
fn read_json(text: &[u32], d: usize) -> Result<Option<PyValue>, Stop> {
    match loads_str(text, Hooks::None, PyCtx::new(d)).map_err(Stop::from) {
        Ok(value) => Ok(Some(value)),
        Err(Stop::Caught(_)) => Ok(None),
        Err(stop) => Err(stop),
    }
}

/// `sys.stdin.buffer.read()`。読めなければ `Crash`、待っている間に `SIGINT` が届けば `Interrupt`。
pub fn read_stdin() -> Result<Vec<u8>, Stop> {
    let stdin = std::io::stdin();
    let mut out = Vec::new();
    let mut buffer = vec![0; 65536];
    loop {
        match os::retry(|| os::read(stdin.as_fd(), &mut buffer)) {
            Ok(0) => return Ok(out),
            Ok(count) => out.extend_from_slice(&buffer[..count]),
            Err(error) if error.raw_os_error() == Some(os::EINTR) => return Err(Stop::Interrupt),
            // 待たない標準入力が空になったとき、旧版は、読めた分があればそこまでで判定する。
            Err(error) if error.kind() == std::io::ErrorKind::WouldBlock && !out.is_empty() => {
                return Ok(out);
            }
            Err(_) => return Err(Stop::Crash),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::MAIN_DEPTH;
    use super::super::tests::with_big_stack;
    use super::*;

    fn environ(allow: &str) -> Environ {
        let allow = allow.to_owned();
        Environ::from_lookup(move |name| {
            Some(match name {
                "DEV_WORKFLOW_LOOP_ALLOW" => allow.clone().into_bytes(),
                name if name.starts_with("DEV_WORKFLOW_LOOP_") => b"/x".to_vec(),
                _ => return None,
            })
        })
    }

    #[test]
    fn the_allow_list_must_be_a_list_of_objects() {
        for (allow, count) in [
            ("[]", Some(0)),
            (r#"[{"kind":"all"},{}]"#, Some(2)),
            ("", None),
            ("{}", None),
            ("[1]", None),
            ("[{}", None),
            ("\u{feff}[]", None),
        ] {
            let found = load_env(&environ(allow), MAIN_DEPTH + 1).unwrap();
            assert_eq!(found.map(|env| env.allow.len()), count, "{allow}");
        }
    }

    #[test]
    fn the_guard_needs_all_four_variables() {
        let names = [
            "DEV_WORKFLOW_ENV_STATE",
            "DEV_WORKFLOW_ENV_SHA256",
            "DEV_WORKFLOW_ENV_GUARD",
            "DEV_WORKFLOW_ENV_GUARD_SHA256",
        ];
        for missing in 0..=names.len() {
            let environ = Environ::from_lookup(|name| {
                let at = names.iter().position(|other| *other == name);
                Some(match at {
                    Some(at) if at == missing => Vec::new(),
                    Some(_) => name.as_bytes().to_vec(),
                    None => b"[]".to_vec(),
                })
            });
            let settings = load_env(&environ, MAIN_DEPTH + 1).unwrap().unwrap();
            assert_eq!(settings.environment_guard.is_some(), missing == names.len());
        }
    }

    #[test]
    fn the_input_must_be_a_strict_utf8_object() {
        let read = |raw: &[u8]| load_input(raw, MAIN_DEPTH).unwrap().is_some();
        assert!(read(b" {\"a\": NaN, \"a\": Infinity} "));
        assert!(!read(b""));
        assert!(!read(b"[]"));
        assert!(!read(b"{\"a\": \"\xff\"}"));
        assert!(!read(b"\xef\xbb\xbf{}"));
        let digits = |count: usize| format!("{{\"a\": {}}}", "1".repeat(count));
        assert!(read(digits(4300).as_bytes()));
        assert!(!read(digits(4301).as_bytes()));
    }

    #[test]
    fn the_nesting_limits_are_those_of_the_hook() {
        with_big_stack(|| {
            let nest = |count: usize| format!("{}{}", "[".repeat(count), "]".repeat(count));
            let input = |count| format!("{{\"tool_input\":{{\"x\":{}}}}}", nest(count));
            assert!(load_input(input(986).as_bytes(), MAIN_DEPTH).is_ok());
            assert_eq!(
                load_input(input(987).as_bytes(), MAIN_DEPTH).unwrap_err(),
                Stop::Crash
            );
            let allow = |count| environ(&format!("[{{\"x\":{}}}]", nest(count)));
            assert!(load_env(&allow(985), MAIN_DEPTH + 1).is_ok());
            assert!(load_env(&allow(986), MAIN_DEPTH + 1).is_err());
        });
    }
}
