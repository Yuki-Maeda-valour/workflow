//! 既定表と上書きの決まり(385〜444 行)・コマンドの組み立て(523〜561 行)。
use super::Context;
use super::bash_text::{BashText, STOP_EXIT};
use super::common_state::lookup;
use super::shell::{Exit, Flow, Shell};
use super::sites::{self, Site};

/// 既定表の 1 行(external-runners.md の表と二重管理)。
// `implement_agent` の側とは、旧版の既定表の列が違うので、まとめない。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Table {
    pub name: &'static [u8],
    /// `default_command`(`{model}` は `--model` の値に、`{prompt}` は本文に置き換える)。
    pub command: &'static [u8],
    /// `default_readonly_flag`。
    pub readonly_flag: &'static [u8],
}

/// 旧版の 385〜401 行の表。
pub const TABLE: &[Table] = &[
    Table {
        name: b"cursor-agent",
        command: b"cursor-agent --mode ask --trust --model {model} -p --output-format json",
        readonly_flag: b"--mode ask",
    },
    Table {
        name: b"gemini",
        command: b"gemini --approval-mode plan -m {model} -o json --prompt={prompt}",
        readonly_flag: b"--approval-mode plan",
    },
    Table {
        name: b"codex",
        command: b"codex exec --sandbox read-only -m {model}",
        readonly_flag: b"--sandbox read-only",
    },
];

/// 420〜442 行: ランナーの起動コマンドと読み取り専用フラグの出所を決める。
pub fn command_source(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let args = shell.world.args.clone();
    let runner = args.runner.as_slice();
    let table = lookup(runner);
    context.known = table.is_some();
    let known: &[u8] = if context.known { b"1" } else { b"0" };
    shell.world.extra.set("KNOWN", known);
    if let Some(table) = table {
        let head = "既定表のランナー '".as_bytes();
        if !args.command.is_empty() {
            return Err(shell.fail_usage(&[
                head,
                runner,
                "' には --command を指定できない(既定コマンドを使う。独自コマンドが要るなら既定表に無いランナー名を付けて --command + --readonly-flag で渡す)".as_bytes(),
            ].concat()));
        }
        if !args.readonly_flag.is_empty() {
            return Err(shell.fail_usage(
                &[
                    head,
                    runner,
                    "' には --readonly-flag を指定できない(既定値 '".as_bytes(),
                    table.readonly_flag,
                    "' を使う)".as_bytes(),
                ]
                .concat(),
            ));
        }
        context.readonly_flag = table.readonly_flag.to_vec();
        context.template = table.command.to_vec();
        context.source = "既定表";
    } else {
        if args.command.is_empty() {
            return Err(shell.fail_usage(
                &[
                    "ランナー '".as_bytes(),
                    runner,
                    "' は既定表に無い。--command で起動コマンドを渡す(external-runners.md 参照)"
                        .as_bytes(),
                ]
                .concat(),
            ));
        }
        if args.readonly_flag.is_empty() {
            return Err(shell.die(
                5,
                "no-readonly",
                &[
                    "既定表に無いランナー '".as_bytes(),
                    runner,
                    "' では --readonly-flag が必須(読み取り専用を確立できないランナーは起動しない)"
                        .as_bytes(),
                ]
                .concat(),
            ));
        }
        context.readonly_flag = args.readonly_flag;
        context.template = args.command;
        context.source = "上書き(--command)";
    }
    // 既定表の 2 つは、コマンド置換で読む(433・434 行)。
    let world = &mut shell.world;
    if context.known {
        world.rebuild_environment(sites::DEFAULT_FLAG_LINE);
    }
    world.extra.set("READONLY_FLAG", &context.readonly_flag);
    if context.known {
        world.rebuild_environment(sites::DEFAULT_FLAG_LINE + 1);
    }
    world.extra.set("TMPL", &context.template);
    world.extra.set("CMD_SOURCE", context.source.as_bytes());
    shell.checkpoint()
}

/// `--log-file` の置き場を整え終わった時点の `ln_seg`(旧版の作業用の変数)。旧版と同じく、最後に見た区切りが残る。
/// `implement_agent` の側は、置き場が `/` のときだけ違う値にするので、各側に置く(#582)。
pub fn log_segment(_log_dir: &[u8], seen: Option<Vec<u8>>) -> Option<Vec<u8>> {
    seen
}

/// 旧 bash の字の区切りの規則。動かさない文字コードなら、理由と直し方の文と終了値 20 で止まる(2026-12-26 の決定)。
pub fn bash_text(shell: &mut Shell) -> Flow<&BashText> {
    if let Err(stopped) = &shell.world.bash_codeset {
        let message = stopped.message();
        return Err(unsupported(shell, &message));
    }
    match &shell.world.bash_codeset {
        Ok(text) => Ok(text),
        Err(_) => Err(Exit::Code(STOP_EXIT)),
    }
}

fn unsupported(shell: &mut Shell, message: &str) -> Exit {
    shell.raw_stderr_line(message.as_bytes());
    shell.err_trap = false;
    shell.exit(STOP_EXIT)
}

/// `read -r -a <名> <<<"$値"`。最初の行だけを分ける。改行に当たらずに終われば、旧版と同じくその行の ERR の罠へ進む。
// `implement_agent` の側は、既定表の値だけを分けるので、字の区切りの規則も失敗も無い。だから、まとめない。
pub fn read_tokens(shell: &mut Shell, site: Site, value: &[u8]) -> Flow<Vec<Vec<u8>>> {
    let read = bash_text(shell)?.read_words(value);
    shell.after(site, read.status == 0, i32::from(read.status))?;
    Ok(read.words)
}

/// 443・444 行。動かさない文字コードは、ここで止まる。ログの作成・ファイルの書き込み・ランナーの起動
/// より前になる。`--log-file` があるときの `dirname`・`basename`(373・374 行)だけは、先に動く。
/// 地域設定のデータが機械に合うかを確かめられないときも、読み取り専用の判定(883 行)に使う値に ASCII でない字があれば
/// ここで止まる。判定に使うのは、フラグの語と、起動コマンドの語と、`{model}` に入る `--model` の 3 つ。
pub fn split_flag(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let model = shell.world.args.model.clone();
    let judged: [&[u8]; 3] = [&context.readonly_flag, &context.template, &model];
    if let Some(message) = bash_text(shell)?.unverified_message(&judged) {
        return Err(unsupported(shell, message));
    }
    context.ro_tokens = read_tokens(shell, sites::READ_FLAG, &context.readonly_flag)?;
    if context.ro_tokens.is_empty() {
        return Err(shell.die(5, "no-readonly", "読み取り専用フラグが空".as_bytes()));
    }
    Ok(())
}

/// `build_cmd`(523〜561 行)。変数の値も旧版と同じ時点の物にする。
// `implement_agent` の側に、`--prompt={prompt}`・`-p={prompt}` と、途中の変数と、`read` の失敗は無いので、まとめない。
pub fn build_cmd(shell: &mut Shell, template: &[u8], prompt: &[u8]) -> Flow<Vec<Vec<u8>>> {
    let model = shell.world.args.model.clone();
    shell.world.extra.set("bc_prompt", prompt);
    shell.world.extra.set("bc_placed", b"0");
    // 配列になった後は、子へ渡らないので、代入しても環境は作り直されない。
    if !shell.world.arrays.contains(&"bc_words") {
        shell.world.arrays.push("bc_words");
        shell.world.touch("bc_words");
    }
    let words = read_tokens(shell, sites::READ_TEMPLATE, template)?;
    let extra = &mut shell.world.extra;
    let mut cmd: Vec<Vec<u8>> = Vec::new();
    let mut placed = false;
    for word in words {
        extra.set("w", &word);
        let joined: Option<&[u8]> = match word.as_slice() {
            b"{model}" => {
                if !model.is_empty() {
                    cmd.push(model.clone());
                    continue;
                }
                // `--model` が無ければ、直前の `-` で始まる語も消す。
                extra.set("bc_n", cmd.len().to_string().as_bytes());
                if let Some(last) = cmd.last() {
                    extra.set("bc_last", last);
                    if last.first() == Some(&b'-') {
                        cmd.pop();
                    }
                }
                continue;
            }
            b"--prompt={prompt}" => Some(b"--prompt="),
            b"-p={prompt}" => Some(b"-p="),
            b"{prompt}" => Some(b""),
            _ => None,
        };
        match joined {
            Some(option) => {
                cmd.push([option, prompt].concat());
                extra.set("bc_placed", b"1");
                placed = true;
            }
            None => cmd.push(word),
        }
    }
    if !placed {
        // `-` で始まる本文は、選択肢と誤認されないように `--` を挟む。
        if prompt.first() == Some(&b'-') {
            cmd.push(b"--".to_vec());
        }
        cmd.push(prompt.to_vec());
    }
    Ok(cmd)
}
