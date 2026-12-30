//! 本文の出どころ(ローカルの MD か、外部の本文の控え)と、本文ダイジェスト(旧版 679〜684・713〜768 行)。
use super::args::Args;
use super::files::read_regular;
use super::paths::{absolute, is_dir, path_of, public_path, rel_path, resolve};
use super::state::{add_text, get, item, join_value};
use super::store::is_sha256;
use super::{Cps, Guard, caused, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{as_text, sha_hex, text, text_of};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::task_digest::normalize;

/// 旧版の大域変数 `TASK_SOURCE`(外部の本文)。
#[derive(Clone, Debug)]
pub struct TaskSource {
    pub task_id: PyValue,
    /// 文字列か `None`。記録から読んだ値は、使う所で型を確かめる。
    pub task_dir: PyValue,
    pub body_path: Cps,
    pub body_sha256: Cps,
}

impl TaskSource {
    /// `"@external:" + TASK_SOURCE["task_id"]`。
    pub fn identity(&self) -> Result<Cps, PyException> {
        add_text("@external:", &self.task_id)
    }
}

/// 旧版 `body_digest`(679 行)。
pub fn body_digest(raw: &[u8]) -> Result<String, PyException> {
    let failed = |error: PyException| {
        let reason = super::lossy(error.message.as_codepoints());
        caused(&format!("task 本文 digest を算出できない: {reason}"), error)
    };
    let shown: String = decode_utf8(raw, false)
        .map_err(failed)?
        .iter()
        .map(|&c| char::from_u32(c).expect("厳密な UTF-8 の文字"))
        .collect();
    normalize::body(&shown)
        .map(|body| normalize::digest(&body))
        .map_err(|reason| failed(PyException::new("DigestError", &reason)))
}

/// 地点つきの [`body_digest`]。
pub fn checked_digest(guard: &mut Guard<'_>, raw: &[u8]) -> Result<PyValue, PyException> {
    guard.through(super::inject::sites::BODY_DIGEST, None, |_| {
        body_digest(raw).map(|value| text_of(&value))
    })
}

/// 旧版 `task_bytes`(713 行)。
pub fn task_bytes(guard: &mut Guard<'_>, data: &PyDict) -> Result<Vec<u8>, PyException> {
    let path = match &guard.task_source {
        Some(source) => PyPath::new(&source.body_path),
        None => join_value(&path_of(get(data, "task_root")?)?, get(data, "task_path")?)?,
    };
    let raw = read_regular(guard, &path, "対象 task MD")?;
    if text_of(&sha_hex(&raw)).py_ne(get(data, "task_sha256")?) {
        return Err(guard_error("task MD が収集中に変わった"));
    }
    Ok(raw)
}

/// 旧版 `source_identity`(767 行)。
pub fn source_identity(guard: &Guard<'_>) -> PyValue {
    guard.task_source.as_ref().map_or(PyValue::None, |source| {
        let mut found = PyDict::new();
        found.insert_str("task_id", source.task_id.clone());
        found.insert_str("task_dir", source.task_dir.clone());
        PyValue::Dict(found)
    })
}

fn is_none(value: &PyValue) -> bool {
    matches!(value, PyValue::None)
}

/// `re.fullmatch(r"[A-Za-z0-9_.:-]+", value)`。
fn is_task_id(value: &PyValue) -> bool {
    as_text(value).is_some_and(|id| {
        !id.is_empty()
            && id.iter().all(|&c| {
                char::from_u32(c).is_some_and(|c| {
                    c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | ':' | '-')
                })
            })
    })
}

/// 旧版 `configure_source`(721 行)。`guard` の `task_source` と `task_root` を決め、本文のパスを返す。
pub fn configure_source(
    guard: &mut Guard<'_>,
    args: &Args,
    root: &PyPath,
    patterns: &[Cps],
    saved: Option<&PyDict>,
) -> Result<PyPath, PyException> {
    // 旧版は、空の辞書を「無し」とみなす。
    let saved = saved.filter(|saved| !saved.is_empty());
    guard.task_source = None;
    let task_root = match saved {
        Some(saved) => path_of(get(saved, "task_root")?)?,
        None if args.given("task_root") => absolute(&args.path("task_root")?)?,
        None => root.clone(),
    };
    guard.task_root = Some(task_root.clone());
    if resolve(guard, &task_root, false)? != task_root || !is_dir(guard, &task_root)? {
        return Err(guard_error("task-root が通常ディレクトリでない"));
    }
    if args.given("task_root") && absolute(&args.path("task_root")?)? != task_root {
        return Err(guard_error("task-root が開始時と違う"));
    }
    let source = saved
        .and_then(|saved| saved.get_str("task_source"))
        .filter(|source| source.truthy());
    let external = args.given("task_body");
    if external && args.given("task_md") {
        return Err(guard_error("task MD と外部本文は併用できない"));
    }
    if external || source.is_some() {
        return external_source(guard, args, &task_root, patterns, source);
    }
    if let Some(saved) = saved {
        let path = join_value(&task_root, get(saved, "task_path")?)?;
        if args.given("task_md") && absolute(&args.path("task_md")?)? != path {
            return Err(guard_error("task MD が開始時と違う"));
        }
        return Ok(path);
    }
    if !args.given("task_md") {
        return Err(guard_error("task MD または外部 task 本文が必要"));
    }
    absolute(&args.path("task_md")?)
}

fn external_source(
    guard: &mut Guard<'_>,
    args: &Args,
    task_root: &PyPath,
    patterns: &[Cps],
    source: Option<&PyValue>,
) -> Result<PyPath, PyException> {
    let expected = args.value("expect_task_body_sha256");
    if !args.given("task_body") || !is_sha256(&expected) {
        return Err(guard_error(
            "外部 task 本文には fresh な控えと外部保持 sha256 が必要",
        ));
    }
    let given_id = args.value("task_id");
    let given_dir = args.value("task_dir");
    let relative_dir = || -> Result<PyValue, PyException> {
        rel_path(task_root, &absolute(&path_of(&given_dir)?)?, "task_dir").map(text)
    };
    let (task_id, directory) = match source {
        Some(source) => {
            let task_id = item(source, "task_id")?.clone();
            let directory = item(source, "task_dir")?.clone();
            if !is_none(&given_id) && given_id.py_ne(&task_id) {
                return Err(guard_error("task-id が開始時と違う"));
            }
            if !is_none(&given_dir) && relative_dir()?.py_ne(&directory) {
                return Err(guard_error("task-dir が開始時と違う"));
            }
            (task_id, directory)
        }
        None => {
            if !is_task_id(&given_id) {
                return Err(guard_error("外部 task の task-id が必要"));
            }
            let directory = if is_none(&given_dir) {
                PyValue::None
            } else {
                relative_dir()?
            };
            (given_id, directory)
        }
    };
    let path = absolute(&args.path("task_body")?)?;
    public_path(guard, task_root, &path, &patterns[1..], "外部 task 本文")?;
    if resolve(guard, &path.parent(), false)? != path.parent() {
        return Err(guard_error("外部 task 本文の親に symlink がある"));
    }
    if !is_none(&directory) {
        let place = join_value(task_root, &directory)?;
        if resolve(guard, &place, false)? != place || !is_dir(guard, &place)? {
            return Err(guard_error(
                "task_dir が通常の管理ルート内ディレクトリでない",
            ));
        }
    }
    guard.task_source = Some(TaskSource {
        task_id,
        task_dir: directory,
        body_path: path.to_cps(),
        body_sha256: as_text(&expected).unwrap_or_default().to_vec(),
    });
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::super::child::compile_excludes;
    use super::super::testing::{Scratch, TASK, message};
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;

    #[test]
    fn the_digest_ignores_only_the_mutable_lines() {
        let first = body_digest(TASK.as_bytes()).unwrap();
        let done = TASK.replace("🚧 進行中", "✅ 完了") + "- 記録\n";
        assert_eq!(body_digest(done.as_bytes()).unwrap(), first);
        assert_ne!(
            body_digest(TASK.replace("x\n", "y\n").as_bytes()).unwrap(),
            first
        );
        let found = message(body_digest(b"\xff"));
        assert_eq!(
            found,
            "task 本文 digest を算出できない: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"
        );
        let found = message(body_digest(b"x\n"));
        assert!(found.starts_with("task 本文 digest を算出できない: コードフェンスの外の"));
    }

    /// `start` の引数で、出どころを決める。
    fn configure(
        dir: &Scratch,
        extra: &[&str],
        saved: Option<&PyDict>,
    ) -> Result<(String, Option<TaskSource>), PyException> {
        let line = [
            "start",
            "--cwd",
            "@/repo",
            "--state",
            "@/s",
            "--exclude-ere",
            "none",
        ];
        let args = dir.args(&[&line[..], extra].concat());
        let mut guard = dir.guard();
        let patterns = compile_excludes(&mut guard, &args.values("exclude_ere"))?;
        let root = dir.path("repo");
        let path = configure_source(&mut guard, &args, &root, &patterns, saved)?;
        Ok((to_string(&path.to_cps()), guard.task_source))
    }

    #[test]
    fn a_local_task_and_an_external_body_do_not_mix() {
        let dir = Scratch::with_repository();
        dir.write("body", TASK.as_bytes());
        let task = ["--task-md", "@/repo/tasks/進行中_t.md"];
        let (path, source) = configure(&dir, &task, None).unwrap();
        assert!(path.ends_with("/repo/tasks/進行中_t.md") && source.is_none());
        let sum = sha_hex(TASK.as_bytes());
        let body = ["--task-body", "@/body", "--expect-task-body-sha256", &sum];
        let named = [&body[..], &["--task-id", "o/r#1"]].concat();
        let good = [&body[..], &["--task-id", "Issue-1"]].concat();
        let (path, source) = configure(&dir, &good, None).unwrap();
        assert!(path.ends_with("/body"));
        let source = source.unwrap();
        assert_eq!(to_string(&source.identity().unwrap()), "@external:Issue-1");
        assert!(matches!(source.task_dir, PyValue::None));
        let with_dir = [&good[..], &["--task-dir", "@/repo/tasks"]].concat();
        let (_, source) = configure(&dir, &with_dir, None).unwrap();
        assert!(source.unwrap().task_dir.py_eq(&PyValue::from("tasks")));
        let no_dir = [&good[..], &["--task-dir", "@/repo/none"]].concat();
        let both = [&good[..], &task].concat();
        let sums = "外部 task 本文には fresh な控えと外部保持 sha256 が必要";
        for (extra, reason) in [
            (&[][..], "task MD または外部 task 本文が必要"),
            (&both, "task MD と外部本文は併用できない"),
            (&body, "外部 task の task-id が必要"),
            (&named, "外部 task の task-id が必要"),
            (&body[..2], sums),
            (&no_dir, "task_dir が通常の管理ルート内ディレクトリでない"),
            (
                &["--task-root", "@/none"],
                "task-root が通常ディレクトリでない",
            ),
        ] {
            assert_eq!(message(configure(&dir, extra, None)), reason);
        }
    }

    #[test]
    fn the_saved_source_must_stay_the_same() {
        let dir = Scratch::with_repository();
        dir.write("body", TASK.as_bytes());
        let mut saved = PyDict::new();
        saved.insert_str("task_root", text(dir.path("repo").to_cps()));
        saved.insert_str("task_path", text_of("tasks/進行中_t.md"));
        let (path, _) = configure(&dir, &[], Some(&saved)).unwrap();
        assert!(path.ends_with("/repo/tasks/進行中_t.md"));
        let other = ["--task-md", "@/repo/other.md"];
        assert_eq!(
            message(configure(&dir, &other, Some(&saved))),
            "task MD が開始時と違う"
        );
        assert_eq!(
            message(configure(&dir, &["--task-root", "@/home"], Some(&saved))),
            "task-root が開始時と違う"
        );
        let mut source = PyDict::new();
        source.insert_str("task_id", text_of("Issue-1"));
        source.insert_str("task_dir", PyValue::None);
        saved.insert_str("task_source", PyValue::Dict(source));
        let sum = sha_hex(TASK.as_bytes());
        let body = ["--task-body", "@/body", "--expect-task-body-sha256", &sum];
        configure(&dir, &body, Some(&saved)).unwrap();
        for (extra, reason) in [
            (["--task-id", "Issue-2"], "task-id が開始時と違う"),
            (["--task-dir", "@/repo/tasks"], "task-dir が開始時と違う"),
        ] {
            let line = [&body[..], &extra].concat();
            assert_eq!(message(configure(&dir, &line, Some(&saved))), reason);
        }
    }
}
