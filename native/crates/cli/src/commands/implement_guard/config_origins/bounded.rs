//! 上限つきの読み取り(`bounded_config_stdout` :1672-1717・`bounded_config_parse` :1649-1660・
//! `bounded_effective_origins` :1661-1671)。旧版の手順を同じ順で行う。
//!
//! - FIFO は `mkfifo`(2) で同じ名前の形(`.work/config-stream-<CONFIG_PARSE_SEQ>-<pid>`)に作る。書き手は
//!   裏のサブシェルと同じ形で起動し、子が書き口を `O_WRONLY|O_CREAT|O_TRUNC` で開く。親は読み口を開いて
//!   fd 6 へ移す(`exec 6<"$fifo"`。呼出元の fd 6 は、旧版と同じく以後の子へ渡らない)。
//! - `dd` と `stat` は起動しない。`dd bs=<bs> count=<count>` に当たる読み取りは、`count` 回の `read`
//!   (短い読み取りも 1 回に数える)か EOF まで。その間に罠の信号を受けても、読み取りが終わってから
//!   罠を動かす(`dd` は別のプロセスで、bash は前景の `dd` を待つ)。書き手の回収(組み込みの `wait`)の
//!   間に受けたら、すぐ罠を動かす。
//! - 読み取りは `select` で待ってから読み、終わりを 1 度読んだらもう読まない(`os::FifoReader`)。旧版の `dd` の
//!   ように `read` の中で待つと、macOS では書き手が閉じたことを受け取れずに止まることがある(#589)。
//! - `$out` と `-over` はディスクに書く。通常の経路では書き手へ信号を送らない。
use super::super::git::{Form, Launch, Out};
use super::super::shell::Flow;
use super::super::sites;
use super::super::take::{GIT_PRE, Take, argv, fault};
use super::super::text::quoteaf;
use dev_workflow_platform::implement_guard as os;
use std::ffi::OsStr;
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

/// 書き手の起動の形。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    Selector,
    Isolated,
    Effective,
}

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// bash が子へ渡す `PATH` の値(`PATH="$PATH"`)。
fn path_value(take: &Take<'_>) -> Vec<u8> {
    take.runner.path_value.clone()
}

impl Take<'_> {
    /// 隔離 parser の環境(`isolated_config_git` :781-789)。
    pub fn isolated_env(&self) -> Vec<(&'static str, Vec<u8>)> {
        let mut set: Vec<(&'static str, Vec<u8>)> =
            vec![("PATH", path_value(self)), ("LC_ALL", b"C".to_vec())];
        if let Some(home) = &self.context.places.home {
            set.push(("HOME", home.clone()));
        }
        let parse_cwd = self.config.parse_cwd.clone();
        set.extend([
            ("GIT_CONFIG_NOSYSTEM", b"1".to_vec()),
            ("GIT_CONFIG_GLOBAL", b"/dev/null".to_vec()),
            ("GIT_CONFIG_SYSTEM", b"/dev/null".to_vec()),
            ("GIT_CONFIG_COUNT", b"0".to_vec()),
            ("GIT_DIR", [parse_cwd.as_slice(), b"/repo.git"].concat()),
            ("GIT_NO_LAZY_FETCH", b"1".to_vec()),
            ("GIT_TERMINAL_PROMPT", b"0".to_vec()),
        ]);
        set
    }

    /// 隔離 parser の argv(`git "${GIT_PRE[@]}" -C "$CONFIG_PARSE_CWD" "$@"`)。
    pub fn isolated_args(&self, rest: &[Vec<u8>]) -> Vec<Vec<u8>> {
        let mut args = argv(&[GIT_PRE, &[b"-C"]]);
        args.push(self.config.parse_cwd.clone());
        args.extend(rest.iter().cloned());
        args
    }

    /// selector の環境(`selector_git_raw` :1002-1008)。
    pub fn selector_env(&self) -> Vec<(&'static str, Vec<u8>)> {
        let work = self.shell.work.clone().unwrap_or_default();
        let private = self.config.select.private.clone();
        vec![
            ("PATH", path_value(self)),
            ("LC_ALL", b"C".to_vec()),
            ("HOME", [work.as_slice(), b"/selector-home"].concat()),
            ("GIT_CONFIG_NOSYSTEM", b"1".to_vec()),
            ("GIT_CONFIG_SYSTEM", b"/dev/null".to_vec()),
            ("GIT_CONFIG_GLOBAL", b"/dev/null".to_vec()),
            ("GIT_CONFIG_COUNT", b"0".to_vec()),
            ("GIT_DIR", private.clone()),
            ("GIT_COMMON_DIR", private.clone()),
            ("GIT_INDEX_FILE", [private.as_slice(), b"/index"].concat()),
            ("GIT_OBJECT_DIRECTORY", self.config.select.objects.clone()),
            (
                "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                self.config.select.alternates.clone(),
            ),
            ("GIT_NO_LAZY_FETCH", b"1".to_vec()),
            ("GIT_TERMINAL_PROMPT", b"0".to_vec()),
            ("GIT_OPTIONAL_LOCKS", b"0".to_vec()),
        ]
    }

    /// selector の argv(`git "${GIT_PRE[@]}" -C "${CTX_WT[$SELECT_CURRENT]}" "$@"`)。
    pub fn selector_args(&self, rest: &[Vec<u8>]) -> Vec<Vec<u8>> {
        let mut args = argv(&[GIT_PRE, &[b"-C"]]);
        let wt = self
            .config
            .ctx
            .list
            .get(self.config.select.current)
            .map(|c| c.wt.clone())
            .unwrap_or_default();
        args.push(wt);
        args.extend(rest.iter().cloned());
        args
    }

    fn rm_f(&mut self, files: &[&[u8]], label: &str) -> Flow<()> {
        for file in files {
            match std::fs::remove_file(path(file)) {
                Ok(()) => {}
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => {
                    let mut text = b"cannot remove ".to_vec();
                    text.extend_from_slice(&quoteaf(file));
                    let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                    if self.shell.tool_error(b"rm", &text, Some(errno)).is_some() {
                        break;
                    }
                }
            }
        }
        self.shell.tool_point(label)
    }

    /// `bounded_config_stdout`。戻り値は旧版の `return` の値。
    pub fn bounded_stdout(
        &mut self,
        out: &[u8],
        limit: u64,
        mode: Mode,
        rest: Vec<Vec<u8>>,
    ) -> Flow<i32> {
        // local out="$1" limit="$2" mode="$3" fifo probe writer writer_rc=0 rc=0 before after chunk bs count
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local_set("limit", limit.to_string());
        self.vars.local_set(
            "mode",
            match mode {
                Mode::Selector => "selector",
                Mode::Isolated => "isolated",
                Mode::Effective => "effective",
            },
        );
        self.vars.local(&["fifo", "probe", "writer"]);
        self.vars.local_set("writer_rc", "0");
        self.vars.local_set("rc", "0");
        self.vars
            .local(&["before", "after", "chunk", "bs", "count"]);
        let result = self.bounded_stdout_body(out, limit, mode, rest);
        self.vars.leave();
        result
    }

    fn bounded_stdout_body(
        &mut self,
        out: &[u8],
        limit: u64,
        mode: Mode,
        rest: Vec<Vec<u8>>,
    ) -> Flow<i32> {
        self.g.bounded_size = None;
        self.set("BOUNDED_SIZE", b"");
        let work = self.shell.work.clone().unwrap_or_default();
        let pid = std::process::id();
        // 作業フォルダの字面は非 UTF-8 でも、そのままのバイト列にする。
        let mut fifo = work.clone();
        fifo.extend_from_slice(
            format!("/config-stream-{}-{pid}", self.config.parse_seq).as_bytes(),
        );
        let probe = [fifo.as_slice(), b"-over"].concat();
        self.set("fifo", &fifo);
        self.set("probe", &probe);
        self.parent_fork(sites::BOUNDED_TRUNCATE.line - 1);
        self.rm_f(&[&fifo, &probe], "rm-fifo")?;
        self.parent_fork(sites::BOUNDED_TRUNCATE.line - 1);
        let made = match fault(self.shell, "fail:mkfifo") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::make_fifo(&fifo, 0o666),
        };
        if let Err(error) = made {
            let mut text = b"cannot create fifo ".to_vec();
            text.extend_from_slice(&quoteaf(&fifo));
            let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
            self.shell.tool_error(b"mkfifo", &text, Some(errno));
            self.shell.tool_point("mkfifo")?;
            return Ok(125);
        }
        self.shell.tool_point("mkfifo")?;
        // : >"$out"
        let truncated = match fault(self.shell, "fail:open:bounded-out") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::open_redirect(out, os::Redirect::Write).map(drop),
        };
        if let Err(error) = truncated {
            let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
            self.shell
                .redirect_error(sites::BOUNDED_TRUNCATE.line, out, errno);
            self.parent_fork(sites::BOUNDED_TRUNCATE.line);
            self.rm_f(&[&fifo], "rm-fifo")?;
            return Ok(125);
        }
        self.shell.checkpoint()?;
        // 書き手(裏のサブシェル)。
        let (line, form, args) = match mode {
            Mode::Selector => (
                sites::BOUNDED_SELECTOR.line,
                Form::EnvClear {
                    set: self.selector_env(),
                },
                self.selector_args(&rest),
            ),
            Mode::Isolated => (
                sites::BOUNDED_ISOLATED.line,
                Form::EnvClear {
                    set: self.isolated_env(),
                },
                self.isolated_args(&rest),
            ),
            Mode::Effective => {
                let mut args = argv(&[GIT_PRE, &[b"-C"]]);
                args.push(self.g.top.clone());
                args.extend(rest);
                (sites::BOUNDED_EFFECTIVE.line, Form::Subshell, args)
            }
        };
        let mut launch = Launch::new(line, form, b"git", args);
        launch.stdout = Out::Fifo(fifo.clone());
        launch.stderr = Out::DevNull;
        launch.fork_line = match mode {
            Mode::Selector => 1003,
            Mode::Isolated => 785,
            Mode::Effective => sites::BOUNDED_EFFECTIVE.line,
        };
        // 書き手を起動できなければ、FIFO を開かずにここで終わる(開くと書き手を待ち続ける)。作った FIFO と保存先は、
        // EXIT の罠が .work ごと消す(旧版と同じ)。
        let done = self.launch(&launch, "bounded-writer")?;
        let writer = done.pid;
        self.shell.writer = writer;
        if let Some(pid) = writer {
            self.set("writer", pid.to_string());
        }
        self.shell.checkpoint()?;
        // exec 6<"$fifo"
        let opened = loop {
            let result = match fault(self.shell, "fail:open:bounded-fifo") {
                Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
                None => os::open_read(&fifo),
            };
            match result {
                Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => {
                    // bash の redir_open: QUIT と run_pending_traps の後に開き直す。
                    self.shell.checkpoint()?;
                    continue;
                }
                other => break other,
            }
        };
        // bash の `exec 6<`: 開いた fd が 6 なら移さず閉じない(close-on-exec は外す)。違えば 6 へ移して閉じる。
        let reader = match opened.and_then(|fd| os::install_fd(fd, 6)) {
            Ok(()) => {
                self.fd6_replaced = true;
                6
            }
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                self.shell
                    .redirect_error(sites::BOUNDED_OPEN.line, &fifo, errno);
                if let Some(pid) = writer {
                    let _ = os::send_signal(pid, libc_sigterm());
                    self.shell.checkpoint()?;
                    if super::super::git::wait_builtin(self.shell, pid).is_none() {
                        self.shell.checkpoint()?;
                    } else {
                        self.shell.writer = None;
                    }
                }
                self.parent_fork(sites::BOUNDED_OPEN.line);
                self.rm_f(&[&fifo, &probe], "rm-fifo")?;
                return Ok(125);
            }
        };
        let mut source = os::FifoReader::new(reader);
        let mut rc = 0;
        let before = match self.stat_size(out, "bounded-before")? {
            Some(size) => Some(size),
            None => {
                rc = 125;
                None
            }
        };
        let mut before = before.unwrap_or(0);
        if rc == 0 {
            self.set_num("before", before);
        }
        while rc == 0 {
            if before >= limit {
                self.g.bounded_size = Some(before);
                self.set_num("BOUNDED_SIZE", before);
                break;
            }
            let chunk = limit - before;
            self.set_num("chunk", chunk);
            let (bs, count) = if chunk >= 65536 {
                (65536u64, chunk / 65536)
            } else {
                (chunk, 1)
            };
            self.set_num("bs", bs);
            self.set_num("count", count);
            if !self.dd(&mut source, out, true, bs, count, "dd-read")? {
                rc = 125;
                break;
            }
            let Some(after) = self.stat_size(out, "bounded-after")? else {
                rc = 125;
                break;
            };
            self.set_num("after", after);
            if after > limit {
                rc = 125;
                break;
            }
            if after <= before {
                self.g.bounded_size = Some(after);
                self.set_num("BOUNDED_SIZE", after);
                break;
            }
            before = after;
            self.set_num("before", before);
        }
        if rc == 0 && !self.dd(&mut source, &probe, false, 1, 1, "dd-probe")? {
            rc = 125;
        }
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        // exec 6<&-
        os::close_raw(6);
        self.shell.checkpoint()?;
        // 検査の差し込み点(git を待つ直前)。
        self.shell.point("fail:bounded-wait");
        let writer_rc = match writer {
            Some(pid) => match super::super::git::wait_builtin(self.shell, pid) {
                Some((code, killed)) => {
                    self.shell.writer = None;
                    if let (Mode::Effective, Some(killed)) = (mode, killed) {
                        self.shell.job_notice(sites::NOTICE_EFFECTIVE, killed);
                    }
                    code
                }
                None => {
                    // 組み込みの wait の間に罠の信号: すぐ罠を動かす。
                    self.shell.checkpoint()?;
                    0
                }
            },
            None => done.status,
        };
        self.shell.checkpoint()?;
        self.set("writer_rc", writer_rc.to_string());
        if rc == 0 {
            rc = writer_rc;
            self.set("rc", rc.to_string());
        }
        if rc == 0 && self.has_bytes(&probe) {
            rc = 125;
            self.set("rc", "125");
        }
        self.parent_fork(1715);
        self.rm_f(&[&fifo, &probe], "rm-fifo")?;
        Ok(rc)
    }

    /// `dd bs=<bs> count=<count> <&6 >>"$out"`(`append`)か `>"$probe"`。読み取りの失敗・書き込みの失敗・
    /// 開けない失敗は偽(`dd` の文は `2>/dev/null` なので出さない。開けない文は bash の文)。
    fn dd(
        &mut self,
        source: &mut os::FifoReader,
        target: &[u8],
        append: bool,
        bs: u64,
        count: u64,
        label: &str,
    ) -> Flow<bool> {
        let kind = if append {
            os::Redirect::Append
        } else {
            os::Redirect::Write
        };
        let line = if append {
            sites::BOUNDED_DD.line
        } else {
            sites::BOUNDED_PROBE.line
        };
        self.parent_fork(line);
        let file = match fault(self.shell, &format!("fail:open:{label}")) {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::open_redirect(target, kind),
        };
        let file = match file {
            Ok(file) => file,
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                self.shell.redirect_error(line, target, errno);
                self.shell.checkpoint()?;
                return Ok(false);
            }
        };
        let injected = fault(self.shell, &format!("fail:{label}"));
        let mut ok = injected.is_none();
        let size = usize::try_from(bs).unwrap_or(65536);
        let mut buffer = vec![0u8; size.max(1)];
        let mut done = 0u64;
        while ok && done < count {
            let n = match source.read_once(&mut buffer) {
                Ok(n) => n,
                Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => continue,
                Err(_) => {
                    ok = false;
                    break;
                }
            };
            if n == 0 {
                break;
            }
            let mut written = 0usize;
            while written < n {
                match os::write_once(file.as_fd(), buffer.get(written..n).unwrap_or_default()) {
                    Ok(m) => written += m,
                    Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => continue,
                    Err(_) => {
                        ok = false;
                        break;
                    }
                }
            }
            done += 1;
        }
        drop(file);
        self.shell.tool_point(label)?;
        Ok(ok)
    }

    /// `bounded_config_parse`(隔離 parser)。
    pub fn bounded_config_parse(&mut self, out: &[u8], rest: Vec<Vec<u8>>) -> Flow<i32> {
        // local out="$1" remaining size rc=0
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local(&["remaining", "size"]);
        self.vars.local_set("rc", "0");
        let result = self.bounded_parse_body(out, rest, Mode::Isolated, false);
        self.vars.leave();
        result
    }

    /// `bounded_effective_origins`(実効の出典の一覧)。
    pub fn bounded_effective(&mut self, out: &[u8]) -> Flow<i32> {
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local(&["remaining", "size"]);
        self.vars.local_set("rc", "0");
        let rest: Vec<Vec<u8>> = [
            &b"config"[..],
            b"--null",
            b"--show-origin",
            b"--name-only",
            b"--includes",
            b"--list",
        ]
        .iter()
        .map(|a| a.to_vec())
        .collect();
        let result = self.bounded_parse_body(out, rest, Mode::Effective, true);
        self.vars.leave();
        result
    }

    fn bounded_parse_body(
        &mut self,
        out: &[u8],
        rest: Vec<Vec<u8>>,
        mode: Mode,
        reserve: bool,
    ) -> Flow<i32> {
        if reserve {
            let ok = self.config.budget.reserve_git(1);
            self.sync_budget();
            if !ok {
                return Ok(125);
            }
        }
        let remaining = super::budget::CONFIG_LIMIT.saturating_sub(self.config.budget.parse_bytes);
        let remaining_signed =
            super::budget::CONFIG_LIMIT as i128 - self.config.budget.parse_bytes as i128;
        self.set("remaining", remaining_signed.to_string());
        if remaining_signed <= 0 {
            return Ok(125);
        }
        if !reserve {
            self.g.git_used = true;
            self.set("GIT_USED", "1");
        }
        let mut rc = self.bounded_stdout(out, remaining, mode, rest)?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        let size = match self.g.bounded_size {
            Some(size) => size,
            None => match self.stat_size(out, "bounded-size")? {
                Some(size) => size,
                None => return Ok(125),
            },
        };
        self.set_num("size", size);
        if size > remaining {
            return Ok(125);
        }
        self.config.budget.parse_bytes += size;
        let bytes = self.config.budget.parse_bytes;
        self.set_num("CONFIG_PARSE_BYTES", bytes);
        if rc == 0 {
            rc = 0;
        }
        Ok(rc)
    }

    /// 予算の大域の変数を子の環境の値に写す。
    pub fn sync_budget(&mut self) {
        let budget = &mut self.config.budget;
        let (sat, cost) = (budget.sat.take(), budget.generated_cost.take());
        let read = std::mem::take(&mut budget.read_set).then_some(budget.read_bytes);
        if let Some(read) = read {
            self.set_num("CONFIG_READ_BYTES", read);
        }
        if let Some(sat) = sat {
            self.vars.touch(&["a", "b", "cap"]);
            self.set_num("SAT", sat);
        }
        if let Some(cost) = cost {
            self.vars.touch(&["g", "d", "n", "total"]);
            self.set_num("GENERATED_COST", cost);
        }
    }
}

fn libc_sigterm() -> i32 {
    os::SIGTERM
}
