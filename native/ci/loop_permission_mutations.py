#!/usr/bin/env python3
"""R4P-1(#601): Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器が不合格になることを確かめる。
CI では流さない。手元で流し、結果を Issue に記録する。

  <本家 CPython 3.10.11> -B native/ci/loop_permission_mutations.py --fixture <loop_permission_contract の絶対パス>
  <…> --only <名前,…>      # 一部の変異だけ
  <…> --part <番号>/<数>   # 分けて同時に流す(例: 1/4 から 4/4)。コピーとビルド先は、起動ごとに別になる
  <…> --list               # 名前と、壊す所を並べる

- 変異ごとに「字面が決まった数だけある」「ビルドが通る」「狙った組の比較が、狙った種類の違いを出す」の 3 つを見る。
  1 つでも満たさなければ不合格。
- 変異の前に、`--fixture` の実行ファイルが、使う組の全部で不一致 0 になることを確かめる。
- リポジトリのソースは書き換えない。コピーとビルド先は `TMPDIR` の下の自分のフォルダに作り、終わったら消す。
"""
import argparse
import collections
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_loop_permission as comparator  # noqa: E402

ROOT = comparator.ROOT
CHECKER = ROOT / 'native/ci/check_loop_permission.py'
SOURCES = 'native/crates/cli/src/commands/loop_permission/'
PLATFORM = 'native/crates/platform/src/loop_permission.rs'
MINIMUM = 40
# 組み直しを速くする指定。判定の結果は変わらない(入れ子の上限は、スタックでなく数で決まる)。
QUICK_BUILD = {'CARGO_PROFILE_RELEASE_INCREMENTAL': 'true', 'CARGO_PROFILE_RELEASE_LTO': 'off', 'CARGO_PROFILE_RELEASE_CODEGEN_UNITS': '64', 'CARGO_PROFILE_RELEASE_OPT_LEVEL': '1'}
OVER, CRASH, STRICT, OTHER = comparator.CATEGORIES

Mutation = collections.namedtuple('Mutation', 'name group expect about edits')
MUTATIONS = []


def mutate(name, file, about, *edits, group='B', expect=OVER):
    """`edits` は (元の字面, 新しい字面)。3 つ目に、`file` と別のファイルを書ける。元の字面は、ファイルの中でちょうど 1 か所。"""
    found = {}
    for old, new, *other in edits:
        place = other[0] if other else file
        found.setdefault(place if '/' in place else SOURCES + place, []).append((old, new))
    MUTATIONS.append(Mutation(name, group, expect, about, found))


# ---------------------------------------------------------------- 応答と記録
mutate('output-deny-as-allow', 'output.rs', '`deny` を `allow` と書く', ('if self.denied.is_some() {\n            "deny"', 'if self.denied.is_some() {\n            "allow"'))
mutate('output-encode-fs', 'output.rs', '記録と応答の符号化を `encode_fs` に替える', ('encode_strict(&out).map_err(|_| Stop::Crash)', 'encode_fs(&out).map_err(|_| Stop::Crash)'), expect=CRASH)
mutate('output-note', 'output.rs', '拒否の後ろの文のつなぎを変える', ('format!("。{DENY_NOTE}")', 'format!(" {DENY_NOTE}")'), expect=OTHER)
mutate('output-kind', 'output.rs', '記録の拒否の種類を 1 つにする', ('PyValue::from(kind.name())', 'PyValue::from("other")'), expect=OTHER)
mutate('output-subject-length', 'output.rs', '記録の対象を 1 文字長く残す', ('truncate(&verdict.subject, 500)', 'truncate(&verdict.subject, 501)'), expect=OTHER)
mutate('record-limit', 'output.rs', '記録の大きさの上限を 1 バイトずらす', ('> RECORD_LIMIT', '>= RECORD_LIMIT'), group='E', expect=OTHER)
mutate('record-kind', 'output.rs', '通常のファイルでない記録にも書く', ('stat.kind() != os::S_IFREG || ', ''), group='E', expect=OTHER)
mutate('record-follow', PLATFORM, '記録のファイルのリンクをたどる', ('            | OFlags::NOFOLLOW\n', ''), group='E', expect=OTHER)
mutate('record-append', PLATFORM, '記録を追記にしない', ('            | OFlags::APPEND\n', ''), group='E', expect=OTHER)
mutate('record-mode', PLATFORM, '記録のファイルをほかの利用者にも読ませる', ('Mode::RUSR | Mode::WUSR', 'Mode::RUSR | Mode::WUSR | Mode::ROTH'), group='E', expect=OTHER)

# ---------------------------------------------------------------- 入力と道具ごとの判定
mutate('main-catch', 'mod.rs', '判定の異常終了の受け止めを外す', ('match catch_unwind(AssertUnwindSafe(main)) {', 'match Ok::<_, ()>(main()) {'), group='D', expect=OTHER)
mutate('main-protected-catch', 'mod.rs', '`--is-protected` の異常終了を「下でない」にする', ('.unwrap_or(101)', '.unwrap_or(1)'), group='D', expect=OTHER)
mutate('main-depth', 'mod.rs', '入れ子の数え始めを 1 段ずらす', ('MAIN_DEPTH: usize = 8', 'MAIN_DEPTH: usize = 9'), group='D', expect=STRICT)
mutate('main-traceback', 'mod.rs', '時刻帯の誤りの呼出履歴の行番号を変える', ('line 36, in <module>', 'line 37, in <module>'), group='D', expect=OTHER)
mutate('main-protected-exit', 'mod.rs', '`--is-protected` の終了値を逆にする', ('i32::from(!is_protected(rel))', 'i32::from(is_protected(rel))'), group='D', expect=OTHER)
mutate('main-interrupt', 'mod.rs', '中止の信号を見ない', ('if judged.interrupted || os::take_sigint() {', 'if judged.exit == 1 && os::take_sigint() {'), group='D', expect=OTHER)
mutate('decide-caught', 'mod.rs', '判定の途中の失敗を許可にする', ('Ok(Verdict::deny(\n                text(["判定できない: ".into(), message.into()]),\n                subject,\n            ))', 'let _ = message;\n            Ok(Verdict { denied: None, subject })'))
mutate('decide-pending', 'mod.rs', '溜めた拒否を捨てる', ('denied: ctx.pending_denial().map(|found| (found.kind, found.reason)),', 'denied: None,'))
mutate('decide-empty-cwd', 'mod.rs', '空の作業フォルダを受け付ける', ('string("cwd").filter(|cwd| !cwd.is_empty()),', 'string("cwd"),'), expect=OTHER)
mutate('tool-write-link', 'mod.rs', '書き込みの道具で、対象のリンクを見ない', ('if link || !ctx.in_w(&rel, false) || ', 'let _ = link;\n        if !ctx.in_w(&rel, false) || '))
mutate('tool-write-outside', 'mod.rs', '書き込みの道具で、リンク先が外でも先へ進む', ('if !(inside(&loc, &ctx.wt) && inside(&full, &ctx.wt)) {', 'let _ = &full;\n        if !inside(&loc, &ctx.wt) {'), expect=OTHER)
mutate('tool-read-worktree', 'mod.rs', '読み取りの道具に worktree を許す', ('if !inside(&full, &ctx.pr) {', 'if !ctx.readable(&full) {'))
mutate('tool-unknown', 'mod.rs', '知らない道具を許す', ('Err(paths::refuse_with("扱わないツール: ", tool))', 'Ok(())'))
mutate('tool-sandbox-true', 'mod.rs', '囲いを外す指定を許す', ('return Err(paths::refuse("dangerouslyDisableSandbox が true"));', ''))
mutate('tool-sandbox-other', 'mod.rs', '囲いを外す指定の、真偽でない値を許す', ('return Err(paths::refuse("dangerouslyDisableSandbox が boolean でない"));', ''))
mutate('env-required', 'input.rs', '環境変数が足りなくても判定する', ('if required.iter().any(|value| value.is_empty()) {', 'if required.iter().all(|value| value.is_empty()) {'), group='E')
mutate('env-rule', 'input.rs', '許可リストの形の違う規則を飛ばす', ('let PyValue::Dict(rule) = rule else {\n            return Ok(None);', 'let PyValue::Dict(rule) = rule else {\n            continue;'))
mutate('env-guard', 'input.rs', '設定とスクリプトの比較の 4 つの変数がそろわなくても照合へ進む', ('held.iter().all(|value| !value.is_empty())', 'held.iter().any(|value| !value.is_empty())'), expect=STRICT)
mutate('json-crash', 'input.rs', '深すぎる JSON を、読めない JSON と同じにする', ('Err(Stop::Caught(_)) => Ok(None),\n        Err(stop) => Err(stop),', 'Err(_) => Ok(None),'), expect=OTHER)

# ---------------------------------------------------------------- パス
STEPPED = '''
fn stepped(bytes: Vec<u8>) -> (Option<std::fs::File>, Vec<u8>) {
    use std::os::fd::AsRawFd;
    let child = |dir: &std::fs::File, name: &[u8]| {
        let mut path = format!("/proc/self/fd/{}/", dir.as_raw_fd()).into_bytes();
        path.extend_from_slice(name);
        path
    };
    let at = bytes.iter().rposition(|c| *c == b'/').unwrap_or(0);
    if bytes.len() < 4096 {
        return (None, bytes);
    }
    let mut dir = std::fs::File::open("/").unwrap();
    for name in bytes[..at].split(|c| *c == b'/').filter(|name| !name.is_empty()) {
        match std::fs::File::open(OsStr::from_bytes(&child(&dir, name))) {
            Ok(next) => dir = next,
            Err(_) => return (None, bytes),
        }
    }
    let path = child(&dir, &bytes[at + 1..]);
    (Some(dir), path)
}
'''
mutate('path-inside', 'paths.rs', '中かどうかを、名前の区切りを見ずに決める', ('.is_some_and(|rest| rest.first() == Some(&SEP))', '.is_some()'))
mutate('path-worktrees', 'paths.rs', '`.claude/worktrees` の下も保護パスにする', ('if eq(part, ".claude") && next("worktrees") {\n                continue;\n            }\n', ''), expect=STRICT)
mutate('path-config-git', 'paths.rs', '`.config/git` を保護パスから外す', ('if eq(part, ".config") && next("git") {', 'if eq(part, ".config") && next("git-") {'))
mutate('path-protected-file', 'paths.rs', '保護するファイルを、先頭の名前で見る', ('parts.last().is_some_and(|part| is_protected_file(part))', 'parts.first().is_some_and(|part| is_protected_file(part))'))
mutate('path-in-w', 'paths.rs', '`mkdir` のほかでも `.claude/reviews` 自体を許す', ('(mkdir && eq(rel, REVIEWS))', '((mkdir || !mkdir) && eq(rel, REVIEWS))'))
mutate('write-link', 'paths.rs', '書き込み先のリンクを見ない', ('if is_protected(&rel) && (link || !self.in_w(&rel, options.mkdir)) {', 'let _ = link;\n            if is_protected(&rel) && !self.in_w(&rel, options.mkdir) {'))
mutate('write-outside', 'paths.rs', '書き込み先のリンク先が外でも許す', ('if !(inside(&loc, &self.wt) && inside(&full, &self.wt)) {', 'if !inside(&loc, &self.wt) {'))
mutate('write-devnull', 'paths.rs', '`/dev/null` を、向け先のほかでも許す', ('if options.allow_devnull && is_devnull(&loc, &full) {', 'if is_devnull(&loc, &full) {'))
mutate('remove-link', 'paths.rs', '保護パスの下のリンクの削除を許す', ('let ok = if link {\n            false', 'let ok = if link {\n            under'))
mutate('remove-recursive', 'paths.rs', '決まったファイルの再帰削除を許す', ('ok && (!recursive || under)', 'ok || (recursive && under)'))
mutate('remove-descendants', 'paths.rs', '再帰削除の子孫を見ない', ('if recursive && directory {\n            self.check_recursive_descendants(&loc)?;\n        }', ''))
mutate('remove-descend-by-name', 'paths.rs', '再帰削除の子孫を、開いたフォルダから名前だけで降りる',
       ('/// `os.lstat(path)`。', STEPPED + '\n/// `os.lstat(path)`。'),
       ('let bytes = enc(path)?;\n    os::retry(|| std::fs::symlink_metadata(', 'let (_dir, bytes) = stepped(enc(path)?);\n    os::retry(|| std::fs::symlink_metadata('),
       (') -> Result<impl Iterator<Item = Result<Cps, PyException>>, PyException> {\n    let bytes = enc(directory)?;\n', ') -> Result<impl Iterator<Item = Result<Cps, PyException>>, PyException> {\n    let (_dir, bytes) = stepped(enc(directory)?);\n'))
mutate('remove-unreadable', 'paths.rs', '読めない子孫を飛ばす', ('let children = scan(&directory).map_err(|error| inspect_failure(&[], TAIL, error))?;', 'let Ok(children) = scan(&directory) else {\n                continue;\n            };'))
mutate('remove-shallow', 'paths.rs', '再帰削除の子孫を 1 段だけ見る', ('if folder {\n                    stack.push(path);\n                }', ''))
mutate('remove-trailing-slash', 'paths.rs', '`rm -r リンク/` のリンク先を見ない', ('let follows = recursive && ', 'let follows = !recursive && '))
mutate('remove-worktree', 'paths.rs', 'worktree 自体の再帰削除を、その場で止めない', ('if recursive && loc == self.wt {', 'if !recursive && loc == self.wt {'), expect=OTHER)
mutate('remove-missing', 'paths.rs', '無い対象の削除を拒否する', ('Err(error) if error.type_name == "FileNotFoundError" => None,\n', ''), expect=STRICT)
mutate('word-outside', 'paths.rs', '単語のリンク先が外でも許す', ('if !(self.readable(&loc) && self.readable(&full)) {', 'if !self.readable(&loc) {'))
mutate('word-link', 'paths.rs', '保護パスの下のリンクの単語を許す', ('(link || !self.in_w(&target_rel, true))', '((link && !link) || !self.in_w(&target_rel, true))'))
mutate('word-write-place', 'paths.rs', '書き込み先でもある単語を、読み取りの拒否に数える', ('.filter(|(rel, _)| !self.write_rels.contains(rel))\n', ''), expect=OTHER)
mutate('pending-length', 'paths.rs', '溜めた理由を 1 文字短く切る', ('truncate(&joined, 500)', 'truncate(&joined, 499)'), expect=OTHER)

# ---------------------------------------------------------------- 字句
mutate('lex-dollar', 'lex.rs', '引用符の外の `$` を許す', ("Some('$' | '`') => return Err(refuse(\"単引用符の外の $ かバッククォート\")),\n", ''))
mutate('lex-dollar-quoted', 'lex.rs', '二重引用符の中の `$` を許す', ("Some('$' | '`') => return Err(refuse(\"引用符の中の $ かバッククォート\")),\n", ''))
mutate('lex-dollar-escaped', 'lex.rs', '`\\` の後の `$` を許す', ('Some(&next) if any_of(next, "$`") => return Err(refuse("$ かバッククォート")),\n', ''))
mutate('lex-newline', 'lex.rs', '改行を空白と同じに読む', ("Some(' ' | '\\t') => {", "Some(' ' | '\\t' | '\\n' | '\\r') => {"))
mutate('lex-tilde', 'lex.rs', '引用符の外の `~` を普通の文字にする', ("Some('~') => return Err(refuse(\"引用符の外の ~\")),\n", ''))
mutate('lex-brace', 'lex.rs', '括弧と中括弧を普通の文字にする', ("Some('(' | ')' | '{' | '}') => return Err(refuse(\"括弧か中括弧\")),\n", ''))
mutate('lex-comment', 'lex.rs', 'コメントを普通の単語にする', ("Some('#') if current.is_none() => return Err(refuse(\"コメント\")),\n", ''))
mutate('lex-pipe-stderr', 'lex.rs', '`|&` を `|` と同じに読む', ('return Err(refuse("|&"));', 'tokens.push(Token::Op(Op::Pipe));\n                    i += 2;'))
mutate('lex-upstream', 'lex.rs', '`@{upstream}` を受け付けない', ("Some('@') if starts_with(rest, UPSTREAM) => {", "Some('@') if starts_with(rest, UPSTREAM) && i > s.len() => {"), expect=STRICT)
mutate('lex-glob', 'lex.rs', '`[` をグロブに数えない', ('any_of(c, "*?[")', 'any_of(c, "*?")'))
mutate('lex-empty-command', 'lex.rs', '区切りの前後の空のコマンドを許す', ('.any(|command| command.words.is_empty() && command.assigns.is_empty())', '.any(|command| command.words.is_empty() && command.assigns.len() > 99)'))
mutate('lex-number-wide', 'lex.rs', 'ASCII でない番号を許す', ("if is(rest.get(wide), '>') && !rest", "if is(rest.get(wide), '>') && wide > 99 && !rest"))
mutate('lex-number-read', 'lex.rs', '番号つきの読み込みを許す', ("if ascii > 0 && is(rest.get(ascii), '<') {", "if ascii > 99 && is(rest.get(ascii), '<') {"))
mutate('lex-number-limit', 'lex.rs', '番号の上限を 1 つずらす', ('lit("2147483647")', 'lit("2147483648")'))
mutate('lex-append-assign', 'lex.rs', '`+=` の代入を許す', ('return Err(refuse("+= の代入は受け付けない"));', '{}'), expect=OTHER)
mutate('lex-nul', 'lex.rs', 'NUL を含むコマンドを許す', ('if s.contains(&0) {', 'if s.first() == Some(&0) {'))
mutate('command-name', 'bash.rs', 'コマンドの名前の形を見ない', ('if !is_command_name(name) {', 'if !is_command_name(name) && args.len() > 99 {'))
mutate('items-over', 'transfer.rs', '中身の数の上限を 1 つ増やす', ('const TREE_ITEMS: usize = 20000;', 'const TREE_ITEMS: usize = 20001;'))
mutate('items-last', 'transfer.rs', '中身の数の上限を 1 つ減らす', ('const TREE_ITEMS: usize = 20000;', 'const TREE_ITEMS: usize = 19999;'), group='D', expect=STRICT)
mutate('link-steps', 'paths.rs', 'リンクの段の上限を 1 つ増やす', ('const LINK_LIMIT: usize = 40;', 'const LINK_LIMIT: usize = 41;'), group='D')

# ---------------------------------------------------------------- 許可リスト・cd・別の道具を通す形
mutate('allow-any', 'bash.rs', '許可リストに無いコマンドを許す', ('if matches_allow(words, &ctx.settings.allow)? {', 'if matches_allow(words, &ctx.settings.allow)? || !words.is_empty() {'))
mutate('allow-exact', 'bash.rs', '全部の一致の規則を、先頭の一致で読む', ('Some(PyValue::List(items)) => same(items, words),', 'Some(PyValue::List(items)) => same(items, &words[..words.len().min(items.len())]),'))
mutate('allow-sed', 'bash.rs', '`sed` に許可リストを当てない', ('ctx.raise_pending()?;\n        return require_allow(ctx, words);', 'return ctx.raise_pending();'))
mutate('allow-order', 'bash.rs', '溜めた読み取りの拒否を見ずに次のコマンドへ進む', ('.filter(|denied| denied.kind == Kind::Other)', '.filter(|denied| denied.kind == Kind::Other && denied.reason.is_empty())'))
mutate('cd-option', 'bash.rs', '`cd` の `-P` を確かめない', ('&& eq(&option.text, "-P")\n        &&', '&& !option.text.is_empty()\n        &&'))
mutate('cd-outside', 'bash.rs', '`cd` の行き先が外でも許す', ('Ok(ctx.readable(&full))', 'Ok(ctx.readable(&full) || !full.is_empty())'))
mutate('cd-prefix-outside', 'bash.rs', '前置きの `cd` の行き先が外でも進む', ('Ok((inside(&full, &ctx.wt) && isdir(&full)?)', 'Ok(isdir(&full)?'))
mutate('cd-prefix-missing', 'bash.rs', '前置きの `cd` の行き先が無くても進む', ('Ok((inside(&full, &ctx.wt) && isdir(&full)?)', 'let _ = isdir(&full)?;\n    Ok(inside(&full, &ctx.wt)'))
mutate('cd-fallthrough', 'bash.rs', '`;` の後を、`cd` が失敗したときの作業フォルダで見ない', ('matches!(op, Op::Or | Op::Semicolon)', 'matches!(op, Op::Or)'))
mutate('cd-fallthrough-cwd', 'bash.rs', '`cd` が失敗したときの作業フォルダを、移った先と取り違える', ('Ctx::new(ctx.settings, ctx.cx, &input_cwd, d + 2)', 'Ctx::new(ctx.settings, ctx.cx, if input_cwd.is_empty() { &input_cwd } else { &ctx.cwd }, d + 2)'))
mutate('cd-reason-length', 'bash.rs', '2 つの理由を 1 文字短く切る', ('truncate(&denied.reason, 240)', 'truncate(&denied.reason, 239)'), expect=OTHER)
mutate('cd-kind', 'bash.rs', '2 つの拒否の種類の優先を逆にする', ('if denials.iter().any(|denied| denied.kind == Kind::Other) {', 'if denials.iter().all(|denied| denied.kind == Kind::Other) {'), expect=OTHER)
mutate('move-reserved', 'bash.rs', '予約語の前置きを許す', ('if !first.had_quote && one_of(&first.text, &RESERVED_PREFIXES) {', 'if first.had_quote && one_of(&first.text, &RESERVED_PREFIXES) {'))
mutate('move-popd', 'bash.rs', '`popd` を許す', ('one_of(target, &["pushd", "popd"])', 'one_of(target, &["pushd"])'))
mutate('move-wrapped', 'bash.rs', '`builtin cd` を許す', ('|| (wrapped && eq(target, "cd"))', '|| (wrapped && eq(target, "chdir"))'))
mutate('bash-cwd', 'bash.rs', '作業フォルダが外でも判定を進める', ('if !inside(&physical, &ctx.wt) {', 'if physical.is_empty() {'))
mutate('wrapper-env', 'bash.rs', '`env` を通す形を許す', ('if eq(name, "env") {', 'if eq(name, "env-") {'))
mutate('wrapper-command', 'bash.rs', '`command git` を許す', ('if !query && words[1..]', 'if query && words[1..]'))
mutate('wrapper-shell', 'bash.rs', '`bash -c` の中の Git を見ない', ('.find(|pair| eq(&pair[0].text, "-c"))', '.find(|pair| eq(&pair[0].text, "-c-"))'))
mutate('wrapper-shell-unreadable', 'bash.rs', '`bash -c` の読めない本文を、文字の並びだけで決める', ('Err(Stop::Denied(_)) => Ok(true),', 'Err(Stop::Denied(_)) => Ok(mentions_tool(script)),'))
mutate('gh-pipe', 'bash.rs', '`gh` へのパイプを止めない', ('if ops.contains(&Op::Pipe) && commands', 'if ops.len() > 99 && commands'), expect=OVER)

# ---------------------------------------------------------------- コマンドの単語
mutate('command-glob', 'bash.rs', 'グロブの単語を許す', ('.find(|word| word.glob())', '.find(|word| word.glob() && word.text.is_empty())'))
mutate('redirect-glob', 'bash.rs', '向け先のグロブを許す', ('if target.glob() {', 'if target.glob() && target.text.is_empty() {'))
mutate('redirect-read', 'bash.rs', '読み込み元のリンク先が外でも許す', ('(ctx.readable(&found.loc) && ctx.readable(&found.full))', 'ctx.readable(&found.loc)'))
mutate('command-first-word', 'bash.rs', 'コマンドの名前をパスとして見ない', ('check_words_as_paths(ctx, d + 1, words, true)?;', 'check_words_as_paths(ctx, d + 1, args, false)?;'))
mutate('command-find', 'bash.rs', '`find` の書き込みと実行を見ない', ('check_find(args)?;', 'let _ = check_find(args);'))
mutate('command-awk', 'bash.rs', '`awk` の中身を見ない', ('check_awk(args)?;', 'let _ = check_awk(args);'))
mutate('export-assignment', 'bash.rs', '`export` の代入を見ない', ('for word in args {\n            check_assignment(ctx, d + 1, word)?;', 'for word in args {\n            let _ = check_assignment(ctx, d + 1, word);'))
mutate('assign-name', 'words.rs', '決まった名前のほかの代入を許す', ('if !one_of(name, &ASSIGN_NAMES) {', 'if name.is_empty() && !one_of(name, &ASSIGN_NAMES) {'))
mutate('assign-cdpath', 'words.rs', '`CDPATH` の値を許す', ('if eq(name, "CDPATH") && !value.text.is_empty() {', 'if eq(name, "CDPATH") && value.text.len() > 9999 {'))
mutate('assign-path', 'words.rs', '代入の値のパスを確かめない', ('let path = ctx.resolve(&value.text, tilde)?;\n        ctx.check_path_word(d + 1, &path)?;', 'let _ = (d, ctx.resolve(&value.text, tilde)?);'))
mutate('path-protected-name', 'words.rs', '保護するファイルの名前だけの単語を、パスと見ない', (' || is_protected_name(text)', ' || (is_protected_name(text) && text.is_empty())'))
mutate('path-bare-link', 'words.rs', '名前だけのリンクをパスと見ない', ('islink(&ctx.resolve(text, tilde)?)', 'Ok(islink(&ctx.resolve(text, tilde)?)? && text.is_empty())'))
mutate('path-bare-cwd', 'words.rs', '保護パスの下の作業フォルダで、名前だけの単語を見ない', ('is_protected(&ctx.rel(&ctx.cwd)) || is_bare_symlink', 'is_bare_symlink'))
mutate('option-attached', 'words.rs', '短いオプションにつなげた値を見ない', ('if !long && text.len() >= 3 {', 'if !long && text.len() >= 9999 {'))
mutate('option-slash', 'words.rs', '`/` を含むオプションを許す', ('if text.contains(&0x2f) {', 'if text.contains(&0x2f) && text.is_empty() {'))
mutate('option-value', 'words.rs', '長いオプションの値を見ない', ('if !value.is_empty()\n                    && (looks', 'if value.is_empty()\n                    && (looks'))
mutate('file-option', 'words.rs', 'ファイル操作の知らないオプションを許す', ('if !opt[1..].iter().all(accepted) {', 'if opt[1..].is_empty() && !opt[1..].iter().all(accepted) {'))
mutate('file-recursive', 'words.rs', '`-R` を再帰に数えない', (" || opt.contains(&u32::from('R'));", ';'))
mutate('file-mkdir', 'words.rs', '`mkdir .claude/reviews` を拒否する', ('mkdir: true,', 'mkdir: false,'), expect=STRICT)
mutate('file-move-source', 'words.rs', '`mv` の元を見ない', ('ctx.check_remove(d + 1, source, "mv の元", false)?;', 'let _ = ctx.locate(d + 1, source)?;'))
mutate('file-copy-source', 'words.rs', '`cp` の元を見ない', ('} else {\n            ctx.check_path_word(d + 1, source)?;', '} else {\n            let _ = ctx.locate(d + 1, source)?;'), expect=OTHER)
# 置く場所は 2 か所で見るので、両方を壊す。
mutate('file-copy-into', 'words.rs', '行き先のフォルダの中の名前を見ない',
       ('let target = join(dest, basename(rstrip_char(source, 0x2f)));', 'let target = join(dest, basename(rstrip_char(&[0x61], 0x2f)));'),
       ('base.map_or_else(|| real.clone(), |base| join(&real, base))', 'base.map_or_else(|| real.clone(), |_| join(&real, &[0x61]))', 'transfer.rs'))

# ---------------------------------------------------------------- sed・find・awk
mutate('sed-script', 'scripts.rs', '`sed` の命令を見ない', ('if !scripts.iter().all(|script| sed_script_safe(&script.text)) {', 'if !scripts.iter().any(|script| sed_script_safe(&script.text) || !script.text.is_empty()) {'))
mutate('sed-flag', 'scripts.rs', '置き換えの `e` を許す', ('&["g", "I", "p"]', '&["g", "I", "p", "e"]'))
mutate('sed-delimiter', 'scripts.rs', '英数字の区切りを許す', ('if is_any_alnum(delim) || is_space(delim)', 'if (is_any_alnum(delim) && is_space(delim)) || is_space(delim)'))
mutate('sed-semicolon', 'scripts.rs', '`;` を含む命令を許す', ('0x0a | 0x0d | 0x3b', '0x0a | 0x0d'))
mutate('sed-option', 'scripts.rs', '`sed` の知らないオプションを許す', ('} else if !one_of(text, &["-n", "-E", "-r", "--sandbox"]) {', '} else if text.is_empty() {'))
mutate('sed-in-place', 'scripts.rs', '`sed -i` の対象を、読み取りとして見る', ('ctx.check_write(d + 1, &target, "sed -i の対象", WriteOptions::default())?;', 'let _ = WriteOptions::default();\n            ctx.check_path_word(d + 1, &target)?;'))
mutate('sed-file', 'scripts.rs', '`sed` の対象のファイルを見ない', ('} else {\n            ctx.check_path_word(d + 1, &target)?;', '} else {\n            let _ = ctx.locate(d + 1, &target)?;'))
mutate('find-fls', 'scripts.rs', '`find -fls` を許す', ('"-fprintf", "-fls",', '"-fprintf", "-fprintf",'))
mutate('awk-option', 'scripts.rs', '`awk` の命令の後ろのオプションを許す', ('if rest.iter().any(|word| starts_with(&word.text, "-")) {', 'if rest.iter().any(|word| starts_with(&word.text, "--------")) {'))


# ---------------------------------------------------------------- 流す

def check_table():
    """字面が今のソースにあることと、変異の数を確かめる。"""
    problems = []
    names = [item.name for item in MUTATIONS]
    if len(set(names)) != len(names) or len(names) < MINIMUM:
        problems.append(f'変異の名前が重なっているか、{MINIMUM} 個に足りない: {len(names)} 個')
    for item in MUTATIONS:
        for file, edits in item.edits.items():
            text = (ROOT / file).read_text(encoding='utf-8')
            for old, new in edits:
                if text.count(old) != 1:
                    problems.append(f'{item.name}: 字面がちょうど 1 か所に無い({text.count(old)} か所。変異を直す): {old[:80]!r}')
                if old == new:
                    problems.append(f'{item.name}: 何も変えていない')
    return problems


# 比較器に足す引数(旧版の置き場)。R4P-2 の一覧は、`CHECKER` も替える。
LEGACY = []


def compare(fixture, group):
    """比較器をその組だけで流し、(件数, 不一致の件数, 出力)。結果の行が無ければ件数は `None`。"""
    done = subprocess.run([sys.executable, '-B', str(CHECKER), '--fixture', str(fixture), '--groups', group, *LEGACY], capture_output=True, stdin=subprocess.DEVNULL, timeout=600)
    text = (done.stdout + done.stderr).decode(errors='replace')
    match = re.search(r'部分実行\(合格に数えない\): 組 \S+・(\d+) 件・不一致 (\d+) 件', text)
    if not match:
        return None, 0, text
    return int(match[1]), int(match[2]), text


def copy_sources(base):
    """`native` と、ソースが読む旧版などを写す。コピーの中だけで git に足す(ビルドの補助が、追跡の一覧を読むため)。"""
    copy = base / 'copy'
    ignore = shutil.ignore_patterns('target', '__pycache__')
    for name in ('native', 'plugins', 'scripts'):
        shutil.copytree(ROOT / name, copy / name, ignore=ignore, symlinks=True)
    env = {**os.environ, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_SYSTEM': '/dev/null'}
    for args in (['init', '-q'], ['add', '-A']):
        subprocess.run(['git', '-C', str(copy), *args], check=True, capture_output=True, env=env)
    return copy


def build(copy, target):
    done = subprocess.run(['cargo', 'build', '--release', '--locked', '-p', 'dev-workflow-cli', '--example', 'loop_permission_contract'],
                          cwd=copy / 'native', env={**os.environ, **QUICK_BUILD, 'CARGO_TARGET_DIR': str(target)}, capture_output=True)
    if done.returncode:
        return None, done.stderr.decode(errors='replace')[-2500:]
    return target / 'release/examples/loop_permission_contract', ''


def run_one(item, copy, target):
    """変異 1 つ。見つかったら `None`、そうでなければ理由。"""
    originals = {copy / file: (copy / file).read_text(encoding='utf-8') for file in item.edits}
    try:
        for file, edits in item.edits.items():
            text = originals[copy / file]
            if any(text.count(old) != 1 for old, _ in edits):
                return f'字面がちょうど 1 か所に無い: {file}'
            for old, new in edits:
                text = text.replace(old, new)
            (copy / file).write_text(text, encoding='utf-8')
        mutant, trouble = build(copy, target)
        if mutant is None:
            return f'変異のビルドが通らない: {trouble}'
        count, mismatches, output = compare(mutant, item.group)
    finally:
        for path, original in originals.items():
            path.write_text(original, encoding='utf-8')
    if count is None:
        return f'比較器が結果を出さずに止まった: {output[-800:]}'
    hit = f'R4P: {item.expect}: ' in output
    print(f'R4P 変異 {item.name}: 組 {item.group} の {count} 件のうち不一致 {mismatches} 件・「{item.expect}」{"あり" if hit else "なし"}({item.about})', flush=True)
    if mismatches == 0:
        return '比較器が見つけない(生き残った)'
    kinds = [name for name in comparator.CATEGORIES if f'R4P: {name}: ' in output]
    return None if hit else f'狙った種類「{item.expect}」の違いが無い(出たのは {kinds})'


def selected(only, part):
    names = {item.name for item in MUTATIONS}
    wanted = only.split(',') if only else None
    if wanted and set(wanted) - names:
        raise SystemExit(f'知らない変異: {sorted(set(wanted) - names)}')
    items = [item for item in MUTATIONS if not wanted or item.name in wanted]
    if part:
        match = re.fullmatch(r'([1-9][0-9]*)/([1-9][0-9]*)', part)
        if not match or int(match[1]) > int(match[2]):
            raise SystemExit('--part は <番号>/<数> で書く(例: 1/4)')
        items = items[int(match[1]) - 1::int(match[2])]
    if not items:
        raise SystemExit('流す変異が無い')
    return items


def main(argv=None):
    parser = argparse.ArgumentParser(description='R4P の変異')
    parser.add_argument('--fixture')
    parser.add_argument('--legacy', help='旧版の置き場(比較器と同じ)')
    parser.add_argument('--only')
    parser.add_argument('--part')
    parser.add_argument('--list', action='store_true')
    args = parser.parse_args(argv)
    problems = check_table()
    if args.list:
        for item in MUTATIONS:
            print(f'{item.name}\t組 {item.group}\t{item.expect}\t{item.about}')
    if problems or args.list:
        for problem in problems:
            print(f'R4P 変異: 不合格: {problem}')
        return 1 if problems else 0
    comparator.python_requirements()
    LEGACY[:] = ['--legacy', args.legacy] if args.legacy else []
    if not args.fixture:
        parser.error('--fixture が要る')
    fixture = comparator.fixture_path(args.fixture)
    items = selected(args.only, args.part)
    for group in sorted({item.group for item in items}):
        count, mismatches, output = compare(fixture, group)
        print(f'R4P 変異: 変異の前の組 {group}: {count} 件・不一致 {mismatches} 件', flush=True)
        if not count or mismatches:
            print(f'R4P 変異: 不合格: 変異の前の比較が組 {group} で通らない: {output[-1500:]}')
            return 1
    base = Path(tempfile.mkdtemp(prefix='r4p-mutation-'))
    try:
        copy = copy_sources(base)
        for item in items:
            trouble = run_one(item, copy, base / 'target')
            if trouble:
                problems.append(f'{item.name}: {trouble}')
                print(f'R4P 変異: 不合格: {problems[-1]}', flush=True)
    finally:
        shutil.rmtree(base)
    if problems:
        print(f'R4P 変異: 不合格: {len(items)} 個のうち {len(problems)} 個')
        return 1
    print(f'R4P 変異: 合格: {len(items)} 個の全部を比較器が見つけた')
    return 0


if __name__ == '__main__':
    sys.exit(main())
