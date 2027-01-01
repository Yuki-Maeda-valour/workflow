#!/usr/bin/env python3
"""R4P-2(#602): Rust のソースへ変異(わざと入れる不具合)を 1 つずつ当てたコピーをビルドし、比較器が不合格になることを確かめる。
CI では流さない。手元で流し、結果を Issue に記録する。

  <本家 CPython 3.10.11> -B native/ci/loop_permission_git_mutations.py --fixture <loop_permission_contract の絶対パス>
  <…> --legacy <旧版>      # 旧版の置き場(比較器と同じ)
  <…> --only <名前,…>・--part <番号>/<数>・--list   # R4P-1 の `loop_permission_mutations.py` と同じ

- 当て方と合否の決まりは、R4P-1 の `loop_permission_mutations.py` の物を使う。ここには、変異の一覧だけを置く。
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import loop_permission_mutations as base  # noqa: E402

CHECKER = Path(__file__).resolve().parent / 'check_loop_permission_git.py'
OVER, CRASH, STRICT, OTHER = base.OVER, base.CRASH, base.STRICT, base.OTHER
base.MUTATIONS.clear()


def mutate(name, file, about, *edits, group='G1', expect=OVER):
    base.mutate(name, file, about, *edits, group=group, expect=expect)


# ---------------------------------------------------------------- 全体のオプションと副コマンド
mutate('config-value', 'git_child.rs', '`-c` の値を、名前だけで見る', ('one_of(value, &SAFE_GIT_CONFIGS)', 'SAFE_GIT_CONFIGS.iter().any(|known| known.split_once(\'=\').is_some_and(|(name, _)| starts_with(value, name)))'))
mutate('config-joined', 'git.rs', '`-c` に続けて書いた値を見ない', ('if !is_safe_config(&text[2..]) {', 'if text.len() == 2 {'))
mutate('config-env', 'git.rs', '`--config-env` を読み飛ばす', ('return Err(refuse("Git --config-env を受け付けない"));', 'at += 1;'))
mutate('global-unknown', 'git.rs', '知らない全体のオプションを読み飛ばす', ('''            return Err(refuse_with(
                "Git の global option を受け付けない: ",
                truncate(text, 100),
            ));''', '            at += 1;'))
mutate('folder-outside', 'git.rs', '`-C` の行き先が外でも許す', ('if !inside(&path, &ctx.wt) || !isdir(&path)? {', 'if !isdir(&path)? {'), expect=OTHER)
mutate('folder-again', 'git.rs', '移った先で、単語をもう一度見ない', ('if ctx.cwd != original {', 'if ctx.cwd != original && original.is_empty() {'))
mutate('folder-restore', 'git.rs', '判定の後に、作業フォルダを戻さない', ('    ctx.cwd = original;\n    result', '    let _ = original;\n    result'), expect=STRICT)
mutate('folder-reset', 'git.rs', '`-C` の 2 つ目を、始めの作業フォルダから数える', ('            ctx.cwd = path;\n', '            ctx.cwd = if at == 0 { path } else { ctx.wt.clone() };\n'))
mutate('words-config', 'git.rs', '`-c` の値をパスとして見る', ('if eq(&word.text, "-c") {', 'if eq(&word.text, "-c") && word.text.is_empty() {'), expect=OTHER)
mutate('words-operands', 'git.rs', '単語をパスとして見ない', ('check_operand(ctx, d, word, is_bare_path)?;', 'let _ = check_operand(ctx, d, word, is_bare_path);'))
mutate('read-options', 'git.rs', '読み取りの知らないオプションを許す', ('        if !valued {\n', '        if !valued && text.is_empty() {\n'))
mutate('read-output', 'git.rs', '`diff --output=` を許す', ('                "--no-renames",\n                "--raw",', '                "--no-renames",\n                "--output=x",\n                "--raw",'))
mutate('read-log-format', 'git.rs', '`log` の決まった形のほかの値を許す', ('["--format=", "--grep=", "-G", "-S"]', '["--format=", "--grep=", "-G", "-S", "--o"]'))
mutate('read-name', 'git.rs', '読み取りでない副コマンドを、読み取りとして扱う', ('    "blame",\n    "branch",', '    "fetch",\n    "branch",'), expect=OTHER)
mutate('state-name', 'git.rs', '状態を変える副コマンドを落とす', ('    "stash",\n    "apply",', '    "stash",\n    "stash",'), expect=OTHER)
mutate('fixed-symbolic', 'git.rs', '`symbolic-ref` の書き込みの形を許す', ('            &["-q", "HEAD"],\n', '            &["-q", "HEAD"],\n            &["HEAD", "refs/heads/x"],\n'))
mutate('fixed-remote', 'git.rs', '`remote` の形の拒否をやめる', ('Some((forms, "Git remote の更新形を受け付けない"))', 'let _ = forms;\n        None'), expect=OTHER)
mutate('fixed-branch', 'git.rs', '`branch` の形を見ない', ('} else if eq(subcommand, "branch") {', '} else if eq(subcommand, "branch ") {'))
mutate('ls-remote', 'git.rs', '`ls-remote` の相手を見ない', ('[origin] => eq(origin, "origin"),', '[origin] => !origin.is_empty(),'))
mutate('switch-name', 'git.rs', '`switch` の名前を見ない', ('return if branch.is_some_and(is_task_branch) {', 'return if branch.is_some() {'), group='G4')
mutate('switch-chars', 'git.rs', '参照に使えない文字を許す', ('&& !has_any(suffix, " ~^:?*[\\\\")', '&& !has_any(suffix, " ~^:?*[")'), group='G4')
mutate('switch-end', 'git.rs', '`/` で終わる参照を許す', ('        && last != Some(u32::from(\'/\'))\n', ''), group='G4')
mutate('switch-pair', 'git.rs', '`..` を含む参照を許す', ('        && !pair("..")\n', ''), group='G4')
mutate('reflog', 'git.rs', '`reflog` の相手を見ない', ('matches!(refs[..], [name] if eq(name, "refs/stash"))', 'matches!(refs[..], [_])'))
mutate('hash-object', 'git.rs', '`hash-object` のオプションを許す', ('if values.iter().any(|value| starts_with(value, "-")) {\n            return Err(refuse("Git hash-object', 'if values.iter().any(|value| starts_with(value, "--p")) {\n            return Err(refuse("Git hash-object'))
mutate('commit-form', 'git.rs', '`commit` のオプションを見ない', ('if !one_of(&option.text, &["-F", "--file"]) {', 'if option.text.is_empty() {'))
mutate('push-allow', 'git.rs', '知らない副コマンドを許す', ('    Err(refuse_with(\n        "Git の subcommand を受け付けない: ",\n        subcommand,\n    ))', '    let _ = subcommand;\n    Ok(())'))

# ---------------------------------------------------------------- 書き込みの対象
mutate('path-wide', 'git.rs', '`.` を対象として許す', ('text.is_empty() || eq(text, ".") || starts_with(text, "-")', 'text.is_empty() || starts_with(text, "-")'), group='G2', expect=OTHER)
mutate('path-magic', 'git.rs', '`:` で始まる対象を許す', ('starts_with(text, ":") || has_any(text, "*?[\\\\")', 'has_any(text, "*?[\\\\")'), group='G2', expect=OTHER)
mutate('path-link', 'git.rs', 'リンクの対象を許す', ('if found.link || !(inside(&found.loc', 'if !(inside(&found.loc'), group='G2')
mutate('path-folder', 'git.rs', 'フォルダの対象を許す', ('if isdir(&found.loc)? {', 'if isdir(&found.loc)? && text.is_empty() {'), group='G2', expect=OTHER)
mutate('path-source', 'git.rs', '索引と HEAD に照らさない', ('if source && !is_single_source(', 'if source && text.is_empty() && !is_single_source('), group='G2')
mutate('path-cwd', 'git.rs', '保護された作業フォルダの裸の名前を許す', ('if is_protected(&cwd) && !ctx.in_w(&cwd, true) && !looks_like_path(text, tilde) {', 'if is_protected(&cwd) && ctx.in_w(&cwd, true) && !looks_like_path(text, tilde) {'), group='G2', expect=OTHER)
mutate('path-write', 'git.rs', '書き込みの判定をしない', ('ctx.check_write(d + 1, &path, GIT_PATHSPEC, options)?;\n', 'let _ = options;\n'), group='G2')
mutate('path-by-git', 'git.rs', '行き先の親のフォルダを見ない', ('by_git: source || (!names_folder && isdir(dirname(&found.loc))?),', 'by_git: source || !names_folder,'), group='G2')
mutate('path-slash', 'git.rs', '`/` で終わる行き先を、ふつうの名前として見る', ('let names_folder = one_of(basename(text), &["", ".", ".."]);', 'let names_folder = one_of(basename(text), &[".."]);'), group='G2')
mutate('path-move', 'git.rs', '`mv` の行き先を見ない', ('let to = check_pathspec(ctx, d + 1, to, Role::Target)?;', 'let to = ctx.resolve(&to.text, to.tilde())?;'), group='G2')
mutate('path-output', 'git.rs', '`format-patch -o` の出力先を見ない', ('check_output_dir(ctx, d + 1, &output.text, output.tilde())?;', 'let _ = check_output_dir(ctx, d + 1, &output.text, output.tilde());'), group='G2')
mutate('path-output-joined', 'git.rs', '`-o` に続けた出力先を見ない', ('check_output_dir(ctx, d + 1, &text[2..], false)?;', 'let _ = check_output_dir(ctx, d + 1, &text[2..], false);'), group='G2')

# ---------------------------------------------------------------- 起動する `git`
mutate('git-lazy', 'git_child.rs', '子の環境に、取りに行かない指定を入れない', ('Some(slot) => slot.1 = value.to_vec(),', 'Some(_) => {}'), group='G3', expect=OTHER)
mutate('git-lazy-new', 'git_child.rs', '指定が無いときに足さない', ('None => env.push((name.to_vec(), value.to_vec())),', 'None => {}'), group='G3', expect=OTHER)
mutate('git-prefix', 'git_child.rs', '子の `git` に、安全用のオプションを付けない', ('let words = SAFE_GIT_PREFIX.iter().chain(query);', 'let words = SAFE_GIT_PREFIX[..1].iter().chain(query);'), group='G3', expect=OTHER)
mutate('git-exit', 'git_child.rs', '失敗した答えを使う', ('if index.0 != 0 {', 'if index.0 != 0 && index.1.is_empty() {'), group='G3')
mutate('git-index', 'git_child.rs', '索引の別の名前を見ない', ('if tab.is_none_or(|at| record[at + 1..] != target[..]) {', 'if tab.is_none() {'), group='G3')
mutate('git-no-tab', 'git_child.rs', '形の違う行を、同じ名前と見る', ('tab.is_none_or(', 'tab.is_some_and('), group='G3')
mutate('git-tree', 'git_child.rs', 'HEAD の答えを見ない', ('if tree.0 == 0 {', 'if tree.0 == 0 && tree.1.is_empty() {'), group='G3')
mutate('git-link', 'git_child.rs', '記録の形を見ない', ('if !links && record.starts_with(b"120000 ") {', 'if !links && record.is_empty() {'), group='G2')
mutate('git-link-reset', 'git.rs', '置かない操作でも、記録の形を見る', ('role == Role::Placed)?', 'role != Role::Target)?'), group='G2', expect=STRICT)
mutate('git-link-move', 'git.rs', '`mv` の元の、記録の形を見ない', ('from, Role::Placed)?', 'from, Role::Recorded)?'), group='G2')
mutate('git-link-last', 'bash.rs', '後ろの部分を見ない', ('.chain(&commands[index + 1..])', '.chain(&commands[commands.len()..])'), group='G2')
mutate('git-link-pipe', 'bash.rs', '前のパイプの相手を見ない', ('&commands[index - before.count()..index]', '&commands[index - before.count() * 0..index]'), group='G2')
mutate('git-link-touch', 'effect.rs', '向け先のある `echo` を、触らない物と見る', ('command.redirects.is_empty()\n        && ', ''), group='G2')
mutate('git-link-assign', 'effect.rs', '代入のある物を、触らない物と見る', ('        && command.assigns.is_empty()\n', ''), group='G2')
mutate('git-link-copy', 'transfer.rs', '写しと移動が置くリンクを見ない', ('if !links.is_empty() && (sources.len() > 1 || !self.track.may_place) {', 'if !links.is_empty() && sources.len() > 1 {'), group='G2')
mutate('git-link-sources', 'transfer.rs', '元が 2 つ以上の形を見ない', ('(sources.len() > 1 || !self.track.may_place)', '!self.track.may_place'), group='G2')
mutate('git-move-into', 'git.rs', '行き先の中に置かれる場所を見ない', ('if unknown || ctx.may_change(&ctx.locate(d + 1, &to)?.loc, false) {', 'if unknown && to.is_empty() {'), group='G2')
mutate('git-move-unknown', 'git.rs', '行き先の中を、前の部分が分からないときに見ない', ('let unknown = ctx.track.unknown || ctx.track.piped_change;', 'let unknown = ctx.track.piped_change;'), group='G2')
mutate('git-move-piped', 'git.rs', '行き先の中を、後ろのパイプがあるときに見ない', ('let unknown = ctx.track.unknown || ctx.track.piped_change;', 'let unknown = ctx.track.unknown;'), group='G2')
mutate('git-move-changed', 'git.rs', '行き先の中を、前の部分が変えるときに見ない', ('if unknown || ctx.may_change(&ctx.locate(d + 1, &to)?.loc, false) {', 'if unknown {'), group='G2')
mutate('path-dots', 'git.rs', '途中のリンクを見ない', ('if normpath(&path) != found.loc {', 'if normpath(&path) != found.loc && text.is_empty() {'), group='G2')
mutate('patch-links', 'git.rs', '出力先のリンクを見ない', ('            Ok(true) => {', '            Ok(true) if place.is_empty() => {'), ('            Ok(false) => {}', '            Ok(_) if !place.is_empty() => {}\n            Ok(false) => {}\n            Ok(true) => {}'), group='G2')
mutate('patch-failure', 'git.rs', '読めない出力先を許す', ('Err(error) if error.type_name == "FileNotFoundError" => {}', 'Err(error) if error.is_instance("OSError") => {}'), group='G2')
mutate('patch-value', 'git.rs', '値を取る束の次の語を、値として読まない', ('} else if ends_with_value(text) &&', '} else if ends_with_value(text) && text.is_empty() &&'), group='G2')
mutate('patch-value-bundle', 'git.rs', '値を取る束を `-v` だけにする', ('} else if ends_with_value(text) &&', '} else if eq(text, "-v") &&'), group='G2')
mutate('colon-move', 'git.rs', '`mv` の `:` で始まる単語を許す', ('if (eq(&subcommand.text, "mv") || args', 'if (subcommand.text.is_empty() || args'), group='G2')
mutate('colon-option', 'git.rs', '`--literal-pathspecs` の後ろの `:` で始まる単語を許す', ('|| args[..at].iter().any(literal))', '|| args[..0].iter().any(literal))'), group='G2')
mutate('name-dash', 'git.rs', '`--` の後ろの `-` で始まる名前を許す', ('if one_of(&subcommand.text, &["add", "rm", "mv"])', 'if one_of(&subcommand.text, &["none"])'), group='G2')
mutate('name-colon', 'git_child.rs', '`:` で始まる場所を、Git に聞く', ('    if starts_with(&rel, ":") {', '    if starts_with(&rel, "::") {'), group='G2')
mutate('name-slash', 'git.rs', '`\\` のある pathspec を許す', ('has_any(text, "*?[\\\\")', 'has_any(text, "*?[")'), group='G2')
mutate('name-link', 'words.rs', '`-` で始まる名前のリンクを見ない', ('            if is_bare_symlink(ctx, text, false)? {', '            if is_bare_symlink(ctx, text, false)? && text.is_empty() {'), group='G2')
mutate('up-check', 'paths.rs', '`..` の前の要素を見ない', ('        if !tilde {\n            check_up(&path)?;', '        if !tilde && path.is_empty() {\n            check_up(&path)?;'), group='G2')
mutate('up-link', 'paths.rs', '`..` の前のリンクを許す', ('plain = up || (isdir(&at)? && !islink(&at)?);', 'plain = up || isdir(&at)?;'), group='G2')
mutate('up-missing', 'paths.rs', '`..` の前の無い物とファイルを許す', ('plain = up || (isdir(&at)? && !islink(&at)?);', 'plain = up || !islink(&at)?;'), group='G2')
mutate('up-file', 'paths.rs', '`..` の前のファイルを許す', ('plain = up || (isdir(&at)? && !islink(&at)?);', 'plain = up || (lexists(&at)? && !islink(&at)?);'), group='G2')
mutate('up-literal', 'git.rs', '`:(literal)` の単語の全体にも、`..` の検査を当てる', ('if starts_with(&word.text, ":(literal)") {\n            ctx.resolve_loose', 'if word.text.is_empty() {\n            ctx.resolve_loose'), group='G2', expect=OTHER)
mutate('patch-config', 'git.rs', '出力先の設定を聞かない', ('if configures_patch_folder(ctx)? {', 'if stdout && configures_patch_folder(ctx)? {'), group='G2')
mutate('patch-config-exit', 'git_child.rs', '設定の問い合わせの失敗を、設定なしと見る', ('Ok(done.is_none_or(|(code, _)| code != 1))', 'Ok(done.is_none_or(|(code, _)| code == 0))'), group='G3')
mutate('patch-config-gone', 'git_child.rs', '設定の問い合わせの時間切れを、設定なしと見る', ('done.is_none_or(|(code', 'done.is_some_and(|(code'), group='G3')
mutate('git-interrupt', 'git_child.rs', '中止の信号の後も、判定を続ける', ('Err(Stop::Interrupt)\n        }\n    }\n}', 'Ok(None)\n        }\n    }\n}'), group='G8', expect=OTHER)
mutate('git-seen', 'git_child.rs', 'どこにも無い名前を許す', ('Ok(lexists(loc)? || (seen &&', 'Ok(lexists(loc)? || (true &&'), group='G3')
mutate('git-time', 'git_child.rs', '時間の上限を延ばす', ('GIT_TIMEOUT: Duration = Duration::from_secs(3)', 'GIT_TIMEOUT: Duration = Duration::from_secs(30)'), group='G3')
mutate('git-order', 'git_child.rs', '索引の答えが悪ければ、HEAD を聞かない', ('    // 2 つとも動かしてから、結果を見る(旧版と同じ順)。\n', '    let first = run_git(&env, &argv(&["ls-files", "--stage", "-z", "--"]), os::Stdio::Pipe)?;\n    if first.is_none_or(|done| done.0 != 0) {\n        return Ok(false);\n    }\n'), group='G3', expect=OTHER)

# ---------------------------------------------------------------- push
mutate('push-origin', 'git.rs', '今の origin を確かめない', ('if !origin_is(ctx, repo)? {', 'if !origin_is(ctx, repo)? && repo.is_empty() {'), group='G4')
mutate('push-prefix', 'git.rs', '前置きを見ない', ('if !is_safe_prefix(prefix) || !fixed {', 'let _ = is_safe_prefix(prefix);\n    if !fixed {'), group='G4')
mutate('push-spec', 'git.rs', '参照の指定を見ない', ('&& **spec == refspec[..]);', '&& (!spec.is_empty() || **spec == refspec[..]));'), group='G4')
mutate('push-remote', 'git.rs', '送り先の名前を見ない', ('            && eq(origin, "origin")\n            && **spec', '            && !origin.is_empty()\n            && **spec'), group='G4')
mutate('push-submodules', 'git.rs', 'サブモジュールの指定を見ない', ('&& eq(submodules, "--recurse-submodules=no")', '&& !submodules.is_empty()'), group='G4')
mutate('push-ref', 'git.rs', '固定した参照の名前を見ない', ('branch.filter(|name| is_task_branch(name))', 'branch.filter(|name| !name.is_empty())'), group='G4')
mutate('push-repo', 'git_child.rs', '答えのリポジトリを比べない', ('same.is_some_and(|same| same.as_codepoints() == repo)', 'same.is_some()'), group='G4')
# 読む側と送る側が違うときは、確かめの子がリポジトリの名前も返さないので、`same` を見ない変異は判定を変えられない(入れない)。
mutate('push-time', 'git_child.rs', 'origin の確かめの上限を延ばす', ('ORIGIN_TIMEOUT: Duration = Duration::from_secs(10)', 'ORIGIN_TIMEOUT: Duration = Duration::from_secs(60)'), group='G4')
mutate('push-startable', 'git_child.rs', '旧版の子が起動できない環境でも進む', ('if !legacy_child_starts(ctx, &env)? {', 'if !legacy_child_starts(ctx, &env)? && args_empty() {'), ('const GIT_TIMEOUT', 'fn args_empty() -> bool {\n    std::env::args_os().len() == 0\n}\n\nconst GIT_TIMEOUT'), group='G4')

# ---------------------------------------------------------------- `gh` とレビュー入力
mutate('gh-field', 'gh.rs', '`repo view` の問い合わせを見ない', ('args.len() == 7 && (form("name", ".name") || form("isPrivate", ".isPrivate"))', 'args.len() == 7 && !(form("", ""))'), group='G5')
mutate('gh-plain', 'gh.rs', '`auth status` の向け先を許す', ('if plain && matches(args, &["auth", "status"]) {', 'if matches(args, &["auth", "status"]) {'), group='G5')
mutate('gh-number', 'gh.rs', 'PR の番号を見ない', ('        && number.iter().all(|&c| is_digit(c))\n', '        && number.iter().any(|&c| c == 0 || !is_digit(c) || c > 0)\n'), group='G5')
mutate('gh-command', 'gh.rs', 'ほかの副コマンドを許す', ('return Err(refuse("gh の subcommand を受け付けない"));', 'return Ok(());'), group='G5')
mutate('gh-body', 'gh.rs', '本文の入力の指定を見ない', ('!body.is_some_and(|value| eq(value, "-"))', 'body.is_none()'), group='G5')
mutate('gh-flags', 'gh.rs', '`pr create` のオプションを見ない', ('one_of(pair[0], &flags)', '(one_of(pair[0], &flags) || starts_with(pair[0], "-"))'), group='G5')
mutate('review-link', 'gh.rs', 'リンクの入力を許す', ('found.link || found.loc != found.full || ', ''), group='G5')
mutate('review-place', 'gh.rs', '入力の場所を見ない', (' || !starts_with(&rel, &format!("{REVIEWS}/"))', ' || !starts_with(&rel, &REVIEWS[..7])'), group='G5')
mutate('review-kind', 'gh.rs', '入力の種類を見ない', ('if !meta.is_file() {', 'if meta.is_dir() && !meta.is_file() {'), group='G5')

# ---------------------------------------------------------------- 設定とスクリプトの比較
mutate('held-verify', 'environment.rs', '副コマンドを見ない', ('&& fixed(7, "verify")', '&& !fixed(7, "")'), group='G6')
mutate('held-loader', 'environment.rs', '読み込みの本文を見ない', ('["python3", "-I", "-B", "-c", LOADER]', '["python3", "-I", "-B", "-c"]'), group='G6')
mutate('held-assign', 'environment.rs', '代入を許す', ('if !command.assigns.is_empty() || !command.redirects.is_empty() {', 'if !command.redirects.is_empty() {'), group='G6')
mutate('held-guard', 'environment.rs', '照合器の中身を見ない', ('    check_held(held, &held.guard, &held.guard_sha256)?;\n', ''), group='G6')
mutate('held-state', 'environment.rs', '控えの中身を見ない', ('    check_held(held, &held.state, &held.state_sha256)?;\n', ''), group='G6')
mutate('held-limit', 'environment.rs', '照合器の大きさの上限を、控えの上限にする', ('const GUARD_LIMIT: u64 = 1_048_576;', 'const GUARD_LIMIT: u64 = 8_388_608;'), group='G6')
mutate('held-other', 'environment.rs', '照合器を別の形で呼ぶことを許す', ('            return Err(refuse("環境照合器は固定本文と保持引数の verify だけ"));\n', ''), group='G6', expect=OTHER)

# ---------------------------------------------------------------- 作業フォルダの形
mutate('place-shape', 'place.rs', 'フォルダの形を見ない', ('Ok(head && ((objects && refs) || common || dir))', 'Ok(head && objects && refs && common && dir)'))
mutate('place-common', 'place.rs', '形の片方を見ない', ('((objects && refs) || common || dir)', '((objects && refs) || dir)'))
mutate('place-inner', 'place.rs', '中の形を見ない', ('bad = bad || !meta.is_dir() || has_shape(&dotgit)?;', 'bad = bad || !meta.is_dir();'))
mutate('place-file', 'place.rs', 'ファイルの形を見ない', ('bad = bad || !meta.is_dir() || has_shape(&dotgit)?;', 'bad = bad || has_shape(&dotgit)?;'), expect=OTHER)
mutate('place-levels', 'place.rs', '上の段を見ない', ('    if levels.is_empty() {\n', '    levels.truncate(1);\n    if levels.is_empty() {\n'))
mutate('place-changed', 'place.rs', '前の部分が作る形を見ない', ('        if may_reshape(ctx, level) {\n', '        if may_reshape(ctx, level) && level.is_empty() {\n'))
mutate('place-fold', 'place.rs', '前の部分が作る名前を、そのままの字で比べる', ('const PLACE_NAMES: [&str; 6] = ["head",', 'const PLACE_NAMES: [&str; 6] = ["HEAD",'))
mutate('place-unknown', 'place.rs', '何を変えるか分からない部分の後ろを許す', ('(doubt && (track.place_unknown || track.place_piped == Piped::Contents))', '(doubt && track.place_piped == Piped::Contents)'))
mutate('place-piped', 'place.rs', 'パイプラインの後ろの部分を見ない', ('        || track.place_piped == Piped::Folders\n', ''))
mutate('place-tree', 'place.rs', '作業ツリーを変える Git の後ろを許す', ('    if track.git_tree\n        || track', '    if track'))
mutate('place-quiet', 'place.rs', '読み取りのスクリプトの後ろを拒否する', ('Ok(!found.link && found.loc == found.full && QUIET', 'Ok(found.link && QUIET'), expect=STRICT)
mutate('place-git', 'git.rs', '`git` の前に、作業フォルダを見ない', ('    check_git_place(ctx, d + 1)?;\n', ''))
mutate('place-script', 'place.rs', 'スクリプトの前に、作業フォルダを見ない', ('    check_git_place(ctx, d + 1)?;\n', ''))
mutate('place-gh', 'bash.rs', '`gh` の前に、作業フォルダを見ない', ('        check_git_place(ctx, d + 1)?;\n        check_gh', '        check_gh'), group='G1')
mutate('script-place', 'bash.rs', 'スクリプトの場所を見ない', ('    check_script_places(ctx, d + 1, words)?;\n', '    let _ = check_script_places(ctx, d + 1, words);\n'))
mutate('script-equals', 'place.rs', '`=` の後ろの値を見ない', ('whole.chain(after).chain(attached)', '{\n            let _ = after;\n            whole.chain(attached)\n        }'))
mutate('script-attached', 'place.rs', '短いオプションに続けた値を見ない', ('whole.chain(after).chain(attached)', '{\n            let _ = attached;\n            whole.chain(after)\n        }'))
mutate('script-short', 'place.rs', '短く書いたオプションの名前を見ない', ('let short = |known: &&str| lit(known).starts_with(name);', 'let short = |known: &&str| eq(name, known);'))

# ---------------------------------------------------------------- 行き先の変わる場所と、長い単語
mutate('fixed-place', 'paths.rs', '読むプロセスで変わる場所を許す', ('if one_of(&at, &["/proc", "/dev/fd"]) {', 'if one_of(&at, &["/dev/fd"]) {'), expect=OTHER)
mutate('fixed-link', 'paths.rs', 'リンクの先の場所を見ない', ('        rest.extend(parts(&target));\n', '        rest.extend(parts(&target).into_iter().skip(9999));\n'), expect=OTHER)
mutate('lazy-value', 'words.rs', '`GIT_NO_LAZY_FETCH` の値を見ない', ('if eq(name, "GIT_NO_LAZY_FETCH") && !eq(&value.text, "1") {', 'if eq(name, "GIT_NO_LAZY_FETCH") && value.text.len() > 999 {'))
mutate('long-word', 'words.rs', '長い単語の後ろを見ない', ('if start > 2 && bare && candidate.len() > PATH_LIMIT {', 'if start > 2 && bare && word.text.len() > PATH_LIMIT {'))
mutate('long-home', 'words.rs', '長い単語の途中の `~` を見ない', ('!matches!(candidate[0], 0x2e | 0x7e)', '!matches!(candidate[0], 0x2e)'))
mutate('long-name', 'paths.rs', '長い保護の名前を見ない', ('const NAME_LIMIT: usize = 32;', 'const NAME_LIMIT: usize = 10;'))

# ---------------------------------------------------------------- 設定の hook
mutate('hook-names', 'effect.rs', '打ち消していない hook を見ない', ('Ok(!settings.hooks.is_subset(off)\n        || settings', 'Ok(settings.hooks.len() > 9999\n        || settings'), group='G3')
mutate('hook-sources', 'effect.rs', '前の部分が設定を変えうることを見ない', ('.any(|source| ctx.may_change(source, false)))', '.any(|source| source.is_empty()))'), group='G3')
mutate('hook-off-separate', 'effect.rs', '`-c` の次の単語の打ち消しを数えない', ('off.extend(hook_turned_off(&value.text).map(<[u32]>::to_vec));', 'let _ = &mut off;'), group='G3', expect=STRICT)
mutate('hook-off-joined', 'effect.rs', '`-c` に続けた打ち消しを数えない', ('off.extend(hook_turned_off(&word[2..]).map(<[u32]>::to_vec));', 'let _ = &mut off;'), group='G3', expect=STRICT)
mutate('hook-place', 'effect.rs', '`-C` の行き先の設定を読まない', ('git_hooks_left(ctx, d + 1, place, &off)?', 'git_hooks_left(ctx, d + 1, ctx.cwd.clone(), &off)?'), group='G3', expect=OTHER)
mutate('hook-value', 'git_child.rs', '打ち消しでない値を許す', ('.strip_suffix(&lit(".enabled=false")[..])?;', '.strip_suffix(&lit(".enabled=false")[..])\n        .or_else(|| value.strip_prefix(&lit("hook.")[..])?.strip_suffix(&lit(".enabled=true")[..]))?;'), group='G4')
mutate('hook-chars', 'git_child.rs', '打ち消しの名前の文字を見ない', ('(!name.is_empty() && name.iter().all(plain)).then_some(name)', '(!name.is_empty() && (name.iter().all(plain) || name.len() < 9999)).then_some(name)'), group='G4')
mutate('hook-include', 'git_child.rs', '読み込む先の設定を、出どころに数えない', ('add(&join(dirname(&source.unwrap_or_default()), &value))?;', 'let _ = source;'), group='G3')
mutate('hook-include-if', 'git_child.rs', '条件つきの読み込みを見ない', ('(eq(section, "includeif") && eq(variable, "path"))', '(eq(section, "includeif") && eq(variable, "path-"))'), group='G3')
mutate('hook-source', 'git_child.rs', '設定のファイル自体を、出どころに数えない', ('        if let Some(source) = &source {\n            add(source)?;\n        }\n', ''), group='G3')
mutate('hook-unreadable', 'git_child.rs', '設定を読めないときに、設定が無いことにする', ('    let Some((0, output)) = done else {\n        return Err(unreadable());\n    };\n    // 値の文字コードは問わない。読めないバイトは、そのまま持つ。\n    let output = decode_fs(&output);', '    let output = match done {\n        Some((0, output)) => output,\n        _ => Vec::new(),\n    };\n    // 値の文字コードは問わない。読めないバイトは、そのまま持つ。\n    let output = decode_fs(&output);'), group='G3')
mutate('hook-odd', 'git_child.rs', '答えの組がそろわなくても読む', (' || !fields.len().is_multiple_of(2) {', ' {'), group='G3', expect=OTHER)
mutate('hook-protocol', 'git_child.rs', '接続を止める指定を渡さない', ('        (b"GIT_ALLOW_PROTOCOL", b"none"),\n', ''), group='G3', expect=OTHER)
mutate('hook-push', 'git_child.rs', '打ち消しの `-c` を除かずに、共通の並びと比べる', ('kept.last().is_some_and(|last| eq(last, "-c")) && hook_turned_off(word).is_some()', 'kept.last().is_some_and(|last| eq(last, "-c-")) && hook_turned_off(word).is_some()'), group='G4', expect=STRICT)
mutate('hook-name-bytes', 'git_child.rs', '読めない hook の名前を通す', ('if name.iter().any(|c| (0xdc80..=0xdcff).contains(c)) {', 'if name.len() > 99_999 {'), group='G3')
mutate('hook-include-user', 'git_child.rs', 'ほかの利用者のフォルダの読み込みを見ない', ('                found.hooks.insert(value.clone());\n', ''), group='G3')
mutate('hook-sed', 'scripts.rs', '`sed -i` の書き込み先を控えない', ('            ctx.note_changed(d + 1, &[target], false)?;\n        } else {\n            ctx.check_path_word', '        } else {\n            ctx.check_path_word'), group='G3')


# ---------------------------------------------------------------- 流す

if __name__ == '__main__':
    base.CHECKER = CHECKER
    sys.exit(base.main())
