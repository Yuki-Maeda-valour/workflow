//! 共通の部品を、旧 `secret-profiles.py` から作った固定の期待と比べる。違いは 1 件も認めない。
//! 期待は `native/ci/secret_union_cases.py` が作る。
use super::union::*;
use super::{SnapshotYamlPolicy, snapshot_patterns};
use crate::loop_state::{CodepointString, LegacyIntLimit};
use serde_json::Value;
use sha2::{Digest, Sha256};

fn cases() -> Value {
    serde_json::from_str(include_str!("union_cases.json")).unwrap()
}

fn rows(value: &Value) -> &[Value] {
    value.as_array().unwrap()
}

fn unhex(value: &Value) -> Vec<u8> {
    let text = value.as_str().unwrap();
    (0..text.len())
        .step_by(2)
        .map(|at| u8::from_str_radix(&text[at..at + 2], 16).unwrap())
        .collect()
}

fn hex(raw: &[u8]) -> String {
    raw.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn texts(value: &Value) -> Vec<CodepointString> {
    let text = |row: &Value| {
        let points = rows(row).iter().map(|point| point.as_u64().unwrap() as u32);
        CodepointString::try_from_codepoints(points.collect()).unwrap()
    };
    rows(value).iter().map(text).collect()
}

#[test]
fn the_defaults_match_the_old_helper() {
    let expected = texts(&cases()["defaults"]);
    assert_eq!(expected.len(), 3);
    assert_eq!(DEFAULT_PATHS.map(CodepointString::from), expected[..]);
    assert_eq!(PathUnion::with_defaults().values(), expected);
}

#[test]
fn the_width_of_an_object_name_matches_the_old_helper() {
    for row in rows(&cases()["widths"]) {
        let expected = row["width"].as_u64().map(|width| width as usize);
        assert_eq!(oid_width(strip(&unhex(&row["raw"]))), expected, "{row}");
    }
}

#[test]
fn the_form_of_an_object_name_matches_the_old_helper() {
    for row in rows(&cases()["oids"]) {
        let raw = row["text"].as_str().unwrap().as_bytes();
        let found = is_oid(raw, row["width"].as_u64().unwrap() as usize);
        assert_eq!(found, row["oid"].as_bool().unwrap(), "{row}");
    }
}

/// 決めた答えを順に返して読み、旧版と同じ形の結果と、問い合わせた引数の並びにする。答えが尽きたら失敗を返す。
fn read(row: &Value, commit: &str) -> (Value, Value) {
    let mut asked = Vec::new();
    let mut answers = rows(&row["answers"]).iter();
    let mut git = |args: &[&[u8]]| {
        asked.push(args.iter().map(|arg| hex(arg)).collect::<Vec<_>>());
        let answer = answers.next().ok_or(())?;
        Ok(match answer["fill"].as_u64() {
            Some(size) => vec![b'#'; size as usize],
            None => unhex(answer),
        })
    };
    let result = match read_ref(&mut git, commit.as_bytes(), &unhex(&row["path"])) {
        Ok(None) => serde_json::json!({"none": true}),
        Ok(Some((oid, raw))) => {
            let sha256 = hex(&Sha256::digest(&raw));
            serde_json::json!({"oid": oid, "size": raw.len(), "sha256": sha256})
        }
        Err(error) => {
            let kind = match error {
                RefError::Backend(()) => "Backend",
                RefError::Listing => "Listing",
                RefError::NotRegular => "NotRegular",
                RefError::Size => "Size",
                RefError::Body => "Body",
            };
            serde_json::json!({ "error": kind })
        }
    };
    (result, serde_json::json!(asked))
}

#[test]
fn a_profile_in_a_commit_is_read_like_the_old_helper() {
    let cases = cases();
    let commit = cases["ref"].as_str().unwrap();
    let refs = cases["refs"].as_object().unwrap();
    assert!(refs.len() > 100);
    for (name, row) in refs {
        let (result, asked) = read(row, commit);
        assert_eq!(result, row["result"], "{name}");
        assert_eq!(asked, row["asked"], "{name}");
    }
}

#[test]
fn the_paths_of_one_profile_match_the_old_helper() {
    let policy = SnapshotYamlPolicy::python_3_10(LegacyIntLimit::from_python_value(4300).unwrap());
    for row in rows(&cases()["patterns"]) {
        let found = snapshot_patterns(&unhex(&row["raw"]), policy);
        let expected = match row["result"]["error"].as_str() {
            Some(message) => Err(message),
            None => Ok(texts(&row["result"]["values"])),
        };
        assert_eq!(found.map_err(|error| error.message()), expected, "{row}");
    }
}

#[test]
fn the_union_keeps_the_order_of_the_old_helper_and_drops_repeats() {
    for row in rows(&cases()["unions"]) {
        let mut union = PathUnion::with_defaults();
        for values in rows(&row["given"]) {
            union.add(texts(values));
        }
        assert_eq!(union.values(), texts(&row["union"]), "{row}");
    }
}
