//! 失敗の場所の表。旧版(sha256 `3f31dad7…`)の行番号と、その行の字面の一部と、ERR の罠が働くか。
//! bash の文(`implement-guard.sh: line <行>: …`)と ERR の罠の行(`…(終了コード <値>・行 <行>)`)は、
//! この表の行番号で出す。Rust のソースの行番号へ置き換えない。単体テストが、旧版のその行に字面が
//! あることを確かめる(`tests.rs`)。
// 表だけに置く場所(道具の地点・ERR の働かない所)は、行の検査と固定期待で使う。
#![allow(dead_code)]

/// 失敗の場所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Site {
    /// 表の名前(固定期待と差し込み点で使う)。
    pub name: &'static str,
    /// 旧版の行番号(bash の文の `line <行>` と ERR の罠の行)。
    pub line: u32,
    /// ERR の罠の `$LINENO`(多くは `line` と同じ。ループのリダイレクトは違う)。
    pub err_line: u32,
    /// `line` の行に含まれる字面の一部。
    pub text: &'static str,
    /// 失敗したときに ERR の罠が働くか(`if`・`||` の中では働かない)。
    pub errexit: bool,
}

const fn site(name: &'static str, line: u32, text: &'static str, errexit: bool) -> Site {
    Site {
        name,
        line,
        err_line: line,
        text,
        errexit,
    }
}

// ---- 起動・罠・使い方 ----
pub const DEV_NULL: Site = site("dev-null", 218, "exec </dev/null", true);
pub const ON_SIGNAL_PRINTF: Site = site(
    "on-signal-printf",
    318,
    "printf 'RESTORED=no\\nTOUCHED=%s\\nTEMP=none\\nREASON=interrupted\\n'",
    true,
);
pub const ERR_TRAP_ECHO: Site = site(
    "err-trap-echo",
    324,
    "trap 'ec=$?; echo \"ERROR [internal]",
    true,
);
pub const USAGE: Site = site(
    "usage",
    327,
    "usage() { sed -n '2,/^# --- end usage ---$/p'",
    true,
);
pub const FAIL_USAGE_ECHO: Site = site(
    "fail-usage-echo",
    329,
    "fail_usage() { echo \"ERROR [usage] $*\" >&2",
    true,
);
pub const FAIL_INTERNAL_ECHO: Site = site(
    "fail-internal-echo",
    330,
    "fail_internal() { echo \"ERROR [internal] $*\" >&2",
    true,
);
pub const ARG_ERROR_ECHO: Site = site(
    "arg-error-echo",
    350,
    "arg_error() { echo \"ERROR [usage] $*\" >&2; usage;",
    true,
);
pub const NEED_VAL_ECHO: Site = site(
    "need-val-echo",
    360,
    "echo \"ERROR [usage] $1 に値が必要です\" >&2",
    true,
);
pub const NEED_VAL_USAGE: Site = site("need-val-usage", 361, "    usage", true);
pub const HELP_SUBCOMMAND: Site = site(
    "help-subcommand",
    3126,
    "-h|--help) usage; trap - ERR; exit 0 ;;",
    true,
);
pub const HELP_ARGUMENT: Site = site(
    "help-argument",
    3137,
    "-h|--help) usage; trap - ERR; exit 0 ;;",
    true,
);

// ---- 記録の読み取り ----
pub const CUNQUOTE_PRINTF: Site = site("cunquote-printf", 485, "printf -v ch \"\\\\$oct\"", true);
pub const STATE_FAIL_CONFIG: Site = site(
    "state-fail-config-check",
    2321,
    "config-check) echo \"ERROR [$reason] $*\" >&2; printf 'RESULT=incomparable\\nREASON=%s\\nGIT_SKIPPED=yes\\n'",
    true,
);
pub const STATE_FAIL_COMPARE: Site = site(
    "state-fail-compare",
    2322,
    "compare) echo \"ERROR [$reason] $*\" >&2; emit_incomparable \"$reason\"",
    true,
);
pub const STATE_FAIL_TASKMD: Site = site(
    "state-fail-taskmd-diff",
    2323,
    "taskmd-diff) echo \"ERROR [digest] $*\" >&2; printf 'REASON=digest\\n'",
    true,
);
pub const STATE_FAIL_RESTORE: Site = site(
    "state-fail-restore-taskmd",
    2324,
    "restore-taskmd) echo \"ERROR [digest] $*\" >&2; printf 'RESTORED=no\\nTOUCHED=none\\nTEMP=none\\nREASON=digest\\n'",
    true,
);
/// `load_meta` の 1 つ目のループのリダイレクト。bash は関数の始まりの行で文を出し、ERR の罠は
/// 直前の単純な命令(`META=()`)の行になる(基準の容器で測った)。
pub const LOAD_META_OPEN_META: Site = Site {
    name: "load-meta-open-4-meta",
    line: 2346,
    err_line: 2348,
    text: "load_meta() {",
    errexit: true,
};
/// `load_meta` の 2 つ目のループのリダイレクト(ERR の罠は `TM=()` の行)。
pub const LOAD_META_OPEN_TASKMD: Site = Site {
    name: "load-meta-open-taskmd",
    line: 2346,
    err_line: 2355,
    text: "load_meta() {",
    errexit: true,
};
pub const LOAD_META_NOTE: Site = site(
    "load-meta-note",
    2383,
    "echo \"NOTE: --cwd が存在しない",
    true,
);
pub const VERIFY_TASKMD_READ: Site = site(
    "verify-taskmd-read",
    2398,
    "IFS=$'\\t' read -r kind mode val pf <\"$STATE/manifest.tsv\" || return 1",
    false,
);
pub const EMIT_INCOMPARABLE_HEAD: Site = site(
    "emit-incomparable-head",
    2746,
    "printf 'RESULT=incomparable\\nWORKTREE_CHANGED=unknown\\nGITMETA_CHANGED=%s\\n' \"$gm\"",
    true,
);
pub const EMIT_INCOMPARABLE_REASON: Site = site(
    "emit-incomparable-reason",
    2747,
    "printf 'REASON=%s\\n' \"$1\"",
    true,
);
pub const EMIT_INCOMPARABLE_SKIPPED: Site = site(
    "emit-incomparable-skipped",
    2748,
    "then printf 'GIT_SKIPPED=yes\\n'",
    true,
);

// ---- 一時フォルダ ----
pub const MKTEMP_CONFIG_CHECK: Site = site(
    "mktemp-config-check",
    2785,
    "WORK=\"$(mktemp -d \"$STATE/.work-XXXXXX\")\"",
    false,
);
pub const MKTEMP_COMPARE: Site = site(
    "mktemp-compare",
    2951,
    "WORK=\"$(mktemp -d \"$STATE/.work-XXXXXX\")\"",
    false,
);
pub const MKTEMP_TASKMD: Site = site(
    "mktemp-taskmd-diff",
    3001,
    "WORK=\"$(mktemp -d \"$STATE/.work-XXXXXX\")\"",
    false,
);

// ---- taskmd-diff ----
pub const TASKMD_BODY_ECHO: Site =
    site("taskmd-body-echo", 3004, "echo \"ERROR [taskmd-body]", true);
pub const TASKMD_BODY_PRINTF: Site = site(
    "taskmd-body-printf",
    3005,
    "printf 'REASON=taskmd-body\\n'",
    true,
);
pub const MAPPING_ECHO: Site = site(
    "mapping-echo",
    3015,
    "echo \"NOTE: タスク MD の選択パスと実体の対応が変わった",
    true,
);
pub const MAPPING_PRINTF: Site = site(
    "mapping-printf",
    3016,
    "printf 'TASKMD=mapping-changed\\nDOD=%s\\n'",
    true,
);
pub const SAME_PRINTF: Site = site(
    "same-printf",
    3022,
    "printf 'TASKMD=same\\nDOD=%s\\n'",
    true,
);
pub const STAT_SIZE_BEFORE: Site = site(
    "stat-size-before",
    3028,
    "s1=\"$(stat_size \"$STATE/taskmd-body\")\" || s1=\"a\"",
    false,
);
pub const STAT_SIZE_AFTER: Site = site(
    "stat-size-after",
    3029,
    "s2=\"$(stat_size \"$real_now\")\" || s2=\"b\"",
    false,
);
pub const SED_BEFORE: Site = site(
    "sed-before",
    3030,
    "LC_ALL=C sed -E \"$NORM_SED\" <\"$STATE/taskmd-body\" >\"$WORK/before.norm\"",
    true,
);
pub const SED_AFTER: Site = site(
    "sed-after",
    3031,
    "LC_ALL=C sed -E \"$NORM_SED\" <\"$real_now\" >\"$WORK/after.norm\"",
    true,
);
pub const CHECKS_ONLY_PRINTF: Site = site(
    "checks-only-printf",
    3033,
    "printf 'TASKMD=checks-only\\nDOD=%s\\n'",
    true,
);
pub const BODY_CHANGED_ECHO: Site = site(
    "body-changed-echo",
    3037,
    "echo \"NOTE: タスク MD の要件本文が変わっている",
    true,
);
pub const BODY_CHANGED_PRINTF: Site = site(
    "body-changed-printf",
    3038,
    "printf 'TASKMD=body-changed\\nDOD=%s\\n'",
    true,
);

// ---- restore-taskmd ----
pub const RESTORE_FAIL_ECHO: Site = site(
    "restore-fail-echo",
    3046,
    "echo \"ERROR [$reason] $*\" >&2",
    true,
);
pub const RESTORE_FAIL_PRINTF: Site = site(
    "restore-fail-printf",
    3047,
    "printf 'RESTORED=no\\nTOUCHED=%s\\nTEMP=%s\\nREASON=%s\\n'",
    true,
);
pub const RESTORE_READ: Site = site(
    "restore-read",
    3069,
    "if ! IFS=$'\\t' read -r kind mode val pf extra <\"$STATE/manifest.tsv\"; then",
    false,
);

// ---- cleanup と所属の印 ----
pub const MARK_UNCERTAIN_ECHO: Site = site(
    "mark-uncertain-echo",
    2592,
    "所属の印が残ったか確かめられない",
    true,
);
pub const MARK_NOT_OURS_ECHO: Site = site(
    "mark-not-ours-echo",
    2599,
    "確かめられないものが在る(消さない)",
    true,
);
pub const MARK_REMOVE_FAIL_ECHO: Site = site(
    "mark-remove-fail-echo",
    2603,
    "所属の印を消せない(機密を含まないので手で消してよい)",
    true,
);
pub const MARK_REMOVED_ECHO: Site = site(
    "mark-removed-echo",
    2607,
    "echo \"NOTE: 所属の印を消した:",
    true,
);
pub const CLEANUP_RM: Site = site(
    "cleanup-rm",
    3117,
    "rm -rf -- \"$STATE\" || fail_internal",
    false,
);
pub const CLEANUP_NOTE: Site = site("cleanup-note", 3118, "echo \"NOTE: 保護領域を消した:", true);

/// 表の全部(単体テストが旧版の行と照らす)。
pub const ALL: &[Site] = &[
    DEV_NULL,
    ON_SIGNAL_PRINTF,
    ERR_TRAP_ECHO,
    USAGE,
    FAIL_USAGE_ECHO,
    FAIL_INTERNAL_ECHO,
    ARG_ERROR_ECHO,
    NEED_VAL_ECHO,
    NEED_VAL_USAGE,
    HELP_SUBCOMMAND,
    HELP_ARGUMENT,
    CUNQUOTE_PRINTF,
    STATE_FAIL_CONFIG,
    STATE_FAIL_COMPARE,
    STATE_FAIL_TASKMD,
    STATE_FAIL_RESTORE,
    LOAD_META_OPEN_META,
    LOAD_META_OPEN_TASKMD,
    LOAD_META_NOTE,
    VERIFY_TASKMD_READ,
    EMIT_INCOMPARABLE_HEAD,
    EMIT_INCOMPARABLE_REASON,
    EMIT_INCOMPARABLE_SKIPPED,
    MKTEMP_CONFIG_CHECK,
    MKTEMP_COMPARE,
    MKTEMP_TASKMD,
    TASKMD_BODY_ECHO,
    TASKMD_BODY_PRINTF,
    MAPPING_ECHO,
    MAPPING_PRINTF,
    SAME_PRINTF,
    STAT_SIZE_BEFORE,
    STAT_SIZE_AFTER,
    SED_BEFORE,
    SED_AFTER,
    CHECKS_ONLY_PRINTF,
    BODY_CHANGED_ECHO,
    BODY_CHANGED_PRINTF,
    RESTORE_FAIL_ECHO,
    RESTORE_FAIL_PRINTF,
    RESTORE_READ,
    MARK_UNCERTAIN_ECHO,
    MARK_NOT_OURS_ECHO,
    MARK_REMOVE_FAIL_ECHO,
    MARK_REMOVED_ECHO,
    CLEANUP_RM,
    CLEANUP_NOTE,
];

// ---- S3I-B: take ----
// 行の字面は旧版のその行の先頭の 50 字ほど(単体テストが照らす)。
pub const DEGRADE_ECHO: Site = site("degrade-echo", 353, "echo \"ERROR [$reason] $*\" >&2", true);
pub const FAIL_CONFIG_ORIGIN_1: Site = site(
    "fail-config-origin-1",
    341,
    "echo \"ERROR [internal] 設定の出典を安全に収集・保存できない: $deta",
    true,
);
pub const FAIL_CONFIG_ORIGIN_2: Site = site(
    "fail-config-origin-2",
    342,
    "echo \"NOTE: 選べる実行条件 1: その読み込み先が system 設定として読まれる",
    true,
);
pub const FAIL_CONFIG_ORIGIN_3: Site = site(
    "fail-config-origin-3",
    343,
    "echo \"NOTE: 選べる実行条件 2: 設定の読み込み先をすべて保持候補にできる Git ",
    true,
);
pub const FAIL_CONFIG_ORIGIN_4: Site = site(
    "fail-config-origin-4",
    345,
    "echo \"NOTE: 選べる実行条件 3: /etc/gitconfig などの system",
    true,
);
pub const CLEANUP_MARK_LEFT: Site = site(
    "cleanup-mark-left",
    310,
    "own) echo \"NOTE: 所属の印を消せずに残った(対応する記録は消したので、開始前の確",
    true,
);
pub const CLEANUP_MARK_OTHER: Site = site(
    "cleanup-mark-other",
    311,
    "*) echo \"NOTE: 所属の印の名前に、自分の印と確かめられないエントリが残った(消さな",
    true,
);
pub const WRITE_GENERATED: Site = site(
    "write-generated",
    763,
    "printf '%s' \"$content\" >\"$target\"",
    false,
);
pub const INIT_PARSER_CONFIG: Site = site(
    "init-parser-config",
    778,
    ": >\"$CONFIG_PARSE_CWD/repo.git/config\" || return",
    false,
);
pub const INIT_PARSER_HEAD: Site = site(
    "init-parser-head",
    779,
    "printf 'ref: refs/heads/guard\\n' >\"$CONFIG_PARSE",
    false,
);
pub const PROBE_DEPTH_TEST: Site = site(
    "probe-depth-test",
    791,
    "[ \"${CONFIG_DEPTH_PROBED:-0}\" -eq 0 ] || return 0",
    false,
);
pub const PROBE_DEPTH_FIRST: Site = site(
    "probe-depth-first",
    803,
    "if isolated_config_git config --file \"$CONFIG_PA",
    false,
);
pub const PROBE_DEPTH_SECOND: Site = site(
    "probe-depth-second",
    815,
    "isolated_config_git config --file \"$CONFIG_PARSE",
    false,
);
pub const RESERVE_READ_SIZE: Site = site(
    "reserve-read-size",
    718,
    "size=\"$(config_target_size \"$1\" 2>/dev/null)\"",
    false,
);
pub const PROBE_DEPTH_CAT: Site = site(
    "probe-depth-cat",
    816,
    "[ \"$(cat \"$WORK/depth.out\")\" = reached ] || retu",
    false,
);
pub const HELD_BRANCH_CAT: Site = site(
    "held-branch-cat",
    833,
    "raw=\"$(cat -- \"$p\")\" || return 1",
    false,
);
pub const EDGE_ACTIVE_GIT: Site = site(
    "edge-active-git",
    868,
    "if isolated_config_git config --file \"$CONFIG_PA",
    false,
);
pub const EDGE_ACTIVE_CAT: Site = site(
    "edge-active-cat",
    870,
    "0) [ \"$(cat \"$WORK/condition.out\")\" = active ] |",
    false,
);
pub const PLAN_HEAD: Site = site(
    "plan-head",
    883,
    "printf 'ref: %s\\n' \"$CONFIG_BRANCH\" >\"$CONFIG_PA",
    false,
);
pub const DRAIN_CANDIDATE: Site = site(
    "drain-candidate",
    1101,
    "printf 'candidate\\t%s\\n' \"$(path_field \"$p\")\" >>",
    false,
);
pub const ADMIN_READ_CAT: Site = site(
    "admin-read-cat",
    1124,
    "ADMIN_TEXT=\"$(cat -- \"$p\")\" || return 1",
    false,
);
pub const RESOLVE_CHILD_CAT: Site = site(
    "resolve-child-cat",
    1133,
    "reserve_config_read \"$entry\" || return 1; raw=\"$",
    false,
);
pub const MODULES_CAT: Site = site(
    "modules-cat",
    1186,
    "[ \"$(cat \"$WORK/blob-type\")\" = blob ] || return ",
    false,
);
pub const SELECT_TREE_TRUNCATE: Site = site(
    "select-tree-truncate",
    1239,
    "tree=\"$WORK/context-$id-tree.z\"; : >\"$tree\"",
    false,
);
pub const CONTEXT_SAVE_HEADER: Site = site(
    "context-save-header",
    1289,
    "printf 'context-plan-v1\\n' >\"$out\" || return 1",
    false,
);
pub const CONTEXT_SAVE_ROW: Site = site(
    "context-save-row",
    1291,
    "printf 'context\\t%s\\t%s\\t%s\\t%s\\t%s\\t%s\\t%s\\t%s",
    false,
);
pub const CONTEXT_SAVE_ROOT: Site = site(
    "context-save-root",
    1299,
    "printf 'root\\t%s\\t%s\\n' \"$pair\" \"$(path_field \"$",
    false,
);
pub const VALIDATE_FORMATS_GIT: Site = site(
    "validate-formats-git",
    1376,
    "env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJ",
    false,
);
pub const VALIDATE_FORMATS_CAT: Site = site(
    "validate-formats-cat",
    1377,
    "case \"$(cat \"$WORK/context-format\")\" in true|fal",
    false,
);
pub const CONTEXTS_TRUNCATE: Site = site(
    "contexts-truncate",
    1462,
    ": >\"$out/6-contexts.txt\" || return 1",
    false,
);
pub const CONTEXTS_CONTEXT: Site = site(
    "contexts-context",
    1465,
    "printf 'context\\t%s\\n' \"$(path_field \"${CTX_WT[$",
    false,
);
pub const CONTEXTS_HEAD: Site = site(
    "contexts-head",
    1466,
    "printf 'head\\t%s\\n' \"${CTX_HEAD[$id]}\" >>\"$out/6",
    false,
);
pub const CONTEXTS_INDEX: Site = site(
    "contexts-index",
    1469,
    "printf 'index\\t%s\\n' \"$hash\" >>\"$out/6-contexts.",
    false,
);
pub const CONTEXTS_HASH_OBJECT: Site = site(
    "contexts-hash-object",
    1476,
    "base=\"$(context_real_git \"$id\" hash-object -t tr",
    false,
);
pub const CONTEXTS_DIFF: Site = site(
    "contexts-diff",
    1480,
    "context_real_git \"$id\" \"${DIFF_CFG[@]}\" diff --b",
    false,
);
pub const CONTEXTS_DIFF_ROW: Site = site(
    "contexts-diff-row",
    1481,
    "hash=\"$(sha256_file \"$file\")\" || return 1; print",
    false,
);
pub const CONTEXTS_STATUS: Site = site(
    "contexts-status",
    1484,
    "context_real_git \"$id\" -c core.ignoreStat=false ",
    false,
);
pub const CONTEXTS_STATUS_ROW: Site = site(
    "contexts-status-row",
    1485,
    "hash=\"$(sha256_file \"$file\")\" || return 1; print",
    false,
);
pub const CONFIG_ENV_ROW: Site = site(
    "config-env-row",
    1553,
    "printf 'env\\t%s\\t%s\\t%s\\n' \"$name\" \"$state\" \"$(s",
    false,
);
pub const CANDIDATE_ROW: Site = site(
    "candidate-row",
    1571,
    "if [ \"$ORIGIN_MODE\" = take ]; then printf '%s\\n'",
    false,
);
pub const BOUNDED_TRUNCATE: Site = site(
    "bounded-truncate",
    1737,
    ": >\"$out\" || { rm -f -- \"$fifo\"; return 125; }",
    false,
);
pub const BOUNDED_SELECTOR: Site = site(
    "bounded-selector",
    1739,
    "( selector_git_raw \"$@\" )",
    false,
);
pub const BOUNDED_ISOLATED: Site = site(
    "bounded-isolated",
    1741,
    "( isolated_config_git \"$@\" )",
    false,
);
pub const BOUNDED_EFFECTIVE: Site = site(
    "bounded-effective",
    1743,
    "( git \"${GIT_PRE[@]}\" -C \"$TOP\" \"$@\" )",
    false,
);
pub const BOUNDED_OPEN: Site = site(
    "bounded-open",
    1748,
    "# 上の local の名前と値は git の子の環境に出る",
    false,
);
pub const BOUNDED_DD: Site = site(
    "bounded-dd",
    1760,
    "dd bs=\"$bs\" count=\"$count\" >>\"$out\" 2>/dev/null |",
    false,
);
pub const BOUNDED_PROBE: Site = site(
    "bounded-probe",
    1766,
    "if [ \"$rc\" -eq 0 ]; then dd bs=1 count=1 >\"$prob",
    false,
);
pub const INCLUDE_KEYS_LOOP: Site = Site {
    name: "include-keys-loop",
    line: 1774,
    err_line: 1797,
    text: "parse_candidate_includes() { # $1=通常ファイル $2=経路上の",
    errexit: false,
};
pub const ROOTS_GIT_PATH_CONFIG: Site = site(
    "roots-git-path-config",
    1837,
    "capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\" rev-p",
    false,
);
pub const ROOTS_GIT_PATH_WORKTREE: Site = site(
    "roots-git-path-worktree",
    1839,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const ROOTS_COMMON_DIR: Site = site(
    "roots-common-dir",
    1841,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const ROOTS_GIT_DIR: Site = site(
    "roots-git-dir",
    1843,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const ROOTS_PLAN_ADMIN: Site = site(
    "roots-plan-admin",
    1846,
    "printf 'plan-admin\\t%s\\t%s\\n' \"$(path_field \"$gi",
    false,
);
pub const ROOTS_NOSYSTEM_BOOL: Site = site(
    "roots-nosystem-bool",
    1863,
    "if bool=\"$(env -u GIT_CONFIG -u GIT_CONFIG_GLOBA",
    false,
);
/// 上のコマンド置換の最後の行。bash は、子の `LINENO` と NUL の警告に、この行を出す。
pub const ROOTS_NOSYSTEM_BOOL_END: u32 = 1865;
pub const ROOTS_VAR_SYSTEM: Site = site(
    "roots-var-system",
    1870,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const ROOTS_VERSION: Site = site(
    "roots-version",
    1880,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const ROOTS_MAN_PATH: Site = site(
    "roots-man-path",
    1886,
    "rc=0; capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\"",
    false,
);
pub const CONFIG_RECORD_HEADER: Site = site(
    "config-record-header",
    1941,
    "printf 'config-origins-v3\\n' >\"$CONFIG_RECORD\" |",
    false,
);
pub const CONFIG_ADD_ROOTS: Site = site(
    "config-add-roots",
    1945,
    "add_config_roots >>\"$CONFIG_RECORD\" || return 1",
    false,
);
pub const CONFIG_PLAN_ROOT: Site = site(
    "config-plan-root",
    1949,
    "printf 'plan-root\\t%s\\n' \"$(path_field \"${CONFIG",
    false,
);
pub const CONFIG_CANDIDATE: Site = site(
    "config-candidate",
    1954,
    "printf 'candidate\\t%s\\n' \"$(path_field \"$p\")\" >>",
    false,
);
pub const META_HOOKS_PATH: Site = site(
    "meta-hooks-path",
    2037,
    "printf 'hooks-path\\t%s\\n' \"$(path_field \"$hp\")\"",
    false,
);
pub const META_HOOKS_REAL: Site = site(
    "meta-hooks-real",
    2038,
    "printf 'hooks-real\\t%s\\n' \"$(path_field \"$hreal\"",
    false,
);
pub const META_HOOKS_DIGEST: Site = site(
    "meta-hooks-digest",
    2039,
    "printf 'hooks-digest\\t%s\\n' \"$hdig\"",
    false,
);
pub const META_CONFIG_PATH: Site = site(
    "meta-config-path",
    2050,
    "printf 'config-path\\t%s\\n' \"$(path_field \"$2\")\"",
    false,
);
pub const META_CONFIG_DIGEST: Site = site(
    "meta-config-digest",
    2051,
    "printf 'config-digest\\t%s\\n' \"$config_digest\"",
    false,
);
pub const META_CONFIG_WORKTREE_PATH: Site = site(
    "meta-config-worktree-path",
    2052,
    "printf 'config-worktree-path\\t%s\\n' \"$(path_fiel",
    false,
);
pub const META_CONFIG_WORKTREE_DIGEST: Site = site(
    "meta-config-worktree-digest",
    2053,
    "printf 'config-worktree-digest\\t%s\\n' \"$config_w",
    false,
);
pub const GIT_PATH_HOOKS: Site = site(
    "git-path-hooks",
    2111,
    "capture_path git \"${GIT_PRE_HOOKS[@]}\" rev-parse",
    false,
);
pub const GIT_PATH_STD: Site = site(
    "git-path-std",
    2113,
    "capture_path guard_git \"${GIT_PRE[@]}\" rev-parse $fmt ",
    false,
);
pub const COLLECT_HEAD: Site = site(
    "collect-head",
    2140,
    "head=\"$(guard_git \"${GIT_PRE[@]}\" rev-parse --verify -",
    false,
);
pub const COLLECT_LS_FILES: Site = site(
    "collect-ls-files",
    2150,
    "if ! guard_git \"${GIT_PRE[@]}\" ls-files -s -z >\"$WORK/",
    false,
);
pub const COLLECT_UPDATE_INDEX: Site = site(
    "collect-update-index",
    2155,
    "if ! GIT_INDEX_FILE=\"$WORK/index.tmp\" guard_git \"${GIT",
    false,
);
pub const COLLECT_WRITE_TREE: Site = site(
    "collect-write-tree",
    2161,
    "tree=\"$(GIT_INDEX_FILE=\"$WORK/index.tmp\" \"$tree_git\" \"${",
    false,
);
pub const COLLECT_LS_UNMERGED: Site = site(
    "collect-ls-unmerged",
    2164,
    "if ! guard_git \"${GIT_PRE[@]}\" ls-files -u -z >\"$WORK/",
    false,
);
pub const COLLECT_SYMBOLIC_REF: Site = site(
    "collect-symbolic-ref",
    2176,
    "branch=\"$(guard_git \"${GIT_PRE[@]}\" symbolic-ref -q HE",
    false,
);
pub const COLLECT_FOR_EACH_REF: Site = site(
    "collect-for-each-ref",
    2183,
    "if ! guard_git \"${GIT_PRE[@]}\" for-each-ref --format='",
    false,
);
pub const COLLECT_META_BLOCK: Site = Site {
    name: "collect-meta-block",
    line: 2126,
    err_line: 2193,
    text: "collect_git() { # $1=出力先ディレクトリ $2=take|compare →",
    errexit: false,
};
pub const META_TOPLEVEL: Site = site(
    "meta-toplevel",
    2196,
    "printf 'toplevel\\t%s\\n' \"$(path_field \"$TOP\")\"",
    false,
);
pub const META_CWD: Site = site(
    "meta-cwd",
    2197,
    "printf 'cwd\\t%s\\n' \"$(path_field \"$CWD_PHYS\")\"",
    false,
);
pub const META_EXCLUDE: Site = site(
    "meta-exclude",
    2198,
    "printf 'exclude\\t%s\\n' \"$(path_field \"$EXCL\")\"",
    false,
);
pub const META_HEAD: Site = site("meta-head", 2199, "printf 'head\\t%s\\n' \"$head\"", false);
pub const META_INDEX_TREE: Site = site(
    "meta-index-tree",
    2200,
    "printf 'index-tree\\t%s\\n' \"$tree\"",
    false,
);
pub const META_BRANCH: Site = site(
    "meta-branch",
    2201,
    "printf 'branch\\t%s\\n' \"$branch\"",
    false,
);
pub const META_REF: Site = site(
    "meta-ref",
    2203,
    "while IFS= read -r line; do printf 'ref\\t%s\\n' \"",
    false,
);
pub const COLLECT_HASH_OBJECT: Site = site(
    "collect-hash-object",
    2208,
    "if [ \"$head\" = \"(HEAD 無し)\" ]; then reserve_confi",
    false,
);
pub const COLLECT_DIFF: Site = site(
    "collect-diff",
    2211,
    "if ! guard_git \"${GIT_PRE[@]}\" \"${DIFF_CFG[@]}\" diff -",
    false,
);
pub const COLLECT_STATUS: Site = site(
    "collect-status",
    2217,
    "if ! GIT_OPTIONAL_LOCKS=0 guard_git \"${GIT_PRE[@]}\" -c",
    false,
);
pub const COLLECT_STASH_VERIFY: Site = site(
    "collect-stash-verify",
    2224,
    "guard_git \"${GIT_PRE[@]}\" rev-parse --verify --quiet r",
    false,
);
pub const COLLECT_STASH_REFLOG: Site = site(
    "collect-stash-reflog",
    2228,
    "if ! guard_git \"${GIT_PRE[@]}\" reflog show --format='%",
    false,
);
pub const COLLECT_STASH_NONE: Site = site(
    "collect-stash-none",
    2231,
    "1) printf 'stash 無し\\n' >\"$out/5-stash.txt\" || { ",
    false,
);
pub const UNTRACKED_LS_FILES: Site = site(
    "untracked-ls-files",
    2242,
    "if ! guard_git \"${GIT_PRE[@]}\" ls-files -o --exclude-s",
    false,
);
pub const UNTRACKED_SELECT_LOOP: Site = Site {
    name: "untracked-select-loop",
    line: 2239,
    err_line: 2244,
    text: "enumerate_untracked() {",
    errexit: false,
};
pub const UNTRACKED_SORT: Site = site(
    "untracked-sort",
    2249,
    "if ! LC_ALL=C sort -z <\"$WORK/untracked.sel.z\" >\"$out\"",
    false,
);
pub const ROW_CP_LINK: Site = site(
    "row-cp-link",
    2275,
    "if [ \"$how\" = take ] && ! cp -a -- \"$p\" \"$dest\" ",
    false,
);
pub const ROW_CP_FILE: Site = site(
    "row-cp-file",
    2283,
    "if ! cp -a -- \"$p\" \"$dest\" 2>/dev/null; then rm ",
    false,
);
pub const OWNER_COMMON_DIR: Site = site(
    "owner-common-dir",
    2444,
    "capture_path git \"${GIT_PRE[@]}\" -C \"$TOP\" rev-p",
    true,
);
pub const DROP_MARK_OWN: Site = site(
    "drop-mark-own",
    2503,
    "echo \"ERROR [internal] 所属の印を消せない($1。外部委託を行わない): ",
    true,
);
pub const DROP_MARK_OTHER: Site = site(
    "drop-mark-other",
    2506,
    "echo \"ERROR [internal] 所属の印の名前に、自分の印でないエントリが在る($",
    true,
);
pub const DROP_MARK_UNKNOWN: Site = site(
    "drop-mark-unknown",
    2509,
    "echo \"ERROR [internal] 所属の印を消せたか確かめられない($1。外部委託を",
    true,
);
pub const DROP_MARK_NOTE: Site = site(
    "drop-mark-note",
    2514,
    "echo \"NOTE: 所属の印を書けない: $1\" >&2",
    true,
);
pub const WRITE_MARK_SKIP: Site = site(
    "write-mark-skip",
    2519,
    "if [ -n \"$OWNER_SKIP\" ]; then echo \"NOTE: 所属の印を書",
    true,
);
pub const WRITE_MARK_GID: Site = site(
    "write-mark-gid",
    2523,
    "if [[ ! $gid =~ $id_re ]]; then echo \"NOTE: 所属の印",
    true,
);
pub const WRITE_MARK_HEX: Site = site(
    "write-mark-hex",
    2527,
    "echo \"NOTE: 所属の印を書けない: パスを 16 進にできない\" >&2",
    true,
);
pub const WRITE_MARK_PRINTF: Site =
    site("write-mark-printf", 2532, "printf 'version\\t1\\n'", false);
pub const WRITE_MARK_PRINTF_2: Site = site(
    "write-mark-printf-2",
    2533,
    "printf 'guard_dev\\t%s\\nguard_ino\\t%s\\n' \"${gid%%",
    false,
);
pub const WRITE_MARK_PRINTF_3: Site = site(
    "write-mark-printf-3",
    2534,
    "printf 'top\\t%s\\ntop_dev\\t%s\\ntop_ino\\t%s\\n' \"$h",
    false,
);
pub const WRITE_MARK_PRINTF_4: Site = site(
    "write-mark-printf-4",
    2535,
    "printf 'common\\t%s\\ncommon_dev\\t%s\\ncommon_ino\\t",
    false,
);
pub const WRITE_MARK_PRINTF_5: Site = site(
    "write-mark-printf-5",
    2536,
    "printf 'taskdir\\t%s\\ntaskdir_dev\\t%s\\ntaskdir_in",
    false,
);
pub const WRITE_MARK_PRINTF_6: Site = site(
    "write-mark-printf-6",
    2537,
    "printf 'tmpdir\\t%s\\n' \"$hex_tmpdir\"",
    false,
);
pub const WRITE_MARK_TEMP: Site = site(
    "write-mark-temp",
    2540,
    "echo \"NOTE: 所属の印を書けない: 一時ファイルを書けない\" >&2",
    true,
);
pub const WRITE_MARK_SIZE: Site = site(
    "write-mark-size",
    2547,
    "echo \"NOTE: 所属の印を書けない: 64 KiB を超える\" >&2",
    true,
);
pub const WRITE_MARK_EXISTS: Site = site(
    "write-mark-exists",
    2556,
    "echo \"NOTE: 所属の印を書けない: 印の名前に既にエントリが在る: $(path_fi",
    true,
);
pub const WRITE_MARK_ID: Site = site(
    "write-mark-id",
    2564,
    "echo \"NOTE: 所属の印を書けない: 一時ファイルの番号を求められない\" >&2",
    true,
);
pub const TAKE_TOPLEVEL: Site = site(
    "take-toplevel",
    2621,
    "capture_path git \"${GIT_PRE[@]}\" -C \"$CWD\" rev-p",
    true,
);
pub const TAKE_CHMOD: Site = site("take-chmod", 2638, "chmod 700 \"$NEW_STATE\"", true);
pub const TAKE_MKDIR: Site = site(
    "take-mkdir",
    2640,
    "mkdir -- \"$WORK\" \"$NEW_STATE/snapshot\" \"$NEW_STA",
    true,
);
pub const TAKE_TASKMD_TXT: Site = Site {
    name: "take-taskmd-txt",
    line: 2610,
    err_line: 2662,
    text: "cmd_take() {",
    errexit: true,
};
pub const TAKE_TASKMD_SELECTED: Site = site(
    "take-taskmd-selected",
    2664,
    "printf 'selected\\t%s\\n' \"$(path_field \"$TASKMD_S",
    true,
);
pub const TAKE_TASKMD_REAL: Site = site(
    "take-taskmd-real",
    2665,
    "printf 'real\\t%s\\n' \"$(path_field \"$TASKMD_REAL\"",
    true,
);
pub const TAKE_TASKMD_KIND: Site = site(
    "take-taskmd-kind",
    2666,
    "printf 'kind\\t%s\\n' \"$TASKMD_KIND\"",
    true,
);
pub const TAKE_CD: Site = site("take-cd", 2669, "CDPATH= cd -P -- \"$TOP\"", true);
pub const TAKE_LIMIT_LOOP: Site = Site {
    name: "take-limit-loop",
    line: 2610,
    err_line: 2685,
    text: "cmd_take() {",
    errexit: true,
};
pub const TAKE_CP_TASKMD: Site = site(
    "take-cp-taskmd",
    2702,
    "if cp -a -- \"$TASKMD_REAL\" \"$NEW_STATE/taskmd-bo",
    false,
);
pub const TAKE_MANIFEST_T: Site = site(
    "take-manifest-t",
    2713,
    "printf '%s\\t%s\\t%s\\t%s\\n' \"$t_kind\" \"$t_mode\" \"$",
    true,
);
pub const TAKE_BACKUP_LOOP: Site = Site {
    name: "take-backup-loop",
    line: 2610,
    err_line: 2713,
    text: "cmd_take() {",
    errexit: true,
};
pub const TAKE_MANIFEST_ROW: Site = site(
    "take-manifest-row",
    2717,
    "printf '%s\\t%s\\t%s\\t%s\\n' \"$ROW_KIND\" \"$ROW_MODE",
    true,
);
pub const TAKE_UNREADABLE_NOTE: Site = site(
    "take-unreadable-note",
    2720,
    "echo \"NOTE: unreadable $pf\" >&2",
    true,
);
pub const TAKE_RM_WORK: Site = site("take-rm-work", 2725, "rm -rf -- \"$WORK\"", true);
pub const TAKE_OUT_STATE: Site = site(
    "take-out-state",
    2731,
    "printf 'STATE_DIR=%s\\n' \"$(path_field \"$NEW_STAT",
    true,
);
pub const TAKE_OUT_MANIFEST: Site = site(
    "take-out-manifest",
    2732,
    "printf 'MANIFEST_SHA256=%s\\n' \"$man_sha\"",
    true,
);
pub const TAKE_OUT_SNAPSHOT: Site = site(
    "take-out-snapshot",
    2733,
    "printf 'SNAPSHOT_SHA256=%s\\n' \"$snap_sha\"",
    true,
);
pub const TAKE_OUT_ENTRIES: Site = site(
    "take-out-entries",
    2734,
    "printf 'ENTRIES=%s\\n' \"$n_ent\"",
    true,
);
pub const TAKE_OUT_BYTES: Site = site(
    "take-out-bytes",
    2735,
    "printf 'BYTES=%s\\n' \"$total\"",
    true,
);
pub const TAKE_OUT_UNREADABLE: Site = site(
    "take-out-unreadable",
    2736,
    "printf 'UNREADABLE=%s\\n' \"$unreadable\"",
    true,
);
pub const TAKE_OUT_TASKMD: Site = site(
    "take-out-taskmd",
    2737,
    "printf 'TASKMD_REAL=%s\\n' \"$(path_field \"$TASKMD",
    true,
);
pub const TAKE_OUT_MARK: Site = site(
    "take-out-mark",
    2738,
    "printf 'OWNER_MARK=%s\\n' \"$OWNER_MARK\"",
    true,
);

// ---- S3I-C: config-check・compare の照合 ----
pub const CLEANUP_TMP_RM: Site = site(
    "cleanup-tmp-rm",
    300,
    "if [ -n \"${WORK:-}\" ]; then rm -rf -- \"$WORK\"; fi",
    true,
);
pub const CLEANUP_STATE_RM: Site = site(
    "cleanup-state-rm",
    301,
    "if [ -n \"${NEW_STATE:-}\" ] && [ \"${TAKE_DONE:-0}\" -eq 0 ]",
    true,
);
pub const SAT_MUL: Site = site("sat-mul", 741, "else SAT=$((a * b)); fi", false);
pub const NEW_CONTEXT_DEPTH: Site = site(
    "new-context-depth",
    1220,
    "depth=$(( ${CTX_DEPTH[$4]} + 1 ))",
    false,
);
pub const CONTEXT_LOAD_FIRST: Site = site(
    "context-load-first",
    1307,
    "IFS= read -r line <\"$file\"; [ \"$line\" = context-plan-v1 ]",
    false,
);
pub const CONTEXT_LOAD_NUMBERS: Site = site(
    "context-load-numbers",
    1314,
    "[ \"$id\" -lt 2000 ] && [ \"$depth\" -le 40 ]",
    false,
);
pub const CONTEXT_LOAD_PARENT: Site = site(
    "context-load-parent",
    1315,
    "[ \"$parent\" -lt \"$id\" ] || return 1",
    false,
);
pub const PLAN_COSTS_ID: Site = site(
    "plan-costs-id",
    1339,
    "CONFIG_GITDIR=\"${CTX_GD[$id]}\"",
    false,
);
pub const PLAN_COSTS_OWNER: Site = site(
    "plan-costs-owner",
    1343,
    "CONFIG_GITDIR=\"${CTX_GD[$owner]}\"",
    false,
);
pub const ENV_ROW_INDIRECT: Site = site(
    "env-row-indirect",
    1552,
    "if [ -n \"${!name+x}\" ]; then value=\"${!name}\"",
    false,
);
/// `load_config_plan_roots` のループのリダイレクト(bash は関数の始まりの行で文を出す)。
pub const LOAD_PLAN_ROOTS: Site = site("load-plan-roots", 926, "load_config_plan_roots() {", false);
pub const VERIFY_ORIGINS_OPEN: Site = site(
    "verify-origins-open",
    1997,
    "verify_config_origins 4<\"$record\"; return $?",
    false,
);
pub const EMIT_INCOMPARABLE_CHANGE: Site = site(
    "emit-incomparable-change",
    2749,
    "do printf '%s\\n' \"$c\"; done",
    true,
);
pub const HOOKS_CONFIG_MISSING: Site = site(
    "hooks-config-missing",
    2757,
    "echo 'ERROR [config-origin-missing]",
    true,
);
/// `fs_meta_filter` のループのリダイレクト(bash は関数の始まりの行で文を出す)。
pub const HOOKS_CONFIG_OLD: Site = site("hooks-config-old", 2055, "fs_meta_filter() {", true);
pub const HOOKS_CONFIG_HOOKS: Site = site(
    "hooks-config-hooks",
    2774,
    "echo \"ERROR [hooks-changed]",
    true,
);
pub const HOOKS_CONFIG_CONFIG: Site = site(
    "hooks-config-config",
    2777,
    "echo \"ERROR [config-changed]",
    true,
);
pub const CONFIG_CHECK_MISSING_ECHO: Site = site(
    "config-check-missing-echo",
    2789,
    "echo 'ERROR [config-origin-missing]",
    true,
);
pub const CONFIG_CHECK_MISSING_PRINTF: Site = site(
    "config-check-missing-printf",
    2790,
    "printf 'RESULT=incomparable\\nREASON=config-origin-missing\\nGIT_SKIPPED=yes\\n'",
    true,
);
pub const CONFIG_CHECK_CHANGED_ECHO: Site = site(
    "config-check-changed-echo",
    2794,
    "echo 'ERROR [config-changed]",
    true,
);
pub const CONFIG_CHECK_CHANGED_PRINTF: Site = site(
    "config-check-changed-printf",
    2795,
    "printf 'RESULT=incomparable\\nREASON=config-changed\\nGIT_SKIPPED=yes\\n'",
    true,
);
pub const CONFIG_CHECK_CHANGED_CHANGE: Site = site(
    "config-check-changed-change",
    2796,
    "printf 'CHANGE=config\\t%s\\n'",
    true,
);
pub const CONFIG_CHECK_PLAN_PRINTF: Site = site(
    "config-check-plan-printf",
    2800,
    "printf 'RESULT=incomparable\\nREASON=config-changed\\n'",
    true,
);
pub const CONFIG_CHECK_PLAN_SKIPPED: Site = site(
    "config-check-plan-skipped",
    2801,
    "then printf 'GIT_SKIPPED=yes\\n'; else printf 'GIT_SKIPPED=no\\n'; fi",
    true,
);
pub const CONFIG_CHECK_PLAN_CHANGE: Site = site(
    "config-check-plan-change",
    2802,
    "printf 'CHANGE=config\\t%s\\n'",
    true,
);
pub const CONFIG_CHECK_SAME: Site = site(
    "config-check-same",
    2805,
    "printf 'CONFIG=same\\nGIT_SKIPPED=no\\n'",
    true,
);

pub const MODULES_SIZE_CAT: Site = site(
    "modules-size-cat",
    1188,
    "size=\"$(cat \"$WORK/blob-size\")\"",
    false,
);
pub const SELECT_HEAD_CAT: Site = site(
    "select-head-cat",
    1235,
    "head=\"$(cat \"$WORK/context-$id-head\")\"",
    false,
);

/// S3I-C の表の全部(単体テストが旧版の行と照らす)。
pub const VERIFY_ALL: &[Site] = &[
    CLEANUP_TMP_RM,
    CLEANUP_STATE_RM,
    SAT_MUL,
    NEW_CONTEXT_DEPTH,
    CONTEXT_LOAD_FIRST,
    CONTEXT_LOAD_NUMBERS,
    CONTEXT_LOAD_PARENT,
    PLAN_COSTS_ID,
    PLAN_COSTS_OWNER,
    ENV_ROW_INDIRECT,
    LOAD_PLAN_ROOTS,
    VERIFY_ORIGINS_OPEN,
    EMIT_INCOMPARABLE_CHANGE,
    HOOKS_CONFIG_MISSING,
    HOOKS_CONFIG_OLD,
    HOOKS_CONFIG_HOOKS,
    HOOKS_CONFIG_CONFIG,
    CONFIG_CHECK_MISSING_ECHO,
    CONFIG_CHECK_MISSING_PRINTF,
    CONFIG_CHECK_CHANGED_ECHO,
    CONFIG_CHECK_CHANGED_PRINTF,
    CONFIG_CHECK_CHANGED_CHANGE,
    CONFIG_CHECK_PLAN_PRINTF,
    CONFIG_CHECK_PLAN_SKIPPED,
    CONFIG_CHECK_PLAN_CHANGE,
    CONFIG_CHECK_SAME,
    MODULES_SIZE_CAT,
    SELECT_HEAD_CAT,
];

/// take の表の全部(単体テストが旧版の行と照らす)。
pub const TAKE_ALL: &[Site] = &[
    DEGRADE_ECHO,
    FAIL_CONFIG_ORIGIN_1,
    FAIL_CONFIG_ORIGIN_2,
    FAIL_CONFIG_ORIGIN_3,
    FAIL_CONFIG_ORIGIN_4,
    CLEANUP_MARK_LEFT,
    CLEANUP_MARK_OTHER,
    WRITE_GENERATED,
    INIT_PARSER_CONFIG,
    INIT_PARSER_HEAD,
    PROBE_DEPTH_TEST,
    PROBE_DEPTH_FIRST,
    PROBE_DEPTH_SECOND,
    RESERVE_READ_SIZE,
    PROBE_DEPTH_CAT,
    HELD_BRANCH_CAT,
    EDGE_ACTIVE_GIT,
    EDGE_ACTIVE_CAT,
    PLAN_HEAD,
    DRAIN_CANDIDATE,
    ADMIN_READ_CAT,
    RESOLVE_CHILD_CAT,
    MODULES_CAT,
    SELECT_TREE_TRUNCATE,
    CONTEXT_SAVE_HEADER,
    CONTEXT_SAVE_ROW,
    CONTEXT_SAVE_ROOT,
    VALIDATE_FORMATS_GIT,
    VALIDATE_FORMATS_CAT,
    CONTEXTS_TRUNCATE,
    CONTEXTS_CONTEXT,
    CONTEXTS_HEAD,
    CONTEXTS_INDEX,
    CONTEXTS_HASH_OBJECT,
    CONTEXTS_DIFF,
    CONTEXTS_DIFF_ROW,
    CONTEXTS_STATUS,
    CONTEXTS_STATUS_ROW,
    CONFIG_ENV_ROW,
    CANDIDATE_ROW,
    BOUNDED_TRUNCATE,
    BOUNDED_SELECTOR,
    BOUNDED_ISOLATED,
    BOUNDED_EFFECTIVE,
    BOUNDED_OPEN,
    BOUNDED_DD,
    BOUNDED_PROBE,
    INCLUDE_KEYS_LOOP,
    ROOTS_GIT_PATH_CONFIG,
    ROOTS_GIT_PATH_WORKTREE,
    ROOTS_COMMON_DIR,
    ROOTS_GIT_DIR,
    ROOTS_PLAN_ADMIN,
    ROOTS_NOSYSTEM_BOOL,
    ROOTS_VAR_SYSTEM,
    ROOTS_VERSION,
    ROOTS_MAN_PATH,
    CONFIG_RECORD_HEADER,
    CONFIG_ADD_ROOTS,
    CONFIG_PLAN_ROOT,
    CONFIG_CANDIDATE,
    META_HOOKS_PATH,
    META_HOOKS_REAL,
    META_HOOKS_DIGEST,
    META_CONFIG_PATH,
    META_CONFIG_DIGEST,
    META_CONFIG_WORKTREE_PATH,
    META_CONFIG_WORKTREE_DIGEST,
    GIT_PATH_HOOKS,
    GIT_PATH_STD,
    COLLECT_HEAD,
    COLLECT_LS_FILES,
    COLLECT_UPDATE_INDEX,
    COLLECT_WRITE_TREE,
    COLLECT_LS_UNMERGED,
    COLLECT_SYMBOLIC_REF,
    COLLECT_FOR_EACH_REF,
    COLLECT_META_BLOCK,
    META_TOPLEVEL,
    META_CWD,
    META_EXCLUDE,
    META_HEAD,
    META_INDEX_TREE,
    META_BRANCH,
    META_REF,
    COLLECT_HASH_OBJECT,
    COLLECT_DIFF,
    COLLECT_STATUS,
    COLLECT_STASH_VERIFY,
    COLLECT_STASH_REFLOG,
    COLLECT_STASH_NONE,
    UNTRACKED_LS_FILES,
    UNTRACKED_SELECT_LOOP,
    UNTRACKED_SORT,
    ROW_CP_LINK,
    ROW_CP_FILE,
    OWNER_COMMON_DIR,
    DROP_MARK_OWN,
    DROP_MARK_OTHER,
    DROP_MARK_UNKNOWN,
    DROP_MARK_NOTE,
    WRITE_MARK_SKIP,
    WRITE_MARK_GID,
    WRITE_MARK_HEX,
    WRITE_MARK_PRINTF,
    WRITE_MARK_PRINTF_2,
    WRITE_MARK_PRINTF_3,
    WRITE_MARK_PRINTF_4,
    WRITE_MARK_PRINTF_5,
    WRITE_MARK_PRINTF_6,
    WRITE_MARK_TEMP,
    WRITE_MARK_SIZE,
    WRITE_MARK_EXISTS,
    WRITE_MARK_ID,
    TAKE_TOPLEVEL,
    TAKE_CHMOD,
    TAKE_MKDIR,
    TAKE_TASKMD_TXT,
    TAKE_TASKMD_SELECTED,
    TAKE_TASKMD_REAL,
    TAKE_TASKMD_KIND,
    TAKE_CD,
    TAKE_LIMIT_LOOP,
    TAKE_CP_TASKMD,
    TAKE_MANIFEST_T,
    TAKE_BACKUP_LOOP,
    TAKE_MANIFEST_ROW,
    TAKE_UNREADABLE_NOTE,
    TAKE_RM_WORK,
    TAKE_OUT_STATE,
    TAKE_OUT_MANIFEST,
    TAKE_OUT_SNAPSHOT,
    TAKE_OUT_ENTRIES,
    TAKE_OUT_BYTES,
    TAKE_OUT_UNREADABLE,
    TAKE_OUT_TASKMD,
    TAKE_OUT_MARK,
];

// ---- S3I-C2: compare の取り直しと判定 ----
pub const SANITIZE: Site = site(
    "sanitize",
    465,
    "sanitize() { printf '%s' \"$1\" | LC_ALL=C tr",
    false,
);
pub const SHA256_FILE: Site = site(
    "sha256-file",
    386,
    "sha256sum) sha256sum <\"$1\" | sha256_hex_field ;;",
    false,
);
pub const GUARD_ENV_HELPER: Site = site(
    "guard-env-helper",
    1421,
    "env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES TMPDIR=\"$WORK\"",
    false,
);
pub const GUARD_GIT: Site = site("guard-git", 1452, "env \"${TOP_ENV[@]}\" git \"$@\"", false);
pub const CONTEXT_REAL_GIT: Site = site(
    "context-real-git",
    1457,
    "env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES",
    false,
);
pub const RETAKE_MKDIR: Site = site("retake-mkdir", 2811, "mkdir -- \"$WORK/new\"", true);
/// `if ! CDPATH= cd …`(bash は、一時の代入の後の作り直しを関数の始まりの行で行う)。
pub const RETAKE_CD: Site = Site {
    name: "retake-cd",
    line: 2809,
    err_line: 2812,
    text: "retake_elements() {",
    errexit: false,
};
pub const RETAKE_CD_FAILED: Site = site(
    "retake-cd-failed",
    2813,
    "echo \"ERROR [retake-failed] toplevel へ移動できない: ",
    true,
);
pub const RETAKE_FAILED: Site = site(
    "retake-failed",
    2819,
    "echo \"ERROR [retake-failed] 5 要素を取り直せない: $COLLECT_ERR\"",
    true,
);
/// `compare_meta` のループのリダイレクト(文は関数の始まりの行、ERR の行は直前に動いた命令の行)。
pub const META_NEW: Site = Site {
    name: "compare-meta-new",
    line: 2828,
    err_line: 2832,
    text: "compare_meta() {",
    errexit: true,
};
pub const META_OLD: Site = Site {
    name: "compare-meta-old",
    line: 2828,
    err_line: 2833,
    text: "compare_meta() {",
    errexit: true,
};
pub const STASH_NEW: Site = Site {
    name: "compare-stash-new",
    line: 2865,
    err_line: 2869,
    text: "compare_stash() {",
    errexit: true,
};
pub const STASH_OLD: Site = Site {
    name: "compare-stash-old",
    line: 2865,
    err_line: 2870,
    text: "compare_stash() {",
    errexit: true,
};
pub const MANIFEST_OLD: Site = Site {
    name: "compare-manifest-old",
    line: 2881,
    err_line: 2884,
    text: "compare_manifest() {",
    errexit: true,
};
pub const MANIFEST_NEW: Site = Site {
    name: "compare-manifest-new",
    line: 2881,
    err_line: 2885,
    text: "compare_manifest() {",
    errexit: true,
};
pub const COMPARE_DIFF: Site = site(
    "compare-diff",
    2959,
    "h=\"$(sha256_file \"$WORK/new/1-diff.bin\")\"",
    true,
);
pub const COMPARE_STATUS: Site = site(
    "compare-status",
    2963,
    "h=\"$(sha256_file \"$WORK/new/2-status.z\")\"",
    true,
);
pub const COMPARE_CONTEXTS: Site = site(
    "compare-contexts",
    2967,
    "h=\"$(sha256_file \"$WORK/new/6-contexts.txt\")\"",
    true,
);
pub const JUDGE_RUN_RC: Site = site(
    "judge-run-rc",
    2978,
    "if [ \"$RUN_RC\" -eq 0 ]; then result=normal; code=0",
    false,
);
pub const JUDGE_RESULT: Site = site(
    "judge-result",
    2982,
    "printf 'RESULT=%s\\n' \"$result\"",
    true,
);
pub const JUDGE_WORKTREE: Site = site(
    "judge-worktree",
    2983,
    "then printf 'WORKTREE_CHANGED=yes\\n'; else printf",
    true,
);
pub const JUDGE_GITMETA: Site = site(
    "judge-gitmeta",
    2984,
    "then printf 'GITMETA_CHANGED=yes\\n'; else printf",
    true,
);
pub const JUDGE_CHANGE: Site = site("judge-change", 2985, "do printf '%s\\n' \"$c\"; done", true);
pub const JUDGE_TAKEOVER: Site = site(
    "judge-takeover",
    2987,
    "takeover) echo \"NOTE: 引き継ぎ(",
    true,
);
pub const JUDGE_FALLBACK: Site = site("judge-fallback", 2988, "fallback) echo \"NOTE: 縮退(", true);
/// 前景の子が信号で終わったときの bash の知らせ: 行(関数の始まりの行か命令の行)と、命令の字面(bash が
/// 構文の木から書き直した形)。どちらも、基準の容器で旧版の子を落として測った。
/// コマンド置換の中・裏のサブシェル・stderr を捨てる関数の呼び出し(`context_real_git … 2>/dev/null` など)
/// では出ないので、表に無い。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Notice {
    pub line: u32,
    pub command: &'static str,
}
pub const NOTICE_VALIDATE_FORMATS: Notice = Notice {
    line: 1367,
    command: r#"env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES git "${GIT_PRE[@]}" --git-dir="${CTX_GD[$id]}" -C "${CTX_WT[${CTX_PARENT[$id]}]}" rev-parse --is-bare-repository > "$WORK/context-format" 2> /dev/null"#,
};
/// パイプの左の副シェルが出す(罠は既定に戻っている)。
pub const NOTICE_EFFECTIVE: Notice = Notice {
    line: 1728,
    command: r#"( git "${GIT_PRE[@]}" -C "$TOP" "$@" ) < /dev/null 2> /dev/null"#,
};
pub const NOTICE_ISOLATED: Notice = Notice {
    line: 781,
    command: r#"env -i PATH="$PATH" LC_ALL=C ${home_env[@]+"${home_env[@]}"} GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_CONFIG_COUNT=0 GIT_DIR="$CONFIG_PARSE_CWD/repo.git" GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0 git "${GIT_PRE[@]}" -C "$CONFIG_PARSE_CWD" "$@" 2> /dev/null"#,
};
/// 関数 `guard_git` の中の起動(行は関数の始まり。知らせは、関数のリダイレクトの先へ入る)。
pub const NOTICE_GUARD_GIT: Notice = Notice {
    line: 1450,
    command: r#"env "${TOP_ENV[@]}" git "$@""#,
};
pub const NOTICE_CP_ROW: Notice = Notice {
    line: 2258,
    command: r#"cp -a -- "$p" "$dest" 2> /dev/null"#,
};
pub const NOTICE_CP_TASKMD: Notice = Notice {
    line: 2610,
    command: r#"cp -a -- "$TASKMD_REAL" "$NEW_STATE/taskmd-body" 2> "$WORK/cp.err""#,
};

/// ループの `read` の行(途中で読めないときの文に出る)。
pub const META_NEW_READ: u32 = 2833;
pub const META_OLD_READ: u32 = 2839;
pub const STASH_NEW_READ: u32 = 2870;
pub const STASH_OLD_READ: u32 = 2871;
pub const STASH_ADDED_READ: u32 = 2875;
pub const FS_META_FILTER_READ: u32 = 2057;
pub const MANIFEST_OLD_READ: u32 = 2885;
pub const MANIFEST_NEW_READ: u32 = 2891;

/// 作業ファイルを読むループ: 開けないときの行(関数の始まりの行)と、途中で読めないときの `read` の行。
/// どちらも、基準の容器で旧版の作業ファイルを壊して測った。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Loop {
    pub open: u32,
    pub read: u32,
}
pub const LOOP_MODULES_STAGE: Loop = Loop {
    open: 1157,
    read: 1161,
};
pub const LOOP_MODULES_TREE: Loop = Loop {
    open: 1157,
    read: 1174,
};
pub const LOOP_MODULES_PATHS: Loop = Loop {
    open: 1157,
    read: 1207,
};
pub const LOOP_SELECT_STAGE: Loop = Loop {
    open: 1226,
    read: 1241,
};
pub const LOOP_SELECT_TREE: Loop = Loop {
    open: 1226,
    read: 1252,
};
pub const LOOP_INCLUDE_KEYS: Loop = Loop {
    open: 1774,
    read: 1801,
};
pub const LOOP_INCLUDE_VALUES: Loop = Loop {
    open: 1774,
    read: 1812,
};
pub const LOOP_UNTRACKED_RAW: Loop = Loop {
    open: 2239,
    read: 2246,
};
pub const LOOP_GUARD_ENV: Loop = Loop {
    open: 1414,
    read: 1423,
};
/// `make_guard_env` の `if [ -n "$rec" ] …` の行。
pub const GUARD_ENV_CHECK_LINE: u32 = 1425;
pub const LOOP_TAKE_LIMIT: Loop = Loop {
    open: 2610,
    read: 2686,
};
pub const LOOP_TAKE_BACKUP: Loop = Loop {
    open: 2610,
    read: 2714,
};
pub const LOOP_META_REFS: Loop = Loop {
    open: 2126,
    read: 2203,
};

/// S3I-C2 の表の全部(単体テストが旧版の行と照らす)。
pub const COMPARE_ALL: &[Site] = &[
    SANITIZE,
    SHA256_FILE,
    GUARD_ENV_HELPER,
    GUARD_GIT,
    CONTEXT_REAL_GIT,
    RETAKE_MKDIR,
    RETAKE_CD,
    RETAKE_CD_FAILED,
    RETAKE_FAILED,
    META_NEW,
    META_OLD,
    STASH_NEW,
    STASH_OLD,
    MANIFEST_OLD,
    MANIFEST_NEW,
    COMPARE_DIFF,
    COMPARE_STATUS,
    COMPARE_CONTEXTS,
    JUDGE_RUN_RC,
    JUDGE_RESULT,
    JUDGE_WORKTREE,
    JUDGE_GITMETA,
    JUDGE_CHANGE,
    JUDGE_TAKEOVER,
    JUDGE_FALLBACK,
];
