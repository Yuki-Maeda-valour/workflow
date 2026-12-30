//! `git` の起動と、`--ref` の確かめと、commit の中の profile の読み取り(旧版 32〜72・156〜185 行)。
use super::process::{Launch, is_child_failure, launch, through};
use super::{Component, MAX_PROFILE_BYTES, PROFILE_PATH, caused, profile_error, sites};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pystr::{cps, encode_error, encode_fs};

/// `bytes.strip()`・`bytes.split()` の空白(C の `isspace`)。
fn blank(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c)
}

fn strip(raw: &[u8]) -> &[u8] {
    let start = raw.iter().position(|&b| !blank(b)).unwrap_or(raw.len());
    let end = raw
        .iter()
        .rposition(|&b| !blank(b))
        .map_or(start, |i| i + 1);
    &raw[start..end]
}

/// `raw.decode("ascii")`。
fn ascii(raw: &[u8]) -> Result<&str, PyException> {
    match raw.iter().position(|byte| !byte.is_ascii()) {
        None => Ok(std::str::from_utf8(raw).expect("ASCII")),
        Some(at) => Err(PyException::new(
            "UnicodeDecodeError",
            &format!(
                "'ascii' codec can't decode byte 0x{:02x} in position {at}: ordinal not in range(128)",
                raw[at]
            ),
        )),
    }
}

pub(super) fn is_oid(text: &[u8], length: usize) -> bool {
    text.len() == length && text.iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// 旧版 `git`(32 行)。
fn git(run: &mut Component<'_>, args: &[&str]) -> Result<Vec<u8>, PyException> {
    let root = encode_fs(&run.root).map_err(|failure| encode_error(&failure))?;
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), root];
    let fixed = [
        "--no-pager",
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=",
        "-c",
        "core.hooksPath=/dev/null",
    ];
    argv.extend(fixed.iter().chain(args).map(|arg| arg.as_bytes().to_vec()));
    let mut env = run.environ.clone();
    env.insert(b"GIT_NO_LAZY_FETCH", b"1");
    let spec = Launch {
        args: &argv,
        env: &env,
        executable: None,
        input: None,
        seconds: run.git_timeout,
    };
    let subject = cps(args[0]);
    let done = through(run.inject, sites::SECRET_GIT, Some(&subject), || {
        launch(&spec)
    })
    .map_err(|error| {
        if is_child_failure(&error) {
            caused("profile の git 読取が時間内に完了しない", error)
        } else {
            error
        }
    })?;
    if done.returncode != 0 {
        return Err(profile_error("profile の git 読取に失敗した"));
    }
    Ok(done.stdout)
}

/// 旧版 `hash_length`(51 行)。
pub(super) fn hash_length(run: &mut Component<'_>) -> Result<usize, PyException> {
    match strip(&git(run, &["rev-parse", "--show-object-format"])?) {
        b"sha1" => Ok(40),
        b"sha256" => Ok(64),
        _ => Err(profile_error("object format を確認できない")),
    }
}

/// 旧版 `commit_ref`(60 行)。空の tree は `None`。
pub(super) fn commit_ref(
    run: &mut Component<'_>,
    value: &[u32],
    length: usize,
) -> Result<Option<String>, PyException> {
    let name: Option<String> = value.iter().map(|&c| char::from_u32(c)).collect();
    let Some(name) = name.filter(|name| is_oid(name.as_bytes(), length)) else {
        return Err(profile_error(
            "--secret-profile-ref は完全な小文字の OID でなければならない",
        ));
    };
    let empty = git(run, &["hash-object", "-t", "tree", "/dev/null"])?;
    if name == ascii(strip(&empty))? {
        return Ok(None);
    }
    let commit = format!("{name}^{{commit}}");
    let resolved = git(run, &["rev-parse", "--verify", "--quiet", &commit]).map_err(|error| {
        if error.type_name == super::PROFILE_ERROR {
            caused("--secret-profile-ref が commit に解決できない", error)
        } else {
            error
        }
    })?;
    if ascii(strip(&resolved))? != name {
        return Err(profile_error("--secret-profile-ref の OID が一致しない"));
    }
    Ok(Some(name))
}

/// 旧版 `ref_profile`(156 行)。profile の無い commit は `None`。
pub(super) fn ref_profile(
    run: &mut Component<'_>,
    name: &str,
) -> Result<Option<Vec<u8>>, PyException> {
    let listed = git(run, &["ls-tree", "-z", name, "--", PROFILE_PATH])?;
    if listed.is_empty() {
        return Ok(None);
    }
    let Some(record) = listed.strip_suffix(b"\0").filter(|r| !r.contains(&0)) else {
        return Err(profile_error("基準 profile の形式を確認できない"));
    };
    let Some(oid) = regular_blob(record) else {
        return Err(profile_error("基準 profile が通常ファイルでない"));
    };
    let size = git(run, &["cat-file", "-s", &oid])?;
    let size = strip(&size);
    let size = (size.len() <= 10 && !size.is_empty() && size.iter().all(u8::is_ascii_digit))
        .then(|| ascii(size).ok()?.parse::<usize>().ok())
        .flatten()
        .filter(|&size| size <= MAX_PROFILE_BYTES);
    let Some(size) = size else {
        return Err(profile_error("基準 profile の大きさを確認できない"));
    };
    let raw = git(run, &["cat-file", "blob", &oid])?;
    if raw.len() != size {
        return Err(profile_error("基準 profile の大きさが一致しない"));
    }
    Ok(Some(raw))
}

/// `ls-tree` の 1 項目が、profile の通常ファイルなら、その番号。
fn regular_blob(record: &[u8]) -> Option<String> {
    let at = record.iter().position(|&byte| byte == b'\t')?;
    let fields: Vec<&[u8]> = record[..at]
        .split(|&byte| blank(byte))
        .filter(|field| !field.is_empty())
        .collect();
    let [mode, b"blob", oid] = fields[..] else {
        return None;
    };
    let regular = matches!(mode, b"100644" | b"100755")
        && record[at + 1..] == *PROFILE_PATH.as_bytes()
        && (is_oid(oid, 40) || is_oid(oid, 64));
    regular.then(|| String::from_utf8(oid.to_vec()).ok())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_regular_blob_of_the_fixed_path_is_read() {
        let oid = "a".repeat(40);
        let path = PROFILE_PATH;
        let found = |text: String| regular_blob(text.as_bytes());
        assert_eq!(
            found(format!("100644 blob {oid}\t{path}")),
            Some(oid.clone())
        );
        assert!(found(format!("100755\x0bblob  {}\t{path}", "0".repeat(64))).is_some());
        for text in [
            format!("120000 blob {oid}\t{path}"),
            format!("100644 commit {oid}\t{path}"),
            format!("100644 blob {oid}\t{path}x"),
            format!("100644 blob {}\t{path}", "A".repeat(40)),
            format!("100644 blob {}\t{path}", "a".repeat(41)),
            format!("100644 blob {oid} x\t{path}"),
            format!("100644 blob {oid} {path}"),
        ] {
            assert_eq!(found(text.clone()), None, "{text}");
        }
    }

    #[test]
    fn bytes_are_stripped_and_decoded_like_python() {
        assert_eq!(strip(b" \x0b\x0ca b\r\n"), b"a b");
        assert_eq!(strip(b" \t"), b"");
        assert_eq!(ascii(b"ab"), Ok("ab"));
        let error = ascii(b"a\xe3").unwrap_err();
        assert_eq!(error.type_name, "UnicodeDecodeError");
    }
}
