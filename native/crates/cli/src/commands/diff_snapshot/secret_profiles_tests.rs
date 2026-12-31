//! The union of the secret paths against the old `secret-profiles.py`: the
//! paths and their order, the messages, and the Git calls in their order.
//! `native/ci/secret_union_cases.py` makes the expectations (#615).
use super::super::typed_tests::snapshot;
use super::*;
use serde_json::Value;

fn unhex(value: &Value) -> Vec<u8> {
    let text = value.as_str().unwrap();
    let byte = |at| u8::from_str_radix(&text[at..at + 2], 16).unwrap();
    (0..text.len()).step_by(2).map(byte).collect()
}

/// The result as (exit, stdout, stderr) of the old helper, and the Git calls.
fn observe(row: &Value) -> ((i64, Vec<u8>, String), Vec<String>) {
    let root = temp(None, 613).unwrap();
    let (repo, answers) = (root.0.join("repo"), root.0.join("answers"));
    std::fs::create_dir(&repo).unwrap();
    std::fs::create_dir(&answers).unwrap();
    let fake = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../ci/secret_union_git.sh");
    std::os::unix::fs::symlink(fake, root.0.join("git")).unwrap();
    for (name, raw) in row["answers"].as_object().unwrap() {
        std::fs::write(answers.join(name.replace('/', "_")), unhex(raw)).unwrap();
    }
    if !row["current"].is_null() {
        std::fs::create_dir(repo.join(".claude")).unwrap();
        let path = repo.join(".claude/project-profile.yml");
        std::fs::write(path, unhex(&row["current"])).unwrap();
    }
    let mut s = snapshot(&repo);
    let search = format!("{}:/usr/bin:/bin", root.0.display());
    s.git.env.push(("PATH".into(), search.into()));
    let refs = row["refs"].as_array().unwrap();
    s.args.refs = refs
        .iter()
        .map(|value| value.as_str().unwrap().into())
        .collect();
    let result = match helper(&s) {
        Ok((globs, union)) => {
            let listed: Vec<u8> = globs
                .iter()
                .flat_map(|g| [g, &b"\0"[..]].concat())
                .collect();
            assert_eq!(listed, union);
            (0, union, String::new())
        }
        Err(failure) => {
            let text = String::from_utf8(failure.stderr).unwrap();
            let text = text.strip_suffix("ERROR [internal] secret profile の和集合を作れない\n");
            (failure.code.into(), vec![], text.unwrap().into())
        }
    };
    let asked = std::fs::read_to_string(root.0.join("asked")).unwrap();
    (result, asked.lines().map(String::from).collect())
}

#[test]
fn the_union_is_the_one_of_the_old_helper() {
    let raw = include_str!("../../../../core/src/s3d_profile/union_cases.json");
    let cases: Value = serde_json::from_str(raw).unwrap();
    let rows = cases["snapshots"].as_object().unwrap();
    assert!(rows.len() > 70);
    for (name, row) in rows {
        let ((code, stdout, stderr), asked) = observe(row);
        assert_eq!(serde_json::json!(asked), row["asked"], "{name}");
        assert_eq!(stdout, unhex(&row["stdout"]), "{name}");
        let expected = row["stderr"].as_str().unwrap();
        if row["code"] == 1 {
            // A Python traceback: only its last line has no place in it.
            assert_eq!(code, 20, "{name}");
            assert!(
                stderr.ends_with(&format!("\n{expected}")),
                "{name}: {stderr}"
            );
        } else {
            assert_eq!(code, row["code"].as_i64().unwrap(), "{name}: {stderr}");
            assert_eq!(stderr, expected, "{name}");
        }
    }
}
