//! `attest`(旧版 1302〜1339 行)。レビューの返答と検査の受領書を確かめて、根拠のファイルを作る。
use super::args::Args;
use super::check::check_current;
use super::evidence::{differs, is_hold, str_of, verdict};
use super::inject::sites;
use super::paths::{absolute, path_of, public_path};
use super::seal::{Context, read_context};
use super::state::get;
use super::store::{load_json, output_json};
use super::{Guard, frame, guard_error, now, time_env};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::{as_text, iterate, lit, text, text_of};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::host_check::localtime::probe_date;
use crate::commands::host_check::runtime::HostEnv;

/// `datetime.date.today().isoformat()`。日時の `T` の前まで。
fn date_text(env: &HostEnv, now: i64) -> Result<PyValue, PyException> {
    let mut shown = probe_date(env, now, now)?;
    let end = shown.iter().position(|&c| c == u32::from('T'));
    shown.truncate(end.unwrap_or(shown.len()));
    Ok(text(shown))
}

/// `re.fullmatch(r"[SDUG][0-9]+[ :][^\r\n]+", value or "")`。
fn is_hold_reason(value: &PyValue) -> bool {
    let shown = as_text(value).unwrap_or_default();
    let Some((first, rest)) = shown.split_first() else {
        return false;
    };
    let digits = rest
        .iter()
        .take_while(|c| (0x30..=0x39).contains(*c))
        .count();
    let one_of = |c: &u32, set: &str| lit(set).contains(c);
    one_of(first, "SDUG")
        && digits > 0
        && matches!(&rest[digits..], [mark, tail @ ..]
            if one_of(mark, " :") && !tail.is_empty() && is_one_line(tail))
}

fn is_one_line(shown: &[u32]) -> bool {
    !shown.iter().any(|c| matches!(c, 0x0a | 0x0d))
}

/// 対象の集合を承認した返答だけを受け取る。
fn replies(
    guard: &mut Guard<'_>,
    args: &Args,
    context: &Context,
) -> Result<Vec<PyValue>, PyException> {
    let (paths, sums) = (
        args.values("review_result"),
        args.values("expect_review_sha256"),
    );
    if paths.len() != sums.len() {
        return Err(guard_error("review 返答と外部保持 hash の数が違う"));
    }
    let label = "review 返答";
    let mut reviews = Vec::with_capacity(paths.len());
    for (path, sum) in paths.iter().zip(sums) {
        let path = path_of(path)?;
        public_path(guard, &context.root, &path, &context.patterns[1..], label)?;
        let result = load_json(guard, &absolute(&path)?, &sum, label)?;
        let sum_of_set = get(&context.saved, "review_binding_sha256")?;
        if differs(&result, "review_binding_sha256", sum_of_set)
            || differs(&result, "verdict", &PyValue::from("APPROVED"))
            || (differs(&result, "issues", &PyValue::List(Vec::new()))
                && differs(&result, "issues", &PyValue::None))
        {
            return Err(guard_error("review 返答が対象集合の APPROVED ではない"));
        }
        let mut review = PyDict::new();
        let reviewer = result.get_str("reviewer").cloned();
        review.insert_str("reviewer", reviewer.unwrap_or(PyValue::None));
        review.insert_str("verdict", text_of("APPROVED"));
        review.insert_str("sha256", sum);
        reviews.push(PyValue::Dict(review));
    }
    Ok(reviews)
}

/// 受領書の `results` の 1 件の形。`exit_code` の真偽値は、整数とみなさない。
fn is_result(value: &PyValue) -> bool {
    value.as_dict().is_some_and(|result| {
        result.get_str("name").is_some_and(PyValue::is_str)
            && matches!(result.get_str("argv"), Some(PyValue::List(_)))
            && (matches!(result.get_str("exit_code"), Some(PyValue::Int(_)))
                || !differs(result, "error", &PyValue::from("timeout")))
    })
}

/// 検査の受領書(1316〜1324 行)。`--checks` が無ければ `None`。
fn receipt(
    guard: &mut Guard<'_>,
    args: &Args,
    context: &Context,
) -> Result<Option<PyDict>, PyException> {
    if !args.given("checks") {
        return Ok(None);
    }
    let (path, label) = (args.path("checks")?, "直接検証結果");
    public_path(guard, &context.root, &path, &context.patterns[1..], label)?;
    let expected = args.value("expect_checks_sha256");
    let checks = load_json(guard, &absolute(&path)?, &expected, label)?;
    if differs(&checks, "kind", &PyValue::from("direct-checks"))
        || differs(
            &checks,
            "review_binding_sha256",
            get(&context.saved, "review_binding_sha256")?,
        )
        || !matches!(checks.get_str("clean_checkout"), Some(PyValue::Bool(true)))
        || !checks.get_str("results").is_some_and(PyValue::truthy)
    {
        return Err(guard_error(
            "直接検証結果の対象集合または clean checkout が不正",
        ));
    }
    let results = checks.get_str("results").and_then(PyValue::as_list);
    if !results.is_some_and(|results| results.iter().all(is_result)) {
        return Err(guard_error("直接検証結果の形式が不正"));
    }
    Ok(Some(checks))
}

/// 必要な顔ぶれの返答と、全部成功した受領書がそろっているか(1325〜1329 行)。
fn require_approval(
    saved: &PyDict,
    reviews: &[PyValue],
    checks: Option<&PyDict>,
) -> Result<(), PyException> {
    let mut names = Vec::with_capacity(reviews.len());
    for review in reviews.iter().filter_map(PyValue::as_dict) {
        names.push(str_of(get(review, "reviewer")?)?);
    }
    names.sort_unstable();
    let names = PyValue::List(names.into_iter().map(text).collect());
    if names.py_ne(get(saved, "reviewers")?) || reviews.is_empty() {
        return Err(guard_error("必要な reviewer の直接返答が揃っていない"));
    }
    let passed = match checks {
        Some(checks) => iterate(get(checks, "results")?)?
            .iter()
            .filter_map(PyValue::as_dict)
            .all(|result| !differs(result, "exit_code", &PyValue::from(0))),
        None => false,
    };
    if !passed {
        return Err(guard_error("直接検証結果が揃っていないか失敗している"));
    }
    Ok(())
}

pub fn attest(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let context = read_context(guard, args)?;
    if !check_current(guard, args, &context)? {
        return Err(guard_error("根拠固定前に集合が変わった"));
    }
    let saved = &context.saved;
    let reviews = replies(guard, args, &context)?;
    let checks = receipt(guard, args, &context)?;
    let hold = is_hold(saved)?;
    let (mut reason, mut next) = (args.value("hold_reason"), args.value("hold_next"));
    if !hold {
        require_approval(saved, &reviews, checks.as_ref())?;
        (reason, next) = (PyValue::None, PyValue::None);
    } else if !reviews.is_empty()
        || !is_hold_reason(&reason)
        || !next.truthy()
        || !as_text(&next).is_some_and(is_one_line)
    {
        return Err(guard_error(
            "保留は承認返答を付けず、人に確かめる場面の番号で始まる理由と、次の操作が必要",
        ));
    }
    let mut result = PyDict::new();
    result.insert_str("kind", text_of("review-evidence"));
    result.insert_str("phase", get(saved, "phase")?.clone());
    let sum = get(saved, "review_binding_sha256")?;
    result.insert_str("review_binding_sha256", sum.clone());
    result.insert_str("verdict", text_of(verdict(saved)?));
    result.insert_str("checks", checks.map_or(PyValue::None, PyValue::Dict));
    result.insert_str("checks_sha256", args.value("expect_checks_sha256"));
    result.insert_str("reviews", PyValue::List(reviews));
    result.insert_str("disclosures", get(saved, "disclosures")?.clone());
    result.insert_str("hold_reason", reason);
    result.insert_str("hold_next", next);
    let today = guard.through(sites::r4v2::ATTEST_TODAY, None, |guard| {
        date_text(&time_env(guard), now())
    })?;
    result.insert_str("record_date", today);
    let out = absolute(&args.path("out")?)?;
    output_json(guard, &out, &result, &context.root, "EVIDENCE")?;
    Ok(0)
}

#[cfg(test)]
mod tests {
    use super::super::check::tests::{attest_with, held, run, sealed, sum, write_results};
    use super::super::testing::{Scratch, message};
    use super::*;

    fn edit(dir: &Scratch, name: &str, old: &str, new: &str) {
        let raw = std::fs::read_to_string(dir.0.join(name)).unwrap();
        assert!(raw.contains(old), "{raw}");
        dir.write(name, raw.replacen(old, new, 1).as_bytes());
    }

    #[test]
    fn the_checks_run_in_the_legacy_order() {
        let dir = sealed();
        write_results(&dir);
        // 全部を壊してから、1 つずつ直す。止まる理由は、旧版の順に変わる。
        dir.write("repo/new.txt", b"x");
        edit(&dir, "reply.json", "\"issues\":[]", "\"issues\":[1]");
        edit(
            &dir,
            "reply.json",
            "\"reviewer\":\"reviewer\"",
            "\"reviewer\":\"x\"",
        );
        edit(&dir, "checks.json", "\"exit_code\":0", "\"exit_code\":true");
        edit(
            &dir,
            "checks.json",
            "\"clean_checkout\":true",
            "\"clean_checkout\":1",
        );
        let more = ["--review-result", "@/reply.json"];
        let refused = |more: &[&str], reason: &str| {
            assert_eq!(message(attest_with(&dir, more)), reason);
            assert!(!dir.0.join("evidence.json").exists());
        };
        refused(&more, "根拠固定前に集合が変わった");
        std::fs::remove_file(dir.0.join("repo/new.txt")).unwrap();
        refused(&more, "review 返答と外部保持 hash の数が違う");
        refused(&[], "review 返答が対象集合の APPROVED ではない");
        edit(&dir, "reply.json", "\"issues\":[1]", "\"issues\":null");
        refused(&[], "直接検証結果の対象集合または clean checkout が不正");
        edit(
            &dir,
            "checks.json",
            "\"clean_checkout\":1",
            "\"clean_checkout\":true",
        );
        refused(&[], "直接検証結果の形式が不正");
        edit(&dir, "checks.json", "\"exit_code\":true", "\"exit_code\":1");
        refused(&[], "必要な reviewer の直接返答が揃っていない");
        edit(
            &dir,
            "reply.json",
            "\"reviewer\":\"x\"",
            "\"reviewer\":\"reviewer\"",
        );
        refused(&[], "直接検証結果が揃っていないか失敗している");
        edit(&dir, "checks.json", "\"exit_code\":1", "\"exit_code\":0");
        assert_eq!(attest_with(&dir, &[]).unwrap(), 0);
        let before = sum(&dir, "evidence.json");
        assert_eq!(
            message(attest_with(&dir, &[])),
            "出力先は未使用のパスが必要"
        );
        assert_eq!(sum(&dir, "evidence.json"), before);
    }

    #[test]
    fn results_of_the_wrong_shape_or_a_timeout_are_not_a_pass() {
        let (shape, failed) = (
            "直接検証結果の形式が不正",
            "直接検証結果が揃っていないか失敗している",
        );
        let dir = sealed();
        for (old, new, reason) in [
            ("\"name\":\"あ\"", "\"name\":1", shape),
            ("[\"true\",1]", "\"true\"", shape),
            ("\"exit_code\":0", "\"exit_code\":0.0", shape),
            (
                "\"exit_code\":0",
                "\"exit_code\":null,\"error\":\"timeout\"",
                failed,
            ),
            ("\"exit_code\":0", "\"error\":\"timeout\"", failed),
            ("\"results\":[", "\"results\":[1,", shape),
            ("\"results\":[", "\"results\":{\"a\":1},\"x\":[", shape),
            (
                "\"results\":[",
                "\"results\":[],\"x\":[",
                "直接検証結果の対象集合または clean checkout が不正",
            ),
        ] {
            write_results(&dir);
            edit(&dir, "checks.json", old, new);
            assert_eq!(message(attest_with(&dir, &[])), reason, "{new}");
        }
        // 時間切れの印があれば、旧版は `exit_code` の型を見ない。偽は 0 と等しい。
        write_results(&dir);
        let odd = "\"exit_code\":false,\"error\":\"timeout\"";
        edit(&dir, "checks.json", "\"exit_code\":0", odd);
        assert_eq!(attest_with(&dir, &[]).unwrap(), 0);
    }

    #[test]
    fn a_hold_needs_a_reason_and_a_next_step_and_no_reviews() {
        let dir = held();
        write_results(&dir);
        let hold = ["--hold-reason", "S1 reason", "--hold-next", "next"];
        let refused =
            "保留は承認返答を付けず、人に確かめる場面の番号で始まる理由と、次の操作が必要";
        assert_eq!(message(attest_with(&dir, &hold)), refused);
        let out = ["--out", "@/evidence.json"];
        for line in [
            &hold[..2],
            &hold[2..],
            &["--hold-reason", "S1 reason", "--hold-next", "a\nb"],
            &["--hold-reason", "X1 reason", "--hold-next", "next"],
        ] {
            let found = run(&dir, attest, "attest", &[line, &out].concat());
            assert_eq!(message(found), refused);
        }
        assert_eq!(
            run(&dir, attest, "attest", &[&hold[..], &out].concat()).unwrap(),
            0
        );
        let raw = std::fs::read_to_string(dir.0.join("evidence.json")).unwrap();
        for part in [
            "\"verdict\": \"UNAPPROVED\"",
            "\"checks\": null",
            "\"checks_sha256\": null",
            "\"hold_reason\": \"S1 reason\"",
            "\"reviews\": []",
        ] {
            assert!(raw.contains(part), "{raw}");
        }
    }

    #[test]
    fn the_reason_of_a_hold_starts_with_a_scene_number() {
        for (raw, good) in [
            ("S1 x", true),
            ("G12:x", true),
            ("D3  ", true),
            ("S1", false),
            ("S1 ", false),
            ("S x", false),
            ("s1 x", false),
            ("S1-x", false),
            ("S1 x\n", false),
            ("S１ x", false),
            ("", false),
        ] {
            assert_eq!(is_hold_reason(&text_of(raw)), good, "{raw:?}");
        }
    }

    // Mac は、libc がプロセスの環境の `TZ` を読む。
    #[cfg(not(target_os = "macos"))]
    mod dates {
        use super::*;
        use crate::commands::environment_guard::pystr::to_string;
        use crate::commands::host_check::localtime::import_time;

        /// 2027-01-15 08:00:00 UTC。
        const NOW: i64 = 1_800_000_000;

        fn date(tz: &[u8], now: i64) -> String {
            let env = HostEnv {
                tz: Some(tz.to_vec()),
                ..HostEnv::default()
            };
            import_time(&env, now).unwrap();
            let shown = date_text(&env, now).unwrap();
            to_string(as_text(&shown).unwrap())
        }

        #[test]
        fn the_date_is_the_local_one() {
            for (tz, day) in [
                ("UTC0", "2027-01-15"),
                ("AAA-15:59", "2027-01-15"),
                ("AAA-16", "2027-01-16"),
                ("AAA8", "2027-01-15"),
                ("AAA8:00:01", "2027-01-14"),
            ] {
                assert_eq!(date(tz.as_bytes(), NOW), day, "{tz}");
            }
        }

        #[test]
        fn a_month_outside_the_table_uses_the_fixed_value() {
            // 04:30 UTC。標準時(-5)なら前の日の 23:30、夏時間(-4)なら 00:30。
            let now = NOW - 12_600;
            assert_eq!(date(b"EST5EDT,M14.5.6,M15.1.0", now), "2027-01-14");
            assert_eq!(date(b"EST5EDT,M3.2.0,M14.5.6", now), "2027-01-15");
        }

        #[test]
        fn an_abbreviation_without_an_end_does_not_change_the_date() {
            let dir = Scratch::new();
            // 版 1 の TZif: 型 1 個(+16 時間)・略称 2 文字(NUL なし)。
            let mut raw = b"TZif".to_vec();
            raw.extend([0; 16]);
            for count in [0_u32, 0, 0, 0, 1, 2] {
                raw.extend(count.to_be_bytes());
            }
            raw.extend(57_600_i32.to_be_bytes());
            raw.extend([0, 0]);
            raw.extend(b"AB");
            let path = dir.write("tz", &raw);
            assert_eq!(date(path.to_str().unwrap().as_bytes(), NOW), "2027-01-16");
        }
    }
}
