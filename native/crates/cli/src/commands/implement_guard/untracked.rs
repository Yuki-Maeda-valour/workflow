//! S3I-B: 未追跡の列挙・上限・退避(Task 2.6)。`enumerate_untracked` :2239-2254・上限の検査 :2683-2698・
//! `build_row … take|compare` :2258-2293・退避のループ :2711-2722。
//!
//! 退避の `cp -a` は、旧版と同じ引数・環境・入出力の向きで起動する(決定 Q1)。ループの中の cp には、
//! fd 3 に `untracked.z` を、その要素の NUL の直後の位置で `O_RDONLY` で渡す。cp が無い・起動できない・
//! 失敗したときは、旧版と同じ所・同じ理由で止まる(Rust のコピーへ切り替えない)。
//! `compare` の `build_row` は退避しない(`current_row`。`cp` もフォルダの作成も無く、実ファイルのハッシュを取る)。
//! `untracked.sel.z` はメモリに持つ(決定の表)。`untracked.z` はディスクに書く。
use super::config_origins::assoc::Assoc;
use super::git::{Form, Launch, Out};
use super::meta::{Data, read_data};
use super::paths;
use super::shell::{Flow, Part};
use super::sites;
use super::take::{
    GIT_PRE, How, MAX_BYTES, MAX_ENTRIES, Take, argv, degrade, fault, manifest_field,
    open_high_read,
};
use super::text::path_field;
use std::ffi::OsStr;
use std::os::fd::AsRawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// `while IFS= read -r -d '' f` が読む要素と、読んだ後の位置(NUL で終わらない最後の要素は読まない)。
pub fn nul_entries(data: &[u8]) -> Vec<(Vec<u8>, u64)> {
    let mut out = Vec::new();
    let mut offset = 0usize;
    while let Some(end) = data
        .get(offset..)
        .and_then(|r| r.iter().position(|b| *b == 0))
    {
        let item = data.get(offset..offset + end).unwrap_or_default().to_vec();
        offset += end + 1;
        out.push((item, offset as u64));
    }
    out
}

/// `sort -z >"$out"` の失敗(番号つき)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SortFail {
    /// bash が書き込み用に開けない。
    Open(i32),
    /// 行を渡している途中の書き出しの失敗。
    Write(i32),
    /// 最後の書き出しの失敗。
    Flush(i32),
}

/// GNU `sort` と同じ書き方(1 行を 1 回の `fwrite` で渡す。溜める大きさは `st_blksize`)で書く。失敗の文が、
/// 溜めた物を途中で書き出したか、最後に書き出したかで変わるため。
pub(super) fn write_sorted(out: &[u8], rows: &[Vec<u8>]) -> Result<(), SortFail> {
    use dev_workflow_platform::implement_guard as os;
    use std::io::Write;
    use std::os::unix::fs::MetadataExt;
    let number = |error: std::io::Error| error.raw_os_error().unwrap_or(os::errno::EIO);
    let mut file = os::open_redirect(out, os::Redirect::Write)
        .map(std::fs::File::from)
        .map_err(|error| SortFail::Open(number(error)))?;
    let block = file
        .metadata()
        .ok()
        .and_then(|meta| usize::try_from(meta.blksize()).ok())
        .filter(|size| *size > 0)
        .unwrap_or(4096);
    let mut pending: Vec<u8> = Vec::with_capacity(block);
    // 最初の `fwrite` まで、溜める所は無い(空きは 0)。
    let mut allocated = false;
    for row in rows {
        let free = if allocated { block - pending.len() } else { 0 };
        let (head, rest) = row.split_at(row.len().min(free));
        pending.extend_from_slice(head);
        allocated = true;
        if rest.is_empty() {
            continue;
        }
        file.write_all(&pending)
            .map_err(|error| SortFail::Write(number(error)))?;
        pending.clear();
        let (direct, tail) = rest.split_at(rest.len() - rest.len() % block);
        file.write_all(direct)
            .map_err(|error| SortFail::Write(number(error)))?;
        pending.extend_from_slice(tail);
    }
    file.write_all(&pending)
        .map_err(|error| SortFail::Flush(number(error)))
}

impl Take<'_> {
    /// `in_scope`(タスク本文は除外より優先する)。
    pub fn in_scope(&self, rel: &[u8]) -> bool {
        if rel == self.g.taskmd_rel.as_slice() || rel == self.g.taskmd_sel_rel.as_slice() {
            return true;
        }
        let excl = &self.g.excl;
        !(rel == excl.as_slice() || (rel.starts_with(excl) && rel.get(excl.len()) == Some(&b'/')))
    }

    /// `enumerate_untracked <out>`(真は `return 0`)。
    pub fn enumerate_untracked(&mut self, out: &[u8]) -> Flow<bool> {
        // local out="$1" f
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local(&["f"]);
        let result = self.enumerate_untracked_body(out);
        self.vars.leave();
        result
    }

    fn enumerate_untracked_body(&mut self, out: &[u8]) -> Flow<bool> {
        let ok = self.config.budget.reserve_git(1);
        self.sync_budget();
        if !ok {
            self.g.collect_err = "設定本文の読取予算を超える".as_bytes().to_vec();
            let err = self.g.collect_err.clone();
            self.set("COLLECT_ERR", &err);
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        let raw = [work.as_slice(), b"/untracked.raw.z"].concat();
        let mut launch = Launch::new(
            sites::UNTRACKED_LS_FILES.line,
            self.guard_form(false),
            b"git",
            argv(&[GIT_PRE, &[b"ls-files", b"-o", b"--exclude-standard", b"-z"]]),
        );
        launch.stdout = Out::File(raw.clone());
        launch.stderr = Out::File([work.as_slice(), b"/git.err"].concat());
        launch.fork_line = sites::GUARD_GIT.line;
        if self.foreground(launch, "ls-files-other")? != 0 {
            self.g.collect_err = "ls-files -o が失敗した".as_bytes().to_vec();
            let err = self.g.collect_err.clone();
            self.set("COLLECT_ERR", &err);
            return Ok(false);
        }
        // while … done 3<"$WORK/untracked.raw.z" </dev/null >"$WORK/untracked.sel.z"(選んだ物はメモリ)
        let read = match fault(self.shell, "fail:open:untracked-raw") {
            Some(errno) => Data::Open(errno),
            None => read_data(&raw, None),
        };
        // 途中で読めないとき、旧版は `read` の文を出して、読めた所までで続ける。
        if matches!(read, Data::Read(..)) {
            self.shell
                .loop_notice(sites::LOOP_UNTRACKED_RAW, &raw, &read);
        }
        let data = match read {
            Data::Read(data, _) => data,
            Data::Open(errno) => {
                // `done 3<"$WORK/untracked.raw.z" … >"$WORK/untracked.sel.z"` の 3< を開けない: ループも
                // >untracked.sel.z も走らない。続く `sort -z <"$WORK/untracked.sel.z"` の < も開けず(無い)、
                // `一覧を並べ替えられない` で止まる。
                self.shell
                    .redirect_error(sites::UNTRACKED_SELECT_LOOP.line, &raw, errno);
                let sel = [work.as_slice(), b"/untracked.sel.z"].concat();
                self.vars.remake_at(sites::UNTRACKED_SELECT_LOOP.line);
                self.shell.redirect_error(
                    sites::UNTRACKED_SORT.line,
                    &sel,
                    dev_workflow_platform::implement_guard::errno::ENOENT,
                );
                self.shell.tool_point("sort")?;
                self.g.collect_err = "一覧を並べ替えられない".as_bytes().to_vec();
                let err = self.g.collect_err.clone();
                self.set("COLLECT_ERR", &err);
                return Ok(false);
            }
        };
        let mut selected: Vec<Vec<u8>> = Vec::new();
        for (f, _) in nul_entries(&data) {
            self.vars.mark();
            self.set("f", &f);
            if self.in_scope(&f) {
                selected.push(f);
            }
        }
        self.vars.mark();
        self.set("f", b"");
        // LC_ALL=C sort -z <sel >"$out"
        selected.sort();
        for item in &mut selected {
            item.push(0);
        }
        let written = match fault(self.shell, "fail:sort") {
            Some(_) => false,
            None => match write_sorted(out, &selected) {
                Ok(()) => true,
                Err(fail) => {
                    self.shell.sort_notice(out, fail);
                    false
                }
            },
        };
        // `LC_ALL=C sort -z`(一時の代入つきの親の命令): 後で関数の始まりの行で作り直す。
        self.vars.remake_at(sites::UNTRACKED_SELECT_LOOP.line);
        self.shell.tool_point("sort")?;
        if !written {
            self.g.collect_err = "一覧を並べ替えられない".as_bytes().to_vec();
            let err = self.g.collect_err.clone();
            self.set("COLLECT_ERR", &err);
            return Ok(false);
        }
        // 集め終えた後に作り直し、集めている間に設定の名前が変わっていないことを確かめる。
        let reason = if !self.reserve_guard_env() {
            "設定本文の読取予算を超える"
        } else {
            let (top, before) = (self.g.top.clone(), self.g.top_env.clone());
            if self.same_guard_env(&top, &before)? {
                return Ok(true);
            }
            "集めている間に git の設定が変わった"
        };
        self.g.collect_err = reason.as_bytes().to_vec();
        self.set("COLLECT_ERR", reason);
        Ok(false)
    }

    /// `done 3<"$WORK/untracked.z" </dev/null` の一覧。開けなければ ERR の罠で終わる。途中で読めなければ、
    /// `read` の文を出して、読めた所までで続ける(一覧を作った後にも git を起動するので、替わりうる)。
    fn listed(&mut self, site: sites::Site, lines: sites::Loop, list: &[u8]) -> Flow<Vec<u8>> {
        let read = read_data(list, None);
        self.shell.loop_notice(lines, list, &read);
        match read {
            Data::Read(data, _) => Ok(data),
            Data::Open(_) => Err(self.shell.err_trap(1, site.err_line)),
        }
    }

    /// 上限の検査 :2683-2698(`n_ent`・`total`)。
    pub fn limit_check(&mut self, list: &[u8]) -> Flow<(u64, u64)> {
        let data = self.listed(sites::TAKE_LIMIT_LOOP, sites::LOOP_TAKE_LIMIT, list)?;
        let mut entries: u64 = 0;
        let mut total: u64 = 0;
        for (f, _) in nul_entries(&data) {
            self.vars.mark();
            self.set("f", &f);
            entries += 1;
            self.set_num("n_ent", entries);
            if f.last() != Some(&b'/') {
                let p = [b"./".as_slice(), f.as_slice()].concat();
                if !paths::is_link(&p) && paths::is_file(&p) {
                    self.parent_fork(2692);
                    let size = self.stat_size(&p, "limit")?.unwrap_or(0);
                    self.set_num("sz", size);
                    total += size;
                    self.set_num("total", total);
                }
            }
            if entries > MAX_ENTRIES || total > MAX_BYTES {
                let text = format!(
                    "退避の上限を超えた(上限: {MAX_ENTRIES} 件・{MAX_BYTES} バイト。.gitignore が薄い可能性がある)"
                );
                return Err(degrade(self.shell, "over-limit", text.as_bytes()));
            }
        }
        self.vars.mark();
        self.set("f", b"");
        Ok((entries, total))
    }

    /// `cp -a -- <元> <先>`(決定 Q1。旧版と同じ形で起動する)。戻り値は cp の終了値。
    pub fn copy_archive(
        &mut self,
        line: u32,
        src: &[u8],
        dst: &[u8],
        stderr: Out,
        notice: sites::Notice,
        label: &str,
    ) -> Flow<i32> {
        let mut launch = Launch::new(
            line,
            Form::Foreground,
            b"cp",
            vec![b"-a".to_vec(), b"--".to_vec(), src.to_vec(), dst.to_vec()],
        );
        launch.stderr = stderr;
        launch.notice = Some(notice);
        self.foreground(launch, &format!("cp-{label}"))
    }

    /// `build_row <f> <how>`(`ROW_KIND`・`ROW_MODE`・`ROW_VAL`)。
    pub fn build_row(&mut self, f: &[u8], how: How) -> Flow<()> {
        // local f="$1" how="$2" p="./$1" dest ddir lnk h
        self.vars.enter();
        self.vars.local_set("f", f);
        self.vars.local_set("how", how.name());
        let p = [b"./".as_slice(), f].concat();
        self.vars.local_set("p", &p);
        self.vars.local(&["dest", "ddir", "lnk", "h"]);
        let result = self.build_row_body(f, &p, how);
        self.vars.leave();
        result
    }

    /// `ROW_KIND=l; ROW_VAL="$(path_field "$lnk")"`。
    fn set_link_row(&mut self, link: &[u8]) {
        self.set_row(b"l", None);
        self.parent_fork(2277);
        self.g.row_val = path_field(link);
        let val = self.g.row_val.clone();
        self.set("ROW_VAL", &val);
    }

    fn set_row(&mut self, kind: &[u8], val: Option<&[u8]>) {
        self.g.row_kind = kind.to_vec();
        self.set("ROW_KIND", kind);
        if let Some(val) = val {
            self.g.row_val = val.to_vec();
            self.set("ROW_VAL", val);
        }
    }

    fn build_row_body(&mut self, f: &[u8], p: &[u8], how: How) -> Flow<()> {
        self.set_row(b"u", Some(b"-"));
        // ROW_MODE="$(stat_mode …)"(コマンド置換の fork で export の配列を作り直す)。
        self.parent_fork(2262);
        let mode = self.stat_mode(p, "row")?.unwrap_or_else(|| b"-".to_vec());
        self.g.row_mode.clone_from(&mode);
        self.set("ROW_MODE", &mode);
        if f.last() == Some(&b'/') {
            self.set_row(b"o", None);
            return Ok(());
        }
        match how {
            How::Take => self.backup_row(f, p),
            How::Compare => self.current_row(p),
        }
    }

    /// `build_row … compare` の残り。退避しないので、`cp` を起動せず、フォルダも作らない。
    fn current_row(&mut self, p: &[u8]) -> Flow<()> {
        if paths::is_link(p) {
            if let Some(link) = self.read_link(p)? {
                self.set("lnk", &link);
                self.set_link_row(&link);
            }
        } else if !paths::exists(p) {
            // 列挙の後に消えた(`u` のまま)。
        } else if !paths::is_file(p) {
            self.set_row(b"o", None);
        } else if paths::readable(p) {
            self.parent_fork(2286);
            let digest = self.sha256_file(p, "row")?.unwrap_or_default();
            self.set("h", &digest);
            if !digest.is_empty() {
                self.set_row(b"f", Some(&digest));
            }
        }
        Ok(())
    }

    /// `build_row … take` の残り(`files/` へ退避して、退避した側のハッシュを取る)。
    fn backup_row(&mut self, f: &[u8], p: &[u8]) -> Flow<()> {
        let dest = [self.shell.take.new_state.as_slice(), b"/files/", f].concat();
        self.set("dest", &dest);
        let ddir = match dest.iter().rposition(|b| *b == b'/') {
            Some(slash) => dest.get(..slash).unwrap_or_default().to_vec(),
            None => dest.clone(),
        };
        self.set("ddir", &ddir);
        let made = self.g.made_dir.get_or_insert_with(Assoc::new);
        let key = [b":".as_slice(), ddir.as_slice()].concat();
        if !made.contains(&key) {
            if !self.mkdir_p(2268, std::slice::from_ref(&ddir), "row", true)? {
                return Ok(());
            }
            self.g
                .made_dir
                .get_or_insert_with(Assoc::new)
                .insert(&key, ());
        }
        if paths::is_link(p) {
            let Some(link) = self.read_link(p)? else {
                return Ok(());
            };
            self.set("lnk", &link);
            if self.copy_archive(
                sites::ROW_CP_LINK.line,
                p,
                &dest,
                Out::DevNull,
                sites::NOTICE_CP_ROW,
                "link",
            )? != 0
            {
                return Ok(());
            }
            self.set_link_row(&link);
        } else if !paths::exists(p) {
            return Ok(());
        } else if !paths::is_file(p) {
            self.set_row(b"o", None);
        } else if !paths::readable(p) {
            return Ok(());
        } else {
            if self.copy_archive(
                sites::ROW_CP_FILE.line,
                p,
                &dest,
                Out::DevNull,
                sites::NOTICE_CP_ROW,
                "file",
            )? != 0
            {
                self.parent_fork(2283);
                let _ = std::fs::remove_file(path(&dest));
                self.shell.tool_point("rm-row")?;
                return Ok(());
            }
            let digest = self.sha256_file(&dest, "row")?.unwrap_or_default();
            self.set("h", &digest);
            if digest.is_empty() {
                return Ok(());
            }
            self.set_row(b"f", Some(&digest));
        }
        Ok(())
    }

    /// 退避のループ :2714-2722(`done 3<"$WORK/untracked.z" </dev/null`)。`UNREADABLE` を返す。
    pub fn backup_entries(&mut self, list: &[u8]) -> Flow<u64> {
        let data = self.listed(sites::TAKE_BACKUP_LOOP, sites::LOOP_TAKE_BACKUP, list)?;
        let reader = open_high_read(list);
        let manifest = [self.shell.take.new_state.as_slice(), b"/manifest.tsv"].concat();
        let mut unreadable: u64 = 0;
        for (f, position) in nul_entries(&data) {
            self.vars.mark();
            self.set("f", &f);
            let saved = std::mem::take(&mut self.loop_fds);
            if let Some(reader) = &reader {
                self.loop_fds = vec![(3, reader.as_raw_fd(), position)];
            }
            let result = self.build_row(&f, How::Take);
            self.loop_fds = saved;
            result?;
            let pf = manifest_field(&f);
            self.set("pf", &pf);
            let (kind, mode, val) = (
                self.g.row_kind.clone(),
                self.g.row_mode.clone(),
                self.g.row_val.clone(),
            );
            let written = self.with_stdout(
                sites::TAKE_MANIFEST_ROW.line,
                &manifest,
                true,
                "manifest-row",
                &mut |take| {
                    take.printf(
                        sites::TAKE_MANIFEST_ROW,
                        &[
                            Part::Arg(&kind),
                            Part::Text(b"\t"),
                            Part::Arg(&mode),
                            Part::Text(b"\t"),
                            Part::Arg(&val),
                            Part::Text(b"\t"),
                            Part::Arg(&pf),
                            Part::Text(b"\n"),
                        ],
                    )
                },
            )?;
            if written.is_none() {
                return Err(self.shell.err_trap(1, sites::TAKE_MANIFEST_ROW.line));
            }
            if kind == b"u" {
                unreadable += 1;
                self.set_num("unreadable", unreadable);
                let mut line = b"NOTE: unreadable ".to_vec();
                line.extend_from_slice(&pf);
                self.shell.echo_err(sites::TAKE_UNREADABLE_NOTE, &line)?;
            }
        }
        self.vars.mark();
        self.set("f", b"");
        Ok(unreadable)
    }
}
