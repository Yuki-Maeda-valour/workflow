//! R4X-1〜R4X-3: `implement-agent.sh`(以下「旧版」。sha256 `9486ca07…`)の内部部品(R4X-3 で全部の行を移した)。
//! 引数・使い方・値の検査・`--log-file` の語彙の正規化・既定表・保護領域の作成と削除・ログの置き場の固定と開く・
//! 記録の頭・判定 1〜3′・dry-run・ヘルプ照合・疎通プローブ・本実行と、途中で届いた TERM・HUP・INT の扱い。
//! 製品のコマンド登録には接続しない(検査専用入口 `implement_agent_contract` だけが呼ぶ)。
//!
//! # 旧版の行との対応
//!
//! | 旧版(行) | Rust |
//! |---|---|
//! | bash の起動(`PWD`・`OLDPWD`・起動時の警告) | `startup` |
//! | 使い方 2〜98・`usage` 308 | `args::USAGE`(`usage.txt`)・`args::usage` |
//! | `set +o posix`・`set -eEuo pipefail`・`unset CDPATH` 103〜107 | `childenv` の表(子へ渡さない名前) |
//! | 変数の初期化 108〜135 | `args::Args`・`args::Args::script_values` |
//! | `exec 9>&1 8>&2` 136 | (Rust は fd 2 へ書く。同じ書き先) |
//! | `LOG_SWAP_PY` 146〜147 | 再現しない(14:24 の決定。受け継いだ値を子へ渡す) |
//! | `cleanup`・`trap cleanup EXIT` 149〜152 | `Shell::run_exit_trap`・`remove::remove`・`Shell::set_exit_trap` |
//! | `log_line` 156〜158 | `Shell::log_line` |
//! | `log_block` 160〜169 | `output::log_block`・`output::cat`(写すのは本体を fork した代わりの子) |
//! | `log_path_same`・`note_log_swap` 177〜199 | `Shell::note_log_swap` |
//! | `disp_val`・`probe_read`・`log_model_info` 205〜267 | `output::disp_val`・`output::probe_read`・`Shell::log_model_info` |
//! | `die` 269〜278 | `Shell::die` |
//! | `on_err`・ERR の罠 282〜305 | `Shell::on_err`・`Shell::fail` |
//! | `need_val`・引数 310〜332 | `args::parse` |
//! | `fail_usage` 334 | `Shell::fail_usage` |
//! | 値の検査 336〜365 | `args::check` |
//! | `grep` 352〜354 | `args`(`-` で始まるパスだけ `launch` で起動) |
//! | `lex_norm`・`--log-file` 372〜398 | `state::lex_norm`・`state::log_file`(`dirname`・`basename` は `tools`) |
//! | 既定表 404〜455 | `state::TABLE`・`state::default_table`・`state::check_shape` |
//! | `host_cli_candidates` 465〜470 | `host_cli_candidates` |
//! | timeout の確かめ 472〜477 | `state::timeout_name`・`runner::find_tool`(`--dry-run` では PATH を探すだけ) |
//! | `kill_tree` 478〜491 | `runner::kill_tree`・`runner::stop_child`(`pkill`・`sleep` は起動しない) |
//! | `on_signal`・罠 496〜519 | `Shell::on_signal`・`Shell::set_signal_traps` |
//! | `run_timeout` 522〜567 | `runner::run_timeout`(道 1 は `timeout`、道 2 は新しいプロセスグループと 1 秒の待ち) |
//! | `initialize_shell_signals`(SIGQUIT を無視・SIGCHLD を回収) | `main_entry` |
//! | `build_cmd`・`quote_cmd`・`tokens_in_argv`・`effective_bin` 569〜685 | `state::build_cmd`・`judge::quote_cmd`・`state::tokens_in_argv`・`judge::effective_bin` |
//! | `apply_probe_mode` 607〜635 | `execute::probe_argv` |
//! | `real_dir`・`under_dir`・候補 699〜725 | `state::real_dir`・`state::under_dir`・`state::candidates` |
//! | `mktemp -d` 726 | `state::make_state_dir`・`common_run::make_unique` |
//! | `open_log` 735〜746 | `log_place::open_log` |
//! | `pin_dir` 763〜795 | `log_place::pin_dir`(居るフォルダは platform の `Cwd`) |
//! | 既定名のログ 796〜818 | `log_place::default_name` |
//! | `--log-file` の置き場 819〜859 | `log_place::named_file` |
//! | 起動時の cwd へ戻る 861〜862 | `log_place::go_back` |
//! | プロンプトの絶対パス 867〜869 | `record::absolute_prompt` |
//! | `NOTE: ログ: …`・記録の頭 873〜894 | `record::head` |
//! | プロンプトの長さ 899〜902 | `record::check_length` |
//! | 判定 1〜3′ 905〜935 | `judge::run` |
//! | ヘルプ照合 937〜964 | `execute::help_check`・`common_run::grep`(当たりの隣が ASCII でないときなどだけ `grep` を起動) |
//! | dry-run 965〜974 | `judge::dry_run` |
//! | 疎通プローブ 975〜1019 | `execute::probe`・`execute::probe_fail`(`cd` と戻りは `common_run::enter`・`common_run::leave`) |
//! | 本実行と結果 1021〜1054 | `execute::prompt_text`・`execute::real_run`(`cd` と戻りは `common_run::enter`・`common_run::leave`) |
//!
//! 道具(`dirname`・`basename`)の再現(`tools`)は、基準の容器で本物の道具を測った固定期待
//! (`native/ci/implement_agent_fixtures/tool_outputs.json`)と単体テストで照らす。
pub mod args;
// review-agent だけが使う公開の関数の警告は、部品を変えずに、読み込みの宣言で止める(`review_agent/mod.rs` と同じ形)。
#[allow(dead_code)]
pub mod bash_text;
pub mod childenv;
pub mod common_run;
pub mod execute;
pub mod judge;
pub mod launch;
// Mac の選び方の関数を呼ぶ所は、Mac の `bash_text` だけにある。
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub mod locale;
pub mod log_place;
pub mod output;
pub mod paths;
pub mod quoting;
pub mod record;
pub mod remove;
pub mod runner;
pub mod shell;
pub mod sites;
pub mod state;
pub mod stdio;
#[cfg(test)]
mod tests;
pub mod tools;
pub mod wprint;

use args::Args;
use bash_text::{BashText, UnsupportedCodeset};
use childenv::{ScriptValues, Startup};
use dev_workflow_platform::implement_agent as os;
use runner::WaitHook;
use shell::{Exit, Flow, Point, Shell, StopHook};
use std::ffi::OsString;

// 旧版のスクリプトごとに違う値。部品(`shell`・`childenv`・`log_place`)は `super::` から読む。
/// bash の文の先頭に出す、旧版の呼出名(2026-11-11 17:58・21:35 の決定の固定名)。
pub const SCRIPT_NAME: &[u8] = b"implement-agent.sh";
/// 旧版が配列にする名前(bash は配列を渡さない)。
pub const ARRAYS: &[&str] = &["CMD", "WRITE_TOKENS", "PROBE_TOKENS"];
/// 既定名のログの先頭。
pub const LOG_PREFIX: &[u8] = b"implementer-";

/// errno の文(R4R の `errno_text`。Linux は glibc 2.39 の生成した表、Mac は libSystem)。
pub fn strerror(number: i32) -> String {
    super::restore_taskmd::errno_text::strerror(number)
}

/// 保護領域の候補を決める環境の値。
#[derive(Clone, Debug, Default)]
pub struct Places {
    pub xdg_state_home: Option<Vec<u8>>,
    pub home: Option<Vec<u8>>,
    pub tmpdir: Option<Vec<u8>>,
}

/// 旧版の変数・環境・今のフォルダ(終わりの部品も使うので、`Shell` が持つ)。
pub struct World {
    pub args: Args,
    pub startup: Startup,
    /// 受け継いだ環境(取り込みの後)。
    pub imported: Vec<(Vec<u8>, Vec<u8>)>,
    /// bash の `PATH` の値(受け継がなければ `None`。探すときは bash の既定の値)。
    pub path: Option<Vec<u8>>,
    /// 字面の cwd と、いま居るフォルダ。
    pub place: paths::Place,
    /// 旧 bash の setlocale の状態。
    pub bash_locale: locale::BashLocale,
    /// 旧 bash の字の区切りの規則。動かさない文字コードなら、448 行の所(`state::check_codeset`)で止まる。
    pub bash_codeset: Result<BashText, UnsupportedCodeset>,
    /// 旧 bash が取り込んだ `LC_ALL`。
    pub startup_lc_all: Option<Vec<u8>>,
    /// 387 行より後で決まるスクリプトの変数(`PHYS_PWD`・`LOG_DIR` など)。
    pub extra: ScriptValues,
    /// bash が子へ渡す環境を、最後に作り直した行(`LINENO` を受け継いだとき、子にはこの行が見える)。
    pub environment_line: u32,
}

/// 区間の間で持つ値(終わりの部品は使わない)。
#[derive(Default)]
pub struct Context {
    pub places: Places,
    /// `PHYS_PWD`(387 行)。
    pub phys_pwd: Vec<u8>,
    pub log_dir: Vec<u8>,
    pub log_name: Vec<u8>,
    pub log_norm: Vec<u8>,
    pub table: Option<&'static state::Table>,
    pub shape: state::Shape,
    pub excl_tmp: Vec<u8>,
    pub excl_tmpdir: Vec<u8>,
    pub excl_cwd: Vec<u8>,
    pub state_tried: Vec<u8>,
}

impl Default for World {
    fn default() -> Self {
        Self::new(Vec::new())
    }
}

impl World {
    pub fn new(raw: Vec<Vec<u8>>) -> Self {
        let imported = childenv::imported(&raw);
        let get = |name: &str| childenv::lookup(&imported, name).map(<[u8]>::to_vec);
        let first = |name: &[u8]| childenv::first_value(&raw, name);
        let lookup = |name: &[u8]| std::str::from_utf8(name).ok().and_then(get);
        Self {
            path: get("PATH"),
            place: paths::Place {
                logical: paths::Logical {
                    cwd: None,
                    home: get("HOME"),
                    oldpwd: get("OLDPWD").filter(|value| paths::is_dir(value)),
                },
                ..paths::Place::default()
            },
            bash_locale: locale::BashLocale::start(&first),
            bash_codeset: BashText::from_env(&lookup),
            startup_lc_all: get("LC_ALL"),
            startup: Startup {
                raw,
                ..Startup::default()
            },
            imported,
            args: Args::default(),
            extra: ScriptValues::default(),
            environment_line: 0,
        }
    }

    /// 子を起動する時点のスクリプトの変数。
    fn script_values(&self) -> ScriptValues {
        let mut values = self.args.script_values();
        for (name, value) in &self.extra.values {
            values.set(name, value);
        }
        values.arrays.clone_from(&self.extra.arrays);
        values
    }

    /// 子を起動する時点の環境。
    pub fn child_environment(
        &self,
        line: u32,
        command: &[u8],
        temporary: &[(&str, &[u8])],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        self.environment(self.startup.shell_level, line, command, temporary, epoch)
    }

    /// 前面の子を起動するか、コマンド置換をする行。bash は、受け継いだ名前の変数が変わったときだけ環境を作り直す。
    /// 子に見える `LINENO` を返す。
    pub fn rebuild_environment(&mut self, line: u32) -> u32 {
        let names = std::mem::take(&mut self.extra.touched);
        if self
            .imported
            .iter()
            .any(|(name, _)| names.iter().any(|n| n.as_bytes() == name.as_slice()))
        {
            self.environment_line = line;
        }
        self.environment_line
    }

    /// 必ず環境を作り直す行(一時的な代入の後など)。
    pub fn fix_environment(&mut self, line: u32) {
        self.extra.touched.clear();
        self.environment_line = line;
    }

    /// 背景の子(ランナーと `timeout`)の環境。bash は、背景の子の中で `SHLVL` を 1 減らす(負なら 0)。
    pub fn background_environment(
        &self,
        line: u32,
        command: &[u8],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        let level = self.startup.shell_level.saturating_sub(1).max(0);
        self.environment(level, line, command, &[], epoch)
    }

    fn environment(
        &self,
        level: i32,
        line: u32,
        command: &[u8],
        temporary: &[(&str, &[u8])],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        let mut startup = self.startup.clone();
        startup.shell_level = level;
        if self.place.changed {
            startup.pwd.clone_from(&self.place.pwd);
            startup.oldpwd.clone_from(&self.place.logical.oldpwd);
        }
        childenv::child_environment(
            &startup,
            &self.script_values(),
            line,
            command,
            temporary,
            epoch,
        )
    }

    /// 探すときの `PATH`(受け継がなければ bash の既定の値)。
    pub fn path_value(&self) -> Vec<u8> {
        self.path
            .clone()
            .unwrap_or_else(|| paths::DEFAULT_PATH.to_vec())
    }

    pub fn home(&self) -> Option<&[u8]> {
        childenv::lookup(&self.imported, "HOME")
    }
}

impl Context {
    fn new(world: &World) -> Self {
        let get = |name: &str| childenv::lookup(&world.imported, name).map(<[u8]>::to_vec);
        Self {
            places: Places {
                xdg_state_home: get("XDG_STATE_HOME"),
                home: get("HOME"),
                tmpdir: get("TMPDIR"),
            },
            ..Self::default()
        }
    }
}

/// `host_cli_candidates`(465〜470 行): 立っている指標を全部候補に入れる。
/// `DEV_WORKFLOW_HOST_CLI` は最優先で、指定されたらそれだけ。
pub fn host_cli_candidates(imported: &[(Vec<u8>, Vec<u8>)]) -> Vec<Vec<u8>> {
    let set = |name: &str| childenv::lookup(imported, name).filter(|v| !v.is_empty());
    if let Some(value) = set("DEV_WORKFLOW_HOST_CLI") {
        return vec![value.to_vec()];
    }
    let mut out = Vec::new();
    if set("CLAUDECODE").is_some() {
        out.push(b"claude".to_vec());
    }
    if set("CODEX_SANDBOX").is_some() {
        out.push(b"codex".to_vec());
    }
    if set("CURSOR_AGENT").is_some() {
        out.push(b"cursor-agent".to_vec());
    }
    out
}

/// bash の起動時の警告(この順。基準の容器の bash 5.2.21 で測った)と、起動で決める値。
fn startup(shell: &mut Shell) {
    let imported = shell.world.imported.clone();
    let get = |name: &str| childenv::lookup(&imported, name);
    // set_pwd。
    let (pwd, logical, failed) = childenv::pwd_value(get("PWD"));
    let posix = get("POSIXLY_CORRECT").is_some() || get("POSIX_PEDANTIC").is_some();
    let pwd = if posix && failed.is_none() && get("PWD").is_some() {
        logical.clone().or(pwd)
    } else {
        pwd
    };
    shell.world.startup.pwd.clone_from(&pwd);
    shell.world.place.pwd = pwd;
    shell.world.place.logical.cwd = logical;
    if let Some(errno) = failed {
        let mut text = b"shell-init: error retrieving current directory: getcwd: cannot access parent directories: ".to_vec();
        text.extend_from_slice(strerror(errno).as_bytes());
        shell.raw_stderr_line(&text);
    }
    // SHLVL。
    let (level, warned) = childenv::adjust_shell_level(get("SHLVL"), 1);
    shell.world.startup.shell_level = level;
    if let Some(value) = warned {
        shell.startup_message(
            format!("warning: shell level ({value}) too high, resetting to 1").as_bytes(),
        );
    }
    // BASH_XTRACEFD。
    if let Some(value) = get("BASH_XTRACEFD").filter(|v| !v.is_empty()) {
        let message = match strtol_int(value) {
            Some(fd) => match os::xtrace_fd(fd) {
                Some(true) => None,
                Some(false) => Some("cannot open as FILE"),
                None => Some("invalid value for trace file descriptor"),
            },
            None => Some("invalid value for trace file descriptor"),
        };
        if let Some(message) = message {
            let mut text = b"BASH_XTRACEFD: ".to_vec();
            text.extend_from_slice(value);
            text.extend_from_slice(b": ");
            text.extend_from_slice(message.as_bytes());
            shell.startup_message(&text);
        }
    }
    // BASH_COMPAT。
    if let Some(value) = get("BASH_COMPAT").filter(|v| !v.is_empty()) {
        let level = match value {
            [a, b'.', b] if a.is_ascii_digit() && b.is_ascii_digit() => {
                Some((a - b'0') * 10 + (b - b'0'))
            }
            [a, b] if a.is_ascii_digit() && b.is_ascii_digit() => {
                Some((a - b'0') * 10 + (b - b'0'))
            }
            _ => None,
        };
        if !level.is_some_and(|l| (31..=52).contains(&l)) {
            let mut text = b"BASH_COMPAT: ".to_vec();
            text.extend_from_slice(value);
            text.extend_from_slice(b": compatibility value out of range");
            shell.startup_message(&text);
        }
    }
    // set_default_lang の setlocale(LC_ALL)。
    if let Some(value) = shell.world.startup_lc_all.clone()
        && let Some((text, errno)) = shell.world.bash_locale.set_lc_all(&value)
    {
        let mut text = [b"warning: ".as_slice(), &text].concat();
        if errno != 0 {
            text.extend_from_slice(b": ");
            text.extend_from_slice(strerror(errno).as_bytes());
        }
        shell.startup_message(&text);
    }
    let path_list = shell.world.path_value();
    shell.world.startup.root = os::user_ids().1 == 0;
    shell.world.startup.bash = childenv::bash_value(
        &path_list,
        shell.world.startup.pwd.as_deref(),
        os::login_shell().unwrap_or_else(|| b"/bin/sh".to_vec()),
    );
}

/// `(int)strtol(t, &e, 10)` で、全部が数として読めたら値。
fn strtol_int(value: &[u8]) -> Option<i32> {
    let start = value
        .iter()
        .position(|b| !matches!(b, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r'))
        .unwrap_or(value.len());
    let mut rest = value.get(start..).unwrap_or_default();
    let mut negative = false;
    if let Some((sign, tail)) = rest.split_first()
        && (*sign == b'+' || *sign == b'-')
    {
        negative = *sign == b'-';
        rest = tail;
    }
    if rest.is_empty() || !rest.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let mut magnitude: i128 = 0;
    for byte in rest {
        magnitude = (magnitude * 10 + i128::from(byte - b'0')).min(i128::from(i64::MAX) + 1);
    }
    let long = if negative {
        (-magnitude).max(i128::from(i64::MIN))
    } else {
        magnitude.min(i128::from(i64::MAX))
    };
    Some(long as i64 as i32)
}

/// 検査専用入口の本体。argv はプログラム名を除いたもの(旧版と同じ並び)。終了値を返す(信号で
/// 終わるときは戻らない)。`stop` は止め所の呼び返し(製品の入口は `None`)。
pub fn main_entry(argv: &[OsString], stop: Option<StopHook>) -> u8 {
    main_entry_with(argv, stop, None)
}

/// `main_entry` と同じ。`wait` は、待ちに入った印の呼び返し(`runner::WaitHook`)。
pub fn main_entry_with(argv: &[OsString], stop: Option<StopHook>, wait: Option<WaitHook>) -> u8 {
    // 起動の前に記録した SIGPIPE の扱いへ戻す(Rust の実行時が無視にしたもの)。
    if let Some(disposition) = os::inherited_disposition(os::SIGPIPE) {
        let _ = os::set_disposition(os::SIGPIPE, disposition);
    }
    // bash の initialize_shell_signals: 自分は SIGQUIT を無視にし、SIGCHLD には自分の処理を置く(起動時に無視でも
    // 子を回収できる)。子には、起動時に受け継いだ扱いを戻す(platform の spawn)。
    let _ = os::set_disposition(os::SIGQUIT, os::Disposition::Ignore);
    let _ = os::set_disposition(os::SIGCHLD, os::Disposition::Default);
    let mut shell = Shell::new(Box::new(stdio::RealIo::default()));
    shell.stop = stop;
    shell.run.wait = wait;
    shell.world = World::new(os::raw_environment());
    startup(&mut shell);
    shell.job_cwd_unknown =
        shell.world.startup.pwd.is_none() && shell.world.place.logical.cwd.is_none();
    let mut context = Context::new(&shell.world);
    // 152 行: trap cleanup EXIT。305 行: ERR の罠。
    shell.set_exit_trap();
    shell.err_trap = true;
    let code = match run(&mut shell, &mut context, argv) {
        Ok(code) => code,
        Err(Exit::Code(code)) => code,
        // 信号で終われなかったとき(止められていたなど)は、bash と同じ 128 + 番号。
        Err(Exit::Signal(signal)) => u8::try_from(128 + signal).unwrap_or(255),
    };
    shell.flush_all();
    code
}

fn run(shell: &mut Shell, context: &mut Context, argv: &[OsString]) -> Flow<u8> {
    shell.world.args = args::parse(shell, argv)?;
    args::check(shell)?;
    state::log_file(shell, context)?;
    state::default_table(shell, context)?;
    shell.checkpoint()?;
    // 517〜519 行。
    shell.set_signal_traps();
    let base = state::candidates(shell, context)?;
    state::make_state_dir(shell, &base)?;
    log_place::open(shell, context)?;
    record::absolute_prompt(shell)?;
    record::head(shell, context)?;
    record::check_length(shell)?;
    let (resolved, cmd) = judge::run(shell, context)?;
    if !shell.world.args.dry_run {
        shell.stop_point(Point::Boundary, false)?;
        return execute::run(shell, context, &cmd);
    }
    Err(judge::dry_run(shell, &resolved))
}
