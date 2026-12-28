//! 記録と今の集合の比べ(旧版 983〜1053 行)。この単位は、本文の状態の遷移が無い `pre-stage` だけを扱う。
//!
//! 残り(遷移・`stage`・`commit`・根拠の読み取り)は R4V-2(#591)が足す。それまでは境界の印と同じ誤りを返し、
//! 成功にも不一致にもしない。
use super::args::Args;
use super::paths::{absolute, path_of};
use super::seal::{Context, saved_task};
use super::state::{current, get, in_set, item, observation, set_of};
use super::{Guard, boundary, frame, guard_error};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::iterate;
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};

/// 旧版 `check_current`(1045 行)。今の集合が記録と一致したか。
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
    if args.given("task_transition") {
        return Err(boundary(args.command()));
    }
    if args.given("expected_task") || args.given("expect_task_sha256") {
        return Err(guard_error("task 遷移の無い期待バイト指定"));
    }
    if args.value("mode").py_ne(&PyValue::from("pre-stage")) {
        return Err(boundary(args.command()));
    }
    let mut paths = args.values("review_input");
    if paths.is_empty() {
        for input in iterate(get(saved, "review_inputs")?)? {
            paths.push(item(&input, "path")?.clone());
        }
    }
    let task = saved_task(saved)?;
    let reviews: Vec<PyPath> = paths
        .iter()
        .map(|path| absolute(&path_of(path)?))
        .collect::<Result<_, _>>()?;
    let actual = current(guard, &context.root, &task, &reviews, &context.patterns)?;
    compare(&actual, saved)
}

/// 旧版 `compare`(999 行)の、遷移の無い `pre-stage`。
fn compare(actual: &PyDict, saved: &PyDict) -> Result<bool, PyException> {
    let (mut a, mut b) = (observation(actual)?, observation(saved)?);
    // stage すると未追跡から外れる。無視された物のうち、commit の対象と対象の MD は比べない。
    // 記録の値が集合に入れられない種類なら、不一致にせず、旧版と同じ誤りで止まる。
    let mut staged = set_of(iterate(get(saved, "commit_paths")?)?)?;
    staged.insert(get(saved, "task_path")?.clone(), PyValue::None)?;
    for side in [&mut a, &mut b] {
        let mut kept = Vec::new();
        for path in iterate(get(side, "ignored")?)? {
            if !in_set(&staged, &path)? {
                kept.push(path);
            }
        }
        side.insert_str("ignored", PyValue::List(kept));
    }
    Ok(PyValue::Dict(a).py_eq(&PyValue::Dict(b))
        && get(actual, "review_inputs")?.py_eq(get(saved, "review_inputs")?))
}

#[cfg(test)]
mod tests {
    use super::super::BOUNDARY;
    use super::super::seal::{read_context, seal};
    use super::super::start::start;
    use super::super::state::binding;
    use super::super::store::write_state;
    use super::super::take::take;
    use super::super::testing::{Scratch, message};
    use super::*;
    use crate::commands::environment_guard::pyops::{sha_hex, text_of};

    const COMMON: [&str; 6] = [
        "--cwd",
        "@/repo",
        "--exclude-ere",
        "none",
        "--state",
        "@/state",
    ];

    fn sum(dir: &Scratch, name: &str) -> String {
        sha_hex(&std::fs::read(dir.0.join(name)).unwrap())
    }

    /// `start` と `take` まで進めたリポジトリ。
    fn taken() -> Scratch {
        let dir = Scratch::with_repository();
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
            "--task-md",
            "@/repo/tasks/進行中_t.md",
        ];
        start(&mut dir.guard(), &dir.args(&line)).unwrap();
        let started = sum(&dir, "start/start.json");
        let line = [
            &["take"][..],
            &COMMON,
            &[
                "--start-state",
                "@/start",
                "--expect-start-sha256",
                &started,
            ],
        ]
        .concat();
        take(&mut dir.guard(), &dir.args(&line)).unwrap();
        dir
    }

    fn sealed() -> Scratch {
        let dir = taken();
        let held = sum(&dir, "state/manifest.json");
        let input = [
            "--expect-state-sha256",
            &held,
            "--review-input",
            "@/repo/.claude/reviews/input.md",
        ];
        let line = [&["seal"][..], &COMMON, &input].concat();
        seal(&mut dir.guard(), &dir.args(&line)).unwrap();
        dir
    }

    fn check(dir: &Scratch, extra: &[&str]) -> Result<bool, PyException> {
        let held = sum(dir, "state/manifest.json");
        let line = [
            &["verify"][..],
            &COMMON,
            &["--expect-state-sha256", &held],
            extra,
        ]
        .concat();
        let (mut guard, args) = (dir.guard(), dir.args(&line));
        let context = read_context(&mut guard, &args)?;
        check_current(&mut guard, &args, &context)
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
    fn the_later_parts_are_neither_a_match_nor_a_mismatch() {
        let dir = sealed();
        for extra in [
            &["--mode", "stage"][..],
            &["--mode", "commit"],
            &["--task-transition", "complete"],
            &["--task-transition", "pending", "--expected-task", "x"],
        ] {
            let error = check(&dir, extra).unwrap_err();
            assert_eq!(error.type_name, BOUNDARY, "{extra:?}");
        }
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
        assert!(compare(&context.saved, &context.saved).unwrap());
        assert!(compare(&with("ignored", "staged.ign"), &saved).unwrap());
        assert!(compare(&with("ignored", "tasks/進行中_t.md"), &saved).unwrap());
        assert!(!compare(&with("ignored", "other.ign"), &saved).unwrap());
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
                let error = compare(&good, &with(key, one(value))).unwrap_err();
                assert_eq!(error.type_name, "TypeError");
                assert_eq!(message::<bool>(Err(error)), expected, "{key}");
            }
            // 誤りの順: commit の対象、対象の MD、今の集合、記録。
            let mut both = with("commit_paths", one(value));
            both.insert_str("task_path", PyValue::from(5));
            both.insert_str("ignored", PyValue::from(5));
            assert_eq!(message(compare(&good, &both)), expected);
            assert_eq!(
                message(compare(&good, &with("task_path", value.clone()))),
                expected
            );
        }
        for key in ["commit_paths", "ignored"] {
            for (value, kind) in [(PyValue::from(5), "int"), (PyValue::None, "NoneType")] {
                assert_eq!(
                    message(compare(&good, &with(key, value))),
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
            assert!(compare(&actual, &data).unwrap(), "{known:?}");
        }
    }
}
