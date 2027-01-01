//! コマンドが変えうる物の、字面だけでの見分け。形の検査は、そのコマンドの番に行う。
use super::git_child::{hook_turned_off, read_git_settings};
use super::lex::{Command, Redirect, Word};
use super::paths::{Ctx, Outcome, eq, inside, isdir, join, one_of};
use crate::commands::environment_guard::pyops::{Cps, concat, starts_with};
use std::collections::HashSet;

/// ファイルを作らず・消さず・動かさないコマンド。
const QUIET_COMMANDS: [&str; 15] = [
    "echo", "printf", "test", "[", "true", "false", "pwd", "ls", "cat", "grep", "head", "tail",
    "wc", "find", "awk",
];

/// 何も変えない Git。
const GIT_QUIET_COMMANDS: [&str; 7] = [
    "status",
    "rev-parse",
    "show",
    "diff",
    "log",
    "ls-files",
    "for-each-ref",
];

/// 作業ツリーを変えない Git。
const GIT_NO_TREE_COMMANDS: [&str; 19] = [
    "blame",
    "branch",
    "cat-file",
    "check-attr",
    "check-ignore",
    "check-ref-format",
    "describe",
    "diff-tree",
    "grep",
    "hash-object",
    "ls-tree",
    "merge-base",
    "name-rev",
    "reflog",
    "remote",
    "rev-list",
    "show-ref",
    "symbolic-ref",
    "version",
];

/// hook が動かない形のときだけ、作業ツリーを変えない Git。
const GIT_HOOK_COMMANDS: [&str; 3] = ["add", "commit", "push"];

/// Git の、値を取らない全体のオプション(旧版の `SAFE_GIT_GLOBALS`)。
pub const SAFE_GIT_GLOBALS: [&str; 4] = [
    "--no-pager",
    "--no-replace-objects",
    "--literal-pathspecs",
    "--no-literal-pathspecs",
];

/// Git の呼び出しが変えうる物。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum GitEffect {
    Nothing,
    /// 作業ツリーは変えない。
    State,
    /// 作業ツリーとリンクを変えうる。読めない形も、これにする。
    Tree,
}

/// `name` が、ファイルを変えないと分かっているコマンドか。
pub fn is_quiet(name: &[u32]) -> bool {
    one_of(name, &QUIET_COMMANDS)
}

/// `place` で動く Git に、打ち消していない設定の hook がありうるか。前の部分が設定を変えうるなら、あるものとして扱う。
fn git_hooks_left(ctx: &Ctx<'_>, d: usize, place: Cps, off: &HashSet<Cps>) -> Outcome<bool> {
    let mut held = ctx.git_settings.borrow_mut();
    if !held.contains_key(&place) {
        let settings = read_git_settings(ctx, d + 1, &place)?;
        held.insert(place.clone(), settings);
    }
    let settings = &held[&place];
    Ok(!settings.hooks.is_subset(off)
        || settings
            .sources
            .iter()
            .any(|source| ctx.may_change(source, false)))
}

/// `args` は、`git` の後ろの単語。設定の hook は、どの副コマンドでも動きうる。
fn git_effect(ctx: &Ctx<'_>, d: usize, args: &[Word]) -> Outcome<GitEffect> {
    let (mut rest, mut hooks_off) = (args, false);
    let (mut place, mut off) = (ctx.cwd.clone(), HashSet::new());
    let subcommand = loop {
        let Some((word, after)) = rest.split_first() else {
            break &[][..];
        };
        let word = &word.text[..];
        if one_of(word, &["-c", "-C"]) {
            let value = after.first();
            hooks_off |= eq(word, "-c")
                && value.is_some_and(|value| eq(&value.text, "core.hooksPath=/dev/null"));
            let empty = Word::default();
            let value = value.unwrap_or(&empty);
            if eq(word, "-c") {
                off.extend(hook_turned_off(&value.text).map(<[u32]>::to_vec));
            } else {
                let target = if value.tilde() {
                    concat(&[&ctx.settings.home, &value.text[1..]])
                } else {
                    value.text.clone()
                };
                place = ctx.realpath(d, &join(&place, &target))?;
            }
            rest = after.get(1..).unwrap_or_default();
        } else if one_of(word, &SAFE_GIT_GLOBALS) || starts_with(word, "-c") {
            hooks_off |= eq(word, "-ccore.hooksPath=/dev/null");
            if starts_with(word, "-c") {
                off.extend(hook_turned_off(&word[2..]).map(<[u32]>::to_vec));
            }
            rest = after;
        } else {
            break word;
        }
    };
    let effect = if one_of(subcommand, &GIT_QUIET_COMMANDS) {
        GitEffect::Nothing
    } else if one_of(subcommand, &GIT_NO_TREE_COMMANDS)
        || (hooks_off && one_of(subcommand, &GIT_HOOK_COMMANDS))
    {
        GitEffect::State
    } else {
        return Ok(GitEffect::Tree);
    };
    if !inside(&place, &ctx.wt) || !isdir(&place)? || git_hooks_left(ctx, d + 1, place, &off)? {
        return Ok(GitEffect::Tree);
    }
    Ok(effect)
}

/// 何かを変えうるコマンドか。変えないと分かっている物だけを外す。
pub fn may_write(ctx: &Ctx<'_>, d: usize, command: &Command) -> Outcome<bool> {
    let writes = |(redirect, target): &(Redirect, Option<Word>)| {
        *redirect != Redirect::Read && target.is_some()
    };
    Ok(command.redirects.iter().any(writes) || words_may_write(ctx, d, &command.words)?)
}

/// 向け先を除いて、何かを変えうるコマンドか。
pub fn words_may_write(ctx: &Ctx<'_>, d: usize, words: &[Word]) -> Outcome<bool> {
    let Some((name, args)) = words.split_first() else {
        return Ok(false);
    };
    if eq(&name.text, "git") {
        return Ok(git_effect(ctx, d + 1, args)? != GitEffect::Nothing);
    }
    Ok(!is_quiet(&name.text))
}

/// ファイルを読み書きしないと分かっている物か。
pub fn touches_no_file(command: &Command) -> bool {
    let names = ["echo", "printf", "true", "false", "pwd"];
    command.redirects.is_empty()
        && command.assigns.is_empty()
        && command
            .words
            .first()
            .is_some_and(|name| one_of(&name.text, &names))
}

/// 作業ツリーとリンクを変えうる Git か。
pub fn changes_tree_by_git(ctx: &Ctx<'_>, d: usize, command: &Command) -> Outcome<bool> {
    match command.words.split_first() {
        Some((name, args)) if eq(&name.text, "git") => {
            Ok(git_effect(ctx, d + 1, args)? == GitEffect::Tree)
        }
        _ => Ok(false),
    }
}

/// リンクを戻すか置くと分かっている物か。
pub fn may_place_links(ctx: &Ctx<'_>, d: usize, command: &Command) -> Outcome<bool> {
    Ok(changes_tree_by_git(ctx, d + 1, command)?
        || command.starts_with("cp")
        || command.starts_with("mv"))
}
