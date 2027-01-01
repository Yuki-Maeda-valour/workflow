//! 旧 bash の実行時の再現: 組み込みの `echo`・`printf` の書き出しと失敗、ERR の罠、EXIT の罠
//! (`cleanup_tmp`)、TERM・INT・HUP の罠(`on_signal`)、起動しない道具の文の書き出し。
//!
//! - 命令の区切り(組み込みの命令の後・道具に当たる処理の後)で `checkpoint` を呼び、罠の信号を
//!   受けていれば `on_signal` を行う(bash の `run_pending_traps` と同じ位置)。
//! - 失敗した命令は、罠の信号を先に確かめてから、errexit の働く所なら ERR の罠へ進む。
use super::owner::Stopped;
use super::sites::{self, Site};
use super::stdio::{Io, Stream, Writer};
use dev_workflow_platform::implement_guard as os;

/// bash の文の先頭に出す、旧版の呼出名(2026-11-11 17:58・21:35 の決定の固定名)。
pub const SCRIPT_NAME: &[u8] = b"implement-guard.sh";

/// 旧版のサブコマンド。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sub {
    Take,
    ConfigCheck,
    Compare,
    TaskmdDiff,
    RestoreTaskmd,
    Cleanup,
}

impl Sub {
    pub fn name(self) -> &'static [u8] {
        match self {
            Self::Take => b"take",
            Self::ConfigCheck => b"config-check",
            Self::Compare => b"compare",
            Self::TaskmdDiff => b"taskmd-diff",
            Self::RestoreTaskmd => b"restore-taskmd",
            Self::Cleanup => b"cleanup",
        }
    }
}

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

/// 差し込み点(`cfg(test)` のときだけ働く)。
#[cfg(test)]
pub type Hook = Box<dyn FnMut(&str) -> Option<i32>>;

/// 差し込み点が返す値のうち、罠の信号を 1 つ後の区切りで確かめさせる印(単体テストだけ)。
/// `-(DEFER + 信号)` を返すと、道具の直後の区切りでは確かめず、次の区切りで罠が動く(決定の表の
/// 「旧 bash の信号」の 2 通りのうち「次の組み込みの命令の後」を作る)。
#[cfg(test)]
pub const DEFER: i32 = 64;

/// 旧 bash の状態。
pub struct Shell {
    pub io: Box<dyn Io>,
    out: Stream,
    err: Stream,
    /// bash の `errno`(最後に失敗した書き込みの番号)。
    pub errno: i32,
    /// `SUB`(`on_signal` が restore-taskmd かどうかを見る)。
    pub sub: Option<Sub>,
    /// `WORK`(EXIT の罠と `on_signal` が消す)。
    pub work: Option<Vec<u8>>,
    /// EXIT の罠が残っているか(`trap - EXIT` で外れる)。
    exit_trap: bool,
    /// 直前の道具が失敗し、その ERR の罠がまだ走っていないか(`on_signal` の文が変わる)。
    pub tool_failed: bool,
    /// 上限つきの読み取りの、まだ回収していない git。
    pub writer: Option<i32>,
    /// 罠を置いた信号(起動時に無視されていた信号には置けない)。
    pub trapped: [bool; 3],
    /// 終わりの信号のうち、処理を置いたもの(bash の `initialize_terminating_signals`)。
    pub terminating: Vec<i32>,
    /// 起動時に引き継いだ TERM・INT・HUP の扱い(`trap -` で戻す先)。
    pub inherited: [os::Disposition; 3],
    /// 起動時に引き継いだ `SIGPIPE`・`SIGXFSZ` の扱い(使い方の `sed` が受け継ぐ)。
    pub pipe: os::Disposition,
    pub file_size: os::Disposition,
    /// `restore-taskmd` の `TOUCHED_STATE`(旧版は常に none)。
    pub touched_state: Vec<u8>,
    /// 受け継いだ環境の `RESTORE_TEMP_STATE`(`restore_fail` の `TEMP=` に出る)。
    pub restore_temp_state: Option<Vec<u8>>,
    /// プロセスの信号の扱いを変えるか(単体テストでは変えない)。
    pub real_signals: bool,
    /// S3I-B: take の後始末の状態(`NEW_STATE`・`TAKE_DONE`・`NEW_MARK`・`NEW_MARK_ID`)。
    pub take: TakeCleanup,
    #[cfg(test)]
    pub hook: Option<Hook>,
    /// 罠の信号を確かめた区切りの種類(単体テストだけ。`builtin`・`tool`・`other`)。
    #[cfg(test)]
    pub signal_boundary: Option<&'static str>,
    #[cfg(test)]
    boundary: &'static str,
}

impl Shell {
    pub fn new(io: Box<dyn Io>) -> Self {
        Self {
            io,
            out: Stream::default(),
            err: Stream::default(),
            errno: 0,
            sub: None,
            work: None,
            exit_trap: true,
            tool_failed: false,
            writer: None,
            trapped: [false; 3],
            terminating: Vec::new(),
            inherited: [os::Disposition::Default; 3],
            pipe: os::Disposition::Default,
            file_size: os::Disposition::Default,
            touched_state: b"none".to_vec(),
            restore_temp_state: None,
            real_signals: true,
            take: TakeCleanup::default(),
            #[cfg(test)]
            hook: None,
            #[cfg(test)]
            signal_boundary: None,
            #[cfg(test)]
            boundary: "other",
        }
    }

    // ---- 差し込み点 ----

    /// 差し込み点。検査では、その場所で信号を受けたことにするか、OS の失敗の番号を返す。
    pub fn point(&mut self, name: &str) -> Option<i32> {
        #[cfg(test)]
        if let Some(hook) = self.hook.as_mut() {
            return hook(name);
        }
        let _ = name;
        None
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

    /// bash の組み込みの誤りの文(`builtin_error`): `implement-guard.sh: line <行>: <命令>: <文>`。
    fn builtin_error(&mut self, line: u32, command: &[u8], text: &[u8]) {
        let mut message = SCRIPT_NAME.to_vec();
        message.extend_from_slice(format!(": line {line}: ").as_bytes());
        if !command.is_empty() {
            message.extend_from_slice(command);
            message.extend_from_slice(b": ");
        }
        message.extend_from_slice(text);
        message.push(b'\n');
        let (_, err, mut writer) = self.writer_parts();
        err.vfprintf(&mut writer, 2, &message);
    }

    /// 前景の子が信号で終わったときの bash の知らせ(`notify_of_job_status` と `print_pipeline`。基準の容器で
    /// 測った)。SIGINT と SIGPIPE は出さない。SIGTERM と、罠を置けた信号(HUP。起動時に無視されていれば置けない)
    /// は語だけの 1 行、ほかは行番号・番号・文・命令の字面。
    pub fn job_notice(&mut self, notice: super::sites::Notice, killed: super::git::Killed) {
        if let Some(text) = self.job_text(notice, killed) {
            self.raw_stderr_line(text.strip_suffix(b"\n").unwrap_or(&text));
        }
    }

    /// 知らせの文(改行つき)。出さない信号なら `None`。
    pub fn job_text(
        &self,
        notice: super::sites::Notice,
        killed: super::git::Killed,
    ) -> Option<Vec<u8>> {
        if [os::SIGINT, os::SIGPIPE].contains(&killed.signal) {
            return None;
        }
        let description = super::strsignal(killed.signal);
        let trapped = os::TRAP_SIGNALS
            .iter()
            .zip(self.trapped)
            .any(|(signal, installed)| *signal == killed.signal && installed)
            && notice != super::sites::NOTICE_EFFECTIVE;
        if trapped || killed.signal == os::SIGTERM {
            return Some(format!("{description}\n").into_bytes());
        }
        let core = if killed.core { "(core dumped) " } else { "" };
        let mut out = SCRIPT_NAME.to_vec();
        out.extend_from_slice(
            format!(
                ": line {}: {:5} {description:<24}{core}{}\n",
                notice.line, killed.pid, notice.command
            )
            .as_bytes(),
        );
        Some(out)
    }

    /// 作業ファイルを読むループ(`while read … done <ファイル`)の失敗の文。開けなければ bash のリダイレクトの文、
    /// 途中で読めなければ `read` の文。
    pub fn loop_notice(&mut self, site: super::sites::Loop, path: &[u8], data: &super::meta::Data) {
        use super::meta::Data;
        match data {
            Data::Open(errno) => self.redirect_error(site.open, path, *errno),
            Data::Read(_, Some(errno)) => super::meta::read_error(self, site.read, *errno),
            Data::Read(_, None) => {}
        }
    }

    /// `$(cat ファイル)` の失敗の文(旧版は stderr を捨てない)。
    pub fn cat_notice(&mut self, path: &[u8], errno: i32) {
        self.tool_error(b"cat", &super::text::quotef(path), Some(errno));
    }

    /// `rm -f -- <パス>` の失敗の文(無いパスでは出さない)。フォルダは、Mac の `unlink` の番号でも同じ文にする。
    pub fn rm_notice(&mut self, path: &[u8], errno: i32) {
        if [os::errno::ENOENT, os::errno::ENOTDIR].contains(&errno) {
            return;
        }
        let folder = super::paths::is_dir(path) && !super::paths::is_link(path);
        let errno = if folder { os::errno::EISDIR } else { errno };
        let text = [b"cannot remove ".as_slice(), &super::text::quoteaf(path)].concat();
        self.tool_error(b"rm", &text, Some(errno));
    }

    /// 旧版が stderr を捨てない `stat -c %s`・`stat -Lc %s` の失敗の文。
    pub fn stat_notice(&mut self, path: &[u8], errno: i32) {
        let text = [b"cannot statx ".as_slice(), &super::text::quoteaf(path)].concat();
        self.tool_error(b"stat", &text, Some(errno));
    }

    /// `sort … >"$out"` の失敗の文(基準の容器の coreutils 9.4 で測った)。開けなければ bash、書けなければ
    /// `sort` の 2 行。
    pub fn sort_notice(&mut self, path: &[u8], fail: super::untracked::SortFail) {
        use super::untracked::SortFail;
        let (stage, errno) = match fail {
            SortFail::Open(errno) => {
                self.redirect_error(super::sites::UNTRACKED_SORT.line, path, errno);
                return;
            }
            SortFail::Write(errno) => ("write", errno),
            SortFail::Flush(errno) => ("fflush", errno),
        };
        let text = format!("{stage} failed: 'standard output'");
        self.tool_error(b"sort", text.as_bytes(), Some(errno));
        self.tool_error(b"sort", b"write error", None);
    }

    /// `sha256sum <ファイル` の失敗の文(旧版が stderr を捨てない所)。開けなければ bash、読めなければ `sha256sum`。
    pub fn sha256_notice(&mut self, path: &[u8], fail: super::state::ShaFail) {
        use super::state::ShaFail;
        match fail {
            ShaFail::Open(errno) => {
                self.redirect_error(super::sites::SHA256_FILE.line, path, errno);
            }
            ShaFail::Read(errno) => {
                self.tool_error(b"sha256sum", b"-", Some(errno));
            }
        }
    }

    /// `sh_wrerror`: `write error: <strerror(errno)>`。
    fn write_error(&mut self, line: u32, command: &[u8]) {
        let mut text = b"write error: ".to_vec();
        text.extend_from_slice(super::strerror(self.errno).as_bytes());
        self.builtin_error(line, command, &text);
    }

    /// bash のリダイレクトの失敗の文: `implement-guard.sh: line <行>: <パス>: <strerror>`。
    pub fn redirect_error(&mut self, line: u32, path: &[u8], errno: i32) {
        let mut text = path.to_vec();
        text.extend_from_slice(b": ");
        text.extend_from_slice(super::strerror(errno).as_bytes());
        self.builtin_error(line, b"", &text);
    }

    /// 組み込みの命令の誤りの文(`read` の読み取りの誤りなど)。
    pub fn redirect_error_text(&mut self, line: u32, command: &[u8], text: &[u8]) {
        self.builtin_error(line, command, text);
    }

    /// `printf -v` の診断(`implement-guard.sh: line <行>: printf: <文>`。文は改行で終わる)。
    pub fn printf_note(&mut self, line: u32, text: &[u8]) {
        let body = text.strip_suffix(b"\n").unwrap_or(text);
        self.builtin_error(line, b"printf", body);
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
        let (_, err, mut writer) = self.writer_parts();
        err.vfprintf(&mut writer, 2, &message);
    }

    /// 起動しない道具の文(道具の stderr は bash の fd 2。GNU の `error` と同じく、名前・本文・
    /// `: <strerror>`・改行の 4 回に分けて書く)。
    /// 道具が書き込みで信号を受けて終わったら、その番号を返す。
    pub fn tool_error(&mut self, tool: &[u8], text: &[u8], errno: Option<i32>) -> Option<i32> {
        let mut pieces: Vec<Vec<u8>> = Vec::new();
        let mut head = tool.to_vec();
        head.extend_from_slice(b": ");
        pieces.push(head);
        pieces.push(text.to_vec());
        if let Some(errno) = errno {
            let mut tail = b": ".to_vec();
            tail.extend_from_slice(super::strerror(errno).as_bytes());
            pieces.push(tail);
        }
        pieces.push(b"\n".to_vec());
        // 道具は別のプロセスなので、bash の errno は変えない。
        let mut ignored = 0;
        let mut writer = Writer {
            io: self.io.as_mut(),
            errno: &mut ignored,
        };
        for piece in pieces {
            let (_, ok) = write_piece(&mut writer, 2, &piece);
            if !ok {
                break;
            }
        }
        self.child_died()
    }

    /// 組み込みの `echo "<文>"`(`fd` は 1 か、`>&2` なら 2)。成否を返す(罠と ERR は呼ばない)。
    /// 終わりの信号は bash の `QUIT` と同じ所で確かめる。
    pub fn echo_raw(&mut self, site: Site, fd: i32, text: &[u8]) -> Flow<bool> {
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

    /// 組み込みの `printf`。書式は、そのまま出す部分と `%s` の引数の並び。
    fn printf_raw(&mut self, site: Site, parts: &[Part<'_>]) -> Flow<bool> {
        for part in parts {
            match part {
                Part::Text(text) => {
                    for &ch in text.iter() {
                        {
                            let (out, _, mut writer) = self.writer_parts();
                            out.putc(&mut writer, 1, ch);
                        }
                        // PC: putchar の後の QUIT。
                        self.quit()?;
                    }
                }
                Part::Arg(value) => {
                    let failed = {
                        let (out, _, mut writer) = self.writer_parts();
                        out.clear_error();
                        out.vfprintf(&mut writer, 1, value);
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
                out.flush(&mut writer, 1);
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

    /// `echo "<文>" >&2` の 1 命令。errexit の働く所で失敗すれば ERR の罠へ進む。
    pub fn echo_err(&mut self, site: Site, text: &[u8]) -> Flow<bool> {
        let ok = self.echo_raw(site, 2, text)?;
        self.after(site, ok, 1)
    }

    /// `printf …` の 1 命令(stdout)。
    pub fn printf(&mut self, site: Site, parts: &[Part<'_>]) -> Flow<bool> {
        let ok = self.printf_raw(site, parts)?;
        self.after(site, ok, 1)
    }

    /// 命令の後: 罠の信号を確かめ、失敗なら ERR の罠へ進む(働かない所では失敗を返す)。
    pub fn after(&mut self, site: Site, ok: bool, status: i32) -> Flow<bool> {
        #[cfg(test)]
        {
            self.boundary = "builtin";
        }
        self.checkpoint()?;
        if !ok && site.errexit {
            return Err(self.err_trap(status, site.err_line));
        }
        Ok(ok)
    }

    /// bash の `QUIT`(終わりの信号を受けていれば、EXIT の罠を走らせてその信号で終わる)。
    pub fn quit(&mut self) -> Flow<()> {
        let pending = os::pending_traps();
        let Some(&signal) = self
            .terminating
            .iter()
            .find(|&&signal| pending & (1u32 << signal) != 0)
        else {
            return Ok(());
        };
        // termsig_handler: EXIT の罠を走らせてから、その信号で終わる。
        os::clear_trap(signal);
        if self.exit_trap {
            self.exit_trap = false;
            // ERR の罠がまだ外れていないので、`rm` の失敗で文が出る(終わり方は信号のまま)。
            if let Err(Stopped::Failed(line)) = self.cleanup_tmp() {
                self.err_echo(1, line);
            }
        }
        self.flush_all();
        if self.real_signals {
            os::die_by_signal(signal);
        }
        Err(Exit::Signal(signal))
    }

    /// 道具(子のプロセス)の書き込みで終わりの信号を受けたか。道具は起動時の扱いを受け継ぐので、
    /// 既定なら道具がその信号で終わる(bash は終わらない)。記録を消して、道具が終わったかを返す。
    pub fn child_died(&mut self) -> Option<i32> {
        let pending = os::pending_traps();
        let mut died = None;
        for &signal in &[os::SIGPIPE, os::SIGXFSZ] {
            if pending & (1u32 << signal) != 0 {
                os::clear_trap(signal);
                if self.terminating.contains(&signal) && died.is_none() {
                    died = Some(signal);
                }
            }
        }
        died
    }

    /// 命令の区切り(`run_pending_traps`)。
    pub fn checkpoint(&mut self) -> Flow<()> {
        self.quit()?;
        if self.trap_pending() {
            #[cfg(test)]
            {
                self.signal_boundary = Some(self.boundary);
            }
            return Err(self.on_signal());
        }
        #[cfg(test)]
        {
            self.boundary = "other";
        }
        Ok(())
    }

    /// 道具に当たる処理の後の区切り。検査では、その場所で信号を受けたことにできる。
    pub fn tool_point(&mut self, name: &str) -> Flow<()> {
        if let Some(signal) = self.point(name)
            && signal < 0
        {
            #[cfg(test)]
            if -signal > DEFER {
                // 道具の直後の区切りでは確かめない(罠は次の区切りで動く)。
                os::simulate_trap(-signal - DEFER);
                return Ok(());
            }
            os::simulate_trap(-signal);
        }
        #[cfg(test)]
        {
            self.boundary = "tool";
        }
        self.checkpoint()
    }

    /// リダイレクトの付いた関数の中で、前景の子を待っている間に罠の信号を受けたとき。bash は、関数から戻る前
    /// (リダイレクトを戻す前)に罠を動かすので、罠と後始末の文は、画面ではなく `file`(`None` は `/dev/null`)へ入る。
    /// 受けていなければ何もしない。受けていれば、次の区切りで必ず終わるので、戻さない。
    pub fn divert_errors(&mut self, file: Option<&[u8]>) {
        if !self.trap_waiting() {
            return;
        }
        self.replace_errors(
            file.and_then(|path| os::open_redirect(path, os::Redirect::Append).ok()),
        );
    }

    /// `2>/dev/null` の中で終わるとき。後始末の文も捨てる。戻さない。
    pub fn discard_errors(&mut self) {
        self.replace_errors(None);
    }

    fn replace_errors(&mut self, to: Option<std::os::fd::OwnedFd>) {
        let inner = std::mem::replace(&mut self.io, Box::new(super::stdio::RealIo));
        self.io = Box::new(super::stdio::Diverted { inner, to });
    }

    /// 処理を置いた信号(子の中で既定へ戻す)。
    pub fn handled_signals(&self) -> Vec<i32> {
        let mut out = self.terminating.clone();
        for (signal, trapped) in os::TRAP_SIGNALS.iter().zip(self.trapped.iter()) {
            if *trapped {
                out.push(*signal);
            }
        }
        out
    }

    /// 罠の信号を受けているか(組み込みの `wait` がすぐ戻るか)。
    pub fn trap_waiting(&self) -> bool {
        self.trap_pending() || os::pending_traps() & self.terminating_bits() != 0
    }

    fn terminating_bits(&self) -> u32 {
        self.terminating
            .iter()
            .filter(|s| (0..32).contains(*s))
            .fold(0u32, |bits, s| bits | (1u32 << s))
    }

    /// 組み込みの echo(罠と ERR を呼ばない。成否を返す)。take の後始末の NOTE が使う。
    pub fn echo_err_raw(&mut self, site: Site, text: &[u8]) -> Flow<bool> {
        self.echo_raw(site, 2, text)
    }

    fn trap_pending(&self) -> bool {
        let pending = os::pending_traps();
        os::TRAP_SIGNALS
            .iter()
            .zip(self.trapped.iter())
            .any(|(&signal, &trapped)| trapped && pending & (1u32 << signal) != 0)
    }

    // ---- 罠 ----

    /// ERR の罠: `echo "ERROR [internal] 予期しない失敗(終了コード $ec・行 $LINENO)" >&2; exit 20`。
    /// 罠の中の echo が失敗すれば、罠の中の errexit で終了値 1。
    /// コマンド置換の子で動いた ERR の罠の文だけを出す(子は exit 20 で終わり、親は続く)。子の書き込みの
    /// 失敗は親に効かない。
    pub fn err_echo(&mut self, status: i32, line: u32) {
        let text = format!("ERROR [internal] 予期しない失敗(終了コード {status}・行 {line})");
        let _ = self.echo_raw(sites::ERR_TRAP_ECHO, 2, text.as_bytes());
    }

    /// 裏で動く子(プロセス置換)の ERR の罠の文。別のプロセスの書き込みなので、失敗も SIGPIPE・SIGXFSZ も親に
    /// 効かない。
    pub fn child_err_echo(&mut self, status: i32, line: u32) {
        let text = format!("ERROR [internal] 予期しない失敗(終了コード {status}・行 {line})\n");
        let mut ignored = 0;
        let mut writer = Writer {
            io: self.io.as_mut(),
            errno: &mut ignored,
        };
        let _ = write_piece(&mut writer, 2, text.as_bytes());
        let _ = self.child_died();
    }

    pub fn err_trap(&mut self, status: i32, line: u32) -> Exit {
        let text = format!("ERROR [internal] 予期しない失敗(終了コード {status}・行 {line})");
        match self.echo_raw(sites::ERR_TRAP_ECHO, 2, text.as_bytes()) {
            Ok(true) => self.exit(20),
            Ok(false) => self.exit(1),
            Err(exit) => exit,
        }
    }

    /// `exit <値>`。EXIT の罠(`cleanup_tmp`)が残っていれば走らせる。
    pub fn exit(&mut self, code: u8) -> Exit {
        if self.exit_trap {
            self.exit_trap = false;
            let has_work = self.work.as_ref().is_some_and(|work| !work.is_empty());
            let cleaned = self.cleanup_tmp();
            // EXIT の罠の `rm -rf -- "$WORK"` は前面の道具なので、bash は終わった後に罠の信号を確かめる
            // (受けていれば on_signal で終了値 20)。take は owner::cleanup_tmp の中で段ごとに確かめる。
            if self.sub != Some(Sub::Take)
                && has_work
                && let Err(exit) = self.tool_point("rm-work")
            {
                return exit;
            }
            match cleaned {
                Ok(()) => {}
                Err(Stopped::Exit(exit)) => return exit,
                // `rm` の失敗は、罠の中の errexit で終了値 1(基準の容器で測った)。
                Err(Stopped::Failed(_)) => return Exit::Code(1),
            }
        }
        Exit::Code(code)
    }

    /// `trap - ERR; exit <値>`(errexit の後始末だけ。EXIT の罠は走る)。
    pub fn finish(&mut self, code: u8) -> Exit {
        self.exit(code)
    }

    /// `cleanup_tmp` :299-313(take のほかは `WORK` だけを持つ)。
    fn cleanup_tmp(&mut self) -> Result<(), Stopped> {
        // 上限つきの読み取りの途中で終わる道。旧版は git が終わってから罠を動かす。ここでは、もう読まない出力なので、
        // 止めて待ってから消す(FIFO を開く前の git は読み手が来ないと終わらず、後で `.work` に物を作りうる)。
        if let Some(writer) = self.writer.take() {
            let _ = os::send_signal(writer, os::SIGKILL);
            let _ = super::git::wait_foreground(writer);
        }
        if self.sub == Some(Sub::Take) {
            return super::owner::cleanup_tmp(self);
        }
        match self.work.clone() {
            Some(work) if !work.is_empty() && !super::cleanup::remove_tree(self, &work) => {
                Err(Stopped::Failed(sites::CLEANUP_TMP_RM.err_line))
            }
            _ => Ok(()),
        }
    }

    /// `on_signal` :315-321。
    pub fn on_signal(&mut self) -> Exit {
        let restore = self.sub == Some(Sub::RestoreTaskmd);
        if restore {
            if self.real_signals {
                for signal in os::TRAP_SIGNALS {
                    let _ = os::set_disposition(signal, os::Disposition::Ignore);
                }
            }
            self.trapped = [false; 3];
        }
        // 失敗した道具を待つ間に TERM・HUP を受けると、bash は ERR の罠を始めてから、その中でこの罠を走らせる
        // (INT は、ERR の罠より前に走る。基準の容器で測った)。ERR の罠の中なので、下の失敗で ERR の文は出ない。
        let in_err_trap = self.tool_failed && os::pending_traps() & (1u32 << os::SIGINT) == 0;
        // 罠の中は、ほかの罠の信号を確かめない(bash は走っている罠の中で同じ罠を走らせない)。
        os::clear_traps();
        match self.cleanup_tmp() {
            Ok(()) => {}
            // 後始末の中でもう一度受けた信号の罠で終わった。EXIT の罠がまだ外れていなければ走る。
            Err(Stopped::Exit(Exit::Code(code))) => return self.exit(code),
            Err(Stopped::Exit(exit)) => return exit,
            Err(Stopped::Failed(line)) => {
                // `rm` の失敗(基準の容器で測った): EXIT の罠の中で受けた信号なら、罠の中の errexit で終了値 1。
                // bash 5.2 は、このとき自分の内部の文を 1 行出す(行の番号は 1)。
                // まだ終わりへ進んでいなければ、ERR の罠の文を出し、exit 20 の EXIT の罠がもう一度消す。
                if !self.exit_trap {
                    let text = b"pop_var_context: head of shell_variables not a function context";
                    self.builtin_error(1, b"", text);
                    return Exit::Code(1);
                }
                if in_err_trap {
                    return self.exit(1);
                }
                return self.err_trap(1, line);
            }
        }
        if restore {
            let touched = self.touched_state.clone();
            let ok = self.printf_raw(
                sites::ON_SIGNAL_PRINTF,
                &[
                    Part::Text(b"RESTORED=no\nTOUCHED="),
                    Part::Arg(&touched),
                    Part::Text(b"\nTEMP=none\nREASON=interrupted\n"),
                ],
            );
            match ok {
                Ok(true) => {}
                Ok(false) => return self.err_trap(1, sites::ON_SIGNAL_PRINTF.err_line),
                Err(exit) => return exit,
            }
        }
        self.exit_trap = false;
        Exit::Code(20)
    }

    /// TERM・INT・HUP の罠を置く(起動時に無視されていた信号には置けない)。その前に、EXIT の罠を
    /// 置いた bash と同じく、起動時に無視されていない終わりの信号に処理を置く。
    pub fn install_traps(&mut self) {
        for signal in os::TERMINATING_SIGNALS {
            let inherited = os::disposition(signal).unwrap_or(os::Disposition::Default);
            if inherited != os::Disposition::Ignore && os::install_trap(signal).is_ok() {
                self.terminating.push(signal);
            }
        }
        for (index, signal) in os::TRAP_SIGNALS.iter().enumerate() {
            let inherited = os::disposition(*signal).unwrap_or(os::Disposition::Default);
            if let Some(slot) = self.inherited.get_mut(index) {
                *slot = inherited;
            }
            let installed =
                inherited != os::Disposition::Ignore && os::install_trap(*signal).is_ok();
            if let Some(slot) = self.trapped.get_mut(index) {
                *slot = installed;
            }
        }
    }

    /// `trap - EXIT ERR TERM INT HUP`(exec の前)。TERM・INT・HUP を起動時の扱いへ戻す。
    pub fn reset_traps(&mut self) {
        self.exit_trap = false;
        for signal in std::mem::take(&mut self.terminating) {
            let _ = os::set_disposition(signal, os::Disposition::Default);
            os::clear_trap(signal);
        }
        for (index, signal) in os::TRAP_SIGNALS.iter().enumerate() {
            let inherited = self
                .inherited
                .get(index)
                .copied()
                .unwrap_or(os::Disposition::Default);
            let _ = os::set_disposition(*signal, inherited);
        }
        self.trapped = [false; 3];
    }

    /// stdout の溜めた物を書く(bash がリダイレクトの前に行う `fflush (stdout)`)。
    pub fn flush_stdout(&mut self) {
        let (out, _, mut writer) = self.writer_parts();
        out.flush(&mut writer, 1);
    }

    /// stderr の溜めた物を書く。
    pub fn flush_stderr(&mut self) {
        let (_, err, mut writer) = self.writer_parts();
        err.flush(&mut writer, 2);
    }

    /// 道具(`cat`)が fd 1 へ 1 回で書く。書けなければ道具の文(`<道具>: write error: …`)。
    pub fn raw_write_stdout(&mut self, tool: &[u8], data: &[u8]) {
        let mut errno = 0;
        let failed = {
            let mut writer = Writer {
                io: self.io.as_mut(),
                errno: &mut errno,
            };
            let (_, ok) = write_piece(&mut writer, 1, data);
            !ok
        };
        if failed {
            self.tool_error(tool, b"write error", Some(errno));
        }
    }

    /// 終わる時の stdio の書き出し(glibc の `exit` は stderr、stdout の順に溜めた物を書く)。
    pub fn flush_all(&mut self) {
        let (out, err, mut writer) = self.writer_parts();
        err.flush(&mut writer, 2);
        out.flush(&mut writer, 1);
    }
}

/// S3I-B: take の後始末に要る値。
#[derive(Clone, Debug, Default)]
pub struct TakeCleanup {
    /// `NEW_STATE`(take が作成中の記録)。
    pub new_state: Vec<u8>,
    /// `TAKE_DONE`。
    pub done: bool,
    /// `NEW_MARK`・`NEW_MARK_ID`(link の前に控える)。
    pub new_mark: Vec<u8>,
    pub new_mark_id: Vec<u8>,
    /// 罠で終わるときに、親が終わった後で出る文(`hooks_listing` のプロセス置換の子が、閉じた読み口へ書いて
    /// SIGPIPE で終わり、受け継いだ ERR の罠で出す文。空なら出さない)。
    pub orphan_err: Vec<u8>,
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

/// `printf` の書式の部品。
pub enum Part<'a> {
    /// 書式の中の字面(1 文字ずつ `putchar`)。
    Text(&'a [u8]),
    /// `%s` の引数。
    Arg(&'a [u8]),
}
