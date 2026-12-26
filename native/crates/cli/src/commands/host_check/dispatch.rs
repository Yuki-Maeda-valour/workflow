//! 旧版の `main` の `try` の中(`host-check.py`:2187-2220)。引数の値を Python の値にして、各コマンドの本体を呼ぶ。
//!
//! 引数の評価の順は旧版のまま(例: `same(a.host, parse_identity(a.identity), a.hash)` は `parse_identity` が先に止まる)。
//! `--x=--` の値は旧版で空の list になり、その値のまま各関数へ渡る(`AttributeError`・`TypeError` などになる)。
//! `--allowed-tools=--` だけは、規則の無い空の文と同じに扱う(旧版の 2 つの切り方は、空の列でも空の文でも空の列を返す)。
use super::args::{ArgValue, Command, Namespace, Parsed};
use super::grants::{GrantsArgs, component_policy, grants};
use super::identity::{identity, parse_identity, same};
use super::policy::{ComponentPolicy, component_policy_output};
use super::probe::probe_judge;
use super::proof::{Digests, WriteArgs, load_proof, proof_match, proof_write};
use super::py::{ctx, encode_strict, one_line, strict_json};
use super::refuse::Refuse;
use super::runtime::Cx;
use super::sanitize::{read_bounded_stdin, sanitize_supervisor};
use crate::commands::environment_guard::dispatch::HeldProcessHost;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::{DumpOptions, Hooks, dumps, loads_str};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::PyValue;
use crate::commands::environment_guard::runtime::PyStream;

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

/// `a.allowed_tools`(値の列は、空の文にする)。
fn allowed_tools(ns: &Namespace) -> Vec<Vec<u32>> {
    let texts = ns.many("allowed_tools").iter().map(|value| match value {
        ArgValue::Str(text) => text.as_codepoints().to_vec(),
        ArgValue::EmptyList | ArgValue::Int(_) => Vec::new(),
    });
    texts.collect()
}

/// `component_policy(a.state, a.expect_sha256, a.allowed_tools)`。
fn policy(ns: &Namespace, cx: &Cx<'_>) -> Result<ComponentPolicy, PyException> {
    let (state, expected) = (arg(ns, "state"), arg(ns, "expect_sha256"));
    component_policy(
        cx,
        &HeldProcessHost,
        &state,
        &expected,
        &allowed_tools(ns),
        2,
    )
    .map_err(Refuse::into_exception)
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
        Command::Grants => {
            let args = GrantsArgs {
                state: &arg(ns, "state"),
                expected: &arg(ns, "expect_sha256"),
                user_settings: &arg(ns, "user_settings"),
                allowed_tools: &allowed_tools(ns),
                classifier: ns.flag("classifier"),
            };
            let files = grants(cx, &HeldProcessHost, &args, 2).map_err(Refuse::into_exception)?;
            // 旧版の `yaml=off` は PyYAML の無い機械だけの出力で、Rust はいつも照らし合わせる(2026-12-25 の決定)。
            cx.print(stdout, &cps(&format!("files={files} yaml=on")))?;
        }
        Command::ComponentPolicy => {
            let line = dumps_sorted(PyValue::Dict(component_policy_output(&policy(ns, cx)?)))?;
            cx.print(stdout, &line)?;
        }
        Command::InitSanitize => {
            // 標準入力は、方針の計算が通った後に読む。
            let policy = policy(ns, cx)?;
            let raw = read_bounded_stdin()?;
            let clean = sanitize_supervisor(&raw, &policy.namespace.public_names, 2)
                .map_err(Refuse::into_exception)?;
            let line = dumps_sorted(PyValue::Dict(clean))?;
            cx.print(stdout, &line)?;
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
            run_main(&args, &cx, &mut stdout, &mut stderr, &mut |p, cx, o, _| {
                dispatch(p, cx, o)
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

    /// 3 コマンドの、控えと引数の値を渡した結果(標準エラーと、終了 20)。
    fn later_commands(options: &[&str]) -> [String; 3] {
        ["grants", "component-policy", "init-sanitize"].map(|name| {
            let mut args = vec![name];
            args.extend(options);
            if name == "grants" {
                args.push("--user-settings=/u");
            }
            let result = run(&args);
            assert_eq!((result.code, result.stdout.as_str()), (20, ""), "{args:?}");
            let line = result.stderr.strip_prefix("ERROR [host-check] ").unwrap();
            line.trim_end().to_owned()
        })
    }

    #[test]
    fn the_three_later_commands_run_their_bodies() {
        let _serial = serial();
        let zero = format!("--expect-sha256={}", "0".repeat(64));
        let every = |line: &str| [(); 3].map(|()| line.to_owned());
        assert_eq!(
            later_commands(&["--state=/s", &zero]),
            every(
                "検査を完了できない(FileNotFoundError: [Errno 2] No such file or directory: 's')"
            )
        );
        // 空の列になる値は、旧版の検査の順のまま止まる(ハッシュ値の形が、パスより先)。
        assert_eq!(
            later_commands(&["--state=--", &zero]),
            every("絶対パスが必要")
        );
        for state in ["--state=/s", "--state=--"] {
            assert_eq!(
                later_commands(&[state, "--expect-sha256=--"]),
                every("環境の控えの保持値が必要")
            );
        }
        // 引数の誤りは本体の前に止まる。
        assert_eq!(run(&["grants"]).code, 2);
        // 控えとコピーがそろえば、`grants` は設定の、ほかの 2 つは部品の reader まで進む。
        let scratch = Scratch::new("dispatch-later");
        let sha256 = super::super::py::sha256_hex;
        let copy = b"x";
        std::fs::write(scratch.path("environment-guard.py"), copy).unwrap();
        let state = format!(
            r#"{{"version": 3, "entries": {{}}, "host_settings": [], "guard_sha256": "{}"}}"#,
            sha256(copy)
        );
        std::fs::write(scratch.path("environment.json"), &state).unwrap();
        let path = scratch.path("environment.json");
        let path = format!("--state={}", path.to_str().unwrap());
        let sha = format!("--expect-sha256={}", sha256(state.as_bytes()));
        for tools in ["--allowed-tools=--", "--allowed-tools=Read(a)"] {
            assert_eq!(
                later_commands(&[&path, &sha, tools]),
                [
                    "host-settings の reader を検査できない",
                    "component の保持 reader を検査できない",
                    "component の保持 reader を検査できない",
                ]
            );
        }
    }

    #[test]
    fn an_empty_list_of_allowed_tools_is_the_same_as_an_empty_text() {
        let parse = |args: &[&str]| {
            let args: Vec<Vec<u32>> = args.iter().map(|a| cps(a)).collect();
            super::super::args::parse_args(&args, &Default::default()).unwrap()
        };
        let parsed = parse(&["component-policy", "--state=/s", "--expect-sha256=x"]);
        assert!(allowed_tools(&parsed.namespace).is_empty());
        let parsed = parse(&[
            "component-policy",
            "--state=/s",
            "--expect-sha256=x",
            "--allowed-tools=--",
            "--allowed-tools=Read(a)",
        ]);
        assert_eq!(allowed_tools(&parsed.namespace), [vec![], cps("Read(a)")]);
    }

    /// 控えの項目に 3 つ目の値が無いとき。コマンドからは、先に走る控えの照合が止めるので届かない。旧版の `main` が
    /// 捕まえない型なので、見出しと最後の行だけを出して、終了 1 になる。
    #[test]
    fn an_index_error_is_not_caught() {
        let _serial = serial();
        let scratch = Scratch::new("dispatch-index");
        std::fs::write(scratch.path("a.md"), b"x").unwrap();
        let copy = scratch.0.to_str().unwrap();
        let held = format!(r#"{{"copy": "{copy}", "entries": {{"plugin/a.md": ["file", 420]}}}}"#);
        let held = loads_str(&cps(&held), Hooks::None, ctx(2)).unwrap();
        let env = plain_env();
        let cx = Cx {
            inject: &Fixed,
            env: &env,
        };
        let args = [
            "grants",
            "--state=/s",
            "--expect-sha256=x",
            "--user-settings=/u",
        ];
        let args: Vec<Vec<u32>> = args.iter().map(|a| cps(a)).collect();
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let code = {
            let mut stdout = PyStream::new(&mut out, StreamKind::Stdout, false, 4096, false);
            let mut stderr = PyStream::new(&mut err, StreamKind::Stderr, false, 4096, false);
            let mut body = |_: &Parsed, cx: &Cx<'_>, _: &mut PyStream<'_>, _: &mut PyStream<'_>| {
                let held = held.as_dict().unwrap();
                super::super::grants::judge_components(cx, held, Vec::new(), &[], false, 3)
                    .map(|_| 0)
                    .map_err(Refuse::into_exception)
            };
            run_main(&args, &cx, &mut stdout, &mut stderr, &mut body).0
        };
        assert_eq!((code, out.as_slice()), (1, &b""[..]));
        assert_eq!(
            String::from_utf8(err).unwrap(),
            "Traceback (most recent call last):\nIndexError: list index out of range\n"
        );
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
