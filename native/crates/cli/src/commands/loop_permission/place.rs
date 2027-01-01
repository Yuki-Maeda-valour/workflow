//! Git が動く場所の検査。worktree の直下の手前までに、別のリポジトリの形が無いことを確かめる。
//! `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::effect::{changes_tree_by_git, is_quiet, words_may_write};
use super::fold::fold;
use super::lex::{Command, Redirect, Word};
use super::paths::{
    Ctx, Outcome, basename, dirname, eq, inside, isdir, islink, join, lstat, one_of, refuse,
};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::fsio::{enc, os_err};
use crate::commands::environment_guard::pyops::{Cps, concat, lit, starts_with};
use dev_workflow_platform::environment_guard as os;
use std::ffi::OsStr;
use std::io::ErrorKind;
use std::os::unix::ffi::OsStrExt;

/// Git が、リポジトリの形と見る名前(`fold` した形)。
const PLACE_NAMES: [&str; 6] = ["head", "objects", "refs", "commondir", "gitdir", ".git"];

/// 作業フォルダの中身を変えないと分かっている、プラグインの読み取りのスクリプト。
const QUIET_SCRIPTS: [&str; 4] = [
    "create-task/scripts/task-digest.py",
    "create-task/scripts/candidate-keys.py",
    "ship-task/scripts/git-config-digest.py",
    "ship-task/scripts/origin-repo.py",
];

/// スクリプトに、Git が動く場所を渡すオプション。ここに無い名前の値も、いま在る形と、前の部分が作る形は検査する。
const PLACE_OPTIONS: [&str; 12] = [
    "--cwd",
    "--dir",
    "--root",
    "--top",
    "--project-root",
    "--project",
    "--source-root",
    "--task-root",
    "--worktree-root",
    "--own-worktree",
    "--self-worktree",
    "--git-dir",
];

const CHANGED: &str = "Git の作業フォルダの中身を、同じ行の別の部分が変えうる";
const UNREADABLE: &str = "Git の作業フォルダを検査できない";

fn skills(ctx: &Ctx<'_>) -> Cps {
    join(&ctx.pr, &lit("skills"))
}

/// `python3 [-B] <プラグインの読み取りのスクリプト> …` か。スクリプトは実体の場所で比べる。
pub fn is_quiet_script(ctx: &Ctx<'_>, d: usize, words: &[Word]) -> Outcome<bool> {
    let script = match words {
        [name, option, script, ..] if eq(&name.text, "python3") && eq(&option.text, "-B") => script,
        [name, script, ..] if eq(&name.text, "python3") => script,
        _ => return Ok(false),
    };
    if starts_with(&script.text, "-") {
        return Ok(false);
    }
    let found = ctx.locate(d + 1, &ctx.resolve(&script.text, script.tilde())?)?;
    let skills = skills(ctx);
    let known = |name: &&str| found.full == join(&skills, &lit(name));
    Ok(!found.link && found.loc == found.full && QUIET_SCRIPTS.iter().any(known))
}

/// 同じパイプラインの後ろの部分が、Git が動くフォルダの中身を変えうる度合い。
#[derive(Clone, Copy, Debug, Default, Eq, Ord, PartialEq, PartialOrd)]
pub enum Piped {
    #[default]
    Nothing,
    /// 中身を変えうる。
    Contents,
    /// フォルダも作りうる。
    Folders,
}

/// パイプラインの後ろの部分 1 つの度合い。
pub fn piped_change(ctx: &Ctx<'_>, d: usize, command: &Command) -> Outcome<Piped> {
    let makes_folder = ["mkdir", "cp", "mv"];
    if changes_tree_by_git(ctx, d + 1, command)?
        || makes_folder.iter().any(|name| command.starts_with(name))
    {
        return Ok(Piped::Folders);
    }
    let writes = |(redirect, target): &(Redirect, Option<Word>)| {
        let target = target.as_ref();
        *redirect != Redirect::Read && target.is_some_and(|word| !eq(&word.text, "/dev/null"))
    };
    let writes = command.redirects.iter().any(writes)
        || (words_may_write(ctx, d + 1, &command.words)?
            && !is_quiet_script(ctx, d + 1, &command.words)?);
    Ok(if writes {
        Piped::Contents
    } else {
        Piped::Nothing
    })
}

/// このコマンドの後ろで、Git が動くフォルダの中身が分からなくなるか。
pub fn leaves_unknown(ctx: &Ctx<'_>, d: usize, words: &[Word]) -> Outcome<bool> {
    let quiet = words.first().is_some_and(|name| is_quiet(&name.text));
    Ok(!quiet && !is_quiet_script(ctx, d, words)?)
}

/// `lstat` の結果。無ければ `None`。
fn entry(path: &[u32]) -> Result<Option<std::fs::Metadata>, PyException> {
    match lstat(path) {
        Err(error) if error.type_name == "FileNotFoundError" => Ok(None),
        found => found.map(Some),
    }
}

/// `at` に、Git がリポジトリと読む形があるか。
fn has_shape(at: &[u32]) -> Result<bool, PyException> {
    let has = |name: &str| Ok::<_, PyException>(entry(&join(at, &lit(name)))?.is_some());
    // 途中で決まっても、残りの名前の失敗を見落とさないように、全部を先に見る。
    let head = has("HEAD")?;
    let (objects, refs) = (has("objects")?, has("refs")?);
    let (common, dir) = (has("commondir")?, has("gitdir")?);
    Ok(head && ((objects && refs) || common || dir))
}

/// 1 つの段の検査の結果。
enum Level {
    Clean,
    Foreign,
    /// たどれない(本物のフォルダでない)。
    Broken,
}

/// 1 つの段を見る。`value` は、スクリプトに渡す値の段か(まだ無い段と、ファイルの段を飛ばす)。
fn look(level: &[u32], value: bool) -> Result<Level, PyException> {
    let bytes = enc(level)?;
    let meta = match os::retry(|| std::fs::symlink_metadata(OsStr::from_bytes(&bytes))) {
        Ok(meta) => meta,
        Err(error) if value && is_absent(&error) => return Ok(Level::Clean),
        Err(error) => return Err(os_err(error, Some(level))),
    };
    if !meta.is_dir() {
        // ファイルの下に、Git が動くフォルダは無い。
        let skip = value && !meta.file_type().is_symlink();
        return Ok(if skip { Level::Clean } else { Level::Broken });
    }
    let mut bad = has_shape(level)?;
    let dotgit = join(level, &lit(".git"));
    if let Some(meta) = entry(&dotgit)? {
        bad = bad || !meta.is_dir() || has_shape(&dotgit)?;
    }
    Ok(if bad { Level::Foreign } else { Level::Clean })
}

/// その段が、今は無いと言い切れる失敗か(`ENOENT`・`ENOTDIR`・`ENAMETOOLONG`)。
fn is_absent(error: &std::io::Error) -> bool {
    matches!(
        error.kind(),
        ErrorKind::NotFound | ErrorKind::NotADirectory | ErrorKind::InvalidFilename
    )
}

/// スクリプトに渡す値を、パスとして読んだもの。
struct Value {
    path: Cps,
    /// 場所を渡すと分かっているオプションの値か。
    named: bool,
}

/// 作業フォルダで動く Git の検査。
pub fn check_git_place(ctx: &Ctx<'_>, d: usize) -> Outcome<()> {
    check_place(ctx, d, None)
}

/// Git が動く場所の検査。`value` が無ければ、作業フォルダを見る。
fn check_place(ctx: &Ctx<'_>, d: usize, value: Option<&Value>) -> Outcome<()> {
    let mut here = ctx.realpath(d, value.map_or(&ctx.cwd, |value| &value.path))?;
    if !inside(&here, &ctx.wt) {
        // worktree の外の値は、パスの検査が決める。
        return match value {
            Some(_) => Ok(()),
            None => Err(refuse("Git の作業フォルダが worktree の外")),
        };
    }
    let mut levels = Vec::new();
    while here != ctx.wt {
        let parent = dirname(&here).to_vec();
        levels.push(std::mem::replace(&mut here, parent));
    }
    if levels.is_empty() {
        return Ok(());
    }
    // 何を変えるか分からないコマンドの後ろでは、場所を渡すオプションの値と、いま在るフォルダだけを疑う
    // (ファイルの名前や副コマンドまで疑うと、`<テスト> && <スクリプト> <ファイル>` のふつうの形が通らない)。
    let doubt = match value {
        Some(value) => value.named || isdir(&value.path)?,
        None => true,
    };
    let track = &ctx.track;
    if track.git_tree
        || track.place_piped == Piped::Folders
        || (doubt && (track.place_unknown || track.place_piped == Piped::Contents))
    {
        return Err(refuse(CHANGED));
    }
    for level in &levels {
        if may_reshape(ctx, level) {
            return Err(refuse(CHANGED));
        }
        match look(level, value.is_some()) {
            Ok(Level::Clean) => {}
            Ok(Level::Foreign) => {
                return Err(refuse("Git の作業フォルダに別のリポジトリの形がある"));
            }
            Ok(Level::Broken) => return Err(refuse("Git の作業フォルダをたどれない")),
            Err(error) if error.is_instance("OSError") => return Err(refuse(UNREADABLE)),
            Err(error) => return Err(error.into()),
        }
    }
    Ok(())
}

/// 前の部分が、この段か、その `.git` の形を変えうるか。
fn may_reshape(ctx: &Ctx<'_>, level: &[u32]) -> bool {
    let level = fold(level);
    let dotgit = concat(&[&level, &lit("/.git")]);
    ctx.track.changed.iter().any(|(at, rebuilt)| {
        let parent = dirname(at);
        (*rebuilt && (inside(&level, at) || inside(&dotgit, at)))
            || ((parent == level || parent == dotgit) && one_of(basename(at), &PLACE_NAMES))
    })
}

/// プラグインのスクリプトを含むコマンドの、作業フォルダと、渡す値の全部の検査。
/// 引数の名前では選ばない。引数が増えても見落とさないように、どの値もパスとして読む。
pub fn check_script_places(ctx: &mut Ctx<'_>, d: usize, words: &[Word]) -> Outcome<()> {
    let mut script = false;
    for word in words {
        let path = ctx.resolve(&word.text, word.tilde())?;
        if inside(&ctx.realpath(d + 1, &path)?, &ctx.pr) {
            script = true;
            break;
        }
    }
    if !script {
        return Ok(());
    }
    check_git_place(ctx, d + 1)?;
    let mut before: &[u32] = &[];
    for word in &words[1..] {
        let text = &word.text[..];
        let long = starts_with(text, "--");
        let option = starts_with(text, "-");
        let mut equals = (0..text.len()).filter(|&at| text[at] == u32::from('='));
        let first = equals.clone().next();
        let named = is_place_option(match first {
            _ if !long => before,
            Some(at) => &text[..at],
            None => text,
        });
        // `-` で始まる名前のフォルダもあるので、語の全体は、オプションに見えてもパスとして読む。
        if option {
            let path = ctx.resolve(text, false)?;
            if islink(&path)? {
                // 字面の検査は、`-` で始まる裸の語を見ない。
                ctx.check_path_word(d + 1, &path)?;
            }
        }
        let whole = std::iter::once((text, is_place_option(before)));
        let after = equals.by_ref().map(|at| (&text[at + 1..], named));
        let attached = (option && !long).then(|| (text.get(2..).unwrap_or(&[]), named));
        for (value, named) in whole.chain(after).chain(attached) {
            if !value.is_empty() {
                let path = ctx.resolve(value, false)?;
                check_place(ctx, d + 1, Some(&Value { path, named }))?;
            }
        }
        before = if long && first.is_none() { text } else { &[] };
    }
    Ok(())
}

/// 場所を渡すオプションか(短く書いた形も)。
fn is_place_option(name: &[u32]) -> bool {
    let short = |known: &&str| lit(known).starts_with(name);
    name.len() > 2 && PLACE_OPTIONS.iter().any(short)
}
