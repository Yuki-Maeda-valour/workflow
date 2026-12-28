//! R4X-4・R4X-5: `review-agent.sh`(以下「旧版」。sha256 `bfa322bc…`)の内部部品。R4X-4 は 1〜884 行と 917〜926 行
//! (引数・使い方・値の検査・既定表と上書きのコマンド・ログの置き場・記録の頭・プロンプトの組み立て・判定 1〜3・dry-run)、
//! R4X-5 は 456〜521 行と 858〜1198 行(ヘルプ照合・疎通プローブ・本実行・出力の正規化・結果)。どの区間でも、届いた
//! TERM・HUP・INT を旧版と同じに扱う。製品のコマンド登録には接続しない(検査専用入口 `review_agent_contract` だけが呼ぶ)。
//!
//! `implement-agent.sh` の Rust 版と同じ動きの部品は、`#[path]` で読み込んで共用する。共用できない同じ動きの関数は
//! 写してある(1 か所へまとめるのは #582)。
//!
//! # 旧版の行との対応
//!
//! | 旧版(行) | Rust |
//! |---|---|
//! | bash の起動(`PWD`・`OLDPWD`・起動時の警告) | `startup` |
//! | 使い方 2〜71・`usage` 290 | `args::USAGE`(`usage.txt`)・`args::usage` |
//! | 変数の初期化 82〜98 | `args::Args`・`args::Args::script_values` |
//! | `SCHEMA_BLOCK`(引数の無い `cat`)104〜110 | `prompt::schema_block`(`schema.txt`)・`main_entry` のジョブの cwd の文 |
//! | `exec 9>&1 8>&2` 118 | (Rust は fd 2 へ書く。同じ書き先) |
//! | `LOG_SWAP_PY` 128〜129 | 再現しない(14:24 の決定。受け継いだ値を子へ渡す) |
//! | `cleanup`・`trap cleanup EXIT` 113・136 | `Shell::set_exit_trap`(消す `TMP_DIR` は `Shell::state_dir`) |
//! | `log_line` 140〜142・`log_block` 144〜151 | `Shell::log_line`・`output::log_block` |
//! | `probe_read`・`disp_val` 180〜235 | `output` の同じ名前の関数・`execute::model_line` |
//! | `log_path_same`・`note_log_swap`・`log_model_info`・`die`・`on_err` 161〜287 | `Shell` の同じ名前の関数 |
//! | `need_val`・引数 292〜317 | `args::parse` |
//! | `fail_usage` 319 | `Shell::fail_usage` |
//! | 値の検査 321〜348 | `args::check` |
//! | `lex_norm`・`--log-file` 355〜381 | `state::lex_norm`・`state::log_file` |
//! | 既定表 385〜401 | `state::TABLE` |
//! | `KNOWN`・上書きの決まり 420〜444 | `state::command_source`・`state::split_flag` |
//! | `host_cli` 448〜454 | `host_cli` |
//! | timeout の確かめ 456〜461 | `runner::find_tool`(`--dry-run` は、PATH を探すだけの `state::timeout_name`) |
//! | `kill_tree`・`run_timeout` 462〜521 | `runner` の同じ名前の関数 |
//! | `build_cmd` 523〜561 | `state::build_cmd` |
//! | `quote_cmd`・`readonly_in_argv`・`effective_bin` 563〜619 | `judge` の同じ名前の関数 |
//! | `on_signal`・罠 624〜646 | `Shell::on_signal`・`Shell::set_signal_traps` |
//! | `open_log`・`pin_dir`・ログの置き場・戻る 655〜781 | `log_place::open` |
//! | プロンプトの絶対パス 786〜788 | `record::absolute_prompt` |
//! | `NOTE: ログ: …`・記録の頭・上書きの NOTE 792〜811 | `record::head` |
//! | プロンプトの組み立てと長さ 817〜856 | `prompt::run` |
//! | 判定 1〜3 866〜884 | `judge::run` |
//! | `ensure_tmp_dir` 858〜863 | `execute::ensure_tmp_dir` |
//! | ヘルプ照合 886〜916 | `execute::help_check` |
//! | ヘルプ照合が未実施の行 917〜919 | `judge::not_checked` |
//! | dry-run 921〜926 | `judge::dry_run` |
//! | 疎通プローブ・本実行 928〜972 | `execute::run` |
//! | 正規化と結果 974〜1198 | `normalize::run`(Python の道 `normalize::python`・jq の道 `normalize::jq`) |
//! | 変数と、環境を作り直す行(`LINENO`) | `variables` |
// 使わない公開の関数の警告は、共用の部品を変えずに、読み込みの宣言で止める。
pub mod args;
#[path = "../implement_agent/bash_text.rs"]
#[allow(dead_code)]
pub mod bash_text;
#[path = "../implement_agent/childenv.rs"]
#[allow(dead_code)]
pub mod childenv;
#[path = "../implement_agent/common_run.rs"]
#[allow(dead_code)]
pub mod common_run;
pub mod execute;
pub mod judge;
#[path = "../implement_agent/launch.rs"]
#[allow(dead_code)]
pub mod launch;
#[path = "../implement_agent/locale.rs"]
#[allow(dead_code)]
pub mod locale;
#[path = "../implement_agent/log_place.rs"]
pub mod log_place;
pub mod normalize;
#[path = "../implement_agent/output.rs"]
#[allow(dead_code)]
pub mod output;
#[path = "../implement_agent/paths.rs"]
#[allow(dead_code)]
pub mod paths;
pub mod prompt;
pub mod quoting;
pub mod record;
#[path = "../implement_agent/remove.rs"]
#[allow(dead_code)]
pub mod remove;
#[path = "../implement_agent/runner.rs"]
#[allow(dead_code)]
pub mod runner;
#[path = "../implement_agent/quoting.rs"]
#[allow(dead_code)]
pub mod shared_quoting;
#[path = "../implement_agent/shell.rs"]
#[allow(dead_code)]
pub mod shell;
pub mod sites;
pub mod state;
#[path = "../implement_agent/stdio.rs"]
#[allow(dead_code)]
pub mod stdio;
#[cfg(test)]
mod tests;
#[path = "../implement_agent/tools.rs"]
#[allow(dead_code)]
pub mod tools;
pub mod variables;
pub mod wide;
#[path = "../implement_agent/wprint.rs"]
pub mod wprint;

use args::Args;
use bash_text::{BashText, UnsupportedCodeset};
use childenv::{ScriptValues, Startup};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::review_agent as review_os;
use runner::WaitHook;
use shell::{Exit, Flow, Point, Shell, StopHook};
use std::ffi::OsString;
use variables::Variables;

// 旧版のスクリプトごとに違う値。部品(`shell`・`childenv`・`log_place`)は `super::` から読む。
/// bash の文の先頭に出す、旧版の呼出名(2026-11-11 17:58・21:35 の決定の固定名)。
pub const SCRIPT_NAME: &[u8] = b"review-agent.sh";
/// 旧版が始めから配列にする名前(bash は配列を渡さない)。後で配列になる `ln_out`・`bc_words` は `World::arrays`。
pub const ARRAYS: &[&str] = &["TARGETS", "CMD", "RO_TOKENS"];
/// 104 行の置換より前に変わる名前(後ろの 5 つは、bash が起動時に決め直す変数と、始めの `set` で変わる変数)。
const BEFORE_SCHEMA: &[&str] = &[
    "CDPATH",
    "RUNNER",
    "COMMAND_TMPL",
    "MODEL",
    "READONLY_FLAG_ARG",
    "READONLY_FLAG",
    "PROMPT_FILE",
    "CWD",
    "LOG_FILE",
    "PROBE_TIMEOUT",
    "RUN_TIMEOUT",
    "HELP_TIMEOUT",
    "KILL_GRACE",
    "MAX_PROMPT_BYTES",
    "DRY_RUN",
    "TARGETS",
    "CMD",
    "RO_TOKENS",
    "PS1",
    "PS2",
    "_",
    "POSIXLY_CORRECT",
    "SHELLOPTS",
];
/// 104〜128 行で代入する名前。
const BEFORE_PYTHON: &[&str] = &[
    "SCHEMA_BLOCK",
    "TMP_DIR",
    "LOG_FD_OPEN",
    "LOG_SWAP_NOTED",
    "LOG_EF_OK",
];
/// 128 行から引数を読むまでに代入する名前。
const BEFORE_ARGS: &[&str] = &[
    "LOG_SWAP_PY",
    "CHILD_PID",
    "RAW_OUT",
    "PROBE_OUT",
    "PROBE_ERR",
    "MODEL_INFO_LOGGED",
    "DISP",
    "PR_VAL",
    "PR_SRC",
];
/// 既定名のログの先頭。
pub const LOG_PREFIX: &[u8] = b"reviewer-";

/// errno の文(R4R の `errno_text`。Linux は glibc 2.39 の生成した表、Mac は libSystem)。
// `implement_agent/mod.rs` の `strerror` の写し(1 か所へまとめるのは #582)。
pub fn strerror(number: i32) -> String {
    super::restore_taskmd::errno_text::strerror(number)
}

/// 旧版の変数・環境・今のフォルダ(終わりの部品も使うので、`Shell` が持つ)。
// `implement_agent/mod.rs` の `World` の写しに、文字コードの決まり(`bash_codeset`)と、途中で配列になった名前と、`LINENO` と環境の作り直しの扱いを変えて足した(1 か所へまとめるのは #582)。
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
    /// 旧 bash の字の区切りの規則。動かさない文字コードなら、443 行の所(`state::split_flag`)で止まる。
    pub bash_codeset: Result<BashText, UnsupportedCodeset>,
    /// 旧 bash が取り込んだ `LC_ALL`。
    pub startup_lc_all: Option<Vec<u8>>,
    /// 引数のほかの、スクリプトの変数(`PHYS_PWD`・`LOG_DIR` など。その時点の値)。
    pub extra: Variables,
    /// 途中で配列になった名前(この後の子へは渡らない)。
    pub arrays: Vec<&'static str>,
}

/// 区間の間で持つ値(終わりの部品は使わない)。
#[derive(Default)]
pub struct Context {
    /// `PHYS_PWD`(370 行)。
    pub phys_pwd: Vec<u8>,
    pub log_dir: Vec<u8>,
    pub log_name: Vec<u8>,
    pub log_norm: Vec<u8>,
    /// 旧版に `EXCL_CWD` は無い。共用の `log_place` のために、空のまま持つ。
    pub excl_cwd: Vec<u8>,
    /// `KNOWN`(420・421 行)。
    pub known: bool,
    /// `READONLY_FLAG`。
    pub readonly_flag: Vec<u8>,
    /// `TMPL`。
    pub template: Vec<u8>,
    /// `CMD_SOURCE`。
    pub source: &'static str,
    /// `RO_TOKENS`(443 行)。
    pub ro_tokens: Vec<Vec<u8>>,
    /// 判定した引数の並び(本文の所は `<プロンプト>`)。
    pub judged: Vec<Vec<u8>>,
    /// 一時フォルダ。作った直後(ランナーを 1 回も起動しないうち)に、リンクをたどらずに握った物。
    pub folder: Option<os::Cwd>,
    /// 検査専用: 組み立てたプロンプトを書くファイル(製品の入口は `None`)。
    pub prompt_out: Option<OsString>,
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
        let names = imported.iter().map(|(name, _)| name.clone()).collect();
        let mut world = Self {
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
            extra: Variables::new(names),
            arrays: Vec::new(),
        };
        // 引数を読む前の、2 つのコマンド置換(104・128 行)。
        for name in BEFORE_SCHEMA {
            world.touch(name);
        }
        // 空の `LC_ALL` では、bash は起動時に環境を作り直さない(測定)。
        if world.startup_lc_all.as_ref().is_some_and(|v| !v.is_empty()) {
            world.touch("LC_ALL");
        }
        world.rebuild_environment(sites::SCHEMA_END);
        for name in BEFORE_PYTHON {
            world.touch(name);
        }
        world.rebuild_environment(sites::PYTHON_SEARCH_LINE);
        for name in BEFORE_ARGS {
            world.touch(name);
        }
        world
    }

    /// 値を `extra` に持たない名前への代入(次に環境を作り直すかどうかだけに効く)。
    pub fn touch(&mut self, name: &'static str) {
        self.extra.touch(name);
    }

    /// 子を起動する時点のスクリプトの変数。
    fn script_values(&self) -> ScriptValues {
        let mut values = self.args.script_values();
        let extra = self.extra.script_values();
        for (name, value) in &extra.values {
            values.set(name, value);
        }
        values.arrays.clone_from(&extra.arrays);
        values
    }

    /// 子を起動する時点の環境。`LINENO` は、`line` ではなく、環境を最後に作り直した行になる(一時的な代入のある起動は、
    /// 必ず作り直す)。
    pub fn child_environment(
        &self,
        line: u32,
        command: &[u8],
        temporary: &[(&str, &[u8])],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        let line = if !temporary.is_empty() {
            line
        } else if !self.extra.changed() {
            self.extra.line()
        } else if line == sites::CLEANUP_RM.line && self.wrote_halted_block() {
            sites::BLOCK_CAT.line
        } else {
            line
        };
        self.environment(self.startup.shell_level, line, command, temporary, epoch)
    }

    /// 中止と想定外の失敗の処理が、途中までの生出力の節を書いたか(後始末の `rm` の前に、節の `cat` を起動した)。
    fn wrote_halted_block(&self) -> bool {
        let halted = ["os_sig", "oe_line"]
            .iter()
            .any(|name| self.extra.get(name).is_some());
        halted
            && self.extra.get("LOG_FD_OPEN") == Some(b"1")
            && ["PROBE_OUT", "RAW_OUT"].iter().any(|name| {
                let path = self.extra.get(name).unwrap_or_default();
                !path.is_empty()
                    && self
                        .place
                        .here
                        .stat(path, true)
                        .is_ok_and(|stat| stat.size > 0)
            })
    }

    /// 前面の子を起動するか、コマンド置換をする行。bash は、受け継いだ名前の変数が変わったときだけ環境を作り直す。
    /// 子に見える `LINENO` を返す。
    pub fn rebuild_environment(&mut self, line: u32) -> u32 {
        self.extra.rebuild(line);
        self.extra.line()
    }

    /// 共用の `run_timeout` が呼ぶ、起動の前の置換の行(旧 `review-agent.sh` でも、変わっていなければ作り直さない)。
    pub fn fix_environment(&mut self, line: u32) {
        self.extra.rebuild(line);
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
        let script = self.script_values();
        let mut startup = self.startup.clone();
        startup.shell_level = level;
        if self.place.changed {
            startup.pwd.clone_from(&self.place.pwd);
            startup.oldpwd.clone_from(&self.place.logical.oldpwd);
        }
        startup.raw.retain(|entry| {
            let name = entry.split(|b| *b == b'=').next().unwrap_or_default();
            !self.arrays.iter().any(|array| array.as_bytes() == name)
        });
        childenv::child_environment(&startup, &script, line, command, temporary, epoch)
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

/// `host_cli`(448〜454 行): 最初に立っている指標の 1 つだけ。無ければ空。
pub fn host_cli(imported: &[(Vec<u8>, Vec<u8>)]) -> Vec<u8> {
    let set = |name: &str| childenv::lookup(imported, name).filter(|v| !v.is_empty());
    if let Some(value) = set("DEV_WORKFLOW_HOST_CLI") {
        return value.to_vec();
    }
    [
        ("CLAUDECODE", b"claude".as_slice()),
        ("CODEX_SANDBOX", b"codex"),
        ("CURSOR_AGENT", b"cursor-agent"),
    ]
    .into_iter()
    .find(|(name, _)| set(name).is_some())
    .map(|(_, cli)| cli.to_vec())
    .unwrap_or_default()
}

/// bash の起動時の `BASH_XTRACEFD` の警告の文。番号が開いているかを見るので、本体が fd を開く前に呼ぶ。
fn trace_fd_warning(imported: &[(Vec<u8>, Vec<u8>)]) -> Option<Vec<u8>> {
    let value = childenv::lookup(imported, "BASH_XTRACEFD").filter(|value| !value.is_empty())?;
    let message = match strtol_int(value).and_then(os::xtrace_fd) {
        Some(true) => return None,
        Some(false) => "cannot open as FILE",
        None => "invalid value for trace file descriptor",
    };
    Some([b"BASH_XTRACEFD: ", value, b": ", message.as_bytes()].concat())
}

/// bash の起動時の警告(この順。基準の容器の bash 5.2.21 で測った)と、起動で決める値。
// `implement_agent/mod.rs` の `startup` の写しから、`BASH_XTRACEFD` の判定だけを `trace_fd_warning` へ分けた(1 か所へまとめるのは #582)。
fn startup(shell: &mut Shell, trace_warning: Option<Vec<u8>>) {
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
    // BASH_XTRACEFD(判定は `main_entry` の始めに済ませた)。
    if let Some(text) = trace_warning {
        shell.startup_message(&text);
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
// `implement_agent/mod.rs` の `strtol_int` の写し(1 か所へまとめるのは #582)。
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
/// 終わるときは戻らない)。`stop` は止め所の呼び返し、`wait` は待ちに入った印の呼び返し、`prompt_out` は組み立てた
/// プロンプトを書くファイル(製品の入口はどれも `None`)。
// `implement_agent/mod.rs` の `main_entry_with` の写しに、104 行の `cat` のジョブの cwd の文と、`prompt_out` と、7・8・9 番の席取りを足した(1 か所へまとめるのは #582)。
pub fn main_entry(
    argv: &[OsString],
    stop: Option<StopHook>,
    wait: Option<WaitHook>,
    prompt_out: Option<OsString>,
) -> u8 {
    // 起動の前に記録した SIGPIPE の扱いへ戻す(Rust の実行時が無視にしたもの)。
    if let Some(disposition) = os::inherited_disposition(os::SIGPIPE) {
        let _ = os::set_disposition(os::SIGPIPE, disposition);
    }
    // bash の initialize_shell_signals: 自分は SIGQUIT を無視にし、SIGCHLD には自分の処理を置く(起動時に無視でも
    // 子を回収できる)。子には、起動時に受け継いだ扱いを戻す(platform の spawn)。
    let _ = os::set_disposition(os::SIGQUIT, os::Disposition::Ignore);
    let _ = os::set_disposition(os::SIGCHLD, os::Disposition::Default);
    let world = World::new(os::raw_environment());
    // 席取りの `/dev/null` を、受け継いだ fd と見誤らないように、`BASH_XTRACEFD` の番号を先に調べる。
    let trace_warning = trace_fd_warning(&world.imported);
    // `jq` へ 7・8・9 番を渡すときに、本体の fd がその番号に無いようにする。渡す番号を空けられなければ、渡さずに `jq` を起動する。
    let _ = review_os::reserve_saved();
    let mut shell = Shell::new(Box::new(stdio::RealIo::default()));
    shell.stop = stop;
    shell.run.wait = wait;
    shell.world = world;
    startup(&mut shell, trace_warning);
    shell.job_cwd_unknown =
        shell.world.startup.pwd.is_none() && shell.world.place.logical.cwd.is_none();
    // 104 行の引数の無い `cat` は起動しない。その子を作るときのジョブの cwd の文だけを出す(罠より前)。
    shell.job_working_directory();
    let mut context = Context {
        prompt_out,
        ..Context::default()
    };
    // 136 行: trap cleanup EXIT。287 行: ERR の罠。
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
    args::parse(shell, argv)?;
    args::check(shell)?;
    state::log_file(shell, context)?;
    state::command_source(shell, context)?;
    state::split_flag(shell, context)?;
    if shell.world.args.dry_run {
        let timeout = state::timeout_name(shell);
        shell.world.extra.set("TIMEOUT_BIN", timeout);
    } else {
        let timeout = runner::find_tool(shell)?;
        shell.world.extra.set("TIMEOUT_BIN", timeout);
    }
    shell.checkpoint()?;
    // 644〜646 行。
    shell.set_signal_traps();
    log_place::open(shell, context)?;
    record::absolute_prompt(shell)?;
    record::head(shell, context)?;
    prompt::run(shell, context)?;
    let judged = judge::run(shell, context)?;
    context.judged = judged.cmd;
    let dry_run = shell.world.args.dry_run;
    // R4X-4 の比較器が、起動の手前で止める所。
    if context.known && !dry_run {
        shell.stop_point(Point::Boundary, false)?;
        execute::help_check(shell, context)?;
    } else {
        judge::not_checked(shell)?;
        if dry_run {
            return Err(judge::dry_run(shell, &judged.resolved));
        }
        shell.stop_point(Point::Boundary, false)?;
    }
    execute::run(shell, context)
}
