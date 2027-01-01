//! `check`(旧版 912〜924 行)。取り込みの commit が、レビュー済みの変更と取り込み先だけからできているかを照らす。
use super::args::Args;
use super::child::precheck;
use super::readers::{commit_exists, verify_integration};
use super::{Guard, Result, Stop, check_eres, check_oids, text_of, texts};

pub fn run(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let [sha, reviewed, base] = check_oids(args, ["sha", "reviewed_sha", "base_sha"])?;
    let patterns = check_eres(args)?;
    guard.set("base_sha", text_of(&base));
    guard.set("reviewed_sha", text_of(&reviewed));
    guard.set("head", text_of(&sha));
    guard.set("exclude_ere", texts(patterns.clone()));
    precheck(guard)?;
    for oid in [&sha, &reviewed, &base] {
        commit_exists(guard, oid)?;
    }
    if let Some(paths) = verify_integration(guard, &reviewed, &base, &sha, &patterns, true)? {
        let stop = Stop::new(1, "取り込みの照合が合わない", "mismatch");
        return Err(stop.paths(paths).into());
    }
    guard.finish(0, "match", &[])
}
