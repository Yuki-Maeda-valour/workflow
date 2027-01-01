//! S3I-B: 所属の印(Task 2.3)。`prepare_owner_mark` :2438-2470・`mark_state` :2471-2487・
//! `drop_owner_mark` :2489-2515・`write_owner_mark` :2516-2585、`cleanup_tmp` :299-313 の take の段。
//!
//! - `type -P link`・`type -P od` は探さない(決定の表の差)。16 進は Rust が作り、`link` は `linkat`
//!   (フラグなし)の 1 回。印は一度書いたら変えない。
use super::cleanup::{name_absent, owner_mark_of, remove_tree};
use super::paths;
use super::shell::{Exit, Flow, Part, Shell};
use super::sites;
use super::take::{GIT_PRE, Take, fault};
use super::text::path_field;
use dev_workflow_platform::implement_guard as os;
use std::ffi::OsStr;
use std::os::fd::AsRawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// 印の状態(`OWN_MARK_STATE`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MarkState {
    Absent,
    Own,
    Other,
    Unknown,
}

impl MarkState {
    fn text(self) -> &'static [u8] {
        match self {
            Self::Absent => b"absent",
            Self::Own => b"own",
            Self::Other => b"other",
            Self::Unknown => b"unknown",
        }
    }
}

fn id_ok(id: &[u8]) -> bool {
    let Some(colon) = id.iter().position(|b| *b == b':') else {
        return false;
    };
    let (dev, ino) = (
        id.get(..colon).unwrap_or_default(),
        id.get(colon + 1..).unwrap_or_default(),
    );
    !dev.is_empty()
        && !ino.is_empty()
        && dev.iter().all(u8::is_ascii_digit)
        && ino.iter().all(u8::is_ascii_digit)
}

fn hex(value: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(value.len() * 2);
    for byte in value {
        out.extend_from_slice(format!("{byte:02x}").as_bytes());
    }
    out
}

/// `mark_state`(印の名前のエントリを 4 つに分ける)。
pub fn mark_state(shell: &mut Shell) -> Flow<MarkState> {
    let mark = shell.take.new_mark.clone();
    if mark.is_empty() {
        return Ok(MarkState::Absent);
    }
    if !paths::exists(&mark) && !paths::is_link(&mark) {
        if name_absent(shell, &mark)? {
            return Ok(MarkState::Absent);
        }
        return Ok(MarkState::Unknown);
    }
    if paths::is_link(&mark) || !paths::is_file(&mark) {
        return Ok(MarkState::Other);
    }
    let id = match fault(shell, "fail:stat:mark-state") {
        Some(_) => None,
        None => paths::identity(&mark).map(|(d, i)| format!("{d}:{i}").into_bytes()),
    };
    shell.tool_point("stat-identity:mark-state")?;
    let id = id.unwrap_or_default();
    let want = shell.take.new_mark_id.clone();
    if !id_ok(&id) || !id_ok(&want) {
        return Ok(MarkState::Unknown);
    }
    Ok(if id == want {
        MarkState::Own
    } else {
        MarkState::Other
    })
}

/// `rm -f -- "$NEW_MARK" 2>/dev/null || true`。
fn remove_mark(shell: &mut Shell) -> Flow<()> {
    let mark = shell.take.new_mark.clone();
    if fault(shell, "fail:rm-mark").is_none() {
        let _ = std::fs::remove_file(path(&mark));
    }
    shell.tool_point("rm-mark")
}

/// 後始末が途中で止まった理由。
pub enum Stopped {
    /// 後始末の途中で受けた信号などで、もう終わり方が決まった。
    Exit(Exit),
    /// その行の命令が失敗した(終了値 1)。
    Failed(u32),
}

impl From<Exit> for Stopped {
    fn from(exit: Exit) -> Self {
        Self::Exit(exit)
    }
}

/// `cleanup_tmp` の take の段(EXIT の罠・`on_signal`・終わりの信号の 3 つの道で同じ)。
/// `rm` か NOTE の失敗は、その行を返す(後の段を消さない)。どう終わるかは、呼んだ道で違う。
pub fn cleanup_tmp(shell: &mut Shell) -> Result<(), Stopped> {
    if let Some(work) = shell.work.clone()
        && !work.is_empty()
    {
        let ok = remove_tree(shell, &work);
        shell.tool_point("trap-rm-work")?;
        if !ok {
            return Err(Stopped::Failed(sites::CLEANUP_TMP_RM.err_line));
        }
    }
    let new_state = shell.take.new_state.clone();
    if !new_state.is_empty() && !shell.take.done {
        let ok = remove_tree(shell, &new_state);
        shell.tool_point("trap-rm-state")?;
        if !ok {
            return Err(Stopped::Failed(sites::CLEANUP_STATE_RM.err_line));
        }
    }
    if !shell.take.done && !shell.take.new_mark.is_empty() {
        let mut state = mark_state(shell)?;
        if state == MarkState::Own {
            remove_mark(shell)?;
            state = mark_state(shell)?;
        }
        let mark = path_field(&shell.take.new_mark);
        let text = match state {
            MarkState::Absent => None,
            MarkState::Own => Some((
                sites::CLEANUP_MARK_LEFT,
                "NOTE: 所属の印を消せずに残った(対応する記録は消したので、開始前の確認の候補に数えない。機密を含まないので手で消してよい): ",
            )),
            _ => Some((
                sites::CLEANUP_MARK_OTHER,
                "NOTE: 所属の印の名前に、自分の印と確かめられないエントリが残った(消さない。対応する記録は消したので、開始前の確認の候補に数えない): ",
            )),
        };
        if let Some((site, head)) = text {
            let mut line = head.as_bytes().to_vec();
            line.extend_from_slice(&mark);
            if !shell.echo_err_raw(site, &line)? {
                return Err(Stopped::Failed(site.err_line));
            }
            shell.checkpoint()?;
        }
    }
    Ok(())
}

impl Take<'_> {
    fn owner_skip(&mut self, reason: &str) {
        if self.g.owner_skip.is_empty() {
            self.g.owner_skip = reason.as_bytes().to_vec();
            let skip = self.g.owner_skip.clone();
            self.set("OWNER_SKIP", &skip);
        }
    }

    /// `prepare_owner_mark` :2438-2470。
    pub fn prepare_owner_mark(&mut self) -> Flow<()> {
        // local rc=0 p id_re='^[0-9]+:[0-9]+$'
        self.vars.enter();
        self.vars.local_set("rc", "0");
        self.vars.local(&["p"]);
        self.vars.local_set("id_re", "^[0-9]+:[0-9]+$");
        let result = self.prepare_owner_mark_body();
        self.vars.leave();
        result
    }

    fn prepare_owner_mark_body(&mut self) -> Flow<()> {
        self.g.owner_skip.clear();
        self.set("OWNER_SKIP", b"");
        let top = self.g.top.clone();
        let args = self.git_args(GIT_PRE, &[b"-C", &top, b"rev-parse", b"--git-common-dir"]);
        let rc = self.capture_path(sites::OWNER_COMMON_DIR.line, args, "owner-common-dir")?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        let cap = self.g.cap.clone();
        if rc != 0 || cap.is_empty() {
            self.owner_skip("共通の置き場を求められない");
            return Ok(());
        }
        let p = if cap.first() == Some(&b'/') {
            cap
        } else {
            [top.as_slice(), b"/", cap.as_slice()].concat()
        };
        self.set("p", &p);
        if !self.abs_existing_dir(&p)? {
            self.owner_skip("共通の置き場の物理パスを求められない");
            return Ok(());
        }
        self.g.owner_common = self.g.rp.clone();
        let common = self.g.owner_common.clone();
        self.set("OWNER_COMMON", &common);
        let mut p = self.context.args.task_md.clone();
        self.set("p", &p);
        if p.first() != Some(&b'/') {
            p = [self.g.cwd_phys.as_slice(), b"/", p.as_slice()].concat();
            self.set("p", &p);
        }
        if !paths::exists(&p) || !self.real_path(&p)? || self.g.rp.is_empty() {
            self.owner_skip("タスク MD の在るフォルダを求められない");
            return Ok(());
        }
        let rp = self.g.rp.clone();
        let (dir, _) = self.split_path(&rp);
        if !self.abs_existing_dir(&dir)? {
            self.owner_skip("タスク MD の在るフォルダを求められない");
            return Ok(());
        }
        self.g.owner_taskdir = self.g.rp.clone();
        let taskdir = self.g.owner_taskdir.clone();
        self.set("OWNER_TASKDIR", &taskdir);
        self.g.owner_tmpdir.clear();
        self.set("OWNER_TMPDIR", b"");
        let tmpdir = self.context.places.tmpdir.clone().unwrap_or_default();
        if !tmpdir.is_empty() {
            if tmpdir.first() != Some(&b'/') {
                self.owner_skip("TMPDIR が相対パス(外部の実装役の起動場所によって指す先が変わる)");
                return Ok(());
            }
            if self.g.excl_tmpdir.is_empty() {
                self.owner_skip("TMPDIR の物理パスを求められない");
                return Ok(());
            }
            self.g.owner_tmpdir = self.g.excl_tmpdir.clone();
            let value = self.g.owner_tmpdir.clone();
            self.set("OWNER_TMPDIR", &value);
        }
        let top_id = self.stat_identity(&top, "owner-top")?.unwrap_or_default();
        self.g.owner_top_id.clone_from(&top_id);
        self.set("OWNER_TOP_ID", &top_id);
        let common_id = self
            .stat_identity(&common, "owner-common")?
            .unwrap_or_default();
        self.g.owner_common_id.clone_from(&common_id);
        self.set("OWNER_COMMON_ID", &common_id);
        let taskdir_id = self
            .stat_identity(&taskdir, "owner-taskdir")?
            .unwrap_or_default();
        self.g.owner_taskdir_id.clone_from(&taskdir_id);
        self.set("OWNER_TASKDIR_ID", &taskdir_id);
        if !id_ok(&top_id) || !id_ok(&common_id) || !id_ok(&taskdir_id) {
            self.owner_skip("フォルダの番号を求められない");
        }
        Ok(())
    }

    fn set_mark_names(&mut self) {
        let mark = self.shell.take.new_mark.clone();
        let id = self.shell.take.new_mark_id.clone();
        self.set("NEW_MARK", &mark);
        self.set("NEW_MARK_ID", &id);
    }

    fn set_owner_mark(&mut self, yes: bool) {
        self.g.owner_mark = yes;
        self.set("OWNER_MARK", if yes { "yes" } else { "no" });
    }

    /// `drop_owner_mark` :2489-2515。
    pub fn drop_owner_mark(&mut self, reason: &[u8]) -> Flow<()> {
        let mut state = mark_state(self.shell)?;
        self.set("OWN_MARK_STATE", state.text());
        if state == MarkState::Own {
            self.parent_fork(2499);
            remove_mark(self.shell)?;
            state = mark_state(self.shell)?;
            self.set("OWN_MARK_STATE", state.text());
        }
        let mark = path_field(&self.shell.take.new_mark);
        let stop = match state {
            MarkState::Absent => None,
            MarkState::Own => Some((
                sites::DROP_MARK_OWN,
                "ERROR [internal] 所属の印を消せない(",
                "。外部委託を行わない): ",
            )),
            MarkState::Other => Some((
                sites::DROP_MARK_OTHER,
                "ERROR [internal] 所属の印の名前に、自分の印でないエントリが在る(",
                "。消さない。外部委託を行わない): ",
            )),
            MarkState::Unknown => Some((
                sites::DROP_MARK_UNKNOWN,
                "ERROR [internal] 所属の印を消せたか確かめられない(",
                "。外部委託を行わない): ",
            )),
        };
        if let Some((site, head, middle)) = stop {
            let mut line = head.as_bytes().to_vec();
            line.extend_from_slice(reason);
            line.extend_from_slice(middle.as_bytes());
            line.extend_from_slice(&mark);
            self.shell.echo_err(site, &line)?;
            return Err(self.shell.finish(20));
        }
        self.shell.take.new_mark.clear();
        self.shell.take.new_mark_id.clear();
        self.set_mark_names();
        self.set_owner_mark(false);
        let mut line = "NOTE: 所属の印を書けない: ".as_bytes().to_vec();
        line.extend_from_slice(reason);
        self.shell.echo_err(sites::DROP_MARK_NOTE, &line)?;
        Ok(())
    }

    fn mark_note(&mut self, site: super::sites::Site, text: &[u8]) -> Flow<()> {
        let mut line = "NOTE: 所属の印を書けない: ".as_bytes().to_vec();
        line.extend_from_slice(text);
        self.shell.echo_err(site, &line)?;
        Ok(())
    }

    /// `rm -f -- "$tmp" 2>/dev/null`(成否を返す)。
    fn remove_temp(&mut self, tmp: &[u8]) -> Flow<bool> {
        // 旧版の rm -f の行はどれも 2539〜2583。作り直しの行は、その中で最初に当たる行を当てる。
        self.parent_fork(2583);
        let ok = match fault(self.shell, "fail:rm-mark-temp") {
            Some(_) => false,
            None => match std::fs::remove_file(path(tmp)) {
                Ok(()) => true,
                Err(error) => error.kind() == std::io::ErrorKind::NotFound,
            },
        };
        self.shell.tool_point("rm-mark-temp")?;
        Ok(ok)
    }

    /// `write_owner_mark` :2516-2585。
    pub fn write_owner_mark(&mut self) -> Flow<()> {
        // local mark tmp gid sz id_re=… hex_top="" hex_common="" hex_taskdir="" hex_tmpdir=""
        self.vars.enter();
        self.vars.local(&["mark", "tmp", "gid", "sz"]);
        self.vars.local_set("id_re", "^[0-9]+:[0-9]+$");
        for name in ["hex_top", "hex_common", "hex_taskdir", "hex_tmpdir"] {
            self.vars.local_set(name, b"");
        }
        let result = self.write_owner_mark_body();
        self.vars.leave();
        result
    }

    fn write_owner_mark_body(&mut self) -> Flow<()> {
        self.set_owner_mark(false);
        if !self.g.owner_skip.is_empty() {
            let skip = self.g.owner_skip.clone();
            return self.mark_note(sites::WRITE_MARK_SKIP, &skip);
        }
        let new_state = self.shell.take.new_state.clone();
        let mark = owner_mark_of(&new_state);
        self.set("mark", &mark);
        let work = self.shell.work.clone().unwrap_or_default();
        let tmp = [work.as_slice(), b"/owner-mark"].concat();
        self.set("tmp", &tmp);
        let gid = self
            .stat_identity(&new_state, "owner-guard")?
            .unwrap_or_default();
        self.set("gid", &gid);
        if !id_ok(&gid) {
            return self.mark_note(sites::WRITE_MARK_GID, "記録の番号を求められない".as_bytes());
        }
        // パスの 16 進(od・tr は起動しない。道具の地点)。
        let mut hexes = Vec::new();
        for (name, value) in [
            ("hex_top", self.g.top.clone()),
            ("hex_common", self.g.owner_common.clone()),
            ("hex_taskdir", self.g.owner_taskdir.clone()),
            ("hex_tmpdir", self.g.owner_tmpdir.clone()),
        ] {
            let converted = match fault(self.shell, &format!("fail:od:{name}")) {
                Some(_) => None,
                None => Some(hex(&value)),
            };
            self.shell.tool_point(&format!("od:{name}"))?;
            let Some(converted) = converted else {
                return self.mark_note(sites::WRITE_MARK_HEX, "パスを 16 進にできない".as_bytes());
            };
            self.set(name, &converted);
            hexes.push(converted);
        }
        let [hex_top, hex_common, hex_taskdir, hex_tmpdir] = [
            hexes.first().cloned().unwrap_or_default(),
            hexes.get(1).cloned().unwrap_or_default(),
            hexes.get(2).cloned().unwrap_or_default(),
            hexes.get(3).cloned().unwrap_or_default(),
        ];
        let colon = gid.iter().position(|b| *b == b':').unwrap_or(0);
        let gid_dev = gid.get(..colon).unwrap_or_default().to_vec();
        let gid_ino = gid.get(colon + 1..).unwrap_or_default().to_vec();
        let split = |id: &[u8]| -> (Vec<u8>, Vec<u8>) {
            // `${X%%:*}`・`${X#*:}`(コロンが無ければ両方とも全体)。
            match id.iter().position(|b| *b == b':') {
                Some(c) => (
                    id.get(..c).unwrap_or_default().to_vec(),
                    id.get(c + 1..).unwrap_or_default().to_vec(),
                ),
                None => (id.to_vec(), id.to_vec()),
            }
        };
        let (top_dev, top_ino) = split(&self.g.owner_top_id);
        let (common_dev, common_ino) = split(&self.g.owner_common_id);
        let (taskdir_dev, taskdir_ino) = split(&self.g.owner_taskdir_id);
        // 1. 一時ファイルに書く(`{ printf … } >"$tmp" 2>/dev/null || ! chmod 600 "$tmp" 2>/dev/null`)。
        let written = self.write_mark_temp(
            &tmp,
            &[
                &[Part::Text(b"version\t1\n")],
                &[
                    Part::Text(b"guard_dev\t"),
                    Part::Arg(&gid_dev),
                    Part::Text(b"\nguard_ino\t"),
                    Part::Arg(&gid_ino),
                    Part::Text(b"\n"),
                ],
                &[
                    Part::Text(b"top\t"),
                    Part::Arg(&hex_top),
                    Part::Text(b"\ntop_dev\t"),
                    Part::Arg(&top_dev),
                    Part::Text(b"\ntop_ino\t"),
                    Part::Arg(&top_ino),
                    Part::Text(b"\n"),
                ],
                &[
                    Part::Text(b"common\t"),
                    Part::Arg(&hex_common),
                    Part::Text(b"\ncommon_dev\t"),
                    Part::Arg(&common_dev),
                    Part::Text(b"\ncommon_ino\t"),
                    Part::Arg(&common_ino),
                    Part::Text(b"\n"),
                ],
                &[
                    Part::Text(b"taskdir\t"),
                    Part::Arg(&hex_taskdir),
                    Part::Text(b"\ntaskdir_dev\t"),
                    Part::Arg(&taskdir_dev),
                    Part::Text(b"\ntaskdir_ino\t"),
                    Part::Arg(&taskdir_ino),
                    Part::Text(b"\n"),
                ],
                &[
                    Part::Text(b"tmpdir\t"),
                    Part::Arg(&hex_tmpdir),
                    Part::Text(b"\n"),
                ],
            ],
        )?;
        let chmod_ok = written && {
            self.parent_fork(2538);
            let ok = match fault(self.shell, "fail:chmod-mark") {
                Some(_) => false,
                None => std::fs::set_permissions(
                    path(&tmp),
                    std::os::unix::fs::PermissionsExt::from_mode(0o600),
                )
                .is_ok(),
            };
            self.shell.tool_point("chmod-mark")?;
            ok
        };
        if !written || !chmod_ok {
            self.remove_temp(&tmp)?;
            return self.mark_note(sites::WRITE_MARK_TEMP, "一時ファイルを書けない".as_bytes());
        }
        let size = self.stat_size(&tmp, "mark-temp")?;
        let size = size.unwrap_or(65537);
        self.set_num("sz", size);
        if size > 65536 {
            self.remove_temp(&tmp)?;
            return self.mark_note(sites::WRITE_MARK_SIZE, "64 KiB を超える".as_bytes());
        }
        // 2. 名前に既にエントリが在れば、link を呼ばずに戻る。
        if paths::exists(&mark) || paths::is_link(&mark) {
            self.remove_temp(&tmp)?;
            let mut text = "印の名前に既にエントリが在る: ".as_bytes().to_vec();
            text.extend_from_slice(&path_field(&mark));
            return self.mark_note(sites::WRITE_MARK_EXISTS, &text);
        }
        let id = self.stat_identity(&tmp, "mark-temp")?.unwrap_or_default();
        self.shell.take.new_mark_id.clone_from(&id);
        self.set("NEW_MARK_ID", &id);
        if !id_ok(&id) {
            self.shell.take.new_mark_id.clear();
            self.set("NEW_MARK_ID", b"");
            self.remove_temp(&tmp)?;
            return self.mark_note(
                sites::WRITE_MARK_ID,
                "一時ファイルの番号を求められない".as_bytes(),
            );
        }
        self.shell.take.new_mark.clone_from(&mark);
        self.set("NEW_MARK", &mark);
        self.parent_fork(2569);
        let linked = match fault(self.shell, "fail:link") {
            Some(_) => false,
            None => os::hard_link(&tmp, &mark).is_ok(),
        };
        self.shell.tool_point("link")?;
        if !linked {
            self.drop_owner_mark("印の名前を作れない".as_bytes())?;
            self.remove_temp(&tmp)?;
            return Ok(());
        }
        // 3. 書いた印の確かめ。
        let mut verified = !paths::is_link(&mark) && paths::is_file(&mark);
        if verified {
            let found = self
                .stat_identity(&mark, "mark-verify")?
                .unwrap_or_default();
            verified = found == self.shell.take.new_mark_id;
        }
        if !verified {
            self.drop_owner_mark("書いた印を確かめられない".as_bytes())?;
            self.remove_temp(&tmp)?;
            return Ok(());
        }
        if !self.remove_temp(&tmp)? {
            self.drop_owner_mark("一時ファイルを消せない".as_bytes())?;
            return Ok(());
        }
        self.set_owner_mark(true);
        Ok(())
    }

    /// 印の一時ファイルを書く(fd 1 をそのファイル、fd 2 を /dev/null にして 6 つの printf)。
    /// 複合命令の値は、最後の printf の値。開けなければ偽。
    fn write_mark_temp(&mut self, tmp: &[u8], lines: &[&[Part<'_>]]) -> Flow<bool> {
        let opened = match fault(self.shell, "fail:open:mark-temp") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::open_redirect(tmp, os::Redirect::Write),
        };
        let Ok(file) = opened else {
            // 文は 2>/dev/null の先(複合命令の `>"$tmp"` が先に開くので、文は bash の fd 2 へ出る)。
            let errno = opened
                .err()
                .and_then(|e| e.raw_os_error())
                .unwrap_or(os::errno::EIO);
            self.shell
                .redirect_error(sites::WRITE_MARK_PRINTF.line, tmp, errno);
            return Ok(false);
        };
        let null = os::open_redirect(b"/dev/null", os::Redirect::Write).ok();
        self.shell.flush_stdout();
        self.shell.flush_stderr();
        let saved_out = os::save_fd(1).ok().flatten();
        let saved_err = os::save_fd(2).ok().flatten();
        // 開いた fd が 1・2 と同じ番号(呼出元が閉じていた)なら、移さず閉じない(bash のリダイレクトと同じ)。
        let _ = os::install_fd(file, 1);
        if let Some(null) = null {
            let _ = os::install_fd(null, 2);
        }
        let mut last = true;
        let sites = [
            sites::WRITE_MARK_PRINTF,
            sites::WRITE_MARK_PRINTF_2,
            sites::WRITE_MARK_PRINTF_3,
            sites::WRITE_MARK_PRINTF_4,
            sites::WRITE_MARK_PRINTF_5,
            sites::WRITE_MARK_PRINTF_6,
        ];
        let mut outcome = Ok(());
        for (parts, site) in lines.iter().zip(sites.iter()) {
            match self.shell.printf(*site, parts) {
                Ok(ok) => last = ok,
                Err(exit) => {
                    outcome = Err(exit);
                    break;
                }
            }
        }
        self.shell.flush_stdout();
        self.shell.flush_stderr();
        match &saved_out {
            Some(saved) => {
                let _ = os::dup_onto(saved.as_raw_fd(), 1);
            }
            None => os::close_raw(1),
        }
        match &saved_err {
            Some(saved) => {
                let _ = os::dup_onto(saved.as_raw_fd(), 2);
            }
            None => os::close_raw(2),
        }
        outcome?;
        Ok(last)
    }
}
