//! 限定した構文の字句と構文の読み取り(旧版の 299〜513 行)。一般のシェルの解析器ではない。読めない形は、すべて拒否する。
use super::chars::{is_ident, is_later_digit};
use super::paths::{Outcome, refuse};
use crate::commands::environment_guard::pyops::{Cps, lit, starts_with};
use crate::commands::environment_guard::pystr::decimal;

/// 文字ごとに、引用の有無を持つ単語(旧版の `Word`)。
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Word {
    pub text: Cps,
    pub quoted: Vec<bool>,
    pub had_quote: bool,
}

impl Word {
    fn add(&mut self, ch: u32, quoted: bool) {
        self.text.push(ch);
        self.quoted.push(quoted);
        self.had_quote |= quoted;
    }

    /// 引用符の外の `~` で始まるか。
    pub fn tilde(&self) -> bool {
        is(self.text.first(), '~') && !self.quoted[0]
    }

    /// 引用符の外のグロブの文字があるか。
    pub fn glob(&self) -> bool {
        self.text
            .iter()
            .zip(&self.quoted)
            .any(|(&c, quoted)| !quoted && any_of(c, "*?["))
    }

    /// 代入の形なら、名前と値(旧版の 321 行)。
    pub fn assignment(&self) -> Option<(&[u32], Word)> {
        let at = self
            .text
            .iter()
            .zip(&self.quoted)
            .position(|(&c, quoted)| !quoted && any_of(c, "="))?;
        let name = &self.text[..at];
        if !is_ident(name) || self.quoted[..at].contains(&true) {
            return None;
        }
        let mut value = Word::default();
        for (&ch, &quoted) in self.text[at + 1..].iter().zip(&self.quoted[at + 1..]) {
            value.add(ch, quoted);
        }
        Some((name, value))
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Op {
    /// `&&`
    And,
    /// `||`
    Or,
    /// `;`
    Semicolon,
    /// `|`
    Pipe,
}

/// 向け先の種類。判定が分けるのは、読み込みか、書き込みかだけ。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Redirect {
    Read,
    Write,
    /// `>&数字`(番号の複製。向け先の単語を持たない)。
    Duplicate,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Token {
    Word(Word),
    Op(Op),
    Redirect(Redirect),
}

/// 単純コマンド 1 つ。
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Command {
    pub assigns: Vec<Word>,
    pub words: Vec<Word>,
    /// 向け先の順。番号の複製は `None`。
    pub redirects: Vec<(Redirect, Option<Word>)>,
}

impl Command {
    /// 1 つ目の単語が `name` か。
    pub fn starts_with(&self, name: &str) -> bool {
        self.words
            .first()
            .is_some_and(|word| super::paths::eq(&word.text, name))
    }
}

fn is(c: Option<&u32>, expected: char) -> bool {
    c == Some(&u32::from(expected))
}

/// `c in chars`。
fn any_of(c: u32, chars: &str) -> bool {
    chars.chars().any(|other| u32::from(other) == c)
}

fn is_ascii_digit(c: u32) -> bool {
    (0x30..=0x39).contains(&c)
}

/// 先頭から続く、`test` が真の文字の数。
fn run(text: &[u32], test: impl Fn(u32) -> bool) -> usize {
    text.iter().take_while(|&&c| test(c)).count()
}

/// 向け先の番号が、2147483647 より大きいか。
fn too_big(digits: &[u32]) -> bool {
    let digits = &digits[run(digits, |c| c == 0x30)..];
    digits.len() > 10 || (digits.len() == 10 && digits > &lit("2147483647")[..])
}

/// 空の引用が作る単語の印。最後に除く(コマンドに NUL は無い)。
const EMPTY_QUOTE: u32 = 0;

const UPSTREAM: &str = "@{upstream}";

/// 旧版の `tokenize`(334 行)。
pub fn tokenize(s: &[u32]) -> Outcome<Vec<Token>> {
    if s.contains(&0) {
        return Err(refuse("NUL を含むコマンドは受け付けない"));
    }
    let mut tokens = Vec::new();
    let mut current: Option<Word> = None;
    let mut i = 0;
    while let Some(&c) = s.get(i) {
        let rest = &s[i..];
        let mut flush = |current: &mut Option<Word>| {
            if let Some(word) = current.take() {
                tokens.push(Token::Word(word));
            }
        };
        match char::from_u32(c) {
            Some('\'') => {
                let Some(length) = rest[1..].iter().position(|&ch| ch == c) else {
                    return Err(refuse("閉じていない単引用符"));
                };
                let word = current.get_or_insert_default();
                if length == 0 {
                    word.add(EMPTY_QUOTE, true);
                }
                for &ch in &rest[1..=length] {
                    word.add(ch, true);
                }
                i += length + 2;
                continue;
            }
            Some('"') => {
                i += double_quoted(rest, current.get_or_insert_default())?;
                continue;
            }
            Some('\\') => {
                match rest.get(1) {
                    None | Some(0x0a) => return Err(refuse("行の継続か末尾のバックスラッシュ")),
                    Some(&next) if any_of(next, "$`") => return Err(refuse("$ かバッククォート")),
                    Some(&next) => current.get_or_insert_default().add(next, true),
                }
                i += 2;
                continue;
            }
            Some(' ' | '\t') => {
                flush(&mut current);
                i += 1;
                continue;
            }
            Some('\n' | '\r') => return Err(refuse("改行")),
            Some('$' | '`') => return Err(refuse("単引用符の外の $ かバッククォート")),
            Some('~') => return Err(refuse("引用符の外の ~")),
            // Git の `@{upstream}` は中括弧の展開ではないので、この綴りだけを受け付ける。
            Some('@') if starts_with(rest, UPSTREAM) => {
                let word = current.get_or_insert_default();
                for &ch in &rest[..UPSTREAM.len()] {
                    word.add(ch, false);
                }
                i += UPSTREAM.len();
                continue;
            }
            Some('(' | ')' | '{' | '}') => return Err(refuse("括弧か中括弧")),
            Some('#') if current.is_none() => return Err(refuse("コメント")),
            Some('&') => {
                flush(&mut current);
                if starts_with(rest, "&&") {
                    tokens.push(Token::Op(Op::And));
                } else if starts_with(rest, "&>") && !starts_with(rest, "&>>") {
                    tokens.push(Token::Redirect(Redirect::Write));
                } else {
                    return Err(refuse("単独の & か &>>"));
                }
                i += 2;
                continue;
            }
            Some('|') => {
                flush(&mut current);
                if starts_with(rest, "||") {
                    tokens.push(Token::Op(Op::Or));
                    i += 2;
                } else if starts_with(rest, "|&") {
                    return Err(refuse("|&"));
                } else {
                    tokens.push(Token::Op(Op::Pipe));
                    i += 1;
                }
                continue;
            }
            Some(';') => {
                flush(&mut current);
                if starts_with(rest, ";;") {
                    return Err(refuse(";;"));
                }
                tokens.push(Token::Op(Op::Semicolon));
                i += 1;
                continue;
            }
            Some('<') => {
                flush(&mut current);
                if rest.get(1).is_some_and(|&next| any_of(next, "<(&>")) {
                    return Err(refuse("<< ・<( ・<& ・<> は受け付けない"));
                }
                tokens.push(Token::Redirect(Redirect::Read));
                i += 1;
                continue;
            }
            _ => {}
        }
        // 向け先の番号は、単語の先頭の ASCII の数字だけを、書き込みの前で受け付ける。
        let mut digits = 0;
        if current.is_none() {
            let wide = run(rest, |c| decimal(c).is_some() || is_later_digit(c));
            if is(rest.get(wide), '>') && !rest[..wide].iter().all(|&c| is_ascii_digit(c)) {
                return Err(refuse("リダイレクトの番号が ASCII の数字でない"));
            }
            let ascii = run(rest, is_ascii_digit);
            if ascii > 0 && is(rest.get(ascii), '<') {
                return Err(refuse("番号つきの読み込みは受け付けない"));
            }
            if ascii > 0 && is(rest.get(ascii), '>') {
                if too_big(&rest[..ascii]) {
                    return Err(refuse("リダイレクトの番号が大きすぎる"));
                }
                digits = ascii;
            }
        }
        if is(rest.get(digits), '>') {
            flush(&mut current);
            let (redirect, length) = write_redirect(&rest[digits..])?;
            tokens.push(Token::Redirect(redirect));
            i += digits + length;
            continue;
        }
        current.get_or_insert_default().add(c, false);
        i += 1;
    }
    tokens.extend(current.map(Token::Word));
    for token in &mut tokens {
        if let Token::Word(word) = token {
            let mut keep = word.text.iter().map(|&c| c != EMPTY_QUOTE);
            word.quoted.retain(|_| keep.next() == Some(true));
            word.text.retain(|&c| c != EMPTY_QUOTE);
        }
    }
    Ok(tokens)
}

/// 二重引用符の中を `word` へ足し、閉じる引用符までの長さを返す。
fn double_quoted(rest: &[u32], word: &mut Word) -> Outcome<usize> {
    let mut at = 1;
    loop {
        let Some(&ch) = rest.get(at) else {
            return Err(refuse("閉じていない二重引用符"));
        };
        match char::from_u32(ch) {
            Some('"') => break,
            Some('$' | '`') => return Err(refuse("引用符の中の $ かバッククォート")),
            Some('\n') => return Err(refuse("改行")),
            Some('\\') if rest.get(at + 1).is_some_and(|&next| any_of(next, "\"\\")) => {
                word.add(rest[at + 1], true);
                at += 2;
            }
            _ => {
                word.add(ch, true);
                at += 1;
            }
        }
    }
    if at == 1 {
        word.add(EMPTY_QUOTE, true);
    }
    Ok(at + 1)
}

/// `>` で始まる向け先の種類と長さ。`>&` は、後ろの番号が区切りの前で終わるときだけ、番号の複製と読む。
fn write_redirect(rest: &[u32]) -> Outcome<(Redirect, usize)> {
    let mut found = (Redirect::Write, 1);
    if starts_with(rest, ">>") || starts_with(rest, ">|") {
        found.1 = 2;
    } else if starts_with(rest, ">&") {
        let digits = run(&rest[2..], is_ascii_digit);
        let end = 2 + digits;
        if digits > 0 && rest.get(end).is_none_or(|&next| any_of(next, " \t\n;&|")) {
            found = (Redirect::Duplicate, end);
        }
    }
    if is(rest.get(found.1), '(') {
        return Err(refuse("受け付けないリダイレクトの形"));
    }
    if found.0 == Redirect::Duplicate && too_big(&rest[2..found.1]) {
        return Err(refuse("リダイレクトの番号が大きすぎる"));
    }
    Ok(found)
}

/// 旧版の `parse`(479 行)。コマンドの列と、その間の区切り。
pub fn parse(tokens: Vec<Token>) -> Outcome<(Vec<Command>, Vec<Op>)> {
    let mut commands = Vec::new();
    let mut ops = Vec::new();
    let mut current = Command::default();
    let mut tokens = tokens.into_iter();
    while let Some(token) = tokens.next() {
        match token {
            Token::Op(op) => {
                commands.push(std::mem::take(&mut current));
                ops.push(op);
            }
            Token::Redirect(Redirect::Duplicate) => {
                current.redirects.push((Redirect::Duplicate, None));
            }
            Token::Redirect(redirect) => {
                let Some(Token::Word(target)) = tokens.next() else {
                    return Err(refuse("リダイレクトの先が無い"));
                };
                current.redirects.push((redirect, Some(target)));
            }
            Token::Word(word) => {
                // 名前より前の代入は、`名前=値` の形だけを受け付ける。
                if current.words.is_empty() && !word.had_quote && is_append(&word.text) {
                    return Err(refuse("+= の代入は受け付けない"));
                }
                if current.words.is_empty() && word.assignment().is_some() {
                    current.assigns.push(word);
                } else {
                    current.words.push(word);
                }
            }
        }
    }
    commands.push(current);
    if commands
        .iter()
        .any(|command| command.words.is_empty() && command.assigns.is_empty())
    {
        return Err(refuse("空のコマンド(演算子の前後が空)"));
    }
    Ok((commands, ops))
}

/// `名前+=` で始まるか。
fn is_append(text: &[u32]) -> bool {
    text.iter()
        .position(|&c| any_of(c, "+"))
        .is_some_and(|at| is(text.get(at + 1), '=') && is_ident(&text[..at]))
}

#[cfg(test)]
mod tests {
    use super::super::paths::Stop;
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    fn read(command: &str) -> (Vec<Command>, Vec<Op>) {
        parse(tokenize(&cps(command)).unwrap()).unwrap()
    }

    fn texts(words: &[Word]) -> Vec<Cps> {
        words.iter().map(|word| word.text.clone()).collect()
    }

    #[test]
    fn quotes_and_escapes_are_marked_per_character() {
        let (commands, _) = read(r#"a'b c'"d\"e"\ f '' x '~' \* *"#);
        let words = &commands[0].words;
        let expected = ["ab cd\"e f", "", "x", "~", "*", "*"].map(cps);
        assert_eq!(texts(words), expected);
        assert!(!words[0].quoted[0] && words[0].quoted[1]);
        assert!(words[1].had_quote);
        assert!(!words[3].tilde());
        assert!(!words[4].glob() && words[5].glob());
    }

    #[test]
    fn redirects_and_operators_are_split_without_spaces() {
        let (commands, ops) = read("a>b 2>&1 2>>c<d&&e||f;g|h");
        assert_eq!(texts(&commands[0].words), [cps("a")]);
        let redirects: Vec<_> = commands[0]
            .redirects
            .iter()
            .map(|(kind, target)| (*kind, target.as_ref().map(|word| word.text.clone())))
            .collect();
        assert_eq!(
            redirects,
            [
                (Redirect::Write, Some(cps("b"))),
                (Redirect::Duplicate, None),
                (Redirect::Write, Some(cps("c"))),
                (Redirect::Read, Some(cps("d"))),
            ]
        );
        assert_eq!(ops, [Op::And, Op::Or, Op::Semicolon, Op::Pipe]);
        // 語の途中と、空白を挟んだ数字は、番号でなく語になる。
        let (commands, _) = read("a2>b 2 >c");
        assert_eq!(texts(&commands[0].words), [cps("a2"), cps("2")]);
    }

    #[test]
    fn assignments_stop_at_the_first_word() {
        let (commands, _) = read("A=1 _b2='x y' c D=2");
        assert_eq!(texts(&commands[0].assigns), [cps("A=1"), cps("_b2=x y")]);
        assert_eq!(texts(&commands[0].words), [cps("c"), cps("D=2")]);
        let (name, value) = commands[0].assigns[1].assignment().unwrap();
        assert_eq!((name, &value.text), (&cps("_b2")[..], &cps("x y")));
        assert_eq!(value.quoted, [true; 3]);
    }

    #[test]
    fn a_hash_inside_a_word_is_an_ordinary_character() {
        assert_eq!(texts(&read("a#b").0[0].words), [cps("a#b")]);
    }

    #[test]
    fn unsupported_syntax_is_refused() {
        for command in [
            "a $X", "a `b`", "\"$X\"", "a 'b", "a \"b", "a \\", "(a)", "a &", "a &>>b", "a <<b",
            "a <(b)", "a >&-", "a # b", "a\nb", "~a", "a && ", "| a", "a >",
        ] {
            let found = tokenize(&cps(command)).and_then(parse);
            assert!(matches!(found, Err(Stop::Denied(_))), "{command}");
        }
    }
}
