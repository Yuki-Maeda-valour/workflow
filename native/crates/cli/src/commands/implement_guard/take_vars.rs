//! S3I-B: 旧版の大域の初期化(:204-297 と、その後の大域の代入)と引数の解析(:3122-3161)の変数を、
//! 旧版の順に `Vars` へ写す(呼出元が同じ名前を export したとき、子の環境に出る値。追加の決定 4)。
use super::Context;
use super::args;
use super::shell::Sub;
use super::vars::Vars;

/// 大域の代入(旧版の順)。`None` は配列(`x=()`・`declare -A x=()`)。
const GLOBALS: &[(&str, Option<&str>)] = &[
    ("MAX_ENTRIES", Some("2000")),
    ("MAX_BYTES", Some("209715200")),
    ("REVIEWS_DIR", Some(".claude/reviews")),
    ("GIT_PRE", None),
    ("GIT_PRE_HOOKS", None),
    ("DIFF_CFG", None),
    (
        "NORM_SED",
        Some("s/^([[:space:]]*[-*+][[:space:]]+\\[)[xX](\\])/\\1 \\2/"),
    ),
    ("SUB", Some("")),
    ("CWD", Some("")),
    ("TASK_MD", Some("")),
    ("STATE_ARG", Some("")),
    ("MAN_SHA", Some("")),
    ("SNAP_SHA", Some("")),
    ("RUN_RC", Some("")),
    ("GIVEN", Some(" ")),
    ("TOP", Some("")),
    ("CWD_PHYS", Some("")),
    ("EXCL", Some("")),
    ("STATE", Some("")),
    ("STATE_BASE", Some("")),
    ("STATE_TRIED", Some("")),
    ("NEW_STATE", Some("")),
    ("TAKE_DONE", Some("0")),
    ("WORK", Some("")),
    ("BOUNDED_SIZE", Some("")),
    ("SHA_CMD", Some("")),
    ("STAT_FLAVOR", Some("")),
    ("EXCL_TMP", Some("")),
    ("EXCL_TMPDIR", Some("")),
    ("GIT_USED", Some("0")),
    ("TOUCHED_STATE", Some("none")),
    ("TASKMD_SEL", Some("")),
    ("TASKMD_REAL", Some("")),
    ("TASKMD_KIND", Some("")),
    ("TASKMD_REL", Some("")),
    ("TASKMD_SEL_REL", Some("")),
    ("OWNER_MARK", Some("no")),
    ("OWNER_SKIP", Some("")),
    ("OWNER_COMMON", Some("")),
    ("OWNER_TASKDIR", Some("")),
    ("OWNER_TMPDIR", Some("")),
    ("OWNER_TOP_ID", Some("")),
    ("OWNER_COMMON_ID", Some("")),
    ("OWNER_TASKDIR_ID", Some("")),
    ("NEW_MARK", Some("")),
    ("NEW_MARK_ID", Some("")),
    ("CHANGES", None),
    ("WT_CHANGED", Some("0")),
    ("META_CHANGED", Some("0")),
    ("FS_HOOKS_CHANGED", Some("0")),
    ("FS_CONFIG_CHANGED", Some("0")),
    ("COLLECT_ERR", Some("")),
    ("CONFIG_ORIGIN_ERR", Some("")),
    ("CONFIG_UNKNOWN_ORIGIN", Some("")),
    ("CONFIG_XCODE_SELECTED", Some("")),
    ("COLLECT_UNMERGED", Some("0")),
    ("ROW_KIND", Some("")),
    ("ROW_MODE", Some("")),
    ("ROW_VAL", Some("")),
    ("UNQ", Some("")),
    ("META", None),
    ("TM", None),
    ("REPORTED", None),
    ("CAP", Some("")),
    ("RP", Some("")),
    ("SP_DIR", Some("")),
    ("SP_BASE", Some("")),
    ("NREST", Some("")),
    ("ORIGIN_MODE", Some("")),
    ("ORIGIN_CHANGED", Some("")),
    ("CAND_TARGET", Some("")),
    ("CAND_MISSING_ACCEPTED", Some("0")),
    ("CONFIG_READ_BYTES", Some("0")),
    ("CONFIG_LIMIT", Some("209715200")),
    ("CONFIG_FILE_LIMIT", Some("16777216")),
    ("CONFIG_NODE", None),
    ("CONFIG_SIZE", None),
    ("CONFIG_ROOTS", None),
    ("CONFIG_QUEUE", None),
    ("CONFIG_QUEUE_KIND", None),
    ("CONFIG_EDGE_FROM", None),
    ("CONFIG_EDGE_TO", None),
    ("CONFIG_EDGE_KEY", None),
    ("CONFIG_GIT_COST", Some("0")),
    ("CTX_WT", None),
    ("CTX_GD", None),
    ("CTX_COMMON", None),
    ("CTX_PARENT", None),
    ("CTX_DEPTH", None),
    ("CTX_FORMAT", None),
    ("CTX_REFS", None),
    ("CTX_HELD_HEAD", None),
    ("CTX_HEAD", None),
    ("CTX_MSIZE", None),
    ("CTX_MSOURCE", None),
    ("CTX_MOID", None),
    ("CTX_MHASH", None),
    ("CTX_MAIN_COST", None),
    ("CTX_ROOT_PATHS", None),
    ("CTX_BY_WT", None),
    ("CTX_ROOT_LIST", None),
    ("CTX_ROOT_SEEN", None),
    ("CTX_PAIR_COST", None),
    ("CTX_CHILDREN", None),
    ("CTX_HELD_BLOB", None),
    ("SELECT_COPY_BYTES", Some("0")),
    ("SELECT_OUTPUT_BYTES", Some("0")),
    ("SELECT_PATH_COUNT", Some("0")),
    ("SELECT_SEQ", Some("0")),
    ("SELECT_MODE", Some("take")),
    ("SELECT_PRIVATE", Some("")),
    ("SELECT_CURRENT", Some("0")),
    ("SELECT_OBJECTS", Some("")),
    ("SELECT_GENERATED", Some("0")),
    ("CTX_ACTIVE", None),
    ("MODULE_NAME", None),
    ("GUARD_ENV_READS", Some("4")),
    ("GUARD_ENV", None),
    ("TOP_ENV", None),
    ("MADE_DIR", None),
    ("T_MODE", Some("")),
    ("T_SHA", Some("")),
    ("T_PATH", Some("")),
    ("OWN_MARK_STATE", Some("")),
    ("NEWMETA", None),
];

/// 起動から各サブコマンドの関数の手前までの変数。
pub fn initial(vars: &mut Vars, context: &Context, sub: Sub) {
    // export LC_ALL=C・GIT_NO_LAZY_FETCH=1・GIT_OPTIONAL_LOCKS=0(値は子の環境の表で決める)。
    vars.set("LC_ALL", "C");
    vars.set("GIT_NO_LAZY_FETCH", "1");
    vars.set("GIT_OPTIONAL_LOCKS", "0");
    for name in super::git::UNSET_AT_START {
        vars.unset(name);
    }
    for (name, value) in GLOBALS {
        match value {
            Some(value) => vars.set(name, value),
            None => vars.set_array(name),
        }
    }
    // 自分の場所の変数は、受け継いだ印を外してから使う(子に渡さない)。
    vars.unset("GUARD_SELF_DIR");
    // 引数の解析。
    let parsed = &context.args;
    vars.set("SUB", sub.name());
    vars.set("CWD", &parsed.cwd);
    vars.set("TASK_MD", &parsed.task_md);
    vars.set("STATE_ARG", &parsed.state);
    vars.set("MAN_SHA", &parsed.manifest_sha256);
    vars.set("SNAP_SHA", &parsed.snapshot_sha256);
    vars.set("RUN_RC", &parsed.run_rc);
    vars.set("GIVEN", parsed.given_text());
    let allowed = args::allowed_text(sub);
    vars.set("ALLOWED", &allowed);
    // `for opt in $GIVEN`・`for opt in $ALLOWED` の最後の値。
    let last = allowed
        .split(|b| *b == b' ')
        .rfind(|w| !w.is_empty())
        .unwrap_or_default()
        .to_vec();
    if !last.is_empty() {
        vars.set("opt", &last);
    }
}
