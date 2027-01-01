//! `jq` の道(1074〜1161 行)と、`jq` での形の確かめ(1180 行)。
//!
//! `jq` は、旧版と同じ引数・環境・標準の 3 つの fd・順番で、前面の子として起動する。7・8・9 番には、旧版と同じく、ログと元の
//! 標準エラー・標準出力を置く。起動は `launch` の 1 か所だけ。`awk` の 2 つの処理は、起動せずに Rust の中で行う。
use super::super::common_sites::notice;
use super::super::execute;
use super::super::output::{self, End};
use super::super::paths;
use super::super::runner::{self, Mode};
use super::super::shell::{Flow, Point, Shell};
use super::super::sites::{self, Notice, Site};
use super::super::stdio::{LOG_FD, RUN_ERR_FD};
use super::{NORMALIZED, Room, VERDICT, read_all, redirect_error, write_all};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::review_agent as review_os;
use dev_workflow_platform::runner_process::{self as process, Orphan};
use std::os::fd::{AsFd, OwnedFd};

const PICKED: &[u8] = b"picked.json";
const ERRORS: &[u8] = b"jq.err";
const INNER: &[u8] = b"inner.txt";
/// 名前を数えるための、生出力の写し(1125 行の `tr`)。
const NAMES: &[u8] = b"names.txt";

/// 写像(1074〜1092 行の `JQ_MAP` の値)。
pub const MAP: &str = r#"
def names($w): split($w) as $p | reduce range(1; $p | length) as $i (0;
  if ($p[$i - 1] | test("(?:\"|\\\\u0022)\\z")) and ($p[$i] | test("\\A\\\\*(?:\"|u0022)(?:[ \t\r\n]|\\\\+(?:[nrt]|u00(?:20|09|0[aAdD])))*(?::|\\\\+u003[aA])")) then . + 1 else . end);
def size: names("verdict") + names("issues")
  + ([split("\\u00")[1:][] | select(test("\\A(?:3[0-9]|4[1-9a-fA-F]|5[0-9aAcC]|6[1-9a-fA-F]|7[0-9aA])"))] | length);
if ($raw | size) > (map(tojson | size) | add) then error("size") else . end
| if ([.. | objects | select(has("verdict") or has("issues"))] | length) > length then error("nest") else . end
| map((.verdict | tostring | ascii_upcase) as $verdict
  | (if .issues == null then [] else .issues end) as $issues
  | if ($verdict == "APPROVED" or $verdict == "CHANGES_REQUESTED")
      and ($issues | type) == "array" and all($issues[]; type == "object") then . else error("shape") end
  | { verdict: $verdict, issues: [ $issues[] |
     { file: ((.file // .path // "") | tostring), line: (.line? // null),
       category: ((.category // "") | tostring), severity: ((.severity // "minor") | tostring),
       description: ((.description // .issue // "") | tostring),
       suggestion: ((.suggestion // .fix // "") | tostring) } ] })
| . as $all | if all(.[]; . == $all[0]) then .[0] else error("differ") end
"#;
/// `verdict` か `issues` を持つ物だけの配列にする(1118 行)。
pub const PICK: &str =
    r#"map(select(type == "object" and (has("verdict") or has("issues")))) | select(length > 0)"#;
/// 元の verdict(1123 行)。
pub const ORIGINAL: &str = r#"(.[0].verdict? // "") | tostring"#;
/// 封筒の中の文字列(1136 行)。
pub const OPEN: &str = r#"map(select(type == "object" and (has("result") or has("response") or has("output") or has("text") or has("message") or has("content")))) | first // {} | (.result // .response // .output // .text // .message // .content // empty)"#;
/// 形の確かめ(1180 行)。
pub const SHAPE: &str =
    r#"type == "object" and (.verdict | type) == "string" and (.issues | type) == "array""#;

/// 入力(標準入力か、`awk` の引数のファイル)。
#[derive(Clone, Copy)]
enum Input {
    /// ランナーの生出力。
    Raw,
    /// 正規化で作ったファイル。
    Made(&'static [u8]),
}

/// 標準出力。
enum Output {
    Made(&'static [u8]),
    Null,
}

/// 標準エラー。
#[derive(Clone, Copy, PartialEq, Eq)]
enum Errors {
    /// `2>>"$TMP_DIR/jq.err"`。
    Kept,
    /// `2>/dev/null`。
    Null,
}

/// 1 回の起動。
struct Call {
    site: Site,
    notice: Notice,
    arguments: &'static [&'static str],
    /// `arguments` の後ろにパスを付ける、正規化で作ったファイル。
    last: Option<&'static [u8]>,
    input: Input,
    output: Output,
    errors: Errors,
}

const PICK_NOTICE: Notice = notice(
    sites::JQ_FUNCTION,
    br#"jq -s 'map(select(type == "object" and (has("verdict") or has("issues")))) | select(length > 0)' < "$1" > "$TMP_DIR/picked.json" 2>> "$TMP_DIR/jq.err""#,
);
const VERDICT_NOTICE: Notice = notice(
    sites::JQ_FUNCTION,
    br#"jq -r '(.[0].verdict? // "") | tostring' < "$TMP_DIR/picked.json" > "$TMP_DIR/raw_verdict.txt" 2> /dev/null"#,
);
const MAP_NOTICE: Notice = notice(
    sites::JQ_FUNCTION,
    br#"jq "$JQ_MAP" --rawfile raw "$TMP_DIR/names.txt" < "$TMP_DIR/picked.json" > "$NORM_OUT" 2>> "$TMP_DIR/jq.err""#,
);
const OPEN_NOTICE: Notice = notice(
    sites::JQ_NORMALIZE_FUNCTION,
    br#"jq -r -s 'map(select(type == "object" and (has("result") or has("response") or has("output") or has("text") or has("message") or has("content")))) | first // {} | (.result // .response // .output // .text // .message // .content // empty)' < "$RAW_OUT" > "$jq_inner" 2> /dev/null"#,
);
const SHAPE_NOTICE: Notice = notice(
    sites::SHAPE_FUNCTION,
    br#"jq -e 'type == "object" and (.verdict | type) == "string" and (.issues | type) == "array"' > /dev/null 2>&1 < "$NORM_OUT""#,
);

/// 1 回の `normalize_with_jq` の間の状態。
#[derive(Default)]
struct Tool {
    /// 最初の起動で見つけたパス(bash のハッシュ表)。
    path: Option<Vec<u8>>,
}

impl Tool {
    /// 起動するパス。相対のパスは覚えずに、毎回探す。
    fn find(&mut self, shell: &Shell) -> Option<Vec<u8>> {
        if self.path.is_some() {
            return self.path.clone();
        }
        let world = &shell.world;
        let found =
            paths::search_noting_dot(&world.place.here, b"jq", &world.path_value(), world.home());
        let (path, dot) = found?;
        if !dot && paths::is_absolute(&path) {
            self.path = Some(path.clone());
        }
        Some(path)
    }
}

/// `normalize_with_jq`(1132〜1152 行)。`normalized.json` を書けたか。
pub fn normalize(shell: &mut Shell, room: &mut Room<'_>) -> Flow<bool> {
    let mut tool = Tool::default();
    if convert(shell, room, &mut tool)? {
        return Ok(true);
    }
    if room.has_content(shell, ERRORS)? {
        // 1158 行。止まる理由(終了値 10)は、呼び出し側が書く。
        let path = room.path(ERRORS);
        shell.world.extra.set("rc", b"1");
        execute::block(shell, "jq のエラー出力", &path)?;
    }
    Ok(false)
}

fn convert(shell: &mut Shell, room: &mut Room<'_>, tool: &mut Tool) -> Flow<bool> {
    if pick(shell, room, tool, Input::Raw)? {
        return Ok(true);
    }
    // 封筒(`.result` など)の文字列を取り出して再挑戦。
    let inner = room.path(INNER);
    shell.world.extra.set("jq_inner", &inner);
    let opened = run(
        shell,
        room,
        tool,
        &Call {
            site: sites::JQ_INNER,
            notice: OPEN_NOTICE,
            arguments: &["-r", "-s", OPEN],
            last: None,
            input: Input::Raw,
            output: Output::Made(INNER),
            errors: Errors::Null,
        },
    )?;
    if opened
        && room.has_content(shell, INNER)?
        && extract(
            shell,
            room,
            Input::Made(INNER),
            b"inner.json.defence",
            b"inner.json",
        )?
        && pick(shell, room, tool, Input::Made(b"inner.json"))?
    {
        return Ok(true);
    }
    // 生テキストからフェンス除去 + ブロック抽出。
    if extract(shell, room, Input::Raw, b"raw.json.defence", b"raw.json")?
        && pick(shell, room, tool, Input::Made(b"raw.json"))?
    {
        return Ok(true);
    }
    Ok(false)
}

/// `jq_pick_and_map`(1116〜1130 行)。
fn pick(shell: &mut Shell, room: &mut Room<'_>, tool: &mut Tool, input: Input) -> Flow<bool> {
    let picked = run(
        shell,
        room,
        tool,
        &Call {
            site: sites::JQ_PICK,
            notice: PICK_NOTICE,
            arguments: &["-s", PICK],
            last: None,
            input,
            output: Output::Made(PICKED),
            errors: Errors::Kept,
        },
    )?;
    if !picked || !room.has_content(shell, PICKED)? {
        return Ok(false);
    }
    let written = run(
        shell,
        room,
        tool,
        &Call {
            site: sites::JQ_VERDICT,
            notice: VERDICT_NOTICE,
            arguments: &["-r", ORIGINAL],
            last: None,
            input: Input::Made(PICKED),
            output: Output::Made(VERDICT),
            errors: Errors::Null,
        },
    )?;
    if !written {
        // `|| : >"$TMP_DIR/raw_verdict.txt"`。書けなくても止まらない。
        if let Err(refusal) = room.create(shell, VERDICT, false)? {
            let path = room.path(VERDICT);
            redirect_error(shell, sites::JQ_VERDICT.line, &path, refusal.errno());
        }
        shell.checkpoint()?;
    }
    // 旧版の `tr` は副シェルの中なので、親の環境は作り直さない。
    if !step(shell, room, Input::Raw, NAMES, countable)? {
        return Ok(false);
    }
    let mapped = run(
        shell,
        room,
        tool,
        &Call {
            site: sites::JQ_MAP,
            notice: MAP_NOTICE,
            arguments: &[MAP, "--rawfile", "raw"],
            last: Some(NAMES),
            input: Input::Made(PICKED),
            output: Output::Made(NORMALIZED),
            errors: Errors::Kept,
        },
    )?;
    Ok(mapped && room.has_content(shell, NORMALIZED)?)
}

/// 1180 行。
pub fn shape_ok(shell: &mut Shell, room: &mut Room<'_>) -> Flow<bool> {
    // `python3` で正規化した後に消えていれば、`jq` を探すのは、ここが初めて。ほかは、覚えたパスと同じ物が見つかる。
    let mut tool = Tool::default();
    run(
        shell,
        room,
        &mut tool,
        &Call {
            site: sites::SHAPE_JQ,
            notice: SHAPE_NOTICE,
            arguments: &["-e", SHAPE],
            last: None,
            input: Input::Made(NORMALIZED),
            output: Output::Null,
            errors: Errors::Null,
        },
    )
}

/// 入力を開く。無ければ失敗の番号。
fn open_input(shell: &mut Shell, room: &Room<'_>, input: Input) -> Flow<Result<OwnedFd, i32>> {
    match input {
        Input::Made(name) => room.reopen(shell, name),
        Input::Raw => {
            // 一時フォルダごと替えられていれば、ここで止まる(替わった先に生出力が無ければ、下で開けない)。
            room.place(shell, PICKED)?;
            let opened = process::open_now(&shell.world.place.here, &room.raw);
            shell.placed()?;
            Ok(opened.map_err(|error| super::number(&error)))
        }
    }
}

fn null() -> Result<OwnedFd, i32> {
    std::fs::OpenOptions::new()
        .write(true)
        .open("/dev/null")
        .map(OwnedFd::from)
        .map_err(|error| super::number(&error))
}

/// `jq` の 1 命令。成功(終了値 0)かを返す。リダイレクトは、入力・出力・標準エラーの順に開く。
fn run(shell: &mut Shell, room: &mut Room<'_>, tool: &mut Tool, call: &Call) -> Flow<bool> {
    shell.stop_point(Point::Jq, false)?;
    let refused = |shell: &mut Shell, path: &[u8], errno: i32| {
        if !matches!(call.output, Output::Null) {
            redirect_error(shell, call.site.line, path, errno);
        }
        shell.checkpoint().map(|()| false)
    };
    let input = match open_input(shell, room, call.input)? {
        Ok(input) => input,
        Err(errno) => {
            let path = match call.input {
                Input::Raw => room.raw.clone(),
                Input::Made(name) => room.path(name),
            };
            return refused(shell, &path, errno);
        }
    };
    let output = match call.output {
        Output::Null => null(),
        Output::Made(name) => match room.create(shell, name, false)? {
            Ok(output) => Ok(output),
            Err(refusal) => return refused(shell, &room.path(name), refusal.errno()),
        },
    };
    let errors = match call.errors {
        Errors::Null => null(),
        Errors::Kept => match room.create(shell, ERRORS, true)? {
            Ok(errors) => Ok(errors),
            Err(refusal) => return refused(shell, &room.path(ERRORS), refusal.errno()),
        },
    };
    let (output, errors) = match (output, errors) {
        (Ok(output), Ok(errors)) => (output, errors),
        (Err(errno), _) | (_, Err(errno)) => return refused(shell, b"/dev/null", errno),
    };
    let last = match call.last {
        Some(name) => {
            room.has_content(shell, name)?;
            Some(room.path(name))
        }
        None => None,
    };
    let pid = launch(shell, tool, call, last, [&input, &output, &errors])?;
    drop((input, output, errors));
    let status = runner::wait_foreground(shell, pid)?;
    shell.run.last = Some(call.notice.command);
    let command = shell.run.before_trap.unwrap_or(call.notice.command);
    runner::notify_waited(shell, call.notice.line, &status, command);
    shell.after_foreground(status.signal() == Some(os::SIGINT))?;
    let ok = status.code() == Some(0);
    if ok {
        shell.run.last = None;
    }
    Ok(ok)
}

/// `jq` を起動する(起動はここだけ)。起動の失敗の文は、旧版の子と同じく、替えた後の標準エラーへ出る。
fn launch(
    shell: &mut Shell,
    tool: &mut Tool,
    call: &Call,
    last: Option<Vec<u8>>,
    stdio: [&OwnedFd; 3],
) -> Flow<i32> {
    let path = tool.find(shell);
    let argv: Vec<Vec<u8>> = std::iter::once("jq")
        .chain(call.arguments.iter().copied())
        .map(|word| word.as_bytes().to_vec())
        .chain(last)
        .collect();
    let mode = Mode {
        line: call.site.line,
        shown_line: shell.world.rebuild_environment(call.site.line),
        leader: false,
        ignore_keys: false,
        background: false,
        quiet: false,
    };
    // 7 番はログ、8 番は元の標準エラー、9 番は元の標準出力。
    let saved = [LOG_FD, 2, 1].map(|fd| shell.io.raw(fd).and_then(|fd| review_os::raise(fd).ok()));
    let [_, _, errors] = stdio;
    shell.io.attach_run_err(errors.try_clone().ok());
    shell.err_fd = RUN_ERR_FD;
    let mut start = || {
        let stdio = stdio.map(|fd| Some(fd.as_fd()));
        runner::start(shell, path.as_deref(), &argv, stdio, &mode)
    };
    let started = match &saved {
        [Some(log), Some(errors), Some(output)] => {
            review_os::with_saved([log.as_fd(), errors.as_fd(), output.as_fd()], &mut start)
                .unwrap_or_else(|_| start())
        }
        // 標準の入出力の書き先が無い単体テストだけ。
        _ => start(),
    };
    shell.err_fd = 2;
    shell.io.attach_run_err(None);
    started
}

// ---- `awk` の 2 つの処理 ----

/// `extract_json_block`(1094〜1114 行)。文は出さない(呼び出しが `2>/dev/null` の中)。取り出せたかを返す。
fn extract(
    shell: &mut Shell,
    room: &mut Room<'_>,
    input: Input,
    unfenced: &'static [u8],
    block: &'static [u8],
) -> Flow<bool> {
    // 1 つ目の `awk` はパイプの中なので、親の環境は作り直さない。
    step(shell, room, input, unfenced, drop_fences)?;
    shell.world.rebuild_environment(sites::AWK_BLOCK_LINE);
    step(shell, room, Input::Made(unfenced), block, first_block)?;
    room.has_content(shell, block)
}

/// `awk '…' <入力> ><出力>`。出力を開けなければ何もしない。入力を読めなければ、読めた所までを処理する。全部できたかを返す。
fn step(
    shell: &mut Shell,
    room: &mut Room<'_>,
    input: Input,
    name: &[u8],
    work: fn(&[u8]) -> Vec<u8>,
) -> Flow<bool> {
    let Ok(output) = room.create(shell, name, false)? else {
        return shell.checkpoint().map(|()| false);
    };
    let mut whole = true;
    let mut data = Vec::new();
    match input {
        Input::Raw => {
            let raw = room.raw.clone();
            let end = output::take(shell, &raw, None, Orphan::Dies, &mut |piece| {
                data.extend_from_slice(piece);
                true
            })?;
            if !matches!(end, End::Done) {
                return shell.checkpoint().map(|()| false);
            }
        }
        Input::Made(name) => match room.reopen(shell, name)? {
            Ok(file) => {
                data = match read_all(&file) {
                    Ok(data) => data,
                    Err((data, _)) => {
                        whole = false;
                        data
                    }
                };
            }
            Err(_) => return shell.checkpoint().map(|()| false),
        },
    }
    whole &= write_all(&output, &work(&data));
    shell.checkpoint().map(|()| whole)
}

/// 行(`awk` の記録。最後の改行の後が空なら、行に数えない)。
fn records(data: &[u8]) -> impl Iterator<Item = &[u8]> {
    data.split_inclusive(|b| *b == b'\n')
        .map(|line| line.strip_suffix(b"\n").unwrap_or(line))
}

/// `tr '\000\200-\377' '?'`(1125 行。バイトごと)。
pub fn countable(data: &[u8]) -> Vec<u8> {
    data.iter()
        .map(|b| if matches!(b, 1..=0x7f) { *b } else { b'?' })
        .collect()
}

/// ``tr '\000' '\001' | awk '/^[[:space:]]*```/ { print "`"; next } { print }'``。
pub fn drop_fences(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(data.len() + 1);
    for line in records(data) {
        let blank = |b: &u8| matches!(b, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r');
        let start = line.iter().position(|b| !blank(b)).unwrap_or(line.len());
        if line
            .get(start..)
            .is_some_and(|rest| rest.starts_with(b"```"))
        {
            out.extend_from_slice(b"`\n");
            continue;
        }
        out.extend(line.iter().map(|b| if *b == 0 { 1 } else { *b }));
        out.push(b'\n');
    }
    out
}

/// 最初の平衡した `{...}`(1098〜1112 行)。始まる前の `}` も数える。
pub fn first_block(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut depth = 0i64;
    let mut started = false;
    for line in records(data) {
        for &c in line {
            if c == b'{' {
                depth += 1;
                started = true;
            }
            if started {
                out.push(c);
            }
            if c == b'}' {
                depth -= 1;
                if depth <= 0 && started {
                    out.push(b'\n');
                    return out;
                }
            }
        }
        if started {
            out.push(b'\n');
        }
    }
    out
}
