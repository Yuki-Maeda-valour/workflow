//! 旧版の `check_checkboxes`(:306-337)。
//!
//! - 各行は `splitlines(keepends=True)` の行。フェンスの判定には、末尾の `\r`・`\n` だけを除いた行を使い、
//!   先頭行の BOM を除く。判定は R4A の `fence_flags(lines, FencePolicy::Strict)`(旧 `_fence_flags(
//!   require_closed=True, reject_unsupported_indent=True)`)。`Err` の文は、そのまま `IssueError` にする。
//! - 呼出元(`check-checkboxes` と `update --checkbox-only`)では、控えの本文は `read_snapshot` が `raw_sha` で、
//!   新しい本文は `read_text` が UTF-8 の厳密な復号で確かめた後なので、孤立 surrogate を含まない。含んでいても
//!   panic せず、旧版の `_fence_flags`(Python の `str` の正規表現)と同じ判定にする([`fence_text`])。
use super::errors::PyError;
use super::r4a::json::PyJson;
use super::traceback::{Exception, Frame, Raised, frames as f};
use super::values::{checkbox, from_str, splitlines};
use crate::commands::task_digest::normalize::{self, FencePolicy};

/// `check_checkboxes` の結果(`{"changed", "total", "complete_before", "complete_after"}`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Counts {
    pub changed: usize,
    pub total: usize,
    pub complete_before: usize,
}

impl Counts {
    pub fn to_json(self) -> PyJson {
        PyJson::Object(vec![
            (from_str("changed"), PyJson::int(self.changed)),
            (from_str("total"), PyJson::int(self.total)),
            (
                from_str("complete_before"),
                PyJson::int(self.complete_before),
            ),
            (
                from_str("complete_after"),
                PyJson::int(self.complete_before + self.changed),
            ),
        ])
    }
}

/// フェンスの判定に渡す行の文字列。孤立 surrogate は U+FFFD に替える。
///
/// 旧 `_fence_flags` の正規表現(`^ {0,3}(`{3,}|~{3,})`・`^[ \t]+(`{3,}|~{3,})`・閉じの
/// `^ {0,3}<字>{n,}[ \t]*$`)が特別に見るのは ASCII の空白・タブ・`` ` ``・`~` だけで、ほかの字はどれも
/// 「その字でない」として同じに扱う。だから、孤立 surrogate を ASCII でない別の 1 字に替えても判定は変わらない。
pub fn fence_text(line: &[u32]) -> String {
    line.iter()
        .map(|&code| char::from_u32(code).unwrap_or('\u{fffd}'))
        .collect()
}

/// `check_checkboxes(before, after)`。`outer` は `check_checkboxes` を呼んだ段まで(`<module>` から)。
pub fn check_checkboxes(before: &[u32], after: &[u32], outer: &[Frame]) -> Result<Counts, PyError> {
    let with = |more: &[Frame]| [outer, more].concat();
    let old = splitlines(before, true);
    let new = splitlines(after, true);
    if old.len() != new.len() {
        return Err(PyError::issue(
            with(&[f::CHECK_LINES]),
            "チェック以外の変更がある(行数)",
        ));
    }
    let mut fence_lines: Vec<String> = old
        .iter()
        .map(|line| {
            let end = line
                .iter()
                .rposition(|&c| c != 0x0d && c != 0x0a)
                .map_or(0, |i| i + 1);
            fence_text(&line[..end])
        })
        .collect();
    if let Some(first) = fence_lines.first_mut()
        && let Some(rest) = first.strip_prefix('\u{feff}')
    {
        *first = rest.to_owned();
    }
    let refs: Vec<&str> = fence_lines.iter().map(String::as_str).collect();
    let fenced = match normalize::fence_flags(&refs, FencePolicy::Strict) {
        Ok(fenced) => fenced,
        Err(message) => {
            let site = if message == normalize::UNCLOSED_ERROR {
                f::FENCE_UNCLOSED
            } else {
                f::FENCE_INDENT
            };
            return Err(PyError::issue_from(
                Raised::single(
                    vec![f::CHECK_FENCES, site],
                    Exception::new("issue_task_fences.DigestError", message.clone()),
                ),
                with(&[f::CHECK_FENCE_RAISE]),
                &message,
            ));
        }
    };
    let mut counts = Counts {
        changed: 0,
        total: 0,
        complete_before: 0,
    };
    for ((line, revised), in_fence) in old.iter().zip(&new).zip(&fenced) {
        let found = if *in_fence { None } else { checkbox(line) };
        if let Some((_, mark)) = found {
            counts.total += 1;
            if mark == u32::from(b'x') || mark == u32::from(b'X') {
                counts.complete_before += 1;
            }
        }
        if line == revised {
            continue;
        }
        let Some((at, _)) = found.filter(|&(_, mark)| mark == u32::from(b' ')) else {
            return Err(PyError::issue(
                with(&[f::CHECK_NOT_CHECKBOX]),
                "チェック以外の変更がある。許すのはフェンス外の - [ ] から - [x] だけ",
            ));
        };
        let mut expected = line[..at].to_vec();
        expected.push(u32::from(b'x'));
        expected.extend_from_slice(&line[at + 1..]);
        if *revised != expected.as_slice() {
            return Err(PyError::issue(
                with(&[f::CHECK_CHANGED]),
                "チェック以外の変更がある。行の本文と改行は変えられない",
            ));
        }
        counts.changed += 1;
    }
    Ok(counts)
}
