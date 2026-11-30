//! 旧版の実体の確かめ(`host-check.py`:123-203): `identity`・`parse_identity`・`same`。
//!
//! 呼出しの深さ(`RecursionError` の境目)は、旧版のフレームの深さで数える(`<module>` が 1、`main` が 2)。
//! `identity` は `main` から 3(`same --hash` では 4)、`parse_identity` は 3。
use super::fs::{
    self, CHUNK, MAX_BINARY, dev_value, file_identity, fstat, ino_value, is_regular, ns_value,
    open_dir_chain, open_read_at, read_into, split, stat_at,
};
use super::py::{ctx, is_hex64, py_str};
use super::realpath::realpath;
use super::runtime::Cx;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{Hooks, loads_str};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::{PyDict, PyInt, PyValue};
use dev_workflow_core::loop_state::CodepointString;
use sha2::{Digest, Sha256};
use std::os::fd::AsFd;

/// `IDENTITY_KEYS`(比べる順)。
pub const IDENTITY_KEYS: [&str; 9] = [
    "realpath", "dev", "ino", "mode", "size", "mtime_ns", "ctime_ns", "sha256", "kind",
];

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

fn str_value(text: &[u32]) -> PyValue {
    PyValue::Str(CodepointString::try_from_codepoints(text.to_vec()).expect("範囲内"))
}

/// 旧版の `identity(path)`。`d` は `identity` のフレームの深さ。戻りは 9 つの鍵の dict(鍵の順は旧版の組み立ての順)。
pub fn identity(cx: &Cx<'_>, path: &PyValue, d: usize) -> Result<PyDict, PyException> {
    let Some(text) = path
        .as_str()
        .filter(|t| t.as_codepoints().first() == Some(&0x2f))
    else {
        return Err(stop("ホスト CLI は絶対パスで渡す"));
    };
    let real = realpath(cx, text.as_codepoints(), d)?;
    let parts = split(&str_value(&real))?;
    let name = &parts[parts.len() - 1];
    let fd = open_dir_chain(cx, &parts[..parts.len() - 1])?;
    let before = stat_at(cx, fd.as_fd(), name)?;
    if !is_regular(before.mode) || before.mode & 0o111 == 0 {
        return Err(stop("ホスト CLI の実体が実行できる通常ファイルでない"));
    }
    if before.size > MAX_BINARY {
        return Err(stop("ホスト CLI の実体が大きすぎる"));
    }
    let (digest, head, after) = {
        let exe = open_read_at(cx, fd.as_fd(), name)?;
        if file_identity(&fstat(cx, exe.as_fd())?) != file_identity(&before) {
            return Err(stop("ホスト CLI の実体が開く間に変わった"));
        }
        let mut digest = Sha256::new();
        let mut left = usize::try_from(before.size).unwrap_or(0);
        let deadline = cx.inject.monotonic() + cx.inject.max_seconds();
        let mut head: Vec<u8> = Vec::new();
        let mut buffer = vec![0u8; left.min(CHUNK)];
        while left > 0 {
            if cx.inject.monotonic() > deadline {
                return Err(stop("ホスト CLI の実体の hash が時間の上限を超えた"));
            }
            let want = left.min(CHUNK);
            let count = read_into(cx, exe.as_fd(), &mut buffer[..want])?;
            if count == 0 {
                return Err(stop("ホスト CLI の実体が読み取り中に短くなった"));
            }
            digest.update(&buffer[..count]);
            if head.len() < 4 {
                let need = (4 - head.len()).min(count);
                head.extend_from_slice(&buffer[..need]);
            }
            left -= count;
        }
        let mut extra = [0u8; 1];
        if read_into(cx, exe.as_fd(), &mut extra)? > 0 {
            return Err(stop("ホスト CLI の実体が読み取り中に大きくなった"));
        }
        let after = fstat(cx, exe.as_fd())?;
        (digest, head, after)
    };
    let again = stat_at(cx, fd.as_fd(), name)?;
    drop(fd);
    if file_identity(&after) != file_identity(&before)
        || file_identity(&again) != file_identity(&before)
    {
        return Err(stop("ホスト CLI の実体が読み取り中に変わった"));
    }
    let kind = if head == b"\x7fELF" {
        "elf"
    } else if head.starts_with(b"#!") {
        "script"
    } else {
        "other"
    };
    let mut out = PyDict::new();
    out.insert_str("realpath", str_value(&real));
    out.insert_str("dev", PyValue::Int(dev_value(&before)));
    out.insert_str("ino", PyValue::Int(ino_value(&before)));
    out.insert_str(
        "mode",
        PyValue::Int(PyInt::from_i64(i64::from(before.mode))),
    );
    out.insert_str("size", PyValue::Int(PyInt::from_i64(before.size)));
    out.insert_str("mtime_ns", PyValue::Int(ns_value(before.mtime_ns)));
    out.insert_str("ctime_ns", PyValue::Int(ns_value(before.ctime_ns)));
    out.insert_str(
        "sha256",
        PyValue::from(format!("{:x}", digest.finalize()).as_str()),
    );
    out.insert_str("kind", PyValue::from(kind));
    Ok(out)
}

/// 旧版の `parse_identity(text)`。`text` は引数の値(文字列。`--identity=--` は空の list)。
pub fn parse_identity(text: &PyValue) -> Result<PyDict, PyException> {
    let Some(text) = text.as_str() else {
        return Err(PyException::type_error(&format!(
            "the JSON object must be str, bytes or bytearray, not {}",
            text.type_name()
        )));
    };
    let value = match loads_str(text.as_codepoints(), Hooks::None, ctx(3)) {
        Ok(value) => value,
        Err(error) if error.is_instance("ValueError") => {
            return Err(stop("保持した実体の値を読めない").without_context());
        }
        Err(error) => return Err(error),
    };
    let shape = || stop("保持した実体の値の形が違う");
    let Some(dict) = value.as_dict() else {
        return Err(shape());
    };
    if dict.len() != IDENTITY_KEYS.len() || !IDENTITY_KEYS.iter().all(|k| dict.contains_str(k)) {
        return Err(shape());
    }
    let get = |key: &str| dict.get_str(key).expect("鍵は揃っている");
    if !get("realpath").is_str() || !is_hex64(&py_str(get("sha256"))?) {
        return Err(shape());
    }
    if !["elf", "script", "other"].iter().any(|kind| {
        get("kind")
            .as_str()
            .is_some_and(|s| s.as_codepoints() == cps(kind))
    }) {
        return Err(shape());
    }
    for key in &IDENTITY_KEYS[1..IDENTITY_KEYS.len() - 2] {
        if !matches!(get(key), PyValue::Int(_)) {
            return Err(shape());
        }
    }
    Ok(dict.clone())
}

/// 旧版の `same(path, held, full)`。`path` は `--host` の値。
pub fn same(cx: &Cx<'_>, path: &PyValue, held: &PyDict, full: bool) -> Result<(), PyException> {
    let held_real = held.get_str("realpath").expect("鍵は揃っている");
    let changed = || stop("ホスト CLI の実体のパスが変わった");
    if path.py_ne(held_real) {
        return Err(changed());
    }
    let text = path.as_str().expect("保持した realpath と同じ文字列");
    let real = realpath(cx, text.as_codepoints(), 3)?;
    if str_value(&real).py_ne(held_real) {
        return Err(changed());
    }
    let now = if full {
        identity(cx, path, 4)?
    } else {
        let parts = split(path)?;
        let fd = open_dir_chain(cx, &parts[..parts.len() - 1])?;
        let st = fs::stat_at(cx, fd.as_fd(), &parts[parts.len() - 1])?;
        drop(fd);
        let mut now = held.clone();
        now.insert_str("dev", PyValue::Int(dev_value(&st)));
        now.insert_str("ino", PyValue::Int(ino_value(&st)));
        now.insert_str("mode", PyValue::Int(PyInt::from_i64(i64::from(st.mode))));
        now.insert_str("size", PyValue::Int(PyInt::from_i64(st.size)));
        now.insert_str("mtime_ns", PyValue::Int(ns_value(st.mtime_ns)));
        now.insert_str("ctime_ns", PyValue::Int(ns_value(st.ctime_ns)));
        now
    };
    for key in IDENTITY_KEYS {
        let a = now.get_str(key).expect("鍵は揃っている");
        let b = held.get_str(key).expect("鍵は揃っている");
        if a.py_ne(b) {
            return Err(stop(&format!("ホスト CLI の実体が確認した時と違う({key})")));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{OnceAt, Scratch, isolated, plain_env, serial};
    use super::super::runtime::{Inject, Phase, Plain, Site};
    use super::*;
    use crate::commands::environment_guard::pyjson::{DumpOptions, dumps};
    use crate::commands::environment_guard::pystr::to_string;
    use std::cell::RefCell;
    use std::os::unix::fs::PermissionsExt;

    fn message(error: &PyException) -> String {
        format!(
            "{}: {}",
            error.type_name,
            to_string(error.message.as_codepoints())
        )
    }

    fn with_cx<T>(inject: &dyn Inject, body: impl FnOnce(&Cx<'_>) -> T) -> T {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx { inject, env: &env };
        body(&cx)
    }

    fn host(scratch: &Scratch, name: &str, body: &[u8], mode: u32) -> PyValue {
        let path = scratch.path(name);
        std::fs::write(&path, body).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
        scratch.text(name)
    }

    fn json(value: &PyDict) -> String {
        to_string(&dumps(&PyValue::Dict(value.clone()), DumpOptions::SORT_KEY, ctx(2)).unwrap())
    }

    #[test]
    fn identity_reports_the_entity_and_its_kind() {
        let scratch = Scratch::new("identity");
        with_cx(&Plain, |cx| {
            for (body, kind) in [
                (&b"\x7fELFx"[..], "elf"),
                (b"#!/bin/sh\n", "script"),
                (b"#", "other"),
                (b"", "other"),
                (b"\x7fEL", "other"),
            ] {
                let path = host(&scratch, "h", body, 0o755);
                let value = identity(cx, &path, 3).unwrap();
                let text = json(&value);
                assert!(text.contains(&format!("\"kind\": \"{kind}\"")), "{text}");
                let digest = format!("{:x}", Sha256::digest(body));
                assert!(text.contains(&digest));
                assert!(text.starts_with("{\"ctime_ns\": "));
                assert!(text.contains("\"mode\": 33261"));
                // 旧版の parse_identity が読める形(9 つの鍵と型)。
                let held = parse_identity(&PyValue::from(text.as_str())).unwrap();
                same(cx, &path, &held, true).unwrap();
                same(cx, &path, &held, false).unwrap();
            }
            let path = host(&scratch, "plain", b"x", 0o644);
            assert_eq!(
                message(&identity(cx, &path, 3).unwrap_err()),
                "Stop: ホスト CLI の実体が実行できる通常ファイルでない"
            );
            assert_eq!(
                message(&identity(cx, &PyValue::from("rel/h"), 3).unwrap_err()),
                "Stop: ホスト CLI は絶対パスで渡す"
            );
            assert_eq!(
                message(&identity(cx, &PyValue::List(vec![]), 3).unwrap_err()),
                "Stop: ホスト CLI は絶対パスで渡す"
            );
            assert_eq!(
                message(&identity(cx, &PyValue::from("/"), 3).unwrap_err()),
                "Stop: 正規化されていないパス"
            );
            assert_eq!(
                message(&identity(cx, &scratch.text("nonexist"), 3).unwrap_err()),
                "FileNotFoundError: [Errno 2] No such file or directory: 'nonexist'"
            );
        });
    }

    #[test]
    fn identity_rejects_entities_over_2_gib_before_reading() {
        let scratch = Scratch::new("big");
        let path = scratch.path("big");
        let file = std::fs::File::create(&path).unwrap();
        file.set_len(2 * 1024 * 1024 * 1024 + 1).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        with_cx(&Plain, |cx| {
            assert_eq!(
                message(&identity(cx, &scratch.text("big"), 3).unwrap_err()),
                "Stop: ホスト CLI の実体が大きすぎる"
            );
        });
    }

    /// 単調な時計を読むたびに進める差し込み(偽の読み取りで時計を進める)。
    struct Clock {
        values: RefCell<Vec<f64>>,
        reads: RefCell<usize>,
    }

    impl Inject for Clock {
        fn monotonic(&self) -> f64 {
            let mut values = self.values.borrow_mut();
            if values.len() > 1 {
                values.remove(0)
            } else {
                values[0]
            }
        }
        fn at(&self, site: Site, phase: Phase) {
            if site == Site::Read && phase == Phase::Before {
                *self.reads.borrow_mut() += 1;
            }
        }
    }

    #[test]
    fn the_deadline_uses_the_monotonic_clock_before_each_read() {
        let scratch = Scratch::new("deadline");
        let path = host(&scratch, "h", &vec![b'x'; CHUNK * 3], 0o755);
        // 期限は「最初の値 + 120」。2 回目の読みの前に 121 へ進むと、2 回目は読まない。
        let clock = Clock {
            values: RefCell::new(vec![0.0, 0.0, 121.0]),
            reads: RefCell::new(0),
        };
        with_cx(&clock, |cx| {
            assert_eq!(
                message(&identity(cx, &path, 3).unwrap_err()),
                "Stop: ホスト CLI の実体の hash が時間の上限を超えた"
            );
        });
        assert_eq!(*clock.reads.borrow(), 1);
        // ちょうど期限の値は超えていない(`>` で比べる)。
        let clock = Clock {
            values: RefCell::new(vec![0.0, 120.0]),
            reads: RefCell::new(0),
        };
        with_cx(&clock, |cx| identity(cx, &path, 3).unwrap());
        // 大きさ 0 なら時計を見ない。
        let empty = host(&scratch, "e", b"", 0o755);
        let clock = Clock {
            values: RefCell::new(vec![0.0, 1e9]),
            reads: RefCell::new(0),
        };
        with_cx(&clock, |cx| identity(cx, &empty, 3).unwrap());
    }

    /// 自分へ `SIGINT` を送るので、別プロセスで流す(`isolated`)。
    #[test]
    fn a_sigint_in_the_read_loop_stops_reading() {
        if !isolated(module_path!(), "a_sigint_in_the_read_loop_stops_reading") {
            return;
        }
        let scratch = Scratch::new("sigint");
        let path = host(&scratch, "h", &vec![b'x'; CHUNK * 3], 0o755);
        let reads = std::rc::Rc::new(RefCell::new(0usize));
        let counter = reads.clone();
        struct Count(std::rc::Rc<RefCell<usize>>, Box<dyn Fn(usize)>);
        impl Inject for Count {
            fn at(&self, site: Site, phase: Phase) {
                if site == Site::Read && phase == Phase::After {
                    *self.0.borrow_mut() += 1;
                    (self.1)(*self.0.borrow());
                }
            }
        }
        // 1 回目の読みの後に SIGINT の印が立つ(差し込みの直後に見る)。
        let env = plain_env();
        let _serial = serial();
        dev_workflow_platform::environment_guard::take_sigint();
        // 入れたか、既に入っている(扱いが `Handler`)ときに本体を流す。SIGINT を無視した環境だけ飛ばす(印が立たない)。
        let installed = dev_workflow_platform::environment_guard::install_sigint_handler()
            .unwrap_or(false)
            || dev_workflow_platform::environment_guard::signal_disposition(
                dev_workflow_platform::environment_guard::SIGINT,
            )
            .ok()
                == Some(dev_workflow_platform::environment_guard::Disposition::Handler);
        let inject = Count(
            counter,
            Box::new(|n| {
                if n == 1 {
                    dev_workflow_platform::loop_state::signal::raise_interrupt();
                }
            }),
        );
        if installed {
            let cx = Cx {
                inject: &inject,
                env: &env,
            };
            let error = identity(&cx, &path, 3).unwrap_err();
            assert_eq!(error.type_name, "KeyboardInterrupt");
            assert_eq!(*reads.borrow(), 1);
        }
    }

    #[test]
    fn changes_while_opening_and_reading_are_reported() {
        let scratch = Scratch::new("change");
        let path = host(&scratch, "h", b"#!x", 0o755);
        let file = scratch.path("h");
        let nth = scratch.0.components().count() + 1;
        let grow = file.clone();
        let inject = OnceAt {
            site: Site::Open,
            phase: Phase::After,
            nth,
            seen: RefCell::new(0),
            action: Box::new(move || std::fs::write(&grow, b"#!xy").unwrap()),
        };
        with_cx(&inject, |cx| {
            assert_eq!(
                message(&identity(cx, &path, 3).unwrap_err()),
                "Stop: ホスト CLI の実体が開く間に変わった"
            );
        });
        std::fs::write(&file, b"#!x").unwrap();
        let shrink = file.clone();
        let inject = OnceAt {
            site: Site::Read,
            phase: Phase::Before,
            nth: 1,
            seen: RefCell::new(0),
            action: Box::new(move || {
                std::fs::OpenOptions::new()
                    .write(true)
                    .open(&shrink)
                    .unwrap()
                    .set_len(0)
                    .unwrap()
            }),
        };
        with_cx(&inject, |cx| {
            assert_eq!(
                message(&identity(cx, &path, 3).unwrap_err()),
                "Stop: ホスト CLI の実体が読み取り中に短くなった"
            );
        });
        std::fs::write(&file, b"#!x").unwrap();
        let grow = file.clone();
        let inject = OnceAt {
            site: Site::Read,
            phase: Phase::Before,
            nth: 2,
            seen: RefCell::new(0),
            action: Box::new(move || {
                use std::io::Write;
                std::fs::OpenOptions::new()
                    .append(true)
                    .open(&grow)
                    .unwrap()
                    .write_all(b"z")
                    .unwrap()
            }),
        };
        with_cx(&inject, |cx| {
            assert_eq!(
                message(&identity(cx, &path, 3).unwrap_err()),
                "Stop: ホスト CLI の実体が読み取り中に大きくなった"
            );
        });
    }

    #[test]
    fn parse_identity_checks_the_shape_in_order() {
        let base = r#""realpath": "/x", "dev": 1, "ino": 2, "mode": 3, "size": 4, "mtime_ns": 5, "ctime_ns": 6"#;
        let read = |text: &str| {
            parse_identity(&PyValue::from(text))
                .map(|_| ())
                .map_err(|e| message(&e))
        };
        let sha = "a".repeat(64);
        assert!(
            read(&format!(
                "{{{base}, \"sha256\": \"{sha}\", \"kind\": \"elf\"}}"
            ))
            .is_ok()
        );
        // 64 桁の整数の sha256 も `str()` で通る。
        assert!(
            read(&format!(
                "{{{base}, \"sha256\": {}, \"kind\": \"other\"}}",
                "1".repeat(64)
            ))
            .is_ok()
        );
        for bad in [
            format!("{{{base}, \"sha256\": \"{sha}\", \"kind\": \"x\"}}"),
            format!(
                "{{{base}, \"sha256\": \"{}\", \"kind\": \"elf\"}}",
                "A".repeat(64)
            ),
            format!("{{{base}, \"sha256\": \"{sha}\"}}"),
            format!("{{{base}, \"sha256\": \"{sha}\", \"kind\": \"elf\", \"x\": 1}}"),
            format!(
                "{{{}, \"sha256\": \"{sha}\", \"kind\": \"elf\"}}",
                base.replace("\"dev\": 1", "\"dev\": true")
            ),
            format!(
                "{{{}, \"sha256\": \"{sha}\", \"kind\": \"elf\"}}",
                base.replace("\"dev\": 1", "\"dev\": 1.0")
            ),
            format!(
                "{{{}, \"sha256\": \"{sha}\", \"kind\": \"elf\"}}",
                base.replace("\"/x\"", "1")
            ),
            "[]".to_owned(),
        ] {
            assert_eq!(
                read(&bad).unwrap_err(),
                "Stop: 保持した実体の値の形が違う",
                "{bad}"
            );
        }
        for bad in ["", "{", "\u{feff}{}", &format!("[{}]", "9".repeat(4301))] {
            assert_eq!(
                read(bad).unwrap_err(),
                "Stop: 保持した実体の値を読めない",
                "{bad}"
            );
        }
        assert_eq!(
            message(&parse_identity(&PyValue::List(vec![])).unwrap_err()),
            "TypeError: the JSON object must be str, bytes or bytearray, not list"
        );
    }

    #[test]
    fn same_compares_the_keys_in_order() {
        let scratch = Scratch::new("same");
        let path = host(&scratch, "h", b"#!a", 0o755);
        with_cx(&Plain, |cx| {
            let mut held = identity(cx, &path, 3).unwrap();
            assert_eq!(
                message(&same(cx, &PyValue::from("/other"), &held, false).unwrap_err()),
                "Stop: ホスト CLI の実体のパスが変わった"
            );
            held.insert_str("kind", PyValue::from("elf"));
            same(cx, &path, &held, false).unwrap();
            assert_eq!(
                message(&same(cx, &path, &held, true).unwrap_err()),
                "Stop: ホスト CLI の実体が確認した時と違う(kind)"
            );
            held.insert_str("size", PyValue::from(99i64));
            held.insert_str("ino", PyValue::from(1i64));
            assert_eq!(
                message(&same(cx, &path, &held, false).unwrap_err()),
                "Stop: ホスト CLI の実体が確認した時と違う(ino)"
            );
        });
    }
}
