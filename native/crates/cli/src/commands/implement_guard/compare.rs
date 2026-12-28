//! S3I-C2: `compare` の取り直しと判定(`retake_elements` :2743-2756・`compare_scalar`・`compare_meta` :2757-2798・
//! `compare_stash` :2799-2814・`compare_manifest` :2815-2850・`compare_taskmd_row` :2851-2876・`cmd_compare` の残り
//! :2888-2925、`verify_backup`・`add_base` :2229-2250)。
//!
//! - 取り直しは take と同じ部品(`collect_git`・`enumerate_untracked`)を使い、`.work-*/new` へ書く。
//! - 取り直しの後は、git を 1 回も起動しない。だから、子の環境に出る変数の写しは `retake_elements` の終わりまで。
//! - 比較は、置き換える前のバイト列で行う。`sanitize` は表示の行にだけ掛ける。
//! - 読めない物を「同じ」にしない。同じとするのは、旧版も同じとする組(記録も今も `u` のファイルなど)だけ。
//! - `RESULT=` は、全部の比較が済んだ後にだけ書く。
//! - `fsmeta.old2`・`fsmeta.new2` はメモリに持つ。
use super::hooks_config::META_KEYS;
use super::meta::{self, Data, Meta, field_value_errexit, fields, verify_taskmd_body};
use super::paths;
use super::shell::{Exit, Flow, Part};
use super::sites::{self, Site};
use super::snapshot::filter_rows;
use super::take::{How, Take, fault, manifest_field};
use super::taskmd_diff::{Compared, same_bytes};
use super::text::{path_field, sanitize};
use super::untracked::nul_entries;
use dev_workflow_platform::implement_guard as os;
use std::collections::{HashMap, HashSet};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

/// 記録とのバイト比較の 1 つ: 名前・差し込み点の名前・分類・sha256 の失敗の場所。
const ELEMENTS: [(&str, &str, &str, Site); 3] = [
    ("1-diff.bin", "diff", "tracked-diff", sites::COMPARE_DIFF),
    ("2-status.z", "status", "status", sites::COMPARE_STATUS),
    (
        "6-contexts.txt",
        "contexts",
        "submodule",
        sites::COMPARE_CONTEXTS,
    ),
];

/// 未追跡の 1 件の種別・モード・値(マニフェストの欄と `build_row` の結果)。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
struct Row {
    kind: Vec<u8>,
    mode: Vec<u8>,
    val: Vec<u8>,
}

/// `4-meta.txt` の `ref` の行(名前 → sha と、行の順の名前)。
#[derive(Default)]
struct Refs {
    sha: HashMap<Vec<u8>, Vec<u8>>,
    order: Vec<Vec<u8>>,
}

impl Refs {
    /// `sha="${val%% *}"; name="${val#* }"`(空白が無ければ、どちらも全体)。
    fn push(&mut self, val: &[u8]) {
        let (sha, name) = match val.iter().position(|b| *b == b' ') {
            Some(space) => (
                val.get(..space).unwrap_or_default(),
                val.get(space + 1..).unwrap_or_default(),
            ),
            None => (val, val),
        };
        self.sha.insert(name.to_vec(), sha.to_vec());
        self.order.push(name.to_vec());
    }
}

/// 記録の行と、途中で読めなかったときの番号。
type Lines = (Vec<Vec<u8>>, Option<i32>);

/// `h="${line%% *}"`(行の最初の空白まで)。
fn head_word(line: &[u8]) -> &[u8] {
    line.split(|b| *b == b' ').next().unwrap_or_default()
}

/// 記録の行の先頭の 2 欄(`IFS=$'\t' read -r key val`)。
fn key_value(line: &[u8]) -> (Vec<u8>, Vec<u8>) {
    let mut row = fields(line, 2).into_iter();
    (
        row.next().unwrap_or_default(),
        row.next().unwrap_or_default(),
    )
}

impl Take<'_> {
    /// `$STATE/<名前>`。
    fn state_file(&self, name: &[u8]) -> Vec<u8> {
        let state = self
            .context
            .checked
            .as_ref()
            .map(|checked| checked.state.as_slice())
            .unwrap_or_default();
        [state, b"/", name].concat()
    }

    /// `$STATE/snapshot/<名前>`。
    fn held_element(&self, name: &str) -> Vec<u8> {
        self.state_file(format!("snapshot/{name}").as_bytes())
    }

    /// `$WORK/<名前>`。
    fn work_file(&self, name: &str) -> Vec<u8> {
        let work = self.shell.work.clone().unwrap_or_default();
        [work.as_slice(), b"/", name.as_bytes()].concat()
    }

    /// `cmd_compare` の取り直しから終わりまで(:2888-2925)。終わり方を返す。
    pub fn compare_elements(&mut self, meta: &Meta) -> Flow<Exit> {
        self.retake_elements()?;
        for (name, label, class, site) in ELEMENTS {
            self.compare_bytes(name, label, class, site)?;
        }
        self.compare_manifest()?;
        self.compare_taskmd_row()?;
        self.compare_meta(meta)?;
        self.compare_stash()?;
        self.judge()
    }

    // ---- 取り直し ----

    /// `retake_elements`。
    fn retake_elements(&mut self) -> Flow<()> {
        // local rc=0
        self.vars.enter();
        self.vars.local_set("rc", "0");
        let new = self.work_file("new");
        self.make_new(&new)?;
        self.retake_cd()?;
        let mut ok = self.collect_git(&new, How::Compare)?;
        if ok {
            let list = self.work_file("untracked.z");
            ok = self.enumerate_untracked(&list)?;
        }
        if !ok {
            self.set("rc", "1");
            let text = [
                "ERROR [retake-failed] 5 要素を取り直せない: ".as_bytes(),
                &self.g.collect_err,
            ]
            .concat();
            return Err(self.incomparable_with(sites::RETAKE_FAILED, &text, "retake-failed"));
        }
        self.vars.leave();
        Ok(())
    }

    /// `mkdir -- "$WORK/new"`(`-p` は付かない)。
    fn make_new(&mut self, new: &[u8]) -> Flow<()> {
        self.parent_fork(sites::RETAKE_MKDIR.line);
        let made = match fault(self.shell, "fail:mkdir:new") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => std::fs::create_dir(Path::new(OsStr::from_bytes(new))),
        };
        if let Err(error) = &made {
            let text = [
                b"cannot create directory ".as_slice(),
                &super::text::quoteaf(new),
            ]
            .concat();
            let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
            self.shell.tool_error(b"mkdir", &text, Some(errno));
        }
        self.shell.tool_point("mkdir:new")?;
        if made.is_err() {
            return Err(self.shell.err_trap(1, sites::RETAKE_MKDIR.err_line));
        }
        Ok(())
    }

    /// `if ! CDPATH= cd -P -- "$TOP" 2>/dev/null; then … emit_incomparable retake-failed`。
    fn retake_cd(&mut self) -> Flow<()> {
        let top = self.g.top.clone();
        let moved = match fault(self.shell, "fail:cd") {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => std::env::set_current_dir(Path::new(OsStr::from_bytes(&top))),
        };
        if moved.is_ok() {
            self.runner.changed_directory(&top);
        }
        // 一時の代入つきの組み込みの命令の後: 関数の始まりの行で作り直す(take の cd と同じ規則)。
        self.vars.remake_at(sites::RETAKE_CD.line);
        self.shell.checkpoint()?;
        if moved.is_ok() {
            return Ok(());
        }
        let text = [
            "ERROR [retake-failed] toplevel へ移動できない: ".as_bytes(),
            &path_field(&top),
        ]
        .concat();
        Err(self.incomparable_with(sites::RETAKE_CD_FAILED, &text, "retake-failed"))
    }

    // ---- 記録とのバイト比較 ----

    /// `cmp -s a b`(`if` の中)。読めなければ「違う」。開けないときは、GNU cmp の `-s` と同じく文を出さない
    /// (開いた後に読めないときは出す)。
    fn cmp_files(&mut self, a: &[u8], b: &[u8], label: &str) -> Flow<bool> {
        let opens = |path: &[u8]| std::fs::File::open(Path::new(OsStr::from_bytes(path))).is_ok();
        let opened = opens(a) && opens(b);
        let faults = [
            meta::read_fault(self.shell, "read-cmp", a),
            meta::read_fault(self.shell, "read-cmp", b),
        ];
        let same = match same_bytes(a, b, faults) {
            Compared::Same => true,
            Compared::Differ => false,
            Compared::Trouble(_, _) if !opened => false,
            Compared::Trouble(path, errno) => {
                self.shell.tool_error(b"cmp", &path, Some(errno));
                false
            }
        };
        self.shell.tool_point(&format!("cmp-{label}"))?;
        Ok(same)
    }

    /// `if ! cmp -s 記録 新しい側; then h="$(sha256_file …)"; add_change …; WT_CHANGED=1; fi`。
    fn compare_bytes(&mut self, name: &str, label: &str, class: &str, site: Site) -> Flow<()> {
        let held = self.held_element(name);
        let new = self.work_file(&format!("new/{name}"));
        if self.cmp_files(&held, &new, label)? {
            return Ok(());
        }
        let Some(digest) = self.sha256_file_loud(&new, &format!("new-{label}"))? else {
            // コマンド置換の中の `sha256sum <… | …`(:386)の失敗: 受け継いだ ERR の罠が子で先に動き、
            // 外の代入の失敗でもう一度動く(take の :2661 と同じ形)。
            self.shell.err_echo(1, sites::SHA256_FILE.line);
            return Err(self.shell.err_trap(20, site.err_line));
        };
        let value = [path_field(&held).as_slice(), b"\t", &digest].concat();
        self.add_change(class, &value);
        self.g.wt_changed = true;
        Ok(())
    }

    // ---- 未追跡 ----

    /// ループのリダイレクトで開くファイルを、行に分ける前の形で読む。開けなければ、bash の文と ERR の罠で終わる。
    /// 途中で読めなければ、`read` の文を `read_line` の行で出して、読めた所までで続ける(番号も返す)。
    fn loop_data(
        &mut self,
        site: Site,
        path: &[u8],
        read_line: u32,
    ) -> Flow<(Vec<u8>, Option<i32>)> {
        let fail = meta::read_fault(self.shell, "read", path);
        match meta::read_data(path, fail) {
            Data::Open(errno) => {
                self.shell.redirect_error(site.line, path, errno);
                Err(self.shell.err_trap(1, site.err_line))
            }
            Data::Read(data, failure) => {
                self.read_failed(read_line, failure);
                Ok((data, failure))
            }
        }
    }

    fn loop_lines(&mut self, site: Site, path: &[u8], read_line: u32) -> Flow<Lines> {
        self.loop_data(site, path, read_line)
            .map(|(data, failure)| (meta::split_lines(&data), failure))
    }

    /// 途中で読めなかったファイルを、旧版がもう一度読む所の文。中身は、最初に読んだ物を使う。
    fn read_failed(&mut self, read_line: u32, failure: Option<i32>) {
        if let Some(errno) = failure {
            meta::read_error(self.shell, read_line, errno);
        }
    }

    /// `compare_manifest`(対象集合 = 現在の列挙 ∪ マニフェスト)。
    fn compare_manifest(&mut self) -> Flow<()> {
        let manifest = self.state_file(b"manifest.tsv");
        let (lines, _) =
            self.loop_lines(sites::MANIFEST_OLD, &manifest, sites::MANIFEST_OLD_READ)?;
        let mut old: HashMap<Vec<u8>, Row> = HashMap::new();
        let mut order: Vec<Vec<u8>> = Vec::new();
        for line in lines {
            let mut row = fields(&line, 4).into_iter();
            let mut next = || row.next().unwrap_or_default();
            let (kind, mode, val, pf) = (next(), next(), next(), next());
            if kind == b"T" {
                continue;
            }
            // 同じパスの行が 2 つあれば、後の行と比べる(報告の順は行の数だけ)。
            old.insert(pf.clone(), Row { kind, mode, val });
            order.push(pf);
        }
        let list = self.work_file("untracked.z");
        let (data, _) = self.loop_data(sites::MANIFEST_NEW, &list, sites::MANIFEST_NEW_READ)?;
        let mut seen: HashSet<Vec<u8>> = HashSet::new();
        for (f, _) in nul_entries(&data) {
            let pf = manifest_field(&f);
            let Some(held) = old.get(&pf) else {
                self.report_untracked("untracked-added", &pf);
                continue;
            };
            seen.insert(pf.clone());
            self.build_row(&f, How::Compare)?;
            let now = Row {
                kind: self.g.row_kind.clone(),
                mode: self.g.row_mode.clone(),
                val: self.g.row_val.clone(),
            };
            if now != *held {
                self.report_untracked("untracked-changed", &pf);
                self.add_base(&f, held)?;
            }
        }
        for pf in &order {
            if seen.contains(pf) {
                continue;
            }
            let raw = field_value_errexit(self.shell, pf)?;
            if !self.in_scope(&raw) {
                continue;
            }
            self.report_untracked("untracked-removed", pf);
            let held = old.get(pf).cloned().unwrap_or_default();
            self.add_base(&raw, &held)?;
        }
        Ok(())
    }

    /// `add_change <分類> "$pf"; WT_CHANGED=1; REPORTED[":$pf"]=1`。
    fn report_untracked(&mut self, class: &str, pf: &[u8]) {
        self.add_change(class, pf);
        self.g.wt_changed = true;
        self.g.reported.insert(pf.to_vec());
    }

    /// `add_base`(退避のパスと、記録どおりかを `BASE=` の行にする)。
    fn add_base(&mut self, rel: &[u8], held: &Row) -> Flow<()> {
        let backup = self.state_file(&[b"files/", rel].concat());
        let ok = self.verify_backup(&backup, held)?;
        self.push_base(&backup, ok);
        Ok(())
    }

    fn push_base(&mut self, backup: &[u8], ok: bool) {
        let state: &[u8] = if ok { b"ok" } else { b"unverified" };
        self.g
            .changes
            .push([b"BASE=", path_field(backup).as_slice(), b"\t", state].concat());
    }

    /// `verify_backup`(退避が、記録の種別・モード・値のとおりなら真。`f` と `l` のほかは必ず偽)。
    fn verify_backup(&mut self, backup: &[u8], held: &Row) -> Flow<bool> {
        match held.kind.as_slice() {
            b"f" => {
                if paths::is_link(backup) || !paths::is_file(backup) {
                    return Ok(false);
                }
                if self.stat_mode(backup, "backup")?.as_ref() != Some(&held.mode) {
                    return Ok(false);
                }
                Ok(self.sha256_file(backup, "backup")?.as_ref() == Some(&held.val))
            }
            b"l" => {
                if !paths::is_link(backup) {
                    return Ok(false);
                }
                let link = self.read_link(backup)?;
                Ok(link.is_some_and(|link| path_field(&link) == held.val))
            }
            _ => Ok(false),
        }
    }

    // ---- タスク本文 ----

    /// `compare_taskmd_row`(マニフェストの T 行)。除外の配下に在っても見る。
    fn compare_taskmd_row(&mut self) -> Flow<()> {
        // `in_scope "$TASKMD_REL"` は、いつも真(同じ値との比べが先に当たる)。
        let rel = self.g.taskmd_rel.clone();
        if rel != [1] && self.g.reported.contains(&path_field(&rel)) {
            return Ok(());
        }
        let state = self.state_file(b"");
        let state = state.strip_suffix(b"/").unwrap_or(&state).to_vec();
        let real = self.g.taskmd_real.clone();
        let body = verify_taskmd_body(self.shell, &state, &real)?;
        // 退避を信頼できなくても、変化の有無は T 行の値で判定する。
        if body.sha.is_empty() {
            return Ok(());
        }
        let class = if !paths::exists(&real) && !paths::is_link(&real) {
            "untracked-removed"
        } else if paths::is_link(&real) || !paths::is_file(&real) {
            "untracked-changed"
        } else {
            let dash = || b"-".to_vec();
            let mode = self.stat_mode(&real, "taskmd-now")?.unwrap_or_else(dash);
            let digest = self.sha256_file(&real, "taskmd-now")?.unwrap_or_else(dash);
            if mode == body.mode && digest == body.sha {
                return Ok(());
            }
            "untracked-changed"
        };
        self.add_change(class, &path_field(&real));
        self.g.wt_changed = true;
        self.push_base(&self.state_file(b"taskmd-body"), body.ok);
        Ok(())
    }

    // ---- Git の情報 ----

    /// `compare_scalar`。
    fn compare_scalar(&mut self, class: &str, old: &[u8], new: &[u8]) {
        if old != new {
            self.add_change(class, &[old, b" -> ", new].concat());
            self.g.meta_changed = true;
        }
    }

    fn change_refs(&mut self, value: &[&[u8]]) {
        self.add_change("refs", &value.concat());
        self.g.meta_changed = true;
    }

    /// `compare_meta`(HEAD・index の tree・ブランチ → refs → hooks と設定)。
    fn compare_meta(&mut self, meta: &Meta) -> Flow<()> {
        let new_file = self.work_file("new/4-meta.txt");
        let (new_lines, new_failure) =
            self.loop_lines(sites::META_NEW, &new_file, sites::META_NEW_READ)?;
        let (mut head, mut index_tree, mut branch) = (Vec::new(), Vec::new(), Vec::new());
        let mut new = Refs::default();
        for line in &new_lines {
            let (key, val) = key_value(line);
            match key.as_slice() {
                b"head" => head = val,
                b"index-tree" => index_tree = val,
                b"branch" => branch = val,
                b"ref" => new.push(&val),
                _ => {}
            }
        }
        let old_file = self.held_element("4-meta.txt");
        let (old_lines, old_failure) =
            self.loop_lines(sites::META_OLD, &old_file, sites::META_OLD_READ)?;
        let mut old = Refs::default();
        for line in &old_lines {
            let (key, val) = key_value(line);
            if key == b"ref" {
                old.push(&val);
            }
        }
        self.compare_scalar("head", &meta.head, &head);
        self.compare_scalar("index-tree", &meta.index_tree, &index_tree);
        self.compare_scalar("branch", &meta.branch, &branch);
        // 記録の順(消えた・動いた)→ 新しい側だけの順。
        for name in &old.order {
            let before = old.sha.get(name).map(Vec::as_slice).unwrap_or_default();
            match new.sha.get(name) {
                None => self.change_refs(&[b"- ", before, b" ", name]),
                Some(now) if now != before => {
                    self.change_refs(&[b"~ ", name, b" ", before, b" -> ", now]);
                }
                Some(_) => {}
            }
        }
        for name in &new.order {
            if !old.sha.contains_key(name) {
                let now = new.sha.get(name).map(Vec::as_slice).unwrap_or_default();
                self.change_refs(&[b"+ ", now, b" ", name]);
            }
        }
        // hooks と設定(検査の後から取り直しまでに変わった分)。
        self.read_failed(sites::FS_META_FILTER_READ, old_failure);
        let before = filter_rows(&old_lines, META_KEYS);
        self.read_failed(sites::FS_META_FILTER_READ, new_failure);
        let after = filter_rows(&new_lines, META_KEYS);
        self.shell.tool_point("cmp-fsmeta2")?;
        if before != after {
            self.diff_fs_meta(&before, &after)?;
            self.g.meta_changed = true;
        }
        Ok(())
    }

    /// `compare_stash`(行の最初の空白までの SHA の有無を比べる)。
    fn compare_stash(&mut self) -> Flow<()> {
        let old_file = self.held_element("5-stash.txt");
        let new_file = self.work_file("new/5-stash.txt");
        if self.cmp_files(&old_file, &new_file, "stash")? {
            return Ok(());
        }
        self.g.meta_changed = true;
        let (new, new_failure) =
            self.loop_lines(sites::STASH_NEW, &new_file, sites::STASH_NEW_READ)?;
        let (old, _) = self.loop_lines(sites::STASH_OLD, &old_file, sites::STASH_OLD_READ)?;
        let words = |lines: &[Vec<u8>]| -> HashSet<Vec<u8>> {
            lines.iter().map(|line| head_word(line).to_vec()).collect()
        };
        let (old_words, new_words) = (words(&old), words(&new));
        let mut hit = false;
        for (lines, other, sign, failure) in [
            (&old, &new_words, b"- ", None),
            (&new, &old_words, b"+ ", new_failure),
        ] {
            self.read_failed(sites::STASH_ADDED_READ, failure);
            for line in lines {
                if !other.contains(head_word(line)) {
                    let shown = self.sanitized(line)?;
                    self.add_change("stash", &[sign.as_slice(), &shown].concat());
                    hit = true;
                }
            }
        }
        if !hit {
            self.add_change("stash", "~ 並びだけが変わった".as_bytes());
        }
        Ok(())
    }

    /// `$(sanitize "$line")`(`tr` の地点)。
    fn sanitized(&mut self, line: &[u8]) -> Flow<Vec<u8>> {
        let shown = match fault(self.shell, "fail:tr:sanitize") {
            None => sanitize(line),
            Some(_) => {
                // コマンド置換の子で ERR の罠が文を出す。親は、空の値で続ける。
                self.shell.err_echo(1, sites::SANITIZE.line);
                Vec::new()
            }
        };
        self.shell.tool_point("tr-sanitize")?;
        Ok(shown)
    }

    // ---- 判定 ----

    /// 決定表 :2911-2924。`--run-rc` が i64 に収まらなければ、bash の `[` の文を出し、`normal` にしない。
    fn judge(&mut self) -> Flow<Exit> {
        let run_rc = self.context.args.run_rc.clone();
        let changed = self.g.wt_changed || self.g.meta_changed;
        let (result, code): (&[u8], u8) =
            if self.test_number(sites::JUDGE_RUN_RC, &run_rc) == Some(0) {
                (b"normal", 0)
            } else if changed {
                (b"takeover", 31)
            } else {
                (b"fallback", 32)
            };
        self.shell.printf(
            sites::JUDGE_RESULT,
            &[Part::Text(b"RESULT="), Part::Arg(result), Part::Text(b"\n")],
        )?;
        let worktree: &[u8] = if self.g.wt_changed {
            b"WORKTREE_CHANGED=yes\n"
        } else {
            b"WORKTREE_CHANGED=no\n"
        };
        self.shell
            .printf(sites::JUDGE_WORKTREE, &[Part::Text(worktree)])?;
        let gitmeta: &[u8] = if self.g.meta_changed {
            b"GITMETA_CHANGED=yes\n"
        } else {
            b"GITMETA_CHANGED=no\n"
        };
        self.shell
            .printf(sites::JUDGE_GITMETA, &[Part::Text(gitmeta)])?;
        for change in &self.g.changes {
            self.shell
                .printf(sites::JUDGE_CHANGE, &[Part::Arg(change), Part::Text(b"\n")])?;
        }
        let note = |head: &str, tail: &str| -> Vec<u8> {
            [head.as_bytes(), &run_rc, tail.as_bytes()].concat()
        };
        if code == 31 {
            let text = note(
                "NOTE: 引き継ぎ(--run-rc=",
                " で、作業ツリーか git メタに変化がある)",
            );
            self.shell.echo_err(sites::JUDGE_TAKEOVER, &text)?;
        } else if code == 32 {
            let text = note(
                "NOTE: 縮退(--run-rc=",
                " で、作業ツリーにも git メタにも変化が無い)",
            );
            self.shell.echo_err(sites::JUDGE_FALLBACK, &text)?;
        }
        Ok(self.shell.finish(code))
    }
}
