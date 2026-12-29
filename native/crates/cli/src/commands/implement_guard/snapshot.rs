//! S3I-B: Git で取る 5 要素(Task 2.5)。`collect_git … take|compare` :2070-2174・`git_path_abs` :2049-2069・
//! `fs_meta_lines` :1968-1998・`hooks_listing` :1945-1959・`config_file_digest` :1960-1967。
//! 使い捨てのインデックス(`GIT_INDEX_FILE=.work/index.tmp`)を必ず通す。`hooks.list` はメモリに持つ。
//! `collect_git` は `||` の左辺で呼ばれるので、中では errexit が効かない(失敗は 1 つずつ拾う)。
use super::git::{Form, In, Launch, Out};
use super::meta::Data;
use super::paths;
use super::shell::{Flow, Part};
use super::sites;
use super::take::{DIFF_CFG, GIT_PRE, GIT_PRE_HOOKS, How, Take, argv, fault};
use super::text::path_field;
use sha2::{Digest, Sha256};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

fn hex(bytes: &[u8]) -> Vec<u8> {
    bytes
        .iter()
        .flat_map(|b| format!("{b:02x}").into_bytes())
        .collect()
}

/// `head -n 1 <file> | tr '[:cntrl:]' '?'`(コマンド置換の値)。
pub fn first_line_sanitized(data: &[u8]) -> Vec<u8> {
    let end = data
        .iter()
        .position(|b| *b == b'\n')
        .map_or(data.len(), |n| n + 1);
    data.get(..end)
        .unwrap_or_default()
        .iter()
        .map(|&b| if b < 0x20 || b == 0x7f { b'?' } else { b })
        .collect()
}

/// `while IFS= read -r line; do …; done <file` が読む行(改行で終わらない最後の行は読まない。NUL は落ちる)。
pub fn read_lines(data: &[u8]) -> Vec<Vec<u8>> {
    let mut out = Vec::new();
    let mut rest = data;
    while let Some(end) = rest.iter().position(|b| *b == b'\n') {
        out.push(
            rest.get(..end)
                .unwrap_or_default()
                .iter()
                .copied()
                .filter(|b| *b != 0)
                .collect(),
        );
        rest = rest.get(end + 1..).unwrap_or_default();
    }
    out
}

/// `find <dir> -mindepth 1 -print0 | LC_ALL=C sort -z`(リンクを辿らない)。2 つ目の値は、`find` が 1 で終わる失敗
/// (開けない・読めないフォルダ、lstat できないフォルダ〈r だけのフォルダの中〉)が有ったか。見えた名前は、失敗しても並べる。
fn find_sorted(dir: &[u8]) -> (Vec<Vec<u8>>, bool) {
    let mut out = Vec::new();
    let mut failed = false;
    let mut stack = vec![dir.to_vec()];
    while let Some(current) = stack.pop() {
        let Ok(entries) = std::fs::read_dir(path(&current)) else {
            failed = true;
            continue;
        };
        for entry in entries {
            let Ok(entry) = entry else {
                failed = true;
                continue;
            };
            let full = [current.as_slice(), b"/", entry.file_name().as_bytes()].concat();
            // find は、フォルダの一覧の種類(d_type)がフォルダの名前だけを lstat する
            let is_dir = match entry.file_type() {
                Ok(kind) if !kind.is_dir() => false,
                _ => std::fs::symlink_metadata(path(&full)).map_or_else(
                    |_| {
                        failed = true;
                        false
                    },
                    |meta| meta.is_dir(),
                ),
            };
            out.push(full.clone());
            if is_dir {
                stack.push(full);
            }
        }
    }
    out.sort();
    (out, failed)
}

/// 4-meta.txt の設定の行の鍵。
pub const CONFIG_KEYS: &[&[u8]] = &[
    b"config-path",
    b"config-digest",
    b"config-worktree-path",
    b"config-worktree-digest",
];

/// `while IFS=$'\t' read -r key rest; do case "$key" in <鍵>) printf '%s\t%s\n' "$key" "$rest"`。
pub fn filter_rows(lines: &[Vec<u8>], keys: &[&[u8]]) -> Vec<u8> {
    let mut out = Vec::new();
    for line in lines {
        if let [key, rest] = super::meta::fields(line, 2).as_slice()
            && keys.contains(&key.as_slice())
        {
            out.extend_from_slice(key);
            out.push(b'\t');
            out.extend_from_slice(rest);
            out.push(b'\n');
        }
    }
    out
}

impl Take<'_> {
    fn reserve_git_one(&mut self) -> bool {
        let ok = self.config.budget.reserve_git(1);
        self.sync_budget();
        ok
    }

    fn collect_fail(&mut self, text: &str) -> Flow<bool> {
        self.g.collect_err = text.as_bytes().to_vec();
        let err = self.g.collect_err.clone();
        self.set("COLLECT_ERR", &err);
        Ok(false)
    }

    fn collect_fail_bytes(&mut self, text: Vec<u8>) -> Flow<bool> {
        self.g.collect_err = text;
        let err = self.g.collect_err.clone();
        self.set("COLLECT_ERR", &err);
        Ok(false)
    }

    /// `git_path_abs` :2049-2069(`RP` に入れる)。
    fn git_path_abs(&mut self, hooks: bool, name: &[u8]) -> Flow<bool> {
        // local which="$1" name="$2" fmt p rc
        self.vars.enter();
        self.vars
            .local_set("which", if hooks { "hooks" } else { "std" });
        self.vars.local_set("name", name);
        self.vars.local(&["fmt", "p", "rc"]);
        let result = self.git_path_abs_body(hooks, name);
        self.vars.leave();
        result
    }

    fn git_path_abs_body(&mut self, hooks: bool, name: &[u8]) -> Flow<bool> {
        for fmt in [&b"--path-format=absolute"[..], b""] {
            self.set("fmt", fmt);
            if !self.reserve_git_one() {
                return Ok(false);
            }
            self.set("rc", "0");
            let pre = if hooks { GIT_PRE_HOOKS } else { GIT_PRE };
            let mut args = argv(&[pre, &[b"rev-parse"]]);
            if !fmt.is_empty() {
                args.push(fmt.to_vec());
            }
            args.push(b"--git-path".to_vec());
            args.push(name.to_vec());
            let line = if hooks {
                sites::GIT_PATH_HOOKS.line
            } else {
                sites::GIT_PATH_STD.line
            };
            let mut rc = self.capture_path(line, args, "git-path")?;
            let p = self.g.cap.clone();
            self.set("p", &p);
            if p.first() == Some(&b'-') {
                rc = 1;
            }
            self.set("rc", rc.to_string());
            if rc == 0 && !p.is_empty() {
                let rp = if p.first() == Some(&b'/') {
                    p
                } else {
                    [self.g.top.as_slice(), b"/", p.as_slice()].concat()
                };
                self.g.rp.clone_from(&rp);
                self.set("RP", &rp);
                return Ok(true);
            }
        }
        Ok(false)
    }

    /// `hooks_listing`(`hook\t種別\tモード\tsha256\t名前` の行の並び)。
    fn hooks_listing(&mut self, dir: &[u8]) -> Flow<Vec<u8>> {
        // local dir="$1" p name kind mode val
        self.vars.enter();
        self.vars.local_set("dir", dir);
        self.vars.local(&["p", "name", "kind", "mode", "val"]);
        let mut listing = Vec::new();
        // 旧版は `done 3< <(find … | sort -z)`。find と sort の地点で罠が動くと、親が終わった後にプロセス置換の
        // 子が閉じた読み口へ書いて SIGPIPE(141)で止まり、受け継いだ ERR の罠の文を出す(基準の容器で測った)。
        self.shell.take.orphan_err = "ERROR [internal] 予期しない失敗(終了コード 141・行 1945)"
            .as_bytes()
            .to_vec();
        self.shell.tool_point("find-hooks")?;
        self.shell.take.orphan_err.clear();
        let (found, failed) = match fault(self.shell, "fail:find-hooks") {
            Some(_) => (Vec::new(), true),
            None => find_sorted(dir),
        };
        if failed {
            // `find … 2>/dev/null | sort -z` が pipefail で 1 になり、プロセス置換の子で ERR の罠が文を出して終わる。
            // 親のループは、届いた名前で続く(終了値と記録は変わらない。基準の容器で測った)。
            self.shell.child_err_echo(1, 1945);
        }
        for p in found {
            self.set("p", &p);
            let prefix = [dir, b"/"].concat();
            let name = p.strip_prefix(prefix.as_slice()).unwrap_or(&p).to_vec();
            self.set("name", &name);
            let mut val: Vec<u8> = b"-".to_vec();
            let kind: &[u8];
            if paths::is_link(&p) {
                kind = b"l";
                if let Some(link) = self.read_link(&p)? {
                    val = hex(&Sha256::digest(&link));
                    self.shell.tool_point("sha256-str")?;
                } else {
                    val = b"-".to_vec();
                }
            } else if paths::is_dir(&p) {
                kind = b"d";
            } else if paths::is_file(&p) {
                let digest = if paths::readable(&p) {
                    self.sha256_file_loud(&p, "hook")?
                } else {
                    None
                };
                match digest.filter(|d| !d.is_empty()) {
                    Some(d) => {
                        kind = b"f";
                        val = d;
                    }
                    None => {
                        kind = b"u";
                        val = b"-".to_vec();
                    }
                }
            } else {
                kind = b"o";
            }
            self.set("kind", kind);
            self.set("val", &val);
            let mode = self.stat_mode(&p, "hook")?.unwrap_or_else(|| b"-".to_vec());
            self.set("mode", &mode);
            listing.extend_from_slice(b"hook\t");
            listing.extend_from_slice(kind);
            listing.push(b'\t');
            listing.extend_from_slice(&mode);
            listing.push(b'\t');
            listing.extend_from_slice(&val);
            listing.push(b'\t');
            listing.extend_from_slice(&path_field(&name));
            listing.push(b'\n');
            self.vars.mark();
        }
        self.vars.mark();
        self.set("p", b"");
        self.vars.leave();
        Ok(listing)
    }

    /// `config_file_digest`(`CONFIG_DIGEST`)。
    fn config_file_digest(&mut self, file: &[u8]) -> Flow<Vec<u8>> {
        let mut digest = "(読めない)".as_bytes().to_vec();
        if !paths::exists(file) && !paths::is_link(file) {
            digest = "(無し)".as_bytes().to_vec();
        } else if paths::is_file(file) && paths::readable(file) {
            let reserved = self.config.budget.reserve_read(file);
            self.sync_budget();
            self.shell.tool_point("stat-target-size")?;
            if reserved
                && let Some(h) = self.sha256_file_loud(file, "config-digest")?
                && !h.is_empty()
            {
                digest = h;
            }
        }
        self.set("CONFIG_DIGEST", &digest);
        Ok(digest)
    }

    /// `fs_meta_lines … >"$WORK/fsmeta.raw"`(S3I-C)。行はメモリに持つ。`held`(記録の行)があれば、設定の
    /// ファイルを開かず、記録の設定の行をそのまま使う。
    pub fn fs_meta_memory(
        &mut self,
        [hp, cfg, cfgw]: [&[u8]; 3],
        held: Option<&[Vec<u8>]>,
    ) -> Flow<Vec<u8>> {
        self.meta_sink = Some(Vec::new());
        let result = self.fs_meta_lines(hp, cfg, cfgw, held);
        let rows = self.meta_sink.take().unwrap_or_default();
        result.map(|()| rows)
    }

    /// `fs_meta_lines` の `printf`(take は fd 1 = 4-meta.txt へ、S3I-C の照合はメモリへ)。
    fn meta_printf(&mut self, site: sites::Site, parts: &[Part<'_>]) -> Flow<bool> {
        let Some(sink) = self.meta_sink.as_mut() else {
            return self.printf(site, parts);
        };
        for part in parts {
            match part {
                Part::Text(t) | Part::Arg(t) => sink.extend_from_slice(t),
            }
        }
        self.shell.after(site, true, 0)
    }

    /// `fs_meta_lines` :1968-1998。
    fn fs_meta_lines(
        &mut self,
        hp: &[u8],
        cfg: &[u8],
        cfgw: &[u8],
        held: Option<&[Vec<u8>]>,
    ) -> Flow<()> {
        self.vars.enter();
        self.vars.local_set("hp", hp);
        self.vars.local_set("hreal", "(無し)".as_bytes());
        self.vars.local_set("hdig", "(無し)".as_bytes());
        let work = self.shell.work.clone().unwrap_or_default();
        self.vars
            .local_set("list", [work.as_slice(), b"/hooks.list"].concat());
        self.vars
            .local(&["key", "rest", "config_digest", "config_worktree_digest"]);
        let result = self.fs_meta_lines_body(hp, cfg, cfgw, held);
        self.vars.leave();
        result
    }

    fn fs_meta_lines_body(
        &mut self,
        hp: &[u8],
        cfg: &[u8],
        cfgw: &[u8],
        held: Option<&[Vec<u8>]>,
    ) -> Flow<()> {
        let mut hreal = "(無し)".as_bytes().to_vec();
        let mut hdig = "(無し)".as_bytes().to_vec();
        let mut listing: Vec<u8> = Vec::new();
        if paths::exists(hp) || paths::is_link(hp) {
            if self.real_path(hp)? {
                hreal = self.g.rp.clone();
            }
            self.set("hreal", &hreal);
            if paths::is_dir(hp) && hreal != "(無し)".as_bytes() {
                listing = self.hooks_listing(&hreal.clone())?;
                hdig = hex(&Sha256::digest(&listing));
                self.shell.tool_point("sha256-hooks")?;
            } else {
                hdig = "(ディレクトリでない)".as_bytes().to_vec();
            }
            self.set("hdig", &hdig);
        }
        let hp_field = path_field(hp);
        let hreal_field = path_field(&hreal);
        self.meta_printf(
            sites::META_HOOKS_PATH,
            &[
                Part::Text(b"hooks-path\t"),
                Part::Arg(&hp_field),
                Part::Text(b"\n"),
            ],
        )?;
        self.meta_printf(
            sites::META_HOOKS_REAL,
            &[
                Part::Text(b"hooks-real\t"),
                Part::Arg(&hreal_field),
                Part::Text(b"\n"),
            ],
        )?;
        self.meta_printf(
            sites::META_HOOKS_DIGEST,
            &[
                Part::Text(b"hooks-digest\t"),
                Part::Arg(&hdig),
                Part::Text(b"\n"),
            ],
        )?;
        // cat "$list"(1 回の書き出し)。
        self.parent_fork(1984);
        if fault(self.shell, "fail:cat-hooks").is_some() {
            // 何も書かずに失敗した形。行が欠けるので、hooks の違いになる。
        } else if let Some(sink) = self.meta_sink.as_mut() {
            sink.extend_from_slice(&listing);
        } else if !listing.is_empty() {
            self.shell.raw_write_stdout(b"cat", &listing);
        }
        self.shell.tool_point("cat-hooks")?;
        if let Some(held) = held {
            let rows = filter_rows(held, CONFIG_KEYS);
            if let Some(sink) = self.meta_sink.as_mut() {
                sink.extend_from_slice(&rows);
            }
            return Ok(());
        }
        let config_digest = self.config_file_digest(cfg)?;
        self.set("config_digest", &config_digest);
        let worktree_digest = self.config_file_digest(cfgw)?;
        self.set("config_worktree_digest", &worktree_digest);
        let cfg_field = path_field(cfg);
        let cfgw_field = path_field(cfgw);
        self.meta_printf(
            sites::META_CONFIG_PATH,
            &[
                Part::Text(b"config-path\t"),
                Part::Arg(&cfg_field),
                Part::Text(b"\n"),
            ],
        )?;
        self.meta_printf(
            sites::META_CONFIG_DIGEST,
            &[
                Part::Text(b"config-digest\t"),
                Part::Arg(&config_digest),
                Part::Text(b"\n"),
            ],
        )?;
        self.meta_printf(
            sites::META_CONFIG_WORKTREE_PATH,
            &[
                Part::Text(b"config-worktree-path\t"),
                Part::Arg(&cfgw_field),
                Part::Text(b"\n"),
            ],
        )?;
        self.meta_printf(
            sites::META_CONFIG_WORKTREE_DIGEST,
            &[
                Part::Text(b"config-worktree-digest\t"),
                Part::Arg(&worktree_digest),
                Part::Text(b"\n"),
            ],
        )?;
        Ok(())
    }

    /// git の起動(前景・stdout と stderr をファイルへ)。`io` は (stdin, stdout, stderr)。`notice` は、git が
    /// 信号で終わったときに bash が出す知らせ。
    fn git_to_files(
        &mut self,
        line: u32,
        notice: sites::Notice,
        args: Vec<Vec<u8>>,
        io: (In, Out, Out),
        temp: Vec<(&'static str, Vec<u8>)>,
        label: &str,
    ) -> Flow<i32> {
        let mut launch = Launch::new(line, Form::Foreground, b"git", args);
        (launch.stdin, launch.stdout, launch.stderr) = io;
        launch.temp = temp;
        launch.notice = Some(notice);
        // collect_git の中の一時の代入つきの命令の後は、関数の始まりの行(:2070)で作り直す。
        launch.restore_line = sites::COLLECT_META_BLOCK.line;
        self.foreground(launch, label)
    }

    fn git_err_line(&mut self) -> Flow<Vec<u8>> {
        let work = self.shell.work.clone().unwrap_or_default();
        let data = match fault(self.shell, "fail:head-tr") {
            Some(_) => Vec::new(),
            None => {
                std::fs::read(path(&[work.as_slice(), b"/git.err"].concat())).unwrap_or_default()
            }
        };
        self.shell.tool_point("head-tr")?;
        Ok(first_line_sanitized(&data))
    }

    /// `collect_git <out> <how>`(真は `return 0`)。未解決のマージで先へ進まずに戻るのは `take` だけ。
    pub fn collect_git(&mut self, out: &[u8], how: How) -> Flow<bool> {
        // local out="$1" how="$2" rc head tree branch base hooks_p cfg_p cfgw_p line
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local_set("how", how.name());
        self.vars.local(&[
            "rc", "head", "tree", "branch", "base", "hooks_p", "cfg_p", "cfgw_p", "line",
        ]);
        let result = self.collect_git_body(out, how);
        self.vars.leave();
        result
    }

    fn collect_git_body(&mut self, out: &[u8], how: How) -> Flow<bool> {
        self.g.collect_err.clear();
        self.g.collect_unmerged = false;
        self.set("COLLECT_ERR", b"");
        self.set("COLLECT_UNMERGED", "0");
        let work = self.shell.work.clone().unwrap_or_default();
        let budget_text = "設定本文の読取予算を超える";
        // ④ HEAD
        self.set("rc", "0");
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let args = argv(&[GIT_PRE, &[b"rev-parse", b"--verify", b"--quiet", b"HEAD"]]);
        let (rc, mut head) = self.substitution(
            sites::COLLECT_HEAD.line,
            Form::Substitution,
            args,
            Out::DevNull,
            Vec::new(),
            "head",
        )?;
        self.set("head", &head);
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        match rc {
            0 => {
                if head.is_empty() {
                    return self.collect_fail("rev-parse HEAD が空を返した");
                }
            }
            1 => {
                head = "(HEAD 無し)".as_bytes().to_vec();
                self.set("head", &head);
            }
            _ => {
                return self.collect_fail_bytes(
                    format!("rev-parse --verify HEAD が失敗した(rc={rc})").into_bytes(),
                );
            }
        }
        // ④ index の tree(使い捨ての index)
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let stage = [work.as_slice(), b"/stage.z"].concat();
        let git_err = [work.as_slice(), b"/git.err"].concat();
        let args = argv(&[GIT_PRE, &[b"ls-files", b"-s", b"-z"]]);
        if self.git_to_files(
            sites::COLLECT_LS_FILES.line,
            sites::NOTICE_LS_FILES,
            args,
            (
                In::Inherit,
                Out::File(stage.clone()),
                Out::File(git_err.clone()),
            ),
            Vec::new(),
            "ls-files-stage",
        )? != 0
        {
            return self.collect_fail("ls-files -s が失敗した");
        }
        let index_tmp = [work.as_slice(), b"/index.tmp"].concat();
        self.parent_fork(2092);
        if fault(self.shell, "fail:rm-index-tmp").is_none()
            && let Err(error) = std::fs::remove_file(path(&index_tmp))
        {
            let errno = error
                .raw_os_error()
                .unwrap_or(dev_workflow_platform::implement_guard::errno::EIO);
            self.shell.rm_notice(&index_tmp, errno);
        }
        self.shell.tool_point("rm-index-tmp")?;
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let args = argv(&[GIT_PRE, &[b"update-index", b"-z", b"--index-info"]]);
        if self.git_to_files(
            sites::COLLECT_UPDATE_INDEX.line,
            sites::NOTICE_UPDATE_INDEX,
            args,
            (
                In::File(stage.clone()),
                Out::Inherit,
                Out::File(git_err.clone()),
            ),
            vec![("GIT_INDEX_FILE", index_tmp.clone())],
            "update-index",
        )? != 0
        {
            return self.collect_fail("使い捨ての index を作れない");
        }
        self.set("rc", "0");
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let args = argv(&[GIT_PRE, &[b"write-tree"]]);
        let (rc, mut tree) = self.substitution(
            sites::COLLECT_WRITE_TREE.line,
            Form::Substitution,
            args,
            Out::File(git_err.clone()),
            vec![("GIT_INDEX_FILE", index_tmp.clone())],
            "write-tree",
        )?;
        self.set("tree", &tree);
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        if rc != 0 || tree.is_empty() {
            if !self.reserve_git_one() {
                return self.collect_fail(budget_text);
            }
            let unmerged = [work.as_slice(), b"/unmerged.z"].concat();
            let args = argv(&[GIT_PRE, &[b"ls-files", b"-u", b"-z"]]);
            let failed = self.git_to_files(
                sites::COLLECT_LS_UNMERGED.line,
                sites::NOTICE_LS_UNMERGED,
                args,
                (In::Inherit, Out::File(unmerged.clone()), Out::DevNull),
                Vec::new(),
                "ls-files-unmerged",
            )? != 0;
            if failed {
                return self
                    .collect_fail_bytes(format!("write-tree が失敗した(rc={rc})").into_bytes());
            }
            if !self.has_bytes(&unmerged) {
                return self
                    .collect_fail_bytes(format!("write-tree が失敗した(rc={rc})").into_bytes());
            }
            self.g.collect_unmerged = true;
            self.set("COLLECT_UNMERGED", "1");
            tree = b"(unmerged)".to_vec();
            self.set("tree", &tree);
            if how == How::Take {
                return Ok(true);
            }
        }
        // ④ ブランチ名と refs
        self.set("rc", "0");
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let args = argv(&[GIT_PRE, &[b"symbolic-ref", b"-q", b"HEAD"]]);
        let (rc, mut branch) = self.substitution(
            sites::COLLECT_SYMBOLIC_REF.line,
            Form::Substitution,
            args,
            Out::DevNull,
            Vec::new(),
            "symbolic-ref",
        )?;
        self.set("branch", &branch);
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        match rc {
            0 => {}
            1 => {
                branch = b"(detached)".to_vec();
                self.set("branch", &branch);
            }
            _ => {
                return self.collect_fail_bytes(
                    format!("symbolic-ref HEAD が失敗した(rc={rc})").into_bytes(),
                );
            }
        }
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let refs = [work.as_slice(), b"/refs.txt"].concat();
        let args = argv(&[
            GIT_PRE,
            &[b"for-each-ref", b"--format=%(objectname) %(refname)"],
        ]);
        if self.git_to_files(
            sites::COLLECT_FOR_EACH_REF.line,
            sites::NOTICE_FOR_EACH_REF,
            args,
            (
                In::Inherit,
                Out::File(refs.clone()),
                Out::File(git_err.clone()),
            ),
            Vec::new(),
            "for-each-ref",
        )? != 0
        {
            return self.collect_fail("for-each-ref が失敗した");
        }
        // ④ hooks と config の場所
        if !self.git_path_abs(true, b"hooks")? {
            return self.collect_fail("hooks ディレクトリを解決できない");
        }
        let hooks_p = self.g.rp.clone();
        self.set("hooks_p", &hooks_p);
        if !self.git_path_abs(false, b"config")? {
            return self.collect_fail("config のパスを解決できない");
        }
        let cfg_p = self.g.rp.clone();
        self.set("cfg_p", &cfg_p);
        if !self.git_path_abs(false, b"config.worktree")? {
            return self.collect_fail("config.worktree のパスを解決できない");
        }
        let cfgw_p = self.g.rp.clone();
        self.set("cfgw_p", &cfgw_p);
        // { … } >"$out/4-meta.txt"
        let meta = [out, b"/4-meta.txt"].concat();
        let top = path_field(&self.g.top);
        let cwd = path_field(&self.g.cwd_phys);
        let excl = path_field(&self.g.excl);
        let refs_data = match super::meta::read_data(&refs, None) {
            Data::Open(errno) => Err(errno),
            // `take` は、途中で読めないときも開けないときと同じに止まる(#580 で旧版にそろえる)。
            Data::Read(_, Some(errno)) if !self.shell.matches_old() => Err(errno),
            Data::Read(data, failure) => Ok((data, failure)),
        };
        let opened = self.with_stdout(
            sites::COLLECT_META_BLOCK.line,
            &meta,
            false,
            "4-meta",
            &mut |take| {
                take.printf(
                    sites::META_TOPLEVEL,
                    &[
                        Part::Text(b"toplevel\t"),
                        Part::Arg(&top),
                        Part::Text(b"\n"),
                    ],
                )?;
                take.printf(
                    sites::META_CWD,
                    &[Part::Text(b"cwd\t"), Part::Arg(&cwd), Part::Text(b"\n")],
                )?;
                take.printf(
                    sites::META_EXCLUDE,
                    &[
                        Part::Text(b"exclude\t"),
                        Part::Arg(&excl),
                        Part::Text(b"\n"),
                    ],
                )?;
                take.printf(
                    sites::META_HEAD,
                    &[Part::Text(b"head\t"), Part::Arg(&head), Part::Text(b"\n")],
                )?;
                take.printf(
                    sites::META_INDEX_TREE,
                    &[
                        Part::Text(b"index-tree\t"),
                        Part::Arg(&tree),
                        Part::Text(b"\n"),
                    ],
                )?;
                take.printf(
                    sites::META_BRANCH,
                    &[
                        Part::Text(b"branch\t"),
                        Part::Arg(&branch),
                        Part::Text(b"\n"),
                    ],
                )?;
                take.fs_meta_lines(&hooks_p, &cfg_p, &cfgw_p, None)?;
                // while IFS= read -r line; do printf 'ref\t%s\n' "$line"; done <"$WORK/refs.txt"
                let mut last = true;
                match &refs_data {
                    Ok((data, failure)) => {
                        if let Some(errno) = failure {
                            super::meta::read_error(take.shell, sites::LOOP_META_REFS.read, *errno);
                        }
                        for line in read_lines(data) {
                            take.vars.mark();
                            take.set("line", &line);
                            last = take.printf(
                                sites::META_REF,
                                &[Part::Text(b"ref\t"), Part::Arg(&line), Part::Text(b"\n")],
                            )?;
                        }
                        // 終わりの read は EOF で変数を空にする。
                        take.vars.mark();
                        take.set("line", b"");
                    }
                    Err(errno) => {
                        let line = if take.shell.matches_old() {
                            sites::LOOP_META_REFS.open
                        } else {
                            sites::META_REF.line
                        };
                        take.shell.redirect_error(line, &refs, *errno);
                        last = false;
                    }
                }
                Ok(last)
            },
        )?;
        if opened != Some(true) {
            return self.collect_fail("4-meta.txt を書けない");
        }
        // ① 追跡分の未コミット差分
        let mut base = b"HEAD".to_vec();
        self.set("base", &base);
        if head == "(HEAD 無し)".as_bytes() {
            if !self.reserve_git_one() {
                return Ok(false);
            }
            let args = argv(&[GIT_PRE, &[b"hash-object", b"-t", b"tree", b"/dev/null"]]);
            let (rc, value) = self.substitution(
                sites::COLLECT_HASH_OBJECT.line,
                Form::Substitution,
                args,
                Out::DevNull,
                Vec::new(),
                "hash-object",
            )?;
            base = if rc == 0 { value } else { Vec::new() };
            self.set("base", &base);
        }
        if base.is_empty() {
            return self.collect_fail("空ツリーの ID を計算できない");
        }
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let exclude = [b":(exclude,literal)".as_slice(), self.g.excl.as_slice()].concat();
        let mut args = argv(&[
            GIT_PRE,
            DIFF_CFG,
            &[
                b"diff",
                b"--binary",
                b"--no-ext-diff",
                b"--no-textconv",
                b"--submodule=short",
                b"--ignore-submodules=dirty",
            ],
        ]);
        args.push(base.clone());
        args.push(b"--".to_vec());
        args.push(b".".to_vec());
        args.push(exclude.clone());
        if self.git_to_files(
            sites::COLLECT_DIFF.line,
            sites::NOTICE_DIFF,
            args,
            (
                In::Inherit,
                Out::File([out, b"/1-diff.bin"].concat()),
                Out::File(git_err.clone()),
            ),
            Vec::new(),
            "diff",
        )? != 0
        {
            let mut text = "diff が失敗した: ".as_bytes().to_vec();
            text.extend_from_slice(&self.git_err_line()?);
            return self.collect_fail_bytes(text);
        }
        // ② 全状態の一覧
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let mut args = argv(&[
            GIT_PRE,
            &[
                b"-c",
                b"core.ignoreStat=false",
                b"status",
                b"--porcelain=v1",
                b"-z",
                b"-uall",
                b"--ignore-submodules=dirty",
                b"--",
                b".",
            ],
        ]);
        args.push(exclude);
        if self.git_to_files(
            sites::COLLECT_STATUS.line,
            sites::NOTICE_STATUS,
            args,
            (
                In::Inherit,
                Out::File([out, b"/2-status.z"].concat()),
                Out::File(git_err.clone()),
            ),
            vec![("GIT_OPTIONAL_LOCKS", b"0".to_vec())],
            "status",
        )? != 0
        {
            let mut text = "status が失敗した: ".as_bytes().to_vec();
            text.extend_from_slice(&self.git_err_line()?);
            return self.collect_fail_bytes(text);
        }
        // ⑤ stash
        self.set("rc", "0");
        if !self.reserve_git_one() {
            return self.collect_fail(budget_text);
        }
        let args = argv(&[
            GIT_PRE,
            &[b"rev-parse", b"--verify", b"--quiet", b"refs/stash"],
        ]);
        let rc = self.git_to_files(
            sites::COLLECT_STASH_VERIFY.line,
            sites::NOTICE_STASH_VERIFY,
            args,
            (In::Inherit, Out::DevNull, Out::DevNull),
            Vec::new(),
            "stash-verify",
        )?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        let stash = [out, b"/5-stash.txt"].concat();
        match rc {
            0 => {
                if !self.reserve_git_one() {
                    return self.collect_fail(budget_text);
                }
                let args = argv(&[
                    GIT_PRE,
                    &[b"reflog", b"show", b"--format=%H %gd %gs", b"refs/stash"],
                ]);
                if self.git_to_files(
                    sites::COLLECT_STASH_REFLOG.line,
                    sites::NOTICE_STASH_REFLOG,
                    args,
                    (In::Inherit, Out::File(stash), Out::File(git_err)),
                    Vec::new(),
                    "stash-reflog",
                )? != 0
                {
                    return self.collect_fail("reflog show refs/stash が失敗した");
                }
            }
            1 => {
                let written = self.with_stdout(
                    sites::COLLECT_STASH_NONE.line,
                    &stash,
                    false,
                    "5-stash",
                    &mut |take| {
                        take.printf(
                            sites::COLLECT_STASH_NONE,
                            &[Part::Text("stash 無し\n".as_bytes())],
                        )
                    },
                )?;
                if written != Some(true) {
                    return self.collect_fail("5-stash.txt を書けない");
                }
            }
            _ => {
                return self.collect_fail_bytes(
                    format!("rev-parse refs/stash が失敗した(rc={rc})").into_bytes(),
                );
            }
        }
        if !self.collect_context_snapshots(out)? {
            return self.collect_fail("下のリポジトリの状態を取得できない");
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_line_turns_controls_into_question_marks() {
        assert_eq!(
            first_line_sanitized(b"fatal: x\nmore\n"),
            b"fatal: x?".to_vec()
        );
        assert_eq!(first_line_sanitized(b"a\tb"), b"a?b".to_vec());
        assert_eq!(first_line_sanitized(b""), b"".to_vec());
    }
}
