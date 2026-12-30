//! 実装用既定表(404〜455 行)・timeout の名前(472〜477 行)・
//! 保護領域の候補の解決と作成(693〜726 行)。
use super::Context;
use super::bash_text::STOP_EXIT;
use super::common_run::{mktemp_inside, mktemp_needs_tool};
use super::common_state::{
    comsub_value, dry_run_timeout, launch_captured, lookup, mkdir_parents, real_dir,
};
use super::shell::{Flow, Point, Shell};
use super::sites::{self, Site};

/// 実装用既定表の 1 行(external-runners.md §12-6 と二重管理)。
// `review_agent` の側とは、旧版の既定表の列が違うので、まとめない。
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

/// `read -r -a <名> <<<"$値"`(既定の IFS で分ける)。
// 既定表の値だけを分けるので、字の区切りの規則も失敗も再現しない(`review_agent` の側は再現する)。だから、まとめない。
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
// `review_agent` の側だけに、`--prompt={prompt}`・`-p={prompt}` と、途中の変数と、`read` の失敗が在るので、まとめない。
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

/// `--log-file` の置き場を整え終わった時点の `ln_seg`(旧版の作業用の変数。同じ名前を受け継いだときだけ、子に見える)。
///
/// 置き場が `/` になるとき、旧版は最後に見た区切り(`seen`。`..` など)を残すが、ここでは空にする。旧版とのこの違いは、
/// 動きを変えずに残した(#582)。`/` に書けない普通の利用者では、どちらもランナーを起動する前に終了値 2 で止まる。
pub fn log_segment(log_dir: &[u8], _seen: Option<Vec<u8>>) -> Option<Vec<u8>> {
    let last = log_dir.rsplit(|b| *b == b'/').next().unwrap_or(b"");
    Some(last.to_vec())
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
    Ok(dry_run_timeout(shell))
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

/// 726 行: `STATE_DIR="$(mktemp -d "$STATE_BASE/implement-XXXXXX")" || die 20 …`。
// `review_agent` の `make_tmp_dir` とは、型・失敗の扱い・握ることが違うので、同じ所だけを `common_run` に置く。
pub fn make_state_dir(shell: &mut Shell, base: &[u8]) -> Flow<()> {
    let site = sites::MKTEMP;
    let prefix = [base, b"/implement-"].concat();
    let template = [prefix.as_slice(), b"XXXXXX"].concat();
    let mut locale = shell.tool_locale(site.line, b"mktemp");
    let needs_tool = mktemp_needs_tool(&mut locale, &template);
    let made = if needs_tool {
        let argv = [b"mktemp".to_vec(), b"-d".to_vec(), template];
        let (status, stdout) = launch_captured(shell, site.line, &argv, None)?;
        let value = comsub_value(shell, site.line, stdout);
        shell.state_dir.clone_from(&value);
        shell.stop_point(Point::Mktemp, true)?;
        status == 0
    } else {
        let made = match mktemp_inside(shell, &mut locale, &prefix, 6, &template) {
            Some(name) => {
                shell.state_dir = name;
                true
            }
            None => false,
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
