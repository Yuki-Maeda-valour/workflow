//! 旧版の証明(`host-check.py`:206-365): 証明の名前・`load_proof`・`proof_match`・`proof_write` と、その中の確かめ。
//!
//! 確かめの順は旧版のまま保つ。`proof_write` は、置き場を作る前の確かめ(`probe` の 4 つの欄・本文の組み立て)を後へ
//! 回さず、置き場を作った後の名前の形の確かめと本文の符号化を前へ移さない(残るフォルダの木が旧版と変わるため)。
//! 書くのは一時ファイルで、全部を書いて `fsync` した後に `rename` で置き換えるので、失敗した再証明で前の証明を失わない。
use super::fs::{MAX_PROOF, MAX_TEXT, ensure_store, read_regular, write_new_file};
use super::localtime::probe_date;
use super::py::{
    ctx, decode_replace, encode_strict, fullmatch_hex64, is_hex64, is_name, py_str, set_len,
    sha256_hex, sorted_strs,
};
use super::runtime::{Cx, Inject, MISSING, Plain};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, Hooks, dumps, loads_bytes};
use crate::commands::environment_guard::pystr::{cps, rstrip_char, strip, truncate};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_core::loop_state::CodepointString;

/// `PROOF_VERSION`。
pub const PROOF_VERSION: i64 = 2;
/// `PROOF_BOUND`(証明が結び付ける実体の値の順)。
pub const PROOF_BOUND: [&str; 5] = ["realpath", "dev", "ino", "size", "sha256"];
/// `INIT_SCHEMA_VERSION`。
pub const INIT_SCHEMA_VERSION: i64 = 1;
/// `RESOLVER_VERSION`。
pub const RESOLVER_VERSION: i64 = 1;

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

fn stop_cps(parts: &[&[u32]]) -> PyException {
    PyException::with_cps(
        "Stop",
        CodepointString::try_from_codepoints(parts.concat()).expect("範囲内"),
    )
}

fn str_value(text: &[u32]) -> PyValue {
    PyValue::Str(CodepointString::try_from_codepoints(text.to_vec()).expect("範囲内"))
}

/// `AttributeError: '<型>' object has no attribute '<名>'`。
fn no_attribute(value: &PyValue, name: &str) -> PyException {
    PyException::new(
        "AttributeError",
        &format!("'{}' object has no attribute '{name}'", value.type_name()),
    )
}

fn get<'a>(dict: &'a PyDict, key: &str) -> &'a PyValue {
    dict.get_str(key).unwrap_or(&PyValue::None)
}

/// 旧版の `proof_file(store, held, shape)`。`d` は `proof_file` を呼ぶフレームの深さ。
pub fn proof_file(
    store: &PyValue,
    held: &PyDict,
    shape: &PyValue,
    d: usize,
) -> Result<Vec<u32>, PyException> {
    if !fullmatch_hex64(get(held, "sha256"))? {
        return Err(stop("sha256 の形が違う"));
    }
    let mut key: Vec<PyValue> = PROOF_BOUND.iter().map(|k| get(held, k).clone()).collect();
    key.push(shape.clone());
    let text = dumps(&PyValue::List(key), DumpOptions::RECEIPT, ctx(d + 1))?;
    let Some(store) = store.as_str() else {
        return Err(no_attribute(store, "rstrip"));
    };
    let ascii: Vec<u8> = text.iter().map(|&c| c as u8).collect();
    let mut path = rstrip_char(store.as_codepoints(), 0x2f).to_vec();
    path.push(0x2f);
    path.extend(cps(&sha256_hex(&ascii)));
    path.extend(cps(".json"));
    Ok(path)
}

/// 旧版の `shape_digest(shape)`(`sha256(shape.encode('utf-8'))`)。
pub fn shape_digest(shape: &PyValue) -> Result<String, PyException> {
    let Some(text) = shape.as_str() else {
        return Err(no_attribute(shape, "encode"));
    };
    Ok(sha256_hex(&encode_strict(text.as_codepoints())?))
}

/// 旧版の `digest_value(value, label)`。
pub fn digest_value(value: &PyValue, label: &str) -> Result<CodepointString, PyException> {
    match value.as_str() {
        Some(text) if is_hex64(text.as_codepoints()) => Ok(text.clone()),
        _ => Err(stop(&format!("{label} の形が違う"))),
    }
}

/// 旧版の `proof_names(value)`。
pub fn proof_names(value: &PyValue) -> Result<Vec<CodepointString>, PyException> {
    let bad = || stop("public_names の形が違う");
    let Some(items) = value.as_list() else {
        return Err(bad());
    };
    if set_len(items)? != items.len() {
        return Err(bad());
    }
    let mut names = Vec::with_capacity(items.len());
    for item in items {
        match item.as_str() {
            Some(name) if is_name(name.as_codepoints()) => names.push(name.clone()),
            _ => return Err(bad()),
        }
    }
    Ok(names)
}

/// 旧版の `resolver_version_check(value)`(型がちょうど `int` で 1)。
pub fn resolver_version_check(value: &PyValue) -> Result<PyValue, PyException> {
    match value {
        PyValue::Int(_) if value.py_eq(&PyValue::from(RESOLVER_VERSION)) => Ok(value.clone()),
        _ => Err(stop("resolver_version の形が違う")),
    }
}

fn names_value(names: &[CodepointString]) -> PyValue {
    PyValue::List(names.iter().cloned().map(PyValue::Str).collect())
}

/// 旧版の `init_evidence_check(value, public_names)`。
pub fn init_evidence_check(
    value: &PyValue,
    public_names: &PyValue,
) -> Result<PyValue, PyException> {
    let bad = || stop("init の縮約証拠の形が違う");
    let Some(dict) = value.as_dict() else {
        return Err(bad());
    };
    if dict.len() != 2 || !dict.contains_str("init_schema") || !dict.contains_str("public_names") {
        return Err(bad());
    }
    if get(dict, "init_schema").py_ne(&PyValue::from(INIT_SCHEMA_VERSION)) {
        return Err(bad());
    }
    let left = sorted_strs(&proof_names(get(dict, "public_names"))?);
    let right = sorted_strs(&proof_names(public_names)?);
    if names_value(&left).py_ne(&names_value(&right)) {
        return Err(bad());
    }
    let mut out = PyDict::new();
    out.insert_str("init_schema", PyValue::from(INIT_SCHEMA_VERSION));
    out.insert_str("public_names", names_value(&left));
    Ok(PyValue::Dict(out))
}

/// `probe` の 4 つの欄(`hook == 'invoked'`・`decision == 'deny'`・`tool == 'Write'`・`file_absent is True`)。
fn probe_denied(probe: &PyValue) -> bool {
    let Some(dict) = probe.as_dict() else {
        return false;
    };
    get(dict, "hook").py_eq(&PyValue::from("invoked"))
        && get(dict, "decision").py_eq(&PyValue::from("deny"))
        && get(dict, "tool").py_eq(&PyValue::from("Write"))
        && matches!(get(dict, "file_absent"), PyValue::Bool(true))
}

/// 引数の 2 つの digest(`--component-sha256`・`--policy-sha256`)。`None` は与えられていない。
pub struct Digests<'a> {
    pub component: Option<&'a PyValue>,
    pub policy: Option<&'a PyValue>,
}

/// 旧版の `load_proof(store, held, shape, component_digest, policy_digest)`。`d` は `load_proof` のフレームの深さ
/// (`proof-get` は 3、`proof-match` は 4)。
pub fn load_proof(
    cx: &Cx<'_>,
    store: &PyValue,
    held: &PyDict,
    shape: &PyValue,
    digests: &Digests<'_>,
    d: usize,
) -> Result<(Vec<u32>, PyDict), PyException> {
    let path = proof_file(store, held, shape, d)?;
    let raw = match read_regular(cx, &str_value(&path), MAX_PROOF) {
        Ok(raw) => raw,
        Err(error) if error.type_name == "FileNotFoundError" => {
            return Err(PyException::with_cps(
                MISSING,
                CodepointString::try_from_codepoints(path).expect("範囲内"),
            )
            .without_context());
        }
        Err(error) => return Err(error),
    };
    let value = match loads_bytes(&raw, Hooks::None, ctx(d)) {
        Ok(value) => value,
        Err(error) if error.is_instance("ValueError") => {
            return Err(stop_cps(&[&cps("証明を読めない: "), &path]).without_context());
        }
        Err(error) => return Err(error),
    };
    let Some(dict) = value
        .as_dict()
        .filter(|d| get(d, "version").py_eq(&PyValue::from(PROOF_VERSION)))
    else {
        return Err(stop_cps(&[&cps("証明の形が違う: "), &path]));
    };
    for key in PROOF_BOUND {
        if get(dict, key).py_ne(get(held, key)) {
            return Err(stop_cps(&[
                &cps(&format!(
                    "証明の実体({key})が今のホスト CLI と違う。同じ内容でも置き場か inode が変わったら確かめ直す: "
                )),
                &path,
            ]));
        }
    }
    let shape_value = get(dict, "shape_sha256").clone();
    let digest = shape_digest(shape)?;
    if shape_value.py_ne(&PyValue::from(digest.as_str())) {
        return Err(stop_cps(&[
            &cps("証明を取った時と起動の形(権限のモード・隔離と hook のフラグ)が違う: "),
            &path,
        ]));
    }
    for key in [
        "host_version_sha256",
        "help_sha256",
        "component_sha256",
        "policy_sha256",
    ] {
        if !is_hex64(&py_str(get(dict, key))?) {
            return Err(stop_cps(&[
                &cps(&format!("証明の形が違う({key}): ")),
                &path,
            ]));
        }
    }
    if get(dict, "init_schema").py_ne(&PyValue::from(INIT_SCHEMA_VERSION)) {
        return Err(stop_cps(&[&cps("証明の init の形が違う: "), &path]));
    }
    proof_names(get(dict, "public_names"))?;
    resolver_version_check(get(dict, "resolver_version"))?;
    init_evidence_check(get(dict, "init"), get(dict, "public_names"))?;
    for (name, got) in [
        ("component_sha256", digests.component),
        ("policy_sha256", digests.policy),
    ] {
        if let Some(got) = got {
            let stored = get(dict, name).clone();
            let wanted = digest_value(got, name)?;
            if stored.py_ne(&PyValue::Str(wanted)) {
                return Err(stop_cps(&[
                    &cps(&format!("証明を取った時と {name} が違う: ")),
                    &path,
                ]));
            }
        }
    }
    if !probe_denied(get(dict, "probe")) {
        return Err(stop_cps(&[
            &cps("証明に実 hook の拒否の記録が無い: "),
            &path,
        ]));
    }
    Ok((path, dict.clone()))
}

/// 旧版の `output_digest(path)`。
fn output_digest(cx: &Cx<'_>, path: &PyValue) -> Result<String, PyException> {
    Ok(sha256_hex(&read_regular(cx, path, MAX_TEXT)?))
}

/// 旧版の `proof_match(store, held, shape, version_file, help_file, component_digest, policy_digest)`。
pub fn proof_match(
    cx: &Cx<'_>,
    store: &PyValue,
    held: &PyDict,
    shape: &PyValue,
    files: (&PyValue, &PyValue),
    digests: &Digests<'_>,
) -> Result<(Vec<u32>, PyDict), PyException> {
    let (path, value) = load_proof(cx, store, held, shape, digests, 4)?;
    let version = output_digest(cx, files.0)?;
    if PyValue::from(version.as_str()).py_ne(get(&value, "host_version_sha256")) {
        return Err(stop_cps(&[
            &cps("--version の出力が確認した時と違う(証明: "),
            &path,
            &cps(")"),
        ]));
    }
    let help = output_digest(cx, files.1)?;
    if PyValue::from(help.as_str()).py_ne(get(&value, "help_sha256")) {
        return Err(stop_cps(&[
            &cps("--help の出力が確認した時と違う(証明: "),
            &path,
            &cps(")"),
        ]));
    }
    Ok((path, value))
}

/// `proof_write` の引数(旧版の位置引数の順)。
pub struct WriteArgs<'a> {
    pub store: &'a PyValue,
    pub held: &'a PyDict,
    pub shape: &'a PyValue,
    pub version_file: &'a PyValue,
    pub help_file: &'a PyValue,
    pub probe: &'a PyDict,
    pub plugin_version: &'a PyValue,
    pub component: &'a PyValue,
    pub policy: &'a PyValue,
    pub public_names: &'a PyValue,
    pub resolver_version: &'a PyValue,
    pub init_evidence: &'a PyValue,
}

/// 旧版の `proof_write(...)`。戻りは証明のパス。`proof_write` のフレームは `main` から 3。
pub fn proof_write(cx: &Cx<'_>, args: &WriteArgs<'_>) -> Result<Vec<u32>, PyException> {
    if !probe_denied(&PyValue::Dict(args.probe.clone())) {
        return Err(stop("証明に実 hook の拒否の記録が無い"));
    }
    let version_raw = read_regular(cx, args.version_file, MAX_TEXT)?;
    // 本文は dict の値の順に作る(どこで止まるかが、旧版と同じになる)。
    let held = args.held;
    let mut record = PyDict::new();
    record.insert_str("version", PyValue::from(PROOF_VERSION));
    record.insert_str("sha256", get(held, "sha256").clone());
    record.insert_str("size", get(held, "size").clone());
    record.insert_str("realpath", get(held, "realpath").clone());
    record.insert_str("dev", get(held, "dev").clone());
    record.insert_str("ino", get(held, "ino").clone());
    record.insert_str("shape", args.shape.clone());
    record.insert_str(
        "shape_sha256",
        PyValue::from(shape_digest(args.shape)?.as_str()),
    );
    let host_version = decode_replace(&version_raw);
    record.insert_str(
        "host_version",
        str_value(truncate(strip(&host_version), 200)),
    );
    record.insert_str(
        "host_version_sha256",
        PyValue::from(sha256_hex(&version_raw).as_str()),
    );
    record.insert_str(
        "help_sha256",
        PyValue::from(output_digest(cx, args.help_file)?.as_str()),
    );
    record.insert_str("kind", get(held, "kind").clone());
    record.insert_str(
        "component_sha256",
        PyValue::Str(digest_value(args.component, "component_sha256")?),
    );
    record.insert_str(
        "policy_sha256",
        PyValue::Str(digest_value(args.policy, "policy_sha256")?),
    );
    record.insert_str("init_schema", PyValue::from(INIT_SCHEMA_VERSION));
    record.insert_str(
        "public_names",
        names_value(&sorted_strs(&proof_names(args.public_names)?)),
    );
    record.insert_str(
        "resolver_version",
        resolver_version_check(args.resolver_version)?,
    );
    record.insert_str(
        "init",
        init_evidence_check(args.init_evidence, args.public_names)?,
    );
    let mut probe = args.probe.clone();
    let date = probe_date(cx.env, cx.inject.now(), Plain.now())?;
    probe.insert_str("date", str_value(&date));
    probe.insert_str("plugin_version", args.plugin_version.clone());
    record.insert_str("probe", PyValue::Dict(probe));
    // ここから後の失敗では、作ったフォルダと一時ファイルが残る(前の証明は rename まで変わらない)。
    ensure_store(cx, args.store)?;
    let path = proof_file(args.store, held, args.shape, 3)?;
    let store = args
        .store
        .as_str()
        .expect("ensure_store が文字列を確かめた");
    let directory = rstrip_char(store.as_codepoints(), 0x2f).to_vec();
    let name = path[path.iter().rposition(|&c| c == 0x2f).map_or(0, |i| i + 1)..].to_vec();
    let options = DumpOptions {
        ensure_ascii: false,
        sort_keys: true,
        compact: false,
    };
    let mut text = dumps(&PyValue::Dict(record), options, ctx(3))?;
    text.push(0x0a);
    let body = encode_strict(&text)?;
    write_new_file(cx, &directory, &name, &body)?;
    Ok(path)
}

#[cfg(test)]
pub(super) mod tests {
    use super::super::fs::tests::{Scratch, plain_env, serial};
    use super::super::identity::identity;
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;
    use std::os::unix::fs::PermissionsExt;

    fn message(error: &PyException) -> String {
        format!(
            "{}: {}",
            error.type_name,
            to_string(error.message.as_codepoints())
        )
    }

    /// 決まった時刻の差し込み。
    pub struct Fixed;
    impl Inject for Fixed {
        fn now(&self) -> i64 {
            1_795_737_600
        }
    }

    pub fn good_probe() -> PyDict {
        let mut probe = PyDict::new();
        probe.insert_str("tool", PyValue::from("Write"));
        probe.insert_str("hook", PyValue::from("invoked"));
        probe.insert_str("decision", PyValue::from("deny"));
        probe.insert_str("file_absent", PyValue::Bool(true));
        probe
    }

    struct Setup {
        scratch: Scratch,
        held: PyDict,
    }

    fn setup(cx: &Cx<'_>) -> Setup {
        let scratch = Scratch::new("proof");
        let host = scratch.path("claude");
        std::fs::write(&host, b"#!claude").unwrap();
        std::fs::set_permissions(&host, std::fs::Permissions::from_mode(0o755)).unwrap();
        std::fs::write(scratch.path("version"), b"  2.1 (Claude Code)\n").unwrap();
        std::fs::write(scratch.path("help"), b"help\n").unwrap();
        let held = identity(cx, &scratch.text("claude"), 3).unwrap();
        Setup { scratch, held }
    }

    fn empty_init() -> PyValue {
        let mut init = PyDict::new();
        init.insert_str("init_schema", PyValue::from(1i64));
        init.insert_str("public_names", PyValue::List(vec![]));
        PyValue::Dict(init)
    }

    fn write(
        cx: &Cx<'_>,
        s: &Setup,
        store: &PyValue,
        probe: &PyDict,
    ) -> Result<Vec<u32>, PyException> {
        let hex = PyValue::from("e".repeat(64).as_str());
        let init = empty_init();
        let args = WriteArgs {
            store,
            held: &s.held,
            shape: &PyValue::from("-p --output-format json"),
            version_file: &s.scratch.text("version"),
            help_file: &s.scratch.text("help"),
            probe,
            plugin_version: &PyValue::from("9.9.9"),
            component: &hex,
            policy: &hex,
            public_names: &PyValue::List(vec![]),
            resolver_version: &PyValue::from(1i64),
            init_evidence: &init,
        };
        proof_write(cx, &args)
    }

    #[test]
    fn a_written_proof_is_read_back_and_matched() {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx {
            inject: &Fixed,
            env: &env,
        };
        let s = setup(&cx);
        let store = s.scratch.text("store/");
        // 末尾の `/` は ensure_store で止まる(置き場を作らない)。
        assert_eq!(
            message(&write(&cx, &s, &store, &good_probe()).unwrap_err()),
            "Stop: 正規化されていないパス"
        );
        let store = s.scratch.text("store");
        let path = write(&cx, &s, &store, &good_probe()).unwrap();
        let shape = PyValue::from("-p --output-format json");
        let none = Digests {
            component: None,
            policy: None,
        };
        let (got, value) = load_proof(&cx, &store, &s.held, &shape, &none, 3).unwrap();
        assert_eq!(got, path);
        let text = std::fs::read_to_string(to_string(&path)).unwrap();
        assert!(text.ends_with("}\n"));
        assert!(text.contains("\"host_version\": \"2.1 (Claude Code)\""));
        assert!(text.contains("\"probe\": {\"date\": \"2026-11-27T"));
        assert!(text.contains("\"plugin_version\": \"9.9.9\", \"tool\": \"Write\"}"));
        assert!(text.contains("\"init\": {\"init_schema\": 1, \"public_names\": []}"));
        assert!(get(&value, "version").py_eq(&PyValue::from(2i64)));
        let files = (&s.scratch.text("version"), &s.scratch.text("help"));
        proof_match(&cx, &store, &s.held, &shape, files, &none).unwrap();
        std::fs::write(s.scratch.path("help"), b"other\n").unwrap();
        let error = proof_match(&cx, &store, &s.held, &shape, files, &none).unwrap_err();
        assert_eq!(
            message(&error),
            format!(
                "Stop: --help の出力が確認した時と違う(証明: {})",
                to_string(&path)
            )
        );
        // 別の起動の形は別の名前の証明(無ければ Missing)。
        let error = load_proof(&cx, &store, &s.held, &PyValue::from("x"), &none, 3).unwrap_err();
        assert_eq!(error.type_name, MISSING);
        // 引数の digest の形は、証明を読んだ後に確かめる。
        let bad = PyValue::from("E".repeat(64).as_str());
        let digests = Digests {
            component: Some(&bad),
            policy: None,
        };
        assert_eq!(
            message(&load_proof(&cx, &store, &s.held, &shape, &digests, 3).unwrap_err()),
            "Stop: component_sha256 の形が違う"
        );
        let other = PyValue::from("f".repeat(64).as_str());
        let digests = Digests {
            component: None,
            policy: Some(&other),
        };
        assert_eq!(
            message(&load_proof(&cx, &store, &s.held, &shape, &digests, 3).unwrap_err()),
            format!(
                "Stop: 証明を取った時と policy_sha256 が違う: {}",
                to_string(&path)
            )
        );
    }

    #[test]
    fn a_failed_reprove_keeps_the_previous_proof() {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx {
            inject: &Fixed,
            env: &env,
        };
        let s = setup(&cx);
        let store = s.scratch.text("store");
        let path = write(&cx, &s, &store, &good_probe()).unwrap();
        let before = std::fs::read(to_string(&path)).unwrap();
        for (key, value) in [
            ("hook", PyValue::from("skipped")),
            ("decision", PyValue::from("allow")),
            ("tool", PyValue::from("Read")),
            ("file_absent", PyValue::Bool(false)),
        ] {
            let mut probe = good_probe();
            probe.insert_str(key, value);
            assert_eq!(
                message(&write(&cx, &s, &store, &probe).unwrap_err()),
                "Stop: 証明に実 hook の拒否の記録が無い"
            );
            assert_eq!(std::fs::read(to_string(&path)).unwrap(), before);
        }
        // 置き場を作った後の本文の符号化(サロゲート)でも、前の証明は変わらない。
        let mut probe = good_probe();
        probe.insert_str(
            "x",
            PyValue::Str(CodepointString::try_from_codepoints(vec![0xdcff]).unwrap()),
        );
        let error = write(&cx, &s, &store, &probe).unwrap_err();
        assert_eq!(error.type_name, "UnicodeEncodeError");
        assert_eq!(std::fs::read(to_string(&path)).unwrap(), before);
        // 64 桁の整数の sha256 は、置き場を作った後の名前で TypeError(置き場は残る)。
        let mut held = s.held.clone();
        held.insert_str(
            "sha256",
            PyValue::Int(
                crate::commands::environment_guard::pyvalue::PyInt::from_decimal(
                    false,
                    &"1".repeat(64),
                ),
            ),
        );
        let fresh = s.scratch.text("fresh");
        let hex = PyValue::from("e".repeat(64).as_str());
        let init = empty_init();
        let args = WriteArgs {
            store: &fresh,
            held: &held,
            shape: &PyValue::from("x"),
            version_file: &s.scratch.text("version"),
            help_file: &s.scratch.text("help"),
            probe: &good_probe(),
            plugin_version: &PyValue::from("1"),
            component: &hex,
            policy: &hex,
            public_names: &PyValue::List(vec![]),
            resolver_version: &PyValue::from(1i64),
            init_evidence: &init,
        };
        assert_eq!(
            message(&proof_write(&cx, &args).unwrap_err()),
            "TypeError: expected string or bytes-like object"
        );
        assert!(s.scratch.path("fresh").is_dir());
    }

    #[test]
    fn proof_names_and_init_evidence_follow_the_legacy_checks() {
        let list = |items: Vec<PyValue>| PyValue::List(items);
        let s = |t: &str| PyValue::from(t);
        assert_eq!(proof_names(&list(vec![s("b"), s("a")])).unwrap().len(), 2);
        for bad in [
            list(vec![s("a"), s("a")]),
            list(vec![s("A")]),
            list(vec![s("")]),
            list(vec![
                PyValue::from(1i64),
                PyValue::Float(1.0),
                PyValue::Bool(true),
            ]),
            PyValue::None,
        ] {
            assert_eq!(
                message(&proof_names(&bad).unwrap_err()),
                "Stop: public_names の形が違う"
            );
        }
        assert_eq!(
            message(&proof_names(&list(vec![list(vec![])])).unwrap_err()),
            "TypeError: unhashable type: 'list'"
        );
        let mut init = PyDict::new();
        init.insert_str("init_schema", PyValue::Bool(true));
        init.insert_str("public_names", list(vec![s("b"), s("a")]));
        let out =
            init_evidence_check(&PyValue::Dict(init.clone()), &list(vec![s("a"), s("b")])).unwrap();
        let text = to_string(&dumps(&out, DumpOptions::RECEIPT, ctx(2)).unwrap());
        assert_eq!(
            text,
            "{\"init_schema\": 1, \"public_names\": [\"a\", \"b\"]}"
        );
        assert_eq!(
            message(&init_evidence_check(&PyValue::Dict(init), &list(vec![s("a")])).unwrap_err()),
            "Stop: init の縮約証拠の形が違う"
        );
        assert!(resolver_version_check(&PyValue::Bool(true)).is_err());
        assert!(resolver_version_check(&PyValue::Float(1.0)).is_err());
        assert!(resolver_version_check(&PyValue::from(1i64)).is_ok());
    }

    #[test]
    fn proof_file_names_bind_the_entity_and_shape() {
        let mut held = PyDict::new();
        held.insert_str("realpath", PyValue::from("/home/x/host/claude"));
        held.insert_str("dev", PyValue::from(66306i64));
        held.insert_str("ino", PyValue::from(18635310i64));
        held.insert_str("size", PyValue::from(9i64));
        held.insert_str("sha256", PyValue::from("1".repeat(64).as_str()));
        let path = proof_file(&PyValue::from("/s///"), &held, &PyValue::from("x"), 3).unwrap();
        let text = to_string(&path);
        assert!(text.starts_with("/s/") && text.ends_with(".json") && text.len() == 3 + 64 + 5);
        let expected = sha256_hex(
            format!(
                "[\"/home/x/host/claude\", 66306, 18635310, 9, \"{}\", \"x\"]",
                "1".repeat(64)
            )
            .as_bytes(),
        );
        assert_eq!(&text[3..67], expected);
        assert_eq!(
            to_string(&proof_file(&PyValue::from(""), &held, &PyValue::from("x"), 3).unwrap())[..1],
            *"/"
        );
        assert_eq!(
            message(
                &proof_file(&PyValue::List(vec![]), &held, &PyValue::from("x"), 3).unwrap_err()
            ),
            "AttributeError: 'list' object has no attribute 'rstrip'"
        );
        assert_eq!(
            message(&shape_digest(&PyValue::List(vec![])).unwrap_err()),
            "AttributeError: 'list' object has no attribute 'encode'"
        );
    }
}
