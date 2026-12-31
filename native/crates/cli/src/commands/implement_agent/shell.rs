//! 旧 bash の実行時の再現: 組み込みの `echo` の書き出しと失敗、ERR の罠(`on_err`)、EXIT の罠
//! (`cleanup`)、終わりの信号、TERM・HUP・INT の罠(`on_signal`)、`die`、検査専用の止め所。
//!
//! - 罠の時点は 3 つ: 起動(152 行の前。bash は信号に処理を置かない)・EXIT の罠の後(152 行。bash は
//!   終わりの信号に `termsig_sighandler` を置く)・TERM・HUP・INT の罠の後(517〜519 行)。
//! - 命令の区切り(組み込みの命令の後・道具に当たる処理の後)で `checkpoint` を呼び、受けた信号を
//!   bash と同じに扱う(`QUIT` と `run_pending_traps` の位置)。
//! - 失敗した命令は、受けた信号を先に確かめてから、errexit の働く所なら ERR の罠へ進む。
//! - `die`・`on_err`・`on_signal` は、ログを開いた後(`LOG_FD_OPEN` が 1)なら、差し替えの確かめ・モデルの行・
//!   結果の行もログへ書く(`log_text`)。`on_err`・`on_signal` は、走っている子を先に止め、得られた分の生出力を
//!   節と stdout に残す(`output::result_blocks`)。
//! - ログの fd は、旧版の `exec 7>` と同じ論理の番号 7 で書く(`Io::attach_log` が本物の fd と結ぶ。プロセスの
//!   fd 7 には触れない)。
use super::launch;
use super::locale::{Codeset, ToolLocale};
use super::output::{self, Files, Halted, Wanted};
use super::remove;
use super::runner::Running;
use super::sites::{self, Site};
use super::stdio::{Io, LOG_FD, Stream, Writer};
use super::{SCRIPT_NAME, World};
use dev_workflow_platform::implement_agent as os;
use std::os::fd::OwnedFd;

/// 終わり方。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Exit {
    /// `exit <値>`。
    Code(u8),
    /// 信号で終わった(単体テストだけ。製品の経路では、その信号で本当に終わる)。
    Signal(i32),
}

/// 旧版の流れ。`Err` は旧版がそこで終わったこと。
pub type Flow<T> = Result<T, Exit>;

/// 罠の時点。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    /// 152 行より前(終わりの信号は既定の扱い)。
    Start,
    /// 152 行の EXIT の罠の後(終わりの信号は、EXIT の罠を走らせてからその信号で終わる)。
    ExitTrap,
    /// 517〜519 行の TERM・HUP・INT の罠の後。
    Traps,
}

/// 止め所の地点の種類(旧版の bash がしていること)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Wait {
    /// 前面の子を待つ(352 行の `grep`・715 行の `mkdir`)。
    Foreground,
    /// コマンド置換の中の子を待つ(390・391 行)。
    Comsub,
}

/// 検査専用の止め所。名前に `-before` の付く地点は、操作の前に止まる(差し替えと権限の変更に使う。信号は送らない)。
/// 付かない地点は、操作の後の命令の区切りに止まる(信号に使う)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Point {
    /// 352 行の `grep`。
    Grep,
    /// 390 行。
    Dirname,
    /// 391 行。
    Basename,
    /// 715 行の後。
    Mkdir,
    /// 715 行の前。
    MkdirBefore,
    /// 716 行の後。
    Chmod,
    /// 726 行の後。
    Mktemp,
    /// 726 行の前。
    MktempBefore,
    /// 779 行の後。
    PinMkdir,
    /// 779 行の前。
    PinMkdirBefore,
    /// 846 行の後。
    OutsideMkdir,
    /// 846 行の前。
    OutsideMkdirBefore,
    /// 767・789 行の `cd` の前。
    PinCdBefore,
    /// 768・791 行の `pwd -P` の前。
    PinPwdBefore,
    /// 737 行(ログを開く前)。
    OpenBefore,
    /// 868 行の `dirname`。
    PromptDirname,
    /// 868 行の `basename`。
    PromptBasename,
    /// 879 行。
    Date,
    /// 899 行。
    Wc,
    /// 678・915 行の `basename`。
    BinBasename,
    /// 150 行の後。
    Rm,
    /// 150 行の前。
    RmBefore,
    /// 937 行の手前。
    Boundary,
    /// 473・475 行の `timeout -k 1 1 true`(いつも起動するので、PATH の包みが止める)。
    TimeoutCheck,
    /// 946・957 行の `grep`。
    HelpGrep,
    /// 1006 行の `cat`(プローブの失敗の生出力)。
    ProbeCat,
    /// 1022 行の `wc`(プロンプトを開いた後)。
    PromptWc,
    /// 164 行の `cat`(`log_block`)。
    BlockCat,
    /// 1041・1046・1054 行の `cat`。
    OutCat,
    // ここから後は `review-agent.sh` だけの地点(行もその行)。
    /// 817 行の `cat` の後。
    Cat,
    /// 817 行の `cat` の前。
    CatBefore,
    /// 853 行の `wc` の前。
    WcBefore,
    /// 978 行。正規化で作るファイルを開く前(Python の道)。
    Normalize,
    /// 1118・1123・1125・1136・1180 行の `jq` の起動の前(入力の照らし合わせと、出力を開くより前)。
    Jq,
    /// 1183 行。正規化した JSON を書き終えた後、形の確かめの照らし合わせの前。
    NormWritten,
    /// 1187 行。元の verdict のファイルの照らし合わせの前。
    VerdictCat,
    /// 1194 行。正規化後の JSON の節の、照らし合わせの前。
    NormCat,
}

impl Point {
    pub const ALL: [Self; 37] = [
        Self::Grep,
        Self::Dirname,
        Self::Basename,
        Self::Mkdir,
        Self::MkdirBefore,
        Self::Chmod,
        Self::Mktemp,
        Self::MktempBefore,
        Self::PinMkdir,
        Self::PinMkdirBefore,
        Self::OutsideMkdir,
        Self::OutsideMkdirBefore,
        Self::PinCdBefore,
        Self::PinPwdBefore,
        Self::OpenBefore,
        Self::PromptDirname,
        Self::PromptBasename,
        Self::Date,
        Self::Wc,
        Self::BinBasename,
        Self::Rm,
        Self::RmBefore,
        Self::Boundary,
        Self::TimeoutCheck,
        Self::HelpGrep,
        Self::ProbeCat,
        Self::PromptWc,
        Self::BlockCat,
        Self::OutCat,
        Self::Cat,
        Self::CatBefore,
        Self::WcBefore,
        Self::Normalize,
        Self::Jq,
        Self::NormWritten,
        Self::VerdictCat,
        Self::NormCat,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Self::Grep => "grep",
            Self::Dirname => "dirname",
            Self::Basename => "basename",
            Self::Mkdir => "mkdir",
            Self::MkdirBefore => "mkdir-before",
            Self::Chmod => "chmod",
            Self::Mktemp => "mktemp",
            Self::MktempBefore => "mktemp-before",
            Self::PinMkdir => "pin-mkdir",
            Self::PinMkdirBefore => "pin-mkdir-before",
            Self::OutsideMkdir => "outside-mkdir",
            Self::OutsideMkdirBefore => "outside-mkdir-before",
            Self::PinCdBefore => "pin-cd-before",
            Self::PinPwdBefore => "pin-pwd-before",
            Self::OpenBefore => "open-before",
            Self::PromptDirname => "prompt-dirname",
            Self::PromptBasename => "prompt-basename",
            Self::Date => "date",
            Self::Wc => "wc",
            Self::BinBasename => "bin-basename",
            Self::Rm => "rm",
            Self::RmBefore => "rm-before",
            Self::Boundary => "boundary",
            Self::TimeoutCheck => "timeout-check",
            Self::HelpGrep => "help-grep",
            Self::ProbeCat => "probe-cat",
            Self::PromptWc => "prompt-wc",
            Self::BlockCat => "block-cat",
            Self::OutCat => "out-cat",
            Self::Cat => "cat",
            Self::CatBefore => "cat-before",
            Self::WcBefore => "wc-before",
            Self::Normalize => "normalize",
            Self::Jq => "jq",
            Self::NormWritten => "norm-written",
            Self::VerdictCat => "verdict-cat",
            Self::NormCat => "norm-cat",
        }
    }

    pub fn from_name(name: &[u8]) -> Option<Self> {
        Self::ALL
            .into_iter()
            .find(|point| point.name().as_bytes() == name)
    }

    /// `<地点>[:<何回目>]`(省けば 1 回目)。
    pub fn from_spec(spec: &[u8]) -> Option<(Self, u32)> {
        let Some(colon) = spec.iter().position(|b| *b == b':') else {
            return Self::from_name(spec).map(|point| (point, 1));
        };
        let point = Self::from_name(spec.get(..colon)?)?;
        let count = std::str::from_utf8(spec.get(colon + 1..)?)
            .ok()?
            .parse::<u32>()
            .ok()
            .filter(|count| *count > 0)?;
        Some((point, count))
    }

    fn wait(self) -> Wait {
        match self {
            Self::Dirname
            | Self::Basename
            | Self::Mktemp
            | Self::PromptDirname
            | Self::PromptBasename
            | Self::Date
            | Self::Wc
            | Self::PromptWc
            | Self::Cat
            | Self::BinBasename => Wait::Comsub,
            _ => Wait::Foreground,
        }
    }
}

/// `printf` の書式の部品。
pub enum Part<'a> {
    /// 書式の中の字面(1 バイトずつ `putchar`)。
    Text(&'a [u8]),
    /// `%s` の引数。
    Arg(&'a [u8]),
}

/// 止め所の呼び返し。2 つ目の引数は、待つのを打ち切るか(その時点で bash が子を待たずに終わる
/// 信号を受けたか)を返す。製品の入口は何もしない呼び返しを渡す。
pub type StopHook = Box<dyn FnMut(Point, &dyn Fn() -> bool)>;

/// 差し込み点(`cfg(test)` のときだけ働く)。名前を受け、その場所で受けたことにする信号を返す。
#[cfg(test)]
pub type Hook = Box<dyn FnMut(&str) -> Option<i32>>;

/// ログの状態。
#[derive(Clone, Debug, Default)]
pub struct LogState {
    /// `LOG_FD_OPEN`(874 行で 1 にする)。
    pub open: bool,
    /// `LOG_FILE`(差し替えの照合に使う絶対パス)。
    pub file: Vec<u8>,
    /// 開いたログの (デバイス番号, i ノード番号)。
    pub identity: Option<(u64, u64)>,
    /// `LOG_SWAP_NOTED`。
    pub swap_noted: bool,
    /// `MODEL_INFO_LOGGED`。
    pub model_logged: bool,
}

/// 起動時のフォルダへ戻せないときの文(2026-12-25 の決定。Mac のスレッドの cwd を外せない場合だけ)。
pub const STUCK_TEXT: &str =
    "ERROR [internal] 起動時のフォルダへ戻せない(スレッドの cwd を外せない)";

/// 旧 bash の状態。
pub struct Shell {
    /// 引数・環境・今のフォルダなど(終わりの部品も使う値)。
    pub world: World,
    pub io: Box<dyn Io>,
    out: Stream,
    err: Stream,
    /// 今の fd 2 の論理の番号(`run_timeout` の間は `RUN_ERR_FD`。`>&8`・`>&2` の `echo` は元の fd 2 に書く)。
    pub err_fd: i32,
    /// bash の `errno`(最後に失敗した書き込みの番号)。
    pub errno: i32,
    /// 罠の時点。
    pub phase: Phase,
    /// EXIT の罠が残っているか。
    exit_trap: bool,
    /// ERR の罠が残っているか(305 行で置き、`trap - ERR` で外れる)。
    pub err_trap: bool,
    /// `STATE_DIR`(EXIT の罠の `cleanup` が消す。726 行までは空)。
    pub state_dir: Vec<u8>,
    /// TERM・HUP・INT に処理を置いたか(起動時に無視されていた信号には置けない)。
    pub hooked: [bool; 3],
    /// 終わりの信号のうち、処理を置いたもの。
    pub terminating: Vec<i32>,
    /// ログの状態。
    pub log: LogState,
    /// プローブと本実行の出力のファイル。
    pub outputs: Files,
    /// ランナーの見張りの状態。
    pub run: Running,
    /// 前面の子を待つ間に、罠のある SIGINT が届いたか。bash は、この罠を子の後始末の途中で動かすので、この後は、信号で
    /// 死んだ子の知らせの行を出さない(測定)。
    pub silent: bool,
    /// 終わりの信号で終わる途中か(EXIT の罠の中で 2 つ目を受けたら、すぐに終わる)。
    dying: bool,
    /// 信号で終わる途中か(中止の処理か、終わりの信号)。差し替えに気付いても、終了値も文も替えない。
    by_signal: bool,
    /// ログの置き場を固定しているか(`pin_dir` の始めから、起動時の cwd へ戻るまで)。
    pub pinned: bool,
    /// 固定の外で `--log-file` の置き場を扱っている間の `PIN_LABEL`(差し替えで止まるときの文に使う)。
    pub place_label: Option<Vec<u8>>,
    /// 差し替えで止まる文を出したか。
    place_reported: bool,
    /// プロセスの信号の扱いを変えるか(単体テストでは変えない)。
    pub real_signals: bool,
    /// ヒアドキュメントを標準入力にした `while` の中で終わるときの、その標準入力(起動する `rm` が受け継ぐ)。
    pub loop_stdin: Option<std::io::PipeReader>,
    /// 止め所の呼び返し。
    pub stop: Option<StopHook>,
    /// ジョブを作るときに cwd を決められないか(`PWD` が無く、論理の cwd も無い。起動で cwd が消えた)。
    pub job_cwd_unknown: bool,
    #[cfg(test)]
    pub hook: Option<Hook>,
}

impl Shell {
    pub fn new(io: Box<dyn Io>) -> Self {
        Self {
            world: World::default(),
            io,
            out: Stream::default(),
            err: Stream::default(),
            err_fd: 2,
            errno: 0,
            phase: Phase::Start,
            exit_trap: false,
            err_trap: false,
            state_dir: Vec::new(),
            hooked: [false; 3],
            terminating: Vec::new(),
            log: LogState::default(),
            outputs: Files::default(),
            run: Running::default(),
            silent: false,
            dying: false,
            by_signal: false,
            pinned: false,
            place_label: None,
            place_reported: false,
            real_signals: true,
            loop_stdin: None,
            stop: None,
            job_cwd_unknown: false,
            #[cfg(test)]
            hook: None,
        }
    }

    // ---- 差し込み点 ----

    /// 差し込み点。検査では、その場所で信号を受けたことにする。
    pub fn point(&mut self, name: &str) {
        #[cfg(test)]
        if let Some(hook) = self.hook.as_mut()
            && let Some(signal) = hook(name)
        {
            os::simulate_signal(signal);
        }
        let _ = name;
    }

    // ---- 出力 ----

    fn writer_parts(&mut self) -> (&mut Stream, &mut Stream, Writer<'_>) {
        let Self {
            io,
            out,
            err,
            errno,
            ..
        } = self;
        (
            out,
            err,
            Writer {
                io: io.as_mut(),
                errno,
            },
        )
    }

    /// bash の組み込みの誤りの文(`builtin_error`): `implement-agent.sh: line <行>: <命令>: <文>`。
    pub fn builtin_error(&mut self, line: u32, command: &[u8], text: &[u8]) {
        let mut message = SCRIPT_NAME.to_vec();
        message.extend_from_slice(format!(": line {line}: ").as_bytes());
        if !command.is_empty() {
            message.extend_from_slice(command);
            message.extend_from_slice(b": ");
        }
        message.extend_from_slice(text);
        message.push(b'\n');
        let fd = self.err_fd;
        let (_, err, mut writer) = self.writer_parts();
        err.vfprintf(&mut writer, fd, &message);
    }

    /// `internal_warning`: `implement-agent.sh: line <行>: warning: <文>`。
    pub fn internal_warning(&mut self, line: u32, text: &[u8]) {
        let mut body = b"warning: ".to_vec();
        body.extend_from_slice(text);
        self.builtin_error(line, b"", &body);
    }

    /// `sh_wrerror`: `write error: <strerror(errno)>`。
    fn write_error(&mut self, line: u32, command: &[u8]) {
        let mut text = b"write error: ".to_vec();
        text.extend_from_slice(super::strerror(self.errno).as_bytes());
        self.builtin_error(line, command, &text);
    }

    /// bash の起動時の警告と誤り(`bash: …`。決定の固定名)。
    pub fn startup_message(&mut self, text: &[u8]) {
        let mut message = b"bash: ".to_vec();
        message.extend_from_slice(text);
        message.push(b'\n');
        let (_, err, mut writer) = self.writer_parts();
        err.vfprintf(&mut writer, 2, &message);
    }

    /// bash が stderr へ直接出す 1 行(`shell-init: …` など。改行を足す)。
    pub fn raw_stderr_line(&mut self, text: &[u8]) {
        let mut message = text.to_vec();
        message.push(b'\n');
        let fd = self.err_fd;
        let (_, err, mut writer) = self.writer_parts();
        err.vfprintf(&mut writer, fd, &message);
    }

    /// 起動しない道具の文(道具の stderr は bash の fd 2)。`pieces` は、道具が 1 回ずつ書く単位。
    /// 道具は別のプロセスなので、bash の errno と bash の stderr の溜め場所は変えない。
    /// 道具が書き込みで信号を受けて終わったら、その番号を返す。
    pub fn tool_write(&mut self, fd: i32, pieces: &[Vec<u8>]) -> ToolWrite {
        let mut ignored = 0;
        let fd = if fd == 2 { self.err_fd } else { fd };
        let mut writer = Writer {
            io: self.io.as_mut(),
            errno: &mut ignored,
        };
        let mut failed = None;
        for piece in pieces {
            let (_, ok) = write_piece(&mut writer, fd, piece);
            if !ok {
                failed = Some(ignored);
                break;
            }
        }
        match (self.child_died(), failed) {
            (Some(signal), _) => ToolWrite::Signal(signal),
            (None, Some(errno)) => ToolWrite::Failed(errno),
            (None, None) => ToolWrite::Done,
        }
    }

    /// 組み込みの `echo "<文>"`(`>&2`・`>&8` は fd 2 と同じ書き先)。成否を返す(罠と ERR は呼ばない)。
    /// 終わりの信号は bash の `QUIT` と同じ所で確かめる。
    fn echo_raw(&mut self, site: Site, text: &[u8]) -> Flow<bool> {
        let fd = 2;
        {
            let (out, _, mut writer) = self.writer_parts();
            out.clear_error();
            out.vfprintf(&mut writer, fd, text);
        }
        self.quit()?;
        {
            let (out, _, mut writer) = self.writer_parts();
            out.putc(&mut writer, fd, b'\n');
        }
        self.quit()?;
        // sh_chkwrite: QUIT; fflush; QUIT。
        let failed = {
            let (out, _, mut writer) = self.writer_parts();
            out.flush(&mut writer, fd);
            out.error
        };
        self.quit()?;
        if failed {
            self.write_error(site.line, b"echo");
            self.out.purge();
            self.out.clear_error();
            return Ok(false);
        }
        Ok(true)
    }

    /// 組み込みの `printf`(`fd` は書き先。stdout の FILE を使い回すので、溜め場所は `echo` と同じ)。
    fn printf_raw(&mut self, site: Site, fd: i32, parts: &[Part<'_>]) -> Flow<bool> {
        for part in parts {
            match part {
                Part::Text(text) => {
                    for &ch in text.iter() {
                        {
                            let (out, _, mut writer) = self.writer_parts();
                            out.putc(&mut writer, fd, ch);
                        }
                        // PC: putchar の後の QUIT。
                        self.quit()?;
                    }
                }
                Part::Arg(value) => {
                    let failed = {
                        let (out, _, mut writer) = self.writer_parts();
                        out.clear_error();
                        out.vfprintf(&mut writer, fd, value);
                        out.error
                    };
                    self.quit()?;
                    if failed {
                        self.write_error(site.line, b"printf");
                        self.out.clear_error();
                        return Ok(false);
                    }
                }
            }
        }
        // PRETURN: QUIT; ferror でなければ fflush; QUIT; ferror。
        self.quit()?;
        let failed = {
            let (out, _, mut writer) = self.writer_parts();
            if !out.error {
                out.flush(&mut writer, fd);
            }
            out.error
        };
        self.quit()?;
        if failed {
            self.write_error(site.line, b"printf");
            self.out.clear_error();
            return Ok(false);
        }
        Ok(true)
    }

    /// `printf …` の 1 命令。
    pub fn printf(&mut self, site: Site, fd: i32, parts: &[Part<'_>]) -> Flow<bool> {
        let ok = self.printf_raw(site, fd, parts)?;
        self.after(site, ok, 1)
    }

    /// `echo "<文>" >&2` の 1 命令。errexit の働く所で失敗すれば ERR の罠へ進む。
    pub fn echo_err(&mut self, site: Site, text: &[u8]) -> Flow<bool> {
        let ok = self.echo_raw(site, text)?;
        self.after(site, ok, 1)
    }

    /// 命令の後: 受けた信号を確かめ、失敗なら ERR の罠へ進む(働かない所では失敗を返す)。
    pub fn after(&mut self, site: Site, ok: bool, status: i32) -> Flow<bool> {
        self.checkpoint()?;
        if !ok && site.errexit {
            return Err(self.fail(status, site.line));
        }
        Ok(ok)
    }

    /// errexit で終わる: ERR の罠があれば `on_err`、無ければその終了値で終わる。
    pub fn fail(&mut self, status: i32, line: u32) -> Exit {
        if self.err_trap {
            return self.on_err(status, line);
        }
        self.exit(u8::try_from(status & 0xff).unwrap_or(1))
    }

    /// bash の `QUIT`(終わりの信号を受けていれば、EXIT の罠を走らせてその信号で終わる)。
    pub fn quit(&mut self) -> Flow<()> {
        let pending = os::pending();
        let mut candidates: Vec<i32> = self.terminating.clone();
        if self.phase == Phase::ExitTrap {
            for (index, signal) in os::TRAP_SIGNALS.iter().enumerate() {
                if self.hooked.get(index).copied().unwrap_or(false) {
                    candidates.push(*signal);
                }
            }
        }
        candidates.sort_unstable();
        let Some(signal) = candidates
            .into_iter()
            .find(|&signal| pending & (1u32 << signal) != 0)
        else {
            return Ok(());
        };
        Err(self.die_by(signal))
    }

    /// termsig_handler: EXIT の罠を走らせてから、その信号で終わる。
    pub fn die_by(&mut self, signal: i32) -> Exit {
        os::clear_pending(signal);
        self.by_signal = true;
        if !self.dying {
            self.dying = true;
            // 罠の中の `exit` の値は使わない(終わり方は信号のまま)。起動時のフォルダへ戻せなかったときだけ、
            // その場で止まる。
            let was_stuck = self.world.place.here.is_stuck();
            let replaced = self.run_exit_trap();
            if !was_stuck
                && self.world.place.here.is_stuck()
                && let Some(exit) = replaced
            {
                return exit;
            }
        }
        self.flush_all();
        if self.real_signals {
            os::die_by_signal(signal);
        }
        Exit::Signal(signal)
    }

    /// 道具(子のプロセス)の書き込みで終わりの信号を受けたか。道具は起動時の扱いを受け継ぐので、
    /// 既定なら道具がその信号で終わる(bash は終わらない)。記録を消して、道具が終わったかを返す。
    pub fn child_died(&mut self) -> Option<i32> {
        let pending = os::pending();
        let mut died = None;
        for &signal in &[os::SIGPIPE, os::SIGXFSZ] {
            if pending & (1u32 << signal) != 0 {
                os::clear_pending(signal);
                let inherited =
                    os::inherited_disposition(signal).unwrap_or(os::Disposition::Default);
                if inherited != os::Disposition::Ignore && died.is_none() {
                    died = Some(signal);
                }
            }
        }
        died
    }

    /// 命令の区切り(`QUIT` と `run_pending_traps`)。
    pub fn checkpoint(&mut self) -> Flow<()> {
        self.quit()?;
        if self.phase == Phase::Traps
            && let Some(signal) = self.trapped_signal()
        {
            return Err(self.on_signal(signal));
        }
        self.placed()
    }

    /// Mac で字と番号で持つフォルダが差し替えられていたら、ここで止まる(2026-12-26 の決定)。調べた結果の「無い」や
    /// 「失敗」のまま先へ進まないように、命令の区切りごとに見る。
    pub fn placed(&mut self) -> Flow<()> {
        if self.place_reported {
            return Ok(());
        }
        let Some(trouble) = self.world.place.here.trouble() else {
            return Ok(());
        };
        if self.by_signal && matches!(trouble, os::Trouble::Replaced(_)) {
            return Ok(());
        }
        self.place_reported = true;
        let path = match trouble {
            os::Trouble::Stuck => {
                let text = STUCK_TEXT.strip_prefix("ERROR [internal] ");
                return Err(self.die(20, "internal", text.unwrap_or(STUCK_TEXT).as_bytes()));
            }
            os::Trouble::Replaced(path) => path,
        };
        let tail = "(検査の後に差し替えられたか、同じフォルダと確かめられない)".as_bytes();
        Err(match self.place_label.take() {
            Some(label) => {
                let middle = " を固定できない。置き場の経路が symlink か差し替えられた: ";
                self.fail_usage(&[&label, middle.as_bytes(), &path, tail].concat())
            }
            None => {
                let head = "フォルダを固定できない。経路が symlink か差し替えられた: ";
                self.die(20, "internal", &[head.as_bytes(), &path, tail].concat())
            }
        })
    }

    /// 今、その信号に罠があるか(`signal_is_trapped`)。
    pub fn trapped(&self, signal: i32) -> bool {
        self.phase == Phase::Traps
            && os::TRAP_SIGNALS
                .iter()
                .zip(self.hooked)
                .any(|(known, hooked)| *known == signal && hooked)
    }

    /// 受けた、罠のある信号(run_pending_traps は番号の順に走らせる。HUP・INT・TERM)。
    fn trapped_signal(&self) -> Option<i32> {
        let pending = os::pending();
        os::TRAP_SIGNALS
            .iter()
            .zip(self.hooked)
            .filter(|(signal, hooked)| *hooked && pending & (1u32 << **signal) != 0)
            .map(|(signal, _)| *signal)
            .min()
    }

    /// 1 つの語の中の、2 つ目のコマンド置換を読む時点(868 行)。bash 5.2.21 は、`$(…)` の終わりを探す間に、
    /// 受けていた信号の罠を走らせる。罠の文字列も `)` までの文として読むので構文の誤りになり、罠は走らずに終了値 2 で
    /// 終わる。誤りの行の書き込みで終わりの信号を受けたら、EXIT の罠も同じ誤りで走らない(保護領域が残る)。
    pub fn trap_inside_word(&mut self) -> Flow<()> {
        self.quit()?;
        if self.phase != Phase::Traps {
            return Ok(());
        }
        let Some(signal) = self.trapped_signal() else {
            return Ok(());
        };
        os::clear_pending(signal);
        let name = if signal == os::SIGINT {
            "interrupt trap"
        } else {
            "trap"
        };
        let mut text = SCRIPT_NAME.to_vec();
        text.extend_from_slice(
            format!(": {name}: line 2: unexpected EOF while looking for matching `)'").as_bytes(),
        );
        self.exit_trap = false;
        self.raw_stderr_line(&text);
        self.quit()?;
        self.exit_trap = true;
        Err(self.exit(2))
    }

    /// その地点で bash が子を待たずに終わる信号を受けたか(止め所の待ちを打ち切る)。
    pub fn dies_now(&self, wait: Wait) -> bool {
        self.dies_now_signal(wait).is_some()
    }

    /// `dies_now` の信号(番号の小さい順)。
    pub fn dies_now_signal(&self, wait: Wait) -> Option<i32> {
        let pending = os::pending();
        let mut candidates: Vec<i32> = self
            .terminating
            .iter()
            .copied()
            .filter(|s| pending & (1u32 << s) != 0)
            .collect();
        if self.phase == Phase::ExitTrap {
            for (index, &signal) in os::TRAP_SIGNALS.iter().enumerate() {
                if self.hooked.get(index).copied().unwrap_or(false)
                    && pending & (1u32 << signal) != 0
                    && !(signal == os::SIGINT && wait == Wait::Foreground)
                {
                    candidates.push(signal);
                }
            }
        }
        candidates.into_iter().min()
    }

    /// 前面の子を待ち終えた後(352 行・715 行)。罠の無い SIGINT は、子が普通に終われば捨てる
    /// (bash の `wait_sigint_handler`)。
    pub fn after_foreground(&mut self, child_died_by_int: bool) -> Flow<()> {
        if self.phase == Phase::ExitTrap
            && self.hooked.get(2).copied().unwrap_or(false)
            && os::pending() & (1u32 << os::SIGINT) != 0
            && !child_died_by_int
        {
            os::clear_pending(os::SIGINT);
        }
        self.checkpoint()
    }

    /// 止め所のうち、操作の前に止まる地点(名前に `-before` が付く。信号は送られない)。
    pub fn stop_before(&mut self, point: Point) {
        self.point(point.name());
        if let Some(mut stop) = self.stop.take() {
            stop(point, &|| false);
            self.stop = Some(stop);
        }
    }

    /// 止め所(検査専用入口だけが止まる)。`launched` は、Rust がその地点の道具を起動したか
    /// (起動したなら PATH の包みが止めるので、ここでは止めない)。
    pub fn stop_point(&mut self, point: Point, launched: bool) -> Flow<()> {
        self.stop_only(point, launched);
        match point.wait() {
            Wait::Foreground => self.after_foreground(false),
            Wait::Comsub => self.checkpoint(),
        }
    }

    /// 止め所の待ちだけ(1 つの命令の中の、最後でないコマンド置換。罠は、その命令が終わってから走る)。
    pub fn stop_only(&mut self, point: Point, launched: bool) {
        self.point(point.name());
        if !launched && let Some(mut stop) = self.stop.take() {
            let wait = point.wait();
            {
                let me: &Shell = self;
                stop(point, &|| me.dies_now(wait));
            }
            self.stop = Some(stop);
        }
    }

    /// 組み込みの `cd`・`pwd` の中の getcwd の失敗の文(bash の `get_working_directory`)。差し替えに気付いたときは
    /// 出さない(すぐ後の区切りで `placed` が止める)。
    pub fn getcwd_error(&mut self, who: &[u8], errno: i32) {
        if self.world.place.here.trouble().is_some() {
            return;
        }
        let mut text = who.to_vec();
        text.extend_from_slice(
            b": error retrieving current directory: getcwd: cannot access parent directories: ",
        );
        text.extend_from_slice(super::strerror(errno).as_bytes());
        self.raw_stderr_line(&text);
    }

    /// ジョブを作るときの bash の cwd(`job_working_directory`): `PWD` が無く、論理の cwd も無く、getcwd が
    /// 失敗すれば `job-working-directory: error retrieving current directory: …` を出す(ジョブごと)。
    pub fn job_working_directory(&mut self) {
        if !self.job_cwd_unknown {
            return;
        }
        match super::paths::getcwd() {
            Ok(_) => self.job_cwd_unknown = false,
            Err(errno) => {
                let mut text = b"job-working-directory: error retrieving current directory: getcwd: cannot access parent directories: ".to_vec();
                text.extend_from_slice(super::strerror(errno).as_bytes());
                self.raw_stderr_line(&text);
            }
        }
    }

    // ---- ログ(154〜267 行) ----

    /// ログの fd を結ぶ(737〜741 行で開いた物。`LOG_FD_OPEN` はまだ 0)。
    pub fn attach_log(&mut self, fd: OwnedFd, identity: (u64, u64)) {
        self.log.identity = Some(identity);
        self.io.attach_log(fd);
    }

    /// `log_line`(156〜158 行)。`guarded` は、呼出し元が `|| true` の中か(失敗しても続ける)。
    fn log_text(&mut self, text: &[u8], guarded: bool) -> Flow<()> {
        if self.log.open {
            let site = Site {
                errexit: !guarded,
                ..sites::LOG_LINE
            };
            self.printf(site, LOG_FD, &[Part::Arg(text), Part::Text(b"\n")])?;
        }
        Ok(())
    }

    /// `log_line "<文>"`(スクリプトの本体から)。
    pub fn log_line(&mut self, text: &[u8]) -> Flow<()> {
        self.log_text(text, false)
    }

    /// `log_path_same`(177〜189 行): ログのパスが symlink でなく、開いたログと同じファイルか。
    fn log_path_same(&self) -> bool {
        let file = &self.log.file;
        if super::paths::is_link(file) {
            return false;
        }
        super::paths::identity_follow(file).is_some_and(|found| Some(found) == self.log.identity)
    }

    /// `note_log_swap`(194〜201 行)。
    pub fn note_log_swap(&mut self, guarded: bool) -> Flow<()> {
        if self.log.open && !self.log.swap_noted && !self.log_path_same() {
            let mut text = "NOTE: ログのパスが走行中に差し替えられた: "
                .as_bytes()
                .to_vec();
            text.extend_from_slice(&self.log.file);
            text.extend_from_slice(
                "(このスクリプトは開いたファイルに書き続けた。パスの中身はこの実行のログとは限らない)"
                    .as_bytes(),
            );
            let site = Site {
                errexit: !guarded,
                ..sites::SWAP_NOTE_ECHO
            };
            self.echo_err(site, &text)?;
            self.log.swap_noted = true;
            self.world.extra.set("LOG_SWAP_NOTED", b"1");
        }
        Ok(())
    }

    /// `probe_read`(229〜250 行)の終わり: `local LC_ALL=C` を戻すときに、入っていない地域設定の警告が出る。
    fn restore_lc_all(&mut self, site: Site) {
        if let Some(value) = self.world.startup_lc_all.clone()
            && let Some((mut text, errno)) = self.world.bash_locale.set_lc_all(&value)
        {
            if errno != 0 {
                text.extend_from_slice(b": ");
                text.extend_from_slice(super::strerror(errno).as_bytes());
            }
            self.internal_warning(site.line, &text);
        }
    }

    /// `log_model_info`(254〜267 行)。
    pub fn log_model_info(&mut self, guarded: bool) -> Flow<()> {
        if !self.log.open || self.log.model_logged {
            return Ok(());
        }
        self.log.model_logged = true;
        self.world.extra.set("MODEL_INFO_LOGGED", b"1");
        let model = if self.world.args.model.is_empty() {
            let read = super::execute::model_line(self, Wanted::Model);
            self.restore_lc_all(sites::MODEL_PROBE);
            read.unwrap_or_else(|| "ランナー既定(未確認)".as_bytes().to_vec())
        } else {
            let mut text = self.world.args.model.clone();
            text.extend_from_slice("(--model で指定)".as_bytes());
            text
        };
        self.world.extra.set("mi_model", &model);
        let version = super::execute::model_line(self, Wanted::Version)
            .unwrap_or_else(|| "未確認".as_bytes().to_vec());
        self.restore_lc_all(sites::VERSION_PROBE);
        self.world.extra.set("mi_version", &version);
        let mut line = "- モデル: ".as_bytes().to_vec();
        line.extend_from_slice(&model);
        self.log_text(&line, guarded)?;
        let line = ["- CLI の版: ".as_bytes(), &version].concat();
        self.log_text(&line, guarded)
    }

    // ---- 罠と終わり ----

    /// `on_err` :282-304。走っている子を止めてから、得られた分の生出力を残す。罠の中の失敗は `|| true` で守られ、終了値は 20。
    pub fn on_err(&mut self, status: i32, line: u32) -> Exit {
        self.run.before_trap = self.run.last.take();
        self.err_trap = false;
        let text = format!("ERROR [internal] 予期しない失敗(終了コード {status}・行 {line})");
        self.world
            .extra
            .set("oe_code", status.to_string().as_bytes());
        self.world.extra.set("oe_line", line.to_string().as_bytes());
        match self.report_error(&text) {
            Ok(()) => self.exit(20),
            Err(exit) => exit,
        }
    }

    fn report_error(&mut self, text: &str) -> Flow<()> {
        super::runner::stop_child(self, false)?;
        self.echo_err(sites::ON_ERR_ECHO, text.as_bytes())?;
        self.note_log_swap(true)?;
        self.log_model_info(true)?;
        output::result_blocks(self, Halted::Failed)?;
        self.log_text(b"", true)?;
        self.log_text(format!("**結果**: {text}").as_bytes(), true)
    }

    /// `die` :269-278。途中の失敗は、ERR の罠(失敗した行)へ進む。
    pub fn die(&mut self, code: u8, reason: &str, text: &[u8]) -> Exit {
        let mut line = format!("ERROR [{reason}] ").into_bytes();
        line.extend_from_slice(text);
        self.world.extra.set("code", code.to_string().as_bytes());
        self.world.extra.set("reason", reason.as_bytes());
        match self.report_die(&line) {
            Ok(()) => {}
            Err(exit) => return exit,
        }
        self.err_trap = false;
        self.exit(code)
    }

    fn report_die(&mut self, line: &[u8]) -> Flow<()> {
        self.note_log_swap(false)?;
        self.log_model_info(false)?;
        self.log_text(b"", false)?;
        let mut result = "**結果**: ".as_bytes().to_vec();
        result.extend_from_slice(line);
        self.log_text(&result, false)?;
        self.echo_err(sites::DIE_ECHO, line)?;
        Ok(())
    }

    /// `fail_usage` :334: `echo "ERROR [usage] $*" >&2; trap - ERR; exit 2`。
    pub fn fail_usage(&mut self, text: &[u8]) -> Exit {
        self.usage_error(text, false)
    }

    /// `if` の条件の中から呼ばれた `fail_usage`(742 行。`echo` が失敗しても終了値 2)。
    pub fn fail_usage_in_condition(&mut self, text: &[u8]) -> Exit {
        self.usage_error(text, true)
    }

    fn usage_error(&mut self, text: &[u8], guarded: bool) -> Exit {
        let mut line = b"ERROR [usage] ".to_vec();
        line.extend_from_slice(text);
        let site = Site {
            errexit: !guarded,
            ..sites::FAIL_USAGE_ECHO
        };
        match self.echo_err(site, &line) {
            Ok(_) => {}
            Err(exit) => return exit,
        }
        self.err_trap = false;
        self.exit(2)
    }

    /// `exit <値>`。EXIT の罠(`cleanup`)が残っていれば走らせる(罠の中の `exit` が値を替える)。
    pub fn exit(&mut self, code: u8) -> Exit {
        self.run_exit_trap().unwrap_or(Exit::Code(code))
    }

    /// EXIT の罠(`cleanup` :149-151)。罠の中で終わり方が替わったら、それを返す。固定したままなら、固定した
    /// フォルダの中で消してから、起動時のフォルダへ戻す。
    pub fn run_exit_trap(&mut self) -> Option<Exit> {
        if !self.exit_trap {
            return None;
        }
        self.exit_trap = false;
        let mut replaced = if self.state_dir.is_empty() {
            None
        } else {
            self.cleanup().err()
        };
        if self.pinned && !self.world.place.here.is_stuck() {
            self.pinned = false;
            if self.world.place.here.release().is_err() {
                let _ = self.echo_raw(sites::DIE_ECHO, STUCK_TEXT.as_bytes());
                replaced = Some(Exit::Code(20));
            }
        }
        replaced
    }

    /// 150 行の `if [ -n "$STATE_DIR" ]; then rm -rf "$STATE_DIR"; fi`。
    fn cleanup(&mut self) -> Flow<()> {
        let target = self.state_dir.clone();
        // 起動時のフォルダへ戻せなかった後は、相対のパスに触れない(保護領域は残る)。
        if !self.world.place.here.can_touch(&target) {
            return Ok(());
        }
        // 字で持つフォルダが差し替えられていたら、そこからの相対のパスを消さない(保護領域は残る)。
        let inside = self.world.place.here.held_by_text() && target.first() != Some(&b'/');
        if self.world.place.here.verify().is_err() && inside {
            return self.placed();
        }
        let known = self.world.place.here.trouble().is_some();
        let mut locale = self.tool_locale(sites::CLEANUP_RM.line, b"rm");
        let needs_tool = matches!(locale.codeset, Codeset::Other(_))
            || !locale.strerror_ready()
            || super::tools::rm_error(&mut locale, &target, os::errno::EACCES).is_err();
        // Mac で固定したままのときと、差し替えに気付いた後は、子を起動しない(文も Rust が作る)。
        let here = &mut self.world.place.here;
        let launches = needs_tool && !here.thread_moved() && here.trouble().is_none();
        if inside && !launches {
            // 消し終わるまで、確かめたフォルダに居る(外すのは EXIT の罠の終わり)。
            if here.enter(b".").is_err() {
                return self.placed();
            }
            self.pinned = true;
        }
        let status = if launches {
            let argv = vec![b"rm".to_vec(), b"-rf".to_vec(), target];
            let stdin = self.loop_stdin.take();
            let started = launch::start(
                self,
                &launch::Command {
                    name: b"rm",
                    argv: &argv,
                    line: sites::CLEANUP_RM.line,
                    temporary: &[],
                    stdout: os::ChildOut::Inherit,
                    stderr: os::ChildErr::Inherit,
                    stdin: stdin.as_ref().map(std::os::fd::AsFd::as_fd),
                },
            );
            let status = launch::wait(self, started, launch::Kind::Foreground)?;
            self.rm_notice(&status);
            self.stop_point(Point::Rm, true)?;
            status.code().unwrap_or(1)
        } else {
            self.stop_before(Point::RmBefore);
            let status = remove::remove(self, &mut locale, &target);
            self.stop_point(Point::Rm, false)?;
            status
        };
        self.placed()?;
        if !known && self.world.place.here.trouble().is_some() {
            // 信号で終わる途中に差し替えに気付いた: `rm` は動いていないので、その終了値で終わり方を替えない。
            return Ok(());
        }
        self.after(sites::CLEANUP_RM, status == 0, status)?;
        Ok(())
    }

    /// 起動しない `rm` が、文の書き込みで信号を受けて終わった(bash のジョブの知らせの行を出す)。
    pub fn tool_died(&mut self, signal: i32) {
        let status = launch::Status {
            pid: os::own_pid(),
            status: os::ChildStatus::Signaled(signal, false),
            stdout: Vec::new(),
        };
        self.rm_notice(&status);
    }

    /// 後始末の `rm` が信号で死んだときの知らせの行。前面の子(この `rm` を含む)を待つ間に、罠のある SIGINT が届いて
    /// いれば、bash は出さない(測定)。罠を外した後に届いた SIGINT では出す。
    fn rm_notice(&mut self, status: &launch::Status) {
        let int = self.trapped(os::SIGINT) && os::pending() & (1u32 << os::SIGINT) != 0;
        if !self.silent && !int {
            launch::notify(self, sites::CLEANUP_RM.line, status, sites::CLEANUP_RM_TEXT);
        }
    }

    /// 道具の地域設定(bash が子へ渡す環境から決める)。
    pub fn tool_locale(&self, line: u32, command: &[u8]) -> ToolLocale {
        let env = self.world.child_environment(line, command, &[], (0, 0));
        ToolLocale::from_env(&|name: &[u8]| super::childenv::first_value(&env, name))
    }

    /// `on_signal` :496-515。
    pub fn on_signal(&mut self, signal: i32) -> Exit {
        let (name, code) = match signal {
            s if s == os::SIGTERM => ("TERM", 143u8),
            s if s == os::SIGHUP => ("HUP", 129u8),
            _ => ("INT", 130u8),
        };
        os::clear_pending(signal);
        self.by_signal = true;
        self.run.before_trap = self.run.last.take();
        self.world.extra.set("os_sig", name.as_bytes());
        self.world.extra.set("os_code", code.to_string().as_bytes());
        // trap - TERM HUP INT ERR: 罠を外す。EXIT の罠があるので、bash 5.2.21 は外した信号に終わりの信号の処理を
        // 戻す(もう一度受けたら、EXIT の罠を走らせてからその信号で終わる)。受けたことの記録は続ける。
        self.err_trap = false;
        self.phase = Phase::ExitTrap;
        // set -e: 罠の中の失敗は、その終了値 1 で終わる(ERR の罠は外した)。
        match self.report_signal(name, code) {
            Ok(()) => self.exit(code),
            Err(exit) => exit,
        }
    }

    fn report_signal(&mut self, name: &str, code: u8) -> Flow<()> {
        super::runner::stop_child(self, true)?;
        self.note_log_swap(false)?;
        self.log_model_info(true)?;
        self.log_text(b"", false)?;
        self.log_text(
            format!("**中止**: シグナル {name} を受信したため外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った(終了コード {code})").as_bytes(),
            false,
        )?;
        output::result_blocks(self, Halted::Signal)?;
        self.echo_err(
            sites::ON_SIGNAL_ECHO,
            format!(
                "ERROR [aborted] シグナル {name} を受信したため中止した(外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った)"
            )
            .as_bytes(),
        )?;
        Ok(())
    }

    /// 152 行: `trap cleanup EXIT`。bash は、起動時に無視されていない終わりの信号に処理を置く
    /// (TERM・HUP・INT を含む)。
    pub fn set_exit_trap(&mut self) {
        self.exit_trap = true;
        self.phase = Phase::ExitTrap;
        for signal in os::TERMINATING_SIGNALS {
            let inherited = os::inherited_disposition(signal).unwrap_or(os::Disposition::Default);
            if inherited == os::Disposition::Ignore {
                continue;
            }
            if !self.real_signals || os::install_recorder(signal).is_ok() {
                self.terminating.push(signal);
            }
        }
        for (index, signal) in os::TRAP_SIGNALS.iter().enumerate() {
            let inherited = os::inherited_disposition(*signal).unwrap_or(os::Disposition::Default);
            let installed = inherited != os::Disposition::Ignore
                && (!self.real_signals || os::install_recorder(*signal).is_ok());
            if let Some(slot) = self.hooked.get_mut(index) {
                *slot = installed;
            }
        }
    }

    /// 517〜519 行: TERM・HUP・INT の罠(起動時に無視されていた信号には置けない)。
    pub fn set_signal_traps(&mut self) {
        self.phase = Phase::Traps;
    }

    /// 終わる時の stdio の書き出し(glibc の `exit` は stderr、stdout の順に溜めた物を書く)。
    pub fn flush_all(&mut self) {
        let (out, err, mut writer) = self.writer_parts();
        err.flush(&mut writer, 2);
        out.flush(&mut writer, 1);
    }
}

/// 道具の書き込みの結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ToolWrite {
    Done,
    /// 書き込みが失敗した(番号)。
    Failed(i32),
    /// 道具がその信号で終わった。
    Signal(i32),
}

/// 道具の 1 回の書き込み(全部書けるか失敗するまで)。
pub fn write_piece(writer: &mut Writer<'_>, fd: i32, data: &[u8]) -> (usize, bool) {
    let mut done = 0usize;
    while done < data.len() {
        match writer.io.write(fd, data.get(done..).unwrap_or_default()) {
            Ok(0) => continue,
            Ok(n) => done += n,
            Err(error) => {
                *writer.errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                return (done, false);
            }
        }
    }
    (done, true)
}
