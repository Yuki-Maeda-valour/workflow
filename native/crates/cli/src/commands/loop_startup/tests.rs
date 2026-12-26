//! 本体全体の単体テスト。旧版の実出力(`scenario_cases.json`。`gen_scenarios.py` が本家 CPython 3.10.11 から採る)と、
//! 同じ木・同じ引数で動かした Rust の出力・終了コード・保存ファイルを比べる。
use super::test_support::{Scratch, run, run_case, run_in};
use super::*;
use crate::r4g_support::python_io::Stream;
use serde_json::Value;
use std::collections::HashMap;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::PermissionsExt;

const CASES: &str = include_str!("../../../../../ci/loop_startup_fixtures/scenario_cases.json");

/// 実行ごとに変わる値を伏せる(`gen_scenarios.py` の `normalize` と同じ規則)。
fn normalize(text: &str, root: &str) -> String {
    let text = text.replace(root, "{ROOT}");
    hex_runs(&int_lists(&text))
}

/// `\[(?:-?\d+, ){2,}-?\d+\]` を `[N]` に。
fn int_lists(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut result = String::new();
    let mut at = 0;
    while at < chars.len() {
        if chars[at] == '[' {
            let mut cursor = at + 1;
            let mut count = 0;
            let mut ok = false;
            loop {
                if cursor < chars.len() && chars[cursor] == '-' {
                    cursor += 1;
                }
                let digits = cursor;
                while cursor < chars.len() && chars[cursor].is_ascii_digit() {
                    cursor += 1;
                }
                if cursor == digits {
                    break;
                }
                count += 1;
                if cursor < chars.len() && chars[cursor] == ']' {
                    ok = count >= 3;
                    cursor += 1;
                    break;
                }
                if cursor + 1 < chars.len() && chars[cursor] == ',' && chars[cursor + 1] == ' ' {
                    cursor += 2;
                } else {
                    break;
                }
            }
            if ok {
                result.push_str("[N]");
                at = cursor;
                continue;
            }
        }
        result.push(chars[at]);
        at += 1;
    }
    result
}

/// `[0-9a-f]{16,64}` を `<HEX>` に(貪欲に、64 まで)。
fn hex_runs(text: &str) -> String {
    let is_hex = |c: char| c.is_ascii_digit() || ('a'..='f').contains(&c);
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::new();
    let mut at = 0;
    while at < chars.len() {
        if is_hex(chars[at]) {
            let mut end = at;
            while end < chars.len() && is_hex(chars[end]) {
                end += 1;
            }
            let mut run = end - at;
            let mut cursor = at;
            while run >= 16 {
                out.push_str("<HEX>");
                let used = run.min(64);
                cursor += used;
                run -= used;
            }
            out.extend(&chars[cursor..end]);
            at = end;
        } else {
            out.push(chars[at]);
            at += 1;
        }
    }
    out
}

fn hex(text: &str) -> Vec<u8> {
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).unwrap())
        .collect()
}

/// `/` から数えた要素の数が `total` になるパス(`gen_scenarios.py` の `nested`)。
fn nested(root: &str, prefix: &str, total: usize, leaf: &str) -> String {
    let fixed = root
        .split('/')
        .chain(prefix.split('/'))
        .chain(leaf.split('/'))
        .filter(|c| !c.is_empty())
        .count();
    let extra = total
        .checked_sub(fixed)
        .expect("一時フォルダが深すぎる(TMPDIR を浅い所にする)");
    let mut path = format!("{root}/{prefix}");
    for _ in 0..extra {
        path.push_str("/d");
    }
    format!("{path}/{leaf}")
}

/// `scenario_cases.json` を作った機械の根(`/tmp/r4l-gen-…`。`gen_scenarios.py` の `main`)と、要素の数が同じパス。
const GENERATED_ROOT: &str = "/tmp/r4l-gen";

/// 期待の文字列の中の入れ子のパスを、この機械の根で `nested` が作るパスに置き換える(根の深さが違うと、`d` の数だけが変わる)。
/// 作った機械の `d` の数とちょうど同じパスだけを置き換える。根の深さが同じ機械では、何も変わらない。
fn at_this_depth(expected: &str, case: &Value, root: &str) -> String {
    let mut text = expected.to_owned();
    for op in case["ops"].as_array().unwrap() {
        if op[0] != "nest" {
            continue;
        }
        let relative = |base: &str| {
            let path = nested(
                base,
                op[1].as_str().unwrap(),
                op[2].as_u64().unwrap() as usize,
                op[3].as_str().unwrap(),
            );
            format!("{{ROOT}}{}", path.strip_prefix(base).unwrap())
        };
        text = text.replace(&relative(GENERATED_ROOT), &relative(root));
    }
    text
}

fn make_repo(path: &std::path::Path) {
    std::fs::create_dir_all(path.join(".git/objects")).unwrap();
    std::fs::create_dir_all(path.join(".git/refs")).unwrap();
    std::fs::write(path.join(".git/HEAD"), "ref: refs/heads/main\n").unwrap();
}

/// 実行の結果の欄(終了コード・標準出力・標準エラー)と、実行が作った保存ファイル。
struct Observed {
    root: String,
    code: u8,
    stdout: String,
    stderr: String,
    created: Vec<(String, u32, String)>,
}

fn saved_files(root: &std::path::Path) -> Vec<(String, u32, String)> {
    let mut found = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        for entry in std::fs::read_dir(&dir).unwrap().flatten() {
            let path = entry.path();
            let meta = std::fs::symlink_metadata(&path).unwrap();
            if meta.is_dir() {
                stack.push(path);
            } else if path
                .file_name()
                .is_some_and(|name| name.as_bytes().starts_with(b".repo-bind-"))
            {
                let relative = path
                    .strip_prefix(root)
                    .unwrap()
                    .to_str()
                    .unwrap()
                    .to_owned();
                found.push((
                    relative,
                    meta.permissions().mode() & 0o7777,
                    String::from_utf8_lossy(&std::fs::read(&path).unwrap()).into_owned(),
                ));
            }
        }
    }
    found.sort();
    found
}

/// 場面を動かす(木を作り、手順を行い、引数で動かす)。
fn play(case: &Value) -> Observed {
    let scratch = Scratch::new("scenario");
    let root = scratch.root.to_str().unwrap().to_owned();
    let mut expects: HashMap<(String, String), Vec<Vec<u8>>> = HashMap::new();
    let mut locks = Vec::new();
    let call = |argv: &[Vec<u8>], cwd: Option<&[u8]>| {
        let refs: Vec<&[u8]> = argv.iter().map(Vec::as_slice).collect();
        run_in(&refs, cwd)
    };
    let environ: Vec<(Vec<u8>, Vec<u8>)> = case["env"]
        .as_object()
        .unwrap()
        .iter()
        .map(|(k, v)| {
            (
                k.clone().into_bytes(),
                v.as_str().unwrap().as_bytes().to_vec(),
            )
        })
        .collect();
    let fail = case["fail"].as_object().map(|f| {
        let stream = if f["stream"] == "stdout" {
            Stream::Stdout
        } else {
            Stream::Stderr
        };
        (stream, f["at"].as_u64().unwrap() as usize)
    });
    let expectation = |repo: &str, state: &str| {
        let output = call(
            &[
                b"--repo".to_vec(),
                format!("{root}/{repo}").into_bytes(),
                b"--state-base".to_vec(),
                format!("{root}/{state}").into_bytes(),
            ],
            None,
        );
        assert_eq!(output.code, 0, "始めの resolve が通る");
        let result: Value = serde_json::from_slice(&output.stdout).unwrap();
        let mut args = Vec::new();
        for key in ["top", "repo_admin", "common", "management_sha256"] {
            args.push(format!("--expect-{}", key.replace('_', "-")).into_bytes());
            args.push(result[key].as_str().unwrap().as_bytes().to_vec());
        }
        args
    };
    let state_id = {
        use sha2::{Digest, Sha256};
        let common = format!("{root}/r/.git");
        Sha256::digest(common.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>()[..16]
            .to_owned()
    };
    for op in case["ops"].as_array().unwrap() {
        let kind = op[0].as_str().unwrap();
        let rel = |at: usize| op[at].as_str().unwrap().replace('@', &state_id);
        match kind {
            "mkdir" => std::fs::create_dir_all(scratch.path(&rel(1))).unwrap(),
            "file" => {
                let path = scratch.path(&rel(1));
                std::fs::create_dir_all(path.parent().unwrap()).unwrap();
                let data = hex(op[2].as_str().unwrap());
                let marker = b"{ROOT}";
                let mut replaced = Vec::new();
                let mut at = 0;
                while at < data.len() {
                    if data[at..].starts_with(marker) {
                        replaced.extend_from_slice(root.as_bytes());
                        at += marker.len();
                    } else {
                        replaced.push(data[at]);
                        at += 1;
                    }
                }
                std::fs::write(path, replaced).unwrap();
            }
            "symlink" => {
                let path = scratch.path(&rel(1));
                std::fs::create_dir_all(path.parent().unwrap()).unwrap();
                std::os::unix::fs::symlink(op[2].as_str().unwrap().replace("{ROOT}", &root), path)
                    .unwrap();
            }
            "fifo" => {
                let path = std::ffi::CString::new(scratch.text(&rel(1))).unwrap();
                dev_workflow_platform::loop_startup::make_fifo(&path, 0o600).unwrap();
            }
            "repo" => make_repo(&scratch.path(&rel(1))),
            "nest" => {
                let leaf = nested(
                    &root,
                    op[1].as_str().unwrap(),
                    op[2].as_u64().unwrap() as usize,
                    op[3].as_str().unwrap(),
                );
                std::fs::create_dir_all(&leaf).unwrap();
                if op.get(4).and_then(Value::as_bool).unwrap_or(false) {
                    make_repo(std::path::Path::new(&leaf));
                }
            }
            "chain" => {
                let base = scratch.path(op[1].as_str().unwrap());
                std::fs::create_dir_all(&base).unwrap();
                let count = op[2].as_u64().unwrap();
                for i in 1..=count {
                    let target = if i < count {
                        format!("c{}", i + 1)
                    } else {
                        op[3].as_str().unwrap().replace("{ROOT}", &root)
                    };
                    std::os::unix::fs::symlink(target, base.join(format!("c{i}"))).unwrap();
                }
            }
            "lock" => {
                let file = std::fs::File::open(scratch.path(&rel(1))).unwrap();
                use std::os::fd::AsFd;
                assert_eq!(
                    dev_workflow_platform::loop_startup::try_lock_exclusive(
                        file.as_fd(),
                        &mut || false
                    ),
                    Ok(dev_workflow_platform::loop_startup::LockOutcome::Acquired)
                );
                locks.push(file);
            }
            "bind" => {
                let (repo, state) = (op[1].as_str().unwrap(), op[2].as_str().unwrap());
                let got = expectation(repo, state);
                expects.insert((repo.to_owned(), state.to_owned()), got.clone());
                let mut argv = vec![
                    b"--repo".to_vec(),
                    format!("{root}/{repo}").into_bytes(),
                    b"--state-base".to_vec(),
                    format!("{root}/{state}").into_bytes(),
                    b"--bind".to_vec(),
                ];
                argv.extend(got);
                let output = call(&argv, None);
                assert_eq!(output.code, 0, "bind の準備が通る");
            }
            "binding_set" | "binding_raw" => {
                let state = scratch.path(op[2].as_str().unwrap());
                let found = std::fs::read_dir(&state)
                    .unwrap()
                    .flatten()
                    .find(|e| e.file_name().as_bytes().starts_with(b".repo-bind-"))
                    .unwrap()
                    .path();
                if kind == "binding_raw" {
                    std::fs::write(&found, hex(op[3].as_str().unwrap())).unwrap();
                } else {
                    let mut value: Value =
                        serde_json::from_slice(&std::fs::read(&found).unwrap()).unwrap();
                    for pair in op[3].as_array().unwrap() {
                        let keys: Vec<&str> = pair[0]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(|k| k.as_str().unwrap())
                            .collect();
                        let mut target = &mut value;
                        for key in &keys[..keys.len() - 1] {
                            target = &mut target[*key];
                        }
                        let last = keys[keys.len() - 1];
                        if pair[1].get("delete").is_some() {
                            target.as_object_mut().unwrap().remove(last);
                        } else {
                            target[last] = pair[1].clone();
                        }
                    }
                    std::fs::write(&found, serde_json::to_vec(&value).unwrap()).unwrap();
                }
            }
            other => panic!("未知の手順 {other}"),
        }
    }
    let mut argv: Vec<Vec<u8>> = Vec::new();
    for token in case["argv"].as_array().unwrap() {
        if let Some(text) = token.as_str() {
            argv.push(text.replace("{ROOT}", &root).into_bytes());
        } else if let Some(nest) = token.get("nested") {
            argv.push(
                nested(
                    &root,
                    nest[0].as_str().unwrap(),
                    nest[1].as_u64().unwrap() as usize,
                    nest[2].as_str().unwrap(),
                )
                .into_bytes(),
            );
        } else {
            let (repo, state) = (
                token["repo"].as_str().unwrap().to_owned(),
                token["state"].as_str().unwrap().to_owned(),
            );
            let got = expects
                .entry((repo.clone(), state.clone()))
                .or_insert_with(|| expectation(&repo, &state))
                .clone();
            let flag = format!(
                "--expect-{}",
                token["expect"].as_str().unwrap().replace('_', "-")
            );
            let at = got.iter().position(|a| a == flag.as_bytes()).unwrap();
            argv.push(got[at + 1].clone());
        }
    }
    let before = saved_files(&scratch.root);
    let cwd = case["cwd"]
        .as_str()
        .map(|rel| scratch.text(rel).into_bytes());
    let refs: Vec<&[u8]> = argv.iter().map(Vec::as_slice).collect();
    let output = run_case(&refs, cwd.as_deref(), &environ, fail);
    let after = saved_files(&scratch.root);
    drop(locks);
    let created = after
        .into_iter()
        .filter(|(path, _, _)| !before.iter().any(|(b, _, _)| b == path))
        .map(|(p, m, c)| (normalize(&p, &root), m, normalize(&c, &root)))
        .collect();
    Observed {
        code: output.code,
        stdout: normalize(&String::from_utf8_lossy(&output.stdout), &root),
        stderr: normalize(&String::from_utf8_lossy(&output.stderr), &root),
        created,
        root,
    }
}

#[test]
fn every_scenario_matches_the_old_script() {
    // リンクの連鎖と JSON の入れ子は、仮想の深さ 1000 まで本物の再帰で動く(デバッグ版でも溢れない大きさのスタックで流す)。
    crate::environment_guard::testing::with_big_stack(scenarios_match);
}

fn scenarios_match() {
    let document: Value = serde_json::from_str(CASES).unwrap();
    let cases = document["cases"].as_array().unwrap();
    assert!(cases.len() >= 130);
    // 期待の置き換えは、根の深さの差の分だけ `d` を減らし、数の違う `d` の列は直さない(検査を弱めていないことの確かめ)。
    let nest = serde_json::json!({"ops": [["nest", "n", 6, "r", true]]});
    let deeper = |text: &str| at_this_depth(text, &nest, "/a/b/c");
    assert_eq!(deeper("{ROOT}/n/d/d/r/.git"), "{ROOT}/n/d/r/.git");
    for wrong in ["{ROOT}/n/d/r", "{ROOT}/n/d/d/d/r", "{ROOT}/m/d/d/r"] {
        assert_eq!(deeper(wrong), wrong);
    }
    assert!(cases.iter().all(|case| at_this_depth(
        case["stdout"].as_str().unwrap(),
        case,
        "/tmp/other"
    ) == case["stdout"].as_str().unwrap()));
    let mut failures = Vec::new();
    for case in cases {
        let observed = play(case);
        let expected = |text: &Value| at_this_depth(text.as_str().unwrap(), case, &observed.root);
        let (stdout, stderr) = (expected(&case["stdout"]), expected(&case["stderr"]));
        let expected_created: Vec<(String, u32, String)> = case["created"]
            .as_array()
            .unwrap()
            .iter()
            .map(|c| {
                (
                    c[0].as_str().unwrap().to_owned(),
                    c[1].as_u64().unwrap() as u32,
                    expected(&c[2]),
                )
            })
            .collect();
        let same = i64::from(observed.code) == case["code"].as_i64().unwrap()
            && observed.stdout == stdout
            && observed.stderr == stderr
            && observed.created == expected_created;
        if !same {
            failures.push(format!(
                "{}\n  終了コード {} / 期待 {}\n  標準出力 {:?} / 期待 {:?}\n  標準エラー {:?} / 期待 {:?}\n  保存 {:?} / 期待 {:?}",
                case["name"], observed.code, case["code"], observed.stdout, stdout, observed.stderr, stderr, observed.created, expected_created
            ));
        }
    }
    assert!(
        failures.is_empty(),
        "{} 件が旧版と違う:\n{}",
        failures.len(),
        failures.join("\n")
    );
}

/// 本体の公開の入口は、台本の時計も差し込みも受け取らない(型で示す)。受け取れるのは検査専用の入口だけ。
#[test]
fn the_public_entry_takes_only_arguments() {
    let public: fn(&[OsString]) -> u8 = main;
    let _ = public;
    let _: fn(&[OsString], TestHooks) -> u8 = main_with_hooks;
}

// 本体のソースが検査専用の差し込みの環境変数を書かないことは、`scripts/test_native_loop_startup.py`(`native/crates` の全部の `.rs` のコメントを除いた本文を見る)で確かめる。

/// 旧版の各行(`CORRESPONDENCE`)が、旧版の本物の行を指している(旧版が変わったら、ここで気づく)。
#[test]
fn the_correspondence_table_points_at_the_real_legacy_lines() {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .ancestors()
        .nth(3)
        .unwrap()
        .join("plugins/dev-workflow/skills/ship-task/scripts/loop-startup.py");
    let legacy = std::fs::read_to_string(path).unwrap();
    let lines: Vec<&str> = legacy.lines().collect();
    let mut previous_end = 0;
    for (start, end, head, rust) in CORRESPONDENCE {
        let line = lines[*start as usize - 1].trim_start();
        assert!(
            line.starts_with(head),
            "LS:{start} は `{head}` で始まる(実際 `{line}`)"
        );
        assert!(start <= end && *start > previous_end, "並びが正しい");
        assert!(!rust.is_empty());
        previous_end = *end;
    }
    // 旧版の関数と class は、全部が表にある。
    for (at, line) in lines.iter().enumerate() {
        if line.starts_with("def ") || line.starts_with("class ") {
            let number = at as u32 + 1;
            assert!(
                CORRESPONDENCE
                    .iter()
                    .any(|(start, end, _, _)| (*start..=*end).contains(&number)),
                "LS:{number} `{line}` が対応表に無い"
            );
        }
    }
    // 呼出履歴のソースの行は、旧版の同じ行の字下げを削ったもの。
    for (at, line) in lines.iter().enumerate() {
        let expected = line.trim_start_matches([' ', '\t', '\x0c']);
        assert_eq!(
            sources::script_line(at as u32 + 1),
            expected,
            "LS:{} のソースの行",
            at + 1
        );
    }
    let _ = run;
}
