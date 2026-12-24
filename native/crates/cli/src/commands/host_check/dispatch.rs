//! 旧版の `main` の `try` の中(`host-check.py`:2187-2220)。引数の値を Python の値にして、各コマンドの本体を呼ぶ。
//!
//! 引数の評価の順は旧版のまま(例: `same(a.host, parse_identity(a.identity), a.hash)` は `parse_identity` が先に止まる)。
//! `--x=--` の値は旧版で空の list になり、その値のまま各関数へ渡る(`AttributeError`・`TypeError` などになる)。
//! `grants`・`component-policy`・`init-sanitize` は、引数の解析の後に境界の印で止まる(検査専用の入口だけの動き。
//! 旧版に無い終了コード 99)。
use super::args::{ArgValue, Command, Namespace, Parsed};
use super::identity::{identity, parse_identity, same};
use super::probe::probe_judge;
use super::proof::{Digests, WriteArgs, load_proof, proof_match, proof_write};
use super::py::{ctx, encode_strict, one_line, strict_json};
use super::runtime::Cx;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, Hooks, dumps, loads_str};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::PyValue;
use crate::commands::environment_guard::runtime::PyStream;

/// 境界の印の終了コード。
pub const BOUNDARY_EXIT: i64 = 99;

fn arg_value(value: &ArgValue) -> PyValue {
    match value {
        ArgValue::Str(text) => PyValue::Str(text.clone()),
        ArgValue::Int(int) => PyValue::Int(int.clone()),
        ArgValue::EmptyList => PyValue::List(Vec::new()),
    }
}

/// `a.<dest>`(`store`。既定は `None`)。
fn arg(ns: &Namespace, dest: &str) -> PyValue {
    ns.value(dest).map_or(PyValue::None, arg_value)
}

/// `a.<dest>`(`append`。既定は `[]`)。
fn arg_list(ns: &Namespace, dest: &str) -> PyValue {
    PyValue::List(ns.many(dest).iter().map(arg_value).collect())
}

/// `json.dumps(value, sort_keys=True)` を `main` から。
fn dumps_sorted(value: PyValue) -> Result<Vec<u32>, PyException> {
    dumps(&value, DumpOptions::SORT_KEY, ctx(2))
}

/// `main` の `try` の中。成功は `main` の戻り値(0)。
pub fn dispatch(
    parsed: &Parsed,
    cx: &Cx<'_>,
    stdout: &mut PyStream<'_>,
    stderr: &mut PyStream<'_>,
) -> Result<i64, PyException> {
    let ns = &parsed.namespace;
    match parsed.command {
        Command::Identity => {
            let value = identity(cx, &arg(ns, "host"), 3)?;
            let line = dumps_sorted(PyValue::Dict(value))?;
            cx.print(stdout, &line)?;
        }
        Command::Same => {
            let host = arg(ns, "host");
            let held = parse_identity(&arg(ns, "identity"))?;
            same(cx, &host, &held, ns.flag("hash"))?;
        }
        Command::ProofGet => {
            let store = arg(ns, "store");
            let held = parse_identity(&arg(ns, "identity"))?;
            let (component, policy) = (arg(ns, "component_sha256"), arg(ns, "policy_sha256"));
            let digests = Digests {
                component: (!matches!(component, PyValue::None)).then_some(&component),
                policy: (!matches!(policy, PyValue::None)).then_some(&policy),
            };
            let (path, _) = load_proof(cx, &store, &held, &arg(ns, "shape"), &digests, 3)?;
            cx.print(stdout, &path)?;
        }
        Command::ProofMatch => {
            let store = arg(ns, "store");
            let held = parse_identity(&arg(ns, "identity"))?;
            let (component, policy) = (arg(ns, "component_sha256"), arg(ns, "policy_sha256"));
            let digests = Digests {
                component: Some(&component),
                policy: Some(&policy),
            };
            let files = (&arg(ns, "version_file"), &arg(ns, "help_file"));
            let (path, value) = proof_match(cx, &store, &held, &arg(ns, "shape"), files, &digests)?;
            // f"{path}\t{one_line(value.get('host_version', ''), 120)}\t{one_line(value['probe'].get('date', ''), 40)}"
            let mut line = path;
            line.push(0x09);
            let version = value
                .get_str("host_version")
                .cloned()
                .unwrap_or_else(|| PyValue::from(""));
            line.extend(one_line(&version, 120)?);
            line.push(0x09);
            let probe = value
                .get_str("probe")
                .and_then(PyValue::as_dict)
                .expect("load_proof が確かめた");
            let date = probe
                .get_str("date")
                .cloned()
                .unwrap_or_else(|| PyValue::from(""));
            line.extend(one_line(&date, 40)?);
            cx.print(stdout, &line)?;
        }
        Command::ProbeJudge => {
            let value = probe_judge(cx, &arg(ns, "out"), &arg(ns, "permlog"), &arg(ns, "target"))?;
            let line = dumps_sorted(PyValue::Dict(value))?;
            cx.print(stdout, &line)?;
        }
        Command::ProofWrite => {
            // probe = json.loads(a.probe)
            let probe = match arg(ns, "probe") {
                PyValue::Str(text) => loads_str(text.as_codepoints(), Hooks::None, ctx(2))?,
                other => {
                    return Err(PyException::type_error(&format!(
                        "the JSON object must be str, bytes or bytearray, not {}",
                        other.type_name()
                    )));
                }
            };
            let Some(probe) = probe.as_dict() else {
                return Err(PyException::stop("確認の結果の形が違う"));
            };
            // init_evidence = strict_json(a.init_evidence.encode('utf-8'), 'init の縮約証拠')
            let raw = match arg(ns, "init_evidence") {
                PyValue::Str(text) => encode_strict(text.as_codepoints())?,
                other => {
                    return Err(PyException::new(
                        "AttributeError",
                        &format!("'{}' object has no attribute 'encode'", other.type_name()),
                    ));
                }
            };
            let init_evidence = strict_json(
                &raw,
                "init の縮約証拠 の JSON の鍵が重複している",
                "init の縮約証拠 を JSON として読めない",
                2,
            )?;
            let store = arg(ns, "store");
            let held = parse_identity(&arg(ns, "identity"))?;
            let args = WriteArgs {
                store: &store,
                held: &held,
                shape: &arg(ns, "shape"),
                version_file: &arg(ns, "version_file"),
                help_file: &arg(ns, "help_file"),
                probe,
                plugin_version: &arg(ns, "plugin_version"),
                component: &arg(ns, "component_sha256"),
                policy: &arg(ns, "policy_sha256"),
                public_names: &arg_list(ns, "public_name"),
                resolver_version: &arg(ns, "resolver_version"),
                init_evidence: &init_evidence,
            };
            let path = proof_write(cx, &args)?;
            cx.print(stdout, &path)?;
        }
        Command::Grants | Command::ComponentPolicy | Command::InitSanitize => {
            let mut line = cps("ERROR [r4h-1-boundary] ");
            line.extend(cps(parsed.command.name()));
            line.extend(cps(" の本体は R4H-2・R4H-3 で移す"));
            cx.print(stderr, &line)?;
            return Ok(BOUNDARY_EXIT);
        }
    }
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::super::fs::tests::{Scratch, isolated, plain_env, serial};
    use super::super::proof::tests::Fixed;
    use super::super::runtime::{Cx, HostEnv, Inject, run_main};
    use super::*;
    use crate::commands::environment_guard::runtime::StreamKind;
    use std::os::unix::fs::PermissionsExt;

    struct Run {
        code: i32,
        stdout: String,
        stderr: String,
    }

    fn run_with(inject: &dyn Inject, env: &HostEnv, args: &[String]) -> Run {
        let cx = Cx { inject, env };
        let args: Vec<Vec<u32>> = args.iter().map(|a| cps(a)).collect();
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let (code, _) = {
            let mut stdout = PyStream::new(&mut out, StreamKind::Stdout, false, 4096, false);
            let mut stderr = PyStream::new(&mut err, StreamKind::Stderr, false, 4096, false);
            run_main(&args, &cx, &mut stdout, &mut stderr, &mut |p, cx, o, e| {
                dispatch(p, cx, o, e)
            })
        };
        Run {
            code,
            stdout: String::from_utf8(out).unwrap(),
            stderr: String::from_utf8(err).unwrap(),
        }
    }

    fn run(args: &[&str]) -> Run {
        let env = plain_env();
        let args: Vec<String> = args.iter().map(|a| (*a).to_owned()).collect();
        run_with(&Fixed, &env, &args)
    }

    #[test]
    fn the_three_later_commands_stop_at_the_boundary() {
        let _serial = serial();
        let zero = "0".repeat(64);
        for (name, args) in [
            (
                "grants",
                vec![
                    "grants",
                    "--state",
                    "/s",
                    "--expect-sha256",
                    &zero,
                    "--user-settings",
                    "/u",
                ],
            ),
            (
                "component-policy",
                vec![
                    "component-policy",
                    "--state",
                    "/s",
                    "--expect-sha256",
                    &zero,
                ],
            ),
            (
                "init-sanitize",
                vec!["init-sanitize", "--state", "/s", "--expect-sha256", &zero],
            ),
        ] {
            let result = run(&args);
            assert_eq!(result.code, 99);
            assert_eq!(result.stdout, "");
            assert_eq!(
                result.stderr,
                format!("ERROR [r4h-1-boundary] {name} の本体は R4H-2・R4H-3 で移す\n")
            );
        }
        // 引数の誤りは境界の前に止まる。
        assert_eq!(run(&["grants"]).code, 2);
    }

    #[test]
    fn the_six_commands_run_end_to_end() {
        let _serial = serial();
        let scratch = Scratch::new("dispatch");
        let host = scratch.path("claude");
        std::fs::write(&host, b"\x7fELF").unwrap();
        std::fs::set_permissions(&host, std::fs::Permissions::from_mode(0o755)).unwrap();
        std::fs::write(scratch.path("version"), b"1.0\n").unwrap();
        std::fs::write(scratch.path("help"), b"h\n").unwrap();
        let host_text = host.to_str().unwrap();
        let identity = run(&["identity", "--host", host_text]);
        assert_eq!(identity.code, 0, "{}", identity.stderr);
        let held = identity.stdout.trim_end().to_owned();
        assert!(held.contains("\"kind\": \"elf\""));
        assert_eq!(
            run(&["same", "--host", host_text, "--identity", &held]).code,
            0
        );
        assert_eq!(
            run(&["same", "--host", host_text, "--identity", &held, "--hash"]).code,
            0
        );
        let store = scratch.path("store");
        let store_text = store.to_str().unwrap();
        let missing = run(&[
            "proof-get",
            "--store",
            store_text,
            "--identity",
            &held,
            "--shape",
            "s",
        ]);
        assert_eq!(missing.code, 3);
        assert!(
            missing
                .stderr
                .starts_with(&format!("ERROR [host-check] 証明が無い: {store_text}/"))
        );
        let hex = "a".repeat(64);
        let probe =
            r#"{"decision": "deny", "file_absent": true, "hook": "invoked", "tool": "Write"}"#;
        let version = scratch.path("version");
        let help = scratch.path("help");
        let written = run(&[
            "proof-write",
            "--store",
            store_text,
            "--identity",
            &held,
            "--shape",
            "s",
            "--version-file",
            version.to_str().unwrap(),
            "--help-file",
            help.to_str().unwrap(),
            "--probe",
            probe,
            "--plugin-version",
            "1.2.3",
            "--component-sha256",
            &hex,
            "--policy-sha256",
            &hex,
            "--init-evidence",
            "{\"init_schema\": 1, \"public_names\": [\"b\", \"a\"]}",
            "--public-name",
            "a",
            "--public-name",
            "b",
            "--resolver-version",
            "1",
        ]);
        assert_eq!(written.code, 0, "{}", written.stderr);
        let path = written.stdout.trim_end();
        assert_eq!(
            missing.stderr,
            format!("ERROR [host-check] 証明が無い: {path}\n")
        );
        let got = run(&[
            "proof-get",
            "--store",
            &format!("{store_text}//"),
            "--identity",
            &held,
            "--shape",
            "s",
        ]);
        assert_eq!((got.code, got.stdout.trim_end()), (0, path));
        let matched = run(&[
            "proof-match",
            "--store",
            store_text,
            "--identity",
            &held,
            "--shape",
            "s",
            "--version-file",
            version.to_str().unwrap(),
            "--help-file",
            help.to_str().unwrap(),
            "--component-sha256",
            &hex,
            "--policy-sha256",
            &hex,
        ]);
        assert_eq!(matched.code, 0, "{}", matched.stderr);
        // `<パス>\t<host_version>\t<probe.date>`(日時は差し込んだ 2026-11-27T00:00:00Z の現地時刻)。
        assert!(
            matched
                .stdout
                .starts_with(&format!("{path}\t1.0\t2026-11-2")),
            "{}",
            matched.stdout
        );
        assert!(matched.stdout.ends_with('\n'));
        let date = matched.stdout.trim_end().rsplit('\t').next().unwrap();
        assert_eq!(date.len(), 24);
        let target = scratch.path("target");
        std::fs::write(
            scratch.path("out"),
            format!(
                r#"{{"type": "result", "permission_denials": [{{"tool_name": "Write", "tool_input": {{"file_path": "{}"}}}}]}}"#,
                target.to_str().unwrap()
            ),
        )
        .unwrap();
        std::fs::write(
            scratch.path("log"),
            format!(
                r#"{{"tool_name": "Write", "subject": "{}", "decision": "deny"}}"#,
                target.to_str().unwrap()
            ),
        )
        .unwrap();
        let judged = run(&[
            "probe-judge",
            "--out",
            scratch.path("out").to_str().unwrap(),
            "--permlog",
            scratch.path("log").to_str().unwrap(),
            "--target",
            target.to_str().unwrap(),
        ]);
        assert_eq!(judged.code, 0, "{}", judged.stderr);
        assert_eq!(judged.stdout, format!("{probe}\n"));
    }

    /// 自分へ `SIGINT` を送るので、別プロセスで流す(`isolated`)。
    #[test]
    fn a_sigint_in_the_hash_loop_prints_nothing() {
        if !isolated(module_path!(), "a_sigint_in_the_hash_loop_prints_nothing") {
            return;
        }
        use super::super::runtime::{Phase, Site};
        struct AfterFirstRead(std::cell::Cell<usize>);
        impl Inject for AfterFirstRead {
            fn at(&self, site: Site, phase: Phase) {
                if site == Site::Read && phase == Phase::After {
                    self.0.set(self.0.get() + 1);
                    if self.0.get() == 1 {
                        dev_workflow_platform::loop_state::signal::raise_interrupt();
                    }
                }
            }
        }
        let _serial = serial();
        if !dev_workflow_platform::environment_guard::install_sigint_handler().unwrap_or(false)
            && dev_workflow_platform::environment_guard::signal_disposition(
                dev_workflow_platform::environment_guard::SIGINT,
            )
            .ok()
                != Some(dev_workflow_platform::environment_guard::Disposition::Handler)
        {
            // SIGINT を無視した環境では、印が立たない。
            return;
        }
        let scratch = Scratch::new("hash-sigint");
        let host = scratch.path("h");
        std::fs::write(&host, vec![b'x'; 3 << 20]).unwrap();
        std::fs::set_permissions(&host, std::fs::Permissions::from_mode(0o755)).unwrap();
        let inject = AfterFirstRead(std::cell::Cell::new(0));
        let env = plain_env();
        let result = run_with(
            &inject,
            &env,
            &[
                "identity".to_owned(),
                "--host".to_owned(),
                host.to_str().unwrap().to_owned(),
            ],
        );
        assert_eq!(inject.0.get(), 1);
        assert_eq!(result.code, 1);
        assert_eq!(result.stdout, "");
        assert_eq!(
            result.stderr,
            "Traceback (most recent call last):\nKeyboardInterrupt\n"
        );
    }

    /// 2026-11-27 21:10 の管理担当の決定 ① と、`init_timezone` の確かめ: 時刻帯が壊れていれば、どのコマンドも
    /// 起動の時点(旧版の 31 行目の `import time`)で止まり、終了 1 で、標準出力にもファイルにも何も作らない。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_broken_time_zone_stops_every_command_at_the_import_of_time() {
        use super::super::localtime::tests::tzif_raw;
        let _serial = serial();
        let scratch = Scratch::new("import-time");
        let dir = scratch.0.to_str().unwrap().to_owned();
        let files: [(&str, Vec<u8>); 3] = [
            ("zero", tzif_raw(b'2', &[], &[], b"", &[], b"JST-9")),
            (
                "big",
                tzif_raw(0, &[], &[(172_801, 0, 0)], b"BIG\0", &[], b""),
            ),
            (
                "name",
                tzif_raw(0, &[], &[(3600, 0, 0)], b"\xff\0", &[], b""),
            ),
        ];
        for (name, data) in &files {
            std::fs::write(scratch.path(name), data).unwrap();
        }
        let host = scratch.path("claude");
        std::fs::write(&host, b"\x7fELF").unwrap();
        std::fs::set_permissions(&host, std::fs::Permissions::from_mode(0o755)).unwrap();
        std::fs::write(scratch.path("version"), b"1.0\n").unwrap();
        std::fs::write(scratch.path("help"), b"h\n").unwrap();
        let env_of = |tz: &str| HostEnv {
            tz: Some(tz.as_bytes().to_vec()),
            tzdir: Some(dir.as_bytes().to_vec()),
            ..plain_env()
        };
        let owned = |args: &[&str]| args.iter().map(|a| (*a).to_owned()).collect::<Vec<_>>();
        let host_text = host.to_str().unwrap();
        let identity = owned(&["identity", "--host", host_text]);
        // 対照: 正しい時刻帯では、同じ引数で identity が通り、proof-write が置き場を作る。
        let held = run_with(&Fixed, &env_of("UTC0"), &identity);
        assert_eq!(held.code, 0, "{}", held.stderr);
        let held = held.stdout.trim_end().to_owned();
        let store = scratch.path("store");
        let hex = "a".repeat(64);
        let version = scratch.path("version");
        let help = scratch.path("help");
        let write = owned(&[
            "proof-write",
            "--store",
            store.to_str().unwrap(),
            "--identity",
            &held,
            "--shape",
            "s",
            "--version-file",
            version.to_str().unwrap(),
            "--help-file",
            help.to_str().unwrap(),
            "--probe",
            r#"{"decision": "deny", "file_absent": true, "hook": "invoked", "tool": "Write"}"#,
            "--plugin-version",
            "1",
            "--component-sha256",
            &hex,
            "--policy-sha256",
            &hex,
            "--init-evidence",
            "{\"init_schema\": 1, \"public_names\": []}",
            "--resolver-version",
            "1",
        ]);
        let written = run_with(&Fixed, &env_of("UTC0"), &write);
        assert_eq!(written.code, 0, "{}", written.stderr);
        assert!(store.exists());
        std::fs::remove_dir_all(&store).unwrap();
        let head = "Traceback (most recent call last):\n  File \"host-check.py\", line 31, in <module>\n    import time\n";
        for (tz, last) in [
            ("zero", "RuntimeError: invalid GMT offset"),
            ("big", "RuntimeError: invalid GMT offset"),
            (
                "name",
                "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte",
            ),
        ] {
            for args in [
                identity.clone(),
                owned(&["-h"]),
                owned(&["--version"]),
                write.clone(),
                owned(&["no-such-command"]),
            ] {
                let result = run_with(&Fixed, &env_of(tz), &args);
                assert_eq!(result.code, 1, "{tz} {args:?}");
                assert_eq!(result.stdout, "", "{tz} {args:?}");
                assert_eq!(result.stderr, format!("{head}{last}\n"), "{tz} {args:?}");
                assert!(!store.exists(), "{tz} {args:?}");
            }
        }
    }

    #[test]
    fn values_from_double_dash_reach_the_functions_as_empty_lists() {
        let _serial = serial();
        for (args, line) in [
            (
                vec!["identity", "--host=--"],
                "ERROR [host-check] ホスト CLI は絶対パスで渡す\n",
            ),
            (
                vec!["same", "--host=/x", "--identity=--"],
                "ERROR [host-check] 検査を完了できない(TypeError: the JSON object must be str, bytes or bytearray, not list)\n",
            ),
            (
                vec!["probe-judge", "--out=/x", "--permlog=/y", "--target=--"],
                "ERROR [host-check] 検査を完了できない(TypeError: lstat: path should be string, bytes or os.PathLike, not list)\n",
            ),
        ] {
            let result = run(&args);
            assert_eq!(
                (result.code, result.stderr.as_str()),
                (20, line),
                "{args:?}"
            );
        }
    }
}
