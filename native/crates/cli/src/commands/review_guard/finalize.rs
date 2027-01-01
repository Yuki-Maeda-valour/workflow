//! 完了か保留を書き込んだ後の、タスクの本文(旧版 993〜1031・1393〜1404 行)。
use super::args::Args;
use super::check::{check_current, is, new_task_path};
use super::evidence::{evidence, is_hold, push};
use super::files::create_bytes;
use super::inject::sites;
use super::paths::absolute;
use super::seal::read_context;
use super::source::checked_digest;
use super::state::{add_text, digest_json, get};
use super::store::{b64decode, safe_output};
use super::{Cps, Guard, frame, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{as_text, ends_with, lit, sha_hex, starts_with};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::py::encode_strict;

const LF: u32 = 0x0a;
const CR: u32 = 0x0d;

/// `text.splitlines(keepends=True)`。
fn lines_with_ends(text: &[u32]) -> Vec<Cps> {
    let (mut lines, mut start) = (Vec::new(), 0);
    for (index, &code) in text.iter().enumerate() {
        let ends = matches!(
            code,
            LF | 0x0b | 0x0c | CR | 0x1c | 0x1d | 0x1e | 0x85 | 0x2028 | 0x2029
        );
        if ends && !(code == CR && text.get(index + 1) == Some(&LF)) {
            lines.push(text[start..=index].to_vec());
            start = index + 1;
        }
    }
    if start < text.len() {
        lines.push(text[start..].to_vec());
    }
    lines
}

/// 行の頭の空白 3 つまでを外す。
fn unindented(line: &[u32]) -> &[u32] {
    let spaces = line.iter().take(3).take_while(|&&c| c == 0x20).count();
    &line[spaces..]
}

/// コードの囲みの始まり(`` ^ {0,3}(`{3,}|~{3,}) ``)の、記号と長さ。
fn fence_start(line: &[u32]) -> Option<(u32, usize)> {
    let rest = unindented(line);
    let mark = *rest.first()?;
    let count = rest.iter().take_while(|&&c| c == mark).count();
    (matches!(char::from_u32(mark), Some('`' | '~')) && count >= 3).then_some((mark, count))
}

/// 囲みの終わり(始まりと同じ記号が同じ数以上と、後ろの空白だけ)か。
fn closes(line: &[u32], (mark, count): (u32, usize)) -> bool {
    let rest = unindented(line);
    let found = rest.iter().take_while(|&&c| c == mark).count();
    found >= count && rest[found..].iter().all(|c| matches!(c, 0x20 | 0x09))
}

/// 囲みの外にある `## 追加修正記録` の行の番号。閉じない囲みなどは、本文ダイジェストが先に拒んでいる。
fn record_sections(lines: &[Cps]) -> Vec<usize> {
    let title = lit("## 追加修正記録");
    let (mut fence, mut found) = (None, Vec::new());
    for (index, line) in lines.iter().enumerate() {
        let kept = line.iter().rposition(|c| !matches!(*c, LF | CR));
        let bare = &line[..kept.map_or(0, |last| last + 1)];
        if let Some(open) = fence {
            if closes(bare, open) {
                fence = None;
            }
        } else if let Some(open) = fence_start(bare) {
            fence = Some(open);
        } else if bare == title {
            found.push(index);
        }
    }
    found
}

/// 最初から `from` 行目の後で、次の `## ` の行の番号。無ければ行の数。
fn next_heading(lines: &[Cps], from: usize) -> usize {
    let found = lines[from..]
        .iter()
        .position(|line| starts_with(line, "## "));
    found.map_or(lines.len(), |index| from + index)
}

/// 旧版 `final_bytes`(993 行)。ヘッダの状態の 1 行と、追加修正記録の節の最後への追記だけを変える。
/// `mode` は `complete` か `pending`。
pub fn final_bytes(
    guard: &mut Guard<'_>,
    saved: &PyDict,
    proof: &PyDict,
    mode: &PyValue,
) -> Result<Vec<u8>, PyException> {
    let _frame = frame();
    guard.through(sites::r4v2::FINAL_BYTES, None, |guard| {
        convert(guard, saved, proof, mode)
    })
}

fn convert(
    guard: &mut Guard<'_>,
    saved: &PyDict,
    proof: &PyDict,
    mode: &PyValue,
) -> Result<Vec<u8>, PyException> {
    let pending = is(mode, "pending");
    if pending != is_hold(saved)? {
        return Err(guard_error("完了と未承認保留の区分が一致しない"));
    }
    new_task_path(saved, mode)?;
    let original = get(saved, "task_original")?;
    let raw = b64decode(as_text(original).ok_or_else(|| {
        PyException::type_error(&format!(
            "argument should be a bytes-like object or ASCII string, not '{}'",
            original.type_name()
        ))
    })?)?;
    let mut lines = lines_with_ends(&decode_utf8(&raw, false)?);
    let heading = next_heading(&lines, 0);
    let mut status = (0..heading).filter(|&i| starts_with(&lines[i], "> **ステータス**:"));
    let first = status.next();
    if status.next().is_some() {
        return Err(guard_error("ステータス行が重複"));
    }
    if let Some(index) = first {
        let newline = if ends_with(&lines[index], "\r\n") {
            "\r\n"
        } else {
            "\n"
        };
        let mut line = lit("> **ステータス**: ");
        if is(mode, "complete") {
            line.extend(add_text("✅ 完了(", get(proof, "record_date")?)?);
            line.extend(lit(")"));
        } else {
            line.extend(lit("保留（未承認保存）"));
        }
        line.extend(lit(newline));
        lines[index] = line;
    }
    let [section] = record_sections(&lines)[..] else {
        return Err(guard_error("追加修正記録節を一意に決められない"));
    };
    let end = next_heading(&lines, section + 1);
    // 旧版は、保留のときも完了の行を組み立てる。型の違う根拠で止まる所を合わせる。
    let mut record = add_text("\n- 検証器記録: ", get(proof, "verdict")?)?;
    let sum = digest_json(&PyValue::Dict(proof.clone()))?;
    record.extend(lit(&format!(" / 根拠 sha256:{sum} / review:")));
    push(&mut record, get(saved, "review_binding_sha256")?)?;
    record.extend(lit("\n"));
    if pending {
        record = add_text("\n- **保留**(ship-task・", get(proof, "record_date")?)?;
        record.extend(lit("): "));
        push(&mut record, get(proof, "hold_reason")?)?;
        record.extend(lit(" — "));
        push(&mut record, get(proof, "hold_next")?)?;
        record.extend(lit(&format!(" / UNAPPROVED / 根拠 sha256:{sum}\n")));
    }
    if !ends_with(&lines[end - 1], "\n") {
        record.insert(0, LF);
    }
    lines.insert(end, record);
    let result = encode_strict(&lines.concat())?;
    if checked_digest(guard, &result)?.py_ne(get(saved, "task_body_digest")?) {
        return Err(guard_error("最終記録の変換で task 本文 digest が変わった"));
    }
    Ok(result)
}

/// 旧版 `finalize`(1393 行)。
pub fn finalize(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let context = read_context(guard, args)?;
    if !check_current(guard, args, &context)? {
        return Err(guard_error("最終 task 生成前に集合が変わった"));
    }
    let proof = evidence(guard, args, &context)?;
    let transition = args.value("transition");
    let raw = final_bytes(guard, &context.saved, &proof, &transition)?;
    let out = absolute(&args.path("out")?)?;
    safe_output(guard, &out, &context.root)?;
    create_bytes(guard, &out, &raw)?;
    guard.print(&lit(&format!("EXPECTED_TASK_SHA256={}", sha_hex(&raw))))?;
    let name = new_task_path(&context.saved, &transition)?;
    guard.print(&add_text("TASK_PATH=", &name)?)?;
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::super::check::tests::{moved, run, sealed, sum};
    use super::super::source::body_digest;
    use super::super::store::b64encode;
    use super::super::testing::{TASK, guard, message};
    use super::*;
    use crate::commands::environment_guard::pyops::{text, text_of};
    use crate::commands::environment_guard::pystr::cps;

    fn saved(raw: &str, phase: &str) -> PyDict {
        let mut data = PyDict::new();
        data.insert_str("phase", text_of(phase));
        data.insert_str("task_path", text_of("tasks//進行中_t.md"));
        data.insert_str("task_original", text_of(&b64encode(raw.as_bytes())));
        data.insert_str("review_binding_sha256", text_of("B"));
        let digest = body_digest(raw.as_bytes()).unwrap_or_default();
        data.insert_str("task_body_digest", text_of(&digest));
        data
    }

    fn proof() -> PyDict {
        let mut data = PyDict::new();
        for (key, value) in [
            ("verdict", "APPROVED"),
            ("record_date", "2027-01-15"),
            ("hold_reason", "S1 r"),
            ("hold_next", "n"),
        ] {
            data.insert_str(key, text_of(value));
        }
        data
    }

    fn convert(raw: &str, mode: &str) -> Result<String, PyException> {
        let phase = if mode == "pending" { "hold" } else { "doc" };
        let saved = saved(raw, phase);
        final_bytes(&mut guard(), &saved, &proof(), &text_of(mode))
            .map(|raw| String::from_utf8(raw).unwrap())
    }

    /// 完了の追記。
    fn record() -> String {
        let sum = digest_json(&PyValue::Dict(proof())).unwrap();
        format!("\n- 検証器記録: APPROVED / 根拠 sha256:{sum} / review:B\n")
    }

    #[test]
    fn only_the_status_and_the_record_change() {
        let done = TASK.replace("🚧 進行中", "✅ 完了(2027-01-15)") + &record();
        assert_eq!(convert(TASK, "complete").unwrap(), done);
        let sum = digest_json(&PyValue::Dict(proof())).unwrap();
        let held = TASK.replace("🚧 進行中", "保留（未承認保存）")
            + &format!(
                "\n- **保留**(ship-task・2027-01-15): S1 r — n / UNAPPROVED / 根拠 sha256:{sum}\n"
            );
        assert_eq!(convert(TASK, "pending").unwrap(), held);
        // 追記は、次の `## ` の前に入る。囲みの中の見出しは数えない。
        let raw =
            "# t\n> **ステータス**: x\n## 本文\n```\n## 追加修正記録\n```\n## 追加修正記録\nold";
        let next = format!("{raw}\n## 次\n");
        let status = |raw: &str| raw.replacen(": x", ": ✅ 完了(2027-01-15)", 1);
        let expected = status(raw) + "\n" + &record() + "## 次\n";
        assert_eq!(convert(&next, "complete").unwrap(), expected);
        // 最後の行に改行が無ければ、足してから追記する。
        assert_eq!(
            convert(raw, "complete").unwrap(),
            status(raw) + "\n" + &record()
        );
    }

    #[test]
    fn line_ends_are_kept() {
        let raw = TASK.replace('\n', "\r\n");
        let done = raw.replace("🚧 進行中", "✅ 完了(2027-01-15)") + &record();
        assert_eq!(convert(&raw, "complete").unwrap(), done);
        let shown = |raw: &str| -> Vec<String> {
            let lines = lines_with_ends(&cps(raw));
            lines
                .iter()
                .map(|line| line.iter().map(|&c| char::from_u32(c).unwrap()).collect())
                .collect()
        };
        let raw = "a\r\nb\rc\n\n\u{b}d\u{c}\u{1c}\u{1d}\u{1e}\u{85}\u{2028}\u{2029}\u{1f}e";
        let parts = [
            "a\r\n", "b\r", "c\n", "\n", "\u{b}", "d\u{c}", "\u{1c}", "\u{1d}", "\u{1e}", "\u{85}",
            "\u{2028}", "\u{2029}", "\u{1f}e",
        ];
        assert_eq!(shown(raw), parts);
        assert!(shown("").is_empty());
    }

    #[test]
    fn fences_open_and_close_as_in_markdown() {
        let start = |raw: &str| fence_start(&cps(raw)).map(|(_, count)| count);
        for (raw, count) in [("```", 3), ("   ~~~~ x", 4), ("```a`", 3)] {
            assert_eq!(start(raw), Some(count), "{raw}");
        }
        for raw in ["``", "    ```", "x```", "\t```", "~~`", ""] {
            assert_eq!(start(raw), None, "{raw}");
        }
        let open = (u32::from('`'), 4);
        for (raw, closed) in [
            ("````", true),
            ("   ````` \t", true),
            ("```", false),
            ("~~~~", false),
            ("```` x", false),
            ("    ````", false),
        ] {
            assert_eq!(closes(&cps(raw), open), closed, "{raw}");
        }
    }

    #[test]
    fn a_body_that_cannot_be_converted_stops() {
        let twice = TASK.replace("\n## 本文", "> **ステータス**: y\n\n## 本文");
        let sections = "追加修正記録節を一意に決められない";
        for (raw, reason) in [
            (twice.clone(), "ステータス行が重複"),
            (TASK.replace("## 追加修正記録", "## 記録"), sections),
            (TASK.to_owned() + "## 追加修正記録\n", sections),
        ] {
            assert_eq!(message(convert(&raw, "complete")), reason);
        }
        let mode = text_of("complete");
        let stop = |saved: &PyDict, proof: &PyDict| {
            message(final_bytes(&mut guard(), saved, proof, &mode))
        };
        let good = saved(TASK, "doc");
        let with = |data: &PyDict, key: &str, value: PyValue| {
            let mut data = data.clone();
            data.insert_str(key, value);
            data
        };
        let base64 = "argument should be a bytes-like object or ASCII string, not 'int'";
        let surrogate =
            "'utf-8' codec can't encode character '\\ud800' in position 23: surrogates not allowed";
        for (saved, proof, reason) in [
            (
                saved(TASK, "hold"),
                proof(),
                "完了と未承認保留の区分が一致しない",
            ),
            (
                with(&good, "task_path", text_of("tasks/t.md")),
                proof(),
                "状態遷移元が 進行中_ ではない",
            ),
            (with(&good, "task_original", 5.into()), proof(), base64),
            (
                good.clone(),
                with(&proof(), "record_date", 5.into()),
                "can only concatenate str (not \"int\") to str",
            ),
            (
                good.clone(),
                with(&proof(), "record_date", text(vec![0xd800])),
                surrogate,
            ),
            (
                with(&good, "task_body_digest", text_of("x")),
                proof(),
                "最終記録の変換で task 本文 digest が変わった",
            ),
        ] {
            assert_eq!(stop(&saved, &proof), reason);
        }
    }

    #[test]
    fn an_existing_output_is_never_replaced() {
        let dir = sealed();
        moved(&dir, "complete", &[]);
        let tasks = dir.0.join("repo/tasks");
        std::fs::remove_file(tasks.join("完了_t.md")).unwrap();
        dir.write("repo/tasks/進行中_t.md", TASK.as_bytes());
        let proof = sum(&dir, "evidence.json");
        let line = |out| {
            let line = [
                "--evidence",
                "@/evidence.json",
                "--expect-evidence-sha256",
                &proof,
            ];
            let more = ["--transition", "complete", "--out", out];
            run(&dir, finalize, "finalize", &[line, more].concat())
        };
        let before = sum(&dir, "expected.md");
        assert_eq!(message(line("@/expected.md")), "出力先は未使用のパスが必要");
        assert_eq!(line("@/again.md").unwrap(), 0);
        assert_eq!(
            [sum(&dir, "expected.md"), sum(&dir, "again.md")],
            [before.clone(), before]
        );
        dir.write("repo/new.txt", b"x");
        assert_eq!(
            message(line("@/third.md")),
            "最終 task 生成前に集合が変わった"
        );
        assert!(!dir.0.join("third.md").exists());
    }
}
