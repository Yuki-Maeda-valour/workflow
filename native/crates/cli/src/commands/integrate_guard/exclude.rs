//! `exclude`(旧版 843〜866 行)。取り込み先の profile が増やした機密の指定を、前の除外の列の後ろに足す。
use super::args::Args;
use super::child::precheck;
use super::files::{read_json_file, str_list};
use super::readers::{commit_exists, rev_parse, tree_entries};
use super::secrets::{Columns, excluded_paths, extend_columns, secret_globs};
use super::{Guard, PyValue, Result, Stop, check_oids, fail, holds, text_of, texts};

const LABEL: &str = "--previous のファイル";

pub fn run(guard: &mut Guard<'_>, args: &Args) -> Result<i64> {
    let [reviewed, base] = check_oids(args, ["reviewed_sha", "base_sha"])?;
    guard.set("base_sha", text_of(&base));
    guard.set("reviewed_sha", text_of(&reviewed));
    precheck(guard)?;
    let expected = args.pattern_text("expect_previous_sha256")?;
    let previous = read_json_file(guard, || args.path_text("previous"), &expected, LABEL)?;
    if !holds(&previous, "reviewed_sha", &reviewed) || !holds(&previous, "base_sha", &base) {
        return Err(fail("--previous が今の取り込みと合わない"));
    }
    let globs = str_list(&previous, "exclude_globs", LABEL)?;
    let eres = str_list(&previous, "exclude_ere", LABEL)?;
    commit_exists(guard, &base)?;
    let wanted = secret_globs(guard, Some(&base))?;
    let columns = extend_columns(guard, &globs, &eres, wanted)?;
    let Columns {
        globs,
        eres: extended,
        added,
    } = columns;
    guard.set("exclude_globs", texts(globs));
    guard.set("exclude_ere", texts(extended.clone()));
    guard.set("added_globs", texts(added.clone()));
    if !added.is_empty() {
        let head = tree_entries(guard, "HEAD")?;
        let ours = tree_entries(guard, &reviewed)?;
        let theirs = tree_entries(guard, &base)?;
        let paths = [&head, &ours, &theirs].map(|tree| tree.keys().cloned());
        let hit = excluded_paths(guard, paths.into_iter().flatten(), &extended[eres.len()..])?;
        let unknown = |path: &super::Cps| {
            head.get(path) != ours.get(path) && head.get(path) != theirs.get(path)
        };
        let bad: Vec<_> = hit.into_iter().filter(unknown).collect();
        if !bad.is_empty() {
            let message = "後から機密に当たったパスに、レビューも照合もできない中身が入っている";
            return Err(Stop::new(4, message, "secret-overlap").paths(bad).into());
        }
    }
    let head = rev_parse(guard, "HEAD")?;
    let head = head.map_or(PyValue::None, |head| text_of(&head));
    guard.finish(0, "excluded", &[("head", head)])
}
