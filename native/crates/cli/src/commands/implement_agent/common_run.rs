//! ヘルプの語の照合・`cd` と戻り・一意な名前のフォルダ作り。`implement-agent.sh` と `review-agent.sh` で動きが同じ部品で、
//! スクリプトごとに違う値(照合する語・行・文)は引数で受け、知らせは各側の `sites` から読む。
use super::common_record;
use super::launch;
use super::locale::{Codeset, ToolLocale};
use super::log_place;
use super::output::{self, End};
use super::paths;
use super::runner;
use super::shell::{Flow, Part, Point, Shell};
use super::sites::{self, Notice, Site};
use super::tools;
use dev_workflow_platform::implement_agent as os;
use dev_workflow_platform::runner_process::Orphan;
use os::Cwd;

pub fn text(parts: &[&[u8]]) -> Vec<u8> {
    parts.concat()
}

// ---- ヘルプの語の照合 ----

/// `grep -qw -- <語> <ファイル>` の、Rust だけでの答え。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Word {
    Found,
    Missing,
    /// 当たりの隣が ASCII でないバイト(地域設定で結果が変わる)。
    Unsure,
}

/// 語を探しながら読む。ためるのは、次の区切りへまたがりうる分(語の長さ+前の 1 バイト)だけ。
pub struct WordSearch<'a> {
    word: &'a [u8],
    /// まだ照らしていない末尾と、その前の 1 バイト(`skip` が 1 のとき)。
    kept: Vec<u8>,
    skip: usize,
    pub answer: Word,
    /// 当たりのある行を、終わりまで読んだか。
    line_read: bool,
    /// 読んだ物が全部 ASCII か。
    pub ascii: bool,
}

impl<'a> WordSearch<'a> {
    pub fn new(word: &'a [u8]) -> Self {
        Self {
            word,
            kept: Vec::new(),
            skip: 0,
            answer: Word::Missing,
            line_read: false,
            ascii: true,
        }
    }

    pub fn feed(&mut self, data: &[u8]) {
        self.ascii &= data.is_ascii();
        self.line_read |= self.answer == Word::Found && data.contains(&b'\n');
        self.kept.extend_from_slice(data);
        self.scan(false);
    }

    /// ためているバイトの数。
    #[cfg(test)]
    pub fn kept(&self) -> usize {
        self.kept.len()
    }

    /// 終わりまで読んだ。
    pub fn end(&mut self) -> Word {
        self.scan(true);
        self.answer
    }

    /// 後ろの 1 バイトが分かる所まで照らす(`last` なら全部)。当たりの前後が「語の字」(ASCII の英数字と `_`)でないかを
    /// 見る。
    fn scan(&mut self, last: bool) {
        let length = self.word.len();
        if length == 0 {
            self.kept.clear();
            return;
        }
        let data = &self.kept;
        let end = (data.len() + usize::from(last)).saturating_sub(length);
        for at in self.skip..end {
            if data.get(at..at + length) != Some(self.word) {
                continue;
            }
            let before = at.checked_sub(1).and_then(|index| data.get(index));
            let after = data.get(at + length);
            let sides = [before, after];
            if sides.iter().flatten().any(|byte| !byte.is_ascii()) {
                self.answer = Word::Unsure;
            } else if self.answer == Word::Missing
                && !sides
                    .iter()
                    .flatten()
                    .any(|byte| byte.is_ascii_alphanumeric() || **byte == b'_')
            {
                self.answer = Word::Found;
                let rest = data.get(at + length..).unwrap_or_default();
                self.line_read = rest.contains(&b'\n');
            }
        }
        if end > self.skip {
            self.kept.drain(..end - 1);
            self.skip = 1;
        }
    }

    /// 続きを読むか。読まずに答えが決まるのは、本物に聞くとき(`other` は、文字コードが UTF-8 でも ASCII でもないか)と、
    /// 当たりのある行を読み終えたとき(本物の `grep -q` も、そこで読むのをやめる)。
    pub fn wants_more(&self, other: bool) -> bool {
        match self.answer {
            _ if other && !self.ascii => false,
            Word::Unsure => false,
            Word::Found => !self.line_read,
            Word::Missing => true,
        }
    }
}

/// 1 つの `grep -qw -- <語> "$HELP_OUT" 2>/dev/null`。
pub fn grep(shell: &mut Shell, line: u32, word: &[u8], path: &[u8], notice: Notice) -> Flow<bool> {
    let shown_line = shell.world.rebuild_environment(line);
    let other = matches!(shell.tool_locale(line, b"grep").codeset, Codeset::Other(_));
    let mut search = WordSearch::new(word);
    let end = output::take(shell, path, None, Orphan::Dies, &mut |data| {
        search.feed(data);
        search.wants_more(other)
    })?;
    // 途中で読めなくなっても、当たりを見つけていれば成功。
    let answer = match end {
        _ if other && !search.ascii => Word::Unsure,
        End::Open(_) | End::Died(_) => Word::Missing,
        End::Done | End::Read(..) => search.end(),
    };
    let mut by_int = false;
    let launched = answer == Word::Unsure;
    let found = if launched {
        let argv: Vec<Vec<u8>> = [b"grep".as_slice(), b"-qw", b"--", word, path]
            .into_iter()
            .map(<[u8]>::to_vec)
            .collect();
        let started = launch::start(
            shell,
            &launch::Command {
                name: b"grep",
                argv: &argv,
                line: shown_line,
                temporary: &[],
                stdout: os::ChildOut::Inherit,
                stderr: os::ChildErr::DevNull,
                stdin: None,
            },
        );
        let status = launch::wait(shell, started, launch::Kind::Foreground)?;
        runner::notify_waited(shell, notice.line, &status, notice.command);
        by_int = status.signal() == Some(os::SIGINT);
        status.code() == Some(0)
    } else {
        answer == Word::Found
    };
    shell.stop_only(Point::HelpGrep, launched);
    shell.after_foreground(by_int)?;
    Ok(found)
}

/// フラグ名と値の両方がヘルプに在るか。
pub fn help_has(
    shell: &mut Shell,
    line: u32,
    name: &[u8],
    value: &[u8],
    path: &[u8],
) -> Flow<bool> {
    let [first, second] = sites::help_grep_notices(line);
    Ok(grep(shell, line, name, path, first)? && grep(shell, line, value, path, second)?)
}

/// ヘルプ照合の秒数(`HELP_TIMEOUT`)。
pub const HELP_TIMEOUT: &[u8] = b"20";

// ---- `cd` と戻り ----

/// 本体の `cd "<フォルダ>" || die 20 internal "<文>: <フォルダ>"`。元の居る所を返す。
pub fn enter(shell: &mut Shell, site: Site, dir: &[u8], label: &str) -> Flow<Cwd> {
    let moved = {
        let place = &shell.world.place;
        paths::cd(&place.here, &place.logical, dir)
    };
    shell.placed()?;
    if !moved.stdout.is_empty() {
        let shown = moved.stdout.clone();
        shell.printf(site, 1, &[Part::Arg(&shown)])?;
    }
    if let Some(error) = &moved.error {
        common_record::cd_error(shell, site.line, error);
    } else if let Some(errno) = moved.lost {
        shell.getcwd_error(b"cd", errno);
    }
    let before = shell.world.place.move_to(moved);
    shell.checkpoint()?;
    match before {
        Some(before) => Ok(before),
        None => Err(shell.die(20, "internal", &text(&[label.as_bytes(), b": ", dir]))),
    }
}

/// `cd "$ORIG_PWD" || die 20 internal "元の作業ディレクトリへ戻れない: …"`。
pub fn leave(shell: &mut Shell, site: Site, before: Cwd) -> Flow<()> {
    let origin = shell
        .world
        .extra
        .get("ORIG_PWD")
        .unwrap_or_default()
        .to_vec();
    let back = shell.world.place.cd_home(before, &origin);
    if shell.world.place.here.is_stuck() {
        return Err(log_place::stuck(shell));
    }
    match back {
        Ok(lost) => {
            if let Some(errno) = lost {
                shell.getcwd_error(b"cd", errno);
            }
            shell.checkpoint()
        }
        Err(errno) => {
            let error = paths::CdError::Os(origin.clone(), errno);
            common_record::cd_error(shell, site.line, &error);
            shell.checkpoint()?;
            let message = text(&["元の作業ディレクトリへ戻れない: ".as_bytes(), &origin]);
            Err(shell.die(20, "internal", &message))
        }
    }
}

// ---- 一意な名前のフォルダ ----

/// `mktemp` の名前の字(gnulib の `tempname.c`)。
const LETTERS: &[u8; 62] = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

/// `mkdtemp` に当たる: `prefix` の後ろに乱数の字を `letters` 字(型の `X` の数)付けたフォルダを作る。名前が当たったら
/// 作り直す。
fn make_unique(shell: &Shell, prefix: &[u8], letters: usize) -> Result<Vec<u8>, i32> {
    let number = |error: std::io::Error| error.raw_os_error().unwrap_or(os::errno::EIO);
    // gnulib の ATTEMPTS_MIN(62 の 3 乗)。
    for _ in 0..62 * 62 * 62 {
        let mut name = prefix.to_vec();
        let mut made = 0usize;
        while made < letters {
            let mut random = [0u8; 16];
            os::random_bytes(&mut random).map_err(number)?;
            for byte in random {
                // 62 の倍数より上は捨てて、かたよりを無くす。
                if made < letters
                    && byte < 248
                    && let Some(letter) = LETTERS.get(usize::from(byte % 62))
                {
                    name.push(*letter);
                    made += 1;
                }
            }
        }
        match shell.world.place.here.mkdir(&name, 0o700) {
            Ok(()) => return Ok(name),
            Err(error) if error.raw_os_error() == Some(os::errno::EEXIST) => {}
            Err(error) => return Err(number(error)),
        }
    }
    Err(os::errno::EEXIST)
}

/// `mktemp -d` を起動しないと、失敗の文を作れない地域設定か。
pub fn mktemp_needs_tool(locale: &mut ToolLocale, template: &[u8]) -> bool {
    !locale.strerror_ready() || tools::mktemp_error(locale, template, os::errno::EACCES).is_err()
}

/// `mktemp -d` の代わりに、Rust の中でフォルダを作る。失敗なら、道具と同じ文を出して `None`。`template` は文に出す型。
pub fn mktemp_inside(
    shell: &mut Shell,
    locale: &mut ToolLocale,
    prefix: &[u8],
    letters: usize,
    template: &[u8],
) -> Option<Vec<u8>> {
    shell.stop_before(Point::MktempBefore);
    match make_unique(shell, prefix, letters) {
        Ok(name) => Some(name),
        Err(errno) => {
            if let Ok(pieces) = tools::mktemp_error(locale, template, errno) {
                shell.tool_write(2, &pieces);
            }
            None
        }
    }
}
