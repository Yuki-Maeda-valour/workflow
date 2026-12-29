//! コマンドが変えうる物の、字面だけでの見分け。形の検査は、そのコマンドの番に行う。
use super::lex::{Command, Redirect, Word};
use super::paths::{eq, one_of};
use crate::commands::environment_guard::pyops::starts_with;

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

/// `args` は、`git` の後ろの単語。
fn git_effect(args: &[Word]) -> GitEffect {
    let (mut rest, mut hooks_off) = (args, false);
    let subcommand = loop {
        let Some((word, after)) = rest.split_first() else {
            break &[][..];
        };
        let word = &word.text[..];
        if one_of(word, &["-c", "-C"]) {
            let value = after.first();
            hooks_off |= eq(word, "-c")
                && value.is_some_and(|value| eq(&value.text, "core.hooksPath=/dev/null"));
            rest = after.get(1..).unwrap_or_default();
        } else if one_of(word, &SAFE_GIT_GLOBALS) || starts_with(word, "-c") {
            hooks_off |= eq(word, "-ccore.hooksPath=/dev/null");
            rest = after;
        } else {
            break word;
        }
    };
    if one_of(subcommand, &GIT_QUIET_COMMANDS) {
        GitEffect::Nothing
    } else if one_of(subcommand, &GIT_NO_TREE_COMMANDS)
        || (hooks_off && one_of(subcommand, &GIT_HOOK_COMMANDS))
    {
        GitEffect::State
    } else {
        GitEffect::Tree
    }
}

/// 何かを変えうるコマンドか。変えないと分かっている物だけを外す。
pub fn may_write(command: &Command) -> bool {
    let writes = |(redirect, target): &(Redirect, Option<Word>)| {
        *redirect != Redirect::Read && target.is_some()
    };
    command.redirects.iter().any(writes) || words_may_write(&command.words)
}

/// 向け先を除いて、何かを変えうるコマンドか。
pub fn words_may_write(words: &[Word]) -> bool {
    words.split_first().is_some_and(|(name, args)| {
        if eq(&name.text, "git") {
            git_effect(args) != GitEffect::Nothing
        } else {
            !is_quiet(&name.text)
        }
    })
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
pub fn changes_tree_by_git(command: &Command) -> bool {
    command
        .words
        .split_first()
        .is_some_and(|(name, args)| eq(&name.text, "git") && git_effect(args) == GitEffect::Tree)
}

/// リンクを戻すか置くと分かっている物か。
pub fn may_place_links(command: &Command) -> bool {
    changes_tree_by_git(command) || command.starts_with("cp") || command.starts_with("mv")
}
