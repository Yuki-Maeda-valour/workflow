//! 旧版の引数の解析(本家 CPython 3.10.11 の `argparse.py`)の写し。
//!
//! 旧版 `main`(:471-501)の parser だけを写す: 親は `-h` とサブコマンド `command`(`required=True`)、
//! 子は :474-500 の順の引数。汎用の argparse ではなく、この形で起きる分岐だけを写す(サブコマンドの段・
//! 前方一致・`--opt=値`・`--`・負の数に見える値・空白を含む値・1 字の `-` に続く字の連なり)。
//!
//! - 引数は surrogateescape で符号化したバイト列のまま扱う(区切りの `=`・`-`・空白は ASCII なので、
//!   バイトで比べても Python の文字列で比べても同じ)。字の数と先頭の字は符号位置で数える。
//! - 書込み(help・使い方・誤りの文)は、旧版と同じ所で 1 回ずつ `TextIOWrapper.write` に渡す。
//!   書けなければ、その時点の呼出履歴(argparse の段を含む)の `OSError` を、`except` の中なら前の例外に
//!   つないで投げる。
//! - 幅は `shutil.get_terminal_size()`(`COLUMNS` を `int(str)` で読み、0 以下か読めなければ標準出力の端末の幅、
//!   取れなければ 80)から 2 を引いた値。`HelpFormatter` の折り返しと `textwrap` の折り返しを写す。
use super::display::io_exception;
use super::pyio::{IoError, Py, Which};
use super::traceback::{Exception, Frame, Raised, Traceback, frames as f};

/// 親の `prog`(`os.path.basename(sys.argv[0])`)。
pub const PROG: &str = "issue-body.py";
/// サブコマンドの名前(旧版の :474 の順)。
pub const COMMANDS: [&str; 5] = [
    "preflight",
    "snapshot",
    "update",
    "check-checkboxes",
    "create",
];
const HELP_TEXT: &str = "show this help message and exit";
/// `positive` の `ArgumentTypeError` の文。
const POSITIVE_MESSAGE: &str = "Issue 番号は正の整数";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Kind {
    Help,
    Store,
    StoreTrue,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum ValueType {
    Text,
    Positive,
}

#[derive(Clone, Copy, Debug)]
struct Opt {
    flags: &'static [&'static str],
    dest: &'static str,
    kind: Kind,
    required: bool,
    value: ValueType,
}

const HELP: Opt = Opt {
    flags: &["-h", "--help"],
    dest: "help",
    kind: Kind::Help,
    required: false,
    value: ValueType::Text,
};

const fn store(flags: &'static [&'static str], dest: &'static str, required: bool) -> Opt {
    Opt {
        flags,
        dest,
        kind: Kind::Store,
        required,
        value: ValueType::Text,
    }
}

const fn flag(flags: &'static [&'static str], dest: &'static str) -> Opt {
    Opt {
        flags,
        dest,
        kind: Kind::StoreTrue,
        required: false,
        value: ValueType::Text,
    }
}

const fn positive(flags: &'static [&'static str], dest: &'static str) -> Opt {
    Opt {
        flags,
        dest,
        kind: Kind::Store,
        required: true,
        value: ValueType::Positive,
    }
}

/// 旧版の :474-500 の順に、子の引数を並べる。
fn sub_options(name: &str) -> Vec<Opt> {
    let mut options = vec![HELP];
    if name != "check-checkboxes" {
        options.push(store(&["--dir"], "dir", true));
    }
    if matches!(name, "snapshot" | "create") {
        options.push(store(&["--out"], "out", true));
    }
    if name == "snapshot" {
        options.push(positive(&["--issue"], "issue"));
        options.push(store(&["--body-out"], "body_out", true));
        options.push(flag(&["--for-execution"], "for_execution"));
        options.push(store(
            &["--approve-body-sha256"],
            "approve_body_sha256",
            false,
        ));
        options.push(store(&["--edits-since"], "edits_since", false));
    }
    if matches!(name, "update" | "check-checkboxes" | "create") {
        options.push(store(&["--body-file"], "body_file", true));
    }
    if matches!(name, "update" | "check-checkboxes") {
        options.push(store(&["--snapshot"], "snapshot", true));
        options.push(store(&["--expect-body-sha256"], "expect_body_sha256", true));
    }
    if matches!(name, "update" | "create") {
        options.push(flag(&["--security-task"], "security_task"));
        options.push(flag(
            &["--approve-public-security"],
            "approve_public_security",
        ));
    }
    if name == "update" {
        options.push(positive(&["--issue"], "issue"));
        options.push(flag(&["--checkbox-only"], "checkbox_only"));
        options.push(store(
            &["--expect-task-digest"],
            "expect_task_digest",
            false,
        ));
    }
    if name == "create" {
        options.push(store(&["--title"], "title", true));
        options.push(flag(&["--approve-public"], "approve_public"));
    }
    options
}

/// 親か子の parser。
struct Parser {
    prog: String,
    options: Vec<Opt>,
    /// 親だけが持つサブコマンドの位置引数(`dest="command"`)。
    subcommands: bool,
}

impl Parser {
    fn parent() -> Self {
        Self {
            prog: PROG.to_owned(),
            options: vec![HELP],
            subcommands: true,
        }
    }

    fn sub(name: &str) -> Self {
        Self {
            prog: format!("{PROG} {name}"),
            options: sub_options(name),
            subcommands: false,
        }
    }

    /// `_option_string_actions` の並び(登録した順)。
    fn option_strings(&self) -> Vec<(&'static str, usize)> {
        self.options
            .iter()
            .enumerate()
            .flat_map(|(index, opt)| opt.flags.iter().map(move |flag| (*flag, index)))
            .collect()
    }

    fn exact(&self, arg: &[u8]) -> Option<usize> {
        self.option_strings()
            .into_iter()
            .find(|(flag, _)| flag.as_bytes() == arg)
            .map(|(_, index)| index)
    }
}

/// 解析した値。文字列は surrogateescape で符号化したバイト列、整数は ASCII の 10 進。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Text(Vec<u8>),
    Int(Vec<u8>),
    Flag(bool),
    /// 既定の `None`。
    Absent,
    /// `[]`。`--選択肢=--` の値(`_get_values` が値の列から最初の `--` を除き、空の列の型の変換をしない)。
    /// 後の単位は、旧版がこの値を受けたときの動き(`Path([])` の `TypeError` など)を、この値から作る。
    EmptyList,
}

/// 解析の結果(`argparse.Namespace`)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Namespace {
    pub command: String,
    values: Vec<(&'static str, Value)>,
}

impl Namespace {
    pub fn get(&self, dest: &str) -> &Value {
        self.values
            .iter()
            .find(|(name, _)| *name == dest)
            .map_or(&Value::Absent, |(_, value)| value)
    }

    fn set(&mut self, dest: &'static str, value: Value) {
        match self.values.iter_mut().find(|(name, _)| *name == dest) {
            Some(slot) => slot.1 = value,
            None => self.values.push((dest, value)),
        }
    }
}

/// 解析が本処理へ進まずに終わる場合。
#[derive(Debug)]
pub enum Abort {
    /// `sys.exit(<値>)`(help は 0、誤りは 2)。
    Exit(u8),
    /// 捕まえない例外(書込みの失敗・中断)。
    Raised(Raised),
}

/// `ArgumentError`(捕まえる `parse_known_args` の段から投げた所までの呼出履歴と、前の例外)。
struct ArgumentError {
    /// `str(err)`(`argument <名前>: <文>`)。surrogateescape のバイト列。
    message: Vec<u8>,
    /// 前の例外(`ArgumentTypeError`・`ValueError`)と、この例外の段。
    chain: Raised,
}

enum Inner {
    Argument(ArgumentError),
    Abort(Abort),
}

impl From<Abort> for Inner {
    fn from(abort: Abort) -> Self {
        Inner::Abort(abort)
    }
}

/// 呼出履歴の段の列に、段を足した列。
fn with(stack: &[Frame], more: &[Frame]) -> Vec<Frame> {
    let mut frames = stack.to_vec();
    frames.extend_from_slice(more);
    frames
}

/// 書込みの例外の段(`except` の中なら前の例外につなぐ)。
fn raised(error: IoError, frames: Vec<Frame>, context: Option<Raised>) -> Raised {
    let exception = io_exception(error);
    match context {
        Some(chain) => chain.during(frames, exception),
        None => Raised::single(frames, exception),
    }
}

/// 解析の実行の状態。
struct Run<'a> {
    py: &'a mut Py,
    width: i64,
    doc: Option<&'static str>,
    /// `int()` の桁数の上限(0 は上限なし)。
    int_max_digits: u64,
}

impl Run<'_> {
    /// `file.write(message)`(`_print_message` の 2573 行)。標準エラーは backslashreplace で符号化する。
    fn write(&mut self, which: Which, message: &[u8]) -> Result<(), IoError> {
        let encoded = match which {
            Which::Stdout => message.to_vec(),
            Which::Stderr => super::bytes::stderr(message),
        };
        match self.py.stream(which) {
            Some(stream) => stream.write(&encoded),
            None => Ok(()),
        }
    }

    /// `parser.error(message)`。`stack` は `error` を呼んだ段まで、`context` は `except` の中の前の例外。
    fn error(
        &mut self,
        parser: &Parser,
        message: &[u8],
        stack: &[Frame],
        context: Option<Raised>,
    ) -> Abort {
        let usage = format_usage(parser, self.width);
        if let Err(error) = self.write(Which::Stderr, usage.as_bytes()) {
            let frames = with(stack, &[f::ERROR_USAGE, f::PRINT_USAGE, f::PRINT_MESSAGE]);
            return Abort::Raised(raised(error, frames, context));
        }
        let mut text = format!("{}: error: ", parser.prog).into_bytes();
        text.extend_from_slice(message);
        text.push(b'\n');
        if let Err(error) = self.write(Which::Stderr, &text) {
            let frames = with(stack, &[f::ERROR_EXIT, f::EXIT_PRINTS, f::PRINT_MESSAGE]);
            return Abort::Raised(raised(error, frames, context));
        }
        Abort::Exit(2)
    }

    /// `parse_args`(1833 行)。
    fn parse_args(&mut self, argv: &[Vec<u8>]) -> Result<Namespace, Abort> {
        let stack = [f::MODULE, f::MAIN_PARSE];
        let parent = Parser::parent();
        let (namespace, extras) =
            self.parse_known_args(&parent, argv, &with(&stack, &[f::PARSE_ARGS]))?;
        if !extras.is_empty() {
            let mut message = b"unrecognized arguments: ".to_vec();
            message.extend_from_slice(&extras.join(&b' '));
            return Err(self.error(
                &parent,
                &message,
                &with(&stack, &[f::PARSE_ARGS_ERROR]),
                None,
            ));
        }
        Ok(namespace)
    }

    /// `parse_known_args`(1866 行で `_parse_known_args` を呼び、`ArgumentError` を 1869 行の `error` にする)。
    /// `stack` は呼出元の段まで(この段を含まない)。
    fn parse_known_args(
        &mut self,
        parser: &Parser,
        args: &[Vec<u8>],
        stack: &[Frame],
    ) -> Result<(Namespace, Vec<Vec<u8>>), Abort> {
        let inner = with(stack, &[f::PARSE_KNOWN_ARGS]);
        let mut namespace = Namespace::default();
        for opt in &parser.options {
            match opt.kind {
                Kind::Help => {}
                Kind::Store => namespace.set(opt.dest, Value::Absent),
                Kind::StoreTrue => namespace.set(opt.dest, Value::Flag(false)),
            }
        }
        let mut unrecognized = Vec::new();
        match self.parse_inner(parser, args, &inner, &mut namespace, &mut unrecognized) {
            Ok(mut extras) => {
                extras.extend(unrecognized);
                Ok((namespace, extras))
            }
            Err(Inner::Abort(abort)) => Err(abort),
            Err(Inner::Argument(error)) => Err(self.error(
                parser,
                &error.message,
                &with(stack, &[f::PARSE_KNOWN_ARGS_ERROR]),
                Some(error.chain),
            )),
        }
    }

    /// `_parse_known_args`。`stack` は `parse_known_args` の段(1866 行)まで。
    /// `ArgumentError` の呼出履歴は、`stack` の最後の段(捕まえる段)から始める。
    fn parse_inner(
        &mut self,
        parser: &Parser,
        args: &[Vec<u8>],
        stack: &[Frame],
        namespace: &mut Namespace,
        unrecognized: &mut Vec<Vec<u8>>,
    ) -> Result<Vec<Vec<u8>>, Inner> {
        let catch = stack.len() - 1;
        // 各引数を、選択肢(O)・値(A)・`--`(-)に分ける。
        let mut pattern = Vec::with_capacity(args.len());
        let mut options: Vec<Option<OptionTuple>> = vec![None; args.len()];
        let mut rest = false;
        for (index, arg) in args.iter().enumerate() {
            if rest {
                pattern.push(b'A');
            } else if arg == b"--" {
                pattern.push(b'-');
                rest = true;
            } else {
                match self.parse_optional(parser, arg, &with(stack, &[f::CLASSIFY]))? {
                    None => pattern.push(b'A'),
                    Some(tuple) => {
                        options[index] = Some(tuple);
                        pattern.push(b'O');
                    }
                }
            }
        }
        let mut state = Consume {
            parser,
            args,
            pattern: &pattern,
            options: &options,
            stack,
            catch,
            seen: vec![false; parser.options.len()],
            seen_command: false,
            positional_left: parser.subcommands,
            extras: Vec::new(),
        };
        let indices: Vec<usize> = (0..args.len()).filter(|&i| options[i].is_some()).collect();
        let mut start = 0;
        if let Some(&max) = indices.last() {
            while start <= max {
                let next = *indices
                    .iter()
                    .find(|&&i| i >= start)
                    .expect("start は max 以下");
                if start != next {
                    let end = self.consume_positionals(
                        &mut state,
                        start,
                        f::LOOP_POSITIONALS,
                        namespace,
                        unrecognized,
                    )?;
                    if end > start {
                        start = end;
                        continue;
                    }
                    start = end;
                }
                if options[start].is_none() {
                    state.extras.extend_from_slice(&args[start..next]);
                    start = next;
                }
                start = self.consume_optional(&mut state, start, namespace)?;
            }
        }
        let stop = self.consume_positionals(
            &mut state,
            start,
            f::LAST_POSITIONALS,
            namespace,
            unrecognized,
        )?;
        state.extras.extend_from_slice(&args[stop..]);
        let mut required: Vec<&str> = Vec::new();
        for (index, opt) in parser.options.iter().enumerate() {
            if !state.seen[index] && opt.required {
                required.push(action_name(opt));
            }
        }
        if parser.subcommands && !state.seen_command {
            required.push("command");
        }
        if !required.is_empty() {
            let message = format!(
                "the following arguments are required: {}",
                required.join(", ")
            );
            return Err(Inner::Abort(self.error(
                parser,
                message.as_bytes(),
                &with(stack, &[f::REQUIRED_ERROR]),
                None,
            )));
        }
        Ok(state.extras)
    }

    /// `_parse_optional`。前方一致が複数なら `error`(2230 行)。`stack` は 1910 行の段まで。
    fn parse_optional(
        &mut self,
        parser: &Parser,
        arg: &[u8],
        stack: &[Frame],
    ) -> Result<Option<OptionTuple>, Abort> {
        if arg.first() != Some(&b'-') {
            return Ok(None);
        }
        if let Some(index) = parser.exact(arg) {
            return Ok(Some(OptionTuple {
                action: Some(index),
                option_string: arg.to_vec(),
                explicit: None,
            }));
        }
        if arg.len() == 1 {
            return Ok(None);
        }
        if let Some(at) = arg.iter().position(|&byte| byte == b'=') {
            let (option, explicit) = (&arg[..at], &arg[at + 1..]);
            if let Some(index) = parser.exact(option) {
                return Ok(Some(OptionTuple {
                    action: Some(index),
                    option_string: option.to_vec(),
                    explicit: Some(explicit.to_vec()),
                }));
            }
        }
        let tuples = option_tuples(parser, arg);
        if tuples.len() > 1 {
            let matches: Vec<&[u8]> = tuples.iter().map(|t| t.option_string.as_slice()).collect();
            let mut message = b"ambiguous option: ".to_vec();
            message.extend_from_slice(arg);
            message.extend_from_slice(b" could match ");
            message.extend_from_slice(&matches.join(b", ".as_slice()));
            return Err(self.error(
                parser,
                &message,
                &with(stack, &[f::PARSE_OPTIONAL_ERROR]),
                None,
            ));
        }
        if let Some(tuple) = tuples.into_iter().next() {
            return Ok(Some(tuple));
        }
        if negative_number(arg) {
            return Ok(None);
        }
        if arg.contains(&b' ') {
            return Ok(None);
        }
        Ok(Some(OptionTuple {
            action: None,
            option_string: arg.to_vec(),
            explicit: None,
        }))
    }

    /// `consume_optional`(2079 行から呼ぶ)。
    fn consume_optional(
        &mut self,
        state: &mut Consume<'_>,
        start: usize,
        namespace: &mut Namespace,
    ) -> Result<usize, Inner> {
        let tuple = state.options[start].clone().expect("選択肢の位置");
        let base = with(state.stack, &[f::LOOP_OPTIONAL]);
        let mut action = tuple.action;
        let mut option_string = tuple.option_string;
        let mut explicit = tuple.explicit;
        let mut tuples: Vec<(usize, Vec<Vec<u8>>)> = Vec::new();
        let stop;
        loop {
            let Some(index) = action else {
                state.extras.push(state.args[start].clone());
                return Ok(start + 1);
            };
            let opt = state.parser.options[index];
            if let Some(value) = explicit.clone() {
                let count = usize::from(opt.kind == Kind::Store);
                if count == 0 && option_string.get(1) != Some(&b'-') && !value.is_empty() {
                    tuples.push((index, Vec::new()));
                    let (first, tail) = split_first_char(&value);
                    let mut next = b"-".to_vec();
                    next.extend_from_slice(first);
                    option_string = next;
                    match state.parser.exact(&option_string) {
                        Some(found) => {
                            action = Some(found);
                            explicit = (!tail.is_empty()).then(|| tail.to_vec());
                        }
                        None => {
                            return Err(Inner::Argument(argument_error(
                                state.catch,
                                action_name(&opt).as_bytes(),
                                &ignored(&value),
                                &with(&base, &[f::CONSUME_OPTIONAL_SINGLE_DASH]),
                                None,
                            )));
                        }
                    }
                } else if count == 1 {
                    stop = start + 1;
                    tuples.push((index, vec![value]));
                    break;
                } else {
                    return Err(Inner::Argument(argument_error(
                        state.catch,
                        action_name(&opt).as_bytes(),
                        &ignored(&value),
                        &with(&base, &[f::CONSUME_OPTIONAL_IGNORED]),
                        None,
                    )));
                }
            } else {
                let first = start + 1;
                let count = if opt.kind == Kind::Store {
                    if state.pattern.get(first) != Some(&b'A') {
                        return Err(Inner::Argument(argument_error(
                            state.catch,
                            action_name(&opt).as_bytes(),
                            b"expected one argument",
                            &with(
                                &base,
                                &[f::CONSUME_OPTIONAL_MATCH, f::MATCH_ARGUMENT_RAISES],
                            ),
                            None,
                        )));
                    }
                    1
                } else {
                    0
                };
                stop = first + count;
                tuples.push((index, state.args[first..stop].to_vec()));
                break;
            }
        }
        let call = with(&base, &[f::CONSUME_OPTIONAL_TAKE]);
        for (index, values) in tuples {
            self.take_option(state, index, &values, &call, namespace)?;
        }
        Ok(stop)
    }

    /// 選択肢の `take_action`。`stack` は `take_action` を呼んだ段まで。
    fn take_option(
        &mut self,
        state: &mut Consume<'_>,
        index: usize,
        values: &[Vec<u8>],
        stack: &[Frame],
        namespace: &mut Namespace,
    ) -> Result<(), Inner> {
        state.seen[index] = true;
        let opt = state.parser.options[index];
        match opt.kind {
            Kind::Help => {
                let help = format_help(state.parser, self.width, self.doc);
                if let Err(error) = self.write(Which::Stdout, help.as_bytes()) {
                    let frames = with(
                        stack,
                        &[
                            f::TAKE_ACTION_CALL,
                            f::HELP_CALL,
                            f::PRINT_HELP,
                            f::PRINT_MESSAGE,
                        ],
                    );
                    return Err(Inner::Abort(Abort::Raised(raised(error, frames, None))));
                }
                Err(Inner::Abort(Abort::Exit(0)))
            }
            Kind::StoreTrue => {
                namespace.set(opt.dest, Value::Flag(true));
                Ok(())
            }
            Kind::Store => {
                // _get_values(nargs=None): 値の列から最初の `--` を除く(本家 3.10.11 の argparse.py:2432-2437)。
                // 選択肢の値の列に `--` が入るのは `--選択肢=--` だけ(続く引数の `--` は値にならない)。除いた後の
                // 列は空なので、型の変換も選択肢の確かめもせずに `[]` になる。
                if values[0] == b"--" {
                    namespace.set(opt.dest, Value::EmptyList);
                    return Ok(());
                }
                let value = values[0].clone();
                let values_stack = with(stack, &[f::TAKE_ACTION_VALUES, f::GET_VALUES_VALUE]);
                let converted = match opt.value {
                    ValueType::Text => Value::Text(value),
                    ValueType::Positive => self.positive(state, &opt, value, &values_stack)?,
                };
                namespace.set(opt.dest, converted);
                Ok(())
            }
        }
    }

    /// `_get_value(action, arg_string)` の型 `positive`(旧版 :465-468)。`stack` は 2462 行の段まで。
    fn positive(
        &mut self,
        state: &Consume<'_>,
        opt: &Opt,
        value: Vec<u8>,
        stack: &[Frame],
    ) -> Result<Value, Inner> {
        let ascii_digits = value.first().is_some_and(|b| (b'1'..=b'9').contains(b))
            && value.iter().all(u8::is_ascii_digit);
        if !ascii_digits {
            let first = Raised::single(
                vec![f::GET_VALUE_CALL, f::POSITIVE_RAISES],
                Exception::new("argparse.ArgumentTypeError", POSITIVE_MESSAGE),
            );
            return Err(Inner::Argument(argument_error(
                state.catch,
                action_name(opt).as_bytes(),
                POSITIVE_MESSAGE.as_bytes(),
                &with(stack, &[f::GET_VALUE_TYPE_ERROR]),
                Some(first),
            )));
        }
        let digits = value.len() as u64;
        if digits > 640 && self.int_max_digits > 0 && digits > self.int_max_digits {
            let first = Raised::single(
                vec![f::GET_VALUE_CALL, f::POSITIVE_INT],
                Exception::new("ValueError", int_limit_message(self.int_max_digits, digits)),
            );
            let mut message = b"invalid positive value: ".to_vec();
            message.extend_from_slice(super::repr(&value).as_bytes());
            return Err(Inner::Argument(argument_error(
                state.catch,
                action_name(opt).as_bytes(),
                &message,
                &with(stack, &[f::GET_VALUE_VALUE_ERROR]),
                Some(first),
            )));
        }
        Ok(Value::Int(value))
    }

    /// `consume_positionals`(`call` は 2061 行か 2082 行)。サブコマンドの位置引数だけを持つ。
    fn consume_positionals(
        &mut self,
        state: &mut Consume<'_>,
        start: usize,
        call: Frame,
        namespace: &mut Namespace,
        unrecognized: &mut Vec<Vec<u8>>,
    ) -> Result<usize, Inner> {
        if !state.positional_left {
            return Ok(start);
        }
        // nargs=PARSER の `(-*A[-AO]*)`: 先頭の `-` の後に A があれば、残りを全部取る。
        let selected = &state.pattern[start..];
        let leading = selected.iter().take_while(|&&c| c == b'-').count();
        if selected.get(leading) != Some(&b'A') {
            return Ok(start);
        }
        let stop = state.args.len();
        state.positional_left = false;
        state.seen_command = true;
        let base = with(state.stack, &[call, f::CONSUME_POSITIONALS_TAKE]);
        let values = &state.args[start..stop];
        // _get_values(PARSER): 先頭の値を選択肢と照らす(2472 行の _check_value)。
        let name = &values[0];
        let Some(command) = COMMANDS.iter().find(|c| c.as_bytes() == name.as_slice()) else {
            let choices: Vec<String> = COMMANDS.iter().map(|c| format!("'{c}'")).collect();
            let mut message = b"invalid choice: ".to_vec();
            message.extend_from_slice(super::repr(name).as_bytes());
            message.extend_from_slice(format!(" (choose from {})", choices.join(", ")).as_bytes());
            let frames = with(
                &base,
                &[
                    f::TAKE_ACTION_VALUES,
                    f::GET_VALUES_CHECK,
                    f::CHECK_VALUE_RAISES,
                ],
            );
            return Err(Inner::Argument(argument_error(
                state.catch,
                b"command",
                &message,
                &frames,
                None,
            )));
        };
        namespace.command = (*command).to_owned();
        let sub = Parser::sub(command);
        let sub_stack = with(&base, &[f::TAKE_ACTION_CALL, f::SUBPARSERS_CALL]);
        let (values_ns, extras) = self
            .parse_known_args(&sub, &values[1..], &sub_stack)
            .map_err(Inner::Abort)?;
        for (dest, value) in values_ns.values {
            namespace.set(dest, value);
        }
        unrecognized.extend(extras);
        Ok(stop)
    }
}

/// `ArgumentError(action, message)` を、捕まえる段(`catch`)からの呼出履歴で作る。`context` は前の例外。
fn argument_error(
    catch: usize,
    name: &[u8],
    message: &[u8],
    frames: &[Frame],
    context: Option<Raised>,
) -> ArgumentError {
    let text = argument_message(name, message);
    let exception = Exception::new(
        "argparse.ArgumentError",
        String::from_utf8(super::bytes::stderr(&text)).expect("backslashreplace は UTF-8"),
    );
    let frames = frames[catch..].to_vec();
    let chain = match context {
        Some(chain) => chain.during(frames, exception),
        None => Raised(vec![Traceback::new(frames, exception)]),
    };
    ArgumentError {
        message: text,
        chain,
    }
}

/// `_parse_optional` の結果(`action` が None なら、この parser に無い選択肢)。
#[derive(Clone, Debug, PartialEq, Eq)]
struct OptionTuple {
    action: Option<usize>,
    option_string: Vec<u8>,
    explicit: Option<Vec<u8>>,
}

/// `_parse_known_args` の中の局所の状態。
struct Consume<'a> {
    parser: &'a Parser,
    args: &'a [Vec<u8>],
    pattern: &'a [u8],
    options: &'a [Option<OptionTuple>],
    stack: &'a [Frame],
    /// `ArgumentError` を捕まえる段(`parse_known_args` の 1866 行)の位置。
    catch: usize,
    seen: Vec<bool>,
    seen_command: bool,
    positional_left: bool,
    extras: Vec<Vec<u8>>,
}

/// `_get_action_name`(選択肢は `/` でつなぐ)。
fn action_name(opt: &Opt) -> &'static str {
    match opt.flags {
        ["-h", "--help"] => "-h/--help",
        [single] => single,
        _ => unreachable!("旧版の選択肢は 1 つか -h/--help"),
    }
}

/// `str(ArgumentError)`。
fn argument_message(name: &[u8], message: &[u8]) -> Vec<u8> {
    let mut text = b"argument ".to_vec();
    text.extend_from_slice(name);
    text.extend_from_slice(b": ");
    text.extend_from_slice(message);
    text
}

fn ignored(value: &[u8]) -> Vec<u8> {
    let mut text = b"ignored explicit argument ".to_vec();
    text.extend_from_slice(super::repr(value).as_bytes());
    text
}

/// `int()` の桁数の上限の `ValueError` の文。
pub fn int_limit_message(limit: u64, digits: u64) -> String {
    format!(
        "Exceeds the limit ({limit}) for integer string conversion: value has {digits} digits; \
use sys.set_int_max_str_digits() to increase the limit"
    )
}

/// surrogateescape のバイト列の先頭の 1 字と残り。
fn split_first_char(value: &[u8]) -> (&[u8], &[u8]) {
    let length = match value.first() {
        None => 0,
        Some(&byte) if byte < 0x80 => 1,
        Some(_) => {
            let take = value.len().min(4);
            (2..=take)
                .find(|&n| {
                    std::str::from_utf8(&value[..n]).is_ok_and(|text| text.chars().count() == 1)
                })
                .unwrap_or(1)
        }
    };
    value.split_at(length)
}

/// `_get_option_tuples`(前方一致。`allow_abbrev=True`)。
fn option_tuples(parser: &Parser, arg: &[u8]) -> Vec<OptionTuple> {
    let mut result = Vec::new();
    if arg.get(1) == Some(&b'-') {
        let (prefix, explicit) = match arg.iter().position(|&byte| byte == b'=') {
            Some(at) => (&arg[..at], Some(arg[at + 1..].to_vec())),
            None => (arg, None),
        };
        for (flag, index) in parser.option_strings() {
            if flag.as_bytes().starts_with(prefix) {
                result.push(OptionTuple {
                    action: Some(index),
                    option_string: flag.as_bytes().to_vec(),
                    explicit: explicit.clone(),
                });
            }
        }
    } else {
        let (first, _) = split_first_char(&arg[1..]);
        let short_length = 1 + first.len();
        let (short, short_explicit) = arg.split_at(short_length);
        for (flag, index) in parser.option_strings() {
            if flag.as_bytes() == short {
                result.push(OptionTuple {
                    action: Some(index),
                    option_string: flag.as_bytes().to_vec(),
                    explicit: Some(short_explicit.to_vec()),
                });
            } else if flag.as_bytes().starts_with(arg) {
                result.push(OptionTuple {
                    action: Some(index),
                    option_string: flag.as_bytes().to_vec(),
                    explicit: None,
                });
            }
        }
    }
    result
}

/// `_negative_number_matcher`(`^-\d+$|^-\d*\.\d+$`。`\d` は Unicode の 10 進の数字。`$` は最後の改行の前でも当たる)。
pub fn negative_number(arg: &[u8]) -> bool {
    let codes = super::code_points(arg);
    let digit = |code: &u32| super::decimal(*code).is_some();
    let whole = |codes: &[u32]| -> bool {
        let Some((&first, rest)) = codes.split_first() else {
            return false;
        };
        if first != u32::from(b'-') {
            return false;
        }
        if !rest.is_empty() && rest.iter().all(digit) {
            return true;
        }
        match rest.iter().position(|&code| code == u32::from(b'.')) {
            Some(dot) => {
                rest[..dot].iter().all(digit)
                    && dot + 1 < rest.len()
                    && rest[dot + 1..].iter().all(digit)
            }
            None => false,
        }
    };
    whole(&codes) || (codes.last() == Some(&u32::from(b'\n')) && whole(&codes[..codes.len() - 1]))
}

// ---------------------------------------------------------------- 幅

/// `int(str)` の 10 進(本家 3.10.11 の `_PyUnicode_TransformDecimalAndSpaceToASCII` と `PyLong_FromString`)。
/// 読めなければ None。値は 2^40 で頭打ちにする(幅の比べ方は、それより長い文が無いので変わらない)。
pub fn python_int(text: &[u32], max_digits: u64) -> Option<i64> {
    const CAP: i64 = 1 << 40;
    // ASCII に変える(127 未満はそのまま、空白は ' '、10 進の数字は '0'〜'9'、ほかは '?' で打ち切る)。
    let mut ascii = Vec::with_capacity(text.len());
    for &code in text {
        if code < 127 {
            ascii.push(code as u8);
        } else if super::unicode_space(code) {
            ascii.push(b' ');
        } else if let Some(digit) = super::decimal(code) {
            ascii.push(b'0' + digit);
        } else {
            ascii.push(b'?');
            break;
        }
    }
    let space = |b: &u8| matches!(b, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r');
    let mut at = 0;
    while ascii.get(at).is_some_and(space) {
        at += 1;
    }
    let mut negative = false;
    if let Some(&sign) = ascii.get(at)
        && (sign == b'+' || sign == b'-')
    {
        negative = sign == b'-';
        at += 1;
    }
    if !ascii.get(at).is_some_and(u8::is_ascii_digit) {
        return None;
    }
    let mut digits: u64 = 0;
    let mut value: i64 = 0;
    let mut previous = b'_';
    while let Some(&byte) = ascii.get(at) {
        if byte == b'_' {
            if previous == b'_' {
                return None;
            }
        } else if byte.is_ascii_digit() {
            digits += 1;
            value = (value * 10 + i64::from(byte - b'0')).min(CAP);
        } else {
            break;
        }
        previous = byte;
        at += 1;
    }
    if previous == b'_' {
        return None;
    }
    if digits > 640 && max_digits > 0 && digits > max_digits {
        return None;
    }
    while ascii.get(at).is_some_and(space) {
        at += 1;
    }
    if at != ascii.len() {
        return None;
    }
    Some(if negative { -value } else { value })
}

/// `shutil.get_terminal_size().columns`(本家 3.10.11)。`COLUMNS` が正の整数ならそれ、無ければ標準出力の端末の幅
/// (端末が 0 列と答えれば 0)、端末の幅を取れなければ 80。
pub fn terminal_columns(columns: Option<&[u8]>, max_digits: u64, tty: Option<u16>) -> i64 {
    let from_env = columns
        .and_then(|value| python_int(&super::code_points(value), max_digits))
        .unwrap_or(0);
    if from_env > 0 {
        return from_env;
    }
    tty.map_or(80, i64::from)
}

// ---------------------------------------------------------------- help と使い方

fn len(text: &str) -> i64 {
    text.chars().count() as i64
}

/// 使い方の部品(`_format_actions_usage` を部品の正規表現で分けた列)。
fn usage_parts(parser: &Parser) -> (Vec<String>, Vec<String>) {
    let mut optionals = Vec::new();
    for opt in &parser.options {
        let flag = opt.flags[0];
        match (opt.kind, opt.required) {
            (Kind::Store, true) => {
                optionals.push(flag.to_owned());
                optionals.push(opt.dest.to_uppercase());
            }
            (Kind::Store, false) => {
                optionals.push(format!("[{flag} {}]", opt.dest.to_uppercase()));
            }
            _ => optionals.push(format!("[{flag}]")),
        }
    }
    let positionals = if parser.subcommands {
        vec![format!("{{{}}}", COMMANDS.join(",")), "...".to_owned()]
    } else {
        Vec::new()
    };
    (optionals, positionals)
}

/// `_format_usage`(接頭は `usage: `)の結果(最後の `\n\n` を含む)。
fn usage_text(parser: &Parser, width: i64) -> String {
    let prefix = "usage: ";
    let prog = parser.prog.as_str();
    let (optionals, positionals) = usage_parts(parser);
    let mut all = optionals.clone();
    all.extend(positionals.iter().cloned());
    let action_usage = all.join(" ");
    let usage = [prog, action_usage.as_str()]
        .iter()
        .filter(|part| !part.is_empty())
        .copied()
        .collect::<Vec<_>>()
        .join(" ");
    let text_width = width;
    if len(prefix) + len(&usage) <= text_width {
        return format!("{prefix}{usage}\n\n");
    }
    let get_lines = |parts: &[String], indent: &str, prefix: Option<&str>| -> Vec<String> {
        let mut lines = Vec::new();
        let mut line: Vec<&str> = Vec::new();
        let mut line_len = match prefix {
            Some(prefix) => len(prefix) - 1,
            None => len(indent) - 1,
        };
        for part in parts {
            if line_len + 1 + len(part) > text_width && !line.is_empty() {
                lines.push(format!("{indent}{}", line.join(" ")));
                line.clear();
                line_len = len(indent) - 1;
            }
            line.push(part);
            line_len += len(part) + 1;
        }
        if !line.is_empty() {
            lines.push(format!("{indent}{}", line.join(" ")));
        }
        if prefix.is_some() {
            let first: String = lines[0].chars().skip(indent.chars().count()).collect();
            lines[0] = first;
        }
        lines
    };
    let lines: Vec<String> = if (len(prefix) + len(prog)) as f64 <= 0.75 * text_width as f64 {
        let indent = " ".repeat((len(prefix) + len(prog) + 1) as usize);
        if !optionals.is_empty() {
            let mut parts = vec![prog.to_owned()];
            parts.extend(optionals.iter().cloned());
            let mut lines = get_lines(&parts, &indent, Some(prefix));
            lines.extend(get_lines(&positionals, &indent, None));
            lines
        } else if !positionals.is_empty() {
            let mut parts = vec![prog.to_owned()];
            parts.extend(positionals.iter().cloned());
            get_lines(&parts, &indent, Some(prefix))
        } else {
            vec![prog.to_owned()]
        }
    } else {
        let indent = " ".repeat(len(prefix) as usize);
        let mut parts = optionals.clone();
        parts.extend(positionals.iter().cloned());
        let mut lines = get_lines(&parts, &indent, None);
        if lines.len() > 1 {
            lines = get_lines(&optionals, &indent, None);
            lines.extend(get_lines(&positionals, &indent, None));
        }
        let mut all = vec![prog.to_owned()];
        all.extend(lines);
        all
    };
    format!("{prefix}{}\n\n", lines.join("\n"))
}

/// `HelpFormatter.format_help` の最後(3 つ以上の改行を 2 つに・前後の改行を除いて 1 つ足す)。
fn finish_help(text: &str) -> String {
    let mut collapsed = String::with_capacity(text.len());
    let mut newlines = 0;
    for c in text.chars() {
        if c == '\n' {
            newlines += 1;
        } else {
            let keep = if newlines >= 3 { 2 } else { newlines };
            collapsed.extend(std::iter::repeat_n('\n', keep));
            newlines = 0;
            collapsed.push(c);
        }
    }
    collapsed.extend(std::iter::repeat_n(
        '\n',
        if newlines >= 3 { 2 } else { newlines },
    ));
    if collapsed.is_empty() {
        return collapsed;
    }
    format!("{}\n", collapsed.trim_matches('\n'))
}

/// `format_usage()`(`usage: …\n`)。
pub fn format_usage_for(command: Option<&str>, width: i64) -> String {
    let parser = command.map_or_else(Parser::parent, Parser::sub);
    format_usage(&parser, width)
}

fn format_usage(parser: &Parser, width: i64) -> String {
    finish_help(&usage_text(parser, width))
}

/// `format_help()`。`doc` は親の説明文(`PYTHONOPTIMIZE` が 2 以上なら None)。
pub fn format_help_for(command: Option<&str>, width: i64, doc: Option<&str>) -> String {
    let parser = command.map_or_else(Parser::parent, Parser::sub);
    format_help(&parser, width, doc)
}

fn format_help(parser: &Parser, width: i64, doc: Option<&str>) -> String {
    let max_help_position = 24.min((width - 20).max(4));
    let mut text = usage_text(parser, width);
    if parser.subcommands
        && let Some(doc) = doc
    {
        let collapsed = collapse_ascii_whitespace(doc);
        let lines = wrap(&collapsed, width.max(11));
        text.push_str(&lines.join("\n"));
        text.push_str("\n\n");
    }
    // 位置引数と選択肢の節。add_argument の段で、両方の節の最大の長さを数える(字下げ 2 を足す)。
    let positional_header = format!("{{{}}}", COMMANDS.join(","));
    let headers: Vec<String> = parser.options.iter().map(invocation).collect();
    let mut action_max_length = 0;
    if parser.subcommands {
        action_max_length = action_max_length.max(len(&positional_header) + 2);
    }
    for header in &headers {
        action_max_length = action_max_length.max(len(header) + 2);
    }
    let help_position = (action_max_length + 2).min(max_help_position);
    let help_width = (width - help_position).max(11);
    let action_width = help_position - 2 - 2;
    let format_action = |header: &str, help: Option<&str>| -> String {
        let Some(help) = help else {
            return format!("  {header}\n");
        };
        let (mut out, indent_first) = if len(header) <= action_width {
            (
                format!(
                    "  {header}{}  ",
                    " ".repeat((action_width - len(header)) as usize)
                ),
                0,
            )
        } else {
            (format!("  {header}\n"), help_position)
        };
        let lines = wrap(&collapse_ascii_whitespace(help), help_width);
        out.push_str(&format!(
            "{}{}\n",
            " ".repeat(indent_first as usize),
            lines[0]
        ));
        for line in &lines[1..] {
            out.push_str(&format!("{}{line}\n", " ".repeat(help_position as usize)));
        }
        out
    };
    let section = |heading: &str, items: Vec<String>| -> String {
        let body: String = items.concat();
        if body.is_empty() {
            String::new()
        } else {
            format!("\n{heading}:\n{body}\n")
        }
    };
    let positionals = if parser.subcommands {
        vec![format_action(&positional_header, None)]
    } else {
        Vec::new()
    };
    text.push_str(&section("positional arguments", positionals));
    let optionals = parser
        .options
        .iter()
        .zip(&headers)
        .map(|(opt, header)| format_action(header, (opt.kind == Kind::Help).then_some(HELP_TEXT)))
        .collect();
    text.push_str(&section("options", optionals));
    finish_help(&text)
}

/// `_format_action_invocation`。
fn invocation(opt: &Opt) -> String {
    match opt.kind {
        Kind::Store => format!("{} {}", opt.flags[0], opt.dest.to_uppercase()),
        _ => opt.flags.join(", "),
    }
}

/// `_whitespace_matcher.sub(' ', text).strip()`(`\s+` は ASCII の空白。strip は Unicode の空白)。
fn collapse_ascii_whitespace(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_space = false;
    for c in text.chars() {
        if matches!(c, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c') {
            if !in_space {
                out.push(' ');
            }
            in_space = true;
        } else {
            out.push(c);
            in_space = false;
        }
    }
    out.trim_matches(|c: char| super::unicode_space(u32::from(c)))
        .to_owned()
}

/// `textwrap.wrap(text, width)`(既定の `TextWrapper`)。字の数は符号位置で数える。
///
/// 語の分け方(`wordsep_re`)は、`-` を含まない文では空白の並びと空白でない並びの交互になる。旧版が折り返す文
/// (説明文と `-h` の help)は `-` を含まないので、この分け方で同じになる(単体検査で `-` が無いことを確かめる)。
/// 長い語の切り方(`_handle_long_word`)は、`-` の扱いも写す。
pub fn wrap(text: &str, width: i64) -> Vec<String> {
    let munged: String = text
        .chars()
        .map(|c| {
            if matches!(c, '\t' | '\n' | '\x0b' | '\x0c' | '\r') {
                ' '
            } else {
                c
            }
        })
        .collect();
    let mut chunks: Vec<Vec<char>> = Vec::new();
    for c in munged.chars() {
        match chunks.last_mut() {
            Some(last) if (last[0] == ' ') == (c == ' ') => last.push(c),
            _ => chunks.push(vec![c]),
        }
    }
    wrap_chunks(chunks, width)
}

fn is_blank(chunk: &[char]) -> bool {
    chunk.iter().all(|&c| super::unicode_space(u32::from(c)))
}

/// `TextWrapper._wrap_chunks`(`drop_whitespace=True`・字下げなし・`max_lines=None`)。
fn wrap_chunks(mut chunks: Vec<Vec<char>>, width: i64) -> Vec<String> {
    let mut lines: Vec<String> = Vec::new();
    chunks.reverse();
    while !chunks.is_empty() {
        let mut cur_line: Vec<Vec<char>> = Vec::new();
        let mut cur_len: i64 = 0;
        if chunks.last().is_some_and(|chunk| is_blank(chunk)) && !lines.is_empty() {
            chunks.pop();
        }
        while let Some(chunk) = chunks.last() {
            let l = chunk.len() as i64;
            if cur_len + l <= width {
                cur_line.push(chunks.pop().expect("空でない"));
                cur_len += l;
            } else {
                break;
            }
        }
        if chunks
            .last()
            .is_some_and(|chunk| chunk.len() as i64 > width)
        {
            handle_long_word(&mut chunks, &mut cur_line, cur_len, width);
        }
        // 旧版はこの後の cur_len を max_lines の分かれ道だけで使う(max_lines=None なので数え直さない)。
        if cur_line.last().is_some_and(|chunk| is_blank(chunk)) {
            cur_line.pop();
        }
        if !cur_line.is_empty() {
            lines.push(cur_line.concat().into_iter().collect());
        }
    }
    lines
}

/// `TextWrapper._handle_long_word`(`break_long_words=True`・`break_on_hyphens=True`)。
fn handle_long_word(
    chunks: &mut [Vec<char>],
    cur_line: &mut Vec<Vec<char>>,
    cur_len: i64,
    width: i64,
) {
    let space_left = if width < 1 { 1 } else { width - cur_len };
    let last = chunks.len() - 1;
    let chunk = chunks[last].clone();
    let space = usize::try_from(space_left).unwrap_or(0);
    let mut end = space.min(chunk.len());
    if chunk.len() > space {
        let window = &chunk[..space.min(chunk.len())];
        if let Some(hyphen) = window.iter().rposition(|&c| c == '-')
            && hyphen > 0
            && chunk[..hyphen].iter().any(|&c| c != '-')
        {
            end = hyphen + 1;
        }
    }
    cur_line.push(chunk[..end].to_vec());
    chunks[last] = chunk[end..].to_vec();
}

/// 旧版の `parser.parse_args()`。`width` は `HelpFormatter` の幅(端末の列の数 − 2)。
pub fn parse_args(
    py: &mut Py,
    argv: &[Vec<u8>],
    doc: Option<&'static str>,
    int_max_digits: u64,
    width: i64,
) -> Result<Namespace, Abort> {
    let mut run = Run {
        py,
        width,
        doc,
        int_max_digits,
    };
    run.parse_args(argv)
}
