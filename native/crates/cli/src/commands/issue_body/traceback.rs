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
