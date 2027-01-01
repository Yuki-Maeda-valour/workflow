//! 旧版の呼出履歴の定型。
//! - `File` 欄は固定名(旧スクリプトは `publish-guard.py`、標準ライブラリは `argparse.py`・`genericpath.py` など。
//!   2026-11-11 17:58・21:35 の決定)。
//! - 行番号・関数名・ソースの行は、旧版と本家 CPython 3.10.11 の標準ライブラリを、旧版を動かして測った値。
//!   比較器が旧版の出力と照らす。

/// 呼出履歴の 1 フレーム。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub file: &'static str,
    pub line: u32,
    pub name: &'static str,
    pub source: &'static str,
}

const fn frame(file: &'static str, line: u32, name: &'static str, source: &'static str) -> Frame {
    Frame {
        file,
        line,
        name,
        source,
    }
}

const LEGACY: &str = "publish-guard.py";
const ARGPARSE: &str = "argparse.py";
const GENERICPATH: &str = "genericpath.py";

pub const MODULE: Frame = frame(LEGACY, 397, "<module>", "raise SystemExit(main())");
pub const MAIN_PARSE: Frame = frame(LEGACY, 383, "main", "args = parser.parse_args()");
pub const MAIN_ISDIR: Frame = frame(LEGACY, 386, "main", "if not os.path.isdir(args.dir):");
pub const MAIN_DIR_PRINT: Frame = frame(
    LEGACY,
    387,
    "main",
    "print(\"--dir がディレクトリでない\", file=sys.stderr)",
);

pub const PARSE_ARGS: Frame = frame(
    ARGPARSE,
    1833,
    "parse_args",
    "args, argv = self.parse_known_args(args, namespace)",
);
pub const PARSE_ARGS_ERROR: Frame = frame(
    ARGPARSE,
    1836,
    "parse_args",
    "self.error(msg % ' '.join(argv))",
);
pub const KNOWN: Frame = frame(
    ARGPARSE,
    1866,
    "parse_known_args",
    "namespace, args = self._parse_known_args(args, namespace)",
);
pub const KNOWN_ERROR: Frame = frame(ARGPARSE, 1869, "parse_known_args", "self.error(str(err))");
pub const INNER_OPTIONAL: Frame = frame(
    ARGPARSE,
    1910,
    "_parse_known_args",
    "option_tuple = self._parse_optional(arg_string)",
);
pub const INNER_CONSUME: Frame = frame(
    ARGPARSE,
    2079,
    "_parse_known_args",
    "start_index = consume_optional(start_index)",
);
pub const INNER_REQUIRED: Frame = frame(
    ARGPARSE,
    2107,
    "_parse_known_args",
    "self.error(_('the following arguments are required: %s') %",
);
pub const CONSUME_BUNDLED: Frame = frame(
    ARGPARSE,
    1987,
    "consume_optional",
    "raise ArgumentError(action, msg % explicit_arg)",
);
pub const CONSUME_LONG: Frame = frame(
    ARGPARSE,
    2001,
    "consume_optional",
    "raise ArgumentError(action, msg % explicit_arg)",
);
pub const CONSUME_MATCH: Frame = frame(
    ARGPARSE,
    2009,
    "consume_optional",
    "arg_count = match_argument(action, selected_patterns)",
);
pub const CONSUME_TAKE: Frame = frame(
    ARGPARSE,
    2019,
    "consume_optional",
    "take_action(action, args, option_string)",
);
pub const TAKE_ACTION: Frame = frame(
    ARGPARSE,
    1943,
    "take_action",
    "action(self, namespace, argument_values, option_string)",
);
pub const HELP_CALL: Frame = frame(ARGPARSE, 1106, "__call__", "parser.print_help()");
pub const MATCH_RAISE: Frame = frame(
    ARGPARSE,
    2174,
    "_match_argument",
    "raise ArgumentError(action, msg)",
);
pub const OPTIONAL_ERROR: Frame =
    frame(ARGPARSE, 2230, "_parse_optional", "self.error(msg % args)");
pub const ERROR_USAGE: Frame = frame(ARGPARSE, 2592, "error", "self.print_usage(_sys.stderr)");
pub const ERROR_EXIT: Frame = frame(
    ARGPARSE,
    2594,
    "error",
    "self.exit(2, _('%(prog)s: error: %(message)s\\n') % args)",
);
pub const EXIT_PRINT: Frame = frame(
    ARGPARSE,
    2580,
    "exit",
    "self._print_message(message, _sys.stderr)",
);
pub const PRINT_USAGE: Frame = frame(
    ARGPARSE,
    2562,
    "print_usage",
    "self._print_message(self.format_usage(), file)",
);
pub const PRINT_HELP: Frame = frame(
    ARGPARSE,
    2567,
    "print_help",
    "self._print_message(self.format_help(), file)",
);
pub const PRINT_MESSAGE: Frame = frame(ARGPARSE, 2573, "_print_message", "file.write(message)");
pub const ISDIR: Frame = frame(GENERICPATH, 42, "isdir", "st = os.stat(s)");

const SUBPROCESS: &str = "subprocess.py";
const RE: &str = "re.py";

pub const MAIN_PUBLISH: Frame = frame(LEGACY, 390, "main", "return publish(args)");
pub const MAIN_FAILED_PRINT: Frame = frame(LEGACY, 392, "main", "print(str(exc), file=sys.stderr)");
pub const PUBLISH_LOCAL: Frame = frame(
    LEGACY,
    335,
    "publish",
    "local_checked_sha(args.dir, args.branch, args.sha)",
);
pub const LOCAL_OID: Frame = frame(
    LEGACY,
    162,
    "local_checked_sha",
    "if not OID.fullmatch(held_sha):",
);
pub const LOCAL_REV_PARSE: Frame = frame(
    LEGACY,
    166,
    "local_checked_sha",
    "actual = git(directory, \"rev-parse\", \"--verify\", \"--quiet\", f\"refs/heads/{branch}\").strip()",
);
pub const LOCAL_CAT_FILE: Frame = frame(
    LEGACY,
    169,
    "local_checked_sha",
    "git(directory, \"cat-file\", \"-e\", f\"{held_sha}^{{commit}}\")",
);
pub const PUBLISH_PUSH_CONFIG: Frame = frame(
    LEGACY,
    341,
    "publish",
    "config_checked(args.dir, args.config_digest)",
);
pub const PUBLISH_PUSH_URL: Frame = frame(
    LEGACY,
    342,
    "publish",
    "effective_push_url_checked(args.dir, args.push_url_digest)",
);
pub const PUBLISH_PR_ORIGIN: Frame = frame(
    LEGACY,
    355,
    "publish",
    "origin_checked(args.dir, args.repo)",
);
pub const PUBLISH_PR_CONFIG: Frame = frame(
    LEGACY,
    356,
    "publish",
    "config_checked(args.dir, args.config_digest)",
);
pub const PUBLISH_PUSH_ONLY_PUSH: Frame = frame(
    LEGACY,
    344,
    "publish",
    "git(args.dir, \"push\", \"--no-follow-tags\", \"--recurse-submodules=no\", \"origin\", f\"{args.sha}:{destination}\")",
);
pub const PUBLISH_PUSH_ONLY_REMOTE: Frame = frame(
    LEGACY,
    345,
    "publish",
    "remote_checked(args.dir, args.branch, args.sha)",
);
pub const PUBLISH_PUSH_ONLY_PRINT: Frame = frame(LEGACY, 347, "publish", "print(\"PUSH_ONLY\")");
pub const PUBLISH_PR_PUSH: Frame = frame(
    LEGACY,
    358,
    "publish",
    "git(args.dir, \"push\", \"--no-follow-tags\", \"--recurse-submodules=no\", \"origin\", f\"{args.sha}:{destination}\")",
);
pub const PUBLISH_PR_REMOTE: Frame = frame(
    LEGACY,
    359,
    "publish",
    "remote_checked(args.dir, args.branch, args.sha)",
);
pub const PUBLISH_PR_TRACKING: Frame = frame(
    LEGACY,
    362,
    "publish",
    "set_tracking(args.dir, args.branch)",
);
/// 2 行にまたがる呼出し(:223-224)。Python 3.10 の段の行番号は、呼出しの始めの行(群 `decode` が旧版と照らす)。
pub const REMOTE_GIT: Frame = frame(
    LEGACY,
    223,
    "remote_checked",
    "output = git(directory, \"push\", \"--dry-run\", \"--porcelain\", \"--no-follow-tags\",",
);
pub const TRACKING_REMOTE: Frame = frame(
    LEGACY,
    236,
    "set_tracking",
    "git(directory, \"config\", \"--local\", \"--replace-all\", f\"branch.{branch}.remote\", \"origin\")",
);
pub const TRACKING_MERGE: Frame = frame(
    LEGACY,
    237,
    "set_tracking",
    "git(directory, \"config\", \"--local\", \"--replace-all\", f\"branch.{branch}.merge\", f\"refs/heads/{branch}\")",
);
pub const DECISION_TOOL: Frame = frame(
    LEGACY,
    174,
    "origin_decision",
    "data = json.loads(tool(directory, \"origin-repo.py\"))",
);
pub const ORIGIN_DECISION: Frame = frame(
    LEGACY,
    183,
    "origin_checked",
    "data = origin_decision(directory)",
);
pub const CONFIG_FORM: Frame = frame(
    LEGACY,
    190,
    "config_checked",
    "if not re.fullmatch(r\"sha256:[0-9a-f]{64}\", expected):",
);
pub const CONFIG_TOOL: Frame = frame(
    LEGACY,
    192,
    "config_checked",
    "tool(directory, \"git-config-digest.py\", \"--expect\", expected)",
);
pub const PUSH_URL_DECISION: Frame = frame(
    LEGACY,
    204,
    "effective_push_url_checked",
    "data = origin_decision(directory)",
);
pub const PUSH_URL_GIT: Frame = frame(
    LEGACY,
    207,
    "effective_push_url_checked",
    "urls = [line for line in git(directory, \"remote\", \"get-url\", \"--push\", \"--all\", \"origin\").splitlines() if line]",
);
pub const TOOL_RUN: Frame = frame(
    LEGACY,
    142,
    "tool",
    "done = run([sys.executable, \"-B\", str(Path(__file__).with_name(script)), \"--dir\", directory, *args],",
);
pub const RE_FULLMATCH: Frame = frame(
    RE,
    195,
    "fullmatch",
    "return _compile(pattern, flags).fullmatch(string)",
);
pub const GIT_RUN: Frame = frame(
    LEGACY,
    134,
    "git",
    "done = run([\"git\", \"-C\", directory, *SAFE_GIT_PREFIX, *args], timeout=GIT_TIMEOUT, env=env)",
);
pub const RUN_SUBPROCESS: Frame = frame(LEGACY, 120, "run", "return subprocess.run(");
pub const SUBPROCESS_RUN: Frame = frame(
    SUBPROCESS,
    505,
    "run",
    "stdout, stderr = process.communicate(input, timeout=timeout)",
);
pub const COMMUNICATE: Frame = frame(
    SUBPROCESS,
    1154,
    "communicate",
    "stdout, stderr = self._communicate(input, endtime, timeout)",
);
pub const COMMUNICATE_STDOUT: Frame = frame(
    SUBPROCESS,
    2059,
    "_communicate",
    "stdout = self._translate_newlines(stdout,",
);
pub const COMMUNICATE_STDERR: Frame = frame(
    SUBPROCESS,
    2063,
    "_communicate",
    "stderr = self._translate_newlines(stderr,",
);
pub const TRANSLATE: Frame = frame(
    SUBPROCESS,
    1031,
    "_translate_newlines",
    "data = data.decode(encoding, errors)",
);

// 単位 5(本文・PR の作成と照合・URL・JSON)のフレーム。
const PARSE: &str = "parse.py";
const JSON_INIT: &str = "__init__.py";
const JSON_DECODER: &str = "decoder.py";
const POSIXPATH: &str = "posixpath.py";

pub const PUBLISH_CREATED: Frame = frame(
    LEGACY,
    363,
    "publish",
    "url = created_pr_checked(args.dir, args.gh, args.repo, args.branch, args.base, args.sha, args.body_file, args.title)",
);
pub const PUBLISH_URL_PRINT: Frame = frame(LEGACY, 364, "publish", "print(url)");
pub const CREATED_BODY: Frame = frame(
    LEGACY,
    301,
    "created_pr_checked",
    "body_text = read_body(directory, body)",
);
pub const CREATED_CREATE: Frame = frame(
    LEGACY,
    302,
    "created_pr_checked",
    "create = run([gh, \"pr\", \"create\", \"-R\", repo, \"--base\", base, \"--head\", branch,",
);
pub const CREATED_URL: Frame = frame(
    LEGACY,
    306,
    "created_pr_checked",
    "url, number = exact_pr_url(create.stdout, repo)",
);
pub const CREATED_API: Frame = frame(
    LEGACY,
    308,
    "created_pr_checked",
    "view = run([gh, \"api\", \"--hostname\", host, f\"repos/{owner}/{name}/pulls/{number}\"], timeout=GH_TIMEOUT)",
);
pub const CREATED_JSON: Frame = frame(
    LEGACY,
    312,
    "created_pr_checked",
    "data = json.loads(view.stdout)",
);
pub const CREATED_HEAD: Frame = frame(
    LEGACY,
    316,
    "created_pr_checked",
    "head = data.get(\"head\") or {}",
);
pub const BODY_FIRST_FSTAT: Frame = frame(LEGACY, 261, "read_body", "found = os.fstat(leaf)");
pub const BODY_READ: Frame = frame(
    LEGACY,
    267,
    "read_body",
    "piece = os.read(leaf, min(65536, remaining))",
);
pub const BODY_LAST_FSTAT: Frame = frame(LEGACY, 273, "read_body", "after = os.fstat(leaf)");
pub const URL_PARSE: Frame = frame(LEGACY, 290, "exact_pr_url", "parsed = urlparse(url)");
pub const URL_NUMBER: Frame = frame(
    LEGACY,
    295,
    "exact_pr_url",
    "or not pieces[4].isdigit() or int(pieces[4]) <= 0):",
);
pub const PARSE_URLPARSE: Frame = frame(
    PARSE,
    392,
    "urlparse",
    "splitresult = urlsplit(url, scheme, allow_fragments)",
);
pub const PARSE_IPV6: Frame = frame(
    PARSE,
    483,
    "urlsplit",
    "raise ValueError(\"Invalid IPv6 URL\")",
);
pub const PARSE_CHECK: Frame = frame(PARSE, 488, "urlsplit", "_checknetloc(netloc)");
pub const PARSE_NFKC: Frame = frame(
    PARSE,
    433,
    "_checknetloc",
    "raise ValueError(\"netloc '\" + netloc + \"' contains invalid \" +",
);
pub const JSON_LOADS: Frame = frame(JSON_INIT, 346, "loads", "return _default_decoder.decode(s)");
pub const JSON_DECODE: Frame = frame(
    JSON_DECODER,
    337,
    "decode",
    "obj, end = self.raw_decode(s, idx=_w(s, 0).end())",
);
pub const JSON_RAW_DECODE: Frame = frame(
    JSON_DECODER,
    353,
    "raw_decode",
    "obj, end = self.scan_once(s, idx)",
);
pub const JSON_ERROR_INIT: Frame = frame(
    JSON_DECODER,
    32,
    "__init__",
    "lineno = doc.count('\\n', 0, pos) + 1",
);
pub const SUBPROCESS_POPEN: Frame = frame(
    SUBPROCESS,
    503,
    "run",
    "with Popen(*popenargs, **kwargs) as process:",
);
pub const POPEN_INIT: Frame = frame(
    SUBPROCESS,
    971,
    "__init__",
    "self._execute_child(args, executable, preexec_fn, close_fds,",
);
pub const POPEN_EXECUTE: Frame = frame(
    SUBPROCESS,
    1738,
    "_execute_child",
    "and os.path.dirname(executable)",
);
pub const POSIXPATH_DIRNAME: Frame = frame(POSIXPATH, 152, "dirname", "p = os.fspath(p)");

/// 全部のフレーム(比較器が旧版のソースと照らす口に使う)。
pub const ALL: &[Frame] = &[
    MODULE,
    MAIN_PARSE,
    MAIN_ISDIR,
    MAIN_DIR_PRINT,
    PARSE_ARGS,
    PARSE_ARGS_ERROR,
    KNOWN,
    KNOWN_ERROR,
    INNER_OPTIONAL,
    INNER_CONSUME,
    INNER_REQUIRED,
    CONSUME_BUNDLED,
    CONSUME_LONG,
    CONSUME_MATCH,
    CONSUME_TAKE,
    TAKE_ACTION,
    HELP_CALL,
    MATCH_RAISE,
    OPTIONAL_ERROR,
    ERROR_USAGE,
    ERROR_EXIT,
    EXIT_PRINT,
    PRINT_USAGE,
    PRINT_HELP,
    PRINT_MESSAGE,
    ISDIR,
    MAIN_PUBLISH,
    MAIN_FAILED_PRINT,
    PUBLISH_LOCAL,
    LOCAL_OID,
    LOCAL_REV_PARSE,
    LOCAL_CAT_FILE,
    PUBLISH_PUSH_CONFIG,
    PUBLISH_PUSH_URL,
    PUBLISH_PR_ORIGIN,
    PUBLISH_PR_CONFIG,
    PUBLISH_PUSH_ONLY_PUSH,
    PUBLISH_PUSH_ONLY_REMOTE,
    PUBLISH_PUSH_ONLY_PRINT,
    PUBLISH_PR_PUSH,
    PUBLISH_PR_REMOTE,
    PUBLISH_PR_TRACKING,
    REMOTE_GIT,
    TRACKING_REMOTE,
    TRACKING_MERGE,
    DECISION_TOOL,
    ORIGIN_DECISION,
    CONFIG_FORM,
    CONFIG_TOOL,
    PUSH_URL_DECISION,
    PUSH_URL_GIT,
    TOOL_RUN,
    RE_FULLMATCH,
    GIT_RUN,
    RUN_SUBPROCESS,
    SUBPROCESS_RUN,
    COMMUNICATE,
    COMMUNICATE_STDOUT,
    COMMUNICATE_STDERR,
    TRANSLATE,
    PUBLISH_CREATED,
    PUBLISH_URL_PRINT,
    CREATED_BODY,
    CREATED_CREATE,
    CREATED_URL,
    CREATED_API,
    CREATED_JSON,
    CREATED_HEAD,
    BODY_FIRST_FSTAT,
    BODY_READ,
    BODY_LAST_FSTAT,
    URL_PARSE,
    URL_NUMBER,
    PARSE_URLPARSE,
    PARSE_IPV6,
    PARSE_CHECK,
    PARSE_NFKC,
    JSON_LOADS,
    JSON_DECODE,
    JSON_RAW_DECODE,
    JSON_ERROR_INIT,
    SUBPROCESS_POPEN,
    POPEN_INIT,
    POPEN_EXECUTE,
    POSIXPATH_DIRNAME,
];

/// 子を起動する呼出元(旧版の行)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CallSite {
    /// `local_checked_sha` の `git rev-parse`(:166)。
    RevParse,
    /// `local_checked_sha` の `git cat-file -e`(:169)。
    CatFile,
    /// `effective_push_url_checked` の `git remote get-url --push --all origin`(:207。push-only の順 9)。
    PushUrl,
    /// push-only の経路の `git push`(:344)。
    PushOnlyPush,
    /// push-only の経路の `remote_checked` の `git push --dry-run --porcelain`(:345 → :223)。
    PushOnlyDryRun,
    /// PR の経路の `git push`(:358)。
    PrPush,
    /// PR の経路の `remote_checked` の `git push --dry-run --porcelain`(:359 → :223)。
    PrDryRun,
    /// `set_tracking` の `branch.<B>.remote` の書込み(:362 → :236)。
    TrackingRemote,
    /// `set_tracking` の `branch.<B>.merge` の書込み(:362 → :237)。
    TrackingMerge,
    /// 確かめの子(`tool` :142)。
    Tool(ToolCall),
    /// `created_pr_checked` の `gh pr create`(:302)。
    GhCreate,
    /// `created_pr_checked` の `gh api`(:308)。
    GhApi,
}

/// 確かめの子を起動する経路。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ToolCall {
    /// PR の経路の origin の判定(:355 → :183 → :174)。
    PrOrigin,
    /// PR の経路の設定の確認値(:356 → :192)。
    PrConfig,
    /// push-only の経路の設定の確認値(:341 → :192)。
    PushConfig,
    /// push-only の経路の origin の判定(:342 → :204 → :174)。
    PushOrigin,
}

/// 設定の確認値の確かめ(`config_checked`)を呼ぶ経路。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConfigCall {
    /// PR の経路(:356)。
    Pr,
    /// push-only の経路(:341)。
    Push,
}

impl ConfigCall {
    fn publish(self) -> Frame {
        match self {
            ConfigCall::Pr => PUBLISH_PR_CONFIG,
            ConfigCall::Push => PUBLISH_PUSH_CONFIG,
        }
    }
}

impl CallSite {
    /// `publish` から呼出元の行までのフレーム(外側から順)。
    fn caller(self) -> &'static [Frame] {
        match self {
            CallSite::RevParse => &[PUBLISH_LOCAL, LOCAL_REV_PARSE],
            CallSite::CatFile => &[PUBLISH_LOCAL, LOCAL_CAT_FILE],
            CallSite::PushUrl => &[PUBLISH_PUSH_URL, PUSH_URL_GIT],
            CallSite::PushOnlyPush => &[PUBLISH_PUSH_ONLY_PUSH],
            CallSite::PushOnlyDryRun => &[PUBLISH_PUSH_ONLY_REMOTE, REMOTE_GIT],
            CallSite::PrPush => &[PUBLISH_PR_PUSH],
            CallSite::PrDryRun => &[PUBLISH_PR_REMOTE, REMOTE_GIT],
            CallSite::TrackingRemote => &[PUBLISH_PR_TRACKING, TRACKING_REMOTE],
            CallSite::TrackingMerge => &[PUBLISH_PR_TRACKING, TRACKING_MERGE],
            CallSite::Tool(ToolCall::PrOrigin) => {
                &[PUBLISH_PR_ORIGIN, ORIGIN_DECISION, DECISION_TOOL]
            }
            CallSite::Tool(ToolCall::PrConfig) => &[PUBLISH_PR_CONFIG, CONFIG_TOOL],
            CallSite::Tool(ToolCall::PushConfig) => &[PUBLISH_PUSH_CONFIG, CONFIG_TOOL],
            CallSite::Tool(ToolCall::PushOrigin) => {
                &[PUBLISH_PUSH_URL, PUSH_URL_DECISION, DECISION_TOOL]
            }
            CallSite::GhCreate => &[PUBLISH_CREATED, CREATED_CREATE],
            CallSite::GhApi => &[PUBLISH_CREATED, CREATED_API],
        }
    }

    /// 呼出元から `run` までのフレーム(git は `git()`、確かめの子は `tool()` を通る。gh は `run` を直接呼ぶ)。
    fn runner(self) -> &'static [Frame] {
        match self {
            CallSite::Tool(_) => &[TOOL_RUN, RUN_SUBPROCESS],
            CallSite::RevParse
            | CallSite::CatFile
            | CallSite::PushUrl
            | CallSite::PushOnlyPush
            | CallSite::PushOnlyDryRun
            | CallSite::PrPush
            | CallSite::PrDryRun
            | CallSite::TrackingRemote
            | CallSite::TrackingMerge => &[GIT_RUN, RUN_SUBPROCESS],
            CallSite::GhCreate | CallSite::GhApi => &[RUN_SUBPROCESS],
        }
    }
}

/// 本文の読み込み(`read_body`)の途中の例外の所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BodyCall {
    /// 読む前の `os.fstat`(:261)。
    FirstFstat,
    /// `os.read`(:267)。
    Read,
    /// 読んだ後の `os.fstat`(:273)。
    LastFstat,
    /// 途中の SIGINT(比べるのは呼出履歴の最初の行と最後の行だけ)。
    Interrupt,
}

/// PR の URL の分解と番号の例外の所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum UrlCall {
    /// `Invalid IPv6 URL`(:290 → parse.py 392 → 483)。
    Ipv6,
    /// NFKC の確かめ(:290 → parse.py 392 → 488 → 433)。
    Nfkc,
    /// 番号の `int()`(:295)。
    Number,
}

/// 照合の JSON の読み込み(:312)の、捕まえない例外の所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JsonCall {
    /// C の走査の中(decoder.py 353)。
    Scan,
    /// 走査の中で作る `JSONDecodeError` の `__init__`(decoder.py 32)。
    DecodeErrorInit,
}

/// 子の出力のどちらか。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stream {
    Stdout,
    Stderr,
}

/// argparse の `error()` を呼んだ所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorOrigin {
    /// `parse_args` の `unrecognized arguments`(1836 行)。
    Extra,
    /// `parse_known_args` が `ArgumentError` を捕まえた所(1869 行)。
    Argument,
    /// `_parse_known_args` の必須の引数の欠け(2107 行)。
    Required,
    /// `_parse_optional` の `ambiguous option`(1910 行 → 2230 行)。
    Ambiguous,
}

/// `ArgumentError` を投げた所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Cause {
    /// `_match_argument` の `expected one argument`(2009 行 → 2174 行)。
    ExpectedOne,
    /// 短い名前の束ねの途中の `ignored explicit argument`(1987 行)。
    ExplicitBundled,
    /// 値を取らない名前への `ignored explicit argument`(2001 行)。
    ExplicitLong,
}

/// `error()` の中の書込み。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ErrorWrite {
    /// `print_usage(_sys.stderr)`。
    Usage,
    /// `exit(2, 文)` の `_print_message`。
    Message,
}

/// 呼出履歴の出る所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Site {
    /// `-h` の `print_help` の `file.write`。
    Help,
    /// argparse の `error()` の書込み。
    Error(ErrorOrigin, ErrorWrite),
    /// 捕まえた `ArgumentError` の呼出履歴(`parse_known_args` から下)。
    ArgumentError(Cause),
    /// `--dir` が値でない(`--dir=--` の `[]`)ときの `os.path.isdir` の `os.stat`。
    IsDir,
    /// `--dir がディレクトリでない` の print。
    DirPrint,
    /// `Failed` の文の print(:392)。
    FailedPrint,
    /// push-only の成功の `print("PUSH_ONLY")`(:347。PYTHONUNBUFFERED のときに書込みの例外が出る)。
    PushOnlyPrint,
    /// `--sha=--` の `[]` を `OID.fullmatch` に渡したとき(:162)。
    ShaType,
    /// `--config-digest=--` の `[]` を `re.fullmatch` に渡したとき(:190。re.py の `fullmatch` の中で TypeError)。
    ConfigType(ConfigCall),
    /// 子の出力の厳密な UTF-8 の復号の失敗(`_translate_newlines`)。
    Decode(CallSite, Stream),
    /// 子を待つ間か、起動の前の SIGINT(比べるのは呼出履歴の最初の行と最後の行だけ)。
    Interrupt(CallSite),
    /// 本文の読み込みの途中(:301 → `read_body`)。
    Body(BodyCall),
    /// PR の URL(:306 → `exact_pr_url`)。
    Url(UrlCall),
    /// 照合の JSON の読み込み(:312)。
    Json(JsonCall),
    /// 照合の JSON が dict でない(:316 の `data.get`)。
    ViewType,
    /// `--gh=--` の `[]` を `subprocess.run` に渡したとき(:302)。
    GhType,
    /// 成功の URL の print(:364)。
    UrlPrint,
}

impl Site {
    /// 呼出履歴のフレーム(外側から順)。
    pub fn frames(self) -> Vec<Frame> {
        let parse = |rest: &[Frame]| {
            let mut frames = vec![MODULE, MAIN_PARSE];
            frames.extend_from_slice(rest);
            frames
        };
        match self {
            Site::Help => parse(&[
                PARSE_ARGS,
                KNOWN,
                INNER_CONSUME,
                CONSUME_TAKE,
                TAKE_ACTION,
                HELP_CALL,
                PRINT_HELP,
                PRINT_MESSAGE,
            ]),
            Site::Error(origin, write) => {
                let mut frames = match origin {
                    ErrorOrigin::Extra => parse(&[PARSE_ARGS_ERROR]),
                    ErrorOrigin::Argument => parse(&[PARSE_ARGS, KNOWN_ERROR]),
                    ErrorOrigin::Required => parse(&[PARSE_ARGS, KNOWN, INNER_REQUIRED]),
                    ErrorOrigin::Ambiguous => {
                        parse(&[PARSE_ARGS, KNOWN, INNER_OPTIONAL, OPTIONAL_ERROR])
                    }
                };
                frames.extend_from_slice(match write {
                    ErrorWrite::Usage => &[ERROR_USAGE, PRINT_USAGE, PRINT_MESSAGE],
                    ErrorWrite::Message => &[ERROR_EXIT, EXIT_PRINT, PRINT_MESSAGE],
                });
                frames
            }
            Site::ArgumentError(cause) => {
                let mut frames = vec![KNOWN, INNER_CONSUME];
                frames.extend_from_slice(match cause {
                    Cause::ExpectedOne => &[CONSUME_MATCH, MATCH_RAISE],
                    Cause::ExplicitBundled => &[CONSUME_BUNDLED],
                    Cause::ExplicitLong => &[CONSUME_LONG],
                });
                frames
            }
            Site::IsDir => vec![MODULE, MAIN_ISDIR, ISDIR],
            Site::DirPrint => vec![MODULE, MAIN_DIR_PRINT],
            Site::FailedPrint => vec![MODULE, MAIN_FAILED_PRINT],
            Site::PushOnlyPrint => vec![MODULE, MAIN_PUBLISH, PUBLISH_PUSH_ONLY_PRINT],
            Site::ShaType => vec![MODULE, MAIN_PUBLISH, PUBLISH_LOCAL, LOCAL_OID],
            Site::ConfigType(call) => {
                vec![
                    MODULE,
                    MAIN_PUBLISH,
                    call.publish(),
                    CONFIG_FORM,
                    RE_FULLMATCH,
                ]
            }
            Site::Decode(call, stream) => {
                let mut frames = vec![MODULE, MAIN_PUBLISH];
                frames.extend_from_slice(call.caller());
                frames.extend_from_slice(call.runner());
                frames.extend_from_slice(&[SUBPROCESS_RUN, COMMUNICATE]);
                frames.push(match stream {
                    Stream::Stdout => COMMUNICATE_STDOUT,
                    Stream::Stderr => COMMUNICATE_STDERR,
                });
                frames.push(TRANSLATE);
                frames
            }
            Site::Interrupt(call) => {
                let mut frames = vec![MODULE, MAIN_PUBLISH];
                frames.extend_from_slice(call.caller());
                frames.extend_from_slice(call.runner());
                frames
            }
            Site::Body(call) => {
                let mut frames = vec![MODULE, MAIN_PUBLISH, PUBLISH_CREATED, CREATED_BODY];
                frames.push(match call {
                    BodyCall::FirstFstat => BODY_FIRST_FSTAT,
                    BodyCall::Read | BodyCall::Interrupt => BODY_READ,
                    BodyCall::LastFstat => BODY_LAST_FSTAT,
                });
                frames
            }
            Site::Url(call) => {
                let mut frames = vec![MODULE, MAIN_PUBLISH, PUBLISH_CREATED, CREATED_URL];
                frames.extend_from_slice(match call {
                    UrlCall::Ipv6 => &[URL_PARSE, PARSE_URLPARSE, PARSE_IPV6],
                    UrlCall::Nfkc => &[URL_PARSE, PARSE_URLPARSE, PARSE_CHECK, PARSE_NFKC],
                    UrlCall::Number => &[URL_NUMBER],
                });
                frames
            }
            Site::Json(call) => {
                let mut frames = vec![MODULE, MAIN_PUBLISH, PUBLISH_CREATED, CREATED_JSON];
                frames.extend_from_slice(&[JSON_LOADS, JSON_DECODE, JSON_RAW_DECODE]);
                if call == JsonCall::DecodeErrorInit {
                    frames.push(JSON_ERROR_INIT);
                }
                frames
            }
            Site::ViewType => vec![MODULE, MAIN_PUBLISH, PUBLISH_CREATED, CREATED_HEAD],
            Site::GhType => vec![
                MODULE,
                MAIN_PUBLISH,
                PUBLISH_CREATED,
                CREATED_CREATE,
                RUN_SUBPROCESS,
                SUBPROCESS_POPEN,
                POPEN_INIT,
                POPEN_EXECUTE,
                POSIXPATH_DIRNAME,
            ],
            Site::UrlPrint => vec![MODULE, MAIN_PUBLISH, PUBLISH_URL_PRINT],
        }
    }
}

/// 例外の行の種類と str。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Exception {
    pub type_name: &'static str,
    pub value: String,
}

impl Exception {
    /// OS エラー。種類はこの実行物の OS の番号で errno から選ぶ。
    pub fn os(errno: i32, strerror: &str, filename: Option<&[u8]>) -> Self {
        Self {
            type_name: super::oserror::exception_type(errno),
            value: super::oserror::os_error_text(errno, strerror, filename),
        }
    }

    /// SIGINT による中断。
    pub fn keyboard_interrupt() -> Self {
        Self {
            type_name: "KeyboardInterrupt",
            value: String::new(),
        }
    }
}

/// 1 段の呼出履歴。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Traceback {
    pub frames: Vec<Frame>,
    pub exception: Exception,
}

/// 捕まえない例外(前の例外から順に並べる。最後が投げた例外)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Raised(pub Vec<Traceback>);

impl Raised {
    pub fn single(site: Site, exception: Exception) -> Self {
        Self(vec![Traceback {
            frames: site.frames(),
            exception,
        }])
    }

    /// 前の例外(`During handling of the above exception` の上の段)を持つ例外。
    pub fn during(context: Traceback, site: Site, exception: Exception) -> Self {
        Self(vec![
            context,
            Traceback {
                frames: site.frames(),
                exception,
            },
        ])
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
