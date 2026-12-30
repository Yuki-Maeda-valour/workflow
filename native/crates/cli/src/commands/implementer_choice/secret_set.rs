//! `secret-set`(旧版の `cmd_secret_set`)。外部に見える機密ファイルの集合を、パスだけで出す。何も書かない。
//!
//! - 求められないときに、空や短い集合を成功として出さない。子の終了値・終わりの NUL・改行の数を、旧版のとおり確かめる。
//! - 旧版は bash 4.0 以上が無い機械で止まるが、Rust は bash を使わないので `grep` まで進む。`-z` を NUL 区切りと
//!   読まない `grep` では当たりが無いことになるので、一覧を渡す前に、答えの決まった入力で 1 回確かめる。
use super::super::environment_guard::pyvalue::PyInt;
use super::args::Namespace;
use super::choice::{failed_with_code, object, text};
use super::files::sha256;
use super::helper::SECRET_PROFILES;
use super::part::{clean_env, git_path, run_git, run_part, run_self, single_line};
use super::store::{PyValue, path_value};
use super::{Context, Stop};
use dev_workflow_platform::publish_guard::is_dir;
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::collections::HashSet;

/// 正規表現の子の `argv[0]`(S3D の入口が受ける名前)。
pub const DIFF_SNAPSHOT: &str = "diff-snapshot.sh";
/// `grep` の確かめの入力と、必ず当たる項目(既定の型 `.env`)。
const PROBE: [&[u8]; 3] = [b"x", PROBE_HIT, b"y"];
const PROBE_HIT: &[u8] = b".env";

pub fn secret_set(context: &Context, args: &Namespace) -> Result<PyValue, Stop> {
    let env = clean_env(&context.environ);
    let cwd = text(args.required("--cwd"))?;
    if !is_dir(cwd) {
        return Err(Stop::failure("--cwd がディレクトリでない"));
    }
    let top = git_path(context, cwd, &env, &["rev-parse", "--show-toplevel"])?;
    let globs = secret_globs(context, cwd, &env)?;
    let ere = exclude_ere(context, &globs, &env)?;
    let listed = run_git(
        context,
        &top,
        &env,
        &["ls-files", "-z", "--cached", "--others"],
    )?;
    let paths = unique_items(&listed);
    let mut hits = if paths.is_empty() {
        Vec::new()
    } else {
        let mut env = env.clone();
        env.insert(b"LC_ALL", b"C");
        check_grep(context, &ere, &env)?;
        matching(context, &ere, &env, &paths)?
    };
    hits.sort_unstable();
    Ok(object([
        (
            "count",
            PyValue::Int(PyInt::from_i64(
                i64::try_from(hits.len()).unwrap_or(i64::MAX),
            )),
        ),
        ("paths", list(&hits)),
        ("globs", list(&globs)),
        ("sha256", sha256(&nul_ended(&hits)).as_str().into()),
    ]))
}

fn list(items: &[Vec<u8>]) -> PyValue {
    PyValue::List(items.iter().map(|item| path_value(item)).collect())
}

/// 項目ごとに NUL で終える。
fn nul_ended<T: AsRef<[u8]>>(items: &[T]) -> Vec<u8> {
    let mut out = Vec::new();
    for item in items {
        out.extend_from_slice(item.as_ref());
        out.push(0);
    }
    out
}

/// NUL で分けた空でない項目(重なりは最初の 1 つ)。
fn unique_items(raw: &[u8]) -> Vec<Vec<u8>> {
    let mut seen = HashSet::new();
    raw.split(|&byte| byte == 0)
        .filter(|item| !item.is_empty() && seen.insert(*item))
        .map(<[u8]>::to_vec)
        .collect()
}

/// 機密のパスの型を、`secret-profiles.py` の代わりの子から読む。
fn secret_globs(context: &Context, cwd: &[u8], env: &PythonEnviron) -> Result<Vec<Vec<u8>>, Stop> {
    let args = [b"--cwd".to_vec(), cwd.to_vec()];
    let (code, out) = run_self(context, SECRET_PROFILES, &args, env)?;
    if code != 0 || !out.ends_with(b"\0") {
        return Err(failed_with_code(
            "機密の glob を読めない(secret-profiles.py の終了コード ",
            code,
        ));
    }
    Ok(out[..out.len() - 1]
        .split(|&byte| byte == 0)
        .map(<[u8]>::to_vec)
        .collect())
}

/// 型を、`diff-snapshot.sh --print-exclude-ere` の代わりの子で正規表現にする。
fn exclude_ere(context: &Context, globs: &[Vec<u8>], env: &PythonEnviron) -> Result<Vec<u8>, Stop> {
    let mut args = vec![b"--print-exclude-ere".to_vec()];
    for glob in globs {
        args.extend([b"--exclude-glob".to_vec(), glob.clone()]);
    }
    let (code, mut out) = run_self(context, DIFF_SNAPSHOT, &args, env)?;
    if code != 0 || !single_line(&out) || out.len() < 2 {
        return Err(failed_with_code(
            "機密の glob を正規表現にできない(diff-snapshot.sh の終了コード ",
            code,
        ));
    }
    out.pop();
    Ok(out)
}

/// `grep -Eiz -- <正規表現>`。終了値は 0(当たりあり)か 1(当たりなし)だけを受ける。
fn grep(
    context: &Context,
    ere: &[u8],
    env: &PythonEnviron,
    input: &[u8],
) -> Result<(i32, Vec<u8>), Stop> {
    let argv = [
        b"grep".to_vec(),
        b"-Eiz".to_vec(),
        b"--".to_vec(),
        ere.to_vec(),
    ];
    let (code, out) = run_part(context, &argv, None, "grep", env, Some(input))?;
    if !matches!(code, 0 | 1) || (code == 0 && !out.ends_with(b"\0")) {
        return Err(failed_with_code(
            "機密のパスを当てられない(grep の終了コード ",
            code,
        ));
    }
    Ok((code, out))
}

/// 答えの決まった入力で、`grep` が NUL 区切りを読むことを確かめる。
fn check_grep(context: &Context, ere: &[u8], env: &PythonEnviron) -> Result<(), Stop> {
    let (code, out) = grep(context, ere, env, &nul_ended(&PROBE))?;
    if code == 0 && probe_answer(&out) {
        return Ok(());
    }
    Err(Stop::failure(
        "機密のパスを当てられない(grep が -z の NUL 区切りを読まない)",
    ))
}

/// 確かめの答えが正しいか。NUL で終わり、項目がどれも入力の物で、入力の順に並び、`.env` がちょうど 1 個ある。
pub fn probe_answer(out: &[u8]) -> bool {
    let Some(body) = out.strip_suffix(b"\0") else {
        return false;
    };
    let mut rest = PROBE.iter();
    let in_order = body
        .split(|&byte| byte == 0)
        .all(|item| rest.any(|known| *known == item));
    let hits = body
        .split(|&byte| byte == 0)
        .filter(|item| *item == PROBE_HIT)
        .count();
    in_order && hits == 1
}

/// 一覧のうち、正規表現に当たるパス。
fn matching(
    context: &Context,
    ere: &[u8],
    env: &PythonEnviron,
    paths: &[Vec<u8>],
) -> Result<Vec<Vec<u8>>, Stop> {
    let (code, out) = grep(context, ere, env, &nul_ended(paths))?;
    Ok(if code == 0 {
        unique_items(&out)
    } else {
        Vec::new()
    })
}
