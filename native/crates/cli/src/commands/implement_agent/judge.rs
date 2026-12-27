//! 判定 1〜3′(905〜935 行)と dry-run の終わり(965〜974 行)。
use super::shell::{Exit, Flow, Part, Point, Shell};
use super::sites;
use super::state;
use super::tools;
use super::{Context, host_cli_candidates, paths};

/// 表示・ログ用のコマンドの行(`quote_cmd` 637〜646 行)。空白を含む語は、先頭の 60 バイト(`cut -c1-60` は
/// 行ごと)に `…` を付けて `"…"` で囲む。
pub fn quote_cmd(cmd: &[Vec<u8>]) -> Vec<u8> {
    let mut out = Vec::new();
    for word in cmd {
        out.push(b' ');
        if word
            .iter()
            .any(|b| matches!(b, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r'))
        {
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
    out.strip_prefix(b" ").map(<[u8]>::to_vec).unwrap_or(out)
}

/// 実効の実行ファイル名(`effective_bin` 666〜685 行)。`base` は 678 行の `basename`(呼ぶたびに止め所を通る)。
pub fn effective_bin(
    cmd: &[Vec<u8>],
    base: &mut dyn FnMut(&[u8]) -> Flow<Vec<u8>>,
) -> Flow<Vec<u8>> {
    const WRAPPERS: [&[u8]; 9] = [
        b"env", b"npx", b"bunx", b"pnpx", b"nice", b"stdbuf", b"command", b"time", b"xargs",
    ];
    for (index, word) in cmd.iter().enumerate() {
        if word.first() == Some(&b'-') || (index > 0 && word.contains(&b'=')) {
            continue;
        }
        let name = base(word)?;
        if !WRAPPERS.contains(&name.as_slice()) {
            return Ok(name);
        }
    }
    base(cmd.first().map(Vec::as_slice).unwrap_or_default())
}

/// 678・915 行の `$(basename "<語>")`。語は既定表の実行ファイル名だけなので、道具は文を出さず、起動もしない。
fn basename(shell: &mut Shell, word: &[u8]) -> Flow<Vec<u8>> {
    let name = tools::base_name(word);
    shell.stop_point(Point::BinBasename, false)?;
    Ok(paths::strip_newlines(name))
}

/// `build_cmd`(569〜603 行)と、それが残す変数。
pub fn compose(shell: &mut Shell, context: &Context, prompt: &[u8]) -> Vec<Vec<u8>> {
    let template = context.table.map(|t| t.command).unwrap_or_default();
    let model = shell.world.args.model.clone();
    let words = state::read_tokens(template);
    let extra = &mut shell.world.extra;
    extra.make_array("bc_words");
    extra.set("bc_prompt", prompt);
    extra.set("bc_placed", b"0");
    extra.set("w", words.last().map(Vec::as_slice).unwrap_or_default());
    if model.is_empty()
        && let Some(at) = words.iter().position(|word| word == b"{model}")
    {
        // `{model}` を読む時点の数と、その 1 つ前の語。
        extra.set("bc_n", at.to_string().as_bytes());
        let last = at.checked_sub(1).and_then(|index| words.get(index));
        extra.set("bc_last", last.map(Vec::as_slice).unwrap_or_default());
    }
    state::build_cmd(template, &model, prompt)
}

/// 905〜935 行。解決後のコマンドの行(`RESOLVED`)と、組んだ argv(`CMD`)を返す。
pub fn run(shell: &mut Shell, context: &Context) -> Flow<(Vec<u8>, Vec<Vec<u8>>)> {
    let write_flag = context.table.map(|t| t.write_flag).unwrap_or_default();
    let runner = shell.world.args.runner.clone();
    let prompt = "<プロンプト>".as_bytes();
    let cmd = compose(shell, context, prompt);
    let binary = cmd.first().cloned().unwrap_or_default();
    shell.world.extra.set("BIN", &binary);
    shell.checkpoint()?;
    let effective = effective_bin(&cmd, &mut |word| basename(shell, word))?;
    shell.world.extra.set("EFF_BIN", &effective);
    let resolved = quote_cmd(&cmd);
    shell.world.extra.set("RESOLVED", &resolved);
    shell.log_line(&["- 解決後のコマンド: `".as_bytes(), &resolved, b"`"].concat())?;

    // 判定 1: 存在。
    let found = {
        let world = &shell.world;
        paths::command_v(
            &world.place.here,
            &binary,
            &world.path_value(),
            world.home(),
        )
    };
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
    shell.log_line(
        &[
            "- 実行ファイルの存在(判定 1): '".as_bytes(),
            &binary,
            "' を確認".as_bytes(),
        ]
        .concat(),
    )?;

    // 判定 2: 自ホストと別の CLI か。候補のどれか 1 つにでも当たったら止める。
    let base = basename(shell, &binary)?;
    shell.world.extra.set("BIN_BASE", &base);
    let mut candidates = Vec::new();
    let listed = host_cli_candidates(&shell.world.imported).join(&b'\n');
    for candidate in paths::strip_newlines(listed).split(|b| *b == b'\n') {
        shell.world.extra.set("hc", candidate);
        if candidate.is_empty() {
            continue;
        }
        candidates.push(b' ');
        candidates.extend_from_slice(candidate);
        shell.world.extra.set("HOST_CANDIDATES", &candidates);
        if candidate == runner || candidate == effective || candidate == base {
            // 917〜925 行の `while … done <<EOF` の中なので、後始末の `rm` の標準入力は、bash がヒアドキュメントに使う
            // パイプになる(`rm` は読まない。作れなければ、起動時の標準入力のまま)。
            shell.loop_stdin = std::io::pipe().ok().map(|(reader, _)| reader);
            return Err(shell.die(
                4,
                "self-host",
                &[
                    "ホスト自身と同じ CLI('".as_bytes(),
                    candidate,
                    "')はランナーにできない(二重課金の回避。ホストのエージェント機構を使う)"
                        .as_bytes(),
                ]
                .concat(),
            ));
        }
    }
    shell.world.extra.set("hc", b"");
    shell.world.extra.set("HOST_CANDIDATES", &candidates);
    let shown = if candidates.is_empty() {
        " (不明)".as_bytes().to_vec()
    } else {
        candidates
    };
    shell.log_line(
        &[
            "- ホスト CLI 判定(判定 2・ベストエフォート): 候補 =".as_bytes(),
            &shown,
            "(いずれもランナーと別 CLI であることを確認)".as_bytes(),
        ]
        .concat(),
    )?;

    // 判定 3′: 書き込み範囲(argv)。
    argv_check(shell, context, &cmd)?;
    shell.log_line(
        &[
            "- 書き込み範囲(argv 照合): '".as_bytes(),
            write_flag,
            "' を確認".as_bytes(),
        ]
        .concat(),
    )?;
    Ok((resolved, cmd))
}

/// 932〜934 行(今の既定表では、入力からは落ちない)。
pub fn argv_check(shell: &mut Shell, context: &Context, cmd: &[Vec<u8>]) -> Flow<()> {
    let shape = &context.shape;
    let extra = &mut shell.world.extra;
    extra.set("ti_name", &shape.write_name);
    extra.set("ti_value", &shape.write_value);
    extra.set("ti_n", cmd.len().to_string().as_bytes());
    let matched = cmd.windows(2).position(|pair| {
        pair.first() == Some(&shape.write_name) && pair.get(1) == Some(&shape.write_value)
    });
    extra.set("ti_i", matched.unwrap_or(0).to_string().as_bytes());
    if !state::tokens_in_argv(cmd, &shape.write_name, &shape.write_value) {
        let flag = context.table.map(|t| t.write_flag).unwrap_or_default();
        return Err(shell.die(
            11,
            "no-writemode",
            &[
                "起動コマンドの argv に書き込みフラグ '".as_bytes(),
                flag,
                "' が無い(実装用既定表の退行。書き込み範囲が確立できないため起動しない)".as_bytes(),
            ]
            .concat(),
        ));
    }
    Ok(())
}

/// 966〜973 行。終わり方を返す。
pub fn dry_run(shell: &mut Shell, resolved: &[u8]) -> Exit {
    match report(shell, resolved) {
        Ok(()) => shell.exit(0),
        Err(exit) => exit,
    }
}

fn report(shell: &mut Shell, resolved: &[u8]) -> Flow<()> {
    shell.log_line("- 書き込み範囲(ヘルプ照合): 未実施(--dry-run)".as_bytes())?;
    shell.log_model_info(false)?;
    shell.log_line("- dry-run: 静的検査のみ(起動しない)".as_bytes())?;
    shell.printf(
        sites::DRY_RUN_PRINT,
        1,
        &[Part::Arg(resolved), Part::Text(b"\n")],
    )?;
    Ok(())
}
