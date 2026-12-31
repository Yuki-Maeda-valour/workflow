//! `gh` の判定と、PR・commit の本文の入力の確かめ(旧版の `check_gh`・`review_input`)。
//! `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::chars::is_digit;
use super::lex::{Command, Redirect, Word};
use super::paths::{Ctx, Outcome, REVIEWS, eq, inspect_failure, one_of, refuse, stat};
use crate::commands::environment_guard::pyops::starts_with;

/// PR・commit の本文の入力を、`.claude/reviews/` の下の通常ファイル 1 件に限る。
pub fn review_input(ctx: &Ctx<'_>, d: usize, word: &Word) -> Outcome<()> {
    if word.glob() {
        return Err(refuse("reviews の入力にグロブ"));
    }
    let found = ctx.locate(d + 1, &ctx.resolve(&word.text, word.tilde())?)?;
    let rel = ctx.rel(&found.loc);
    if found.link || found.loc != found.full || !starts_with(&rel, &format!("{REVIEWS}/")) {
        return Err(refuse("reviews の入力が通常ファイルでない"));
    }
    let meta = stat(&found.loc)
        .map_err(|error| inspect_failure(&[], "reviews の入力を検査できない: ", error))?;
    if !meta.is_file() {
        return Err(refuse("reviews の入力が通常ファイルでない"));
    }
    Ok(())
}

fn matches(args: &[&[u32]], fixed: &[&str]) -> bool {
    args.len() == fixed.len() && args.iter().zip(fixed).all(|(arg, word)| eq(arg, word))
}

/// `gh` の判定。必要な読み取りと PR の作成だけを、引数と標準入力の形ごとに許す。
pub fn check_gh(ctx: &Ctx<'_>, d: usize, command: &Command) -> Outcome<()> {
    let args: Vec<&[u32]> = command.words[1..]
        .iter()
        .map(|word| word.text.as_slice())
        .collect();
    let args = &args[..];
    let plain = command.redirects.is_empty();
    let head = &args[..args.len().min(2)];
    if matches(head, &["repo", "view"]) {
        let form = |field: &str, query: &str| matches(&args[3..], &["--json", field, "-q", query]);
        let known = args.len() == 7 && (form("name", ".name") || form("isPrivate", ".isPrivate"));
        return if plain && known {
            Ok(())
        } else {
            Err(refuse("gh repo view の argv を受け付けない"))
        };
    }
    if plain && matches(args, &["auth", "status"]) {
        return Ok(());
    }
    if let [first, second, number, rest @ ..] = args
        && plain
        && matches(&[first, second], &["pr", "view"])
        && matches(rest, &["--json", "state"])
        && !number.is_empty()
        && number.iter().all(|&c| is_digit(c))
    {
        return Ok(());
    }
    if !matches(head, &["pr", "create"]) {
        return Err(refuse("gh の subcommand を受け付けない"));
    }
    let mut bodies = (0..args.len()).filter(|&at| eq(args[at], "--body-file"));
    let (body, more) = (bodies.next(), bodies.next());
    let body = body.and_then(|at| args.get(at + 1));
    if more.is_some() || !body.is_some_and(|value| eq(value, "-")) {
        return Err(refuse("gh pr create は --body-file - だけ"));
    }
    let flags = ["-R", "--base", "--head", "--title", "--body-file"];
    let paired = |pair: &[&[u32]]| pair.len() == 2 && one_of(pair[0], &flags);
    if !args[2..].chunks(2).all(paired) {
        return Err(refuse("gh pr create の flag を受け付けない"));
    }
    // 番号の付いた読み込み(`0<`)は、字句の読み取りが先に拒否する。
    let [(Redirect::Read, Some(input))] = &command.redirects[..] else {
        return Err(refuse("gh pr create の stdin は reviews の 1 ファイルだけ"));
    };
    review_input(ctx, d + 1, input)
}
