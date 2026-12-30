//! 一時フォルダ(858〜863 行)・ヘルプ照合(886〜916 行)・疎通プローブ(928〜955 行)・本実行(957〜972 行)。
//!
//! 起動と見張りは `runner`、生出力の節は `output`、`cd` と戻りとヘルプの語の照合は `common_run`(どれも `implement-agent.sh` の
//! Rust 版と共用)。起動する引数の並びは、判定と同じ `state::build_cmd` で作り、起動の直前に判定した並びと照らす。
use super::common_run::{enter, grep, leave, make_unique, text};
use super::judge;
use super::locale::Codeset;
use super::normalize;
use super::output::{self, Files, Wanted};
use super::paths;
use super::record;
use super::runner::{self, Redirect};
use super::shell::{Flow, Point, Shell};
use super::sites::{self, Site};
use super::state;
use super::tools;
use super::{Context, childenv};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::runner_process as process;
use std::time::{Duration, Instant};

/// ヘルプ照合の秒数(`HELP_TIMEOUT`)。
const HELP_TIMEOUT: &[u8] = b"20";
/// `timeout` が TERM から KILL まで待つ時間(`KILL_GRACE`)。
const KILL_GRACE: Duration = Duration::from_secs(5);
/// 疎通プローブの本文。
const PING: &str = "ping と 1 語だけ返答してください。";
/// `mktemp` の既定の型と、その `X` の数。
const TEMPLATE: &[u8] = b"tmp.";
const LETTERS: usize = 10;

/// 928 行から最後まで。
pub fn run(shell: &mut Shell, context: &mut Context) -> Flow<u8> {
    ensure_tmp_dir(shell, context)?;
    probe(shell, context)?;
    real_run(shell, context)?;
    normalize::run(shell, context)
}

// ---- 一時フォルダ ----

/// GNU の `mktemp -d` が型の前に付けるフォルダ: `TMPDIR`(無いか空なら `/tmp`)の末尾の `/` を落とし、`/` を 1 つ挟む。
/// 全部が `/` なら、そのまま使う(`file_name_concat`)。
pub fn temporary_prefix(tmpdir: Option<&[u8]>) -> Vec<u8> {
    let dir = tmpdir.filter(|dir| !dir.is_empty()).unwrap_or(b"/tmp");
    let mut out = match dir.iter().rposition(|b| *b != b'/') {
        Some(last) => {
            let mut out = dir.get(..=last).unwrap_or_default().to_vec();
            out.push(b'/');
            out
        }
        None => dir.to_vec(),
    };
    out.extend_from_slice(TEMPLATE);
    out
}

/// `TMP_DIR` の今の値(EXIT の罠が消す物)。
fn set_tmp_dir(shell: &mut Shell, value: Vec<u8>) {
    shell.world.extra.set("TMP_DIR", &value);
    shell.state_dir = value;
}

/// `ensure_tmp_dir`(858〜863 行)。作った直後に、リンクをたどらずに握る(`Context::folder`)。
fn ensure_tmp_dir(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    if !shell.state_dir.is_empty() {
        return Ok(());
    }
    make_tmp_dir(shell, context)?;
    // 862 行: 実体のパスへ直す。
    let line = sites::TMP_PWD.line;
    shell.world.rebuild_environment(line);
    let made = shell.state_dir.clone();
    let place = &shell.world.place;
    let moved = paths::cd(&place.here, &place.logical, &made);
    let value = paths::captured(&moved);
    if let Some(error) = &moved.error {
        record::cd_error(shell, line, error);
    } else {
        if let Some(errno) = moved.lost {
            shell.getcwd_error(b"cd", errno);
        }
        if value.is_none()
            && let Some(errno) = paths::pwd_error(&moved)
        {
            shell.getcwd_error(b"pwd", errno);
        }
    }
    let ok = value.is_some();
    set_tmp_dir(shell, value.unwrap_or_default());
    shell.after(sites::TMP_PWD, ok, 1)?;
    Ok(())
}

/// 860 行の `mktemp -d`。文を Rust の中で作れない地域設定では、本物を起動する。
// `implement_agent/state.rs` の `make_state_dir` と同じ形(型・失敗の扱い・握ることが違う)。
fn make_tmp_dir(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let site = sites::MKTEMP;
    let shown_line = shell.world.rebuild_environment(site.line);
    let prefix = temporary_prefix(childenv::lookup(&shell.world.imported, "TMPDIR"));
    let template = [prefix.as_slice(), &[b'X'; LETTERS]].concat();
    let mut locale = shell.tool_locale(shown_line, b"mktemp");
    let needs_tool = matches!(locale.codeset, Codeset::Other(_))
        || !locale.strerror_ready()
        || tools::mktemp_error(&mut locale, &template, os::errno::EACCES).is_err();
    let status = if needs_tool {
        let argv = [b"mktemp".to_vec(), b"-d".to_vec()];
        let (status, stdout) = state::launch_captured(shell, shown_line, &argv, None)?;
        let value = state::comsub_value(shell, site.line, stdout);
        hold(shell, context, &value);
        set_tmp_dir(shell, value);
        status
    } else {
        shell.stop_before(Point::MktempBefore);
        match make_unique(shell, &prefix, LETTERS) {
            Ok(name) => {
                hold(shell, context, &name);
                set_tmp_dir(shell, name);
                0
            }
            Err(errno) => {
                if let Ok(pieces) = tools::mktemp_error(&mut locale, &template, errno) {
                    shell.tool_write(2, &pieces);
                }
                1
            }
        }
    };
    shell.stop_only(Point::Mktemp, needs_tool);
    shell.after(site, status == 0, status)?;
    Ok(())
}

/// 作った一時フォルダを握る。握れなければ無いままにし、正規化のファイルを書く所で止まる。
fn hold(shell: &Shell, context: &mut Context, name: &[u8]) {
    if !name.is_empty() {
        context.folder = shell.world.place.here.descend(name, false).ok();
    }
}

// ---- ヘルプ照合 ----

/// 898・909 行: フラグ名と値の両方がヘルプに在るか。
fn help_has(shell: &mut Shell, line: u32, name: &[u8], value: &[u8], path: &[u8]) -> Flow<bool> {
    let [first, second] = sites::help_grep_notices(line);
    Ok(grep(shell, line, name, path, first)? && grep(shell, line, value, path, second)?)
}

/// `run_timeout "$HELP_TIMEOUT" "$BIN" … --help >>"$HELP_OUT" 2>&1 </dev/null` と、時間切れの判定。
// `implement-agent.sh` の同じ所とは、`help_rc` に代入する条件(失敗したときだけ)と、`timed` を通すことが違う。
fn help_run(shell: &mut Shell, site: Site, argv: &[Vec<u8>], path: &[u8]) -> Flow<()> {
    shell.world.extra.set("help_rc", b"0");
    let status = timed(
        shell,
        HELP_TIMEOUT,
        argv,
        &Redirect {
            line: site.line,
            stdout: path,
            append: true,
            stderr: None,
        },
    )?;
    if status != 0 {
        shell
            .world
            .extra
            .set("help_rc", status.to_string().as_bytes());
    }
    if status == 124 {
        let message = text(&[
            b"'",
            &argv.join(&b' '),
            "' が ".as_bytes(),
            HELP_TIMEOUT,
            " 秒以内に応答しない(無応答)".as_bytes(),
        ]);
        return Err(shell.die(7, "probe-timeout", &message));
    }
    Ok(())
}

/// 886〜916 行(既定表のランナーだけ)。
pub fn help_check(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let name = context.ro_tokens.first().cloned().unwrap_or_default();
    let value = context.ro_tokens.last().cloned().unwrap_or_default();
    shell.world.extra.set("RO_NAME", &name);
    shell.world.extra.set("RO_VALUE", &value);
    ensure_tmp_dir(shell, context)?;
    let path = text(&[&shell.state_dir, b"/help.txt"]);
    shell.world.extra.set("HELP_OUT", &path);
    let made = process::open_output(&shell.world.place.here, &path, false);
    if let Err(error) = &made {
        shell.placed()?;
        let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
        let message = text(&[&path, b": ", super::strerror(errno).as_bytes()]);
        shell.builtin_error(sites::HELP_CREATE.line, b"", &message);
    }
    shell.after(sites::HELP_CREATE, made.is_ok(), 1)?;
    drop(made);
    let binary = context.judged.first().cloned().unwrap_or_default();
    let help = b"--help".to_vec();
    help_run(
        shell,
        sites::HELP_RUN,
        &[binary.clone(), help.clone()],
        &path,
    )?;
    shell.world.extra.set("help_found", b"0");
    let mut found = help_has(shell, sites::HELP_GREP.line, &name, &value, &path)?;
    if !found && let Some(sub) = context.judged.get(1) {
        shell.world.extra.set("SUB", sub);
        if sub.first() != Some(&b'-') {
            help_run(
                shell,
                sites::HELP_SUB_RUN,
                &[binary.clone(), sub.clone(), help],
                &path,
            )?;
            found = help_has(shell, sites::HELP_SUB_GREP.line, &name, &value, &path)?;
        }
    }
    if !found {
        let message = text(&[
            b"'",
            &binary,
            "' のヘルプに読み取り専用フラグ '".as_bytes(),
            &name,
            "' と値 '".as_bytes(),
            &value,
            "' が見つからない(仕様変更の可能性。既定表を更新する)".as_bytes(),
        ]);
        return Err(shell.die(5, "no-readonly", &message));
    }
    shell.world.extra.set("help_found", b"1");
    shell.log_line(&text(&[
        "- 読み取り専用フラグ(ヘルプ照合): '".as_bytes(),
        &name,
        "' と値 '".as_bytes(),
        &value,
        "' を確認".as_bytes(),
    ]))
}

// ---- 起動 ----

/// 1 回の起動の、行と入出力。
struct Turn<'a> {
    prompt: &'a [u8],
    seconds: &'a [u8],
    cd: Site,
    run: Site,
    back: Site,
    stdout: &'a [u8],
    stderr: &'a [u8],
}

/// `run_timeout` の後に、道 1 の「時間切れか」を見る置換(494 行)が環境を作り直すことを足す。
fn timed(shell: &mut Shell, seconds: &[u8], argv: &[Vec<u8>], to: &Redirect<'_>) -> Flow<i32> {
    let begun = Instant::now();
    let status = runner::run_timeout(shell, seconds, argv, to)?;
    // 時間切れは、`timeout` が 124 を返したときと、KILL の後の 137 を 124 に読み替えたときの 2 通り。後の方は、
    // 指定の秒数に KILL までの猶予を足した時間が過ぎている。
    let killed = childenv::legal_number(seconds)
        .and_then(|seconds| u64::try_from(seconds).ok())
        .is_some_and(|seconds| begun.elapsed() >= Duration::from_secs(seconds) + KILL_GRACE);
    let looked = matches!(status, 137 | 143) || (status == 124 && killed);
    if looked && shell.run.tool.is_some() {
        shell.world.rebuild_environment(sites::RUN_ELAPSED_LINE);
        if status == 124 {
            shell.world.touch("rt_rc");
        }
    }
    Ok(status)
}

/// `build_cmd` から `cd "$ORIG_PWD"` まで(934〜940・958〜963 行)。終了値を返す。
fn turn(shell: &mut Shell, context: &Context, turn: &Turn<'_>) -> Flow<i32> {
    let argv = state::build_cmd(shell, &context.template, turn.prompt)?;
    // 判定した並びを起動する(安全の性質 1)。同じ関数と同じ値から作るので、入力からは届かない守り。
    if !judge::same_command(&context.judged, &argv, turn.prompt) {
        let message = "起動する引数の並びが、判定した並びと違う".as_bytes();
        return Err(shell.die(20, "internal", message));
    }
    shell.world.extra.set("rc", b"0");
    let origin = shell.world.place.pwd.clone().unwrap_or_default();
    shell.world.extra.set("ORIG_PWD", &origin);
    shell.checkpoint()?;
    let cwd = shell.world.args.cwd.clone();
    let dir = if cwd.is_empty() { b"." } else { cwd.as_slice() };
    let before = enter(shell, turn.cd, dir, "cwd へ移動できない")?;
    let status = timed(
        shell,
        turn.seconds,
        &argv,
        &Redirect {
            line: turn.run.line,
            stdout: turn.stdout,
            append: false,
            stderr: Some(turn.stderr),
        },
    )?;
    if status != 0 {
        shell.world.extra.set("rc", status.to_string().as_bytes());
    }
    leave(shell, turn.back, before)?;
    Ok(status)
}

/// `log_block`。節の `cat` の起動で、環境を作り直す。
pub fn block(shell: &mut Shell, title: &str, path: &[u8]) -> Flow<()> {
    shell.world.rebuild_environment(sites::BLOCK_CAT.line);
    output::log_block(shell, title, path, false)
}

fn probe(shell: &mut Shell, context: &Context) -> Flow<()> {
    let file = |name: &[u8]| text(&[&shell.state_dir, name]);
    let files = Files {
        probe_out: file(b"/probe.txt"),
        probe_err: file(b"/probe.err"),
        raw_out: file(b"/raw.txt"),
        raw_err: file(b"/raw.err"),
    };
    for (name, value) in [
        ("PROBE_OUT", &files.probe_out),
        ("PROBE_ERR", &files.probe_err),
        ("RAW_OUT", &files.raw_out),
        ("RAW_ERR", &files.raw_err),
    ] {
        shell.world.extra.set(name, value);
    }
    shell.outputs = files.clone();
    let args = shell.world.args.clone();
    let status = turn(
        shell,
        context,
        &Turn {
            prompt: PING.as_bytes(),
            seconds: &args.probe_timeout,
            cd: sites::PROBE_CD,
            run: sites::PROBE_RUN,
            back: sites::PROBE_CD_BACK,
            stdout: &files.probe_out,
            stderr: &files.probe_err,
        },
    )?;
    shell.log_model_info(false)?;
    let runner = &args.runner;
    let head = "ランナー '".as_bytes();
    let (code, reason, message) = if status == 124 {
        let message = text(&[
            head,
            runner,
            "' がプローブに ".as_bytes(),
            &args.probe_timeout,
            " 秒以内に応答しない(無応答)".as_bytes(),
        ]);
        (7, "probe-timeout", message)
    } else if status != 0 {
        let tail = format!("' の疎通に失敗(終了コード {status})");
        (6, "probe-failed", text(&[head, runner, tail.as_bytes()]))
    } else if !output::has_content(shell, &files.probe_out) {
        let tail = "' の疎通で出力が空だった".as_bytes();
        (6, "probe-failed", text(&[head, runner, tail]))
    } else {
        return shell.log_line("- 疎通プローブ: OK".as_bytes());
    };
    block(shell, "プローブ標準エラー", &files.probe_err)?;
    Err(shell.die(code, reason, &message))
}

/// 957〜972 行。終了値 0 なら、出力が空でも正規化へ進む。
fn real_run(shell: &mut Shell, context: &Context) -> Flow<()> {
    let args = shell.world.args.clone();
    let files = shell.outputs.clone();
    let prompt = shell
        .world
        .extra
        .get("PROMPT_TEXT")
        .unwrap_or_default()
        .to_vec();
    let status = turn(
        shell,
        context,
        &Turn {
            prompt: &prompt,
            seconds: &args.run_timeout,
            cd: sites::RUN_CD,
            run: sites::RUN_RUN,
            back: sites::RUN_CD_BACK,
            stdout: &files.raw_out,
            stderr: &files.raw_err,
        },
    )?;
    block(shell, "生出力", &files.raw_out)?;
    if status == 0 {
        return Ok(());
    }
    let (code, reason, tail) = if status == 124 {
        let tail = text(&[
            "' が本実行で ".as_bytes(),
            &args.run_timeout,
            " 秒以内に完了しない".as_bytes(),
        ]);
        (9, "run-timeout", tail)
    } else {
        let tail = format!("' の実行が失敗(終了コード {status})");
        (8, "run-failed", tail.into_bytes())
    };
    block(shell, "標準エラー", &files.raw_err)?;
    let message = text(&["ランナー '".as_bytes(), &args.runner, &tail]);
    Err(shell.die(code, reason, &message))
}

/// `probe_read` が `local` にする名前。
const PROBE_LOCALS: [&str; 4] = ["re", "f", "label", "n"];

/// `probe_read` が、1 行でも読もうとするか(`IFS= read` は、その場で環境を作り直す)。
fn read_happens(shell: &Shell) -> bool {
    let here = &shell.world.place.here;
    [&shell.outputs.probe_err, &shell.outputs.probe_out]
        .into_iter()
        .any(|path| {
            !path.is_empty()
                && here
                    .stat(path, true)
                    .is_ok_and(|stat| stat.kind == os::EntryKind::File)
                && here.access(path, os::Access::Read)
        })
}

/// モデルと版の行に出す値(`log_model_info` 240〜253 行)。プローブの出力から読む形を持つのは `codex` だけ(402〜417 行)。
/// ほかのランナーでは、ファイルを読まない。
pub fn model_line(shell: &mut Shell, wanted: Wanted) -> Option<Vec<u8>> {
    let line = match wanted {
        Wanted::Model => sites::MODEL_PROBE.line,
        Wanted::Version => sites::VERSION_PROBE.line,
    };
    shell.world.rebuild_environment(line);
    let reads = shell.world.args.runner == b"codex";
    let found = if reads {
        // 読む間は環境を作り直し続けるので、読んだ後に残るのは、読めた値の代入だけ。
        if read_happens(shell) {
            shell.world.extra.renew(line);
        }
        let found = output::probe_read(shell, wanted);
        if found.is_none() && read_happens(shell) {
            shell.world.extra.renew(line);
        }
        found
    } else {
        shell.world.extra.set("PR_VAL", b"");
        shell.world.extra.set("PR_SRC", b"");
        None
    };
    // 213 行の `local LC_ALL=C` を、関数を抜ける所(呼び出しの行)で戻すときに、bash は、中で変わった名前(`PR_VAL` など)が
    // あれば環境を作り直す。`local` にした名前を受け継いでいるときも同じ。`line` と `LC_ALL` は、変わったまま残る。
    shell.world.rebuild_environment(line);
    if PROBE_LOCALS
        .iter()
        .any(|name| shell.world.extra.is_inherited(name))
    {
        shell.world.extra.renew(line);
    }
    shell.world.touch("line");
    shell.world.touch("LC_ALL");
    let (value, source) = found?;
    let open = match wanted {
        Wanted::Model => "(ランナー既定。",
        Wanted::Version => "(",
    };
    Some(text(&[
        &value,
        open.as_bytes(),
        source.as_bytes(),
        "から読んだ)".as_bytes(),
    ]))
}
