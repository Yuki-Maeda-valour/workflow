//! プロンプトの組み立てと長さの判定(817〜856 行)。
use super::Context;
use super::bash_text::{BashText, Status};
use super::common_state;
use super::locale::{Codeset, NeedTool, ToolLocale};
use super::quoting;
use super::shell::{Flow, Point, Shell, ToolWrite};
use super::sites;
use super::state;
use super::wide;
use dev_workflow_platform::implement_agent as os;
use std::io::Write;
use std::os::fd::AsFd;
use std::os::unix::fs::PermissionsExt;

/// 返答の書式の指示(旧版の 105〜108 行。バイト列そのもの)。
const SCHEMA: &[u8] = include_bytes!("schema.txt");
/// `MAX_PROMPT_BYTES`。
const MAX_PROMPT_BYTES: usize = 100_000;
/// 末尾の窓に足す文字数(826 行)。
const WINDOW: usize = 4096;
/// 1 字の長さの上限(バイト)。
const LONGEST: usize = 6;

/// `SCHEMA_BLOCK`(コマンド置換なので、末尾の改行は無い)。
pub fn schema_block() -> &'static [u8] {
    SCHEMA.strip_suffix(b"\n").unwrap_or(SCHEMA)
}

/// 組み立てたプロンプトと、その途中の変数。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Assembled {
    pub prompt: Vec<u8>,
    pub note: &'static str,
    /// `sb_win_len`。
    pub window: usize,
    /// `sb_off`(本文が窓より短ければ、決まらない)。
    pub offset: Option<usize>,
    /// `sb_head`。
    pub head: Vec<u8>,
    /// `sb_win`(末尾の空白を削った後)。
    pub tail: Vec<u8>,
}

/// 826〜850 行: ① 末尾の既存ブロックを除き、② 対象の一覧を足し、③ 書式の指示を最後に 1 回付ける。
/// どの手順も、入力の長さに比例する時間で終わる。
pub fn assemble(text: &BashText, input: &[u8], targets: &[Vec<u8>]) -> Assembled {
    let schema = schema_block();
    let window = text.count_characters(schema) + WINDOW;
    let length = text.count_characters(input);
    let offset = length.checked_sub(window);
    let (head, tail) = input.split_at(characters(text, input, offset.unwrap_or(0)));
    let tail = trim_end(text, tail);
    // `case` の照合も `${sb_win%…}` も、両方を字の並びに直せたときだけ、直した値を使う。
    let known = wide::rearranged(text, schema).is_some();
    let window_text = wide::rearranged(text, &tail).filter(|_| known);
    let (mut prompt, note) = match window_text.as_ref().unwrap_or(&tail).strip_suffix(schema) {
        Some(rest) => (
            [head, rest].concat(),
            "入力末尾の既存ブロックを除去して付与",
        ),
        None => (input.to_vec(), "付与"),
    };
    if !targets.is_empty() {
        prompt.extend_from_slice("\n\n## レビュー対象(このパスだけを読む)".as_bytes());
        for target in targets {
            prompt.extend_from_slice(b"\n- ");
            prompt.extend_from_slice(target);
        }
    }
    prompt.extend_from_slice(b"\n\n");
    prompt.extend_from_slice(schema);
    Assembled {
        prompt,
        note,
        window,
        offset,
        head: head.to_vec(),
        tail,
    }
}

/// 先頭の `count` 文字のバイト数。
fn characters(text: &BashText, value: &[u8], count: usize) -> usize {
    let mut index = 0usize;
    for _ in 0..count {
        let rest = value.get(index..).unwrap_or_default();
        index += text.character(rest).length;
    }
    index
}

/// 832 行: 末尾の空白を 1 文字ずつ削る。前に不正なバイトがあっても、末尾のバイト列が空白の字なら削る。
/// 1 文字でも削れば、残りは字の並びに直した値になる(`wide::rearranged`)。直すのは 1 回でよい(直した値を
/// もう一度直しても変わらない)。
fn trim_end(text: &BashText, value: &[u8]) -> Vec<u8> {
    let changed = wide::rearranged(text, value);
    let whole = changed.as_deref().unwrap_or(value);
    let mut rest = whole;
    while let Some(shorter) = trim_one(text, rest) {
        rest = shorter;
    }
    if rest.len() == whole.len() {
        value.to_vec()
    } else {
        rest.to_vec()
    }
}

fn trim_one<'a>(text: &BashText, value: &'a [u8]) -> Option<&'a [u8]> {
    (1..=LONGEST.min(value.len())).rev().find_map(|length| {
        let (rest, last) = value.split_at(value.len() - length);
        let step = text.step(last);
        (step.length == length && step.status == Status::Valid && text.step_is_space(last, &step))
            .then_some(rest)
    })
}

/// `cat: <パス>: <strerror>`(GNU の `error` が 1 回ずつ書く単位)。
pub fn cat_error(
    locale: &mut ToolLocale,
    path: &[u8],
    errno: i32,
) -> Result<Vec<Vec<u8>>, NeedTool> {
    if matches!(locale.codeset, Codeset::Other(_)) {
        return Err(NeedTool);
    }
    let reason = locale.strerror(errno)?;
    Ok(vec![
        b"cat: ".to_vec(),
        quoting::quotef(path, &locale.codeset),
        [b": ".as_slice(), &reason].concat(),
        b"\n".to_vec(),
    ])
}

/// `cat <ファイル>` の中身と、失敗の番号(読めた所までは中身に入る)。
/// 割り込まれたら、終わりの信号だけを見てやり直す(罠は、旧版の子が終わった後の命令の区切りで走る)。
pub(super) fn read_all(shell: &mut Shell, file: &[u8]) -> Flow<(Vec<u8>, Option<i32>)> {
    let number = |error: std::io::Error| error.raw_os_error().unwrap_or(os::errno::EIO);
    let mut data = Vec::new();
    // FIFO なら書き手を待つ。
    let fd = loop {
        shell.quit()?;
        match shell.world.place.here.open_read(file) {
            Ok(fd) => break fd,
            Err(error) => match number(error) {
                os::errno::EINTR => {}
                errno => return Ok((data, Some(errno))),
            },
        }
    };
    let mut input = os::InputReader::new(fd.as_fd());
    let mut buffer = vec![0u8; 65536];
    loop {
        match input.read_once(&mut buffer) {
            Ok(0) => return Ok((data, None)),
            Ok(count) => data.extend_from_slice(buffer.get(..count).unwrap_or_default()),
            Err(error) => match number(error) {
                os::errno::EINTR => shell.quit()?,
                errno => return Ok((data, Some(errno))),
            },
        }
    }
}

/// 817 行: `PROMPT_TEXT="$(cat "$PROMPT_FILE")"`。文を Rust の中で作れないときだけ、`cat` を起動する。
fn read_prompt(shell: &mut Shell) -> Flow<Vec<u8>> {
    let site = sites::PROMPT_TEXT;
    let file = shell.world.args.prompt_file.clone();
    shell.world.rebuild_environment(site.line);
    shell.stop_before(Point::CatBefore);
    let (mut data, failed) = read_all(shell, &file)?;
    shell.placed()?;
    let mut status = 0;
    let mut launched = false;
    if let Some(errno) = failed {
        let mut locale = shell.tool_locale(site.line, b"cat");
        match cat_error(&mut locale, &file, errno) {
            Ok(pieces) => {
                status = match shell.tool_write(2, &pieces) {
                    ToolWrite::Signal(signal) => 128 + signal,
                    ToolWrite::Done | ToolWrite::Failed(_) => 1,
                };
            }
            Err(NeedTool) => {
                launched = true;
                let argv = [b"cat".to_vec(), file];
                (status, data) = common_state::launch_captured(shell, site.line, &argv, None)?;
            }
        }
    }
    shell.stop_only(Point::Cat, launched);
    shell.quit()?;
    let value = common_state::comsub_value(shell, site.line, data);
    shell.world.extra.set("PROMPT_TEXT", &value);
    shell.after(site, status == 0, status)?;
    Ok(value)
}

/// 検査専用: 853 行で `wc` へ渡す本文を書く。
fn write_out(context: &Context, prompt: &[u8]) {
    let Some(path) = &context.prompt_out else {
        return;
    };
    let written = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .open(path)
        .and_then(|mut file| {
            // umask に依らず、比較器が読めるようにする(FIFO などで失敗しても書く)。
            let _ = file.set_permissions(std::fs::Permissions::from_mode(0o600));
            file.write_all(prompt)
        });
    // 書けなければ、比較器が本文の違いとして見つける。
    drop(written);
}

/// 817〜856 行。
pub fn run(shell: &mut Shell, context: &Context) -> Flow<()> {
    let input = read_prompt(shell)?;
    let targets = shell.world.args.targets.clone();
    let made = assemble(state::bash_text(shell)?, &input, &targets);
    let extra = &mut shell.world.extra;
    extra.set("SCHEMA_NOTE", made.note.as_bytes());
    extra.set("sb_win_len", made.window.to_string().as_bytes());
    if let Some(offset) = made.offset {
        extra.set("sb_off", offset.to_string().as_bytes());
    }
    extra.set("sb_win", &made.tail);
    extra.set("sb_head", &made.head);
    if let Some(last) = targets.last() {
        extra.set("t", last);
    }
    extra.set("PROMPT_TEXT", &made.prompt);
    shell.log_line(format!("- スキーマ指示: {}", made.note).as_bytes())?;
    // 853 行。
    shell.world.rebuild_environment(sites::PROMPT_BYTES.line);
    shell.stop_before(Point::WcBefore);
    shell.stop_only(Point::Wc, false);
    write_out(context, &made.prompt);
    let bytes = made.prompt.len();
    shell
        .world
        .extra
        .set("PROMPT_BYTES", bytes.to_string().as_bytes());
    shell.checkpoint()?;
    if bytes > MAX_PROMPT_BYTES {
        return Err(shell.die(
            12,
            "prompt-too-large",
            format!("プロンプトが {bytes} バイトで上限 {MAX_PROMPT_BYTES} を超える(argv 1 個の上限 128KiB)。diff を直接貼らずパスで渡す").as_bytes(),
        ));
    }
    Ok(())
}
