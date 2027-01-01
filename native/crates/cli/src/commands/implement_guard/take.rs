//! S3I-B: `cmd_take` :2610-2740(Task 2.2・2.6・2.7)。
//!
//! 旧版の順のまま書く。git と退避の cp だけを起動し(決定 Q1)、ほかの道具(`mktemp`・`chmod`・`mkdir`・
//! `stat`・sha256 の道具・`realpath`・`readlink`・`rm` など)は Rust の中で行う。旧版の地点で見える文
//! (道具の文と ERR の行)は Rust が作る。道具の地点では `tool_point` で罠の信号を確かめる。
//!
//! 子の環境に出る旧版の変数(呼出元が同じ名前を export したとき)は、代入の所で `Vars` に写す
//! (追加の決定 4)。
use super::Context;
use super::config_origins::State as ConfigState;
use super::config_origins::assoc::Assoc;
use super::git::{self, Done, Form, Launch, Out, Runner};
use super::paths;
use super::shell::{Exit, Flow, Part, Shell, Sub};
use super::sites::{self, Site};
use super::state;
use super::text::{needs_quote, path_field};
use super::vars::Vars;
use dev_workflow_platform::implement_guard as os;
use std::collections::HashSet;
use std::ffi::OsStr;
use std::os::fd::{AsRawFd, OwnedFd};
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

/// `MAX_ENTRIES`・`MAX_BYTES`(§12-2)。
pub const MAX_ENTRIES: u64 = 2000;
pub const MAX_BYTES: u64 = 209_715_200;
/// `REVIEWS_DIR`。
pub const REVIEWS_DIR: &[u8] = b".claude/reviews";

/// 旧版の安全用のオプション(`GIT_PRE` :227-234)。
pub const GIT_PRE: &[&[u8]] = &[
    b"--no-pager",
    b"--no-replace-objects",
    b"-c",
    b"core.quotePath=false",
    b"-c",
    b"core.fsmonitor=",
    b"-c",
    b"core.hooksPath=/dev/null",
    b"-c",
    b"core.ignoreCase=false",
    b"-c",
    b"core.splitIndex=false",
];
/// `GIT_PRE_HOOKS` :237。
pub const GIT_PRE_HOOKS: &[&[u8]] = &[
    b"--no-pager",
    b"--no-replace-objects",
    b"-c",
    b"core.quotePath=false",
    b"-c",
    b"core.fsmonitor=",
    b"-c",
    b"core.ignoreCase=false",
    b"-c",
    b"core.splitIndex=false",
];
/// `DIFF_CFG` :239-242。
pub const DIFF_CFG: &[&[u8]] = &[
    b"-c",
    b"diff.autoRefreshIndex=false",
    b"-c",
    b"core.ignoreStat=false",
];

/// argv を作る(バイト列の部品をつなぐ)。
pub fn argv(parts: &[&[&[u8]]]) -> Vec<Vec<u8>> {
    let mut out = Vec::new();
    for group in parts {
        for item in *group {
            out.push(item.to_vec());
        }
    }
    out
}

/// `collect_git`・`build_row` の `how`(take の記録を作るか、compare で取り直すか)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum How {
    Take,
    Compare,
}

impl How {
    pub fn name(self) -> &'static str {
        match self {
            Self::Take => "take",
            Self::Compare => "compare",
        }
    }
}

/// take の旧版の大域の変数(子の環境に出す値は `vars` にも写す)。
#[derive(Default)]
pub struct Globals {
    pub top: Vec<u8>,
    pub cwd_phys: Vec<u8>,
    pub excl: Vec<u8>,
    pub excl_tmp: Vec<u8>,
    pub excl_tmpdir: Vec<u8>,
    pub state_base: Vec<u8>,
    pub state_tried: Vec<u8>,
    pub taskmd_sel: Vec<u8>,
    pub taskmd_real: Vec<u8>,
    pub taskmd_kind: Vec<u8>,
    pub taskmd_rel: Vec<u8>,
    pub taskmd_sel_rel: Vec<u8>,
    /// `OWNER_MARK`(yes なら true)。
    pub owner_mark: bool,
    pub owner_skip: Vec<u8>,
    pub owner_common: Vec<u8>,
    pub owner_taskdir: Vec<u8>,
    pub owner_tmpdir: Vec<u8>,
    pub owner_top_id: Vec<u8>,
    pub owner_common_id: Vec<u8>,
    pub owner_taskdir_id: Vec<u8>,
    /// `TOP_ENV`(親のリポジトリの組)と `GUARD_ENV`(直近に作った組)。
    pub top_env: Vec<dev_workflow_core::git_env::Pair>,
    pub guard_env: Vec<dev_workflow_core::git_env::Pair>,
    pub collect_err: Vec<u8>,
    pub collect_unmerged: bool,
    pub config_origin_err: Vec<u8>,
    pub config_unknown_origin: Vec<u8>,
    pub config_xcode_selected: Vec<u8>,
    pub row_kind: Vec<u8>,
    pub row_mode: Vec<u8>,
    pub row_val: Vec<u8>,
    pub made_dir: Option<Assoc<()>>,
    /// `CAP`・`RP`・`SP_DIR`・`SP_BASE`・`NREST`・`UNQ`。
    pub cap: Vec<u8>,
    pub rp: Vec<u8>,
    pub sp_dir: Vec<u8>,
    pub sp_base: Vec<u8>,
    pub nrest: Vec<u8>,
    /// `BOUNDED_SIZE`(空なら `None`)。
    pub bounded_size: Option<u64>,
    pub git_used: bool,
    /// `ORIGIN_CHANGED`(S3I-C)。
    pub origin_changed: Vec<u8>,
    /// `CHANGES`(`CHANGE=…` の行。改行なし)。
    pub changes: Vec<Vec<u8>>,
    pub fs_hooks_changed: bool,
    pub fs_config_changed: bool,
    /// `WT_CHANGED`・`META_CHANGED`(S3I-C2)。
    pub wt_changed: bool,
    pub meta_changed: bool,
    /// `REPORTED`(未追跡として報告したパスの欄。鍵の先頭の `:` は付けない)。
    pub reported: HashSet<Vec<u8>>,
}

/// take の実行の状態。
pub struct Take<'a> {
    pub shell: &'a mut Shell,
    pub context: &'a Context,
    pub runner: Runner,
    pub vars: Vars,
    pub g: Globals,
    pub config: ConfigState,
    /// 呼出元の fd 6 を `exec 6<` で置き換えたか(以後の子へは渡らない)。
    pub fd6_replaced: bool,
    /// 走っているループのリダイレクト(`done 3<…`。(子の番号, 親の fd, 位置))。その間の子へ渡す。
    pub loop_fds: Vec<(i32, i32, u64)>,
    /// `fs_meta_lines` の行をメモリに取る間の書き先(S3I-C)。
    pub meta_sink: Option<Vec<u8>>,
    /// 起動の指定に `fork_line` が無いときの行(関数の中で起動する所。0 なら指定の `line`)。
    pub function_line: u32,
}

/// 実行物の差し込み点の結果(検査の故障の番号)。
pub fn fault(shell: &mut Shell, name: &str) -> Option<i32> {
    shell.point(name).filter(|e| *e > 0)
}

impl<'a> Take<'a> {
    // ---- 変数 ----

    /// 親が外の命令を起動する所(bash が export の配列を作り直す地点)。
    pub fn parent_fork(&mut self, line: u32) {
        self.vars.fork_at(line);
    }

    /// 旧版の代入(子の環境に出る名前なら写す)。
    pub fn set(&mut self, name: &str, value: impl AsRef<[u8]>) {
        self.vars.set(name, value);
    }

    pub fn set_num(&mut self, name: &str, value: u64) {
        self.vars.set(name, value.to_string());
    }

    // ---- 起動 ----

    /// 1 回の起動。罠の信号は、子が終わった後(前景)に呼び出し側が `tool_point` で確かめる。
    pub fn launch(&mut self, launch: &Launch, label: &str) -> Flow<Done> {
        let point = format!("fail:open:{label}");
        let injected = fault(self.shell, &point);
        let mut fault_once = move |_: &[u8]| injected;
        let mut launch_copy = Launch {
            line: launch.line,
            form: launch.form.clone(),
            program: launch.program,
            args: launch.args.clone(),
            temp: launch.temp.clone(),
            stdin: launch.stdin.clone(),
            stdout: launch.stdout.clone(),
            stderr: launch.stderr.clone(),
            extra: launch.extra.clone(),
            notice: launch.notice,
            deadline: launch.deadline,
            restore_line: launch.restore_line,
            fork_line: if launch.fork_line == 0 {
                self.function_line
            } else {
                launch.fork_line
            },
        };
        launch_copy.extra.extend(self.loop_fds.iter().copied());
        if let Some(status) = fault(self.shell, &format!("fail:git:{label}")) {
            // 検査: 子の終了値を差し替える(gitfail のモックと同じ形)。
            let _ = &mut launch_copy;
            return Ok(Done {
                status,
                ..Done::default()
            });
        }
        if matches!(&launch.form, git::Form::EnvUnset { pairs: Some(pairs), .. } if pairs.is_empty())
            && launch.deadline.is_none()
        {
            // 組が無いまま、状態を集める git を起動しない(`guard_git`・`context_real_git` の `return 125`)。
            return Ok(Done {
                status: 125,
                ..Done::default()
            });
        }
        let in_subshell = matches!(
            launch.form,
            git::Form::EnvUnset {
                in_subshell: true,
                ..
            }
        );
        let last = self.runner.last_pid;
        let done = git::run(
            self.shell,
            &mut self.runner,
            &mut self.vars,
            &launch_copy,
            &mut fault_once,
            &format!("fail:fork:{label}"),
        );
        if done.fork_failed.is_some() {
            // bash は `fork` に失敗すると、文を出してスクリプトを終える(EXIT の罠は動く)。旧版は最初の git の前に
            // 前景の子を起動済みなので、`wait_for` の行を常に出す。番号は待った子の物で、直前の子とは限らない。
            // こちらは、直前に作った子があるときだけ、その番号で出す(最初の git の失敗では出ない)。
            // `fork` の失敗は 2026-11-12 00:42 の決定で比較の前提の外。ここは、止まらずに終わることだけを守る。
            if let Some(pid) = last {
                let text = format!("wait_for: No record of process {pid}");
                self.shell.redirect_error_text(299, b"", text.as_bytes());
            }
            return Err(self.shell.exit(254));
        }
        if let (true, Out::File(path), Some(killed)) = (
            launch.guarded() && !in_subshell,
            &launch.stderr,
            done.killed,
        ) {
            // 関数の中の前景の子なので、bash の知らせは関数のリダイレクトの先へ入る。
            if let Some(text) = self.shell.job_text(sites::NOTICE_GUARD_GIT, killed)
                && let Ok(file) = dev_workflow_platform::implement_guard::open_redirect(
                    path,
                    os::Redirect::Append,
                )
            {
                use std::os::fd::AsFd;
                let _ = dev_workflow_platform::implement_guard::write_once(file.as_fd(), &text);
            }
        } else if let (Some(notice), Some(killed)) = (launch.notice, done.killed) {
            // bash は、待ち終わってすぐ(次の命令と罠より前に)出す。
            self.shell.job_notice(notice, killed);
        }
        if launch.guarded() && !in_subshell {
            match &launch.stderr {
                Out::File(path) => self.shell.divert_errors(Some(path)),
                Out::DevNull => self.shell.divert_errors(None),
                _ => {}
            }
        }
        Ok(done)
    }

    /// コマンド置換の出力に NUL があったときの bash の警告。
    pub fn nul_warning(&mut self, line: u32) {
        self.shell.redirect_error_text(
            line,
            b"",
            b"warning: command substitution: ignored null byte in input",
        );
    }

    /// `capture_path git …`(`out="$("$@" 2>/dev/null; printf 'r%s' "$?")"`)。`CAP` に stdout の末尾の改行
    /// 1 個を落とした物を入れ、終了値を返す。
    pub fn capture_path(&mut self, line: u32, args: Vec<Vec<u8>>, label: &str) -> Flow<i32> {
        self.capture_form(line, Form::Substitution, args, label)
    }

    /// `capture_path` の、起動の形を渡す版(`capture_path guard_git …`)。
    pub fn capture_form(
        &mut self,
        line: u32,
        form: Form,
        args: Vec<Vec<u8>>,
        label: &str,
    ) -> Flow<i32> {
        let mut launch = Launch::new(line, form, b"git", args);
        launch.stdout = Out::Capture;
        launch.stderr = Out::DevNull;
        // local out rc
        self.vars.enter();
        self.vars.local(&["out", "rc"]);
        // `"$@" 2>/dev/null` は capture_path の :503 で動く。
        launch.fork_line = 503;
        if launch.guarded() {
            self.parent_fork(503);
            launch.fork_line = sites::GUARD_GIT.line;
        }
        let done = self.launch(&launch, label)?;
        let (output, had_nul) = git::drop_nul(&done.stdout);
        if had_nul {
            self.nul_warning(503);
        }
        self.shell.tool_point(&format!("git:{label}"))?;
        // `out` と `rc` への代入は、関数を出るときに消える(残るのは作り直しの印だけ)。
        self.vars.leave();
        let cap = git::strip_one_newline(output);
        self.g.cap.clone_from(&cap);
        self.set("CAP", &cap);
        Ok(done.status)
    }

    /// `x="$(git … 2>/dev/null)"`(コマンド置換。末尾の改行を全部落とし、NUL を落として警告)。
    pub fn substitution(
        &mut self,
        line: u32,
        form: Form,
        args: Vec<Vec<u8>>,
        stderr: Out,
        temp: Vec<(&'static str, Vec<u8>)>,
        label: &str,
    ) -> Flow<(i32, Vec<u8>)> {
        let mut launch = Launch::new(line, form, b"git", args);
        launch.stdout = Out::Capture;
        launch.stderr = stderr;
        launch.temp = temp;
        if launch.guarded() && self.function_line == 0 {
            // 親はこの行で fork し、子の中の関数が git を起動する。
            self.parent_fork(line);
            launch.fork_line = sites::GUARD_GIT.line;
        }
        let done = self.launch(&launch, label)?;
        let (value, had_nul) = git::substitution(&done.stdout);
        if had_nul {
            self.nul_warning(line);
        }
        self.shell.tool_point(&format!("git:{label}"))?;
        Ok((done.status, value))
    }

    /// 前景の起動(stdout と stderr の向きを渡す)。
    pub fn foreground(&mut self, launch: Launch, label: &str) -> Flow<i32> {
        let done = self.launch(&launch, label)?;
        self.shell.tool_point(&format!("git:{label}"))?;
        Ok(done.status)
    }

    /// git の argv(`GIT_PRE` を前に付ける)。
    pub fn git_args(&self, pre: &[&[u8]], rest: &[&[u8]]) -> Vec<Vec<u8>> {
        argv(&[pre, rest])
    }

    // ---- 道具の地点 ----

    /// `capture_path` で道具か関数を動かした後の `CAP`。
    fn captured(&mut self, cap: &[u8]) {
        self.vars.enter();
        self.vars.local(&["out", "rc"]);
        self.parent_fork(503);
        self.vars.leave();
        self.g.cap = cap.to_vec();
        self.set("CAP", cap);
    }

    /// `abs_existing_dir` :521-531(realpath → readlink -f → cd -P)。`RP` に入れる。
    pub fn abs_existing_dir(&mut self, path: &[u8]) -> Flow<bool> {
        self.g.rp.clear();
        self.set("RP", b"");
        let found = paths::realpath(path).filter(|p| !p.is_empty());
        self.shell.tool_point("realpath")?;
        self.captured(found.as_deref().unwrap_or_default());
        if let Some(found) = found {
            self.g.rp.clone_from(&found);
            self.set("RP", &found);
            return Ok(true);
        }
        // readlink -f(全部の要素が在ること)。realpath が失敗した値では、これも失敗する。
        self.captured(b"");
        self.shell.tool_point("readlink-f")?;
        let found = paths::phys_dir(path);
        self.captured(found.as_deref().unwrap_or_default());
        if let Some(found) = found {
            self.g.rp.clone_from(&found);
            self.set("RP", &found);
            return Ok(true);
        }
        Ok(false)
    }

    /// `real_path` :532-541(realpath → readlink -f)。
    pub fn real_path(&mut self, path: &[u8]) -> Flow<bool> {
        self.g.rp.clear();
        self.set("RP", b"");
        let found = paths::realpath(path).filter(|p| !p.is_empty());
        self.shell.tool_point("realpath")?;
        self.captured(found.as_deref().unwrap_or_default());
        if let Some(found) = found {
            self.g.rp.clone_from(&found);
            self.set("RP", &found);
            return Ok(true);
        }
        self.captured(b"");
        self.shell.tool_point("readlink-f")?;
        Ok(false)
    }

    /// `real_dir` :553(`capture_path pwd_of`)。
    pub fn real_dir(&mut self, path: &[u8]) -> Option<Vec<u8>> {
        let found = paths::phys_dir(path);
        self.captured(found.as_deref().unwrap_or_default());
        if let Some(found) = &found {
            self.g.rp.clone_from(found);
            self.set("RP", found);
        }
        found
    }

    /// `read_link` :542-550。
    pub fn read_link(&mut self, path: &[u8]) -> Flow<Option<Vec<u8>>> {
        self.g.rp.clear();
        self.set("RP", b"");
        let link = match fault(self.shell, "fail:readlink") {
            Some(_) => None,
            None => std::fs::read_link(Path::new(OsStr::from_bytes(path)))
                .ok()
                .map(|p| p.as_os_str().as_bytes().to_vec()),
        };
        self.shell.tool_point("readlink")?;
        self.parent_fork(545);
        self.vars.touch(&["lnk"]);
        if let Some(link) = &link {
            self.g.rp.clone_from(link);
            self.set("RP", link);
        }
        Ok(link)
    }

    /// `split_path` :511-517(`SP_DIR`・`SP_BASE`)。
    pub fn split_path(&mut self, path: &[u8]) -> (Vec<u8>, Vec<u8>) {
        let (dir, base) = split_path_bash(path);
        self.g.sp_dir.clone_from(&dir);
        self.g.sp_base.clone_from(&base);
        self.set("SP_DIR", &dir);
        self.set("SP_BASE", &base);
        (dir, base)
    }

    /// `stat_identity` :696-702(`stat -c '%d:%i'`。リンクを辿らない)。
    pub fn stat_identity(&mut self, path: &[u8], label: &str) -> Flow<Option<Vec<u8>>> {
        let id = match fault(self.shell, &format!("fail:stat:{label}")) {
            Some(_) => None,
            None => paths::identity(path).map(|(d, i)| format!("{d}:{i}").into_bytes()),
        };
        self.shell.tool_point(&format!("stat-identity:{label}"))?;
        Ok(id)
    }

    /// `sha256_file`(sha256 の道具。読めなければ `None`)。
    pub fn sha256_file(&mut self, path: &[u8], label: &str) -> Flow<Option<Vec<u8>>> {
        let digest = match fault(self.shell, &format!("fail:sha256:{label}")) {
            Some(_) => None,
            None => state::file_sha256(path).map(String::into_bytes),
        };
        self.shell.tool_point(&format!("sha256:{label}"))?;
        Ok(digest)
    }

    /// 作業ファイルを読むループの入力。読めなければ `Shell::loop_notice` の文を出し、読めた所までを返す。
    pub fn loop_input(&mut self, site: sites::Loop, file: &[u8]) -> Vec<u8> {
        use super::meta::Data;
        let data = super::meta::read_data(file, None);
        self.shell.loop_notice(site, file, &data);
        match data {
            Data::Read(data, _) => data,
            Data::Open(_) => Vec::new(),
        }
    }

    /// `sha256_file`(旧版が stderr を捨てない所)。失敗の文は、開けなければ bash(:386)、読めなければ `sha256sum`
    /// が出す。
    pub fn sha256_file_loud(&mut self, path: &[u8], label: &str) -> Flow<Option<Vec<u8>>> {
        let digest = match fault(self.shell, &format!("fail:sha256:{label}")) {
            Some(_) => None,
            None => {
                let read = match fault(self.shell, &format!("fail:sha256-open:{label}")) {
                    Some(errno) => Err(state::ShaFail::Open(errno)),
                    None => state::file_sha256_detail(path),
                };
                match read {
                    Ok(hex) => Some(hex.into_bytes()),
                    Err(fail) => {
                        self.shell.sha256_notice(path, fail);
                        None
                    }
                }
            }
        };
        self.shell.tool_point(&format!("sha256:{label}"))?;
        Ok(digest)
    }

    /// `stat_mode`(`stat -c %a`。リンクを辿らない)。
    pub fn stat_mode(&mut self, path: &[u8], label: &str) -> Flow<Option<Vec<u8>>> {
        let mode = match fault(self.shell, &format!("fail:stat:{label}")) {
            Some(_) => None,
            None => paths::mode_text(path).ok(),
        };
        self.shell.tool_point(&format!("stat-mode:{label}"))?;
        Ok(mode)
    }

    /// `config_target_size`(旧版が stderr を捨てない所)。
    pub fn target_size_loud(&mut self, path: &[u8]) -> Option<u64> {
        super::config_origins::budget::target_size_detail(path)
            .map_err(|errno| self.shell.stat_notice(path, errno))
            .ok()
    }

    /// `[ -s <作業ファイル> ]`(リンクの先を見る)。
    pub fn has_bytes(&self, path: &[u8]) -> bool {
        super::config_origins::budget::target_size(path).is_some_and(|size| size > 0)
    }

    /// `stat_size`(`stat -c %s`)。旧版が stderr を捨てる所で使う。
    pub fn stat_size(&mut self, path: &[u8], label: &str) -> Flow<Option<u64>> {
        Ok(self.stat_size_detail(path, label)?.ok())
    }

    /// 旧版が stderr を捨てない所の `stat_size`(失敗の文も出す)。
    pub fn stat_size_loud(&mut self, path: &[u8], label: &str) -> Flow<Option<u64>> {
        let size = self.stat_size_detail(path, label)?;
        if let Err(Some(errno)) = size {
            self.shell.stat_notice(path, errno);
        }
        Ok(size.ok())
    }

    fn stat_size_detail(&mut self, path: &[u8], label: &str) -> Flow<Result<u64, Option<i32>>> {
        let size = match fault(self.shell, &format!("fail:stat:{label}")) {
            Some(_) => Err(None),
            None => paths::size_of(path).map_err(Some),
        };
        self.shell.tool_point(&format!("stat-size:{label}"))?;
        Ok(size)
    }

    // ---- bash のリダイレクト(fd 1 を本当に差し替える) ----

    /// `{ … } ><パス>`・`… >><パス>`。開けなければ、bash の文(`line <行>`)を出して `Ok(false)`。
    /// 開けたら fd 1 を差し替えて `body` を走らせ、元へ戻す。
    pub fn with_stdout(
        &mut self,
        line: u32,
        path: &[u8],
        append: bool,
        label: &str,
        body: &mut dyn FnMut(&mut Take<'a>) -> Flow<bool>,
    ) -> Flow<Option<bool>> {
        let kind = if append {
            os::Redirect::Append
        } else {
            os::Redirect::Write
        };
        let opened = match fault(self.shell, &format!("fail:open:{label}")) {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::open_redirect(path, kind),
        };
        let file = match opened {
            Ok(file) => file,
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                self.shell.redirect_error(line, path, errno);
                return Ok(None);
            }
        };
        self.shell.flush_stdout();
        let saved = os::save_fd(1).ok().flatten();
        // 開いた fd が 1(呼出元が閉じていた)なら、移さず閉じない(bash のリダイレクトと同じ)。
        let _ = os::install_fd(file, 1);
        let result = body(self);
        self.shell.flush_stdout();
        match &saved {
            Some(saved) => {
                let _ = os::dup_onto(saved.as_raw_fd(), 1);
            }
            None => os::close_raw(1),
        }
        drop(saved);
        result.map(Some)
    }

    /// `printf` の 1 命令(今の fd 1 へ。`if`・`||` の中は ERR を呼ばない)。
    pub fn printf(&mut self, site: Site, parts: &[Part<'_>]) -> Flow<bool> {
        self.shell.printf(site, parts)
    }
}

/// `split_path` の規則(S3I-A の `paths::split_path` と同じ)。
pub fn split_path_bash(path: &[u8]) -> (Vec<u8>, Vec<u8>) {
    paths::split_path(path)
}

/// `degrade` :351-356(`echo "ERROR [<理由>] …" >&2; trap - ERR; exit 30`)。
pub fn degrade(shell: &mut Shell, reason: &str, text: &[u8]) -> Exit {
    let mut line = format!("ERROR [{reason}] ").into_bytes();
    line.extend_from_slice(text);
    match shell.echo_err(sites::DEGRADE_ECHO, &line) {
        Ok(_) => shell.finish(30),
        Err(exit) => exit,
    }
}

/// `fail_config_origin` :331-349。
pub fn fail_config_origin(shell: &mut Shell, reason: &[u8], unknown: &[u8]) -> Exit {
    let detail: Vec<u8> = match reason {
        b"unknown-file" => {
            let mut d = "保持候補に無い設定ファイルを Git が読む: ".as_bytes().to_vec();
            d.extend_from_slice(&path_field(unknown));
            d
        }
        b"unknown-kind" => {
            let mut d = "保持候補に無い種類の出典を Git が使う: ".as_bytes().to_vec();
            d.extend_from_slice(&path_field(unknown));
            d
        }
        b"apple-layout" => "Apple Git の追加の system 設定の場所を確定できない(git --man-path の値が /…/share/man の形でない)".as_bytes().to_vec(),
        b"system-var" => "Git が system 設定の場所を返さない(git var GIT_CONFIG_SYSTEM が失敗した)".as_bytes().to_vec(),
        _ => Vec::new(),
    };
    let run = |shell: &mut Shell| -> Flow<()> {
        let mut first = "ERROR [internal] 設定の出典を安全に収集・保存できない: "
            .as_bytes()
            .to_vec();
        first.extend_from_slice(&detail);
        shell.echo_err(sites::FAIL_CONFIG_ORIGIN_1, &first)?;
        shell.echo_err(sites::FAIL_CONFIG_ORIGIN_2, "NOTE: 選べる実行条件 1: その読み込み先が system 設定として読まれるなら、system 設定を外す影響を確かめたうえで、take から cleanup までを同じ GIT_CONFIG_NOSYSTEM=1 の環境で実行する".as_bytes())?;
        shell.echo_err(
            sites::FAIL_CONFIG_ORIGIN_3,
            "NOTE: 選べる実行条件 2: 設定の読み込み先をすべて保持候補にできる Git を PATH で選ぶ"
                .as_bytes(),
        )?;
        if reason == b"system-var" {
            shell.echo_err(sites::FAIL_CONFIG_ORIGIN_4, "NOTE: 選べる実行条件 3: /etc/gitconfig などの system 設定を読まなくてよいなら、take から cleanup までを同じ GIT_CONFIG_SYSTEM=/dev/null の環境で実行する".as_bytes())?;
        }
        Ok(())
    };
    match run(shell) {
        Ok(()) => shell.finish(20),
        Err(exit) => exit,
    }
}

/// `cmd_take` の本体。
pub fn run(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    shell.sub = Some(Sub::Take);
    Take::new(shell, context, Sub::Take).cmd_take()
}

impl<'a> Take<'a> {
    /// 起動から各サブコマンドの関数の手前までの状態(`config-check`・`compare` も使う。S3I-C)。
    pub fn new(shell: &'a mut Shell, context: &'a Context, sub: Sub) -> Self {
        let imported = super::childenv::imported(&context.startup.raw);
        let has_lineno = imported.iter().any(|(n, _)| n == b"LINENO");
        let mut vars = Vars::new(&imported, has_lineno);
        super::take_vars::initial(&mut vars, context, sub);
        let runner = Runner::new(&context.startup, context.path.as_deref());
        Take {
            shell,
            context,
            runner,
            vars,
            g: Globals::default(),
            config: ConfigState::default(),
            fd6_replaced: false,
            loop_fds: Vec::new(),
            meta_sink: None,
            function_line: 0,
        }
    }
}

impl Take<'_> {
    /// `resolve_tools` の代入。最初の fork は、間の `stat -c %a -- /`(:404)。
    pub fn assume_tools(&mut self) {
        #[cfg(not(target_os = "macos"))]
        let (sha, stat) = ("sha256sum", "gnu");
        #[cfg(target_os = "macos")]
        let (sha, stat) = ("shasum", "bsd");
        self.set("SHA_CMD", sha);
        self.parent_fork(404);
        self.set("STAT_FLAVOR", stat);
    }

    /// `resolve_tools`(道具を使わないので確かめない。値は基準の環境の値)と `init_excl`。
    pub fn resolve_tools_and_excl(&mut self) -> Flow<()> {
        self.assume_tools();
        super::prelude_tools(self.shell)?;
        self.resolve_self_dir();
        let excluded = state::init_excl(&self.context.places);
        self.g.excl_tmp = excluded.tmp.clone();
        self.g.excl_tmpdir = excluded.tmpdir.clone();
        self.set("EXCL_TMP", &excluded.tmp);
        self.set("EXCL_TMPDIR", &excluded.tmpdir);
        // real_dir は CAP(と成功なら RP)を残す。
        let _ = self.real_dir(b"/tmp");
        if let Some(tmpdir) = self.context.places.tmpdir.clone().filter(|t| !t.is_empty()) {
            let _ = self.real_dir(&tmpdir);
        }
        Ok(())
    }

    fn cmd_take(&mut self) -> Flow<()> {
        // local rc f sz n_ent=0 total=0 unreadable=0 t_kind t_sha t_mode pf man_sha snap_sha
        self.vars.enter();
        self.vars.local(&["rc", "f", "sz"]);
        self.vars.local_set("n_ent", "0");
        self.vars.local_set("total", "0");
        self.vars.local_set("unreadable", "0");
        self.vars
            .local(&["t_kind", "t_sha", "t_mode", "pf", "man_sha", "snap_sha"]);
        self.resolve_tools_and_excl()?;
        let cwd = self.context.args.cwd.clone();
        if !paths::is_dir(&cwd) {
            let mut text = "--cwd が存在しない: ".as_bytes().to_vec();
            text.extend_from_slice(&cwd);
            return Err(state::fail_usage(self.shell, &text));
        }
        // toplevel の自前解決。
        self.vars.local_set("top_raw", "");
        self.set("rc", "0");
        let args = self.git_args(GIT_PRE, &[b"-C", &cwd, b"rev-parse", b"--show-toplevel"]);
        let rc = self.capture_path(sites::TAKE_TOPLEVEL.line, args, "toplevel")?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        let top_raw = self.g.cap.clone();
        self.set("top_raw", &top_raw);
        if rc != 0 || top_raw.is_empty() {
            let mut text = "--cwd が git リポジトリの中でない: ".as_bytes().to_vec();
            text.extend_from_slice(&cwd);
            return Err(degrade(self.shell, "not-git", &text));
        }
        if !self.abs_existing_dir(&top_raw)? {
            let mut text = "toplevel の物理パスを解決できない: ".as_bytes().to_vec();
            text.extend_from_slice(&top_raw);
            return Err(degrade(self.shell, "not-git", &text));
        }
        self.g.top = self.g.rp.clone();
        let top = self.g.top.clone();
        self.set("TOP", &top);
        if !self.abs_existing_dir(&cwd)? {
            let mut text = "--cwd の物理パスを解決できない: ".as_bytes().to_vec();
            text.extend_from_slice(&cwd);
            return Err(degrade(self.shell, "not-git", &text));
        }
        self.g.cwd_phys = self.g.rp.clone();
        let cwd_phys = self.g.cwd_phys.clone();
        self.set("CWD_PHYS", &cwd_phys);
        let inside = cwd_phys == top
            || (cwd_phys.starts_with(&top) && cwd_phys.get(top.len()) == Some(&b'/'));
        if !inside {
            let mut text = "解決した toplevel が --cwd を含まない(toplevel: "
                .as_bytes()
                .to_vec();
            text.extend_from_slice(&top);
            text.extend_from_slice(" / --cwd: ".as_bytes());
            if cwd_phys.is_empty() {
                text.extend_from_slice("不明".as_bytes());
            } else {
                text.extend_from_slice(&cwd_phys);
            }
            text.extend_from_slice(")".as_bytes());
            return Err(degrade(self.shell, "not-git", &text));
        }
        self.g.excl = if cwd_phys == top {
            REVIEWS_DIR.to_vec()
        } else {
            let mut e = cwd_phys.get(top.len() + 1..).unwrap_or_default().to_vec();
            e.push(b'/');
            e.extend_from_slice(REVIEWS_DIR);
            e
        };
        let excl = self.g.excl.clone();
        self.set("EXCL", &excl);

        // 保護領域。
        self.resolve_state_base()?;
        self.prepare_owner_mark()?;
        self.make_state()?;
        self.write_owner_mark()?;

        // タスク MD の実体の確定。
        self.taskmd()?;
        self.taskmd_txt()?;

        // CDPATH= cd -P -- "$TOP"
        self.cd_top()?;

        // 設定の出典。
        let record = [
            self.shell.take.new_state.as_slice(),
            b"/snapshot/config-origins.txt",
        ]
        .concat();
        let collected = self.collect_config_origins(&record)?;
        if !collected {
            if !self.g.config_origin_err.is_empty() {
                let reason = self.g.config_origin_err.clone();
                let unknown = self.g.config_unknown_origin.clone();
                return Err(fail_config_origin(self.shell, &reason, &unknown));
            }
            return Err(state::fail_internal(
                self.shell,
                "設定の出典を安全に収集・保存できない".as_bytes(),
            ));
        }

        // ④ → ①②⑤。
        self.set("rc", "0");
        let snapshot = [self.shell.take.new_state.as_slice(), b"/snapshot"].concat();
        let ok = self.collect_git(&snapshot, How::Take)?;
        if !ok {
            self.set("rc", "1");
            let mut text = "スナップショットを取れない: ".as_bytes().to_vec();
            text.extend_from_slice(&self.g.collect_err);
            return Err(state::fail_internal(self.shell, &text));
        }
        if self.g.collect_unmerged {
            return Err(degrade(
                self.shell,
                "unmerged",
                "index がコンフリクト中(unmerged のエントリがある)".as_bytes(),
            ));
        }

        // ③ の列挙と上限。
        self.set("rc", "0");
        let work = self.shell.work.clone().unwrap_or_default();
        let list = [work.as_slice(), b"/untracked.z"].concat();
        let ok = self.enumerate_untracked(&list)?;
        if !ok {
            self.set("rc", "1");
            let mut text = "未追跡ファイルを列挙できない: ".as_bytes().to_vec();
            text.extend_from_slice(&self.g.collect_err);
            return Err(state::fail_internal(self.shell, &text));
        }
        let (entries, total) = self.limit_check(&list)?;

        // 退避とマニフェスト。
        self.backup_taskmd()?;
        let unreadable = self.backup_entries(&list)?;

        // ダイジェストと stdout の 8 行。
        self.finish_take(entries, total, unreadable)
    }

    /// `CDPATH= cd -P -- "$TOP"` :2669(Rust のプロセスの作業フォルダも移す)。
    fn cd_top(&mut self) -> Flow<()> {
        let top = self.g.top.clone();
        let result = match fault(self.shell, "fail:cd") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => std::env::set_current_dir(Path::new(OsStr::from_bytes(&top))),
        };
        match result {
            Ok(()) => {
                self.runner.changed_directory(&top);
                // 一時の代入つきの組み込みの命令の後: 関数の始まりの行で作り直す(基準の容器で測った)。
                self.vars.remake_at(sites::TAKE_TASKMD_TXT.line);
                self.shell.checkpoint()?;
                Ok(())
            }
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                let mut text = top.clone();
                text.extend_from_slice(b": ");
                text.extend_from_slice(super::strerror(errno).as_bytes());
                self.shell
                    .redirect_error_text(sites::TAKE_CD.line, b"cd", &text);
                self.vars.remake_at(sites::TAKE_TASKMD_TXT.line);
                self.shell.after(sites::TAKE_CD, false, 1)?;
                Ok(())
            }
        }
    }

    /// タスク MD :2644-2662。
    fn taskmd(&mut self) -> Flow<()> {
        // local sel="$TASK_MD" parent base
        let task_md = self.context.args.task_md.clone();
        let mut sel = task_md.clone();
        self.vars.local_set("sel", &sel);
        self.vars.local(&["parent", "base"]);
        if sel.first() != Some(&b'/') {
            let mut joined = self.g.cwd_phys.clone();
            joined.push(b'/');
            joined.extend_from_slice(&sel);
            sel = joined;
            self.set("sel", &sel);
        }
        let (dir, base) = self.split_path(&sel);
        self.set("base", &base);
        if !self.abs_existing_dir(&dir)? {
            let mut text = "タスク MD の親ディレクトリが無い: ".as_bytes().to_vec();
            text.extend_from_slice(&task_md);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        let parent = self.g.rp.clone();
        self.set("parent", &parent);
        let mut selected = parent.clone();
        selected.push(b'/');
        selected.extend_from_slice(&base);
        self.g.taskmd_sel = selected.clone();
        self.set("TASKMD_SEL", &selected);
        self.g.taskmd_kind = if paths::is_link(&selected) {
            b"symlink".to_vec()
        } else {
            b"file".to_vec()
        };
        let kind = self.g.taskmd_kind.clone();
        self.set("TASKMD_KIND", &kind);
        if !paths::exists(&selected) {
            let mut text = "タスク MD が存在しない・リンク切れ・ループ: "
                .as_bytes()
                .to_vec();
            text.extend_from_slice(&task_md);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        if !self.real_path(&selected)? {
            let mut text = "タスク MD の実体パスを確定できない: ".as_bytes().to_vec();
            text.extend_from_slice(&task_md);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        self.g.taskmd_real = self.g.rp.clone();
        let real = self.g.taskmd_real.clone();
        self.set("TASKMD_REAL", &real);
        if real.is_empty() {
            let mut text = "タスク MD の実体パスを確定できない: ".as_bytes().to_vec();
            text.extend_from_slice(&task_md);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        if paths::is_link(&real) || !paths::is_file(&real) {
            let mut text = "タスク MD の実体が通常ファイルでない: ".as_bytes().to_vec();
            text.extend_from_slice(&real);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        if !paths::readable(&real) {
            let mut text = "タスク MD の実体が読めない: ".as_bytes().to_vec();
            text.extend_from_slice(&real);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        if self.g.owner_mark {
            let (dir, _) = self.split_path(&real);
            if dir != self.g.owner_taskdir {
                self.drop_owner_mark(
                    "タスク MD の在るフォルダが、印を書いた後に変わった".as_bytes(),
                )?;
            }
        }
        self.set_taskmd_rel();
        Ok(())
    }

    /// `set_taskmd_rel` :2386-2394。
    fn set_taskmd_rel(&mut self) {
        let top = self.g.top.clone();
        let rel = |value: &[u8]| -> Vec<u8> {
            if value.starts_with(&top) && value.get(top.len()) == Some(&b'/') {
                value.get(top.len() + 1..).unwrap_or_default().to_vec()
            } else {
                Vec::new()
            }
        };
        let mut real_rel = rel(&self.g.taskmd_real);
        let mut sel_rel = rel(&self.g.taskmd_sel);
        if real_rel.is_empty() {
            real_rel = vec![1];
        }
        if sel_rel.is_empty() {
            sel_rel = vec![1];
        }
        self.g.taskmd_rel = real_rel.clone();
        self.g.taskmd_sel_rel = sel_rel.clone();
        self.set("TASKMD_REL", &real_rel);
        self.set("TASKMD_SEL_REL", &sel_rel);
    }

    /// `{ printf … } >"$NEW_STATE/snapshot/taskmd.txt"` :2663-2667。
    fn taskmd_txt(&mut self) -> Flow<()> {
        let path = [
            self.shell.take.new_state.as_slice(),
            b"/snapshot/taskmd.txt",
        ]
        .concat();
        let selected = path_field(&self.g.taskmd_sel);
        let real = path_field(&self.g.taskmd_real);
        let kind = self.g.taskmd_kind.clone();
        let opened = self.with_stdout(
            sites::TAKE_TASKMD_TXT.line,
            &path,
            false,
            "taskmd.txt",
            &mut |take| {
                take.printf(
                    sites::TAKE_TASKMD_SELECTED,
                    &[
                        Part::Text(b"selected\t"),
                        Part::Arg(&selected),
                        Part::Text(b"\n"),
                    ],
                )?;
                take.printf(
                    sites::TAKE_TASKMD_REAL,
                    &[Part::Text(b"real\t"), Part::Arg(&real), Part::Text(b"\n")],
                )?;
                take.printf(
                    sites::TAKE_TASKMD_KIND,
                    &[Part::Text(b"kind\t"), Part::Arg(&kind), Part::Text(b"\n")],
                )?;
                Ok(true)
            },
        )?;
        if opened.is_none() {
            // 複合命令のリダイレクトの失敗: ERR の行は直前の単純な命令(set_taskmd_rel の行)。
            return Err(self.shell.err_trap(1, sites::TAKE_TASKMD_TXT.err_line));
        }
        Ok(())
    }

    /// 退避: タスク MD の実体 :2701-2713。
    fn backup_taskmd(&mut self) -> Flow<()> {
        let new_state = self.shell.take.new_state.clone();
        let work = self.shell.work.clone().unwrap_or_default();
        let body = [new_state.as_slice(), b"/taskmd-body"].concat();
        let real = self.g.taskmd_real.clone();
        self.set("t_kind", "u");
        self.set("t_sha", "-");
        self.set("t_mode", "-");
        let mut t_kind: &[u8] = b"u";
        let mut t_sha: Vec<u8> = b"-".to_vec();
        let mut t_mode: Vec<u8> = b"-".to_vec();
        let cp_err = [work.as_slice(), b"/cp.err"].concat();
        let copied = self.copy_archive(
            sites::TAKE_CP_TASKMD.line,
            &real,
            &body,
            Out::File(cp_err),
            sites::NOTICE_CP_TASKMD,
            "taskmd-body",
        )?;
        if copied == 0 {
            let sha = self.sha256_file(&body, "taskmd-body")?;
            let sha_ok = sha.as_ref().is_some_and(|s| !s.is_empty());
            if let Some(s) = &sha {
                t_sha.clone_from(s);
                self.set("t_sha", s);
            }
            let mut mode_ok = false;
            if sha_ok {
                let mode = self.stat_mode(&body, "taskmd-body")?;
                if let Some(m) = &mode {
                    t_mode.clone_from(m);
                    self.set("t_mode", m);
                    mode_ok = !m.is_empty();
                }
            }
            if sha_ok && mode_ok {
                t_kind = b"T";
                self.set("t_kind", "T");
            } else {
                t_sha = b"-".to_vec();
                t_mode = b"-".to_vec();
                self.set("t_sha", "-");
                self.set("t_mode", "-");
            }
        }
        if t_kind != b"T" {
            let mut text = "タスク MD の退避・ハッシュに失敗した(復元元が無いまま起動しない): "
                .as_bytes()
                .to_vec();
            text.extend_from_slice(&real);
            return Err(degrade(self.shell, "taskmd", &text));
        }
        let manifest = [new_state.as_slice(), b"/manifest.tsv"].concat();
        let pf = path_field(&real);
        let t_kind = t_kind.to_vec();
        let opened = self.with_stdout(
            sites::TAKE_MANIFEST_T.line,
            &manifest,
            false,
            "manifest-t",
            &mut |take| {
                take.printf(
                    sites::TAKE_MANIFEST_T,
                    &[
                        Part::Arg(&t_kind),
                        Part::Text(b"\t"),
                        Part::Arg(&t_mode),
                        Part::Text(b"\t"),
                        Part::Arg(&t_sha),
                        Part::Text(b"\t"),
                        Part::Arg(&pf),
                        Part::Text(b"\n"),
                    ],
                )
            },
        )?;
        if opened.is_none() {
            return Err(self.shell.err_trap(1, sites::TAKE_MANIFEST_T.line));
        }
        Ok(())
    }

    /// 終わり :2725-2739。
    fn finish_take(&mut self, entries: u64, total: u64, unreadable: u64) -> Flow<()> {
        let new_state = self.shell.take.new_state.clone();
        let work = self.shell.work.clone().unwrap_or_default();
        // rm -rf -- "$WORK"
        self.parent_fork(sites::TAKE_RM_WORK.line);
        let removed = super::cleanup::remove_tree(self.shell, &work);
        self.shell.tool_failed = !removed;
        self.shell.tool_point("rm-work-end")?;
        self.shell.tool_failed = false;
        if !removed {
            return Err(self.shell.err_trap(1, sites::TAKE_RM_WORK.line));
        }
        self.shell.work = Some(Vec::new());
        self.set("WORK", b"");
        let manifest = [new_state.as_slice(), b"/manifest.tsv"].concat();
        let man_sha = self
            .sha256_file_loud(&manifest, "manifest")?
            .unwrap_or_default();
        if man_sha.is_empty() {
            // 旧版 `man_sha="$(sha256_file …)"`(:2727): コマンド置換の中の `sha256sum <… | …`(:386)が失敗し、
            // 受け継いだ ERR の罠が子で先に動いて(終了コード 1)exit 20。外の代入の失敗で ERR(:2727・20)。
            self.shell.err_echo(1, 386);
            return Err(self.shell.err_trap(20, 2727));
        }
        self.set("man_sha", &man_sha);
        let snapshot = [new_state.as_slice(), b"/snapshot"].concat();
        let digest = match fault(self.shell, "fail:sha256:snapshot") {
            Some(_) => Err(state::DigestFail::Unreadable),
            None => state::snapshot_digest_detail(&snapshot),
        };
        if let Err(state::DigestFail::File(file, fail)) = &digest {
            self.shell.sha256_notice(file, *fail);
        }
        self.shell.tool_point("snapshot-digest")?;
        let snap_sha = match digest {
            Ok(sha) => sha.into_bytes(),
            Err(_) => {
                // 旧版 `snap_sha="$(snapshot_digest …)"`(:2728): 通常でない物(`exit 1`)も、読めないファイル
                // (`h="$(sha256_file "$f")" || exit 1`。`||` の中なので内側の子の ERR は動かない)も、
                // `{ … } | sha256_stdin` が 1 で終わり、コマンド置換の子で ERR(:682・1)。外の代入の失敗で
                // ERR(:2728・20)。基準の容器で測った。
                self.shell.err_echo(1, 682);
                return Err(self.shell.err_trap(20, 2728));
            }
        };
        self.set("snap_sha", &snap_sha);
        if man_sha.is_empty() || snap_sha.is_empty() {
            return Err(state::fail_internal(
                self.shell,
                "ダイジェストを計算できない".as_bytes(),
            ));
        }
        let state_dir = path_field(&new_state);
        let real = path_field(&self.g.taskmd_real);
        let mark: &[u8] = if self.g.owner_mark { b"yes" } else { b"no" };
        let entries = entries.to_string().into_bytes();
        let total = total.to_string().into_bytes();
        let unreadable = unreadable.to_string().into_bytes();
        let lines: [(Site, &[u8], &[u8]); 8] = [
            (sites::TAKE_OUT_STATE, b"STATE_DIR=", &state_dir),
            (sites::TAKE_OUT_MANIFEST, b"MANIFEST_SHA256=", &man_sha),
            (sites::TAKE_OUT_SNAPSHOT, b"SNAPSHOT_SHA256=", &snap_sha),
            (sites::TAKE_OUT_ENTRIES, b"ENTRIES=", &entries),
            (sites::TAKE_OUT_BYTES, b"BYTES=", &total),
            (sites::TAKE_OUT_UNREADABLE, b"UNREADABLE=", &unreadable),
            (sites::TAKE_OUT_TASKMD, b"TASKMD_REAL=", &real),
            (sites::TAKE_OUT_MARK, b"OWNER_MARK=", mark),
        ];
        for (site, head, value) in lines {
            self.shell.printf(
                site,
                &[Part::Text(head), Part::Arg(value), Part::Text(b"\n")],
            )?;
        }
        self.shell.take.done = true;
        self.set("TAKE_DONE", "1");
        self.shell.checkpoint()?;
        self.vars.leave();
        Err(self.shell.finish(0))
    }
}

/// `needs_quote` の結果で `pf` を作る(:2716)。
pub fn manifest_field(name: &[u8]) -> Vec<u8> {
    if needs_quote(name) {
        super::text::cquote(name)
    } else {
        name.to_vec()
    }
}

/// 自分で開いた読み取りの fd(10 番以上)。
pub fn open_high_read(path: &[u8]) -> Option<OwnedFd> {
    let file = os::open_redirect(path, os::Redirect::Read).ok()?;
    os::move_high(file).ok()
}
