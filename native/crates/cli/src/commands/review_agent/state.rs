//! `--log-file` の語彙の正規化(355〜381 行)・既定表と上書きの決まり(385〜444 行)・timeout の名前(456〜461 行)・
//! コマンドの組み立て(523〜561 行)と、`log_place` などの共用の部品が使う関数。
use super::Context;
use super::bash_text::{BashText, STOP_EXIT};
use super::launch;
use super::paths;
use super::shell::{Exit, Flow, Point, Shell, ToolWrite};
use super::sites::{self, Site};
use super::tools::{self, Tool};
use super::wide;
use dev_workflow_platform::implement_agent as os;
use std::borrow::Cow;

/// 既定表の 1 行(external-runners.md の表と二重管理)。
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

/// `default_command "$RUNNER"`。
// `implement_agent/state.rs` の `lookup` の写し(1 か所へまとめるのは #582)。
pub fn lookup(runner: &[u8]) -> Option<&'static Table> {
    TABLE.iter().find(|row| row.name == runner)
}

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
// `implement_agent/state.rs` の `read_tokens` の写しに、最初の行だけを分けることと、字の区切りの規則と、失敗の扱いを足した(1 か所へまとめるのは #582)。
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
// `implement_agent/state.rs` の `build_cmd` の写しに、`--prompt={prompt}`・`-p={prompt}` と、変数の値と、`read` の失敗の扱いを足した(1 か所へまとめるのは #582)。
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

/// `lex_norm`(355〜369 行): 字面で `.` と空の階層を捨て、`..` は 1 つ前と相殺する(相手が無ければ捨てる)。
/// 2 つ目は、終わった時点の `ln_seg`(1 回も入らなければ `None`)。
// `implement_agent/state.rs` の `lex_norm` の写しに、`ln_seg` と、値の作り直し(`wide`)を足した(1 か所へまとめるのは #582)。
pub fn lex_norm(text: Option<&BashText>, value: &[u8]) -> (Vec<u8>, Option<Vec<u8>>) {
    let mut out: Vec<Vec<u8>> = Vec::new();
    let mut seen = None;
    let mut rest = match value.first() {
        Some(b'/') => wide::whole(text, value)
            .get(1..)
            .unwrap_or_default()
            .to_vec(),
        _ => value.to_vec(),
    };
    let mut from = 0usize;
    while let Some(left) = rest.get(from..).filter(|left| !left.is_empty()) {
        // `/` があるときだけ、`${ln_rem%%/*}` と `${ln_rem#*/}` が値を作り直す。
        let segment = if left.contains(&b'/') {
            if let Cow::Owned(changed) = wide::whole(text, left) {
                rest = changed;
                from = 0;
            }
            let left = rest.get(from..).unwrap_or_default();
            let at = left.iter().position(|b| *b == b'/').unwrap_or(left.len());
            from += at + 1;
            left.get(..at).unwrap_or_default().to_vec()
        } else {
            let last = left.to_vec();
            from = rest.len();
            last
        };
        match segment.as_slice() {
            b"" | b"." => {}
            b".." => {
                out.pop();
            }
            _ => out.push(segment.clone()),
        }
        seen = Some(segment);
    }
    let mut lex = Vec::new();
    for segment in out {
        lex.push(b'/');
        lex.extend_from_slice(&segment);
        seen = Some(segment);
    }
    if lex.is_empty() {
        lex = b"/".to_vec();
    }
    (lex, seen)
}

/// コマンド置換の値(NUL を落とし、末尾の改行を消す)。NUL があれば bash の警告を出す。
// `implement_agent/state.rs` の `comsub_value` の写し(1 か所へまとめるのは #582)。
pub fn comsub_value(shell: &mut Shell, line: u32, mut output: Vec<u8>) -> Vec<u8> {
    if output.contains(&0) {
        output.retain(|b| *b != 0);
        shell.internal_warning(line, b"command substitution: ignored null byte in input");
    }
    paths::strip_newlines(output)
}

/// `dirname`・`basename` の 1 回分(Rust の中で作るか、決定の表の (2) なら起動する): 終了値・stdout・起動したか。
// `implement_agent/state.rs` の `path_tool` の写し(1 か所へまとめるのは #582)。
pub fn path_tool(
    shell: &mut Shell,
    tool: Tool,
    line: u32,
    arg: &[u8],
) -> Flow<(i32, Vec<u8>, bool)> {
    shell.world.rebuild_environment(line);
    let mut locale = shell.tool_locale(line, tool.name());
    // 文字コードが UTF-8 でも ASCII でもなければ、Rust の中で作らずに起動する(決定の表の (2))。
    let emulated = if matches!(locale.codeset, super::locale::Codeset::Other(_)) {
        Err(super::locale::NeedTool)
    } else {
        tools::run(tool, &mut locale, tool.name(), &[arg])
    };
    match emulated {
        Ok(run) => {
            let status = match shell.tool_write(2, &run.stderr) {
                ToolWrite::Signal(signal) => 128 + signal,
                ToolWrite::Done | ToolWrite::Failed(_) => run.status,
            };
            Ok((status, run.stdout, false))
        }
        Err(_) => {
            let (status, stdout) =
                launch_captured(shell, line, &[tool.name().to_vec(), arg.to_vec()], None)?;
            Ok((status, stdout, true))
        }
    }
}

/// コマンド置換の中の道具を起動して待つ: 終了値と stdout。
// `implement_agent/state.rs` の `launch_captured` の写し(1 か所へまとめるのは #582)。
pub fn launch_captured(
    shell: &mut Shell,
    line: u32,
    argv: &[Vec<u8>],
    stdin: Option<std::os::fd::BorrowedFd<'_>>,
) -> Flow<(i32, Vec<u8>)> {
    let started = launch::start(
        shell,
        &launch::Command {
            name: argv.first().map(Vec::as_slice).unwrap_or_default(),
            argv,
            line,
            temporary: &[],
            stdout: os::ChildOut::Pipe,
            stderr: os::ChildErr::Inherit,
            stdin,
        },
    );
    let done = launch::wait(shell, started, launch::Kind::Comsub)?;
    Ok((done.code().unwrap_or(1), done.stdout))
}

/// 373・374 行の道具の 1 回分。
// `implement_agent/state.rs` の `run_tool` の写し(1 か所へまとめるのは #582)。
fn run_tool(shell: &mut Shell, tool: Tool, site: Site) -> Flow<Vec<u8>> {
    let log_file = shell.world.args.log_file.clone();
    let point = match tool {
        Tool::Dirname => Point::Dirname,
        Tool::Basename => Point::Basename,
    };
    let (status, stdout, launched) = path_tool(shell, tool, site.line, &log_file)?;
    shell.stop_point(point, launched)?;
    let value = comsub_value(shell, site.line, stdout);
    if status != 0 {
        return Err(shell.fail(status, site.line));
    }
    Ok(value)
}

/// `$(pwd -P)` の値。失敗なら bash の文を出して `None`。
// `implement_agent/state.rs` の `pwd_comsub` の写し(1 か所へまとめるのは #582)。
pub fn pwd_comsub(shell: &mut Shell) -> Option<Vec<u8>> {
    let line = shell.world.extra.place_line();
    shell.world.rebuild_environment(line);
    match shell.world.place.pwd_physical() {
        Ok(path) => Some(paths::strip_newlines(path)),
        Err(errno) => {
            shell.getcwd_error(b"pwd", errno);
            None
        }
    }
}

/// 685 行の `real_dir`(`cd` の文は捨てる。`pwd -P` の文は出る)。
// `implement_agent/state.rs` の `real_dir` の写し(1 か所へまとめるのは #582)。
pub fn real_dir(shell: &mut Shell, arg: &[u8]) -> Option<Vec<u8>> {
    shell.world.rebuild_environment(sites::REAL_DIR_LINE);
    let place = &shell.world.place;
    let moved = paths::cd(&place.here, &place.logical, arg);
    let value = paths::captured(&moved);
    if value.is_none()
        && let Some(errno) = paths::pwd_error(&moved)
    {
        shell.getcwd_error(b"pwd", errno);
    }
    value
}

/// 456〜461 行の `TIMEOUT_BIN`: PATH にある、実行できる `timeout`・`gtimeout` の順(無ければ空)。旧版が続けて行う
/// `timeout -k 1 1 true` は実行しない(決定。使えない道具は比較の前提の外)。
// `implement_agent/state.rs` の `timeout_name` の、`--dry-run` の側の写し(1 か所へまとめるのは #582)。
pub fn timeout_name(shell: &Shell) -> &'static [u8] {
    let world = &shell.world;
    let path_list = world.path_value();
    [b"timeout".as_slice(), b"gtimeout"]
        .into_iter()
        .find(|name| paths::has_executable(&world.place.here, name, &path_list, world.home()))
        .unwrap_or(b"")
}

/// GNU の `mkdir -p <path>`(coreutils 9.4 の `mkancesdirs` と `make_dir_parents`)。途中の階層は、umask から
/// 所有者の書き込みと検索を外して作る(u+wx が残る)。最後の階層は今の umask で作り、既にフォルダなら成功。
/// 文は `/dev/null` へ行くので、成否だけを返す。
// `implement_agent/state.rs` の `mkdir_parents` の写し(1 か所へまとめるのは #582)。
pub fn mkdir_parents(shell: &mut Shell, path: &[u8]) -> bool {
    shell.world.rebuild_environment(sites::OUTSIDE_MKDIR.line);
    if path.is_empty() {
        return false;
    }
    if !shell.world.place.here.can_touch(path) {
        return false;
    }
    let name = path.to_vec();
    let umask = os::read_umask();
    // 階層を下る別の値(居るフォルダは変えない)。始めの階層だけ、居るフォルダから開く。
    let mut walk: Option<os::Cwd> = None;
    let mut start = 0usize;
    let mut separator: Option<usize> = None;
    let mut index = 0usize;
    while let Some(&byte) = name.get(index) {
        index += 1;
        let next = name.get(index).copied();
        if next == Some(b'/') {
            if byte != b'/' {
                separator = Some(index);
            }
            continue;
        }
        if byte != b'/' || next.is_none() {
            continue;
        }
        let Some(end) = separator else {
            continue;
        };
        let component = name.get(start..end).unwrap_or_default();
        if component != b"." {
            let mut made = false;
            if component != b".." {
                let at = walk.as_ref().unwrap_or(&shell.world.place.here);
                os::replace_umask(umask & !0o300);
                made = at.mkdir(component, 0o777).is_ok();
                os::replace_umask(umask);
                shell.point("mkdir-gap");
            }
            // 自分で今作った階層へは、リンクを辿らずに下る(coreutils の `SAVEWD_CHDIR_NOFOLLOW`)。もとから在る
            // 階層のリンクは辿る。
            let at = walk.as_ref().unwrap_or(&shell.world.place.here);
            let moved = at.descend(component, !made).map(|next| walk = Some(next));
            if moved.is_err() {
                return false;
            }
        }
        start = index;
    }
    let last = name.get(start..).unwrap_or_default();
    let at = walk.as_ref().unwrap_or(&shell.world.place.here);
    match at.mkdir(last, 0o777) {
        Ok(()) => true,
        Err(error) => {
            error.raw_os_error() != Some(os::errno::ENOENT)
                && at
                    .stat(last, true)
                    .is_ok_and(|stat| stat.kind == os::EntryKind::Directory)
        }
    }
}

/// 370〜381 行。
// `implement_agent/state.rs` の `log_file` の写しに、`ln_out` が配列になる時点を足した(1 か所へまとめるのは #582)。
pub fn log_file(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    // 370 行: PHYS_PWD="$(pwd -P)"。
    shell.world.rebuild_environment(sites::PWD_P.line);
    let Some(phys) = pwd_comsub(shell) else {
        shell.checkpoint()?;
        return Err(shell.fail(1, sites::PWD_P.line));
    };
    shell.checkpoint()?;
    shell.world.extra.set("PHYS_PWD", &phys);
    context.phys_pwd.clone_from(&phys);
    shell.world.extra.set("LOG_DIR", b"");
    shell.world.extra.set("LOG_NAME", b"");
    shell.world.extra.set("LOG_NORM", b"");
    if shell.world.args.log_file.is_empty() {
        return Ok(());
    }
    let dir = run_tool(shell, Tool::Dirname, sites::DIRNAME)?;
    shell.world.extra.set("LOG_DIR", &dir);
    let name = run_tool(shell, Tool::Basename, sites::BASENAME)?;
    shell.world.extra.set("LOG_NAME", &name);
    let absolute = if dir.first() == Some(&b'/') {
        dir
    } else {
        [phys.as_slice(), b"/", &dir].concat()
    };
    let (log_dir, segment) = lex_norm(shell.world.bash_codeset.as_ref().ok(), &absolute);
    // ここから後の子には、`ln_out` は渡らない。
    shell.world.arrays.push("ln_out");
    shell.world.touch("ln_out");
    shell.world.extra.set("LEX", &log_dir);
    shell.world.extra.set("ln_rem", b"");
    if let Some(segment) = segment {
        shell.world.extra.set("ln_seg", &segment);
    }
    let norm = [
        log_dir.strip_suffix(b"/").unwrap_or(&log_dir),
        b"/",
        name.as_slice(),
    ]
    .concat();
    shell.world.extra.set("LOG_DIR", &log_dir);
    shell.world.extra.set("LOG_NORM", &norm);
    context.log_dir.clone_from(&log_dir);
    context.log_name = name;
    context.log_norm.clone_from(&norm);
    shell.checkpoint()?;
    if paths::exists(&norm) || paths::is_link(&norm) {
        return Err(shell.fail_usage(&[
            "--log-file のパスに既にエントリが在る: ".as_bytes(),
            &norm,
            "(--log-file の置き場 '".as_bytes(),
            &log_dir,
            "' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)".as_bytes(),
        ].concat()));
    }
    Ok(())
}
