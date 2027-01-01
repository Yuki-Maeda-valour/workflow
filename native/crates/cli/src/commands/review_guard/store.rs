//! 記録の書き出しと読み込み(旧版 587〜632・676〜728 行)と、字下げの JSON・base64。
use super::files::{
    WriteSites, create_bytes, open_directory, os_failure, read_regular, same_directory, write_new,
};
use super::inject::sites;
use super::paths::{absolute, exists, fs_bytes, is_below, is_dir, is_symlink, rel_path, resolve};
use super::state::digest_json;
use super::{Cps, Guard, caused, child, frame, guard_error, json_context};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{
    DumpOptions, Hooks, PyCtx, RECURSION_LIMIT, dumps, loads_bytes,
};
use crate::commands::environment_guard::pyops::{as_text, lit, sha_hex, text_of};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::r4h::renameat;
use dev_workflow_platform::restore_taskmd::{random_bytes, unlink_at};
use std::os::fd::{AsFd, OwnedFd};

const MANIFEST: &str = "manifest.json";

/// 旧版 `state_file`(587 行)。
pub fn state_file(state: &PyPath) -> PyPath {
    state.join(&lit(MANIFEST))
}

/// 旧版 `start_manifest`(631 行)。
pub fn start_manifest(state: &PyPath) -> PyPath {
    state.join(&lit("start.json"))
}

/// 旧版 `write_manifest`(592 行)。`create` なら記録のフォルダを新しく作る。戻り値は、書いた生バイトの sha256。
pub fn write_manifest(
    guard: &mut Guard<'_>,
    state: &PyPath,
    data: &PyDict,
    create: bool,
) -> Result<String, PyException> {
    let _frame = frame();
    guard.through(sites::WRITE_MANIFEST, Some(state), |guard| {
        let temporary = temporary_name(guard)?;
        let mut held = None;
        let result = replace_manifest(guard, state, data, create, &temporary, &mut held)
            .map_err(|error| os_failure("state を安全に書けない", error));
        let Some(directory) = held else {
            return result;
        };
        // 旧版の `finally`。一時ファイルは、どの失敗の後でも消す。
        let name = fs_bytes(&temporary)?;
        let removed = guard.call(
            sites::WRITE_MANIFEST_UNLINK,
            Some(state),
            Some(&temporary),
            || unlink_at(directory.as_fd(), &name),
        );
        match (removed, result) {
            (Err(error), result) if !error.is_instance("FileNotFoundError") => {
                // `KeyboardInterrupt` が削除の前に届いたときは、もう 1 回だけ消してから終わる。
                if error.type_name == "KeyboardInterrupt" {
                    let _ = os::retry(|| unlink_at(directory.as_fd(), &name));
                }
                Err(match result {
                    Err(first) => error.during(first),
                    Ok(_) => error,
                })
            }
            (_, result) => result,
        }
    })
}

/// `".review-guard-" + secrets.token_hex(12)`。
fn temporary_name(guard: &mut Guard<'_>) -> Result<Cps, PyException> {
    let mut raw = [0; 12];
    let mut filled = 0;
    while filled < raw.len() {
        filled += guard.os(None, || random_bytes(&mut raw[filled..]))?;
    }
    let hex: String = raw.iter().map(|byte| format!("{byte:02x}")).collect();
    Ok(lit(&format!(".review-guard-{hex}")))
}

/// `os.replace` の `OSError` は、名前を 2 つ出す。
fn both_names(error: PyException) -> PyException {
    if !error.is_instance("OSError") {
        return error;
    }
    let target = lit(&format!(" -> '{MANIFEST}'"));
    let message = [error.message.as_codepoints(), &target].concat();
    super::exception(&error.type_name, message)
}

fn replace_manifest(
    guard: &mut Guard<'_>,
    state: &PyPath,
    data: &PyDict,
    create: bool,
    temporary: &Cps,
    held: &mut Option<OwnedFd>,
) -> Result<String, PyException> {
    let subject = Some(state);
    let parent = open_directory(guard, &state.parent())?;
    let name = state.name();
    let raw_name = fs_bytes(&name)?;
    if create {
        guard.call(sites::WRITE_MANIFEST_MKDIR, subject, Some(&name), || {
            os::mkdir_at(parent.as_fd(), &raw_name, 0o700)
        })?;
    }
    let directory = guard.call(sites::WRITE_MANIFEST_OPEN, subject, Some(&name), || {
        os::open_dir_at(parent.as_fd(), &raw_name)
    })?;
    let kept = held.insert(directory);
    let directory = kept.as_fd();
    let mut payload = data.clone();
    payload.insert_str(
        "manifest_sha256",
        text_of(&digest_json(&PyValue::Dict(data.clone()))?),
    );
    let raw = file_bytes(&PyValue::Dict(payload))?;
    if raw.len() as i64 > guard.limits.max_file_bytes {
        return Err(guard_error("state が読取上限を超える"));
    }
    let points = WriteSites {
        open: sites::WRITE_MANIFEST_OPEN,
        write: sites::WRITE_MANIFEST_WRITE,
        fsync: sites::WRITE_MANIFEST_FSYNC,
    };
    write_new(guard, directory, temporary, &raw, &points, state)?;
    let from = fs_bytes(temporary)?;
    guard.through(sites::WRITE_MANIFEST_REPLACE, subject, |guard| {
        guard
            .os(Some(temporary), || {
                renameat(directory, &from, directory, MANIFEST.as_bytes())
            })
            .map_err(both_names)
    })?;
    same_directory(guard, state, directory)?;
    Ok(sha_hex(&raw))
}

/// 旧版 `write_state`(627 行)。
pub fn write_state(
    guard: &mut Guard<'_>,
    state: &PyPath,
    data: &PyDict,
) -> Result<String, PyException> {
    let _frame = frame();
    write_manifest(guard, state, data, true)
}

/// `re.fullmatch(r"[0-9a-f]{64}", value or "")`。
pub fn is_sha256(value: &PyValue) -> bool {
    as_text(value).is_some_and(|text| {
        text.len() == 64
            && text
                .iter()
                .all(|&c| matches!(char::from_u32(c), Some('0'..='9' | 'a'..='f')))
    })
}

/// 旧版 `load_json`(679 行)。`expected` は、呼び出し側が持つ sha256。
pub fn load_json(
    guard: &mut Guard<'_>,
    path: &PyPath,
    expected: &PyValue,
    label: &str,
) -> Result<PyDict, PyException> {
    let _frame = frame();
    if !is_sha256(expected) {
        return Err(guard_error(&format!("{label}の外部保持 sha256 が必要")));
    }
    let raw = read_regular(guard, path, label)?;
    if text_of(&sha_hex(&raw)).py_ne(expected) {
        return Err(guard_error(&format!(
            "{label}の外部保持 sha256 が一致しない"
        )));
    }
    match loads_bytes(&raw, Hooks::None, json_context()) {
        Ok(PyValue::Dict(data)) => Ok(data),
        Ok(_) => Err(guard_error(&format!("{label}の形式が不正"))),
        Err(error) if error.is_instance("ValueError") => {
            Err(caused(&format!("{label}が JSON ではない"), error))
        }
        Err(error) => Err(error),
    }
}

/// 旧版 `load_start`(694 行)。
pub fn load_start(
    guard: &mut Guard<'_>,
    state: &PyPath,
    expected: &PyValue,
) -> Result<PyDict, PyException> {
    let _frame = frame();
    load_json(guard, &start_manifest(state), expected, "開始時 state")
}

/// 旧版 `load_state`(699 行)。
pub fn load_state(
    guard: &mut Guard<'_>,
    state: &PyPath,
    expected: &PyValue,
) -> Result<PyDict, PyException> {
    let _frame = frame();
    if is_symlink(guard, state)? || !is_dir(guard, state)? {
        return Err(guard_error("state が安全なディレクトリではない"));
    }
    let loaded = load_json(guard, &state_file(state), expected, "state manifest")?;
    let mut value = PyDict::new();
    let mut declared = PyValue::None;
    for (key, item) in loaded.iter() {
        if key.py_eq(&PyValue::from("manifest_sha256")) {
            declared = item.clone();
        } else {
            value.insert(key.clone(), item.clone())?;
        }
    }
    let value = PyValue::Dict(value);
    if text_of(&digest_json(&value)?).py_ne(&declared) {
        return Err(guard_error("state manifest の自己 sha256 が一致しない"));
    }
    match value {
        PyValue::Dict(value) => Ok(value),
        _ => unreachable!("辞書のまま"),
    }
}

/// 旧版 `safe_output`(713 行)。
pub fn safe_output(guard: &mut Guard<'_>, path: &PyPath, root: &PyPath) -> Result<(), PyException> {
    guard.through(sites::SAFE_OUTPUT, Some(path), |guard| {
        if exists(guard, path)? || is_symlink(guard, path)? {
            return Err(guard_error("出力先は未使用のパスが必要"));
        }
        let parent = path.parent();
        if resolve(guard, &parent, false)? != parent || !is_dir(guard, &parent)? {
            return Err(guard_error("出力先の親が安全なディレクトリでない"));
        }
        if is_below(root, path) {
            let name = rel_path(root, path, "出力先")?;
            if child::state_paths(guard, &[name])?.is_empty() {
                return Err(guard_error("管理ルート内の出力は reviews 配下に限る"));
            }
        }
        Ok(())
    })
}

/// 旧版 `output_json`(722 行)。戻り値は、書いた生バイトの sha256。
pub fn output_json(
    guard: &mut Guard<'_>,
    path: &PyPath,
    data: &PyDict,
    root: &PyPath,
    label: &str,
) -> Result<String, PyException> {
    let _frame = frame();
    safe_output(guard, path, root)?;
    let raw = file_bytes(&PyValue::Dict(data.clone()))?;
    create_bytes(guard, path, &raw)?;
    let sum = sha_hex(&raw);
    guard.print(&lit(&format!("{label}_SHA256={sum}")))?;
    Ok(sum)
}

// ---------------------------------------------------------------- 字下げの JSON

/// 保存する形: 字下げ 2 の JSON と、最後の改行。
fn file_bytes(value: &PyValue) -> Result<Vec<u8>, PyException> {
    let mut raw: Vec<u8> = dumps_indented(value)?.iter().map(|&c| c as u8).collect();
    raw.push(b'\n');
    Ok(raw)
}

/// `json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2)`。
pub fn dumps_indented(value: &PyValue) -> Result<Cps, PyException> {
    let context = json_context();
    let mut out = Vec::new();
    // 数と文字列の書き方と整数の桁の上限は `pyjson::dumps` に任せる。深さは、ここで数える。
    let scalar = PyCtx {
        depth: 1,
        max_str_digits: context.max_str_digits,
    };
    encode(value, 1, context.depth, scalar, &mut out)?;
    Ok(out)
}

fn encode(
    value: &PyValue,
    level: usize,
    depth: usize,
    scalar: PyCtx,
    out: &mut Cps,
) -> Result<(), PyException> {
    let newline = |out: &mut Cps, level: usize| {
        out.push(0x0a);
        out.extend(std::iter::repeat_n(0x20, level * 2));
    };
    // `value` を持つ側の生成器(`json.encoder` の Python の実装)のフレームの深さ。`dumps`・`encode`・
    // `_iterencode` の 3 つの下に、入れ子 1 段ごとに 1 つ重なる。`calls` は、そこから重なる呼出しの数
    // (C の関数も 1 つと数える)。3.10.11 の実測と一致する。
    let parent = depth + 2 + level;
    let enter = |calls: usize, text: &str| {
        if parent + calls > RECURSION_LIMIT {
            return Err(PyException::recursion(text));
        }
        Ok(())
    };
    if matches!(value, PyValue::List(_) | PyValue::Dict(_)) {
        // `isinstance(value, (list, tuple))` と、その中の組の確かめ。
        enter(2, " in __instancecheck__")?;
    }
    match value {
        PyValue::Float(_) => {
            // `floatstr` と、その中の `o != o`。
            enter(2, " in comparison")?;
            out.extend(dumps(value, DumpOptions::STATE, scalar)?);
        }
        PyValue::List(items) => {
            if items.is_empty() {
                out.extend(lit("[]"));
                return Ok(());
            }
            out.push(u32::from('['));
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push(u32::from(','));
                }
                newline(out, level);
                encode(item, level + 1, depth, scalar, out)?;
            }
            newline(out, level - 1);
            out.push(u32::from(']'));
        }
        PyValue::Dict(dict) => {
            if dict.is_empty() {
                out.extend(lit("{}"));
                return Ok(());
            }
            // 辞書の生成器のフレームから、`sorted` と `list.sort`。キーが 2 つ以上なら、組の比べも重なる。
            enter(3, " while calling a Python object")?;
            if dict.len() > 1 {
                enter(4, " in comparison")?;
            }
            let mut items = Vec::with_capacity(dict.len());
            for (key, item) in dict.iter() {
                // この移植が書く辞書のキーは、JSON から読んだ物も含めて、どれも文字列。
                let name = as_text(key).ok_or_else(|| {
                    PyException::type_error("keys must be str for a review record")
                })?;
                items.push((name, key, item));
            }
            items.sort_by_key(|(name, _, _)| *name);
            out.push(u32::from('{'));
            for (index, (_, key, item)) in items.into_iter().enumerate() {
                if index > 0 {
                    out.push(u32::from(','));
                }
                newline(out, level);
                out.extend(dumps(key, DumpOptions::STATE, scalar)?);
                out.extend(lit(": "));
                encode(item, level + 1, depth, scalar, out)?;
            }
            newline(out, level - 1);
            out.push(u32::from('}'));
        }
        other => out.extend(dumps(other, DumpOptions::STATE, scalar)?),
    }
    Ok(())
}

// ---------------------------------------------------------------- base64

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

/// `base64.b64encode(raw).decode()`。
pub fn b64encode(raw: &[u8]) -> String {
    let mut out = String::with_capacity(raw.len().div_ceil(3) * 4);
    for chunk in raw.chunks(3) {
        let mut word = [0; 3];
        word[..chunk.len()].copy_from_slice(chunk);
        let bits = u32::from_be_bytes([0, word[0], word[1], word[2]]);
        for index in 0..4 {
            if index <= chunk.len() {
                let digit = (bits >> (18 - 6 * index)) & 0x3f;
                out.push(char::from(ALPHABET[digit as usize]));
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// `base64.b64decode(text, validate=True)`。誤りは旧版と同じ型(`binascii.Error`)と文。
#[allow(dead_code)] // R4V-2(#591)が使う。
pub fn b64decode(text: &[u32]) -> Result<Vec<u8>, PyException> {
    let Some(raw) = text
        .iter()
        .map(|&c| u8::try_from(c).ok().filter(u8::is_ascii))
        .collect::<Option<Vec<u8>>>()
    else {
        return Err(PyException::value_error(
            "string argument should contain only ASCII characters",
        ));
    };
    let failed = |message: &str| PyException::new("binascii.Error", message);
    // `re.fullmatch(b'[A-Za-z0-9+/]*={0,2}', raw)`。
    let body = raw
        .iter()
        .take_while(|byte| ALPHABET.contains(byte))
        .count();
    let pads = raw.len() - body;
    if pads > 2 || raw[body..].iter().any(|&byte| byte != b'=') {
        return Err(failed("Non-base64 digit found"));
    }
    let digits: Vec<u32> = raw[..body]
        .iter()
        .map(|byte| {
            ALPHABET
                .iter()
                .position(|b| b == byte)
                .expect("字は表にある") as u32
        })
        .collect();
    match (body % 4, pads) {
        (0, _) => {}
        (1, _) => {
            return Err(failed(&format!(
                "Invalid base64-encoded string: number of data characters ({body}) cannot be 1 more than a multiple of 4"
            )));
        }
        (rest, pads) if rest + pads >= 4 => {}
        _ => return Err(failed("Incorrect padding")),
    }
    let mut out = Vec::with_capacity(body / 4 * 3 + 2);
    for chunk in digits.chunks(4) {
        let bits = chunk
            .iter()
            .enumerate()
            .fold(0, |bits, (index, digit)| bits | digit << (18 - 6 * index));
        out.extend_from_slice(&bits.to_be_bytes()[1..chunk.len()]);
    }
    Ok(out)
}

/// 記録のフォルダの絶対パス(`Path(args.state).absolute()`)。
pub fn state_path(args: &super::args::Args) -> Result<PyPath, PyException> {
    absolute(&args.path("state")?)
}

#[cfg(test)]
mod tests {
    use super::super::inject::{Inject, Phase};
    use super::super::testing::{Scratch, guard, message};
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn value(raw: &str) -> PyValue {
        loads_bytes(raw.as_bytes(), Hooks::None, json_context()).unwrap()
    }

    fn dict(raw: &str) -> PyDict {
        value(raw).as_dict().unwrap().clone()
    }

    #[test]
    fn indented_json_matches_python_3_10() {
        let shown = dumps_indented(&value(
            r#"{"b":[1,{"z":[],"a":{}},-0.5,1e22],"a":"\u3042\ud800\"\n","\ud83d\ude00":[null,true,false,[[2]]],"":{}}"#,
        ))
        .unwrap();
        // 期待は、本家 CPython 3.10.11 の `json.dumps(…, ensure_ascii=True, sort_keys=True, indent=2)` の出力。
        let expected = r#"{
  "": {},
  "a": "\u3042\ud800\"\n",
  "b": [
    1,
    {
      "a": {},
      "z": []
    },
    -0.5,
    1e+22
  ],
  "\ud83d\ude00": [
    null,
    true,
    false,
    [
      [
        2
      ]
    ]
  ]
}"#;
        assert_eq!(to_string(&shown), expected);
        assert_eq!(to_string(&dumps_indented(&value("[]")).unwrap()), "[]");
        assert_eq!(
            to_string(&dumps_indented(&value("\"x\"")).unwrap()),
            "\"x\""
        );
    }

    /// 期待は、本家 CPython 3.10.11 の `json.dumps(…, ensure_ascii=True, sort_keys=True, indent=2)` の実測。
    /// 数は「外側の配列の数 + 呼出元のフレームの深さ」で、通る最大の値。
    #[test]
    fn indented_json_stops_at_the_same_depth_as_python_3_10() {
        // 1000 段近い再帰は、検査のスレッドの既定のスタック(2 MiB)に収まらない。
        std::thread::Builder::new()
            .stack_size(64 << 20)
            .spawn(check_depths)
            .unwrap()
            .join()
            .unwrap();
    }

    fn check_depths() {
        let instance = " in __instancecheck__";
        let calling = " while calling a Python object";
        let comparison = " in comparison";
        for (leaf, last, text) in [
            ("1", 996, instance),
            ("\"x\"", 996, instance),
            ("null", 996, instance),
            ("true", 996, instance),
            ("1.5", 995, comparison),
            ("NaN", 995, comparison),
            ("[]", 995, instance),
            ("{}", 995, instance),
            ("[1]", 995, instance),
            ("[1.5]", 994, comparison),
            (r#"{"a":1}"#, 994, calling),
            (r#"{"a":1.5}"#, 994, calling),
            (r#"{"a":[]}"#, 994, calling),
            (r#"{"a":[1.5]}"#, 993, comparison),
            (r#"{"a":{"b":1}}"#, 993, calling),
            (r#"{"a":1,"b":2}"#, 993, comparison),
            (r#"{"a":1,"b":[1]}"#, 993, comparison),
            (r#"{"a":1.5,"b":[[]]}"#, 993, comparison),
            (r#"{"a":1.5,"b":[[1.5]]}"#, 992, comparison),
        ] {
            for depth in [3, 5] {
                let _frames: Vec<_> = (1..depth).map(|_| frame()).collect();
                let nested = |count: usize| {
                    (0..count).fold(value(leaf), |inner, _| PyValue::List(vec![inner]))
                };
                assert!(
                    dumps_indented(&nested(last - depth)).is_ok(),
                    "{leaf} {depth}"
                );
                let stopped = dumps_indented(&nested(last - depth + 1));
                assert_eq!(
                    message(stopped),
                    format!("maximum recursion depth exceeded{text}"),
                    "{leaf} {depth}"
                );
            }
        }
    }

    #[test]
    fn base64_matches_python_3_10() {
        for (raw, shown) in [
            (&b""[..], ""),
            (b"A", "QQ=="),
            (b"AB", "QUI="),
            (b"ABC", "QUJD"),
            (b"\xff\xfe\xfd\xfc", "//79/A=="),
        ] {
            assert_eq!(b64encode(raw), shown);
            assert_eq!(b64decode(&cps(shown)).unwrap(), raw);
        }
        let all: Vec<u8> = (0..=255).collect();
        assert_eq!(b64decode(&cps(&b64encode(&all))).unwrap(), all);
        // 詰め物が余る形も、旧版は受け付ける。
        for shown in ["=", "=="] {
            assert_eq!(b64decode(&cps(shown)).unwrap(), b"");
        }
        assert_eq!(b64decode(&cps("QUJD==")).unwrap(), b"ABC");
        assert_eq!(b64decode(&cps("QR==")).unwrap(), b"A");
        for (shown, expected) in [
            ("QQ=", "Incorrect padding"),
            ("QUJDRA", "Incorrect padding"),
            ("QUJD===", "Non-base64 digit found"),
            ("Q Q=", "Non-base64 digit found"),
            ("QQ==\n", "Non-base64 digit found"),
            (
                "QUJDQ==",
                "Invalid base64-encoded string: number of data characters (5) cannot be 1 more than a multiple of 4",
            ),
            ("あ", "string argument should contain only ASCII characters"),
        ] {
            assert_eq!(message(b64decode(&cps(shown))), expected, "{shown}");
        }
    }

    fn names(dir: &Scratch, name: &str) -> Vec<String> {
        let mut names: Vec<String> = std::fs::read_dir(dir.0.join(name))
            .unwrap()
            .map(|entry| entry.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        names
    }

    #[test]
    fn a_state_is_written_once_and_read_back_only_with_the_held_sum() {
        let dir = Scratch::new();
        let state = dir.path("state");
        let data = dict(r#"{"b":1,"a":[]}"#);
        let mut held = guard();
        let sum = write_state(&mut held, &state, &data).unwrap();
        assert_eq!(names(&dir, "state"), ["manifest.json"]);
        assert_eq!(
            sum,
            sha_hex(&std::fs::read(dir.0.join("state/manifest.json")).unwrap())
        );
        let sum = text_of(&sum);
        let read = load_state(&mut held, &state, &sum).unwrap();
        assert!(PyValue::Dict(read).py_eq(&PyValue::Dict(data.clone())));
        // 在るフォルダには作らない。置き換えだけは、`seal` の口で行える。
        let found = message(write_state(&mut held, &state, &data));
        assert!(
            found.starts_with("state を安全に書けない: [Errno 17]"),
            "{found}"
        );
        write_manifest(&mut held, &state, &dict("{}"), false).unwrap();
        for (expected, reason) in [
            (sum, "state manifestの外部保持 sha256 が一致しない"),
            (PyValue::None, "state manifestの外部保持 sha256 が必要"),
            (text_of("ABC"), "state manifestの外部保持 sha256 が必要"),
        ] {
            assert_eq!(message(load_state(&mut held, &state, &expected)), reason);
        }
        // 中身を書き換えて sha256 をそろえても、自分の値で見つかる。
        let raw = br#"{"a":1,"manifest_sha256":"0"}"#;
        dir.write("state/manifest.json", raw);
        let found = message(load_state(&mut held, &state, &text_of(&sha_hex(raw))));
        assert_eq!(found, "state manifest の自己 sha256 が一致しない");
    }

    /// 決まった地点を失敗させる。
    struct FailAt(&'static str);

    impl Inject for FailAt {
        fn at(&mut self, site: &'static str, phase: Phase, _: Option<&Cps>) -> Option<i32> {
            (site == self.0 && phase == Phase::Before).then_some(5)
        }
    }

    #[test]
    fn a_failed_write_leaves_no_temporary_file() {
        for site in [
            sites::WRITE_MANIFEST_WRITE,
            sites::WRITE_MANIFEST_FSYNC,
            sites::WRITE_MANIFEST_REPLACE,
        ] {
            let dir = Scratch::new();
            let mut held = guard();
            held.inject = Box::new(FailAt(site));
            let found = message(write_state(&mut held, &dir.path("state"), &dict("{}")));
            assert!(
                found.starts_with("state を安全に書けない: [Errno 5]"),
                "{found}"
            );
            assert!(names(&dir, "state").is_empty(), "{site}");
        }
    }

    #[test]
    fn an_output_must_be_new_and_stay_under_reviews_inside_the_root() {
        let dir = Scratch::new();
        dir.write("repo/.claude/reviews/old", b"x");
        std::os::unix::fs::symlink("none", dir.0.join("dangling")).unwrap();
        std::os::unix::fs::symlink("repo", dir.0.join("to-repo")).unwrap();
        let root = dir.path("repo");
        let mut held = guard();
        for good in ["outside", "repo/.claude/reviews/new"] {
            safe_output(&mut held, &dir.path(good), &root).unwrap();
        }
        let used = "出力先は未使用のパスが必要";
        let parent = "出力先の親が安全なディレクトリでない";
        for (name, reason) in [
            ("repo/.claude/reviews/old", used),
            ("dangling", used),
            ("to-repo/new", parent),
            ("none/new", parent),
            ("repo/new", "管理ルート内の出力は reviews 配下に限る"),
        ] {
            let found = message(safe_output(&mut held, &dir.path(name), &root));
            assert_eq!(found, reason, "{name}");
        }
    }
}
