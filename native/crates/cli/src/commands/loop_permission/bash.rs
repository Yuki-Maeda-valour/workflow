//! Bash の判定。
//!
//! - `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::chars::{is_any_digit, is_word};
use super::effect::{changes_tree_by_git, is_quiet, may_place_links, may_write, touches_no_file};
use super::environment::environment_command;
use super::gh::check_gh;
use super::git::{check_git, check_git_words_as_paths};
use super::lex::{Command, Op, Redirect, Word, parse, tokenize};
use super::paths::{
    Ctx, Denied, Kind, Outcome, Stop, WriteOptions, basename, eq, inside, isdir, one_of, refuse,
    refuse_with,
};
use super::place::{self, Piped, check_git_place, check_script_places};
use super::scripts::{check_awk, check_find, check_sed};
use super::words::{check_assignment, check_file_op, check_words_as_paths, file_op};
use crate::commands::environment_guard::pyops::{Cps, lit, starts_with};
use crate::commands::environment_guard::pystr::{is_space, truncate};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};

/// 旧版の `RESERVED_PREFIXES`。
const RESERVED_PREFIXES: [&str; 18] = [
    "!", "time", "if", "then", "elif", "else", "fi", "for", "while", "until", "do", "done",
    "select", "case", "esac", "in", "function", "coproc",
];

// ---------------------------------------------------------------- 許可リスト

/// 旧版の `matches_allow`。先に当たった規則で決まり、後ろは見ない。
fn matches_allow(words: &[Word], allow: &[PyDict]) -> Outcome<bool> {
    for rule in allow {
        let kind = rule.get_str("kind").and_then(PyValue::as_str);
        let kind = |name: &str| kind.is_some_and(|kind| eq(kind.as_codepoints(), name));
        let list = rule.get_str("words").filter(|list| list.truthy());
        let same = |items: &[PyValue], words: &[Word]| {
            items.len() == words.len()
                && items.iter().zip(words).all(|(item, word)| {
                    item.as_str()
                        .is_some_and(|item| item.as_codepoints() == word.text)
                })
        };
        if kind("all") {
            return Ok(true);
        }
        let matched = if kind("prefix") {
            match list {
                None => true,
                Some(PyValue::List(items)) => same(items, &words[..words.len().min(items.len())]),
                // 長さのある値は、語の列とは等しくならない。長さの無い値は、旧版では `len` の `TypeError`。
                Some(PyValue::Str(_) | PyValue::Dict(_) | PyValue::Bytes(_)) => false,
                Some(_) => return Err(Stop::Crash),
            }
        } else if kind("exact") {
            match list {
                None => words.is_empty(),
                Some(PyValue::List(items)) => same(items, words),
                Some(_) => false,
            }
        } else {
            false
        };
        if matched {
            return Ok(true);
        }
    }
    Ok(false)
}

/// 旧版の `require_allow`。
fn require_allow(ctx: &Ctx<'_>, words: &[Word]) -> Outcome<()> {
    if matches_allow(words, &ctx.settings.allow)? {
        return Ok(());
    }
    let texts: Vec<&[u32]> = words.iter().map(|word| word.text.as_slice()).collect();
    Err(refuse_with(
        "許可リストに無いコマンド: ",
        truncate(&texts.join(&0x20), 200),
    ))
}

// ---------------------------------------------------------------- cd

/// 決まった形の `CDPATH= cd -P -- <パス>` なら、パスの単語(`cd` の 2 つの形に共通の部分)。
/// `-` で始まるパスと `~` を含むパスは受け付けない(bash の行き先を、ここで正しく写せないため)。
fn cd_target(command: &Command) -> Option<&Word> {
    let [assign] = &command.assigns[..] else {
        return None;
    };
    let [cd, option, end, target] = &command.words[..] else {
        return None;
    };
    let fixed = eq(&assign.text, "CDPATH=")
        && eq(&cd.text, "cd")
        && eq(&option.text, "-P")
        && eq(&end.text, "--");
    let rejected =
        target.glob() || starts_with(&target.text, "-") || target.text.contains(&u32::from('~'));
    (command.redirects.is_empty() && fixed && !rejected).then_some(target)
}

/// 全体が `CDPATH= cd -P -- <パス> && pwd -P` だけか(旧版の `is_cd_form`)。
fn is_cd_form(ctx: &Ctx<'_>, d: usize, commands: &[Command], ops: &[Op]) -> Outcome<bool> {
    let ([first, second], [Op::And]) = (commands, ops) else {
        return Ok(false);
    };
    let pwd = matches!(&second.words[..], [name, option] if eq(&name.text, "pwd") && eq(&option.text, "-P"));
    if !second.redirects.is_empty() || !second.assigns.is_empty() || !pwd {
        return Ok(false);
    }
    let Some(target) = cd_target(first) else {
        return Ok(false);
    };
    let full = ctx.realpath(d, &ctx.resolve(&target.text, target.tilde())?)?;
    Ok(ctx.readable(&full))
}

/// cd の前置きなら、移った先の物理パス(旧版の `cd_prefix_target`)。
fn cd_prefix_target(
    ctx: &Ctx<'_>,
    d: usize,
    commands: &[Command],
    ops: &[Op],
) -> Outcome<Option<Cps>> {
    let Some((first, rest)) = commands.split_first() else {
        return Ok(None);
    };
    if ops.first() != Some(&Op::And) {
        return Ok(None);
    }
    let Some(target) = cd_target(first) else {
        return Ok(None);
    };
    if rest.iter().any(|command| command.starts_with("cd")) {
        return Ok(None);
    }
    let full = ctx.realpath(d, &ctx.resolve(&target.text, target.tilde())?)?;
    Ok((inside(&full, &ctx.wt) && isdir(&full)?).then_some(full))
}

/// 予約語と、追跡しない移動を先に拒否する(旧版の `check_untracked_moves`)。
fn check_untracked_moves(commands: &[Command]) -> Outcome<()> {
    for command in commands {
        let words = &command.words[..];
        let Some(first) = words.first() else {
            continue;
        };
        if !first.had_quote && one_of(&first.text, &RESERVED_PREFIXES) {
            return Err(refuse_with("追跡しない予約語の前置き: ", &first.text));
        }
        let Some((target, wrapped)) = moved_target(words) else {
            continue;
        };
        if one_of(target, &["pushd", "popd"]) || (wrapped && eq(target, "cd")) {
            return Err(refuse_with("追跡しないディレクトリ移動: ", target));
        }
    }
    Ok(())
}

/// `builtin`・`command` の前置きを外した、実行されるコマンドの名前と、前置きがあったか。
/// 照会(`-v`・`-V`)と、知らないオプションなら `None`。
fn moved_target(words: &[Word]) -> Option<(&[u32], bool)> {
    let at = |index: usize| words.get(index).map(|word| word.text.as_slice());
    let mut index = 0;
    loop {
        let name = at(index)?;
        if eq(name, "builtin") {
            index += 1;
            if at(index).is_some_and(|text| eq(text, "--")) {
                index += 1;
            }
            continue;
        }
        if !eq(name, "command") {
            return Some((name, index > 0));
        }
        index += 1;
        while let Some(option) = at(index) {
            if eq(option, "--") {
                index += 1;
                break;
            }
            if !starts_with(option, "-") || option.len() == 1 {
                break;
            }
            if option[1..].iter().any(|&c| c != u32::from('p')) {
                return None;
            }
            index += 1;
        }
    }
}

// ---------------------------------------------------------------- 専用の判定を避ける書き方

/// `git`・`gh` そのものか、パスで隠した同じ名前か。
fn is_sensitive_tool(word: &[u32]) -> bool {
    one_of(basename(word), &["git", "gh"])
}

/// `(?:^|[^A-Za-z0-9_])(?:git|gh)(?:$|[^A-Za-z0-9_])` に当たる所があるか。
fn mentions_tool(script: &[u32]) -> bool {
    script
        .split(|&c| !is_word(c))
        .any(|part| one_of(part, &["git", "gh"]))
}

/// `bash -c` の中の Git・`gh`(読めない本文も含む)。
fn script_mentions_tool(script: &[u32]) -> Outcome<bool> {
    match tokenize(script).and_then(parse) {
        Ok((commands, _)) => Ok(commands
            .iter()
            .flat_map(|command| &command.words)
            .any(|word| is_sensitive_tool(&word.text))
            || mentions_tool(script)),
        Err(Stop::Denied(_)) => Ok(true),
        Err(stop) => Err(stop),
    }
}

/// 旧版の `check_sensitive_wrappers`。
fn check_sensitive_wrappers(words: &[Word]) -> Outcome<()> {
    let name = &words[0].text[..];
    if is_sensitive_tool(name) && !one_of(name, &["git", "gh"]) {
        return Err(refuse("Git/GH の path ラッパーを受け付けない"));
    }
    if eq(name, "env") {
        return Err(refuse("env ラッパーを受け付けない"));
    }
    if eq(name, "command") {
        // 実行しない照会は、`command -v 名前` と `command -V 名前` の形だけ。
        let query = words.len() == 3 && one_of(&words[1].text, &["-v", "-V"]);
        if !query && words[1..].iter().any(|word| is_sensitive_tool(&word.text)) {
            return Err(refuse("command 経由の Git/GH を受け付けない"));
        }
        return Ok(());
    }
    if one_of(name, &["bash", "sh"]) {
        let script = words[1..]
            .windows(2)
            .find(|pair| eq(&pair[0].text, "-c"))
            .map(|pair| &pair[1]);
        if let Some(script) = script
            && script_mentions_tool(&script.text)?
        {
            return Err(refuse("bash -c 経由の Git/GH を受け付けない"));
        }
    }
    Ok(())
}

// ---------------------------------------------------------------- 判定

/// 旧版の `decide_bash`。
pub fn decide_bash(ctx: &mut Ctx<'_>, d: usize, command: &[u32]) -> Outcome<()> {
    let physical = ctx.realpath(d, &ctx.cwd)?;
    if !inside(&physical, &ctx.wt) {
        return Err(refuse_with(
            "入力の cwd がイテレーションの worktree の外: ",
            truncate(&ctx.cwd, 200),
        ));
    }
    ctx.cwd = physical;
    let (commands, ops) = parse(tokenize(command)?)?;
    check_untracked_moves(&commands)?;
    if ops.contains(&Op::Pipe) && commands.iter().any(|command| command.starts_with("gh")) {
        return Err(refuse("gh に pipe の stdin を渡せない"));
    }
    if !commands.iter().any(|command| command.starts_with("cd")) {
        return check_cmds(ctx, d + 1, &commands, &ops);
    }
    if is_cd_form(ctx, d + 1, &commands, &ops)? {
        return Ok(());
    }
    let Some(prefix) = cd_prefix_target(ctx, d + 1, &commands, &ops)? else {
        return Err(refuse("決まった形でない cd"));
    };
    let (rest, rest_ops) = (&commands[1..], &ops[1..]);
    let input_cwd = std::mem::replace(&mut ctx.cwd, prefix);
    // cd が失敗しても動きうるのは、最初の `||` か `;` より後ろ(旧版の `split_after_fallthrough`)。
    let fallthrough = rest_ops
        .iter()
        .position(|op| matches!(op, Op::Or | Op::Semicolon));
    let Some(k) = fallthrough else {
        return check_cmds(ctx, d + 1, rest, rest_ops);
    };
    // 後ろは、移った先と入力の作業フォルダの両方で、状態を混ぜずに判定する。
    let first = judge_cmds(ctx, d + 1, rest, rest_ops)?;
    let mut again = Ctx::new(ctx.settings, ctx.cx, &input_cwd, d + 2)?;
    let second = judge_cmds(&mut again, d + 1, &rest[k + 1..], &rest_ops[k + 1..])?;
    let denials: Vec<Denied> = [first, second].into_iter().flatten().collect();
    if denials.is_empty() {
        return Ok(());
    }
    let kind = if denials.iter().any(|denied| denied.kind == Kind::Other) {
        Kind::Other
    } else {
        Kind::Protected
    };
    // 1 つ目の理由が長くても 2 つ目が残るように、それぞれを切ってからつなぐ。
    let reasons: Vec<&[u32]> = denials
        .iter()
        .map(|denied| truncate(&denied.reason, 240))
        .collect();
    Err(Stop::Denied(Denied {
        kind,
        reason: reasons.join(&lit("; ")[..]),
    }))
}

/// 旧版の `judge_cmds`。受け止めるのは、その場で投げた拒否だけ。
fn judge_cmds(
    ctx: &mut Ctx<'_>,
    d: usize,
    commands: &[Command],
    ops: &[Op],
) -> Outcome<Option<Denied>> {
    match check_cmds(ctx, d + 1, commands, ops) {
        Ok(()) => Ok(ctx.pending_denial()),
        Err(Stop::Denied(denied)) => Ok(Some(denied)),
        Err(stop) => Err(stop),
    }
}

/// 旧版の `check_cmds`。
fn check_cmds(ctx: &mut Ctx<'_>, d: usize, commands: &[Command], ops: &[Op]) -> Outcome<()> {
    for (index, command) in commands.iter().enumerate() {
        // パイプの後ろの部分は同時に動くので、前の部分と同じに扱う。
        let piped = ops[index..].iter().take_while(|op| **op == Op::Pipe);
        let piped = &commands[index + 1..][..piped.count()];
        ctx.track.piped_change = false;
        ctx.track.piped_links = false;
        let before = ops[..index].iter().rev().take_while(|op| **op == Op::Pipe);
        let before = &commands[index - before.count()..index];
        ctx.track.may_place = before
            .iter()
            .chain(&commands[index + 1..])
            .all(touches_no_file);
        ctx.track.place_piped = Piped::Nothing;
        for later in piped {
            ctx.track.piped_change = ctx.track.piped_change || may_write(ctx, d + 1, later)?;
            let change = place::piped_change(ctx, d + 1, later)?;
            ctx.track.place_piped = ctx.track.place_piped.max(change);
            ctx.track.piped_links = ctx.track.piped_links || may_place_links(ctx, d + 1, later)?;
        }
        // 書き込みの拒否は、後ろの `other` を優先できるように残す。読み取りの拒否は、ここで決める。
        if let Some(denied) = ctx
            .pending_denial()
            .filter(|denied| denied.kind == Kind::Other)
        {
            return Err(Stop::Denied(denied));
        }
        ctx.clear_command_marks();
        check_command(ctx, d, command)?;
    }
    Ok(())
}

/// `check_cmds` の 1 コマンド分(`d` は `check_cmds` の深さ)。
fn check_command(ctx: &mut Ctx<'_>, d: usize, command: &Command) -> Outcome<()> {
    if let Some(word) = command
        .assigns
        .iter()
        .chain(&command.words)
        .find(|word| word.glob())
    {
        return Err(refuse_with(
            "引用符の外のグロブ: ",
            truncate(&word.text, 100),
        ));
    }
    for word in &command.assigns {
        check_assignment(ctx, d + 1, word)?;
    }
    let words = &command.words[..];
    let name = words.first().map_or(&[][..], |word| &word.text[..]);
    for (redirect, target) in &command.redirects {
        if let Some(target) = target {
            check_redirect(ctx, d, name, *redirect, target)?;
        }
    }
    let Some((_, args)) = words.split_first() else {
        return Ok(());
    };
    if !is_command_name(name) {
        return Err(refuse_with(
            "コマンドの名前が決まった形でない: ",
            truncate(name, 100),
        ));
    }
    check_sensitive_wrappers(words)?;
    if eq(name, "export") {
        if args.is_empty() {
            return Err(refuse("export の後に代入が無い"));
        }
        for word in args {
            check_assignment(ctx, d + 1, word)?;
        }
        return Ok(());
    }
    if eq(name, "git") {
        check_git_words_as_paths(ctx, d + 1, args)?;
        if args.is_empty() {
            // `git > <保護パス>` は、副コマンドが無いことより先に、書き込み先の拒否を返す。
            ctx.raise_pending()?;
        }
        check_git(ctx, d + 1, args)?;
        require_allow(ctx, words)?;
        if changes_tree_by_git(ctx, d + 1, command)? {
            ctx.track.unknown = true;
            ctx.track.git_tree = true;
        }
        return Ok(());
    }
    if eq(name, "gh") {
        check_git_place(ctx, d + 1)?;
        check_gh(ctx, d + 1, command)?;
        require_allow(ctx, words)?;
        ctx.track.unknown = true;
        return Ok(());
    }
    if eq(name, "sed") {
        check_sed(ctx, d + 1, args)?;
        ctx.track.unknown = true;
        ctx.track.place_unknown = true;
        ctx.raise_pending()?;
        return require_allow(ctx, words);
    }
    if eq(name, "find") {
        check_find(args)?;
    }
    if eq(name, "awk") {
        check_awk(args)?;
    }
    if environment_command(ctx, command)? {
        return Ok(());
    }
    // PATH で解決する裸の名前だけは、作業フォルダとリンクによる追加の判定の対象にしない。
    if let Some(operation) = file_op(name) {
        check_words_as_paths(ctx, d + 1, args, false)?;
        return check_file_op(ctx, d + 1, operation, args);
    }
    check_words_as_paths(ctx, d + 1, words, true)?;
    require_allow(ctx, words)?;
    check_script_places(ctx, d + 1, words)?;
    ctx.track.unknown |= !is_quiet(name);
    ctx.track.place_unknown = ctx.track.place_unknown || place::leaves_unknown(ctx, d + 1, words)?;
    Ok(())
}

/// 向け先 1 つの判定(`d` は `check_cmds` の深さ)。
fn check_redirect(
    ctx: &mut Ctx<'_>,
    d: usize,
    name: &[u32],
    redirect: Redirect,
    target: &Word,
) -> Outcome<()> {
    if target.glob() {
        return Err(refuse("リダイレクトの先に引用符の外のグロブ"));
    }
    if redirect == Redirect::Read && eq(name, "gh") {
        return Ok(());
    }
    let path = ctx.resolve(&target.text, target.tilde())?;
    if redirect == Redirect::Read {
        let found = ctx.locate(d + 1, &path)?;
        let ok =
            eq(&found.loc, "/dev/null") || (ctx.readable(&found.loc) && ctx.readable(&found.full));
        if !ok {
            return Err(refuse_with(
                "読み込み元がイテレーションの worktree とプラグインルートの外: ",
                truncate(&target.text, 200),
            ));
        }
        return Ok(());
    }
    let options = WriteOptions {
        allow_devnull: true,
        ..WriteOptions::default()
    };
    ctx.check_write(d + 1, &path, "リダイレクトの先", options)?;
    ctx.note_changed(d, &[path], false)
}

/// 受け付けるコマンドの名前: 1 文字以上で、空白・制御文字・`=` を含まず、数字だけでない。
fn is_command_name(name: &[u32]) -> bool {
    !name.is_empty()
        && !name
            .iter()
            .any(|&c| c <= 0x20 || c == 0x7f || c == 0x3d || is_space(c))
        && !name.iter().all(|&c| is_any_digit(c))
}
