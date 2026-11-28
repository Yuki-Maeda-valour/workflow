//! 旧版の呼出履歴の定型と、例外の連鎖。
//!
//! - `File` 欄は固定名(2026-11-11 17:58・22:26・22:38 の決定)。旧版は `issue-body.py`、兄弟の旧スクリプトは
//!   `origin-repo.py`・`task-digest.py`、標準ライブラリは `lib/python3.10/` からの相対(`argparse.py` など)。
//! - 各段の行番号とソースの行は、旧版の各行と本家 CPython 3.10.11 の標準ライブラリから写した表([`frames`])。
//!   ソースの行は字下げを含めて写す(表示では先頭の空白を除く。`_Py_DisplaySourceLine`)。
//!   表の各行が元の行の字面と同じことは、単体検査(旧スクリプト)と比較器(標準ライブラリ)が確かめる。
//! - 連鎖は、`raise … from …` の `__cause__`(`The above exception was the direct cause …`)と、
//!   `except` の中で起きた例外の `__context__`(`During handling of the above exception …`)を区別する。

/// 呼出履歴の 1 段。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub file: &'static str,
    pub line: u32,
    pub name: &'static str,
    /// 元のファイルの行(字下げを含み、改行を含まない)。
    pub source: &'static str,
}

impl Frame {
    pub const fn new(
        file: &'static str,
        line: u32,
        name: &'static str,
        source: &'static str,
    ) -> Self {
        Self {
            file,
            line,
            name,
            source,
        }
    }

    /// 表示するソースの行(先頭の空白・タブ・改ページを除く)。
    pub fn shown_source(&self) -> &'static str {
        self.source.trim_start_matches([' ', '\t', '\x0c'])
    }
}

/// 呼出履歴の段の表。旧版の行番号は `plugins/dev-workflow/skills/do-task/scripts/issue-body.py`、
/// 標準ライブラリの行番号は本家 CPython 3.10.11 のもの。
pub mod frames {
    use super::Frame;

    pub const LEGACY: &str = "issue-body.py";
    pub const ARGPARSE: &str = "argparse.py";
    pub const TASK_DIGEST: &str = "task-digest.py";
    pub const JSON_INIT: &str = "json/__init__.py";
    pub const JSON_DECODER: &str = "json/decoder.py";
    pub const ORIGIN: &str = "origin-repo.py";
    pub const SUBPROCESS: &str = "subprocess.py";
    pub const PATHLIB: &str = "pathlib.py";
    pub const POSIXPATH: &str = "posixpath.py";
    pub const URLLIB: &str = "urllib/parse.py";

    // ---- 旧版
    pub const MODULE: Frame = Frame::new(LEGACY, 519, "<module>", "    sys.exit(main())");
    pub const MAIN_PARSE: Frame = Frame::new(LEGACY, 501, "main", "    args = parser.parse_args()");
    pub const POSITIVE_RAISES: Frame = Frame::new(
        LEGACY,
        467,
        "positive",
        "        raise argparse.ArgumentTypeError(\"Issue 番号は正の整数\")",
    );
    pub const POSITIVE_INT: Frame = Frame::new(LEGACY, 468, "positive", "    return int(value)");

    // ---- argparse.py
    pub const HELP_CALL: Frame =
        Frame::new(ARGPARSE, 1106, "__call__", "        parser.print_help()");
    pub const SUBPARSERS_CALL: Frame = Frame::new(
        ARGPARSE,
        1221,
        "__call__",
        "        subnamespace, arg_strings = parser.parse_known_args(arg_strings, None)",
    );
    pub const PARSE_ARGS: Frame = Frame::new(
        ARGPARSE,
        1833,
        "parse_args",
        "        args, argv = self.parse_known_args(args, namespace)",
    );
    pub const PARSE_ARGS_ERROR: Frame = Frame::new(
        ARGPARSE,
        1836,
        "parse_args",
        "            self.error(msg % ' '.join(argv))",
    );
    pub const PARSE_KNOWN_ARGS: Frame = Frame::new(
        ARGPARSE,
        1866,
        "parse_known_args",
        "                namespace, args = self._parse_known_args(args, namespace)",
    );
    pub const PARSE_KNOWN_ARGS_ERROR: Frame = Frame::new(
        ARGPARSE,
        1869,
        "parse_known_args",
        "                self.error(str(err))",
    );
    pub const CLASSIFY: Frame = Frame::new(
        ARGPARSE,
        1910,
        "_parse_known_args",
        "                option_tuple = self._parse_optional(arg_string)",
    );
    pub const TAKE_ACTION_VALUES: Frame = Frame::new(
        ARGPARSE,
        1927,
        "take_action",
        "            argument_values = self._get_values(action, argument_strings)",
    );
    pub const TAKE_ACTION_CALL: Frame = Frame::new(
        ARGPARSE,
        1943,
        "take_action",
        "                action(self, namespace, argument_values, option_string)",
    );
    pub const CONSUME_OPTIONAL_SINGLE_DASH: Frame = Frame::new(
        ARGPARSE,
        1987,
        "consume_optional",
        "                            raise ArgumentError(action, msg % explicit_arg)",
    );
    pub const CONSUME_OPTIONAL_IGNORED: Frame = Frame::new(
        ARGPARSE,
        2001,
        "consume_optional",
        "                        raise ArgumentError(action, msg % explicit_arg)",
    );
    pub const CONSUME_OPTIONAL_MATCH: Frame = Frame::new(
        ARGPARSE,
        2009,
        "consume_optional",
        "                    arg_count = match_argument(action, selected_patterns)",
    );
    pub const CONSUME_OPTIONAL_TAKE: Frame = Frame::new(
        ARGPARSE,
        2019,
        "consume_optional",
        "                take_action(action, args, option_string)",
    );
    pub const CONSUME_POSITIONALS_TAKE: Frame = Frame::new(
        ARGPARSE,
        2038,
        "consume_positionals",
        "                take_action(action, args)",
    );
    pub const LOOP_POSITIONALS: Frame = Frame::new(
        ARGPARSE,
        2061,
        "_parse_known_args",
        "                positionals_end_index = consume_positionals(start_index)",
    );
    pub const LOOP_OPTIONAL: Frame = Frame::new(
        ARGPARSE,
        2079,
        "_parse_known_args",
        "            start_index = consume_optional(start_index)",
    );
    pub const LAST_POSITIONALS: Frame = Frame::new(
        ARGPARSE,
        2082,
        "_parse_known_args",
        "        stop_index = consume_positionals(start_index)",
    );
    pub const REQUIRED_ERROR: Frame = Frame::new(
        ARGPARSE,
        2107,
        "_parse_known_args",
        "            self.error(_('the following arguments are required: %s') %",
    );
    pub const MATCH_ARGUMENT_RAISES: Frame = Frame::new(
        ARGPARSE,
        2174,
        "_match_argument",
        "            raise ArgumentError(action, msg)",
    );
    pub const PARSE_OPTIONAL_ERROR: Frame = Frame::new(
        ARGPARSE,
        2230,
        "_parse_optional",
        "            self.error(msg % args)",
    );
    pub const GET_VALUES_VALUE: Frame = Frame::new(
        ARGPARSE,
        2462,
        "_get_values",
        "            value = self._get_value(action, arg_string)",
    );
    pub const GET_VALUES_CHECK: Frame = Frame::new(
        ARGPARSE,
        2472,
        "_get_values",
        "            self._check_value(action, value[0])",
    );
    pub const GET_VALUE_CALL: Frame = Frame::new(
        ARGPARSE,
        2495,
        "_get_value",
        "            result = type_func(arg_string)",
    );
    pub const GET_VALUE_TYPE_ERROR: Frame = Frame::new(
        ARGPARSE,
        2501,
        "_get_value",
        "            raise ArgumentError(action, msg)",
    );
    pub const GET_VALUE_VALUE_ERROR: Frame = Frame::new(
        ARGPARSE,
        2508,
        "_get_value",
        "            raise ArgumentError(action, msg % args)",
    );
    pub const CHECK_VALUE_RAISES: Frame = Frame::new(
        ARGPARSE,
        2519,
        "_check_value",
        "            raise ArgumentError(action, msg % args)",
    );
    pub const PRINT_USAGE: Frame = Frame::new(
        ARGPARSE,
        2562,
        "print_usage",
        "        self._print_message(self.format_usage(), file)",
    );
    pub const PRINT_HELP: Frame = Frame::new(
        ARGPARSE,
        2567,
        "print_help",
        "        self._print_message(self.format_help(), file)",
    );
    pub const PRINT_MESSAGE: Frame = Frame::new(
        ARGPARSE,
        2573,
        "_print_message",
        "            file.write(message)",
    );
    pub const EXIT_PRINTS: Frame = Frame::new(
        ARGPARSE,
        2580,
        "exit",
        "            self._print_message(message, _sys.stderr)",
    );
    pub const ERROR_USAGE: Frame = Frame::new(
        ARGPARSE,
        2592,
        "error",
        "        self.print_usage(_sys.stderr)",
    );
    pub const ERROR_EXIT: Frame = Frame::new(
        ARGPARSE,
        2594,
        "error",
        "        self.exit(2, _('%(prog)s: error: %(message)s\\n') % args)",
    );

    // ---- 単位 2(check-checkboxes・控え・JSON・本文の読取り)
    pub const MAIN_RUN: Frame = Frame::new(LEGACY, 503, "main", "        result = run(args)");
    pub const MAIN_STOP: Frame = Frame::new(
        LEGACY,
        512,
        "main",
        "        print(f\"停止: {message}\", file=sys.stderr)",
    );
    pub const MAIN_PRINT_RESULT: Frame = Frame::new(
        LEGACY,
        514,
        "main",
        "    print(json.dumps(result, ensure_ascii=False))",
    );
    pub const RUN_UPDATE_CALL: Frame =
        Frame::new(LEGACY, 452, "run", "        return run_update(args)");
    pub const RUN_UPDATE_SNAPSHOT: Frame = Frame::new(
        LEGACY,
        368,
        "run_update",
        "    before = read_snapshot(args.snapshot, args.expect_body_sha256)",
    );
    pub const RUN_UPDATE_BODY: Frame = Frame::new(
        LEGACY,
        369,
        "run_update",
        "    body = read_text(args.body_file)",
    );
    pub const RUN_UPDATE_CHECK: Frame = Frame::new(
        LEGACY,
        371,
        "run_update",
        "        return check_checkboxes(before[\"body\"], body)",
    );
    pub const READ_SNAPSHOT_JSON: Frame = Frame::new(
        LEGACY,
        286,
        "read_snapshot",
        "    value = json_object(read_text(path).encode(\"utf-8\"))",
    );
    pub const READ_SNAPSHOT_SHA: Frame = Frame::new(
        LEGACY,
        291,
        "read_snapshot",
        "            or not SHA.fullmatch(expected_sha)):",
    );
    pub const READ_SNAPSHOT_FORMAT: Frame = Frame::new(
        LEGACY,
        292,
        "read_snapshot",
        "        raise IssueError(\"本文の控えまたは期待する SHA-256 の形式が不正\")",
    );
    pub const READ_SNAPSHOT_HISTORY: Frame = Frame::new(
        LEGACY,
        294,
        "read_snapshot",
        "        raise IssueError(\"編集履歴を確認した控えが必要。snapshot で再取得してください\")",
    );
    pub const READ_SNAPSHOT_KEYS: Frame = Frame::new(
        LEGACY,
        296,
        "read_snapshot",
        "        raise IssueError(\"本文の控えに作者・編集者・実行者・編集履歴がない。再取得してください\")",
    );
    pub const READ_SNAPSHOT_FRESH: Frame = Frame::new(
        LEGACY,
        297,
        "read_snapshot",
        "    fresh = snapshot(value[\"repo\"], value[\"issue\"], value[\"title\"], value[\"body\"],",
    );
    pub const READ_SNAPSHOT_MISMATCH: Frame = Frame::new(
        LEGACY,
        302,
        "read_snapshot",
        "        raise IssueError(\"本文の控えが取得時の値と一致しない\")",
    );
    pub const READ_TEXT_READ: Frame = Frame::new(
        LEGACY,
        280,
        "read_text",
        "        return digest.read_path(path).decode(\"utf-8\")",
    );
    pub const READ_TEXT_RAISE: Frame = Frame::new(
        LEGACY,
        282,
        "read_text",
        "        raise IssueError(\"入力が通常ファイルでない\") from exc",
    );
    pub const JSON_OBJECT_LOADS: Frame = Frame::new(
        LEGACY,
        128,
        "json_object",
        "        result = json.loads(raw.decode(\"utf-8\"))",
    );
    pub const JSON_OBJECT_RAISE: Frame = Frame::new(
        LEGACY,
        130,
        "json_object",
        "        raise IssueError(\"JSON として読めない応答または控え\") from exc",
    );
    pub const JSON_OBJECT_NOT_DICT: Frame = Frame::new(
        LEGACY,
        132,
        "json_object",
        "        raise IssueError(\"JSON の応答または控えがオブジェクトでない\")",
    );
    pub const RAW_SHA: Frame = Frame::new(
        LEGACY,
        70,
        "raw_sha",
        "    return hashlib.sha256(body.encode(\"utf-8\")).hexdigest()",
    );
    pub const ACTOR_LOGIN_RAISE: Frame = Frame::new(
        LEGACY,
        207,
        "actor_login",
        "        raise IssueError(\"Issue の作者・編集者または実行者を取得できない。実行せず人に確認してください\")",
    );
    pub const EDIT_TIME_RAISE: Frame = Frame::new(
        LEGACY,
        217,
        "edit_time",
        "    raise IssueError(\"Issue の編集日時を確認できない。実行せず人に確認してください\")",
    );
    pub const SNAPSHOT_BOT: Frame = Frame::new(
        LEGACY,
        224,
        "snapshot",
        "        raise IssueError(\"Issue の作者の種類を確認できない\")",
    );
    pub const SNAPSHOT_AUTHOR: Frame = Frame::new(
        LEGACY,
        225,
        "snapshot",
        "    actor_login({\"login\": author, \"is_bot\": author_is_bot}, cli_author=True)",
    );
    pub const SNAPSHOT_VIEWER: Frame = Frame::new(
        LEGACY,
        226,
        "snapshot",
        "    actor_login({\"login\": viewer})",
    );
    pub const SNAPSHOT_EDITOR: Frame = Frame::new(
        LEGACY,
        228,
        "snapshot",
        "        actor_login({\"login\": editor})",
    );
    pub const SNAPSHOT_EDITOR_PAIR: Frame = Frame::new(
        LEGACY,
        231,
        "snapshot",
        "        raise IssueError(\"Issue の最終編集者と編集日時を確認できない。実行せず人に確認してください\")",
    );
    pub const SNAPSHOT_EDITS_LIST: Frame = Frame::new(
        LEGACY,
        233,
        "snapshot",
        "        raise IssueError(\"Issue の編集履歴を確認できない\")",
    );
    pub const SNAPSHOT_EDIT_SHAPE: Frame = Frame::new(
        LEGACY,
        236,
        "snapshot",
        "            raise IssueError(\"Issue の編集履歴を確認できない\")",
    );
    pub const SNAPSHOT_EDIT_EDITOR: Frame = Frame::new(
        LEGACY,
        237,
        "snapshot",
        "        actor_login({\"login\": edit[\"editor\"]})",
    );
    pub const SNAPSHOT_EDIT_TIME: Frame = Frame::new(
        LEGACY,
        238,
        "snapshot",
        "        edit_time(edit[\"edited_at\"])",
    );
    pub const SNAPSHOT_UNEDITED: Frame = Frame::new(
        LEGACY,
        241,
        "snapshot",
        "            raise IssueError(\"未編集の Issue に編集履歴がある\")",
    );
    pub const SNAPSHOT_LATEST: Frame = Frame::new(
        LEGACY,
        243,
        "snapshot",
        "        latest = edit_time(last_edited_at)",
    );
    pub const SNAPSHOT_HISTORY: Frame = Frame::new(
        LEGACY,
        247,
        "snapshot",
        "            raise IssueError(\"Issue の最終編集と編集履歴が一致しない\")",
    );
    pub const SNAPSHOT_SHA: Frame = Frame::new(
        LEGACY,
        252,
        "snapshot",
        "        \"body_sha256\": raw_sha(body), \"task_digest\": body_digest(body),",
    );
    pub const CHECK_LINES: Frame = Frame::new(
        LEGACY,
        310,
        "check_checkboxes",
        "        raise IssueError(\"チェック以外の変更がある(行数)\")",
    );
    pub const CHECK_FENCES: Frame = Frame::new(
        LEGACY,
        315,
        "check_checkboxes",
        "        fenced = digest._fence_flags(",
    );
    pub const CHECK_FENCE_RAISE: Frame = Frame::new(
        LEGACY,
        319,
        "check_checkboxes",
        "        raise IssueError(str(exc)) from exc",
    );
    pub const CHECK_NOT_CHECKBOX: Frame = Frame::new(
        LEGACY,
        331,
        "check_checkboxes",
        "            raise IssueError(\"チェック以外の変更がある。許すのはフェンス外の - [ ] から - [x] だけ\")",
    );
    pub const CHECK_CHANGED: Frame = Frame::new(
        LEGACY,
        334,
        "check_checkboxes",
        "            raise IssueError(\"チェック以外の変更がある。行の本文と改行は変えられない\")",
    );
    pub const READ_PATH_STAT: Frame = Frame::new(
        TASK_DIGEST,
        95,
        "read_path",
        "    if not stat.S_ISREG(os.stat(path).st_mode):",
    );
    pub const READ_PATH_NOT_REGULAR: Frame = Frame::new(
        TASK_DIGEST,
        96,
        "read_path",
        "        raise DigestError(\"入力パスが通常ファイルでない\")",
    );
    pub const READ_PATH_OPEN: Frame = Frame::new(
        TASK_DIGEST,
        97,
        "read_path",
        "    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)",
    );
    pub const READ_PATH_FSTAT: Frame = Frame::new(
        TASK_DIGEST,
        99,
        "read_path",
        "        opened = os.fstat(fd)",
    );
    pub const READ_PATH_NOT_REGULAR_FD: Frame = Frame::new(
        TASK_DIGEST,
        101,
        "read_path",
        "            raise DigestError(\"入力パスが通常ファイルでない\")",
    );
    pub const READ_PATH_READ: Frame = Frame::new(
        TASK_DIGEST,
        103,
        "read_path",
        "            return source.read()",
    );
    pub const FENCE_INDENT: Frame = Frame::new(
        TASK_DIGEST,
        40,
        "_fence_flags",
        "                raise DigestError(\"対応外の字下げのコードフェンスがある(半角スペースは0〜3個、タブは不可)\")",
    );
    pub const FENCE_UNCLOSED: Frame = Frame::new(
        TASK_DIGEST,
        50,
        "_fence_flags",
        "        raise DigestError(\"閉じていないコードフェンスがある\")",
    );
    pub const LOADS_BOM: Frame = Frame::new(
        JSON_INIT,
        335,
        "loads",
        "            raise JSONDecodeError(\"Unexpected UTF-8 BOM (decode using utf-8-sig)\",",
    );
    pub const LOADS: Frame = Frame::new(
        JSON_INIT,
        346,
        "loads",
        "        return _default_decoder.decode(s)",
    );
    pub const DECODE: Frame = Frame::new(
        JSON_DECODER,
        337,
        "decode",
        "        obj, end = self.raw_decode(s, idx=_w(s, 0).end())",
    );
    pub const DECODE_EXTRA: Frame = Frame::new(
        JSON_DECODER,
        340,
        "decode",
        "            raise JSONDecodeError(\"Extra data\", s, end)",
    );
    pub const RAW_DECODE_SCAN: Frame = Frame::new(
        JSON_DECODER,
        353,
        "raw_decode",
        "            obj, end = self.scan_once(s, idx)",
    );
    pub const RAW_DECODE_VALUE: Frame = Frame::new(
        JSON_DECODER,
        355,
        "raw_decode",
        "            raise JSONDecodeError(\"Expecting value\", s, err.value) from None",
    );
    pub const DECODER_INIT: Frame = Frame::new(
        JSON_DECODER,
        32,
        "__init__",
        "        lineno = doc.count('\\n', 0, pos) + 1",
    );

    // ---- 単位 3: resolve_repo・gh・permission(旧版)・judge(origin-repo.py)・subprocess.py・pathlib.py
    pub const RUN_RESOLVE: Frame =
        Frame::new(LEGACY, 454, "run", "    repo = resolve_repo(args.dir)");
    pub const RUN_PERMISSION: Frame =
        Frame::new(LEGACY, 456, "run", "        return permission(repo)");
    pub const RESOLVE_IS_DIR: Frame = Frame::new(
        LEGACY,
        83,
        "resolve_repo",
        "    if not Path(directory).is_dir():",
    );
    pub const RESOLVE_NOT_DIR: Frame = Frame::new(
        LEGACY,
        84,
        "resolve_repo",
        "        raise IssueError(\"--dir がディレクトリでない\")",
    );
    pub const RESOLVE_JUDGE: Frame = Frame::new(
        LEGACY,
        87,
        "resolve_repo",
        "        result = origin.judge(directory)",
    );
    pub const RESOLVE_GIT_FAILED: Frame = Frame::new(
        LEGACY,
        89,
        "resolve_repo",
        "        raise IssueError(\"origin のリポジトリを調べられない\") from exc",
    );
    pub const RESOLVE_NOT_UNIQUE: Frame = Frame::new(
        LEGACY,
        92,
        "resolve_repo",
        "        raise IssueError(\"origin のリポジトリを一意に確定できない。origin の設定を確認してください\")",
    );
    pub const GH_RUN: Frame = Frame::new(LEGACY, 107, "gh", "        done = subprocess.run(");
    pub const GH_NOT_FOUND: Frame = Frame::new(
        LEGACY,
        114,
        "gh",
        "        raise IssueError(\"gh が見つからない。GitHub CLI を導入し、gh auth login で認証してください\") from exc",
    );
    pub const GH_TIMEOUT: Frame = Frame::new(
        LEGACY,
        116,
        "gh",
        "        raise IssueError(\"gh が時間切れ。書込の有無を確認し、自動で再実行しないでください\") from exc",
    );
    pub const GH_OS: Frame = Frame::new(
        LEGACY,
        118,
        "gh",
        "        raise IssueError(\"gh を起動できない。GitHub CLI の導入を確認してください\") from exc",
    );
    pub const GH_FAILED: Frame = Frame::new(
        LEGACY,
        122,
        "gh",
        "        raise IssueError(f\"gh が失敗した({reason})。gh auth login の認証と対象の権限を確認してください\")",
    );
    pub const PERMISSION_GH: Frame = Frame::new(
        LEGACY,
        137,
        "permission",
        "    result = json_object(gh(repo, \"repo\", \"view\", \"--json\", \"name,isPrivate,viewerPermission\"))",
    );
    pub const PERMISSION_RAISE: Frame = Frame::new(
        LEGACY,
        143,
        "permission",
        "        raise IssueError(\"対象の書込権限を確認できない。WRITE・MAINTAIN・ADMIN の権限が必要\")",
    );
    pub const GIT_RUN: Frame = Frame::new(ORIGIN, 38, "git", "        return subprocess.run(");
    pub const GIT_RAISE: Frame = Frame::new(
        ORIGIN,
        46,
        "git",
        "        raise GitFailed(f\"git を起動できない: {exc}\") from exc",
    );
    pub const LINES_GIT: Frame =
        Frame::new(ORIGIN, 50, "lines", "    done = git(directory, *args)");
    pub const LINES_RAISE: Frame = Frame::new(
        ORIGIN,
        52,
        "lines",
        "        raise GitFailed(f\"git {args[0]} が失敗した(終了コード {done.returncode})\")",
    );
    pub const CONFIG_GIT: Frame = Frame::new(
        ORIGIN,
        58,
        "config_value",
        "    done = git(directory, \"config\", *args)",
    );
    pub const CONFIG_RAISE: Frame = Frame::new(
        ORIGIN,
        62,
        "config_value",
        "        raise GitFailed(f\"git config が失敗した(終了コード {done.returncode})\")",
    );
    pub const SSH_RUN: Frame = Frame::new(
        ORIGIN,
        103,
        "ssh_is_github",
        "        done = subprocess.run(",
    );
    pub const SSH_OVERRIDDEN_CONFIG: Frame = Frame::new(
        ORIGIN,
        163,
        "ssh_overridden",
        "    return bool(config_value(directory, \"--get\", \"core.sshCommand\"))",
    );
    pub const TLS_CONFIG: Frame = Frame::new(
        ORIGIN,
        171,
        "tls_verify_off",
        "    return config_value(directory, \"--type=bool\", \"--get-urlmatch\", \"http.sslverify\", url) == \"false\"",
    );
    pub const TRUSTED_TLS: Frame = Frame::new(
        ORIGIN,
        179,
        "trusted_repo",
        "        if tls_verify_off(directory, push_url):",
    );
    pub const TRUSTED_OVERRIDDEN: Frame = Frame::new(
        ORIGIN,
        184,
        "trusted_repo",
        "    if ssh_overridden(directory):",
    );
    pub const TRUSTED_SSH: Frame =
        Frame::new(ORIGIN, 186, "trusted_repo", "    ok, why = ssh_is_github()");
    pub const JUDGE_REMOTE: Frame = Frame::new(
        ORIGIN,
        195,
        "judge",
        "    if \"origin\" not in lines(directory, \"remote\"):",
    );
    pub const JUDGE_VCS: Frame = Frame::new(
        ORIGIN,
        199,
        "judge",
        "    if config_value(directory, \"--get\", \"remote.origin.vcs\"):",
    );
    pub const JUDGE_FETCH_URLS: Frame = Frame::new(
        ORIGIN,
        204,
        "judge",
        "    fetch_urls = lines(directory, \"remote\", \"get-url\", \"--all\", \"origin\")",
    );
    pub const JUDGE_PUSH_URLS: Frame = Frame::new(
        ORIGIN,
        205,
        "judge",
        "    push_urls = lines(directory, \"remote\", \"get-url\", \"--push\", \"--all\", \"origin\")",
    );
    pub const JUDGE_TRUSTED: Frame = Frame::new(
        ORIGIN,
        224,
        "judge",
        "    result[\"repo\"], result[\"reason\"] = trusted_repo(directory, push, push_url)",
    );
    pub const SUBPROCESS_RUN_POPEN: Frame = Frame::new(
        SUBPROCESS,
        503,
        "run",
        "    with Popen(*popenargs, **kwargs) as process:",
    );
    pub const SUBPROCESS_RUN_COMMUNICATE: Frame = Frame::new(
        SUBPROCESS,
        505,
        "run",
        "            stdout, stderr = process.communicate(input, timeout=timeout)",
    );
    pub const POPEN_EXECUTE: Frame = Frame::new(
        SUBPROCESS,
        971,
        "__init__",
        "            self._execute_child(args, executable, preexec_fn, close_fds,",
    );
    pub const EXECUTE_FORK: Frame = Frame::new(
        SUBPROCESS,
        1796,
        "_execute_child",
        "                    self.pid = _posixsubprocess.fork_exec(",
    );
    pub const EXECUTE_RAISE: Frame = Frame::new(
        SUBPROCESS,
        1863,
        "_execute_child",
        "                    raise child_exception_type(errno_num, err_msg, err_filename)",
    );
    pub const COMMUNICATE: Frame = Frame::new(
        SUBPROCESS,
        1154,
        "communicate",
        "                stdout, stderr = self._communicate(input, endtime, timeout)",
    );
    pub const COMMUNICATE_CHECK_TIMEOUT: Frame = Frame::new(
        SUBPROCESS,
        2022,
        "_communicate",
        "                    self._check_timeout(endtime, orig_timeout, stdout, stderr)",
    );
    pub const COMMUNICATE_WAIT: Frame = Frame::new(
        SUBPROCESS,
        2047,
        "_communicate",
        "            self.wait(timeout=self._remaining_time(endtime))",
    );
    pub const COMMUNICATE_TRANSLATE_STDOUT: Frame = Frame::new(
        SUBPROCESS,
        2059,
        "_communicate",
        "                    stdout = self._translate_newlines(stdout,",
    );
    pub const COMMUNICATE_TRANSLATE_STDERR: Frame = Frame::new(
        SUBPROCESS,
        2063,
        "_communicate",
        "                    stderr = self._translate_newlines(stderr,",
    );
    pub const TRANSLATE_DECODE: Frame = Frame::new(
        SUBPROCESS,
        1031,
        "_translate_newlines",
        "        data = data.decode(encoding, errors)",
    );
    pub const CHECK_TIMEOUT_RAISE: Frame = Frame::new(
        SUBPROCESS,
        1198,
        "_check_timeout",
        "            raise TimeoutExpired(",
    );
    pub const WAIT_WAIT: Frame = Frame::new(
        SUBPROCESS,
        1209,
        "wait",
        "            return self._wait(timeout=timeout)",
    );
    pub const WAIT_RAISE: Frame = Frame::new(
        SUBPROCESS,
        1951,
        "_wait",
        "                        raise TimeoutExpired(self.args, timeout)",
    );
    pub const PATH_IS_DIR: Frame = Frame::new(
        PATHLIB,
        1305,
        "is_dir",
        "            return S_ISDIR(self.stat().st_mode)",
    );
    pub const PATH_STAT: Frame = Frame::new(
        PATHLIB,
        1097,
        "stat",
        "        return self._accessor.stat(self, follow_symlinks=follow_symlinks)",
    );
    pub const PATH_NEW: Frame = Frame::new(
        PATHLIB,
        960,
        "__new__",
        "        self = cls._from_parts(args)",
    );
    pub const PATH_FROM_PARTS: Frame = Frame::new(
        PATHLIB,
        594,
        "_from_parts",
        "        drv, root, parts = self._parse_args(args)",
    );
    pub const PATH_PARSE_ARGS: Frame = Frame::new(
        PATHLIB,
        578,
        "_parse_args",
        "                a = os.fspath(a)",
    );

    // ---- 単位 4: run_snapshot・output_available・save・fetch・check_execution(旧版)・posixpath.py・pathlib.py
    pub const RUN_OUTPUT_AVAILABLE: Frame =
        Frame::new(LEGACY, 457, "run", "    output_available(args.out)");
    pub const RUN_SNAPSHOT: Frame = Frame::new(
        LEGACY,
        459,
        "run",
        "        result = run_snapshot(args, repo)",
    );
    pub const RUN_SNAPSHOT_APPROVE: Frame = Frame::new(
        LEGACY,
        403,
        "run_snapshot",
        "        raise IssueError(\"--approve-body-sha256 は --for-execution と併せて指定してください\")",
    );
    pub const RUN_SNAPSHOT_EDITS: Frame = Frame::new(
        LEGACY,
        405,
        "run_snapshot",
        "        raise IssueError(\"--edits-since は --for-execution と併せて指定してください\")",
    );
    pub const RUN_SNAPSHOT_BODY_OUT: Frame = Frame::new(
        LEGACY,
        406,
        "run_snapshot",
        "    output_available(args.body_out)",
    );
    pub const RUN_SNAPSHOT_SAME: Frame = Frame::new(
        LEGACY,
        407,
        "run_snapshot",
        "    if Path(args.out).absolute() == Path(args.body_out).absolute():",
    );
    pub const RUN_SNAPSHOT_SAME_RAISE: Frame = Frame::new(
        LEGACY,
        408,
        "run_snapshot",
        "        raise IssueError(\"本文と控えの出力先が同じ\")",
    );
    pub const RUN_SNAPSHOT_FETCH: Frame = Frame::new(
        LEGACY,
        409,
        "run_snapshot",
        "    result = fetch(repo, args.issue)",
    );
    pub const RUN_SNAPSHOT_SAVE: Frame = Frame::new(
        LEGACY,
        410,
        "run_snapshot",
        "    save_snapshot(args.out, result)",
    );
    pub const RUN_SNAPSHOT_SAVE_BODY: Frame = Frame::new(
        LEGACY,
        411,
        "run_snapshot",
        "    save(args.body_out, result[\"body\"].encode(\"utf-8\"))",
    );
    pub const RUN_SNAPSHOT_CHECK: Frame = Frame::new(
        LEGACY,
        414,
        "run_snapshot",
        "            check_execution(result, args.approve_body_sha256, args.edits_since)",
    );
    pub const RUN_SNAPSHOT_RAISE: Frame = Frame::new(
        LEGACY,
        416,
        "run_snapshot",
        "            raise ExecutionError(str(exc), result) from exc",
    );
    pub const OUTPUT_AVAILABLE: Frame = Frame::new(
        LEGACY,
        353,
        "output_available",
        "    if os.path.lexists(path) or not Path(path).parent.is_dir():",
    );
    pub const OUTPUT_AVAILABLE_RAISE: Frame = Frame::new(
        LEGACY,
        354,
        "output_available",
        "        raise IssueError(\"出力先が既にあるか、親ディレクトリがない。新しい出力先を指定してください\")",
    );
    pub const SAVE_OPEN: Frame = Frame::new(
        LEGACY,
        358,
        "save",
        "    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)",
    );
    pub const SAVE_WITH: Frame = Frame::new(
        LEGACY,
        359,
        "save",
        "    with os.fdopen(fd, \"wb\") as stream:",
    );
    pub const SAVE_WRITE: Frame = Frame::new(LEGACY, 360, "save", "        stream.write(raw)");
    pub const SAVE_SNAPSHOT: Frame = Frame::new(
        LEGACY,
        364,
        "save_snapshot",
        "    save(path, (json.dumps(value, ensure_ascii=False) + \"\\n\").encode(\"utf-8\"))",
    );
    pub const FETCH_VIEW: Frame = Frame::new(
        LEGACY,
        148,
        "fetch",
        "    result = json_object(gh(repo, \"issue\", \"view\", str(issue), \"--json\", \"number,title,body,author\"))",
    );
    pub const FETCH_NUMBER_RAISE: Frame = Frame::new(
        LEGACY,
        151,
        "fetch",
        "        raise IssueError(\"Issue の番号・題名・本文を確認できない\")",
    );
    pub const FETCH_AUTHOR: Frame = Frame::new(
        LEGACY,
        152,
        "fetch",
        "    author = actor_login(result.get(\"author\"), cli_author=True)",
    );
    pub const FETCH_BOT_RAISE: Frame = Frame::new(
        LEGACY,
        155,
        "fetch",
        "        raise IssueError(\"Issue の作者の種類を確認できない\")",
    );
    pub const FETCH_USER: Frame = Frame::new(
        LEGACY,
        156,
        "fetch",
        "    viewer = actor_login(json_object(gh(repo, \"api\", \"user\")))",
    );
    pub const FETCH_GRAPHQL: Frame = Frame::new(
        LEGACY,
        164,
        "fetch",
        "        response = json_object(gh(repo, \"api\", \"graphql\", \"-f\", \"query=\" + query,",
    );
    pub const FETCH_EDITED: Frame = Frame::new(
        LEGACY,
        168,
        "fetch",
        "            edited = response[\"data\"][\"repository\"][\"issue\"]",
    );
    pub const FETCH_MISMATCH_AUTHOR: Frame = Frame::new(
        LEGACY,
        172,
        "fetch",
        "                    or actor_login(edited.get(\"author\")) != author.removeprefix(\"app/\")):",
    );
    pub const FETCH_MISMATCH_RAISE: Frame = Frame::new(
        LEGACY,
        173,
        "fetch",
        "                raise IssueError(\"Issue 本文と編集者の取得結果が一致しない。再取得して確認してください\")",
    );
    pub const FETCH_LAST: Frame = Frame::new(
        LEGACY,
        174,
        "fetch",
        "            last_edited_at = edited[\"lastEditedAt\"]",
    );
    pub const FETCH_EDITOR: Frame = Frame::new(
        LEGACY,
        175,
        "fetch",
        "            editor = None if edited[\"editor\"] is None else actor_login(edited[\"editor\"])",
    );
    pub const FETCH_CHANGED_RAISE: Frame = Frame::new(
        LEGACY,
        179,
        "fetch",
        "                raise IssueError(\"編集履歴の取得中に最終編集者か日時が変わった。再取得してください\")",
    );
    pub const FETCH_HISTORY: Frame = Frame::new(
        LEGACY,
        182,
        "fetch",
        "            history = edited[\"userContentEdits\"]",
    );
    pub const FETCH_NODES: Frame = Frame::new(
        LEGACY,
        183,
        "fetch",
        "            nodes, page = history[\"nodes\"], history[\"pageInfo\"]",
    );
    pub const FETCH_PAGE: Frame = Frame::new(
        LEGACY,
        184,
        "fetch",
        "            if not isinstance(nodes, list) or type(page[\"hasNextPage\"]) is not bool:",
    );
    pub const FETCH_HISTORY_RAISE: Frame = Frame::new(
        LEGACY,
        185,
        "fetch",
        "                raise IssueError(\"Issue の編集履歴を確認できない\")",
    );
    pub const FETCH_NODE: Frame = Frame::new(
        LEGACY,
        187,
        "fetch",
        "                edits.append({\"editor\": actor_login(node[\"editor\"]), \"edited_at\": node[\"editedAt\"]})",
    );
    pub const FETCH_CURSOR: Frame = Frame::new(
        LEGACY,
        190,
        "fetch",
        "            cursor = page[\"endCursor\"]",
    );
    pub const FETCH_CURSOR_RAISE: Frame = Frame::new(
        LEGACY,
        192,
        "fetch",
        "                raise IssueError(\"Issue の編集履歴を最後まで取得できない\")",
    );
    pub const FETCH_TRY_RAISE: Frame = Frame::new(
        LEGACY,
        195,
        "fetch",
        "            raise IssueError(\"Issue の編集者と編集履歴を取得できない。実行せず人に確認してください\") from exc",
    );
    pub const FETCH_SNAPSHOT: Frame = Frame::new(
        LEGACY,
        196,
        "fetch",
        "    return snapshot(repo, issue, result[\"title\"], result[\"body\"], author, author_is_bot,",
    );
    pub const CHECK_EXEC_SINCE: Frame = Frame::new(
        LEGACY,
        261,
        "check_execution",
        "    since = None if edits_since in {None, \"null\"} else edit_time(edits_since)",
    );
    pub const CHECK_EXEC_AFTER: Frame = Frame::new(
        LEGACY,
        264,
        "check_execution",
        "        raise IssueError(\"保持した編集日時が今回の最終編集より後。実行せず人に確認してください\")",
    );
    pub const CHECK_EXEC_SHA: Frame = Frame::new(
        LEGACY,
        266,
        "check_execution",
        "        raise IssueError(\"人が確認した本文と今回の本文が違う。実行せず確認を取り直してください\")",
    );
    pub const CHECK_EXEC_FOREIGN_RAISE: Frame = Frame::new(
        LEGACY,
        272,
        "check_execution",
        "        raise IssueError(\"Issue の作者または確認対象の編集者が実行者と違う。実行せず、取得した本文と\"",
    );
    pub const MAIN_PRINT_EXECUTION: Frame = Frame::new(
        LEGACY,
        506,
        "main",
        "            print(json.dumps({key: value for key, value in exc.value.items() if key != \"body\"},",
    );
    pub const LEXISTS: Frame = Frame::new(POSIXPATH, 177, "lexists", "        os.lstat(path)");
    pub const PATH_ABSOLUTE: Frame = Frame::new(
        PATHLIB,
        1062,
        "absolute",
        "        return self._from_parts([self._accessor.getcwd()] + self._parts)",
    );

    // ---- 単位 5: run_update・run_create・check_digest・public_security(旧版)・urllib/parse.py
    pub const RUN_CREATE: Frame = Frame::new(
        LEGACY,
        461,
        "run",
        "        result = run_create(args, repo)",
    );
    pub const RUN_UPDATE_ISSUE_RAISE: Frame = Frame::new(
        LEGACY,
        373,
        "run_update",
        "        raise IssueError(\"指定した Issue 番号と本文の控えの番号が違う\")",
    );
    pub const RUN_UPDATE_DIGEST: Frame = Frame::new(
        LEGACY,
        374,
        "run_update",
        "    check_digest(before, body, args.expect_task_digest)",
    );
    pub const CHECK_DIGEST_RAISE: Frame = Frame::new(
        LEGACY,
        344,
        "check_digest",
        "        raise IssueError(\"承認した本文の値と一致しない。設計の承認を取り直してください\")",
    );
    pub const RUN_UPDATE_CHECKBOX: Frame = Frame::new(
        LEGACY,
        376,
        "run_update",
        "        check_checkboxes(before[\"body\"], body)",
    );
    pub const RUN_UPDATE_RESOLVE: Frame = Frame::new(
        LEGACY,
        377,
        "run_update",
        "    repo = resolve_repo(args.dir)",
    );
    pub const RUN_UPDATE_REPO_RAISE: Frame = Frame::new(
        LEGACY,
        379,
        "run_update",
        "        raise IssueError(\"origin のリポジトリが本文の取得時と違う\")",
    );
    pub const RUN_UPDATE_PERMISSION: Frame = Frame::new(
        LEGACY,
        380,
        "run_update",
        "    public_security(permission(repo), args)",
    );
    pub const PUBLIC_SECURITY_RAISE: Frame = Frame::new(
        LEGACY,
        349,
        "public_security",
        "        raise IssueError(\"セキュリティ修正を公開 Issue に書く前の承認が必要(--approve-public-security)\")",
    );
    pub const RUN_UPDATE_FETCH: Frame = Frame::new(
        LEGACY,
        381,
        "run_update",
        "    current = fetch(repo, before[\"issue\"])",
    );
    pub const RUN_UPDATE_CHANGED_RAISE: Frame = Frame::new(
        LEGACY,
        384,
        "run_update",
        "        raise IssueError(\"Issue 本文または作者・編集者・実行者が取得後に変わった。書かずに停止する\")",
    );
    pub const RUN_UPDATE_EDIT: Frame = Frame::new(
        LEGACY,
        386,
        "run_update",
        "        gh(repo, \"issue\", \"edit\", str(args.issue), \"--body-file\", \"-\", body=body)",
    );
    pub const RUN_UPDATE_REFETCH: Frame = Frame::new(
        LEGACY,
        387,
        "run_update",
        "        result = fetch(repo, args.issue, check_history=False)",
    );
    pub const RUN_UPDATE_WRITE_RAISE: Frame = Frame::new(
        LEGACY,
        390,
        "run_update",
        "        raise IssueError(\"Issue 書込を試みた後に失敗した。変更済みの可能性がある。\"",
    );
    pub const RUN_UPDATE_BODY_RAISE: Frame = Frame::new(
        LEGACY,
        393,
        "run_update",
        "        raise IssueError(\"書込後の Issue 本文が意図した本文と一致しない。再書込せず確認してください\")",
    );
    pub const RUN_UPDATE_EDITOR_RAISE: Frame = Frame::new(
        LEGACY,
        397,
        "run_update",
        "        raise IssueError(\"書込後の最終編集者が実行者と一致しない。変更済みの可能性がある。再書込せず確認してください\")",
    );
    pub const RUN_CREATE_BODY: Frame = Frame::new(
        LEGACY,
        421,
        "run_create",
        "    body = read_text(args.body_file)",
    );
    pub const RUN_CREATE_TITLE: Frame =
        Frame::new(LEGACY, 422, "run_create", "    if not args.title.strip():");
    pub const RUN_CREATE_TITLE_RAISE: Frame = Frame::new(
        LEGACY,
        423,
        "run_create",
        "        raise IssueError(\"題名が空\")",
    );
    pub const RUN_CREATE_PERMISSION: Frame =
        Frame::new(LEGACY, 424, "run_create", "    info = permission(repo)");
    pub const RUN_CREATE_PUBLIC_RAISE: Frame = Frame::new(
        LEGACY,
        426,
        "run_create",
        "        raise IssueError(\"公開 Issue の新規作成には対象と題名を示した承認が必要(--approve-public)\")",
    );
    pub const RUN_CREATE_SECURITY: Frame =
        Frame::new(LEGACY, 427, "run_create", "    public_security(info, args)");
    pub const RUN_CREATE_GH: Frame = Frame::new(
        LEGACY,
        429,
        "run_create",
        "        raw = gh(repo, \"issue\", \"create\", \"--title\", args.title, \"--body-file\", \"-\", body=body)",
    );
    pub const RUN_CREATE_URL: Frame = Frame::new(
        LEGACY,
        430,
        "run_create",
        "        url = urlsplit(raw.decode(\"utf-8\").strip())",
    );
    pub const RUN_CREATE_URL_RAISE: Frame = Frame::new(
        LEGACY,
        435,
        "run_create",
        "            raise IssueError(\"作成した Issue の URL を確定できない\")",
    );
    pub const RUN_CREATE_FETCH: Frame = Frame::new(
        LEGACY,
        436,
        "run_create",
        "        result = fetch(repo, int(match[3]), check_history=False)",
    );
    pub const RUN_CREATE_MISMATCH_RAISE: Frame = Frame::new(
        LEGACY,
        438,
        "run_create",
        "            raise IssueError(\"作成後の題名または本文が一致しない\")",
    );
    pub const RUN_CREATE_ACTOR_RAISE: Frame = Frame::new(
        LEGACY,
        441,
        "run_create",
        "            raise IssueError(\"作成後の作者または最終編集者が実行者と一致しない\")",
    );
    pub const RUN_CREATE_SAVE: Frame = Frame::new(
        LEGACY,
        442,
        "run_create",
        "        save_snapshot(args.out, result)",
    );
    pub const RUN_CREATE_FAILED_RAISE: Frame = Frame::new(
        LEGACY,
        445,
        "run_create",
        "        raise IssueError(\"Issue 作成を試みた後に失敗した。作成済みの可能性がある。\"",
    );
    pub const URLSPLIT_IPV6: Frame = Frame::new(
        URLLIB,
        483,
        "urlsplit",
        "            raise ValueError(\"Invalid IPv6 URL\")",
    );
    pub const URLSPLIT_CHECK: Frame =
        Frame::new(URLLIB, 488, "urlsplit", "    _checknetloc(netloc)");
    pub const CHECKNETLOC_RAISE: Frame = Frame::new(
        URLLIB,
        433,
        "_checknetloc",
        "            raise ValueError(\"netloc '\" + netloc + \"' contains invalid \" +",
    );

    /// 表の全部(単体検査と比較器が、元の行と照らす)。
    pub const ALL: &[Frame] = &[
        MODULE,
        MAIN_PARSE,
        POSITIVE_RAISES,
        POSITIVE_INT,
        HELP_CALL,
        SUBPARSERS_CALL,
        PARSE_ARGS,
        PARSE_ARGS_ERROR,
        PARSE_KNOWN_ARGS,
        PARSE_KNOWN_ARGS_ERROR,
        CLASSIFY,
        TAKE_ACTION_VALUES,
        TAKE_ACTION_CALL,
        CONSUME_OPTIONAL_SINGLE_DASH,
        CONSUME_OPTIONAL_IGNORED,
        CONSUME_OPTIONAL_MATCH,
        CONSUME_OPTIONAL_TAKE,
        CONSUME_POSITIONALS_TAKE,
        LOOP_POSITIONALS,
        LOOP_OPTIONAL,
        LAST_POSITIONALS,
        REQUIRED_ERROR,
        MATCH_ARGUMENT_RAISES,
        PARSE_OPTIONAL_ERROR,
        GET_VALUES_VALUE,
        GET_VALUES_CHECK,
        GET_VALUE_CALL,
        GET_VALUE_TYPE_ERROR,
        GET_VALUE_VALUE_ERROR,
        CHECK_VALUE_RAISES,
        PRINT_USAGE,
        PRINT_HELP,
        PRINT_MESSAGE,
        EXIT_PRINTS,
        ERROR_USAGE,
        ERROR_EXIT,
        MAIN_RUN,
        MAIN_STOP,
        MAIN_PRINT_RESULT,
        RUN_UPDATE_CALL,
        RUN_UPDATE_SNAPSHOT,
        RUN_UPDATE_BODY,
        RUN_UPDATE_CHECK,
        READ_SNAPSHOT_JSON,
        READ_SNAPSHOT_SHA,
        READ_SNAPSHOT_FORMAT,
        READ_SNAPSHOT_HISTORY,
        READ_SNAPSHOT_KEYS,
        READ_SNAPSHOT_FRESH,
        READ_SNAPSHOT_MISMATCH,
        READ_TEXT_READ,
        READ_TEXT_RAISE,
        JSON_OBJECT_LOADS,
        JSON_OBJECT_RAISE,
        JSON_OBJECT_NOT_DICT,
        RAW_SHA,
        ACTOR_LOGIN_RAISE,
        EDIT_TIME_RAISE,
        SNAPSHOT_BOT,
        SNAPSHOT_AUTHOR,
        SNAPSHOT_VIEWER,
        SNAPSHOT_EDITOR,
        SNAPSHOT_EDITOR_PAIR,
        SNAPSHOT_EDITS_LIST,
        SNAPSHOT_EDIT_SHAPE,
        SNAPSHOT_EDIT_EDITOR,
        SNAPSHOT_EDIT_TIME,
        SNAPSHOT_UNEDITED,
        SNAPSHOT_LATEST,
        SNAPSHOT_HISTORY,
        SNAPSHOT_SHA,
        CHECK_LINES,
        CHECK_FENCES,
        CHECK_FENCE_RAISE,
        CHECK_NOT_CHECKBOX,
        CHECK_CHANGED,
        READ_PATH_STAT,
        READ_PATH_NOT_REGULAR,
        READ_PATH_OPEN,
        READ_PATH_FSTAT,
        READ_PATH_NOT_REGULAR_FD,
        READ_PATH_READ,
        FENCE_INDENT,
        FENCE_UNCLOSED,
        LOADS_BOM,
        LOADS,
        DECODE,
        DECODE_EXTRA,
        RAW_DECODE_SCAN,
        RAW_DECODE_VALUE,
        DECODER_INIT,
        RUN_RESOLVE,
        RUN_PERMISSION,
        RESOLVE_IS_DIR,
        RESOLVE_NOT_DIR,
        RESOLVE_JUDGE,
        RESOLVE_GIT_FAILED,
        RESOLVE_NOT_UNIQUE,
        GH_RUN,
        GH_NOT_FOUND,
        GH_TIMEOUT,
        GH_OS,
        GH_FAILED,
        PERMISSION_GH,
        PERMISSION_RAISE,
        GIT_RUN,
        GIT_RAISE,
        LINES_GIT,
        LINES_RAISE,
        CONFIG_GIT,
        CONFIG_RAISE,
        SSH_RUN,
        SSH_OVERRIDDEN_CONFIG,
        TLS_CONFIG,
        TRUSTED_TLS,
        TRUSTED_OVERRIDDEN,
        TRUSTED_SSH,
        JUDGE_REMOTE,
        JUDGE_VCS,
        JUDGE_FETCH_URLS,
        JUDGE_PUSH_URLS,
        JUDGE_TRUSTED,
        SUBPROCESS_RUN_POPEN,
        SUBPROCESS_RUN_COMMUNICATE,
        POPEN_EXECUTE,
        EXECUTE_FORK,
        EXECUTE_RAISE,
        COMMUNICATE,
        COMMUNICATE_CHECK_TIMEOUT,
        COMMUNICATE_WAIT,
        COMMUNICATE_TRANSLATE_STDOUT,
        COMMUNICATE_TRANSLATE_STDERR,
        TRANSLATE_DECODE,
        CHECK_TIMEOUT_RAISE,
        WAIT_WAIT,
        WAIT_RAISE,
        PATH_IS_DIR,
        PATH_STAT,
        PATH_NEW,
        PATH_FROM_PARTS,
        PATH_PARSE_ARGS,
        RUN_OUTPUT_AVAILABLE,
        RUN_SNAPSHOT,
        RUN_SNAPSHOT_APPROVE,
        RUN_SNAPSHOT_EDITS,
        RUN_SNAPSHOT_BODY_OUT,
        RUN_SNAPSHOT_SAME,
        RUN_SNAPSHOT_SAME_RAISE,
        RUN_SNAPSHOT_FETCH,
        RUN_SNAPSHOT_SAVE,
        RUN_SNAPSHOT_SAVE_BODY,
        RUN_SNAPSHOT_CHECK,
        RUN_SNAPSHOT_RAISE,
        OUTPUT_AVAILABLE,
        OUTPUT_AVAILABLE_RAISE,
        SAVE_OPEN,
        SAVE_WITH,
        SAVE_WRITE,
        SAVE_SNAPSHOT,
        FETCH_VIEW,
        FETCH_NUMBER_RAISE,
        FETCH_AUTHOR,
        FETCH_BOT_RAISE,
        FETCH_USER,
        FETCH_GRAPHQL,
        FETCH_EDITED,
        FETCH_MISMATCH_AUTHOR,
        FETCH_MISMATCH_RAISE,
        FETCH_LAST,
        FETCH_EDITOR,
        FETCH_CHANGED_RAISE,
        FETCH_HISTORY,
        FETCH_NODES,
        FETCH_PAGE,
        FETCH_HISTORY_RAISE,
        FETCH_NODE,
        FETCH_CURSOR,
        FETCH_CURSOR_RAISE,
        FETCH_TRY_RAISE,
        FETCH_SNAPSHOT,
        CHECK_EXEC_SINCE,
        CHECK_EXEC_AFTER,
        CHECK_EXEC_SHA,
        CHECK_EXEC_FOREIGN_RAISE,
        MAIN_PRINT_EXECUTION,
        LEXISTS,
        PATH_ABSOLUTE,
        RUN_CREATE,
        RUN_UPDATE_ISSUE_RAISE,
        RUN_UPDATE_DIGEST,
        CHECK_DIGEST_RAISE,
        RUN_UPDATE_CHECKBOX,
        RUN_UPDATE_RESOLVE,
        RUN_UPDATE_REPO_RAISE,
        RUN_UPDATE_PERMISSION,
        PUBLIC_SECURITY_RAISE,
        RUN_UPDATE_FETCH,
        RUN_UPDATE_CHANGED_RAISE,
        RUN_UPDATE_EDIT,
        RUN_UPDATE_REFETCH,
        RUN_UPDATE_WRITE_RAISE,
        RUN_UPDATE_BODY_RAISE,
        RUN_UPDATE_EDITOR_RAISE,
        RUN_CREATE_BODY,
        RUN_CREATE_TITLE,
        RUN_CREATE_TITLE_RAISE,
        RUN_CREATE_PERMISSION,
        RUN_CREATE_PUBLIC_RAISE,
        RUN_CREATE_SECURITY,
        RUN_CREATE_GH,
        RUN_CREATE_URL,
        RUN_CREATE_URL_RAISE,
        RUN_CREATE_FETCH,
        RUN_CREATE_MISMATCH_RAISE,
        RUN_CREATE_ACTOR_RAISE,
        RUN_CREATE_SAVE,
        RUN_CREATE_FAILED_RAISE,
        URLSPLIT_IPV6,
        URLSPLIT_CHECK,
        CHECKNETLOC_RAISE,
    ];
}

/// 例外の行の種類と str。`type_name` は表示の名前(組込みと `__main__` は名前だけ、ほかは `module.qualname`)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Exception {
    pub type_name: &'static str,
    pub value: String,
}

impl Exception {
    pub fn new(type_name: &'static str, value: impl Into<String>) -> Self {
        Self {
            type_name,
            value: value.into(),
        }
    }

    /// OS エラー(ファイル名なし)。種類はこの実行物の OS の番号で errno から選ぶ。
    pub fn os(errno: i32) -> Self {
        Self {
            type_name: super::oserror::exception_type(errno),
            value: super::oserror::os_error_text(errno, &super::strerror(errno), None),
        }
    }

    /// SIGINT による中断。
    pub fn keyboard_interrupt() -> Self {
        Self::new("KeyboardInterrupt", "")
    }
}

/// 前の例外とのつなぎ方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Link {
    /// `raise … from 前`(`__cause__`)。
    Cause,
    /// `except` の中で起きた(`__context__`)。
    Context,
}

/// 連鎖の 1 段。`link` は、1 つ前の段とのつなぎ方(先頭の段では使わない)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Traceback {
    pub frames: Vec<Frame>,
    pub exception: Exception,
    pub link: Link,
}

impl Traceback {
    pub fn new(frames: Vec<Frame>, exception: Exception) -> Self {
        Self {
            frames,
            exception,
            link: Link::Context,
        }
    }
}

/// 捕まえない例外(連鎖の古い順。最後が投げた例外)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Raised(pub Vec<Traceback>);

impl Raised {
    pub fn single(frames: Vec<Frame>, exception: Exception) -> Self {
        Self(vec![Traceback::new(frames, exception)])
    }

    /// `raise … from 前` の例外を、今までの連鎖の後ろにつなぐ。
    pub fn caused(mut self, frames: Vec<Frame>, exception: Exception) -> Self {
        self.0.push(Traceback {
            frames,
            exception,
            link: Link::Cause,
        });
        self
    }

    /// `except` の中で起きた例外を、今までの連鎖の後ろにつなぐ。
    pub fn during(mut self, frames: Vec<Frame>, exception: Exception) -> Self {
        self.0.push(Traceback {
            frames,
            exception,
            link: Link::Context,
        });
        self
    }

    /// 最後の例外が KeyboardInterrupt か(終了で自分へ SIGINT を送るか)。
    pub fn is_interrupt(&self) -> bool {
        self.0
            .last()
            .is_some_and(|traceback| traceback.exception.type_name == "KeyboardInterrupt")
    }
}

/// `flush_std_files` が書き出せなかった stdout の repr(UTF-8 に固定した基準の環境)。
pub const STDOUT_REPR: &str = "<_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>";
