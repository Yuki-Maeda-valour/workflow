//! 応答と記録(旧版の `emit`〈1665 行〉と `record`〈1673 行〉)。
//!
//! 応答と記録の行は、書く前に全部作る。どちらも厳密な UTF-8 で符号化し、サロゲートが残れば `Crash` にする。
use super::paths::{Kind, Outcome, Stop, abspath};
use crate::commands::environment_guard::pyjson::{DumpOptions, PyCtx, dumps};
use crate::commands::environment_guard::pyops::{Cps, dict, text};
use crate::commands::environment_guard::pystr::{decode_fs, encode_fs, truncate};
use crate::commands::environment_guard::pyvalue::PyValue;
use crate::commands::host_check::py::encode_strict;
use dev_workflow_platform::environment_guard as os;
use dev_workflow_platform::loop_permission::open_append_at;
use std::os::fd::{AsFd, OwnedFd};

/// `deny` の理由に続けて添える固定の文(旧版の `DENY_NOTE`、93 行)。
const DENY_NOTE: &str = "loop.sh の許可の仲介が拒否した。無人のイテレーションではもう一度実行せず(別の手段で回り込まず)、unattended-mode.md の許可の拒否(G1)に従う";

/// 旧版が応答を出さずに落ちる入力と、判定の途中の異常終了の理由。
const UNFINISHED: &str = "判定を最後まで行えない";

/// 記録のファイルの大きさの上限。
const RECORD_LIMIT: i64 = 1_048_576;

/// 判定の結果(旧版の `decide` の戻り値)。
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Verdict {
    /// `None` は `allow`。
    pub denied: Option<(Kind, Cps)>,
    pub subject: Cps,
}

impl Verdict {
    pub fn deny(reason: Cps, subject: Cps) -> Self {
        Self {
            denied: Some((Kind::Other, reason)),
            subject,
        }
    }

    fn behavior(&self) -> &'static str {
        if self.denied.is_some() {
            "deny"
        } else {
            "allow"
        }
    }
}

/// `json.dumps(value, ensure_ascii=False)` に改行を付けて符号化する。`d` は `json.dumps` を呼ぶフレームの深さ。
fn line(value: PyValue, d: usize) -> Outcome<Vec<u8>> {
    let mut out = dumps(&value, DumpOptions::ALLOWLIST, PyCtx::new(d))?;
    out.push(0x0a);
    // 旧版の符号化の失敗は `ValueError` の一種だが、判定の `try` の外なので、捕まえられずに落ちる。
    encode_strict(&out).map_err(|_| Stop::Crash)
}

/// 応答の 1 行(旧版の `emit`)。`d` は、この関数のフレームの深さ。
pub fn response(verdict: &Verdict, d: usize) -> Outcome<Vec<u8>> {
    let mut decision = vec![("behavior", PyValue::from(verdict.behavior()))];
    if let Some((_, reason)) = &verdict.denied {
        let mut message = reason.clone();
        message.extend(format!("。{DENY_NOTE}").chars().map(u32::from));
        decision.push(("message", text(message)));
    }
    let output = dict(vec![
        ("hookEventName", PyValue::from("PermissionRequest")),
        ("decision", PyValue::Dict(dict(decision))),
    ]);
    line(
        PyValue::Dict(dict(vec![("hookSpecificOutput", PyValue::Dict(output))])),
        d,
    )
}

/// 判定を最後まで行えないときの応答。値は決まった文だけなので、必ず作れる。
pub fn unfinished_response() -> Vec<u8> {
    format!(
        "{{\"hookSpecificOutput\": {{\"hookEventName\": \"PermissionRequest\", \"decision\": {{\"behavior\": \"deny\", \"message\": \"{UNFINISHED}。{DENY_NOTE}\"}}}}}}\n"
    )
    .into_bytes()
}

/// 記録の 1 行(旧版の `record` の先頭)。`d` は `record` のフレームの深さ。
pub fn record_line(
    verdict: &Verdict,
    time: Cps,
    tool_name: PyValue,
    cwd: PyValue,
    d: usize,
) -> Outcome<Vec<u8>> {
    let (kind, reason) = match &verdict.denied {
        Some((kind, reason)) => (PyValue::from(kind.name()), reason.clone()),
        None => (PyValue::None, Vec::new()),
    };
    let entry = dict(vec![
        ("time", text(time)),
        ("tool_name", tool_name),
        ("cwd", cwd),
        ("decision", PyValue::from(verdict.behavior())),
        ("kind", kind),
        ("reason", text(reason)),
        ("subject", text(truncate(&verdict.subject, 500).to_vec())),
    ]);
    line(PyValue::Dict(entry), d)
}

/// 記録のファイルへ 1 回だけ書く。書いた分を返し、書けなければ `None`(旧版は `OSError` を捨てる)。
pub fn append_record(permlog: &[u8], line: &[u8]) -> Option<Vec<u8>> {
    let path = abspath(&decode_fs(permlog)).ok()?;
    // 先頭の `/` がちょうど 2 つのパスは、空の名前が残り、旧版と同じく開けない。
    let names = path
        .split(|c| *c == 0x2f)
        .skip(1)
        .map(|name| encode_fs(name).ok())
        .collect::<Option<Vec<_>>>()?;
    let (file, folders) = names.split_last()?;
    let mut folder: OwnedFd = os::retry(os::open_root).ok()?;
    for name in folders {
        folder = os::retry(|| os::open_dir_at(folder.as_fd(), name)).ok()?;
    }
    let file = os::retry(|| open_append_at(folder.as_fd(), file)).ok()?;
    let stat = os::fstat(file.as_fd()).ok()?;
    if stat.kind() != os::S_IFREG || stat.size + i64::try_from(line.len()).ok()? > RECORD_LIMIT {
        return None;
    }
    let written = os::retry(|| os::write(file.as_fd(), line)).ok()?;
    Some(line[..written].to_vec())
}

#[cfg(test)]
mod tests {
    use super::super::MAIN_DEPTH;
    use super::super::tests::Scratch;
    use super::*;
    use crate::commands::environment_guard::pystr::cps;
    use std::os::unix::ffi::OsStrExt;

    fn verdict(reason: &str) -> Verdict {
        Verdict::deny(cps(reason), Vec::new())
    }

    #[test]
    fn responses_have_the_legacy_text() {
        let allow = Verdict {
            denied: None,
            subject: Vec::new(),
        };
        assert_eq!(
            response(&allow, MAIN_DEPTH + 1).unwrap(),
            b"{\"hookSpecificOutput\": {\"hookEventName\": \"PermissionRequest\", \"decision\": {\"behavior\": \"allow\"}}}\n"
        );
        assert_eq!(
            response(&verdict(UNFINISHED), MAIN_DEPTH + 1).unwrap(),
            unfinished_response()
        );
    }

    #[test]
    fn surrogates_in_the_record_stop_the_response() {
        for code in [0xd800, 0xdc80] {
            let build = |tool: Vec<u32>, cwd: Vec<u32>, subject: Vec<u32>| {
                let verdict = Verdict {
                    denied: None,
                    subject,
                };
                record_line(&verdict, cps("t"), text(tool), text(cwd), MAIN_DEPTH + 1)
            };
            let late = |at: usize| [vec![0x61; at], vec![code]].concat();
            assert!(build(vec![], vec![], late(500)).is_ok());
            assert_eq!(build(vec![], vec![], late(499)), Err(Stop::Crash));
            assert_eq!(build(vec![code], vec![], vec![]), Err(Stop::Crash));
            assert_eq!(build(vec![], vec![code], vec![]), Err(Stop::Crash));
        }
    }

    #[test]
    fn the_record_line_keeps_the_field_order() {
        let line = record_line(
            &verdict("理由"),
            cps("t"),
            PyValue::from("Bash"),
            PyValue::None,
            MAIN_DEPTH + 1,
        );
        assert_eq!(
            String::from_utf8(line.unwrap()).unwrap(),
            "{\"time\": \"t\", \"tool_name\": \"Bash\", \"cwd\": null, \"decision\": \"deny\", \"kind\": \"other\", \"reason\": \"理由\", \"subject\": \"\"}\n"
        );
    }

    #[test]
    fn records_are_written_only_to_small_regular_files_without_links() {
        let scratch = Scratch::new("record");
        let at = |rel: &str| scratch.path(rel).as_os_str().as_bytes().to_vec();
        std::fs::create_dir(scratch.path("d")).unwrap();
        std::os::unix::fs::symlink("d", scratch.path("l")).unwrap();
        std::os::unix::fs::symlink("log", scratch.path("d/link")).unwrap();
        for rel in ["d/log", "x/../d/./log/"] {
            assert_eq!(
                append_record(&at(rel), b"1\n").as_deref(),
                Some(&b"1\n"[..])
            );
        }
        assert_eq!(std::fs::read(scratch.path("d/log")).unwrap(), b"1\n1\n");
        for rel in ["l/log", "d/link", "d", "none/log"] {
            assert_eq!(append_record(&at(rel), b"1\n"), None, "{rel}");
        }
        let slashed = |head: &str| [head.as_bytes(), &at("d/log")].concat();
        assert_eq!(append_record(&slashed("/"), b"2\n"), None);
        assert!(append_record(&slashed("//"), b"2\n").is_some());
        let file = std::fs::File::create(scratch.path("big")).unwrap();
        file.set_len(1_048_574).unwrap();
        assert!(append_record(&at("big"), b"12\n").is_none());
        assert!(append_record(&at("big"), b"1\n").is_some());
        assert!(append_record(&at("big"), b"\n").is_none());
    }
}
