//! ヘルプ照合(937〜964 行)・疎通プローブ(975〜1018 行)・本実行と結果(1020〜1054 行)。
use super::judge;
use super::launch;
use super::locale::{Codeset, NeedTool, ToolLocale};
use super::output::{self, Cat, End, Wanted};
use super::paths;
use super::record;
use super::runner::{self, Redirect};
use super::shell::{Flow, Part, Point, Shell, ToolWrite};
use super::sites::{self, Notice, Site};
use super::state;
use super::tools;
use super::{Context, log_place};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::runner_process::Orphan;
use os::Cwd;
use std::os::fd::AsFd;

/// ヘルプ照合の秒数(`HELP_TIMEOUT`)。
const HELP_TIMEOUT: &[u8] = b"20";

fn text(parts: &[&[u8]]) -> Vec<u8> {
    parts.concat()
}

/// 937 行から最後まで。成功なら 0 で終わる。
pub fn run(shell: &mut Shell, context: &Context, cmd: &[Vec<u8>]) -> Flow<u8> {
    help_check(shell, context, cmd)?;
    probe(shell, context)?;
    real_run(shell, context)
}

// ---- ヘルプ照合 ----

/// `grep -qw -- <語> <ファイル>` の、Rust だけでの答え。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Word {
    Found,
    Missing,
    /// 当たりの隣が ASCII でないバイト(地域設定で結果が変わる)。
    Unsure,
}

/// 語を探しながら読む。ためるのは、次の区切りへまたがりうる分(語の長さ+前の 1 バイト)だけ。
pub struct WordSearch<'a> {
    word: &'a [u8],
    /// まだ照らしていない末尾と、その前の 1 バイト(`skip` が 1 のとき)。
    kept: Vec<u8>,
    skip: usize,
    pub answer: Word,
    /// 当たりのある行を、終わりまで読んだか。
    line_read: bool,
    /// 読んだ物が全部 ASCII か。
    pub ascii: bool,
}

impl<'a> WordSearch<'a> {
    pub fn new(word: &'a [u8]) -> Self {
        Self {
            word,
            kept: Vec::new(),
            skip: 0,
            answer: Word::Missing,
            line_read: false,
            ascii: true,
        }
    }

    pub fn feed(&mut self, data: &[u8]) {
        self.ascii &= data.is_ascii();
        self.line_read |= self.answer == Word::Found && data.contains(&b'\n');
        self.kept.extend_from_slice(data);
        self.scan(false);
    }

    /// ためているバイトの数。
    #[cfg(test)]
    pub fn kept(&self) -> usize {
        self.kept.len()
    }

    /// 終わりまで読んだ。
    pub fn end(&mut self) -> Word {
        self.scan(true);
        self.answer
    }

    /// 後ろの 1 バイトが分かる所まで照らす(`last` なら全部)。当たりの前後が「語の字」(ASCII の英数字と `_`)でないかを
    /// 見る。
    fn scan(&mut self, last: bool) {
        let length = self.word.len();
        if length == 0 {
            self.kept.clear();
            return;
        }
        let data = &self.kept;
        let end = (data.len() + usize::from(last)).saturating_sub(length);
        for at in self.skip..end {
            if data.get(at..at + length) != Some(self.word) {
                continue;
            }
            let before = at.checked_sub(1).and_then(|index| data.get(index));
            let after = data.get(at + length);
            let sides = [before, after];
            if sides.iter().flatten().any(|byte| !byte.is_ascii()) {
                self.answer = Word::Unsure;
            } else if self.answer == Word::Missing
                && !sides
                    .iter()
                    .flatten()
                    .any(|byte| byte.is_ascii_alphanumeric() || **byte == b'_')
            {
                self.answer = Word::Found;
                let rest = data.get(at + length..).unwrap_or_default();
                self.line_read = rest.contains(&b'\n');
            }
        }
        if end > self.skip {
            self.kept.drain(..end - 1);
            self.skip = 1;
        }
    }

    /// 続きを読むか。読まずに答えが決まるのは、本物に聞くとき(`other` は、文字コードが UTF-8 でも ASCII でもないか)と、
    /// 当たりのある行を読み終えたとき(本物の `grep -q` も、そこで読むのをやめる)。
    pub fn wants_more(&self, other: bool) -> bool {
        match self.answer {
            _ if other && !self.ascii => false,
            Word::Unsure => false,
            Word::Found => !self.line_read,
            Word::Missing => true,
        }
    }
}

/// 1 つの `grep -qw -- <語> "$HELP_OUT" 2>/dev/null`。
fn grep(shell: &mut Shell, line: u32, word: &[u8], path: &[u8], notice: Notice) -> Flow<bool> {
    let shown_line = shell.world.rebuild_environment(line);
    let other = matches!(shell.tool_locale(line, b"grep").codeset, Codeset::Other(_));
    let mut search = WordSearch::new(word);
    let end = output::take(shell, path, None, Orphan::Dies, &mut |data| {
        search.feed(data);
        search.wants_more(other)
    })?;
    // 途中で読めなくなっても、当たりを見つけていれば成功。
    let answer = match end {
        _ if other && !search.ascii => Word::Unsure,
        End::Open(_) | End::Died(_) => Word::Missing,
        End::Done | End::Read(..) => search.end(),
    };
    let mut by_int = false;
    let launched = answer == Word::Unsure;
    let found = if launched {
        let argv: Vec<Vec<u8>> = [b"grep".as_slice(), b"-qw", b"--", word, path]
            .into_iter()
            .map(<[u8]>::to_vec)
            .collect();
        let started = launch::start(
            shell,
            &launch::Command {
                name: b"grep",
                argv: &argv,
                line: shown_line,
                temporary: &[],
                stdout: os::ChildOut::Inherit,
                stderr: os::ChildErr::DevNull,
                stdin: None,
            },
        );
        let status = launch::wait(shell, started, launch::Kind::Foreground)?;
        runner::notify_waited(shell, notice.line, &status, notice.command);
        by_int = status.signal() == Some(os::SIGINT);
        status.code() == Some(0)
    } else {
        answer == Word::Found
    };
    shell.stop_only(Point::HelpGrep, launched);
    shell.after_foreground(by_int)?;
    Ok(found)
}

/// 946・957 行: フラグ名と値の両方がヘルプに在るか。
pub(super) fn help_has(shell: &mut Shell, context: &Context, line: u32, path: &[u8]) -> Flow<bool> {
    let shape = &context.shape;
    let [first, second] = sites::help_grep_notices(line);
    Ok(grep(shell, line, &shape.write_name, path, first)?
        && grep(shell, line, &shape.write_value, path, second)?)
}

/// `run_timeout "$HELP_TIMEOUT" "$BIN" … --help >>"$HELP_OUT" 2>&1 </dev/null` と、時間切れの判定。
fn help_run(shell: &mut Shell, site: Site, argv: &[Vec<u8>], path: &[u8]) -> Flow<()> {
    shell.world.extra.set("help_rc", b"0");
    let status = runner::run_timeout(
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
    shell
        .world
        .extra
        .set("help_rc", status.to_string().as_bytes());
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

fn help_check(shell: &mut Shell, context: &Context, cmd: &[Vec<u8>]) -> Flow<()> {
    let path = text(&[&shell.state_dir, b"/help.txt"]);
    shell.world.extra.set("HELP_OUT", &path);
    let made =
        dev_workflow_platform::runner_process::open_output(&shell.world.place.here, &path, false);
    if let Err(error) = &made {
        shell.placed()?;
        let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
        let message = text(&[&path, b": ", super::strerror(errno).as_bytes()]);
        shell.builtin_error(sites::HELP_CREATE.line, b"", &message);
    }
    shell.after(sites::HELP_CREATE, made.is_ok(), 1)?;
    let binary = cmd.first().cloned().unwrap_or_default();
    let help = b"--help".to_vec();
    help_run(
        shell,
        sites::HELP_RUN,
        &[binary.clone(), help.clone()],
        &path,
    )?;
    shell.world.extra.set("help_found", b"0");
    let mut found = help_has(shell, context, sites::HELP_GREP.line, &path)?;
    if !found && let Some(sub) = cmd.get(1) {
        shell.world.extra.set("SUB", sub);
        if sub.first() != Some(&b'-') {
            help_run(
                shell,
                sites::HELP_SUB_RUN,
                &[binary.clone(), sub.clone(), help],
                &path,
            )?;
            found = help_has(shell, context, sites::HELP_SUB_GREP.line, &path)?;
        }
    }
    let shape = &context.shape;
    let (name, value) = (&shape.write_name, &shape.write_value);
    if !found {
        let message = text(&[
            b"'",
            &binary,
            "' のヘルプに書き込みフラグ '".as_bytes(),
            name,
            "' と値 '".as_bytes(),
            value,
            "' が見つからない(仕様変更の可能性。実装用既定表を更新する)".as_bytes(),
        ]);
        return Err(shell.die(11, "no-writemode", &message));
    }
    shell.world.extra.set("help_found", b"1");
    shell.log_line(&text(&[
        "- 書き込み範囲(ヘルプ照合): '".as_bytes(),
        name,
        "' と値 '".as_bytes(),
        value,
        "' を確認".as_bytes(),
    ]))
}

// ---- 疎通プローブ ----

/// `apply_probe_mode`(607〜635 行): 「書き込みフラグ 値」を「プローブ用フラグ 値」へ対で差し替える。差し替えた
/// argv と、差し替えた所があったか。
pub fn probe_argv(shape: &state::Shape, cmd: &[Vec<u8>]) -> (Vec<Vec<u8>>, bool) {
    let name = shape.probe_tokens.first().cloned().unwrap_or_default();
    let value = shape.probe_tokens.last().cloned().unwrap_or_default();
    let joined = [shape.write_name.as_slice(), b"=", &shape.write_value].concat();
    let mut out = Vec::new();
    let mut done = false;
    let mut index = 0usize;
    while let Some(word) = cmd.get(index) {
        if *word == shape.write_name && cmd.get(index + 1) == Some(&shape.write_value) {
            out.push(name.clone());
            out.push(value.clone());
            index += 2;
            done = true;
            continue;
        }
        if *word == joined {
            out.push([name.as_slice(), b"=", &value].concat());
            done = true;
        } else {
            out.push(word.clone());
        }
        index += 1;
    }
    (out, done)
}

/// 本体の `cd "<フォルダ>" || die 20 internal "<文>: <フォルダ>"`。元の居る所を返す。
fn enter(shell: &mut Shell, site: Site, dir: &[u8], label: &str) -> Flow<Cwd> {
    let moved = {
        let place = &shell.world.place;
        paths::cd(&place.here, &place.logical, dir)
    };
    shell.placed()?;
    if !moved.stdout.is_empty() {
        let shown = moved.stdout.clone();
        shell.printf(site, 1, &[Part::Arg(&shown)])?;
    }
    if let Some(error) = &moved.error {
        record::cd_error(shell, site.line, error);
    } else if let Some(errno) = moved.lost {
        shell.getcwd_error(b"cd", errno);
    }
    let before = shell.world.place.move_to(moved);
    shell.checkpoint()?;
    match before {
        Some(before) => Ok(before),
        None => Err(shell.die(20, "internal", &text(&[label.as_bytes(), b": ", dir]))),
    }
}

/// `cd "$ORIG_PWD" || die 20 internal "元の作業ディレクトリへ戻れない: …"`。
fn leave(shell: &mut Shell, site: Site, before: Cwd) -> Flow<()> {
    let origin = shell
        .world
        .extra
        .get("ORIG_PWD")
        .unwrap_or_default()
        .to_vec();
    let back = shell.world.place.cd_home(before, &origin);
    if shell.world.place.here.is_stuck() {
        return Err(log_place::stuck(shell));
    }
    match back {
        Ok(lost) => {
            if let Some(errno) = lost {
                shell.getcwd_error(b"cd", errno);
            }
            shell.checkpoint()
        }
        Err(errno) => {
            let error = paths::CdError::Os(origin.clone(), errno);
            record::cd_error(shell, site.line, &error);
            shell.checkpoint()?;
            let message = text(&["元の作業ディレクトリへ戻れない: ".as_bytes(), &origin]);
            Err(shell.die(20, "internal", &message))
        }
    }
}

fn probe(shell: &mut Shell, context: &Context) -> Flow<()> {
    let file = |name: &[u8]| text(&[&shell.state_dir, name]);
    let files = output::Files {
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
    let cmd = judge::compose(
        shell,
        context,
        "ping と 1 語だけ返答してください。".as_bytes(),
    );
    let (argv, done) = probe_argv(&context.shape, &cmd);
    set_probe_values(shell, context, &cmd, done);
    shell.checkpoint()?;
    if !done {
        let flag = context.table.map(|t| t.write_flag).unwrap_or_default();
        let message = text(&[
            "プローブ用モードへの差し替えに失敗した(書き込みフラグ '".as_bytes(),
            flag,
            "' が argv に見つからない)".as_bytes(),
        ]);
        return Err(shell.die(20, "internal", &message));
    }
    let resolved = judge::quote_cmd(&argv);
    shell.world.extra.set("PROBE_RESOLVED", &resolved);
    let args = shell.world.args.clone();
    shell.log_line(&text(&[
        "- プローブの解決後コマンド: `".as_bytes(),
        &resolved,
        b"`(cwd: ",
        &args.cwd,
        b")",
    ]))?;
    shell.world.extra.set("rc", b"0");
    let before = enter(
        shell,
        sites::PROBE_CD,
        &args.cwd,
        "プローブの cwd へ移動できない",
    )?;
    let status = runner::run_timeout(
        shell,
        &args.probe_timeout,
        &argv,
        &Redirect {
            line: sites::PROBE_RUN.line,
            stdout: &files.probe_out,
            append: false,
            stderr: Some(&files.probe_err),
        },
    )?;
    shell.world.extra.set("rc", status.to_string().as_bytes());
    leave(shell, sites::PROBE_CD_BACK, before)?;
    shell.log_model_info(false)?;
    let runner = &args.runner;
    if status == 124 {
        let message = text(&[
            "ランナー '".as_bytes(),
            runner,
            "' がプローブに ".as_bytes(),
            &args.probe_timeout,
            " 秒以内に応答しない(無応答)".as_bytes(),
        ]);
        return probe_fail(shell, 7, "probe-timeout", &message);
    }
    if status != 0 {
        let message = text(&[
            "ランナー '".as_bytes(),
            runner,
            format!("' の疎通に失敗(終了コード {status})").as_bytes(),
        ]);
        return probe_fail(shell, 6, "probe-failed", &message);
    }
    if !output::has_content(shell, &files.probe_out) {
        let message = text(&[
            "ランナー '".as_bytes(),
            runner,
            "' の疎通で出力が空だった".as_bytes(),
        ]);
        return probe_fail(shell, 6, "probe-failed", &message);
    }
    let flag = context.table.map(|t| t.probe_flag).unwrap_or_default();
    shell.log_line(&text(&[
        "- 疎通プローブ: OK(読み取り専用モード '".as_bytes(),
        flag,
        "'・cwd は本実行と同じ)".as_bytes(),
    ]))
}

/// `apply_probe_mode` が残す変数。
fn set_probe_values(shell: &mut Shell, context: &Context, cmd: &[Vec<u8>], done: bool) {
    let shape = &context.shape;
    let count = cmd.len().to_string();
    let last = if cmd.ends_with(&[shape.write_name.clone(), shape.write_value.clone()]) {
        &shape.write_name
    } else {
        cmd.last().unwrap_or(&shape.write_name)
    };
    let extra = &mut shell.world.extra;
    extra.make_array("ap_out");
    for (name, value) in [
        (
            "ap_pname",
            shape.probe_tokens.first().map_or(b"".as_slice(), |v| v),
        ),
        (
            "ap_pvalue",
            shape.probe_tokens.last().map_or(b"".as_slice(), |v| v),
        ),
        ("ap_i", count.as_bytes()),
        ("ap_n", count.as_bytes()),
        ("ap_done", if done { b"1" } else { b"0" }),
        ("ap_tok", last),
    ] {
        extra.set(name, value);
    }
}

/// `probe_fail`(1002〜1008 行)。
fn probe_fail(shell: &mut Shell, code: u8, reason: &'static str, message: &[u8]) -> Flow<()> {
    let extra = &mut shell.world.extra;
    extra.set("pf_code", code.to_string().as_bytes());
    extra.set("pf_reason", reason.as_bytes());
    let files = shell.outputs.clone();
    output::log_block(shell, "プローブ生出力", &files.probe_out, false)?;
    output::log_block(shell, "プローブ標準エラー", &files.probe_err, false)?;
    output::cat(
        shell,
        &Cat {
            path: &files.probe_out,
            to: 1,
            quiet: true,
            line: sites::PROBE_FAIL_CAT.line,
            notice: sites::PROBE_FAIL_CAT_NOTICE,
            point: Some(Point::ProbeCat),
        },
    )?;
    Err(shell.die(code, reason, message))
}

// ---- 本実行 ----

/// 道具の失敗の文を作る関数。
pub(super) type Wording<'a> = &'a dyn Fn(&mut ToolLocale, i32) -> Result<Vec<Vec<u8>>, NeedTool>;

/// 読み取りの道具の終わり方を、文を出して終了値にする。`redirected` は、`<` で開く道具か(bash が文を出す)。
pub(super) fn finish(
    shell: &mut Shell,
    site: Site,
    path: &[u8],
    end: End,
    redirected: bool,
    argv: &[&[u8]],
    wording: Wording<'_>,
) -> Flow<i32> {
    let (errno, fd) = match end {
        End::Done => return Ok(0),
        End::Died(signal) => return Ok(128 + signal),
        End::Open(errno) if redirected => {
            shell.placed()?;
            let message = text(&[path, b": ", super::strerror(errno).as_bytes()]);
            shell.builtin_error(site.line, b"", &message);
            return Ok(1);
        }
        End::Open(errno) => (errno, None),
        End::Read(errno, fd) => (errno, fd),
    };
    let name = argv.first().copied().unwrap_or_default();
    let mut locale = shell.tool_locale(site.line, name);
    match wording(&mut locale, errno) {
        Ok(pieces) => {
            let _: ToolWrite = shell.tool_write(2, &pieces);
        }
        Err(_) => {
            let argv: Vec<Vec<u8>> = argv.iter().map(|word| word.to_vec()).collect();
            let fd = fd.as_ref().filter(|_| redirected).map(AsFd::as_fd);
            // 起動した道具の終わり方が、置換の終了値になる(信号で死ねば 128 + 番号。測定)。本体の読み取りは失敗して
            // いるので、0 で終わっても成功にはしない(途中までの本文で進まない)。
            let (status, _) = state::launch_captured(shell, site.line, &argv, fd)?;
            return Ok(if status == 0 { 1 } else { status });
        }
    }
    Ok(1)
}

/// 1021〜1029 行。NUL を除き、末尾の改行を落とした本文。
fn prompt_text(shell: &mut Shell) -> Flow<Vec<u8>> {
    let path = shell.world.args.prompt_file.clone();

    let site = sites::PROMPT_RAW_BYTES;
    let mut raw = 0u64;
    let point = Some(Point::PromptWc);
    let end = output::take(shell, &path, point, Orphan::Drains, &mut |data| {
        raw += data.len() as u64;
        true
    })?;
    let counted = !matches!(end, End::Open(_) | End::Died(_));
    let status = finish(shell, site, &path, end, true, &[b"wc", b"-c"], &|l, e| {
        tools::wc_error(l, e)
    })?;
    let shown = if counted {
        raw.to_string()
    } else {
        String::new()
    };
    shell.world.extra.set("PROMPT_RAW_BYTES", shown.as_bytes());
    shell.after(site, status == 0, status)?;

    let site = sites::PROMPT_NONUL_BYTES;
    let mut nonul = 0u64;
    let end = output::take(shell, &path, None, Orphan::Drains, &mut |data| {
        nonul += data.iter().filter(|b| **b != 0).count() as u64;
        true
    })?;
    let status = finish(
        shell,
        site,
        &path,
        end,
        true,
        &[b"tr", b"-d", b"\\000"],
        &|l, e| tools::plain_error(l, b"tr", b"read error", e),
    )?;
    shell
        .world
        .extra
        .set("PROMPT_NONUL_BYTES", nonul.to_string().as_bytes());
    shell.after(site, status == 0, status)?;

    if raw != nonul {
        // 2 回の読み取りの間に中身が変われば、旧版と同じく負の数にもなる。
        let count = raw as i64 - nonul as i64;
        shell.log_line(
            format!("- 注意: プロンプトファイルに NUL バイトが含まれる({count} 個)。argv には載らないため NUL を除いた本文が外部ランナーへ渡る").as_bytes(),
        )?;
        shell.echo_err(
            sites::PROMPT_NUL_NOTE,
            "NOTE: プロンプトファイルに NUL バイトが含まれる。argv に載らないため NUL を除いた本文が渡る".as_bytes(),
        )?;
    }

    let site = sites::PROMPT_TEXT;
    let mut value = Vec::new();
    let mut nul = false;
    let end = output::take(shell, &path, None, Orphan::Dies, &mut |data| {
        nul |= data.contains(&0);
        value.extend(data.iter().filter(|b| **b != 0));
        true
    })?;
    let status = finish(shell, site, &path, end, false, &[b"cat", &path], &|l, e| {
        tools::cat_error(l, &path, e)
    })?;
    if nul {
        shell.internal_warning(
            site.line,
            b"command substitution: ignored null byte in input",
        );
    }
    let value = paths::strip_newlines(value);
    shell.world.extra.set("PROMPT_TEXT", &value);
    shell.after(site, status == 0, status)?;
    Ok(value)
}

/// 生出力を、そのまま stdout へ出す(1041・1046・1054 行)。失敗すれば ERR の罠へ進む。
fn raw_to_stdout(shell: &mut Shell, site: Site, notice: Notice) -> Flow<()> {
    let path = shell.outputs.raw_out.clone();
    let status = output::cat(
        shell,
        &Cat {
            path: &path,
            to: 1,
            quiet: false,
            line: site.line,
            notice,
            point: Some(Point::OutCat),
        },
    )?;
    shell.after(site, status == 0, status)?;
    Ok(())
}

fn real_run(shell: &mut Shell, context: &Context) -> Flow<u8> {
    let prompt = prompt_text(shell)?;
    let argv = judge::compose(shell, context, &prompt);
    let args = shell.world.args.clone();
    let files = shell.outputs.clone();
    let flag = context.table.map(|t| t.write_flag).unwrap_or_default();
    shell.log_line(&text(&[
        "- 本実行: 書き込みモード '".as_bytes(),
        flag,
        b"'(cwd: ",
        &args.cwd,
        b")",
    ]))?;
    shell.world.extra.set("rc", b"0");
    let before = enter(shell, sites::RUN_CD, &args.cwd, "--cwd へ移動できない")?;
    let status = runner::run_timeout(
        shell,
        &args.run_timeout,
        &argv,
        &Redirect {
            line: sites::RUN_RUN.line,
            stdout: &files.raw_out,
            append: false,
            stderr: Some(&files.raw_err),
        },
    )?;
    shell.world.extra.set("rc", status.to_string().as_bytes());
    leave(shell, sites::RUN_CD_BACK, before)?;
    output::log_block(shell, "生出力", &files.raw_out, false)?;
    if status != 0 {
        let (site, notice, code, reason, tail) = if status == 124 {
            (
                sites::OUT_CAT_TIMEOUT,
                sites::OUT_CAT_TIMEOUT_NOTICE,
                9,
                "run-timeout",
                text(&[
                    "' が本実行で ".as_bytes(),
                    &args.run_timeout,
                    " 秒以内に完了しない".as_bytes(),
                ]),
            )
        } else {
            (
                sites::OUT_CAT_FAILED,
                sites::OUT_CAT_FAILED_NOTICE,
                8,
                "run-failed",
                format!("' の実行が失敗(終了コード {status})").into_bytes(),
            )
        };
        output::log_block(shell, "標準エラー", &files.raw_err, false)?;
        raw_to_stdout(shell, site, notice)?;
        let message = text(&["ランナー '".as_bytes(), &args.runner, &tail]);
        return Err(shell.die(code, reason, &message));
    }
    shell.note_log_swap(false)?;
    shell.log_line(b"")?;
    shell.log_line("**結果**: OK(生出力をそのまま返した。正規化はしない)".as_bytes())?;
    raw_to_stdout(shell, sites::OUT_CAT_OK, sites::OUT_CAT_OK_NOTICE)?;
    Err(shell.exit(0))
}

/// モデルと版の行に出す値(`log_model_info` 258〜264 行)。
pub fn model_line(shell: &mut Shell, wanted: Wanted) -> Option<Vec<u8>> {
    let (value, source) = output::probe_read(shell, wanted)?;
    let open: &[u8] = match wanted {
        Wanted::Model => "(ランナー既定。".as_bytes(),
        Wanted::Version => b"(",
    };
    Some(text(&[
        &value,
        open,
        source.as_bytes(),
        "から読んだ)".as_bytes(),
    ]))
}
