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

pub const MODULE: Frame = frame(LEGACY, 329, "<module>", "raise SystemExit(main())");
pub const MAIN_PARSE: Frame = frame(LEGACY, 315, "main", "args = parser.parse_args()");
pub const MAIN_ISDIR: Frame = frame(LEGACY, 318, "main", "if not os.path.isdir(args.dir):");
pub const MAIN_DIR_PRINT: Frame = frame(
    LEGACY,
    319,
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
];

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
