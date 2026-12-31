//! R4X-4・R4X-5: `review-agent.sh`(以下「旧版」。sha256 `7cabe7d3…`)の内部部品。R4X-4 は 1〜884 行と 917〜926 行
//! (引数・使い方・値の検査・既定表と上書きのコマンド・ログの置き場・記録の頭・プロンプトの組み立て・判定 1〜3・dry-run)、
//! R4X-5 は 456〜521 行と 858〜1198 行(ヘルプ照合・疎通プローブ・本実行・出力の正規化・結果)。どの区間でも、届いた
//! TERM・HUP・INT を旧版と同じに扱う。製品のコマンド登録には接続しない(検査専用入口 `review_agent_contract` だけが呼ぶ)。
//!
//! `implement-agent.sh` の Rust 版と同じ動きの部品は、`#[path]` で読み込んで共用する。両側で共用する
//! 部品だけのファイルは、名前が `common_` で始まる。各側に同じ名前で在る関数は、旧版の動きが違う物で、理由を書いてある。
//!
//! # 旧版の行との対応
//!
//! | 旧版(行) | Rust |
//! |---|---|
//! | bash の起動(`PWD`・`OLDPWD`・起動時の警告) | `common_start::startup` |
//! | 使い方 2〜71・`usage` 290 | `args::USAGE`(`usage.txt`)・`common_args::usage` |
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
//! | 値の検査 321〜348 | `args::check`(部品は `common_args`) |
//! | `lex_norm`・`--log-file` 355〜381 | `common_state::lex_norm`・`common_state::log_file` |
//! | 既定表 385〜401 | `state::TABLE` |
//! | `KNOWN`・上書きの決まり 420〜444 | `state::command_source`・`state::split_flag` |
//! | `host_cli` 448〜454 | `host_cli` |
//! | timeout の確かめ 456〜461 | `runner::find_tool`(`--dry-run` は、PATH を探すだけの `common_state::dry_run_timeout`) |
//! | `kill_tree`・`run_timeout` 462〜521 | `runner` の同じ名前の関数 |
//! | `build_cmd` 523〜561 | `state::build_cmd` |
//! | `quote_cmd`・`readonly_in_argv`・`effective_bin` 563〜619 | `judge::shown_command`(`common_record::quote_cmd`)・`common_record::words_in_argv`・`judge::effective_bin` |
//! | `on_signal`・罠 624〜646 | `Shell::on_signal`・`Shell::set_signal_traps` |
//! | `open_log`・`pin_dir`・ログの置き場・戻る 655〜781 | `log_place::open` |
//! | プロンプトの絶対パス 786〜788 | `common_record::absolute_prompt` |
//! | `NOTE: ログ: …`・記録の頭・上書きの NOTE 792〜811 | `record::head`(部品は `common_record`) |
//! | プロンプトの組み立てと長さ 817〜856 | `prompt::run` |
//! | 判定 1〜3 866〜884 | `judge::run` |
//! | `ensure_tmp_dir` 858〜863 | `execute::ensure_tmp_dir` |
//! | ヘルプ照合 886〜916 | `execute::help_check` |
//! | ヘルプ照合が未実施の行 917〜919 | `judge::not_checked` |
//! | dry-run 921〜926 | `common_record::dry_run` |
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
#[path = "../implement_agent/common_args.rs"]
pub mod common_args;
#[path = "../implement_agent/common_record.rs"]
pub mod common_record;
#[path = "../implement_agent/common_run.rs"]
#[allow(dead_code)]
pub mod common_run;
#[path = "../implement_agent/common_sites.rs"]
pub mod common_sites;
#[path = "../implement_agent/common_start.rs"]
pub mod common_start;
#[path = "../implement_agent/common_state.rs"]
pub mod common_state;
#[cfg(test)]
#[path = "../implement_agent/common_tests.rs"]
mod common_tests;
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
#[path = "../implement_agent/quoting.rs"]
pub mod quoting;
pub mod record;
#[path = "../implement_agent/remove.rs"]
#[allow(dead_code)]
pub mod remove;
#[path = "../implement_agent/runner.rs"]
#[allow(dead_code)]
pub mod runner;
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
#[path = "../implement_agent/wide.rs"]
pub mod wide;
#[path = "../implement_agent/wprint.rs"]
pub mod wprint;

use args::Args;
use bash_text::{BashText, UnsupportedCodeset};
use childenv::{ScriptValues, Startup};
pub use common_start::strerror;
use common_start::{Moment, exit_code, prepare_signals, startup, trace_fd_warning};
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::review_agent as review_os;
use runner::WaitHook;
use shell::{Flow, Point, Shell, StopHook};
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

/// 旧版の変数・環境・今のフォルダ(終わりの部品も使うので、`Shell` が持つ)。
// `implement_agent` の側とは、持つ値と、環境の作り直しの再現の細かさが違うので、まとめない。両側で同じ関数は `common_start` にある。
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
// `implement_agent` の側とは、持つ値が違うので、まとめない(区間ごとに、旧版の変数が違う)。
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

// ここから `fix_environment` までは、`implement_agent` の側より細かい(代入のたびに名前を覚え、作り直す行を全部再現する)。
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

    /// 共用の部品の節目の知らせ。この側は、置換と起動のたびに、作り直す行を再現する。
    /// 新しい知らせを足したときに決め忘れないように、`_` は使わない。
    pub fn note(&mut self, moment: Moment) {
        let line = match moment {
            Moment::PhysPwdBefore => sites::PWD_P.line,
            Moment::PathTool(line) => line,
            Moment::PwdComsub => self.extra.place_line(),
            Moment::RealDir => sites::REAL_DIR_LINE,
            Moment::MkdirParents => sites::OUTSIDE_MKDIR.line,
            Moment::LexArray => {
                // ここから後の子には、`ln_out` は渡らない。
                self.arrays.push("ln_out");
                self.touch("ln_out");
                return;
            }
            Moment::PromptFile => {
                self.touch("PROMPT_FILE");
                return;
            }
            // 道具の置換は、`PathTool` の知らせで作り直す。
            Moment::PhysPwdDone | Moment::LogDirnameBefore | Moment::LogBasenameBefore => return,
        };
        self.rebuild_environment(line);
    }

    /// 途中で配列になった名前か。
    fn is_array(&self, name: &[u8]) -> bool {
        self.arrays.iter().any(|array| array.as_bytes() == name)
    }

    /// パスの値の作り直し(`wide`)に使う、字の区切りの規則。
    pub fn path_text(&self) -> Option<&BashText> {
        self.bash_codeset.as_ref().ok()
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

/// 検査専用入口の本体。argv はプログラム名を除いたもの(旧版と同じ並び)。終了値を返す(信号で
/// 終わるときは戻らない)。`stop` は止め所の呼び返し、`wait` は待ちに入った印の呼び返し、`prompt_out` は組み立てた
/// プロンプトを書くファイル(製品の入口はどれも `None`)。
// `implement_agent` の側に、104 行の `cat` のジョブの cwd の文・`prompt_out`・7・8・9 番の席取りは無い。同じ所は `common_start` にある。
pub fn main_entry(
    argv: &[OsString],
    stop: Option<StopHook>,
    wait: Option<WaitHook>,
    prompt_out: Option<OsString>,
) -> u8 {
    prepare_signals();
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
    let code = exit_code(run(&mut shell, &mut context, argv));
    shell.flush_all();
    code
}

// 旧版の手順そのものが `implement_agent` の側と違うので、まとめない。
fn run(shell: &mut Shell, context: &mut Context, argv: &[OsString]) -> Flow<u8> {
    args::parse(shell, argv)?;
    args::check(shell)?;
    common_state::log_file(shell, context)?;
    state::command_source(shell, context)?;
    state::split_flag(shell, context)?;
    if shell.world.args.dry_run {
        let timeout = common_state::dry_run_timeout(shell);
        shell.world.extra.set("TIMEOUT_BIN", timeout);
    } else {
        let timeout = runner::find_tool(shell)?;
        shell.world.extra.set("TIMEOUT_BIN", timeout);
    }
    shell.checkpoint()?;
    // 644〜646 行。
    shell.set_signal_traps();
    log_place::open(shell, context)?;
    common_record::absolute_prompt(shell)?;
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
            // 始めの行(ヘルプ照合が未実施)は、上の `not_checked` が出した。
            return Err(common_record::dry_run(shell, None, &judged.resolved));
        }
        shell.stop_point(Point::Boundary, false)?;
    }
    execute::run(shell, context)
}
