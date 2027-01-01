//! 記録と今の集合の比べ(旧版 953〜977・1034〜1104 行)。
use super::args::Args;
use super::child::git;
use super::evidence::evidence;
use super::files::read_regular;
use super::finalize::final_bytes;
use super::inject::sites;
use super::paths::{absolute, path_of, public_path};
use super::seal::Context;
use super::state::{current, get, in_set, item, join_value, observation, set_of};
use super::{Cps, Guard, exception, frame, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{
    as_text, concat, iterate, lit, sha_hex, starts_with, text, text_of,
};
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pystr::{decimal, is_space, repr, split_whitespace};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};

/// 値が、決まった文字列と同じか。
pub fn is(value: &PyValue, expected: &str) -> bool {
    value.py_eq(&PyValue::from(expected))
}

/// `int(value, 8) & 0o111 != 0`。
fn executable(value: &PyValue) -> Result<bool, PyException> {
    let raw = as_text(value).ok_or_else(|| {
        PyException::type_error("int() can't convert non-string with explicit base")
    })?;
    let bits = octal_bits(raw).ok_or_else(|| {
        let shown = repr(raw).into_iter().take(200).collect::<Cps>();
        let message = lit("invalid literal for int() with base 8: ");
        exception("ValueError", concat(&[&message, &shown]))
    })?;
    Ok(bits & 0o111 != 0)
}

/// `int(text, 8)` の下の桁(2 の補数)。読めなければ `None`。
fn octal_bits(text: &[u32]) -> Option<u32> {
    let text: Vec<u8> = text
        .iter()
        .map(|&c| match c {
            0..=126 => c as u8,
            _ if is_space(c) => b' ',
            _ => decimal(c).map_or(b'?', |digit| b'0' + digit),
        })
        .collect();
    let space = |byte: &u8| matches!(byte, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c);
    let start = text.iter().position(|byte| !space(byte))?;
    let end = text.iter().rposition(|byte| !space(byte))? + 1;
    let mut digits = &text[start..end];
    let negative = digits[0] == b'-';
    if matches!(digits[0], b'+' | b'-') {
        digits = &digits[1..];
    }
    if let [b'0', b'o' | b'O', rest @ ..] = digits {
        digits = rest.strip_prefix(b"_").unwrap_or(rest);
    }
    let mut bits = 0_u32;
    // `_` は、数字と数字の間に 1 つだけ置ける。
    for part in digits.split(|&byte| byte == b'_') {
        if part.is_empty() {
            return None;
        }
        for byte in part {
            if !matches!(byte, b'0'..=b'7') {
                return None;
            }
            bits = (bits << 3) | u32::from(byte - b'0');
        }
    }
    Some(if negative { bits.wrapping_neg() } else { bits })
}

/// 旧版 `git_mode`(953 行)。
fn git_mode(entry: &PyValue) -> Result<&'static str, PyException> {
    let kind = item(entry, "kind")?;
    Ok(if is(kind, "gitlink") {
        "160000"
    } else if is(kind, "symlink") {
        "120000"
    } else if executable(item(entry, "mode")?)? {
        "100755"
    } else {
        "100644"
    })
}

/// 外部の本文を使う記録か(`saved.get("task_source")`)。
fn is_external(saved: &PyDict) -> bool {
    saved.get_str("task_source").is_some_and(PyValue::truthy)
}

/// 旧版 `new_task_path`(959 行)。`mode` は遷移の指定で、偽の値(指定なし)なら元の名前のまま。
pub fn new_task_path(saved: &PyDict, mode: &PyValue) -> Result<PyValue, PyException> {
    if !mode.truthy() || is_external(saved) {
        return get(saved, "task_path").cloned();
    }
    let path = path_of(get(saved, "task_path")?)?;
    let name = path.name();
    let old = "進行中_";
    if !starts_with(&name, old) {
        return Err(guard_error("状態遷移元が 進行中_ ではない"));
    }
    let new = if is(mode, "complete") {
        "完了_"
    } else {
        "保留_"
    };
    let name = concat(&[&lit(new), &name[lit(old).len()..]]);
    Ok(text(path.parent().join(&name).to_cps()))
}

/// 対象の MD が、管理ルートの commit に入るか。
fn task_in_root(saved: &PyDict) -> Result<bool, PyException> {
    Ok(get(saved, "task_root")?.py_eq(get(saved, "root")?))
}

/// 旧版 `expected_index`(968 行)。レビューした集合だけをステージしたときの index。
fn expected_index(saved: &PyDict, actual: &PyDict, mode: &PyValue) -> Result<PyDict, PyException> {
    let staged = |path: &PyValue, entry: &PyValue| {
        let mut found = PyDict::new();
        found.insert_str("path", path.clone());
        found.insert_str("mode", text_of(git_mode(entry)?));
        found.insert_str("oid", item(entry, "oid")?.clone());
        found.insert_str("stage", text_of("0"));
        Ok::<_, PyException>(PyValue::Dict(found))
    };
    let listed = get(saved, "commit_paths")?;
    let paths = set_of(iterate(listed)?)?;
    let mut result = PyDict::new();
    for entry in iterate(get(saved, "worktree")?)? {
        let path = item(&entry, "path")?;
        if in_set(&paths, path)? {
            result.insert(path.clone(), staged(path, &entry)?)?;
        }
    }
    if mode.truthy() && !is_external(saved) && task_in_root(saved)? {
        let (mut result, _) = without(&result, get(saved, "task_path")?)?;
        let name = new_task_path(saved, mode)?;
        for entry in iterate(get(actual, "worktree")?)? {
            if item(&entry, "path")?.py_eq(&name) {
                result.insert(name.clone(), staged(&name, &entry)?)?;
                return Ok(result);
            }
        }
        return Err(PyException::new("StopIteration", ""));
    }
    Ok(result)
}

/// `dict.pop(key, None)`。戻り値は、残りと、取り出した値。
fn without(from: &PyDict, key: &PyValue) -> Result<(PyDict, Option<PyValue>), PyException> {
    let found = from.get(key)?.cloned();
    let mut rest = PyDict::new();
    for (name, value) in from.iter() {
        if name.py_ne(key) {
            rest.insert(name.clone(), value.clone())?;
        }
    }
    Ok((rest, found))
}

/// `{item["path"]: item for item in items}`。
fn by_path(items: &PyValue) -> Result<PyDict, PyException> {
    let mut found = PyDict::new();
    for entry in iterate(items)? {
        found.insert(item(&entry, "path")?.clone(), entry)?;
    }
    Ok(found)
}

/// `{i["path"]: (i["mode"], i["_guard_oid"]) for i in items}`。機密のパスの、中身を読まずに持つ値。
fn guarded(items: &PyValue) -> Result<PyValue, PyException> {
    let mut found = PyDict::new();
    for entry in iterate(items)? {
        let path = item(&entry, "path")?.clone();
        let kept = [item(&entry, "mode")?, item(&entry, "_guard_oid")?];
        found.insert(path, PyValue::List(kept.map(Clone::clone).to_vec()))?;
    }
    Ok(PyValue::Dict(found))
}

/// 旧版 `finalized_bytes`(1034 行)。遷移の後の、対象の MD の中身。
fn finalized_bytes(
    guard: &mut Guard<'_>,
    args: &Args,
    context: &Context,
) -> Result<Option<Vec<u8>>, PyException> {
    let _frame = frame();
    let transition = args.value("task_transition");
    if !transition.truthy() {
        if args.given("expected_task") || args.given("expect_task_sha256") {
            return Err(guard_error("task 遷移の無い期待バイト指定"));
        }
        return Ok(None);
    }
    let proof = evidence(guard, args, context)?;
    let expected = final_bytes(guard, &context.saved, &proof, &transition)?;
    if !args.given("expected_task") || !args.given("expect_task_sha256") {
        return Err(guard_error("期待 task と外部保持 sha256 が必要"));
    }
    let (path, label) = (args.path("expected_task")?, "期待 task");
    public_path(guard, &context.root, &path, &context.patterns[1..], label)?;
    let supplied = read_regular(guard, &absolute(&path)?, label)?;
    if text_of(&sha_hex(&supplied)).py_ne(&args.value("expect_task_sha256")) || supplied != expected
    {
        return Err(guard_error(
            "期待 task が元本文と直接検証結果の正規変換に一致しない",
        ));
    }
    Ok(Some(expected))
}

/// 旧版 `check_current`(1096 行)。今の集合が記録と一致したか。
pub fn check_current(
    guard: &mut Guard<'_>,
    args: &Args,
    context: &Context,
) -> Result<bool, PyException> {
    let _frame = frame();
    let saved = &context.saved;
    if !get(saved, "sealed")?.truthy() {
        return Err(guard_error("seal 前の state は検証に使えない"));
    }
    let expected = finalized_bytes(guard, args, context)?;
    let (mode, transition) = (args.value("mode"), args.value("task_transition"));
    if !is(&mode, "pre-stage") {
        evidence(guard, args, context)?;
    }
    let mut paths = args.values("review_input");
    if paths.is_empty() {
        for input in iterate(get(saved, "review_inputs")?)? {
            paths.push(item(&input, "path")?.clone());
        }
    }
    let task = join_value(
        &path_of(get(saved, "task_root")?)?,
        &new_task_path(saved, &transition)?,
    )?;
    let reviews: Vec<PyPath> = paths
        .iter()
        .map(|path| absolute(&path_of(path)?))
        .collect::<Result<_, _>>()?;
    let actual = current(guard, &context.root, &task, &reviews, &context.patterns)?;
    guard.through(sites::r4v2::COMPARE, None, |guard| {
        compare(
            guard,
            &actual,
            context,
            &mode,
            &transition,
            expected.as_deref(),
        )
    })
}

/// 遷移で名前と中身の変わった MD を、一覧から 1 件ずつ外す。入れ替わり方が決まった形でなければ `None`。
fn replaced(
    actual: &PyValue,
    saved: &PyValue,
    names: (&PyValue, &PyValue),
    sum: &PyValue,
) -> Result<Option<(PyDict, PyDict)>, PyException> {
    let (old, new) = names;
    let (now, before) = (by_path(actual)?, by_path(saved)?);
    let (now, replacement) = without(&now, new)?;
    let (before, original) = without(&before, old)?;
    let (Some(replacement), Some(original)) = (replacement, original) else {
        return Ok(None);
    };
    if in_set(&now, old)? || in_set(&before, new)? {
        return Ok(None);
    }
    if !is(item(&replacement, "kind")?, "file")
        || item(&replacement, "sha256")?.py_ne(sum)
        || item(&replacement, "mode")?.py_ne(item(&original, "mode")?)
    {
        return Ok(None);
    }
    Ok(Some((now, before)))
}

/// 旧版 `compare`(1050 行)。
fn compare(
    guard: &mut Guard<'_>,
    actual: &PyDict,
    context: &Context,
    mode: &PyValue,
    transition: &PyValue,
    expected: Option<&[u8]>,
) -> Result<bool, PyException> {
    let saved = &context.saved;
    let (mut a, mut b) = (observation(actual)?, observation(saved)?);
    if transition.truthy() {
        let sum = text_of(&sha_hex(expected.unwrap_or_default()));
        let (old, new) = (get(saved, "task_path")?, new_task_path(saved, transition)?);
        if get(actual, "task_path")?.py_ne(&new) || get(actual, "task_sha256")?.py_ne(&sum) {
            return Ok(false);
        }
        let keys: &[&str] = if is_external(saved) {
            &[]
        } else if task_in_root(saved)? {
            &["worktree", "task_files"]
        } else {
            &["task_files"]
        };
        for key in keys {
            let Some((now, before)) = replaced(get(&a, key)?, get(&b, key)?, (old, &new), &sum)?
            else {
                return Ok(false);
            };
            a.insert_str(key, PyValue::Dict(now));
            b.insert_str(key, PyValue::Dict(before));
        }
        for key in ["task_path", "task_sha256"] {
            a.insert_str(key, get(&b, key)?.clone());
        }
    }
    // stage すると未追跡から外れる。無視された物のうち、commit の対象と対象の MD は比べない。
    // 記録の値が集合に入れられない種類なら、不一致にせず、旧版と同じ誤りで止まる。
    let mut staged = set_of(iterate(get(saved, "commit_paths")?)?)?;
    staged.insert(new_task_path(saved, transition)?, PyValue::None)?;
    for side in [&mut a, &mut b] {
        let mut kept = Vec::new();
        for path in iterate(get(side, "ignored")?)? {
            if !in_set(&staged, &path)? {
                kept.push(path);
            }
        }
        side.insert_str("ignored", PyValue::List(kept));
        if !is(mode, "pre-stage") {
            for key in ["head", "head_tree", "index_tree", "index"] {
                side.insert_str(key, PyValue::None);
            }
        }
    }
    if !same_set(a, b, actual, saved)? {
        return Ok(false);
    }
    if is(mode, "pre-stage") {
        return Ok(true);
    }
    // 除外したパスを先にステージしておく操作も、commit の候補へ運ばない。
    let index = guarded(get(actual, "excluded_index")?)?;
    if index.py_ne(&guarded(get(saved, "excluded_head_tree")?)?) {
        return Ok(false);
    }
    let entries = by_path(get(actual, "index")?)?;
    let wanted = expected_index(saved, actual, transition)?;
    if PyValue::Dict(entries).py_ne(&PyValue::Dict(wanted.clone())) {
        return Ok(false);
    }
    if is(mode, "stage") {
        return Ok(get(actual, "head")?.py_eq(get(saved, "head")?)
            && get(actual, "head_tree")?.py_eq(get(saved, "head_tree")?));
    }
    let mut wanted_tree = PyDict::new();
    for (path, entry) in wanted.iter() {
        let mode = item(entry, "mode")?;
        let kind = if is(mode, "160000") { "commit" } else { "blob" };
        let mut found = PyDict::new();
        found.insert_str("path", path.clone());
        found.insert_str("mode", mode.clone());
        found.insert_str("kind", text_of(kind));
        found.insert_str("oid", item(entry, "oid")?.clone());
        wanted_tree.insert(path.clone(), PyValue::Dict(found))?;
    }
    let tree = by_path(get(actual, "head_tree")?)?;
    if PyValue::Dict(tree).py_ne(&PyValue::Dict(wanted_tree)) {
        return Ok(false);
    }
    // 一つの正規の commit だけを許す。レビューしていない途中の commit を隠して tree を戻す操作も拒む。
    let args = ["rev-list", "--parents", "-n", "1", "HEAD"];
    let shown = decode_utf8(&git(guard, &context.root, &args, None, false)?, false)?;
    let parents = split_whitespace(&shown).into_iter().map(text).collect();
    let expected = vec![get(actual, "head")?.clone(), get(saved, "head")?.clone()];
    Ok(PyValue::List(parents).py_eq(&PyValue::List(expected)))
}

/// 観測した欄と、レビュー入力が同じか。
fn same_set(a: PyDict, b: PyDict, actual: &PyDict, saved: &PyDict) -> Result<bool, PyException> {
    Ok(PyValue::Dict(a).py_eq(&PyValue::Dict(b))
        && get(actual, "review_inputs")?.py_eq(get(saved, "review_inputs")?))
}

#[cfg(test)]
pub(super) mod tests {
    use super::super::Handler;
    use super::super::attest::attest;
    use super::super::finalize::finalize;
    use super::super::seal::{read_context, seal};
    use super::super::start::start;
    use super::super::state::binding;
    use super::super::store::write_state;
    use super::super::take::take;
    use super::super::testing::{Scratch, TASK, message};
    use super::super::verify::verify;
    use super::*;

    const COMMON: [&str; 6] = [
        "--cwd",
        "@/repo",
        "--exclude-ere",
        "none",
        "--state",
        "@/state",
    ];

    pub fn sum(dir: &Scratch, name: &str) -> String {
        sha_hex(&std::fs::read(dir.0.join(name)).unwrap())
    }

    const LOCAL: [&str; 2] = ["--task-md", "@/repo/tasks/進行中_t.md"];

    /// `start` と `take` まで進める。`source` は、対象の本文の指定。
    fn advance(dir: &Scratch, phase: &str, source: &[&str]) {
        dir.write("repo/source.txt", b"two\n");
        dir.write("repo/kept.ign", b"x");
        let line = [
            "start",
            "--cwd",
            "@/repo",
            "--exclude-ere",
            "none",
            "--state",
            "@/start",
        ];
        start(&mut dir.guard(), &dir.args(&[&line[..], source].concat())).unwrap();
        let started = sum(dir, "start/start.json");
        let line = [
            &["take"][..],
            &COMMON,
            &["--start-state", "@/start", "--phase", phase],
            &["--reviewer", "reviewer"],
            &["--expect-start-sha256", &started],
            source,
        ]
        .concat();
        take(&mut dir.guard(), &dir.args(&line)).unwrap();
    }

    fn seal_it(dir: &Scratch, source: &[&str]) {
        let input = ["--review-input", "@/repo/.claude/reviews/input.md"];
        run(dir, seal, "seal", &[&input, source].concat()).unwrap();
    }

    fn taken() -> Scratch {
        let dir = Scratch::with_repository();
        advance(&dir, "implementation", &LOCAL);
        dir
    }

    pub fn sealed() -> Scratch {
        let dir = taken();
        seal_it(&dir, &[]);
        dir
    }

    /// 未承認保存の記録まで進める。
    pub fn held() -> Scratch {
        let dir = Scratch::with_repository();
        advance(&dir, "hold", &LOCAL);
        dir
    }

    /// 決まった記録で、1 つのコマンドを流す。
    pub fn run(
        dir: &Scratch,
        body: Handler,
        name: &str,
        extra: &[&str],
    ) -> Result<i64, PyException> {
        run_with(&mut dir.guard(), dir, body, name, extra)
    }

    pub fn run_with(
        guard: &mut Guard<'_>,
        dir: &Scratch,
        body: Handler,
        name: &str,
        extra: &[&str],
    ) -> Result<i64, PyException> {
        let held = sum(dir, "state/manifest.json");
        let line = [
            &[name][..],
            &COMMON,
            &["--expect-state-sha256", &held],
            extra,
        ]
        .concat();
        body(guard, &dir.args(&line))
    }

    fn check(dir: &Scratch, extra: &[&str]) -> Result<bool, PyException> {
        run(dir, verify, "verify", extra).map(|code| code == 0)
    }

    /// 記録の `review_binding_sha256`。
    pub fn binding_of(dir: &Scratch) -> String {
        let raw = std::fs::read_to_string(dir.0.join("state/manifest.json")).unwrap();
        let start = raw.find("\"review_binding_sha256\": \"").unwrap() + 26;
        raw[start..start + 64].to_owned()
    }

    /// 承認の返答と、成功した検査の受領書を置く。
    pub fn write_results(dir: &Scratch) {
        let sum = binding_of(dir);
        dir.write(
            "reply.json",
            format!(
                r#"{{"reviewer":"reviewer","verdict":"APPROVED","issues":[],"review_binding_sha256":"{sum}"}}"#
            )
            .as_bytes(),
        );
        dir.write(
            "checks.json",
            format!(
                r#"{{"kind":"direct-checks","review_binding_sha256":"{sum}","clean_checkout":true,"results":[{{"name":"あ","argv":["true",1],"exit_code":0}}]}}"#
            )
            .as_bytes(),
        );
    }

    pub fn attest_with(dir: &Scratch, more: &[&str]) -> Result<i64, PyException> {
        let (reply, checks) = (sum(dir, "reply.json"), sum(dir, "checks.json"));
        let line = [
            &["--review-result", "@/reply.json"][..],
            &["--expect-review-sha256", &reply],
            &["--checks", "@/checks.json"],
            &["--expect-checks-sha256", &checks],
            &["--out", "@/evidence.json"],
            more,
        ]
        .concat();
        run(dir, attest, "attest", &line)
    }

    /// 根拠と、遷移の後の本文まで作り、作業ツリーの MD を置き換える。戻り値は、3 段階の `verify` に渡す引数。
    pub fn moved(dir: &Scratch, transition: &str, source: &[&str]) -> Vec<String> {
        if transition == "complete" {
            write_results(dir);
            attest_with(dir, source).unwrap();
        } else {
            let hold = ["--hold-reason", "S1 reason", "--hold-next", "next"];
            let line = [&hold[..], &["--out", "@/evidence.json"], source].concat();
            run(dir, attest, "attest", &line).unwrap();
        }
        let proof = sum(dir, "evidence.json");
        let held = ["--evidence", "@/evidence.json"];
        let line = [
            &held[..],
            &["--expect-evidence-sha256", &proof],
            &["--transition", transition, "--out", "@/expected.md"],
            source,
        ]
        .concat();
        run(dir, finalize, "finalize", &line).unwrap();
        if source.is_empty() {
            let new = if transition == "complete" {
                "完了_t.md"
            } else {
                "保留_t.md"
            };
            let tasks = dir.0.join("repo/tasks");
            std::fs::rename(tasks.join("進行中_t.md"), tasks.join(new)).unwrap();
            // 権限を保つため、中身だけを書き換える。
            let raw = std::fs::read(dir.0.join("expected.md")).unwrap();
            std::fs::write(tasks.join(new), raw).unwrap();
        }
        let expected = sum(dir, "expected.md");
        [
            &held[..],
            &["--expect-evidence-sha256", &proof],
            &["--task-transition", transition],
            &["--expected-task", "@/expected.md"],
            &["--expect-task-sha256", &expected],
        ]
        .concat()
        .into_iter()
        .map(str::to_owned)
        .collect()
    }

    /// 段階と、根拠の指定。
    fn at(dir: &Scratch, mode: &str, held: &[String]) -> Result<bool, PyException> {
        let held: Vec<&str> = held.iter().map(String::as_str).collect();
        check(dir, &[&["--mode", mode], &held[..]].concat())
    }

    /// 遷移のない `pre-stage` で、2 つの記録を比べる。
    fn compare_plain(actual: &PyDict, saved: &PyDict) -> Result<bool, PyException> {
        let context = Context {
            root: PyPath::new(&lit("/")),
            saved: saved.clone(),
            patterns: Vec::new(),
        };
        let mut held = super::super::testing::guard();
        let none = PyValue::None;
        compare(
            &mut held,
            actual,
            &context,
            &text_of("pre-stage"),
            &none,
            None,
        )
    }

    #[test]
    fn the_same_set_matches_and_any_change_does_not() {
        let dir = sealed();
        assert!(check(&dir, &[]).unwrap());
        assert!(check(&dir, &["--review-input", "@/repo/.claude/reviews/input.md"]).unwrap());
        dir.write("repo/new.txt", b"x");
        assert!(!check(&dir, &[]).unwrap());
        std::fs::remove_file(dir.0.join("repo/new.txt")).unwrap();
        assert!(check(&dir, &[]).unwrap());
        // レビュー入力だけの変化。
        dir.write("repo/.claude/reviews/input.md", b"changed\n");
        assert!(!check(&dir, &[]).unwrap());
    }

    #[test]
    fn an_unsealed_state_is_refused() {
        assert_eq!(
            message(check(&taken(), &[])),
            "seal 前の state は検証に使えない"
        );
    }

    #[test]
    fn a_completed_task_matches_at_every_stage() {
        for transition in ["complete", "pending"] {
            let dir = if transition == "complete" {
                sealed()
            } else {
                held()
            };
            let held = moved(&dir, transition, &[]);
            assert!(at(&dir, "pre-stage", &held).unwrap());
            // ステージの前は、index が候補と違う。
            assert!(!at(&dir, "stage", &held).unwrap());
            dir.git(&["add", "-A"]);
            assert!(at(&dir, "stage", &held).unwrap());
            // commit の前は、HEAD の tree が候補と違う。
            assert!(!at(&dir, "commit", &held).unwrap());
            dir.git(&["commit", "-q", "-m", "done"]);
            assert!(at(&dir, "commit", &held).unwrap());
            assert!(!at(&dir, "stage", &held).unwrap());
            // 遷移の指定が無ければ、名前の変わった MD を見つけられない。
            let error = at(&dir, "commit", &held[..4]).unwrap_err();
            assert!(error.is_instance("GuardError") || error.is_instance("OSError"));
        }
    }

    #[test]
    fn an_external_body_keeps_its_name() {
        let dir = Scratch::with_repository();
        dir.write("body", TASK.as_bytes());
        let body = sum(&dir, "body");
        let source = ["--task-body", "@/body", "--expect-task-body-sha256", &body];
        let named = [&source[..], &["--task-id", "Issue-1"]].concat();
        advance(&dir, "implementation", &named);
        seal_it(&dir, &source);
        let mut held = moved(&dir, "complete", &source);
        // 遷移の後の本文を、新しい控えとして渡す。
        held.extend(["--task-body", "@/expected.md"].map(str::to_owned));
        held.extend([
            "--expect-task-body-sha256".to_owned(),
            sum(&dir, "expected.md"),
        ]);
        assert!(at(&dir, "pre-stage", &held).unwrap());
        dir.git(&["add", "source.txt"]);
        assert!(at(&dir, "stage", &held).unwrap());
        dir.git(&["commit", "-q", "-m", "done"]);
        assert!(at(&dir, "commit", &held).unwrap());
        // 元の本文のままなら、不一致になる(1055 行)。
        let length = held.len();
        held[length - 3] = "@/body".to_owned();
        held[length - 1] = body.clone();
        assert!(!at(&dir, "commit", &held).unwrap());
    }

    #[test]
    fn a_wrong_replacement_of_the_task_is_a_mismatch() {
        let dir = sealed();
        let held = moved(&dir, "complete", &[]);
        let task = dir.0.join("repo/tasks/完了_t.md");
        let good = std::fs::read(&task).unwrap();
        // 1055 行: 中身の違い。
        std::fs::write(&task, [&good[..], b"x"].concat()).unwrap();
        assert!(!at(&dir, "pre-stage", &held).unwrap());
        std::fs::write(&task, &good).unwrap();
        // 1061 行: 元の名前の残り。
        let old = dir.write("repo/tasks/進行中_t.md", TASK.as_bytes());
        assert!(!at(&dir, "pre-stage", &held).unwrap());
        std::fs::remove_file(old).unwrap();
        // 1063 行: 権限の違い。
        let mode = |bits| {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&task, std::fs::Permissions::from_mode(bits)).unwrap();
        };
        let before = std::fs::metadata(&task).unwrap();
        mode(0o755);
        assert!(!at(&dir, "pre-stage", &held).unwrap());
        mode(std::os::unix::fs::PermissionsExt::mode(
            &before.permissions(),
        ));
        // 1074 行: ほかのファイル。
        dir.write("repo/new.txt", b"x");
        assert!(!at(&dir, "pre-stage", &held).unwrap());
        std::fs::remove_file(dir.0.join("repo/new.txt")).unwrap();
        assert!(at(&dir, "pre-stage", &held).unwrap());
    }

    #[test]
    fn a_wrong_index_or_commit_is_a_mismatch() {
        let dir = sealed();
        write_results(&dir);
        attest_with(&dir, &[]).unwrap();
        let proof = sum(&dir, "evidence.json");
        let held = [
            "--evidence",
            "@/evidence.json",
            "--expect-evidence-sha256",
            &proof,
        ]
        .map(str::to_owned);
        // 1085 行: index だけの中身の差し替え。
        dir.write("repo/source.txt", b"three\n");
        dir.git(&["add", "-A"]);
        dir.write("repo/source.txt", b"two\n");
        assert!(!at(&dir, "stage", &held).unwrap());
        dir.git(&["add", "-A"]);
        assert!(at(&dir, "stage", &held).unwrap());
        // 1087 行: 同じ tree の空の commit で、HEAD だけが動く。
        let tree = ["commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "empty"];
        let output = std::process::Command::new("git")
            .arg("-C")
            .arg(dir.0.join("repo"))
            .args(["-c", "user.name=u", "-c", "user.email=u@example.invalid"])
            .args(tree)
            .output()
            .unwrap();
        let empty = String::from_utf8(output.stdout).unwrap();
        dir.git(&["update-ref", "HEAD", empty.trim()]);
        assert!(!at(&dir, "stage", &held).unwrap());
        // 1090 行: HEAD の tree が候補と違う。
        assert!(!at(&dir, "commit", &held).unwrap());
        // 1093 行: 途中の commit を挟むと、tree が同じでも不一致。
        dir.git(&["commit", "-q", "-m", "done"]);
        assert!(!at(&dir, "commit", &held).unwrap());
        dir.git(&["reset", "-q", "--soft", "HEAD~2"]);
        dir.git(&["commit", "-q", "-m", "done"]);
        assert!(at(&dir, "commit", &held).unwrap());
    }

    #[test]
    fn a_staged_secret_is_a_mismatch_only_after_the_first_stage() {
        // 1081 行: `start` の前にステージした機密のパスは、`stage` だけが見つける。
        let dir = Scratch::with_repository();
        dir.write("repo/none.txt", b"secret");
        dir.git(&["add", "none.txt"]);
        advance(&dir, "implementation", &LOCAL);
        seal_it(&dir, &[]);
        write_results(&dir);
        attest_with(&dir, &[]).unwrap();
        let proof = sum(&dir, "evidence.json");
        let held = ["--evidence", "@/evidence.json"].map(str::to_owned);
        let held = [&held[..], &["--expect-evidence-sha256".to_owned(), proof]].concat();
        assert!(at(&dir, "pre-stage", &held).unwrap());
        dir.git(&["add", "source.txt"]);
        assert!(!at(&dir, "stage", &held).unwrap());
    }

    #[test]
    fn the_later_stages_and_a_transition_need_the_evidence() {
        let dir = sealed();
        let needed = "外部保持 hash を伴う直接検証結果が必要";
        for extra in [
            &["--mode", "stage"][..],
            &["--mode", "commit", "--evidence", "@/x"],
            &["--task-transition", "complete"],
        ] {
            assert_eq!(message(check(&dir, extra)), needed, "{extra:?}");
        }
        let held = moved(&dir, "complete", &[]);
        let missing = "期待 task と外部保持 sha256 が必要";
        assert_eq!(message(at(&dir, "pre-stage", &held[..6])), missing);
        assert_eq!(message(at(&dir, "pre-stage", &held[..8])), missing);
        let mut wrong = held.clone();
        wrong[9] = "0".repeat(64);
        let differs = "期待 task が元本文と直接検証結果の正規変換に一致しない";
        assert_eq!(message(at(&dir, "pre-stage", &wrong)), differs);
        // 渡された本文の sha256 が合っても、正規の変換と違えば止まる。
        dir.write("expected.md", b"x");
        wrong[9] = sum(&dir, "expected.md");
        assert_eq!(message(at(&dir, "pre-stage", &wrong)), differs);
        // 完了の根拠では、保留にできない。
        wrong[5] = "pending".to_owned();
        let kinds = "完了と未承認保留の区分が一致しない";
        assert_eq!(message(at(&dir, "pre-stage", &wrong)), kinds);
    }

    #[test]
    fn the_mode_of_a_file_is_read_as_octal() {
        for (raw, bits) in [
            ("0o644", 0o644),
            ("755", 0o755),
            (" +0O_7_5 ", 0o75),
            ("0_7", 7),
            ("\u{663}", 3),
            ("-1", u32::MAX),
        ] {
            assert_eq!(octal_bits(&lit(raw)), Some(bits), "{raw}");
        }
        for raw in [
            "", " ", "+", "0o", "8", "7__5", "7_", "_7", "0o__7", "- 5", "7\0",
        ] {
            assert_eq!(octal_bits(&lit(raw)), None, "{raw:?}");
        }
        assert_eq!(
            message(executable(&text_of("x'"))),
            "invalid literal for int() with base 8: \"x'\""
        );
        assert_eq!(
            message(executable(&PyValue::from(5))),
            "int() can't convert non-string with explicit base"
        );
    }

    #[test]
    fn expected_bytes_need_a_transition() {
        let dir = sealed();
        for extra in [["--expected-task", "x"], ["--expect-task-sha256", "x"]] {
            assert_eq!(
                message(check(&dir, &extra)),
                "task 遷移の無い期待バイト指定"
            );
        }
        // 空文字は、指定なしとみなす。
        assert!(check(&dir, &["--expected-task", "", "--expect-task-sha256", ""]).unwrap());
    }

    #[test]
    fn ignored_files_are_compared_without_the_paths_to_commit() {
        let dir = sealed();
        let held = sum(&dir, "state/manifest.json");
        let line = [&["verify"][..], &COMMON, &["--expect-state-sha256", &held]].concat();
        let (mut guard, args) = (dir.guard(), dir.args(&line));
        let context = read_context(&mut guard, &args).unwrap();
        // `ignored` だけが違う 2 つの記録。違う名前が commit の対象(か対象の MD)のときだけ、同じとみなす。
        let with = |key: &str, name: &str| {
            let mut data = context.saved.clone();
            let mut items = iterate(get(&data, key).unwrap()).unwrap();
            items.push(text_of(name));
            data.insert_str(key, PyValue::List(items));
            data
        };
        let saved = with("commit_paths", "staged.ign");
        assert!(compare_plain(&context.saved, &context.saved).unwrap());
        assert!(compare_plain(&with("ignored", "staged.ign"), &saved).unwrap());
        assert!(compare_plain(&with("ignored", "tasks/進行中_t.md"), &saved).unwrap());
        assert!(!compare_plain(&with("ignored", "other.ign"), &saved).unwrap());
        // 記録から読んだ場合も、同じ判定になる。
        let mut changed = with("ignored", "source.txt");
        binding(&mut changed).unwrap();
        std::fs::remove_dir_all(dir.0.join("state")).unwrap();
        write_state(&mut dir.guard(), &dir.path("state"), &changed).unwrap();
        assert!(check(&dir, &[]).unwrap());
    }

    #[test]
    fn values_that_no_set_can_hold_stop_the_check() {
        let dir = sealed();
        let held = sum(&dir, "state/manifest.json");
        let line = [&["verify"][..], &COMMON, &["--expect-state-sha256", &held]].concat();
        let (mut guard, args) = (dir.guard(), dir.args(&line));
        let good = read_context(&mut guard, &args).unwrap().saved;
        let with = |key: &str, value: PyValue| {
            let mut data = good.clone();
            data.insert_str(key, value);
            data
        };
        let (list, dict) = (PyValue::List(Vec::new()), PyValue::Dict(PyDict::new()));
        let one = |value: &PyValue| PyValue::List(vec![value.clone()]);
        for (value, kind) in [(&list, "list"), (&dict, "dict")] {
            let expected = format!("unhashable type: '{kind}'");
            for key in ["commit_paths", "ignored"] {
                let error = compare_plain(&good, &with(key, one(value))).unwrap_err();
                assert_eq!(error.type_name, "TypeError");
                assert_eq!(message::<bool>(Err(error)), expected, "{key}");
            }
            // 誤りの順: commit の対象、対象の MD、今の集合、記録。
            let mut both = with("commit_paths", one(value));
            both.insert_str("task_path", PyValue::from(5));
            both.insert_str("ignored", PyValue::from(5));
            assert_eq!(message(compare_plain(&good, &both)), expected);
            assert_eq!(
                message(compare_plain(&good, &with("task_path", value.clone()))),
                expected
            );
        }
        for key in ["commit_paths", "ignored"] {
            for (value, kind) in [(PyValue::from(5), "int"), (PyValue::None, "NoneType")] {
                assert_eq!(
                    message(compare_plain(&good, &with(key, value))),
                    format!("'{kind}' object is not iterable")
                );
            }
        }
        // `1`・`True`・`1.0` は同じ値。
        let nan = PyValue::Float(f64::NAN);
        for (known, found) in [
            (PyValue::from(1), PyValue::from(true)),
            (PyValue::Float(1.0), PyValue::from(1)),
            (nan.clone(), nan),
        ] {
            let mut data = with("ignored", one(&found));
            data.insert_str("commit_paths", one(&known));
            let mut actual = good.clone();
            actual.insert_str("ignored", PyValue::List(Vec::new()));
            assert!(compare_plain(&actual, &data).unwrap(), "{known:?}");
        }
    }
}
