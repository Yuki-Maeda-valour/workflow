//! 失敗の場所の表。旧版(sha256 `bfa322bc…`)の行番号と、その行の字面の一部と、ERR の罠が働くか。
//! bash の文(`review-agent.sh: line <行>: …`)と ERR の罠の行(`…(終了コード <値>・行 <行>)`)は、
//! この表の行番号で出す。Rust のソースの行番号へ置き換えない。単体テストが、旧版のその行に字面が
//! あることを確かめる(`tests.rs`)。
// 表だけに置く場所(R4X-5 で使う行・ERR の働かない所)は、行の検査で使う。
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

/// 104 行のコマンド置換の終わりの行(bash が、起動した後に環境の表を作り直すときの `LINENO`)。
pub const SCHEMA_END: u32 = 110;

// ---- 起動・罠・終わりの部品 ----
pub const SCHEMA_CAT: Site = site(
    "schema-cat",
    104,
    "SCHEMA_BLOCK=\"$(cat <<'SCHEMA_EOF'",
    true,
);
pub const CLEANUP_RM: Site = site(
    "cleanup-rm",
    113,
    "if [ -n \"$TMP_DIR\" ]; then rm -rf \"$TMP_DIR\"; fi",
    true,
);
/// `CLEANUP_RM` の `rm` の字面(ジョブの知らせの行の最後)。
pub const CLEANUP_RM_TEXT: &[u8] = b"rm -rf \"$TMP_DIR\"";
pub const EXEC_SAVE: Site = site("exec-save", 118, "exec 9>&1 8>&2", true);
pub const EXIT_TRAP: Site = site("exit-trap", 136, "trap cleanup EXIT", true);
pub const LOG_LINE: Site = site(
    "log-line",
    141,
    "if [ \"$LOG_FD_OPEN\" -eq 1 ]; then printf '%s\\n' \"$1\" >&7; fi",
    true,
);
pub const SWAP_NOTE_ECHO: Site = site(
    "swap-note-echo",
    178,
    "echo \"NOTE: ログのパスが走行中に差し替えられた: $LOG_",
    true,
);
pub const MODEL_PROBE: Site = site(
    "model-probe",
    243,
    "probe_read \"$(default_probe_model_re \"$RUNNER\")\"",
    true,
);
pub const VERSION_PROBE: Site = site(
    "version-probe",
    246,
    "probe_read \"$(default_probe_version_re \"$RUNNER\")\"",
    true,
);
pub const DIE_ECHO: Site = site("die-echo", 258, "echo \"ERROR [$reason] $*\" >&2", true);
pub const ON_ERR_ECHO: Site = site(
    "on-err-echo",
    273,
    "echo \"ERROR [internal] 予期しない失敗(終了コード $oe_code・行 $oe_line)\" >&8 || true",
    false,
);
pub const ERR_TRAP: Site = site(
    "err-trap",
    287,
    "trap 'on_err \"$?\" \"$LINENO\"' ERR",
    true,
);
pub const USAGE: Site = site(
    "usage",
    290,
    "usage() { sed -n '2,/^# --- end usage ---$/p' \"$0\" | sed '$d' >&2; }",
    true,
);
pub const NEED_VAL_ECHO: Site = site(
    "need-val-echo",
    294,
    "echo \"ERROR [usage] $1 に値が必要です\" >&2",
    true,
);
pub const NEED_VAL_USAGE: Site = site("need-val-usage", 295, "    usage", true);
pub const UNKNOWN_ECHO: Site = site(
    "unknown-echo",
    315,
    "*) echo \"ERROR [usage] 不明な引数: $1\" >&2; usage; trap - ERR; exit 2 ;;",
    true,
);
pub const FAIL_USAGE_ECHO: Site = site(
    "fail-usage-echo",
    319,
    "fail_usage() { echo \"ERROR [usage] $*\" >&2; trap - ERR; exit 2; }",
    true,
);
// ---- 値の検査 ----
pub const PROBE_TIMEOUT_TEST: Site = site(
    "probe-timeout-test",
    347,
    "[ \"$PROBE_TIMEOUT\" -gt 0 ] || fail_usage",
    false,
);
pub const RUN_TIMEOUT_TEST: Site = site(
    "run-timeout-test",
    348,
    "[ \"$RUN_TIMEOUT\" -gt 0 ] || fail_usage",
    false,
);
// ---- --log-file と、起動コマンドの出所 ----
pub const PWD_P: Site = site("pwd-p", 370, "PHYS_PWD=\"$(pwd -P)\"", true);
pub const DIRNAME: Site = site("dirname", 373, "LOG_DIR=\"$(dirname \"$LOG_FILE\")\"", true);
pub const BASENAME: Site = site(
    "basename",
    374,
    "LOG_NAME=\"$(basename \"$LOG_FILE\")\"",
    true,
);
pub const READ_FLAG: Site = site(
    "read-flag",
    443,
    "read -r -a RO_TOKENS <<<\"$READONLY_FLAG\"",
    true,
);
pub const EMPTY_FLAG: Site = site(
    "empty-flag",
    444,
    "[ \"${#RO_TOKENS[@]}\" -gt 0 ] || die 5 no-readonly",
    true,
);
pub const TIMEOUT_CHECK: Site = site(
    "timeout-check",
    457,
    "if command -v timeout >/dev/null 2>&1 && timeout -k 1 1 true",
    false,
);
// ---- コマンドの組み立てと照合 ----
pub const READ_TEMPLATE: Site = site(
    "read-template",
    527,
    "read -r -a bc_words <<<\"$TMPL\"",
    true,
);
pub const CUT: Site = site("cut", 567, "cut -c1-60", false);
pub const EFFECTIVE_BASENAME: Site = site(
    "effective-basename",
    612,
    "eb_b=\"$(basename \"$eb_tok\")\"",
    true,
);
pub const FIRST_BASENAME: Site = site(
    "first-basename",
    618,
    "printf '%s' \"$(basename \"${CMD[0]}\")\"",
    false,
);
// ---- 中止 ----
pub const ON_SIGNAL_ECHO: Site = site(
    "on-signal-echo",
    640,
    "echo \"ERROR [aborted] シグナル $os_sig を受信したため中止した",
    true,
);
pub const TRAP_TERM: Site = site("trap-term", 644, "trap 'on_signal TERM 143' TERM", true);
pub const TRAP_HUP: Site = site("trap-hup", 645, "trap 'on_signal HUP 129' HUP", true);
pub const TRAP_INT: Site = site("trap-int", 646, "trap 'on_signal INT 130' INT", true);
// ---- ログの置き場 ----
pub const OPEN_NOCLOBBER: Site = site("open-noclobber", 657, "set -o noclobber", false);
pub const OPEN_LOG: Site = site(
    "open-log",
    658,
    "if { exec 7>\"$ol_path\"; } 2>/dev/null; then",
    false,
);
pub const OPEN_REGULAR: Site = site(
    "open-regular",
    660,
    "if [ -f /dev/fd/7 ]; then return 0; fi",
    false,
);
pub const OPEN_USAGE: Site = site(
    "open-usage",
    662,
    "fail_usage \"$PIN_LABEL のログを開けたが通常ファイルで",
    false,
);
pub const REAL_DIR: Site = site(
    "real-dir",
    685,
    "real_dir() { ( cd \"$1\" 2>/dev/null && pwd -P ) || return 1; }",
    false,
);
pub const PIN_BASE_CD: Site = site(
    "pin-base-cd",
    688,
    "cd -P -- \"$pd_expect\" 2>/dev/null || fail_usage \"$PIN_LABEL の基点",
    false,
);
pub const PIN_BASE_PWD: Site = site("pin-base-pwd", 689, "pd_real=\"$(pwd -P)\"", true);
pub const PIN_MKDIR: Site = site(
    "pin-mkdir",
    700,
    "if ! mkdir -- \"$pd_seg\" 2>/dev/null; then",
    false,
);
pub const PIN_SEG_CD: Site = site(
    "pin-seg-cd",
    710,
    "cd -P -- \"./$pd_seg\" 2>/dev/null || fail_usage \"$PIN_LABEL へ入れ",
    false,
);
pub const PIN_SEG_PWD: Site = site("pin-seg-pwd", 712, "pd_real=\"$(pwd -P)\"", true);
pub const PIN_SEG_CHECK: Site = site(
    "pin-seg-check",
    713,
    "[ \"$pd_real\" = \"$pd_expect\" ] || fail_usage",
    false,
);
pub const OUTSIDE_MKDIR: Site = site(
    "outside-mkdir",
    765,
    "mkdir -p -- \"$LOG_DIR\" 2>/dev/null",
    false,
);
pub const CD_BACK: Site = site(
    "cd-back",
    780,
    "cd \"$ORIG_PWD\" || die 20 internal \"元の作業ディレクトリへ",
    false,
);
pub const PWD_BACK: Site = site(
    "pwd-back",
    781,
    "[ \"$(pwd -P)\" = \"$PHYS_PWD\" ] || die 20 internal \"元の作業ディ",
    false,
);
// ---- 記録の頭 ----
pub const ABSOLUTE_PROMPT: Site = site(
    "absolute-prompt",
    787,
    "*) PROMPT_FILE=\"$(cd \"$(dirname \"$PROMPT_FILE\")\" && pwd -P)/$(basename",
    true,
);
pub const LOG_EF: Site = site(
    "log-ef",
    792,
    "if [ /dev/fd/7 -ef \"$LOG_FILE\" ]; then LOG_EF_OK=1; fi",
    false,
);
pub const LOG_NOTE: Site = site("log-note", 794, "echo \"NOTE: ログ: $LOG_FILE\" >&2", true);
pub const HEAD_TITLE: Site = site(
    "head-title",
    797,
    "printf '# 外部ランナー実行記録: %s\\n\\n' \"$RUNNER\"",
    true,
);
pub const HEAD_DATE: Site = site(
    "head-date",
    798,
    "printf -- '- 実行日時: %s\\n' \"$(date '+%Y-%m-%d %H:%M:%S')\"",
    true,
);
pub const HEAD_RUNNER: Site = site(
    "head-runner",
    799,
    "printf -- '- ランナー: %s(既定表: %s)\\n' \"$RUNNER\"",
    true,
);
pub const HEAD_SOURCE: Site = site(
    "head-source",
    800,
    "printf -- '- コマンド出所: %s\\n' \"$CMD_SOURCE\"",
    true,
);
pub const HEAD_APPROVAL: Site = site(
    "head-approval",
    801,
    "printf -- '- 上書きの承認前提: %s\\n'",
    true,
);
pub const HEAD_FLAG: Site = site(
    "head-flag",
    802,
    "printf -- '- 読み取り専用フラグ: %s\\n' \"$READONLY_FLAG\"",
    true,
);
pub const HEAD_CWD: Site = site(
    "head-cwd",
    803,
    "printf -- '- 実行ディレクトリ: %s\\n' \"${CWD:-$(pwd)}\"",
    true,
);
pub const HEAD_PROMPT: Site = site(
    "head-prompt",
    804,
    "printf -- '- プロンプトファイル: %s\\n' \"$PROMPT_FILE\"",
    true,
);
pub const HEAD_TIMEOUT: Site = site(
    "head-timeout",
    805,
    "printf -- '- タイムアウト: プローブ %s 秒 / 本実行 %s 秒(TERM → %s 秒 → KILL)\\n'",
    true,
);
pub const HEAD_TARGETS: Site = site("head-targets", 806, "printf -- '- 渡した対象: %s\\n'", true);
pub const OVERRIDE_NOTE: Site = site(
    "override-note",
    810,
    "echo \"NOTE: 起動コマンドを上書きしています(profile 由来ではなく",
    true,
);
// ---- プロンプトの組み立て ----
pub const PROMPT_TEXT: Site = site(
    "prompt-text",
    817,
    "PROMPT_TEXT=\"$(cat \"$PROMPT_FILE\")\"",
    true,
);
pub const SCHEMA_NOTE: Site = site(
    "schema-note",
    851,
    "log_line \"- スキーマ指示: $SCHEMA_NOTE\"",
    true,
);
pub const PROMPT_BYTES: Site = site(
    "prompt-bytes",
    853,
    "PROMPT_BYTES=\"$(printf '%s' \"$PROMPT_TEXT\" | wc -c | tr -d ' ')\"",
    true,
);
pub const PROMPT_TOO_LARGE: Site = site(
    "prompt-too-large",
    855,
    "die 12 prompt-too-large \"プロンプトが ${PROMPT_BYTES} バイトで上限",
    true,
);
// ---- 判定・境界・dry-run ----
pub const EFFECTIVE_BIN: Site = site("effective-bin", 868, "EFF_BIN=\"$(effective_bin)\"", true);
pub const RESOLVED: Site = site("resolved", 869, "RESOLVED=\"$(quote_cmd)\"", true);
pub const COMMAND_V: Site = site(
    "command-v",
    871,
    "command -v \"$BIN\" >/dev/null 2>&1 || die 3 not-found",
    false,
);
pub const BIN_BASENAME: Site = site(
    "bin-basename",
    876,
    "[ \"$HOST_CLI\" = \"$(basename \"$BIN\")\" ]",
    false,
);
pub const ARGV_CHECK: Site = site(
    "argv-check",
    883,
    "readonly_in_argv || die 5 no-readonly",
    false,
);
pub const HELP_CHECK: Site = site(
    "help-check",
    886,
    "if [ \"$KNOWN\" -eq 1 ] && [ \"$DRY_RUN\" -eq 0 ]; then",
    false,
);
pub const NOT_CHECKED: Site = site(
    "not-checked",
    918,
    "log_line \"- 読み取り専用フラグ(ヘルプ照合): 未実施",
    true,
);
pub const DRY_RUN_PRINT: Site = site("dry-run-print", 924, "printf '%s\\n' \"$RESOLVED\"", true);

/// 表の全部(単体テストが旧版の行と照らす)。
pub const ALL: &[Site] = &[
    SCHEMA_CAT,
    CLEANUP_RM,
    EXEC_SAVE,
    EXIT_TRAP,
    LOG_LINE,
    SWAP_NOTE_ECHO,
    MODEL_PROBE,
    VERSION_PROBE,
    DIE_ECHO,
    ON_ERR_ECHO,
    ERR_TRAP,
    USAGE,
    NEED_VAL_ECHO,
    NEED_VAL_USAGE,
    UNKNOWN_ECHO,
    FAIL_USAGE_ECHO,
    PROBE_TIMEOUT_TEST,
    RUN_TIMEOUT_TEST,
    PWD_P,
    DIRNAME,
    BASENAME,
    READ_FLAG,
    EMPTY_FLAG,
    TIMEOUT_CHECK,
    READ_TEMPLATE,
    CUT,
    EFFECTIVE_BASENAME,
    FIRST_BASENAME,
    ON_SIGNAL_ECHO,
    TRAP_TERM,
    TRAP_HUP,
    TRAP_INT,
    OPEN_NOCLOBBER,
    OPEN_LOG,
    OPEN_REGULAR,
    OPEN_USAGE,
    REAL_DIR,
    PIN_BASE_CD,
    PIN_BASE_PWD,
    PIN_MKDIR,
    PIN_SEG_CD,
    PIN_SEG_PWD,
    PIN_SEG_CHECK,
    OUTSIDE_MKDIR,
    CD_BACK,
    PWD_BACK,
    ABSOLUTE_PROMPT,
    LOG_EF,
    LOG_NOTE,
    HEAD_TITLE,
    HEAD_DATE,
    HEAD_RUNNER,
    HEAD_SOURCE,
    HEAD_APPROVAL,
    HEAD_FLAG,
    HEAD_CWD,
    HEAD_PROMPT,
    HEAD_TIMEOUT,
    HEAD_TARGETS,
    OVERRIDE_NOTE,
    PROMPT_TEXT,
    SCHEMA_NOTE,
    PROMPT_BYTES,
    PROMPT_TOO_LARGE,
    EFFECTIVE_BIN,
    RESOLVED,
    COMMAND_V,
    BIN_BASENAME,
    ARGV_CHECK,
    HELP_CHECK,
    NOT_CHECKED,
    DRY_RUN_PRINT,
];
