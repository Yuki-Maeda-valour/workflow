//! `--log-file` の語彙の正規化(372〜398 行)・実装用既定表(404〜455 行)・timeout の名前(472〜477 行)・
//! 保護領域の候補の解決と作成(693〜726 行)。
use super::Context;
use super::bash_text::STOP_EXIT;
use super::launch;
use super::paths;
use super::shell::{Flow, Point, Shell, ToolWrite};
use super::sites::{self, Site};
use super::tools::{self, Tool};
use dev_workflow_platform::implement_agent as os;

/// 実装用既定表の 1 行(external-runners.md §12-6 と二重管理)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Table {
    pub name: &'static [u8],
    /// 「起動コマンド」列(`{model}` は `--model` の値に置換)。
    pub command: &'static [u8],
    /// 「書き込みフラグ」列。
    pub write_flag: &'static [u8],
    /// 「プローブ用の読み取り専用フラグ」列。
    pub probe_flag: &'static [u8],
    /// 「プローブの出力から読む形」(モデル名と CLI の版。拡張正規表現)。
    pub model_re: &'static [u8],
    pub version_re: &'static [u8],
}

/// 旧版の 404〜439 行の表(codex だけ)。
pub const TABLE: &[Table] = &[Table {
    name: b"codex",
    command: b"codex exec --sandbox workspace-write -m {model}",
    write_flag: b"--sandbox workspace-write",
    probe_flag: b"--sandbox read-only",
    model_re: b"^model: ([^[:space:]]+)",
    version_re: b"^OpenAI Codex v([0-9][0-9A-Za-z.+-]*)",
}];

/// `default_command "$RUNNER"`。
pub fn lookup(runner: &[u8]) -> Option<&'static Table> {
    TABLE.iter().find(|row| row.name == runner)
}

/// `read -r -a <名> <<<"$値"`(既定の IFS で分ける)。
pub fn read_tokens(value: &[u8]) -> Vec<Vec<u8>> {
    value
        .split(|b| matches!(b, b' ' | b'\t' | b'\n'))
        .filter(|w| !w.is_empty())
        .map(<[u8]>::to_vec)
        .collect()
}

/// 既定表の形の検査(452・453 行)が通った後の値。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Shape {
    pub write_tokens: Vec<Vec<u8>>,
    pub probe_tokens: Vec<Vec<u8>>,
    pub write_name: Vec<u8>,
    pub write_value: Vec<u8>,
}

/// 452・453 行: 「フラグ 値」の形でなければ `die 20 internal`。
pub fn check_shape(shell: &mut Shell, table: &Table) -> Flow<Shape> {
    let write_tokens = read_tokens(table.write_flag);
    let probe_tokens = read_tokens(table.probe_flag);
    for (tokens, site, label, flag) in [
        (
            &write_tokens,
            sites::WRITE_FLAG_SHAPE,
            "書き込みフラグ",
            table.write_flag,
        ),
        (
            &probe_tokens,
            sites::PROBE_FLAG_SHAPE,
            "プローブ用フラグ",
            table.probe_flag,
        ),
    ] {
        shell.checkpoint()?;
        if tokens.len() < 2 {
            let _: Site = site;
            let mut text =
                format!("実装用既定表の{label}が「フラグ 値」の形になっていない: '").into_bytes();
            text.extend_from_slice(flag);
            text.push(b'\'');
            return Err(shell.die(20, "internal", &text));
        }
    }
    Ok(Shape {
        write_name: write_tokens.first().cloned().unwrap_or_default(),
        write_value: write_tokens.last().cloned().unwrap_or_default(),
        write_tokens,
        probe_tokens,
    })
}

/// `build_cmd`(569〜603 行)。
pub fn build_cmd(template: &[u8], model: &[u8], prompt: &[u8]) -> Vec<Vec<u8>> {
    let mut cmd: Vec<Vec<u8>> = Vec::new();
    let mut placed = false;
    for word in read_tokens(template) {
        match word.as_slice() {
            b"{model}" => {
                if !model.is_empty() {
                    cmd.push(model.to_vec());
                } else if cmd.last().is_some_and(|last| last.first() == Some(&b'-')) {
                    cmd.pop();
                }
            }
            b"{prompt}" => {
                cmd.push(prompt.to_vec());
                placed = true;
            }
            _ => cmd.push(word),
        }
    }
    if !placed {
        if prompt.first() == Some(&b'-') {
            cmd.push(b"--".to_vec());
        }
        cmd.push(prompt.to_vec());
    }
    cmd
}

/// `tokens_in_argv`(650〜662 行)。
pub fn tokens_in_argv(cmd: &[Vec<u8>], name: &[u8], value: &[u8]) -> bool {
    if cmd.windows(2).any(|pair| {
        pair.first().is_some_and(|a| a == name) && pair.get(1).is_some_and(|b| b == value)
    }) {
        return true;
    }
    let mut joined = name.to_vec();
    joined.push(b'=');
    joined.extend_from_slice(value);
    cmd.contains(&joined)
}

/// `lex_norm`(372〜386 行): 字面で `.` と空の階層を捨て、`..` は 1 つ前と相殺する(相手が無ければ捨てる)。
pub fn lex_norm(value: &[u8]) -> Vec<u8> {
    let mut rest = value.strip_prefix(b"/").unwrap_or(value).to_vec();
    let mut out: Vec<Vec<u8>> = Vec::new();
    while !rest.is_empty() {
        let (segment, tail) = match rest.iter().position(|b| *b == b'/') {
            Some(slash) => (
                rest.get(..slash).unwrap_or_default().to_vec(),
                rest.get(slash + 1..).unwrap_or_default().to_vec(),
            ),
            None => (rest.clone(), Vec::new()),
        };
        rest = tail;
        match segment.as_slice() {
            b"" | b"." => {}
            b".." => {
                out.pop();
            }
            _ => out.push(segment),
        }
    }
    let mut lex = Vec::new();
    for segment in out {
        lex.push(b'/');
        lex.extend_from_slice(&segment);
    }
    if lex.is_empty() {
        lex = b"/".to_vec();
    }
    lex
}

/// コマンド置換の値(NUL を落とし、末尾の改行を消す)。NUL があれば bash の警告を出す。
pub fn comsub_value(shell: &mut Shell, line: u32, mut output: Vec<u8>) -> Vec<u8> {
    if output.contains(&0) {
        output.retain(|b| *b != 0);
        shell.internal_warning(line, b"command substitution: ignored null byte in input");
    }
    paths::strip_newlines(output)
}

/// `dirname`・`basename` の 1 回分(Rust の中で作るか、決定の表の (2) なら起動する): 終了値・stdout・起動したか。
pub fn path_tool(
    shell: &mut Shell,
    tool: Tool,
    line: u32,
    arg: &[u8],
) -> Flow<(i32, Vec<u8>, bool)> {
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

/// 390・391 行の道具の 1 回分。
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
pub fn pwd_comsub(shell: &mut Shell) -> Option<Vec<u8>> {
    match shell.world.place.pwd_physical() {
        Ok(path) => Some(paths::strip_newlines(path)),
        Err(errno) => {
            shell.getcwd_error(b"pwd", errno);
            None
        }
    }
}

/// 699 行の `real_dir`(`cd` の文は捨てる。`pwd -P` の文は出る)。
pub fn real_dir(shell: &mut Shell, arg: &[u8]) -> Option<Vec<u8>> {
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

/// 387〜398 行。
pub fn log_file(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    // 387 行: PHYS_PWD="$(pwd -P)"。
    let Some(phys) = pwd_comsub(shell) else {
        shell.checkpoint()?;
        return Err(shell.fail(1, sites::PWD_P.line));
    };
    shell.checkpoint()?;
    shell.world.fix_environment(sites::GREP_END.line);
    shell.world.extra.set("PHYS_PWD", &phys);
    context.phys_pwd.clone_from(&phys);
    shell.world.extra.set("LOG_DIR", b"");
    shell.world.extra.set("LOG_NAME", b"");
    shell.world.extra.set("LOG_NORM", b"");
    if shell.world.args.log_file.is_empty() {
        return Ok(());
    }
    shell.world.rebuild_environment(sites::DIRNAME.line);
    let dir = run_tool(shell, Tool::Dirname, sites::DIRNAME)?;
    shell.world.extra.set("LOG_DIR", &dir);
    shell.world.rebuild_environment(sites::BASENAME.line);
    let name = run_tool(shell, Tool::Basename, sites::BASENAME)?;
    shell.world.extra.set("LOG_NAME", &name);
    let absolute = if dir.first() == Some(&b'/') {
        dir
    } else {
        let mut joined = phys.clone();
        joined.push(b'/');
        joined.extend_from_slice(&dir);
        joined
    };
    let log_dir = lex_norm(&absolute);
    shell.world.extra.make_array("ln_out");
    shell.world.extra.set("LEX", &log_dir);
    shell.world.extra.set("ln_rem", b"");
    shell.world.extra.set(
        "ln_seg",
        log_dir.rsplit(|b| *b == b'/').next().unwrap_or(b""),
    );
    let mut norm = log_dir.strip_suffix(b"/").unwrap_or(&log_dir).to_vec();
    norm.push(b'/');
    norm.extend_from_slice(&name);
    shell.world.extra.set("LOG_DIR", &log_dir);
    shell.world.extra.set("LOG_NORM", &norm);
    context.log_dir = log_dir.clone();
    context.log_name = name;
    context.log_norm = norm.clone();
    shell.checkpoint()?;
    if paths::exists(&norm) || paths::is_link(&norm) {
        let mut text = "--log-file のパスに既にエントリが在る: "
            .as_bytes()
            .to_vec();
        text.extend_from_slice(&norm);
        text.extend_from_slice("(--log-file の置き場 '".as_bytes());
        text.extend_from_slice(&log_dir);
        text.extend_from_slice("' に同じ名前が先に置かれている。上書きしない。symlink やハードリンクを経由して外のファイルへ書かないため。別の名前を渡す)".as_bytes());
        return Err(shell.fail_usage(&text));
    }
    Ok(())
}

/// 442〜455 行。
pub fn default_table(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let Some(table) = lookup(&shell.world.args.runner) else {
        let mut text = "ランナー '".as_bytes().to_vec();
        text.extend_from_slice(&shell.world.args.runner);
        text.extend_from_slice("' は実装用既定表に無い(実装経路には既定表外を受け付ける経路が無い。external-runners.md §12-6 を参照)".as_bytes());
        return Err(shell.fail_usage(&text));
    };
    for (site, name, value) in [
        (sites::TABLE_COMMAND, "TMPL", table.command),
        (sites::TABLE_WRITE, "WRITE_FLAG", table.write_flag),
        (sites::TABLE_PROBE, "PROBE_FLAG", table.probe_flag),
    ] {
        shell.world.rebuild_environment(site.line);
        shell.world.extra.set(name, value);
    }
    context.table = Some(table);
    check_codeset(shell)?;
    context.shape = check_shape(shell, table)?;
    let extra = &mut shell.world.extra;
    extra.set("WRITE_NAME", &context.shape.write_name);
    extra.set("WRITE_VALUE", &context.shape.write_value);
    let timeout = timeout_name(shell)?;
    shell.world.extra.set("TIMEOUT_BIN", timeout);
    Ok(())
}

/// 448 行(最初の `read`)の所。動かさない文字コードと、機械に合わない地域設定のデータは、理由と直し方の文を出して
/// 終了値 20 で止まる(2026-12-26 の決定)。ログと保護領域を作る前で、信号の罠を置く前になる。
/// データが機械に合うかを確かめられないときは止めない。読み違えると危ない値を持たないので、照らす値の一覧は空にする。
pub fn check_codeset(shell: &mut Shell) -> Flow<()> {
    let message = match &shell.world.bash_codeset {
        Ok(text) => text.unverified_message(&[]).map(str::to_string),
        Err(stopped) => Some(stopped.message()),
    };
    let Some(message) = message else {
        return Ok(());
    };
    shell.raw_stderr_line(message.as_bytes());
    shell.err_trap = false;
    Err(shell.exit(STOP_EXIT))
}

/// 472〜477 行の `TIMEOUT_BIN`。`--dry-run` では結果を使わないので、PATH にある、実行できる `timeout`・`gtimeout` の順に
/// 選ぶだけにする(決定。使えない道具は比較の前提の外)。ほかでは、旧版と同じく `timeout -k 1 1 true` で確かめ、見つけた
/// パスを `Shell::run` に覚える。確かめの途中の信号で終わることがある。
pub fn timeout_name(shell: &mut Shell) -> Flow<&'static [u8]> {
    if !shell.world.args.dry_run {
        return super::runner::find_tool(shell);
    }
    let world = &shell.world;
    let path_list = world.path_value();
    Ok([b"timeout".as_slice(), b"gtimeout"]
        .into_iter()
        .find(|name| paths::has_executable(&world.place.here, name, &path_list, world.home()))
        .unwrap_or(b""))
}

/// `under_dir`(700〜704 行): `path` が `parent` そのものか、その下か(どちらも実体のパス)。`parent` が `/` のときは
/// `//*` と比べるので、`/` のほかには当たらない。
pub fn under_dir(path: &[u8], parent: &[u8]) -> bool {
    if parent.is_empty() {
        return false;
    }
    path == parent
        || path
            .strip_prefix(parent)
            .is_some_and(|rest| rest.first() == Some(&b'/'))
}

/// GNU の `mkdir -p <path>`(coreutils 9.4 の `mkancesdirs` と `make_dir_parents`)。途中の階層は、umask から
/// 所有者の書き込みと検索を外して作る(u+wx が残る)。最後の階層は今の umask で作り、既にフォルダなら成功。
/// 文は `/dev/null` へ行くので、成否だけを返す。
pub fn mkdir_parents(shell: &mut Shell, path: &[u8]) -> bool {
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

/// 716 行の `chmod 700 "$cand" 2>/dev/null || true`。GNU は、フォルダの setuid・setgid を数字の mode で消さない。
fn chmod_private(shell: &Shell, cand: &[u8]) {
    let here = &shell.world.place.here;
    let kept = if cfg!(target_os = "macos") {
        0
    } else {
        here.stat(cand, true).map_or(0, |stat| stat.mode & 0o6000)
    };
    let _ = here.chmod(cand, 0o700 | kept);
}

/// 705〜725 行: 除外するフォルダと、保護領域を置ける最初の候補(`STATE_BASE`)。
pub fn candidates(shell: &mut Shell, context: &mut Context) -> Flow<Vec<u8>> {
    let cwd = shell.world.args.cwd.clone();
    shell.world.extra.set("PROBE_CWD", &cwd);
    context.excl_tmp = real_dir(shell, b"/tmp").unwrap_or_default();
    shell.world.extra.set("EXCL_TMP", &context.excl_tmp);
    shell.checkpoint()?;
    if let Some(tmpdir) = context.places.tmpdir.clone().filter(|v| !v.is_empty()) {
        context.excl_tmpdir = real_dir(shell, &tmpdir).unwrap_or_default();
        shell.checkpoint()?;
    }
    shell.world.extra.set("EXCL_TMPDIR", &context.excl_tmpdir);
    match real_dir(shell, &cwd) {
        Some(value) => context.excl_cwd = value,
        None => {
            shell.world.extra.set("EXCL_CWD", b"");
            shell.checkpoint()?;
            let mut text = "--cwd の実体パスを解決できない: ".as_bytes().to_vec();
            text.extend_from_slice(&cwd);
            return Err(shell.die(20, "internal", &text));
        }
    }
    shell.world.extra.set("EXCL_CWD", &context.excl_cwd);
    shell.world.extra.set("STATE_BASE", b"");
    shell.world.extra.set("STATE_TRIED", b"");
    shell.checkpoint()?;
    let home = context.places.home.clone().unwrap_or_default();
    let list = [
        context.places.xdg_state_home.clone().unwrap_or_default(),
        [home.as_slice(), b"/.local/state"].concat(),
        [home.as_slice(), b"/.cache"].concat(),
    ];
    for cand in list {
        shell.world.extra.set("cand", &cand);
        if cand.is_empty() || cand == b"/.local/state" || cand == b"/.cache" {
            continue;
        }
        let cand = [cand.as_slice(), b"/dev-workflow"].concat();
        context.state_tried.push(b' ');
        context.state_tried.extend_from_slice(&cand);
        shell.world.extra.set("cand", &cand);
        shell.world.extra.set("STATE_TRIED", &context.state_tried);
        shell.checkpoint()?;
        shell.stop_before(Point::MkdirBefore);
        // `--` が無いので、`-` で始まる候補は選択肢の誤りになり、必ず失敗する。
        let made = cand.first() != Some(&b'-') && mkdir_parents(shell, &cand);
        shell.stop_point(Point::Mkdir, false)?;
        if !made {
            continue;
        }
        chmod_private(shell, &cand);
        shell.stop_point(Point::Chmod, false)?;
        let Some(real) = real_dir(shell, &cand) else {
            shell.world.extra.set("cand_real", b"");
            shell.checkpoint()?;
            continue;
        };
        shell.world.extra.set("cand_real", &real);
        shell.checkpoint()?;
        if [&context.excl_tmp, &context.excl_tmpdir, &context.excl_cwd]
            .into_iter()
            .any(|parent| under_dir(&real, parent))
        {
            continue;
        }
        shell.world.extra.set("STATE_BASE", &cand);
        return Ok(cand);
    }
    let tried = if context.state_tried.is_empty() {
        " なし".as_bytes().to_vec()
    } else {
        context.state_tried.clone()
    };
    let mut text = "本実行の生出力を置く保護領域を外部の書き込み範囲外に解決できない(試した候補:"
        .as_bytes()
        .to_vec();
    text.extend_from_slice(&tried);
    text.extend_from_slice(
        "。/tmp・$TMPDIR・--cwd の配下は使えない。$XDG_STATE_HOME を書き込み範囲外へ設定する)"
            .as_bytes(),
    );
    Err(shell.die(20, "internal", &text))
}

/// `mktemp` の名前の字(gnulib の `tempname.c`)。
const LETTERS: &[u8; 62] = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

/// `mkdtemp` に当たる: 名前が当たったら作り直す。
fn make_unique(shell: &Shell, prefix: &[u8]) -> Result<Vec<u8>, i32> {
    let number = |error: std::io::Error| error.raw_os_error().unwrap_or(os::errno::EIO);
    // gnulib の ATTEMPTS_MIN(62 の 3 乗)。
    for _ in 0..62 * 62 * 62 {
        let mut name = prefix.to_vec();
        let mut made = 0usize;
        while made < 6 {
            let mut random = [0u8; 16];
            os::random_bytes(&mut random).map_err(number)?;
            for byte in random {
                // 62 の倍数より上は捨てて、かたよりを無くす。
                if made < 6
                    && byte < 248
                    && let Some(letter) = LETTERS.get(usize::from(byte % 62))
                {
                    name.push(*letter);
                    made += 1;
                }
            }
        }
        match shell.world.place.here.mkdir(&name, 0o700) {
            Ok(()) => return Ok(name),
            Err(error) if error.raw_os_error() == Some(os::errno::EEXIST) => {}
            Err(error) => return Err(number(error)),
        }
    }
    Err(os::errno::EEXIST)
}

/// 726 行: `STATE_DIR="$(mktemp -d "$STATE_BASE/implement-XXXXXX")" || die 20 …`。
pub fn make_state_dir(shell: &mut Shell, base: &[u8]) -> Flow<()> {
    let site = sites::MKTEMP;
    let prefix = [base, b"/implement-"].concat();
    let template = [prefix.as_slice(), b"XXXXXX"].concat();
    let mut locale = shell.tool_locale(site.line, b"mktemp");
    let needs_tool = !locale.strerror_ready()
        || tools::mktemp_error(&mut locale, &template, os::errno::EACCES).is_err();
    let made = if needs_tool {
        let argv = [b"mktemp".to_vec(), b"-d".to_vec(), template];
        let (status, stdout) = launch_captured(shell, site.line, &argv, None)?;
        let value = comsub_value(shell, site.line, stdout);
        shell.state_dir.clone_from(&value);
        shell.stop_point(Point::Mktemp, true)?;
        status == 0
    } else {
        shell.stop_before(Point::MktempBefore);
        let made = match make_unique(shell, &prefix) {
            Ok(name) => {
                shell.state_dir = name;
                true
            }
            Err(errno) => {
                if let Ok(pieces) = tools::mktemp_error(&mut locale, &template, errno) {
                    shell.tool_write(2, &pieces);
                }
                false
            }
        };
        shell.stop_point(Point::Mktemp, false)?;
        made
    };
    let value = shell.state_dir.clone();
    shell.world.extra.set("STATE_DIR", &value);
    if !made {
        let mut text = "保護領域に一時ディレクトリを作れない: ".as_bytes().to_vec();
        text.extend_from_slice(base);
        return Err(shell.die(20, "internal", &text));
    }
    Ok(())
}
