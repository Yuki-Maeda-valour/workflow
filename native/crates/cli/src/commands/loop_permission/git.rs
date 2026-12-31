//! Git の判定(旧版の `check_git_words_as_paths`・`git_pathspec_safe`・`check_git` と、その部品)。
//! `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::effect::SAFE_GIT_GLOBALS;
use super::gh::review_input;
use super::git_child::{
    configures_patch_folder, is_safe_config, is_safe_prefix, is_single_source, origin_is,
};
use super::lex::{Word, is_ascii_digit};
use super::paths::{
    Ctx, GIT_PATHSPEC, Outcome, Stop, WriteOptions, basename, dirname, eq, holds_symlink, inside,
    inspect_failure, is_protected, isdir, join, normpath, one_of, other, refuse, refuse_with, text,
};
use super::place::check_git_place;
use super::words::{check_attached_short_option, is_bare_path, is_bare_symlink, looks_like_path};
use crate::commands::environment_guard::pyops::{Cps, concat, lit, starts_with};
use crate::commands::environment_guard::pystr::truncate;

const READ_COMMANDS: [&str; 25] = [
    "blame",
    "branch",
    "cat-file",
    "check-attr",
    "check-ignore",
    "check-ref-format",
    "describe",
    "diff",
    "diff-tree",
    "for-each-ref",
    "grep",
    "log",
    "ls-files",
    "ls-tree",
    "merge-base",
    "name-rev",
    "reflog",
    "rev-list",
    "rev-parse",
    "show",
    "show-ref",
    "status",
    "verify-commit",
    "verify-tag",
    "version",
];

/// 直接に状態を変える副コマンド(旧版の `GIT_DIRECT_STATE_COMMANDS` と、`clean`・`stash`・`apply`)。
const STATE_COMMANDS: [&str; 13] = [
    "config",
    "update-ref",
    "symbolic-ref",
    "replace",
    "worktree",
    "update-index",
    "read-tree",
    "checkout-index",
    "remote",
    "tag",
    "clean",
    "stash",
    "apply",
];

/// Git の単語をパスとして読む。全体のオプションの `-c` の値は読まない。
pub fn check_git_words_as_paths(ctx: &mut Ctx<'_>, d: usize, words: &[Word]) -> Outcome<()> {
    let mut words = words.iter();
    while let Some(word) = words.next() {
        if eq(&word.text, "-c") {
            words.next();
        } else if !starts_with(&word.text, "-") {
            check_operand(ctx, d, word, is_bare_path)?;
        }
    }
    Ok(())
}

/// 単語がパスの形か、`bare` に当たれば、パスとして検査する。
fn check_operand(
    ctx: &mut Ctx<'_>,
    d: usize,
    word: &Word,
    bare: fn(&Ctx<'_>, &[u32], bool) -> Outcome<bool>,
) -> Outcome<()> {
    let tilde = word.tilde();
    if looks_like_path(&word.text, tilde) || bare(ctx, &word.text, tilde)? {
        // `:(literal)` の後ろは Git の pathspec で、単語の全体はパスでない。後ろの部分は `check_pathspec` が見る。
        let path = if starts_with(&word.text, ":(literal)") {
            ctx.resolve_loose(&word.text, tilde)?
        } else {
            ctx.resolve(&word.text, tilde)?
        };
        ctx.check_path_word(d + 1, &path)?;
    }
    Ok(())
}

fn has_any(text: &[u32], chars: &str) -> bool {
    text.iter()
        .any(|&c| chars.chars().any(|other| u32::from(other) == c))
}

/// 書き込みの pathspec の使われ方。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Role {
    /// 索引か HEAD と照らす。作業ツリーへは置かない(`add`・`rm`・`reset`)。
    Recorded,
    /// 索引か HEAD と照らす。作業ツリーへ置く(`checkout`・`restore`・`mv` の元)。
    Placed,
    /// 新しい名前(`mv` の行き先)。
    Target,
}

/// 書き込みの pathspec を、通常ファイル 1 件に限り、そのパスを返す。
fn check_pathspec(ctx: &mut Ctx<'_>, d: usize, word: &Word, role: Role) -> Outcome<Cps> {
    let mut text = &word.text[..];
    if text.is_empty() || eq(text, ".") || starts_with(text, "-") {
        return Err(refuse("Git の広域 pathspec を受け付けない"));
    }
    if starts_with(text, ":(literal)") {
        text = &text[":(literal)".len()..];
    } else if starts_with(text, ":") || has_any(text, "*?[\\") {
        return Err(refuse("Git の magic/glob pathspec を受け付けない"));
    }
    let tilde = word.tilde();
    let path = ctx.resolve(text, tilde)?;
    let found = ctx.locate(d + 1, &path)?;
    if found.link || !(inside(&found.loc, &ctx.wt) && inside(&found.full, &ctx.wt)) {
        return Err(refuse("Git の pathspec が worktree の外か symlink"));
    }
    // Git は `リンク/..` を字面で縮める。判定はリンクをたどるので、途中にリンクがあると別の場所を見る。
    if normpath(&path) != found.loc {
        return Err(refuse("Git の pathspec の途中に symlink"));
    }
    if isdir(&found.loc)? {
        return Err(refuse("Git のディレクトリ pathspec を受け付けない"));
    }
    let source = role != Role::Target;
    if source && !is_single_source(ctx, &found.loc, role == Role::Placed)? {
        return Err(refuse(
            "Git の pathspec が index/HEAD の通常ファイル 1 件と整合しない",
        ));
    }
    let cwd = ctx.rel(&ctx.cwd);
    if is_protected(&cwd) && !ctx.in_w(&cwd, true) && !looks_like_path(text, tilde) {
        return Err(refuse("保護 cwd の裸の Git pathspec"));
    }
    // Git は途中のリンクを通らない。ただし `mv` の行き先は、古い版で通りうるので、親のフォルダが今あるときだけ。
    // `/` か `/.` で終わる行き先はフォルダを指す。今は無いので、前の Git が置くリンクでありうる。
    let names_folder = one_of(basename(text), &["", ".", ".."]);
    let options = WriteOptions {
        by_git: source || (!names_folder && isdir(dirname(&found.loc))?),
        ..WriteOptions::default()
    };
    ctx.check_write(d + 1, &path, GIT_PATHSPEC, options)?;
    Ok(path)
}

/// `-[npv]*v`。`v` で終わる束は、次の 1 語を値に取る(Git と同じ)。
fn ends_with_value(text: &[u32]) -> bool {
    let bundle = |body: &[u32]| {
        eq(&body[body.len().saturating_sub(1)..], "v")
            && body.iter().all(|&c| lit("npv").contains(&c))
    };
    starts_with(text, "-") && bundle(&text[1..])
}

/// `format-patch` の出力先の直下に、リンクが無いこと。出力の名前は commit の件名で決まり、Git はリンクを通して書く。
fn check_patch_links(ctx: &Ctx<'_>, rest: &[Word]) -> Outcome<()> {
    let here = lit(".");
    let (mut places, mut stdout) = (Vec::new(), false);
    let mut words = rest.iter().map(|word| &word.text[..]);
    while let Some(text) = words.next().filter(|text| !eq(text, "--")) {
        // `-o` の次の 1 語は、`--` でも出力先として読む(Git と同じ)。
        if starts_with(text, "-o") {
            places.push(match &text[2..] {
                [] => words.next().unwrap_or(&here),
                joined => joined,
            });
        } else if ends_with_value(text) && words.next().is_some_and(|next| starts_with(next, "-")) {
            return Err(refuse(
                "Git format-patch の -v の値に option を受け付けない",
            ));
        }
        stdout |= eq(text, "--stdout");
    }
    if places.is_empty() {
        if stdout {
            return Ok(());
        }
        if configures_patch_folder(ctx)? {
            return Err(refuse(
                "Git format-patch の出力先を設定が決めている(-o で渡す)",
            ));
        }
        places.push(&here);
    }
    for place in places {
        match holds_symlink(&ctx.resolve(place, false)?) {
            Ok(false) => {}
            Ok(true) => {
                return Err(refuse_with(
                    "Git format-patch の出力先に symlink がある: ",
                    truncate(place, 200),
                ));
            }
            Err(error) if error.type_name == "FileNotFoundError" => {}
            Err(error) => {
                let what = "Git format-patch の出力先を検査できない: ";
                return Err(inspect_failure(&[], what, error));
            }
        }
    }
    Ok(())
}

/// `format-patch` の出力先。書き込みの判定より先に、パスの単語として読む。
fn check_output_dir(ctx: &mut Ctx<'_>, d: usize, text: &[u32], tilde: bool) -> Outcome<()> {
    let path = ctx.resolve(text, tilde)?;
    ctx.check_path_word(d + 1, &path)?;
    ctx.raise_pending()?;
    let options = WriteOptions {
        mkdir: true,
        ..WriteOptions::default()
    };
    ctx.check_write(d + 1, &path, "Git format-patch の出力先", options)
}

/// `task/` の下の、Git の参照として使える名前か。
fn is_task_branch(name: &[u32]) -> bool {
    let Some(suffix) = name.strip_prefix(&lit("task/")[..]) else {
        return false;
    };
    let pair = |word: &str| suffix.windows(2).any(|two| eq(two, word));
    let last = suffix.last().copied();
    !suffix.is_empty()
        && last != Some(u32::from('.'))
        && last != Some(u32::from('/'))
        && !pair("..")
        && !pair("@{")
        && !suffix.iter().any(|&c| c < 0x20 || c == 0x7f)
        && !has_any(suffix, " ~^:?*[\\")
}

/// `-[0-9]+` の全体の一致。
fn is_count(text: &[u32]) -> bool {
    text.len() > 1 && starts_with(text, "-") && text[1..].iter().all(|&c| is_ascii_digit(c))
}

/// 読み取りの副コマンドごとの、受け付けるオプション(`--` を除く)。
fn read_options(subcommand: &[u32]) -> &'static [&'static str] {
    const OPTIONS: [(&str, &[&str]); 14] = [
        (
            "status",
            &[
                "--short",
                "--branch",
                "--porcelain=v1",
                "--untracked-files=normal",
                "--untracked-files=all",
                "--ignore-submodules=dirty",
                "-uall",
                "-z",
            ],
        ),
        (
            "diff",
            &[
                "--no-renames",
                "--raw",
                "--cached",
                "--name-only",
                "--name-status",
                "--binary",
                "--no-ext-diff",
                "--no-textconv",
                "--no-relative",
                "--no-color",
                "--no-index",
                "-z",
                "--ignore-submodules=dirty",
                "--submodule=short",
                "--text",
                "--stat",
                "--stat-width=200",
                "--stat-name-width=500",
                "--unified=3",
                "--src-prefix=a/",
                "--dst-prefix=b/",
            ],
        ),
        (
            "log",
            &[
                "--oneline",
                "--no-show-signature",
                "--no-decorate",
                "--pickaxe-regex",
            ],
        ),
        ("show", &["--no-show-signature"]),
        (
            "rev-parse",
            &[
                "--show-toplevel",
                "--local-env-vars",
                "--git-dir",
                "--git-common-dir",
                "--absolute-git-dir",
                "--verify",
                "--quiet",
                "-q",
                "--path-format=absolute",
                "--git-path",
                "--abbrev-ref",
            ],
        ),
        ("check-ignore", &["-q", "--no-index"]),
        ("check-attr", &["--cached", "--stdin", "-z"]),
        ("check-ref-format", &["--branch"]),
        (
            "ls-files",
            &[
                "-o",
                "--ignored",
                "--exclude-standard",
                "--error-unmatch",
                "-z",
                "-s",
                "--stage",
                "-u",
                "-v",
            ],
        ),
        ("ls-tree", &["-r", "--name-only", "-z"]),
        ("rev-list", &["--count"]),
        ("merge-base", &["--is-ancestor"]),
        ("branch", &["--show-current"]),
        ("show-ref", &["--verify", "--quiet", "-q"]),
    ];
    OPTIONS
        .iter()
        .find(|(name, _)| eq(subcommand, name))
        .map_or(&[], |(_, options)| options)
}

/// 副コマンドの名前と、断った単語を入れた拒否。
fn option_refused(subcommand: &[u32], option: &[u32]) -> Stop {
    other(text([
        "Git ".into(),
        subcommand.into(),
        " の option を受け付けない: ".into(),
        truncate(option, 100).into(),
    ]))
}

fn check_read_options(subcommand: &[u32], rest: &[Word]) -> Outcome<()> {
    let allowed = read_options(subcommand);
    let value = |text: &[u32], prefix: &str| starts_with(text, prefix) && text.len() > prefix.len();
    for word in rest {
        let text = &word.text[..];
        let end = eq(text, "--") && !eq(subcommand, "check-ref-format");
        if !starts_with(text, "-") || text.len() == 1 || end || one_of(text, allowed) {
            continue;
        }
        let valued = if eq(subcommand, "log") {
            is_count(text)
                || ["--format=", "--grep=", "-G", "-S"]
                    .iter()
                    .any(|prefix| starts_with(text, prefix))
        } else {
            one_of(subcommand, &["for-each-ref", "reflog"]) && value(text, "--format=")
        };
        if !valued {
            return Err(option_refused(subcommand, text));
        }
    }
    Ok(())
}

/// 全体のオプションを順に読み、`-C` の行き先を作業フォルダにする。戻り値は、副コマンドの位置。
fn check_globals(ctx: &mut Ctx<'_>, d: usize, args: &[Word]) -> Outcome<usize> {
    const CONFIG: &str = "Git -c の key=value を受け付けない";
    let mut at = 0;
    while let Some(word) = args.get(at) {
        let text = &word.text[..];
        if one_of(text, &SAFE_GIT_GLOBALS) {
            at += 1;
        } else if eq(text, "-c") {
            if !args
                .get(at + 1)
                .is_some_and(|next| is_safe_config(&next.text))
            {
                return Err(refuse(CONFIG));
            }
            at += 2;
        } else if starts_with(text, "-c") {
            if !is_safe_config(&text[2..]) {
                return Err(refuse(CONFIG));
            }
            at += 1;
        } else if eq(text, "-C") {
            let Some(target) = args.get(at + 1) else {
                return Err(refuse("Git -C の行き先が無い"));
            };
            if target.glob() {
                return Err(refuse("Git -C のグロブを受け付けない"));
            }
            let path = ctx.realpath(d, &ctx.resolve(&target.text, target.tilde())?)?;
            if !inside(&path, &ctx.wt) || !isdir(&path)? {
                return Err(refuse("Git -C が worktree 内のディレクトリでない"));
            }
            ctx.cwd = path;
            at += 2;
        } else if starts_with(text, "-C") {
            return Err(refuse("Git -C の連結形を受け付けない"));
        } else if starts_with(text, "--config-env") {
            return Err(refuse("Git --config-env を受け付けない"));
        } else if starts_with(text, "-") {
            return Err(refuse_with(
                "Git の global option を受け付けない: ",
                truncate(text, 100),
            ));
        } else {
            break;
        }
    }
    Ok(at)
}

/// Git の判定。全体のオプション・副コマンド・書き込みの対象を限る。作業フォルダは、終わりに元へ戻す。
pub fn check_git(ctx: &mut Ctx<'_>, d: usize, args: &[Word]) -> Outcome<()> {
    if args.is_empty() {
        return Err(refuse("Git の subcommand が無い"));
    }
    let original = ctx.cwd.clone();
    let result = check_git_in(ctx, d, args, &original);
    ctx.cwd = original;
    result
}

fn check_git_in(ctx: &mut Ctx<'_>, d: usize, args: &[Word], original: &[u32]) -> Outcome<()> {
    let at = check_globals(ctx, d + 1, args)?;
    let Some((subcommand, rest)) = args[at..].split_first() else {
        return Err(refuse("Git の subcommand が無い"));
    };
    // Git はこの 2 つで `:(literal)` を外さず、名前の一部として読む。
    let literal = |word: &Word| eq(&word.text, "--literal-pathspecs");
    if (eq(&subcommand.text, "mv") || args[..at].iter().any(literal))
        && rest.iter().any(|word| starts_with(&word.text, ":"))
    {
        return Err(refuse(
            "Git が : で始まる語を字面のまま読む形を受け付けない",
        ));
    }
    // Git は `--` の後の `-` で始まる単語を、名前として読む。下の判定は、オプションとして読む。
    let names = rest.iter().skip_while(|word| !eq(&word.text, "--")).skip(1);
    if one_of(&subcommand.text, &["add", "rm", "mv"])
        && names.into_iter().any(|word| starts_with(&word.text, "-"))
    {
        return Err(refuse("Git の -- の後の - で始まる名前を受け付けない"));
    }
    if ctx.cwd != original {
        check_git_words_as_paths(ctx, d + 1, &args[at..])?;
    }
    check_git_place(ctx, d + 1)?;
    let subcommand = &subcommand.text[..];
    let is = |name: &str| eq(subcommand, name);
    let values: Vec<&[u32]> = rest.iter().map(|word| word.text.as_slice()).collect();
    if let Some((forms, reason)) = fixed_forms(subcommand) {
        let same = |form: &&[&str]| {
            form.len() == values.len()
                && form
                    .iter()
                    .zip(&values)
                    .all(|(word, value)| eq(value, word))
        };
        return if forms.iter().any(same) {
            Ok(())
        } else {
            Err(refuse(reason))
        };
    }
    if is("ls-remote") {
        return check_ls_remote(&values);
    }
    if is("switch") {
        let branch = match values[..] {
            [create, name] if eq(create, "-c") => Some(name),
            [track, create, name] if eq(track, "--no-track") && eq(create, "-c") => Some(name),
            _ => None,
        };
        return if branch.is_some_and(is_task_branch) {
            Ok(())
        } else {
            Err(refuse("Git switch は task/ の --no-track -c だけ"))
        };
    }
    if is("reflog") {
        return check_reflog(&values);
    }
    if one_of(subcommand, &STATE_COMMANDS) {
        return Err(refuse_with(
            "Git の直接状態変更を受け付けない: ",
            subcommand,
        ));
    }
    if one_of(subcommand, &READ_COMMANDS) {
        return check_read_options(subcommand, rest);
    }
    if is("add") || is("rm") {
        let allowed: &[&str] = if is("add") {
            &["--"]
        } else {
            &["--", "-f", "--force", "--cached", "--ignore-unmatch"]
        };
        let bad = |word: &&Word| starts_with(&word.text, "-") && !one_of(&word.text, allowed);
        if let Some(word) = rest.iter().find(bad) {
            return Err(option_refused(subcommand, &word.text));
        }
        let operands: Vec<&Word> = operands(rest).collect();
        return check_pathspecs(ctx, d, subcommand, operands);
    }
    if is("checkout") || is("restore") || is("reset") {
        let Some(marker) = values.iter().position(|value| eq(value, "--")) else {
            return Err(git_refused(subcommand, " の暗黙の全体操作を受け付けない"));
        };
        let allowed: &[&str] = if is("restore") {
            &["--worktree", "--staged", "--source=HEAD"]
        } else if is("reset") {
            &["--mixed"]
        } else {
            &[]
        };
        if values[..marker].iter().any(|value| !one_of(value, allowed)) {
            return Err(git_refused(subcommand, " の option を受け付けない"));
        }
        let operands = rest[marker + 1..].iter().collect();
        return check_pathspecs(ctx, d, subcommand, operands);
    }
    if is("mv") {
        let bad =
            |value: &&[u32]| starts_with(value, "-") && !one_of(value, &["--", "-f", "--force"]);
        if values.iter().any(bad) {
            return Err(refuse("Git mv の option を受け付けない"));
        }
        let operands: Vec<&Word> = operands(rest).collect();
        let [from, to] = operands[..] else {
            return Err(refuse("Git mv は通常ファイル 2 件だけ"));
        };
        let from = check_pathspec(ctx, d + 1, from, Role::Placed)?;
        let to = check_pathspec(ctx, d + 1, to, Role::Target)?;
        let unknown = ctx.track.unknown || ctx.track.piped_change;
        if unknown || ctx.may_change(&ctx.locate(d + 1, &to)?.loc, false) {
            // 前の部分が行き先をフォルダにしうるなら、その中に置かれる場所も見る。
            let options = WriteOptions {
                by_git: true,
                ..WriteOptions::default()
            };
            ctx.check_write(d + 1, &join(&to, basename(&from)), GIT_PATHSPEC, options)?;
        }
        return Ok(());
    }
    if is("hash-object") {
        let fixed = matches!(values[..], [t, tree, null]
            if eq(t, "-t") && eq(tree, "tree") && eq(null, "/dev/null"));
        if fixed {
            return Ok(());
        }
        if values.iter().any(|value| starts_with(value, "-")) {
            return Err(refuse("Git hash-object の option を受け付けない"));
        }
        if values.is_empty() {
            return Err(refuse("Git hash-object の入力が無い"));
        }
        return Ok(());
    }
    if is("format-patch") {
        return check_format_patch(ctx, d, rest);
    }
    if is("commit") {
        let [option, input] = rest else {
            return Err(refuse("Git commit は reviews の -F だけ"));
        };
        if !one_of(&option.text, &["-F", "--file"]) {
            return Err(refuse("Git commit は reviews の -F だけ"));
        }
        return review_input(ctx, d + 1, input);
    }
    if is("push") {
        let prefix: Vec<&[u32]> = args[..at].iter().map(|word| word.text.as_slice()).collect();
        return check_push(ctx, &prefix, &values);
    }
    Err(refuse_with(
        "Git の subcommand を受け付けない: ",
        subcommand,
    ))
}

/// 引数の全体が決まった形だけの副コマンドの、受け付ける形と、拒否の理由。
fn fixed_forms(subcommand: &[u32]) -> Option<(&'static [&'static [&'static str]], &'static str)> {
    if eq(subcommand, "symbolic-ref") {
        let forms: &[&[&str]] = &[
            &["--quiet", "HEAD"],
            &["-q", "HEAD"],
            &["--quiet", "refs/remotes/origin/HEAD"],
            &["-q", "refs/remotes/origin/HEAD"],
        ];
        Some((forms, "Git symbolic-ref の更新形を受け付けない"))
    } else if eq(subcommand, "remote") {
        let forms: &[&[&str]] = &[
            &[],
            &["get-url", "--all", "origin"],
            &["get-url", "--push", "--all", "origin"],
        ];
        Some((forms, "Git remote の更新形を受け付けない"))
    } else if eq(subcommand, "branch") {
        Some((&[&["--show-current"]], "Git branch は --show-current だけ"))
    } else {
        None
    }
}

fn check_ls_remote(values: &[&[u32]]) -> Outcome<()> {
    let head = |name: &[u32]| starts_with(name, "refs/heads/") && !has_any(name, " ~^:?[");
    let known = match values {
        [origin] => eq(origin, "origin"),
        [origin, name] => eq(origin, "origin") && head(name),
        _ => false,
    };
    if known {
        Ok(())
    } else {
        Err(refuse("Git ls-remote は origin の heads query だけ"))
    }
}

fn check_reflog(values: &[&[u32]]) -> Outcome<()> {
    let Some((_, rest)) = values.split_first().filter(|(show, _)| eq(show, "show")) else {
        return Err(refuse("Git reflog の更新形を受け付けない"));
    };
    let (formats, refs): (Vec<&[u32]>, Vec<&[u32]>) = rest
        .iter()
        .copied()
        .partition(|value| starts_with(value, "--format="));
    let known = refs.is_empty() || matches!(refs[..], [name] if eq(name, "refs/stash"));
    if formats.len() <= 1 && known {
        Ok(())
    } else {
        Err(refuse("Git reflog show の query だけ"))
    }
}

fn git_refused(subcommand: &[u32], reason: &str) -> Stop {
    other(text(["Git ".into(), subcommand.into(), reason.into()]))
}

fn operands(rest: &[Word]) -> impl Iterator<Item = &Word> {
    rest.iter().filter(|word| !starts_with(&word.text, "-"))
}

fn check_pathspecs(
    ctx: &mut Ctx<'_>,
    d: usize,
    subcommand: &[u32],
    operands: Vec<&Word>,
) -> Outcome<()> {
    if operands.is_empty() {
        return Err(git_refused(subcommand, " の pathspec が無い"));
    }
    let role = if one_of(subcommand, &["checkout", "restore"]) {
        Role::Placed
    } else {
        Role::Recorded
    };
    for word in operands {
        check_pathspec(ctx, d + 1, word, role)?;
    }
    Ok(())
}

/// `format-patch` の判定(`d` は `check_git` の深さ)。
fn check_format_patch(ctx: &mut Ctx<'_>, d: usize, rest: &[Word]) -> Outcome<()> {
    check_patch_links(ctx, rest)?;
    let mut at = 0;
    while let Some(word) = rest.get(at) {
        let text = &word.text[..];
        at += 1;
        if eq(text, "--") {
            for operand in &rest[at..] {
                if starts_with(&operand.text, ":") || has_any(&operand.text, "*?[") {
                    return Err(refuse("Git format-patch の magic/glob を受け付けない"));
                }
                check_operand(ctx, d, operand, is_bare_symlink)?;
            }
            return Ok(());
        }
        let flags = starts_with(text, "-") && text.len() > 1;
        if is_count(text)
            || eq(text, "--stdout")
            || (flags && text[1..].iter().all(|&c| has_any(&[c], "npv")))
        {
            continue;
        }
        if eq(text, "-o") {
            let Some(output) = rest.get(at) else {
                return Err(refuse("Git format-patch -o の行き先が無い"));
            };
            check_output_dir(ctx, d + 1, &output.text, output.tilde())?;
            at += 1;
        } else if starts_with(text, "-o") {
            check_attached_short_option(ctx, d + 1, word)?;
            check_output_dir(ctx, d + 1, &text[2..], false)?;
        } else if starts_with(text, "-") {
            return Err(refuse("Git format-patch の option を受け付けない"));
        }
    }
    Ok(())
}

/// push の判定。親が worktree の外で固定した行き先へ、完全な参照の指定で送る形だけを許す。
fn check_push(ctx: &Ctx<'_>, prefix: &[&[u32]], rest: &[&[u32]]) -> Outcome<()> {
    let (repo, target) = (&ctx.settings.push_repo, &ctx.settings.push_ref);
    let branch = target.strip_prefix(&lit("refs/heads/")[..]);
    let (false, Some(branch)) = (repo.is_empty(), branch.filter(|name| is_task_branch(name)))
    else {
        return Err(refuse("Git push の親が固定した送信先が無い"));
    };
    if !origin_is(ctx, repo)? {
        return Err(refuse(
            "Git push の現在の origin が親の固定リポジトリと一致しない",
        ));
    }
    let refspec: Cps = concat(&[&lit("refs/heads/"), branch, &lit(":"), target]);
    let fixed = matches!(rest, [follow, submodules, origin, spec]
        if eq(follow, "--no-follow-tags")
            && eq(submodules, "--recurse-submodules=no")
            && eq(origin, "origin")
            && **spec == refspec[..]);
    if !is_safe_prefix(prefix) || !fixed {
        return Err(refuse(
            "Git push は親が固定した safe prefix・origin・完全 refspec だけ",
        ));
    }
    Ok(())
}
