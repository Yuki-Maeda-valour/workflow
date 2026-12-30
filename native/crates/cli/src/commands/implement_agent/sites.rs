//! 失敗の場所の表。旧版(sha256 `9486ca07…`)の行番号と、その行の字面の一部と、ERR の罠が働くか。
//! bash の文(`implement-agent.sh: line <行>: …`)と ERR の罠の行(`…(終了コード <値>・行 <行>)`)は、
//! この表の行番号で出す。Rust のソースの行番号へ置き換えない。単体テストが、旧版のその行に字面が
//! あることを確かめる(`tests.rs`)。
// 表だけに置く場所(R4X-3 以降で使う行・ERR の働かない所)は、行の検査と固定期待で使う。
#![allow(dead_code)]

/// 失敗の場所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Site {
    /// 表の名前(固定期待と差し込み点で使う)。
    pub name: &'static str,
    /// 旧版の行番号(bash の文の `line <行>` と ERR の罠の行)。
    pub line: u32,
    /// `line` の行に含まれる字面の一部。
    pub text: &'static str,
    /// 失敗したときに ERR の罠が働くか(`if`・`||` の中では働かない)。
    pub errexit: bool,
}

const fn site(name: &'static str, line: u32, text: &'static str, errexit: bool) -> Site {
    Site {
        name,
        line,
        text,
        errexit,
    }
}

// ---- 起動・罠・終わりの部品 ----
pub const EXEC_SAVE: Site = site("exec-save", 136, "exec 9>&1 8>&2", true);
pub const EXIT_TRAP: Site = site("exit-trap", 152, "trap cleanup EXIT", true);
pub const DIE_ECHO: Site = site("die-echo", 275, "echo \"ERROR [$reason] $*\" >&2", true);
pub const ON_ERR_ECHO: Site = site(
    "on-err-echo",
    290,
    "echo \"ERROR [internal] 予期しない失敗(終了コード $oe_code・行 $oe_line)\" >&8 || true",
    false,
);
pub const ERR_TRAP: Site = site(
    "err-trap",
    305,
    "trap 'on_err \"$?\" \"$LINENO\"' ERR",
    true,
);
pub const USAGE: Site = site(
    "usage",
    308,
    "usage() { sed -n '2,/^# --- end usage ---$/p' \"$0\" | sed '$d' >&2; }",
    true,
);
pub const NEED_VAL_ECHO: Site = site(
    "need-val-echo",
    312,
    "echo \"ERROR [usage] $1 に値が必要です\" >&2",
    true,
);
pub const NEED_VAL_USAGE: Site = site("need-val-usage", 313, "    usage", true);
pub const UNKNOWN_ECHO: Site = site(
    "unknown-echo",
    330,
    "*) echo \"ERROR [usage] 不明な引数: $1\" >&2; usage; trap - ERR; exit 2 ;;",
    true,
);
pub const FAIL_USAGE_ECHO: Site = site(
    "fail-usage-echo",
    334,
    "fail_usage() { echo \"ERROR [usage] $*\" >&2; trap - ERR; exit 2; }",
    true,
);

// ---- 値の検査 ----
pub const PROMPT_FILE_TEST: Site = site("prompt-file-test", 348, "[ -f \"$PROMPT_FILE\" ]", false);
pub const GREP: Site = site(
    "grep",
    352,
    "if ! LC_ALL=C grep -q '[^[:space:]]' \"$PROMPT_FILE\" 2>/dev/null; then",
    false,
);
/// 352 行の `if` の終わり。一時的な `LC_ALL=C` を戻すときの setlocale の警告と、起動した `grep` が
/// 信号で死んだときの知らせの行は、この行番号で出る(基準の容器で測った)。
pub const GREP_END: Site = site("grep-end", 354, "fi", false);
pub const PROBE_TIMEOUT_TEST: Site = site(
    "probe-timeout-test",
    364,
    "[ \"$PROBE_TIMEOUT\" -gt 0 ] || fail_usage",
    false,
);
pub const RUN_TIMEOUT_TEST: Site = site(
    "run-timeout-test",
    365,
    "[ \"$RUN_TIMEOUT\" -gt 0 ] || fail_usage",
    false,
);

// ---- --log-file ----
pub const PWD_P: Site = site("pwd-p", 387, "PHYS_PWD=\"$(pwd -P)\"", true);
pub const DIRNAME: Site = site("dirname", 390, "LOG_DIR=\"$(dirname \"$LOG_FILE\")\"", true);
pub const BASENAME: Site = site(
    "basename",
    391,
    "LOG_NAME=\"$(basename \"$LOG_FILE\")\"",
    true,
);
pub const LOG_ENTRY: Site = site(
    "log-entry",
    396,
    "fail_usage \"--log-file のパスに既にエントリが在る: $LOG_NORM",
    true,
);

// ---- 既定表 ----
pub const NOT_IN_TABLE: Site = site(
    "not-in-table",
    443,
    "fail_usage \"ランナー '$RUNNER' は実装用既定表に無い",
    true,
);
pub const WRITE_FLAG_SHAPE: Site = site(
    "write-flag-shape",
    452,
    "[ \"${#WRITE_TOKENS[@]}\" -ge 2 ] || die 20 internal",
    true,
);
pub const PROBE_FLAG_SHAPE: Site = site(
    "probe-flag-shape",
    453,
    "[ \"${#PROBE_TOKENS[@]}\" -ge 2 ] || die 20 internal",
    true,
);
pub const TIMEOUT_CHECK: Site = site(
    "timeout-check",
    473,
    "if command -v timeout >/dev/null 2>&1 && timeout -k 1 1 true >/dev/null 2>&1; then",
    false,
);

// ---- 中止 ----
pub const ON_SIGNAL_ECHO: Site = site(
    "on-signal-echo",
    513,
    "echo \"ERROR [aborted] シグナル $os_sig を受信したため中止した",
    true,
);
pub const TRAP_TERM: Site = site("trap-term", 517, "trap 'on_signal TERM 143' TERM", true);
pub const TRAP_HUP: Site = site("trap-hup", 518, "trap 'on_signal HUP 129' HUP", true);
pub const TRAP_INT: Site = site("trap-int", 519, "trap 'on_signal INT 130' INT", true);

// ---- 保護領域の候補 ----
pub const REAL_DIR: Site = site(
    "real-dir",
    699,
    "real_dir() { ( cd \"$1\" 2>/dev/null && pwd -P ) || return 1; }",
    false,
);
pub const EXCL_TMP: Site = site(
    "excl-tmp",
    705,
    "EXCL_TMP=\"$(real_dir /tmp || true)\"",
    false,
);
pub const EXCL_TMPDIR: Site = site(
    "excl-tmpdir",
    707,
    "EXCL_TMPDIR=\"$(real_dir \"$TMPDIR\" || true)\"",
    false,
);
pub const EXCL_CWD: Site = site(
    "excl-cwd",
    708,
    "EXCL_CWD=\"$(real_dir \"$CWD\")\" || die 20 internal",
    true,
);
pub const CANDIDATE_CASE: Site = site(
    "candidate-case",
    712,
    "case \"$cand\" in \"\"|\"/.local/state\"|\"/.cache\") continue ;; esac",
    false,
);
/// 候補の `mkdir -p`。
pub const MKDIR: Site = site(
    "mkdir",
    715,
    "mkdir -p \"$cand\" 2>/dev/null || continue",
    false,
);
pub const NO_STATE_BASE: Site = site(
    "no-state-base",
    725,
    "[ -n \"$STATE_BASE\" ] || die 20 internal",
    true,
);

// ---- 保護領域・ログ・記録・判定(R4X-2) ----
pub const SWAP_NOTE_ECHO: Site = site(
    "swap-note-echo",
    194,
    "echo \"NOTE: ログのパスが走行中に差し替えられた: $LOG_",
    true,
);
pub const LOG_LINE: Site = site(
    "log-line",
    157,
    "if [ \"$LOG_FD_OPEN\" -eq 1 ]; then printf '%s\\n' \"$1\" >&7; fi",
    true,
);
pub const CLEANUP_RM: Site = site(
    "cleanup-rm",
    150,
    "if [ -n \"$STATE_DIR\" ]; then rm -rf \"$STATE_DIR\"; fi",
    true,
);
/// `CLEANUP_RM` の `rm` の字面(ジョブの知らせの行の最後)。
pub const CLEANUP_RM_TEXT: &[u8] = b"rm -rf \"$STATE_DIR\"";
pub const MODEL_PROBE: Site = site(
    "model-probe",
    260,
    "probe_read \"$(default_probe_model_re \"$RUNNER\")\"",
    true,
);
pub const VERSION_PROBE: Site = site(
    "version-probe",
    263,
    "probe_read \"$(default_probe_version_re \"$RUNNER\")\"",
    true,
);
pub const CHMOD: Site = site(
    "chmod",
    716,
    "chmod 700 \"$cand\" 2>/dev/null || true   # 機密を含みうる生出",
    false,
);
pub const MKTEMP: Site = site(
    "mktemp",
    726,
    "STATE_DIR=\"$(mktemp -d \"$STATE_BASE/implement-XXXXXX\")\" || die 20 inte",
    false,
);
pub const OPEN_NOCLOBBER: Site = site("open-noclobber", 737, "set -o noclobber", false);
pub const OPEN_LOG: Site = site(
    "open-log",
    738,
    "if { exec 7>\"$ol_path\"; } 2>/dev/null; then",
    false,
);
pub const OPEN_REGULAR: Site = site(
    "open-regular",
    740,
    "if [ -f /dev/fd/7 ]; then return 0; fi",
    false,
);
pub const OPEN_USAGE: Site = site(
    "open-usage",
    742,
    "fail_usage \"$PIN_LABEL のログを開けたが通常ファイルで",
    false,
);
pub const PIN_BASE_CD: Site = site(
    "pin-base-cd",
    767,
    "cd -P -- \"$pd_expect\" 2>/dev/null || fail_usage \"$PIN_LABEL の基点",
    false,
);
pub const PIN_BASE_PWD: Site = site("pin-base-pwd", 768, "pd_real=\"$(pwd -P)\"", true);
pub const PIN_MKDIR: Site = site(
    "pin-mkdir",
    779,
    "if ! mkdir -- \"$pd_seg\" 2>/dev/null; then",
    false,
);
pub const PIN_SEG_CD: Site = site(
    "pin-seg-cd",
    789,
    "cd -P -- \"./$pd_seg\" 2>/dev/null || fail_usage \"$PIN_LABEL へ入れ",
    false,
);
pub const PIN_SEG_PWD: Site = site("pin-seg-pwd", 791, "pd_real=\"$(pwd -P)\"", true);
pub const OUTSIDE_MKDIR: Site = site(
    "outside-mkdir",
    846,
    "mkdir -p -- \"$LOG_DIR\" 2>/dev/null \\",
    false,
);
pub const CD_BACK: Site = site(
    "cd-back",
    861,
    "cd \"$ORIG_PWD\" || die 20 internal \"元の作業ディレクトリへ",
    false,
);
pub const PWD_BACK: Site = site(
    "pwd-back",
    862,
    "[ \"$(pwd -P)\" = \"$PHYS_PWD\" ] || die 20 internal \"元の作業ディ",
    false,
);
pub const ABSOLUTE_PROMPT: Site = site(
    "absolute-prompt",
    868,
    "*) PROMPT_FILE=\"$(cd \"$(dirname \"$PROMPT_FILE\")\" && pwd -P)/$(basename",
    true,
);
pub const LOG_NOTE: Site = site("log-note", 875, "echo \"NOTE: ログ: $LOG_FILE\" >&2", true);
pub const HEAD_TITLE: Site = site(
    "head-title",
    878,
    "printf '# 外部ランナー実行記録(implementer): %s\\n\\n' \"$RUNNE",
    true,
);
pub const HEAD_DATE: Site = site(
    "head-date",
    879,
    "printf -- '- 実行日時: %s\\n' \"$(date '+%Y-%m-%d %H:%M:%S')\"",
    true,
);
pub const HEAD_RUNNER: Site = site(
    "head-runner",
    880,
    "printf -- '- ランナー: %s(実装用既定表: あり。既定表",
    true,
);
pub const HEAD_SOURCE: Site = site(
    "head-source",
    881,
    "printf -- '- コマンド出所: 実装用既定表(上書き経路な",
    true,
);
pub const HEAD_WRITE_FLAG: Site = site(
    "head-write-flag",
    882,
    "printf -- '- 書き込みフラグ(本実行): %s\\n' \"$WRITE_FLAG\"",
    true,
);
pub const HEAD_PROBE_FLAG: Site = site(
    "head-probe-flag",
    883,
    "printf -- '- プローブ用の読み取り専用フラグ(判定 4′",
    true,
);
pub const HEAD_CWD: Site = site(
    "head-cwd",
    884,
    "printf -- '- 渡した --cwd(本実行の書き込み範囲): %s\\n' \"$",
    true,
);
pub const HEAD_PROBE_CWD: Site = site(
    "head-probe-cwd",
    885,
    "printf -- '- プローブの cwd: %s(本実行と同じ。読み取り",
    true,
);
pub const HEAD_STATE_DIR: Site = site(
    "head-state-dir",
    886,
    "printf -- '- スクリプトの一時領域(保護領域): %s(本実",
    true,
);
pub const HEAD_PROMPT: Site = site(
    "head-prompt",
    887,
    "printf -- '- プロンプトファイル: %s\\n' \"$PROMPT_FILE\"",
    true,
);
pub const HEAD_TIMEOUT: Site = site(
    "head-timeout",
    888,
    "printf -- '- タイムアウト: ヘルプ照合 %s 秒 / プローブ",
    true,
);
pub const HEAD_ABORT: Site = site(
    "head-abort",
    890,
    "printf -- '- 中止の扱い: TERM / HUP / INT を受けたら外部",
    true,
);
pub const HEAD_LAUNCH: Site = site(
    "head-launch",
    891,
    "printf -- '- 起動形態: 呼び出し側は背景実行で起動す",
    true,
);
pub const HEAD_GIT: Site = site(
    "head-git",
    892,
    "printf -- '- git 操作: このスクリプトは git を呼ばない(",
    true,
);
pub const HEAD_LIMIT: Site = site(
    "head-limit",
    893,
    "printf -- '- 限界: プローブは読み取り専用モードで実",
    true,
);
pub const PROMPT_BYTES: Site = site(
    "prompt-bytes",
    899,
    "PROMPT_BYTES=\"$(wc -c <\"$PROMPT_FILE\" | tr -d ' ')\"",
    true,
);
pub const EFFECTIVE_BASENAME: Site = site(
    "effective-basename",
    678,
    "eb_b=\"$(basename \"$eb_tok\")\"",
    true,
);
pub const COMMAND_V: Site = site(
    "command-v",
    910,
    "command -v \"$BIN\" >/dev/null 2>&1 || die 3 not-found \"ランナー '$R",
    false,
);
pub const BIN_BASENAME: Site = site(
    "bin-basename",
    915,
    "BIN_BASE=\"$(basename \"$BIN\")\"",
    true,
);
pub const ARGV_CHECK: Site = site(
    "argv-check",
    932,
    "if ! tokens_in_argv \"$WRITE_NAME\" \"$WRITE_VALUE\"; then",
    false,
);
pub const HELP_CHECK: Site = site("help-check", 937, "if [ \"$DRY_RUN\" -eq 0 ]; then", false);
pub const DRY_RUN_PRINT: Site = site("dry-run-print", 972, "printf '%s\\n' \"$RESOLVED\"", true);

// ---- ヘルプ照合・プローブ・本実行(R4X-3) ----
pub const BLOCK_HEAD: Site = site(
    "block-head",
    163,
    "printf '\\n### %s\\n\\n```\\n' \"$1\"",
    true,
);
pub const BLOCK_CAT: Site = site("block-cat", 164, "cat \"$2\" 2>/dev/null || true", false);
pub const BLOCK_TAIL: Site = site("block-tail", 165, "printf '\\n```\\n'", true);
pub const BLOCK_FUNCTION: Site = site("block-function", 160, "log_block() {", false);
pub const ON_ERR_FUNCTION: Site = site("on-err-function", 282, "on_err() {", false);
pub const ON_ERR_CAT: Site = site(
    "on-err-cat",
    299,
    "cat \"$RAW_OUT\" >&9 2>/dev/null || true",
    false,
);
pub const TABLE_COMMAND: Site = site(
    "table-command",
    445,
    "TMPL=\"$(default_command \"$RUNNER\")\"",
    true,
);
pub const TABLE_WRITE: Site = site(
    "table-write",
    446,
    "WRITE_FLAG=\"$(default_writeflag \"$RUNNER\")\"",
    true,
);
pub const TABLE_PROBE: Site = site(
    "table-probe",
    447,
    "PROBE_FLAG=\"$(default_probe_flag \"$RUNNER\")\"",
    true,
);
pub const RUN_START: Site = site("run-start", 524, "rt_start=\"$(date +%s)\"", true);
pub const TIMEOUT_CHECK_SECOND: Site = site(
    "timeout-check-second",
    475,
    "elif command -v gtimeout >/dev/null 2>&1 && gtimeout -k 1 1 true",
    false,
);
pub const TIMEOUT_CHECK_END: Site = site("timeout-check-end", 477, "fi", false);
pub const KILL_TREE: Site = site("kill-tree", 478, "kill_tree() {", false);
pub const KILL_GRACE_SLEEP: Site = site("kill-grace-sleep", 486, "sleep \"$KILL_GRACE\"", true);
pub const ON_SIGNAL_FUNCTION: Site = site("on-signal-function", 496, "on_signal() {", false);
pub const ON_SIGNAL_CAT: Site = site(
    "on-signal-cat",
    511,
    "cat \"$RAW_OUT\" >&9 2>/dev/null || true",
    false,
);
pub const RUN_FUNCTION: Site = site("run-function", 522, "run_timeout() {", false);
pub const RUN_TOOL: Site = site(
    "run-tool",
    532,
    "\"$TIMEOUT_BIN\" -k \"$KILL_GRACE\" \"$rt_secs\" \"$@\" 7>&- 8>&- 9>&- &",
    false,
);
pub const RUN_TOOL_WAIT: Site = site(
    "run-tool-wait",
    534,
    "wait \"$CHILD_PID\" || rt_rc=$?",
    false,
);
pub const RUN_DIRECT: Site = site("run-direct", 548, "\"$@\" 7>&- 8>&- 9>&- &", false);
pub const RUN_SLEEP: Site = site("run-sleep", 560, "sleep 1", false);
pub const RUN_DIRECT_WAIT: Site = site(
    "run-direct-wait",
    564,
    "wait \"$rt_pid\" || rt_rc=$?",
    false,
);
pub const HELP_CREATE: Site = site("help-create", 939, ": >\"$HELP_OUT\"", true);
pub const HELP_RUN: Site = site(
    "help-run",
    941,
    "run_timeout \"$HELP_TIMEOUT\" \"$BIN\" --help >>\"$HELP_OUT\" 2>&1",
    false,
);
pub const HELP_GREP: Site = site(
    "help-grep",
    946,
    "if grep -qw -- \"$WRITE_NAME\" \"$HELP_OUT\" 2>/dev/null && grep",
    false,
);
pub const HELP_SUB_NAME: Site = site("help-sub-name", 949, "    case \"$SUB\" in", false);
pub const HELP_CHECK_END: Site = site("help-check-end", 967, "fi", false);
pub const HELP_SUB_RUN: Site = site(
    "help-sub-run",
    953,
    "run_timeout \"$HELP_TIMEOUT\" \"$BIN\" \"$SUB\" --help >>\"$HELP_OUT\"",
    false,
);
pub const HELP_SUB_GREP: Site = site(
    "help-sub-grep",
    957,
    "if grep -qw -- \"$WRITE_NAME\" \"$HELP_OUT\" 2>/dev/null && grep",
    false,
);
pub const PROBE_CD: Site = site(
    "probe-cd",
    995,
    "cd \"$PROBE_CWD\" || die 20 internal",
    false,
);
pub const PROBE_RUN: Site = site(
    "probe-run",
    996,
    "run_timeout \"$PROBE_TIMEOUT\" \"${CMD[@]}\" </dev/null",
    false,
);
pub const PROBE_CD_BACK: Site = site(
    "probe-cd-back",
    997,
    "cd \"$ORIG_PWD\" || die 20 internal",
    false,
);
pub const PROBE_FAIL_FUNCTION: Site = site("probe-fail-function", 1002, "probe_fail() {", false);
pub const PROBE_FAIL_CAT: Site = site(
    "probe-fail-cat",
    1006,
    "cat \"$PROBE_OUT\" 2>/dev/null || true",
    false,
);
pub const PROMPT_RAW_BYTES: Site = site(
    "prompt-raw-bytes",
    1022,
    "PROMPT_RAW_BYTES=\"$(wc -c <\"$PROMPT_FILE\" | tr -d ' ')\"",
    true,
);
pub const PROMPT_NONUL_BYTES: Site = site(
    "prompt-nonul-bytes",
    1023,
    "PROMPT_NONUL_BYTES=\"$(tr -d '\\000' <\"$PROMPT_FILE\" | wc -c",
    true,
);
pub const PROMPT_NUL_NOTE: Site = site(
    "prompt-nul-note",
    1026,
    "echo \"NOTE: プロンプトファイルに NUL バイトが含まれる。",
    true,
);
pub const PROMPT_TEXT: Site = site(
    "prompt-text",
    1029,
    "PROMPT_TEXT=\"$(cat \"$PROMPT_FILE\")\"",
    true,
);
pub const RUN_CD: Site = site("run-cd", 1034, "cd \"$CWD\" || die 20 internal", false);
pub const RUN_RUN: Site = site(
    "run-run",
    1035,
    "run_timeout \"$RUN_TIMEOUT\" \"${CMD[@]}\" </dev/null",
    false,
);
pub const RUN_CD_BACK: Site = site(
    "run-cd-back",
    1036,
    "cd \"$ORIG_PWD\" || die 20 internal",
    false,
);
pub const OUT_CAT_TIMEOUT: Site = site("out-cat-timeout", 1041, "cat \"$RAW_OUT\"", true);
pub const OUT_CAT_TIMEOUT_END: Site = site("out-cat-timeout-end", 1043, "fi", false);
pub const OUT_CAT_FAILED: Site = site("out-cat-failed", 1046, "cat \"$RAW_OUT\"", true);
pub const OUT_CAT_FAILED_END: Site = site("out-cat-failed-end", 1048, "fi", false);
pub const OUT_CAT_OK: Site = site("out-cat-ok", 1054, "cat \"$RAW_OUT\"", true);

/// bash の知らせの行(ジョブの行番号と、`jobs` の形に直した命令の字面)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Notice {
    pub line: u32,
    pub command: &'static [u8],
}

const fn notice(site: Site, command: &'static [u8]) -> Notice {
    Notice {
        line: site.line,
        command,
    }
}

/// `run_timeout`・`kill_tree` と、道具の確かめの行(基準の容器で測った)。
pub struct RunLines {
    /// 道具の確かめの行(1 つ目・2 つ目)と、信号で死んだときの知らせ。
    pub check: [u32; 2],
    pub check_notice: [Notice; 2],
    /// `timeout` の起動と、信号で死んだときの知らせ。
    pub tool: u32,
    pub tool_notice: Notice,
    /// 直接の起動・自分で死んだとき・`kill_tree` の後に死んでいたとき。
    pub direct: u32,
    pub direct_notice: Notice,
    /// 最初の生存の確かめより前に終わっていたとき(1 度も `sleep 1` に入らないので、564 行の `wait` が知らせる)。
    pub direct_early_notice: Notice,
    pub killed_notice: Notice,
    /// 道具で起動した子が、中止の処理の `kill_tree` の間に死んだとき。
    pub tool_killed_notice: Notice,
    /// 1 秒の待ちと、`kill_tree` の 5 秒の待ち。
    pub tick_notice: Notice,
    pub grace_notice: Notice,
}

const TOOL_TEXT: &[u8] = b"\"$TIMEOUT_BIN\" -k \"$KILL_GRACE\" \"$rt_secs\" \"$@\" 7>&- 8>&- 9>&-";
const DIRECT_TEXT: &[u8] = b"\"$@\" 7>&- 8>&- 9>&-";

pub const RUN: RunLines = RunLines {
    check: [TIMEOUT_CHECK.line, TIMEOUT_CHECK_SECOND.line],
    check_notice: [
        notice(TIMEOUT_CHECK_END, b"timeout -k 1 1 true > /dev/null 2>&1"),
        notice(TIMEOUT_CHECK_END, b"gtimeout -k 1 1 true > /dev/null 2>&1"),
    ],
    tool: RUN_TOOL.line,
    tool_notice: notice(RUN_TOOL_WAIT, TOOL_TEXT),
    direct: RUN_DIRECT.line,
    direct_notice: notice(RUN_FUNCTION, DIRECT_TEXT),
    direct_early_notice: notice(RUN_DIRECT_WAIT, DIRECT_TEXT),
    killed_notice: notice(KILL_TREE, DIRECT_TEXT),
    tool_killed_notice: notice(KILL_TREE, TOOL_TEXT),
    tick_notice: notice(RUN_FUNCTION, b"sleep 1"),
    grace_notice: notice(KILL_TREE, b"sleep \"$KILL_GRACE\""),
};

/// 1 つの `cat` の (環境の行, 信号で死んだときの知らせ)。
pub const BLOCK_CAT_NOTICE: Notice = notice(BLOCK_FUNCTION, b"cat \"$2\" 2> /dev/null");
const QUIET_RAW: &[u8] = b"cat \"$RAW_OUT\" 1>&9 2> /dev/null";
pub const ON_ERR_CAT_NOTICE: Notice = notice(ON_ERR_FUNCTION, QUIET_RAW);
pub const ON_SIGNAL_CAT_NOTICE: Notice = notice(ON_SIGNAL_FUNCTION, QUIET_RAW);
/// 途中までの生出力を stdout にも出す `cat`(想定外の失敗・中止)。stdout へ出さないスクリプトでは `None`。
pub const HALTED_CATS: Option<[(Site, Notice); 2]> = Some([
    (ON_ERR_CAT, ON_ERR_CAT_NOTICE),
    (ON_SIGNAL_CAT, ON_SIGNAL_CAT_NOTICE),
]);
pub const PROBE_FAIL_CAT_NOTICE: Notice =
    notice(PROBE_FAIL_FUNCTION, b"cat \"$PROBE_OUT\" 2> /dev/null");
pub const OUT_CAT_TIMEOUT_NOTICE: Notice = notice(OUT_CAT_TIMEOUT_END, b"cat \"$RAW_OUT\"");
pub const OUT_CAT_FAILED_NOTICE: Notice = notice(OUT_CAT_FAILED_END, b"cat \"$RAW_OUT\"");
pub const OUT_CAT_OK_NOTICE: Notice = notice(OUT_CAT_OK, b"cat \"$RAW_OUT\"");
const HELP_GREP_TEXT: [&[u8]; 2] = [
    b"grep -qw -- \"$WRITE_NAME\" \"$HELP_OUT\" 2> /dev/null",
    b"grep -qw -- \"$WRITE_VALUE\" \"$HELP_OUT\" 2> /dev/null",
];

/// ヘルプ照合の `grep` が信号で死んだときの知らせ。行は、1 回目と 2 回目の照合で違う(基準の容器で測った)。
pub fn help_grep_notices(line: u32) -> [Notice; 2] {
    let site = if line == HELP_GREP.line {
        HELP_CHECK_END
    } else {
        HELP_SUB_NAME
    };
    HELP_GREP_TEXT.map(|command| notice(site, command))
}

/// 表の全部(単体テストが旧版の行と照らす)。
pub const ALL: &[Site] = &[
    EXEC_SAVE,
    EXIT_TRAP,
    DIE_ECHO,
    ON_ERR_ECHO,
    ERR_TRAP,
    USAGE,
    NEED_VAL_ECHO,
    NEED_VAL_USAGE,
    UNKNOWN_ECHO,
    FAIL_USAGE_ECHO,
    PROMPT_FILE_TEST,
    GREP,
    GREP_END,
    PROBE_TIMEOUT_TEST,
    RUN_TIMEOUT_TEST,
    PWD_P,
    DIRNAME,
    BASENAME,
    LOG_ENTRY,
    NOT_IN_TABLE,
    WRITE_FLAG_SHAPE,
    PROBE_FLAG_SHAPE,
    TABLE_COMMAND,
    TABLE_WRITE,
    TABLE_PROBE,
    RUN_START,
    TIMEOUT_CHECK,
    ON_SIGNAL_ECHO,
    TRAP_TERM,
    TRAP_HUP,
    TRAP_INT,
    REAL_DIR,
    EXCL_TMP,
    EXCL_TMPDIR,
    EXCL_CWD,
    CANDIDATE_CASE,
    MKDIR,
    NO_STATE_BASE,
    SWAP_NOTE_ECHO,
    LOG_LINE,
    CLEANUP_RM,
    MODEL_PROBE,
    VERSION_PROBE,
    CHMOD,
    MKTEMP,
    OPEN_NOCLOBBER,
    OPEN_LOG,
    OPEN_REGULAR,
    OPEN_USAGE,
    PIN_BASE_CD,
    PIN_BASE_PWD,
    PIN_MKDIR,
    PIN_SEG_CD,
    PIN_SEG_PWD,
    OUTSIDE_MKDIR,
    CD_BACK,
    PWD_BACK,
    ABSOLUTE_PROMPT,
    LOG_NOTE,
    HEAD_TITLE,
    HEAD_DATE,
    HEAD_RUNNER,
    HEAD_SOURCE,
    HEAD_WRITE_FLAG,
    HEAD_PROBE_FLAG,
    HEAD_CWD,
    HEAD_PROBE_CWD,
    HEAD_STATE_DIR,
    HEAD_PROMPT,
    HEAD_TIMEOUT,
    HEAD_ABORT,
    HEAD_LAUNCH,
    HEAD_GIT,
    HEAD_LIMIT,
    PROMPT_BYTES,
    EFFECTIVE_BASENAME,
    COMMAND_V,
    BIN_BASENAME,
    ARGV_CHECK,
    HELP_CHECK,
    DRY_RUN_PRINT,
    BLOCK_HEAD,
    BLOCK_CAT,
    BLOCK_TAIL,
    BLOCK_FUNCTION,
    ON_ERR_FUNCTION,
    ON_ERR_CAT,
    TIMEOUT_CHECK_SECOND,
    TIMEOUT_CHECK_END,
    KILL_TREE,
    KILL_GRACE_SLEEP,
    ON_SIGNAL_FUNCTION,
    ON_SIGNAL_CAT,
    RUN_FUNCTION,
    RUN_TOOL,
    RUN_TOOL_WAIT,
    RUN_DIRECT,
    RUN_SLEEP,
    RUN_DIRECT_WAIT,
    HELP_CREATE,
    HELP_RUN,
    HELP_GREP,
    HELP_SUB_NAME,
    HELP_CHECK_END,
    HELP_SUB_RUN,
    HELP_SUB_GREP,
    PROBE_CD,
    PROBE_RUN,
    PROBE_CD_BACK,
    PROBE_FAIL_FUNCTION,
    PROBE_FAIL_CAT,
    PROMPT_RAW_BYTES,
    PROMPT_NONUL_BYTES,
    PROMPT_NUL_NOTE,
    PROMPT_TEXT,
    RUN_CD,
    RUN_RUN,
    RUN_CD_BACK,
    OUT_CAT_TIMEOUT,
    OUT_CAT_TIMEOUT_END,
    OUT_CAT_FAILED,
    OUT_CAT_FAILED_END,
    OUT_CAT_OK,
];
