//! 判定 1〜3(866〜884 行)と、ヘルプ照合が未実施の行(917〜919 行)と、dry-run の終わり(921〜926 行)。
use super::shell::{Exit, Flow, Part, Point, Shell};
use super::sites;
use super::state;
use super::tools::Tool;
use super::{Context, bash_text::BashText, host_cli, paths, wide};

/// 基準の bash 5.2.21 の組み込みの全部(`compgen -b`)。
pub const BUILTINS: &[&[u8]] = &[
    b".",
    b":",
    b"[",
    b"alias",
    b"bg",
    b"bind",
    b"break",
    b"builtin",
    b"caller",
    b"cd",
    b"command",
    b"compgen",
    b"complete",
    b"compopt",
    b"continue",
    b"declare",
    b"dirs",
    b"disown",
    b"echo",
    b"enable",
    b"eval",
    b"exec",
    b"exit",
    b"export",
    b"false",
    b"fc",
    b"fg",
    b"getopts",
    b"hash",
    b"help",
    b"history",
    b"jobs",
    b"kill",
    b"let",
    b"local",
    b"logout",
    b"mapfile",
    b"popd",
    b"printf",
    b"pushd",
    b"pwd",
    b"read",
    b"readarray",
    b"readonly",
    b"return",
    b"set",
    b"shift",
    b"shopt",
    b"source",
    b"suspend",
    b"test",
    b"times",
    b"trap",
    b"true",
    b"type",
    b"typeset",
    b"ulimit",
    b"umask",
    b"unalias",
    b"unset",
    b"wait",
];
/// 基準の bash 5.2.21 の予約語の全部(`compgen -k`)。
pub const KEYWORDS: &[&[u8]] = &[
    b"!",
    b"[[",
    b"]]",
    b"case",
    b"coproc",
    b"do",
    b"done",
    b"elif",
    b"else",
    b"esac",
    b"fi",
    b"for",
    b"function",
    b"if",
    b"in",
    b"select",
    b"then",
    b"time",
    b"until",
    b"while",
    b"{",
    b"}",
];
/// 旧版の 871 行までに定義される関数の全部。
pub const FUNCTIONS: &[&[u8]] = &[
    b"build_cmd",
    b"cleanup",
    b"default_command",
    b"default_probe_model_re",
    b"default_probe_version_re",
    b"default_readonly_flag",
    b"die",
    b"disp_val",
    b"effective_bin",
    b"ensure_tmp_dir",
    b"fail_usage",
    b"host_cli",
    b"kill_tree",
    b"lex_norm",
    b"log_block",
    b"log_line",
    b"log_model_info",
    b"log_path_same",
    b"need_val",
    b"note_log_swap",
    b"on_err",
    b"on_signal",
    b"open_log",
    b"pin_dir",
    b"probe_read",
    b"quote_cmd",
    b"readonly_in_argv",
    b"real_dir",
    b"run_timeout",
    b"usage",
];

/// 表示・ログ用のコマンドの行(`quote_cmd` 563〜572 行)。空白を含む語は、先頭の 60 バイト(`cut -c1-60` は
/// 行ごと)に `…` を付けて `"…"` で囲む。
// 基準は GNU の `cut`(60 バイト)。Mac の本物の `cut` は、UTF-8 では 60 字で切り、正しくないバイトがあると失敗する。その差は
// 認めた(2026-12-27 の決定。判定にも、渡す引数にも使わない)。
// `implement_agent/judge.rs` の `quote_cmd` の写しに、地域設定の空白の判定と、値の作り直し(`wide`)を足した(1 か所へまとめるのは #582)。
pub fn quote_cmd(text: &BashText, cmd: &[Vec<u8>]) -> Vec<u8> {
    let mut out = Vec::new();
    for word in cmd {
        out.push(b' ');
        if text.has_space(word) {
            let cut = word
                .split(|b| *b == b'\n')
                .map(|line| line.get(..60).unwrap_or(line))
                .collect::<Vec<_>>()
                .join(&b'\n');
            out.push(b'"');
            out.extend_from_slice(&paths::strip_newlines(cut));
            out.extend_from_slice("…\"".as_bytes());
        } else {
            out.extend_from_slice(word);
        }
    }
    // 571 行の `${qc_out# }`。
    let whole = wide::whole(Some(text), &out);
    whole.strip_prefix(b" ").unwrap_or(&whole).to_vec()
}

/// `readonly_in_argv`(575〜596 行): フラグの語が続けて在るか。2 語のときだけ `a=b` の 1 語も認める。
pub fn readonly_in_argv(cmd: &[Vec<u8>], tokens: &[Vec<u8>]) -> bool {
    // 空のフラグは 444 行で止まっている(`windows` は 0 を受けない)。
    if tokens.is_empty() {
        return false;
    }
    if cmd.windows(tokens.len()).any(|words| words == tokens) {
        return true;
    }
    match tokens {
        [name, value] => cmd.contains(&[name.as_slice(), b"=", value].concat()),
        _ => false,
    }
}

/// `readonly_in_argv` が残す変数(576〜595 行)。
fn leave_search(shell: &mut Shell, cmd: &[Vec<u8>], tokens: &[Vec<u8>]) {
    let (count, width) = (cmd.len(), tokens.len());
    let extra = &mut shell.world.extra;
    let mut set = |name, value: usize| extra.set(name, value.to_string().as_bytes());
    set("ri_n", count);
    set("ri_m", width);
    set("ri_i", 0);
    let mut found = false;
    for (at, words) in cmd.windows(width.max(1)).enumerate() {
        let same = words.iter().zip(tokens).take_while(|(a, b)| a == b).count();
        found = same == width;
        set("ri_j", same);
        set("ri_hit", usize::from(found));
        set("ri_i", if found { at } else { at + 1 });
        if found {
            break;
        }
    }
    if let ([name, value], false) = (tokens, found) {
        let joined = [name.as_slice(), b"=", value].concat();
        extra.set("ri_joined", &joined);
        let at = cmd.iter().position(|word| *word == joined);
        if let Some(word) = at.map_or(cmd.last(), |at| cmd.get(at)) {
            extra.set("a", word);
        }
    }
}

/// `$(basename "<語>")`(612・618・876 行)の終了値と値。文字コードが UTF-8 でも ASCII でもなければ起動する。
// `implement_agent/judge.rs` の `basename` の写しに、道具の文・起動・終了値を足した(1 か所へまとめるのは #582)。
fn basename(shell: &mut Shell, line: u32, word: &[u8]) -> Flow<(i32, Vec<u8>)> {
    let (status, stdout, launched) = state::path_tool(shell, Tool::Basename, line, word)?;
    shell.stop_only(Point::BinBasename, launched);
    shell.quit()?;
    Ok((status, state::comsub_value(shell, line, stdout)))
}

/// 868 行の `$(effective_bin)`(599〜619 行)の終了値と値。中で変えた変数は、抜けると元へ戻る。
// `implement_agent/judge.rs` の `effective_bin` の写しに、`basename` の失敗と、`eb_*` の変数の受け渡しを足した(中身は下の `effective_name`)(1 か所へまとめるのは #582)。
fn effective_bin(shell: &mut Shell, cmd: &[Vec<u8>]) -> Flow<(i32, Vec<u8>)> {
    shell.world.rebuild_environment(sites::EFFECTIVE_BIN.line);
    let outer = shell.world.extra.clone();
    let result = effective_name(shell, cmd);
    shell.world.extra = outer;
    result
}

fn effective_name(shell: &mut Shell, cmd: &[Vec<u8>]) -> Flow<(i32, Vec<u8>)> {
    const WRAPPERS: [&[u8]; 9] = [
        b"env", b"npx", b"bunx", b"pnpx", b"nice", b"stdbuf", b"command", b"time", b"xargs",
    ];
    let count = cmd.len().to_string();
    shell.world.extra.set("eb_n", count.as_bytes());
    for (index, word) in cmd.iter().enumerate() {
        shell.world.extra.set("eb_i", index.to_string().as_bytes());
        shell.world.extra.set("eb_tok", word);
        if word.first() == Some(&b'-') || (index > 0 && word.contains(&b'=')) {
            continue;
        }
        let (status, name) = basename(shell, sites::EFFECTIVE_BASENAME.line, word)?;
        if status != 0 {
            // サブシェルの ERR の罠は、その終了値で抜けるだけ(269 行)。親の 868 行が報告する。
            return Ok((status, Vec::new()));
        }
        shell.world.extra.set("eb_b", &name);
        if !WRAPPERS.contains(&name.as_slice()) {
            return Ok((0, name));
        }
    }
    shell.world.extra.set("eb_i", count.as_bytes());
    // 618 行: 外側の `printf` の終了値になるので、`basename` の失敗は効かない(文は出る)。
    let first = cmd.first().map(Vec::as_slice).unwrap_or_default();
    let (_, name) = basename(shell, sites::FIRST_BASENAME.line, first)?;
    Ok((0, name))
}

/// `command -v <名前>` が成功するか(871 行)。
fn command_found(shell: &Shell, name: &[u8]) -> bool {
    // 選択肢だけの起動は、調べる名前が無いので成功する。`-` は名前で、ほかの選択肢は誤り。
    if let Some(options) = name.strip_prefix(b"-").filter(|rest| !rest.is_empty()) {
        return options == b"-" || options.iter().all(|b| matches!(b, b'p' | b'v' | b'V'));
    }
    if [BUILTINS, KEYWORDS, FUNCTIONS]
        .iter()
        .any(|names| names.contains(&name))
    {
        return true;
    }
    let world = &shell.world;
    if name.contains(&b'/') {
        // パスで渡した名前は、フォルダでなく、実行できるときだけ。
        return world.place.exists(name) && !world.place.is_dir(name) && paths::executable(name);
    }
    paths::command_v(&world.place.here, name, &world.path_value(), world.home())
}

/// 判定を通った起動コマンド。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Judged {
    /// 解決後のコマンドの行(`RESOLVED`)。
    pub resolved: Vec<u8>,
    /// 引数の並び(本文の所は `<プロンプト>`)。
    pub cmd: Vec<Vec<u8>>,
}

/// 判定に使った、本文の代わりの字。
pub const PLACEHOLDER: &str = "<プロンプト>";

/// 起動する並び `actual` が、判定した並び `judged` と、本文の所のほかで同じか(安全の性質 1)。本文の所に在ってよいのは、
/// `prompt` そのものと、その前に付く `--prompt=`・`-p=` だけ。語が増えてよいのは、末尾の本文が `-` で始まるときに直前へ入る
/// `--` の 1 つだけ。
pub fn same_command(judged: &[Vec<u8>], actual: &[Vec<u8>], prompt: &[u8]) -> bool {
    let mark = PLACEHOLDER.as_bytes();
    let mut actual = actual.to_vec();
    if actual.len() == judged.len() + 1 {
        let at = judged.len().saturating_sub(1);
        if prompt.first() != Some(&b'-')
            || judged.last().map(Vec::as_slice) != Some(mark)
            || actual.get(at).map(Vec::as_slice) != Some(b"--")
        {
            return false;
        }
        actual.remove(at);
    }
    judged.len() == actual.len()
        && judged.iter().zip(&actual).all(|(judged, actual)| {
            let option = [b"--prompt=".as_slice(), b"-p=", b""]
                .into_iter()
                .find(|option| judged.strip_prefix(*option) == Some(mark));
            match option {
                // 起動コマンドに同じ字面を書いた語は、置き換わらずにそのまま残る。
                Some(option) => judged == actual || actual.strip_prefix(option) == Some(prompt),
                None => judged == actual,
            }
        })
}

/// 866〜884 行。
pub fn run(shell: &mut Shell, context: &Context) -> Flow<Judged> {
    let runner = shell.world.args.runner.clone();
    let cmd = state::build_cmd(shell, &context.template, PLACEHOLDER.as_bytes())?;
    let binary = cmd.first().cloned().unwrap_or_default();
    shell.world.extra.set("BIN", &binary);
    let (status, effective) = effective_bin(shell, &cmd)?;
    shell.world.extra.set("EFF_BIN", &effective);
    shell.after(sites::EFFECTIVE_BIN, status == 0, status)?;
    shell.world.rebuild_environment(sites::RESOLVED.line);
    let text = state::bash_text(shell)?;
    let resolved = paths::strip_newlines(quote_cmd(text, &cmd));
    let cuts = cmd.iter().filter(|word| text.has_space(word)).count();
    // 567 行の `cut` の地点。
    for _ in 0..cuts {
        shell.stop_only(Point::BinBasename, false);
        shell.quit()?;
    }
    shell.world.extra.set("RESOLVED", &resolved);
    shell.checkpoint()?;
    shell.log_line(&["- 解決後のコマンド: `".as_bytes(), &resolved, b"`"].concat())?;

    // 判定 1: 存在。
    let found = command_found(shell, &binary);
    shell.checkpoint()?;
    if !found {
        return Err(shell.die(
            3,
            "not-found",
            &[
                "ランナー '".as_bytes(),
                &runner,
                "' の実行ファイル '".as_bytes(),
                &binary,
                "' が PATH に無い".as_bytes(),
            ]
            .concat(),
        ));
    }

    // 判定 2: 自ホストと別の CLI か。
    shell.world.rebuild_environment(sites::HOST_CLI_LINE);
    let host = paths::strip_newlines(host_cli(&shell.world.imported));
    shell.world.extra.set("HOST_CLI", &host);
    if !host.is_empty() {
        // 876 行の `basename` は、前の 2 つの照合が外れたときだけ動く。
        let mut own = host == runner || host == effective;
        if !own {
            own = basename(shell, sites::BIN_BASENAME.line, &binary)?.1 == host;
            shell.checkpoint()?;
        }
        if own {
            return Err(shell.die(
                4,
                "self-host",
                &[
                    "ホスト自身と同じ CLI('".as_bytes(),
                    &host,
                    "')はランナーにできない(二重課金の回避。ホストのエージェント機構を使う)"
                        .as_bytes(),
                ]
                .concat(),
            ));
        }
    }
    let shown = if host.is_empty() {
        "(不明)".as_bytes()
    } else {
        &host
    };
    shell.log_line(&["- ホスト CLI 判定(ベストエフォート): ".as_bytes(), shown].concat())?;

    // 判定 3: 読み取り専用フラグ(argv)。
    let flag = &context.readonly_flag;
    leave_search(shell, &cmd, &context.ro_tokens);
    if !readonly_in_argv(&cmd, &context.ro_tokens) {
        return Err(shell.die(
            5,
            "no-readonly",
            &[
                "起動コマンドの argv に読み取り専用フラグ '".as_bytes(),
                flag,
                "' が無い(上書きコマンドにも必須)".as_bytes(),
            ]
            .concat(),
        ));
    }
    shell.log_line(
        &[
            "- 読み取り専用フラグ(argv 照合): '".as_bytes(),
            flag,
            "' を確認".as_bytes(),
        ]
        .concat(),
    )?;
    Ok(Judged { resolved, cmd })
}

/// 918 行。
pub fn not_checked(shell: &mut Shell) -> Flow<()> {
    shell.log_line(
        "- 読み取り専用フラグ(ヘルプ照合): 未実施(既定表に無いランナー、または --dry-run)"
            .as_bytes(),
    )
}

/// 922〜925 行。終わり方を返す。
// `implement_agent/judge.rs` の `dry_run` と `report` の写しに、ヘルプ照合が未実施の行を出さない変更をした(その行は `not_checked`)(1 か所へまとめるのは #582)。
pub fn dry_run(shell: &mut Shell, resolved: &[u8]) -> Exit {
    match report(shell, resolved) {
        Ok(()) => shell.exit(0),
        Err(exit) => exit,
    }
}

fn report(shell: &mut Shell, resolved: &[u8]) -> Flow<()> {
    shell.log_model_info(false)?;
    shell.log_line("- dry-run: 静的検査のみ(起動しない)".as_bytes())?;
    shell.printf(
        sites::DRY_RUN_PRINT,
        1,
        &[Part::Arg(resolved), Part::Text(b"\n")],
    )?;
    Ok(())
}
