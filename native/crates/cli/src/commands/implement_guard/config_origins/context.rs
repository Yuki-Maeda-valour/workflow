//! 下のリポジトリの文脈(`context_*` :1021-1489)。文脈の id・`root` の行の並び・onbranch の判定の
//! git の順は、bash の連想配列の並びで決まる(`assoc`)。
use super::super::git::{Form, Launch, Out};
use super::super::paths;
use super::super::shell::{Flow, Part};
use super::super::sites;
use super::super::take::{DIFF_CFG, GIT_PRE, Take, argv};
use super::super::text::path_field;
use super::assoc::Assoc;
use super::budget::{CONFIG_FILE_LIMIT, sat_add, sat_mul};
use super::verify::{Subscript, subscript};
use super::{Ctx, Kind};

fn read_nul_fields(data: &[u8]) -> Vec<Vec<u8>> {
    // `while IFS= read -r -d '' row` は、NUL で終わらない最後の要素を落とす。
    let mut out = Vec::new();
    let mut rest = data;
    while let Some(end) = rest.iter().position(|b| *b == 0) {
        out.push(rest.get(..end).unwrap_or_default().to_vec());
        rest = rest.get(end + 1..).unwrap_or_default();
    }
    out
}

/// `read -r a b c <<<"$meta"`(既定の IFS で 3 つに分ける。最後は残り全部)。
fn split3(meta: &[u8]) -> (Vec<u8>, Vec<u8>, Vec<u8>) {
    let ws = |b: &u8| matches!(b, b' ' | b'\t' | b'\n');
    let mut rest: &[u8] = meta;
    let mut fields: Vec<Vec<u8>> = Vec::new();
    for _ in 0..2 {
        let start = rest.iter().position(|b| !ws(b)).unwrap_or(rest.len());
        rest = rest.get(start..).unwrap_or_default();
        let end = rest.iter().position(ws).unwrap_or(rest.len());
        fields.push(rest.get(..end).unwrap_or_default().to_vec());
        rest = rest.get(end..).unwrap_or_default();
    }
    let start = rest.iter().position(|b| !ws(b)).unwrap_or(rest.len());
    let mut last = rest.get(start..).unwrap_or_default().to_vec();
    while last.last().is_some_and(ws) {
        last.pop();
    }
    fields.push(last);
    (
        fields.first().cloned().unwrap_or_default(),
        fields.get(1).cloned().unwrap_or_default(),
        fields.get(2).cloned().unwrap_or_default(),
    )
}

fn hex_only(value: &[u8]) -> bool {
    !value.is_empty()
        && value
            .iter()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b))
}

fn bad_name(name: &[u8]) -> bool {
    let wrapped = [b"/".as_slice(), name, b"/"].concat();
    wrapped.windows(4).any(|w| w == b"/../") || name.contains(&b'\\')
}

impl Take<'_> {
    pub(super) fn ctx(&self, id: usize) -> Ctx {
        self.config.ctx.list.get(id).cloned().unwrap_or_default()
    }

    pub(super) fn ctx_mut(&mut self, id: usize) -> Option<&mut Ctx> {
        self.config.ctx.list.get_mut(id)
    }

    /// `context_reset` :969-973。
    pub fn context_reset(&mut self) {
        // CTX_ROOT_LIST=()(在る表を空にするだけなので、桶の数は大域の `declare -A` の時のまま)。
        let imported = super::super::childenv::imported(&self.context.startup.raw);
        let converted = super::super::childenv::lookup(&imported, "CTX_ROOT_LIST").is_some();
        self.config.ctx = super::Contexts::default();
        if converted {
            self.config.ctx.root_list = Assoc::with_buckets(super::assoc::DEFAULT_HASH_BUCKETS);
        }
        self.config.budget.select_copy = 0;
        self.config.budget.select_output = 0;
        self.config.budget.select_paths = 0;
        self.config.select.seq = 0;
        self.set("SELECT_COPY_BYTES", "0");
        self.set("SELECT_OUTPUT_BYTES", "0");
        self.set("SELECT_PATH_COUNT", "0");
        self.set("SELECT_SEQ", "0");
    }

    /// `context_new` :1217-1225。新しい id。
    pub(super) fn context_new(
        &mut self,
        wt: &[u8],
        gd: &[u8],
        common: &[u8],
        parent: i64,
        active: bool,
    ) -> Option<usize> {
        let id = self.config.ctx.list.len();
        if id >= 2000 {
            return None;
        }
        let depth = if parent >= 0 {
            self.ctx(parent as usize).depth + 1
        } else {
            0
        };
        if depth > 40 {
            return None;
        }
        self.config.ctx.list.push(Ctx {
            wt: wt.to_vec(),
            gd: gd.to_vec(),
            common: common.to_vec(),
            parent,
            depth,
            active,
            format: b"sha1".to_vec(),
            refs: b"files".to_vec(),
            held_head: b"-".to_vec(),
            head: b"-".to_vec(),
            msize: 0,
            msize_bad: None,
            msource: b"none".to_vec(),
            moid: b"-".to_vec(),
            mhash: b"-".to_vec(),
            main_cost: 0,
            children: Vec::new(),
            children_set: false,
        });
        self.config.ctx.by_wt.insert(wt.to_vec(), id);
        self.set_num("NEW_CONTEXT", id as u64);
        Some(id)
    }

    /// `context_root` :1063-1070。
    fn context_root(&mut self, pair: &[u8], p: &[u8]) -> bool {
        let mut seen_key = pair.to_vec();
        seen_key.push(b':');
        seen_key.extend_from_slice(p);
        if self.config.ctx.root_seen.contains(&seen_key) {
            return true;
        }
        self.config.ctx.root_seen.insert(seen_key);
        let n = self.config.ctx.root_paths.len();
        self.config.ctx.root_paths.push(p.to_vec());
        let mut list = self
            .config
            .ctx
            .root_list
            .get(pair)
            .cloned()
            .unwrap_or_default();
        list.push(n);
        self.config.ctx.root_list.insert(pair, list);
        self.enqueue_candidate(p)
    }

    /// `context_env_root` :1071-1076。
    fn context_env_root(&mut self, pair: &[u8], cwd: &[u8], p: &[u8]) -> bool {
        if p.is_empty() || p == b"/dev/null" {
            return true;
        }
        let p = if p.first() == Some(&b'/') {
            p.to_vec()
        } else {
            [cwd, b"/", p].concat()
        };
        self.context_root(pair, &p)
    }

    /// `context_roots` :1077-1095。
    fn context_roots(&mut self, id: usize, owner: usize) -> bool {
        let pair = format!("{id}:{owner}").into_bytes();
        let cwd = self.ctx(owner).wt;
        let gd = self.ctx(id).gd;
        let common = self.ctx(id).common;
        for p in [
            [gd.as_slice(), b"/config"].concat(),
            [gd.as_slice(), b"/config.worktree"].concat(),
            [common.as_slice(), b"/config"].concat(),
            [common.as_slice(), b"/config.worktree"].concat(),
        ] {
            if !self.context_root(&pair, &p) {
                return false;
            }
        }
        let imported = super::super::childenv::imported(&self.context.startup.raw);
        let get = |name: &str| super::super::childenv::lookup(&imported, name).map(<[u8]>::to_vec);
        match get("GIT_CONFIG_GLOBAL") {
            Some(global) => {
                if !self.context_env_root(&pair, &cwd, &global) {
                    return false;
                }
            }
            None => {
                if let Some(home) = get("HOME")
                    && !self.context_env_root(
                        &pair,
                        &cwd,
                        &[home.as_slice(), b"/.gitconfig"].concat(),
                    )
                {
                    return false;
                }
                match get("XDG_CONFIG_HOME").filter(|v| !v.is_empty()) {
                    Some(xdg) => {
                        if !self.context_env_root(
                            &pair,
                            &cwd,
                            &[xdg.as_slice(), b"/git/config"].concat(),
                        ) {
                            return false;
                        }
                    }
                    None => {
                        if let Some(home) = get("HOME")
                            && !self.context_env_root(
                                &pair,
                                &cwd,
                                &[home.as_slice(), b"/.config/git/config"].concat(),
                            )
                        {
                            return false;
                        }
                    }
                }
            }
        }
        let xcode = self.g.config_xcode_selected.clone();
        if !self.context_env_root(&pair, &cwd, &xcode) {
            return false;
        }
        if self.config.system_enabled {
            let selected = self.config.system_selected.clone();
            if !self.context_env_root(&pair, &cwd, &selected) {
                return false;
            }
            let system = get("GIT_CONFIG_SYSTEM").unwrap_or_default();
            if !self.context_env_root(&pair, &cwd, &system) {
                return false;
            }
        }
        let config = get("GIT_CONFIG").unwrap_or_default();
        self.context_env_root(&pair, &cwd, &config)
    }

    /// `drain_context_candidates` :1096-1107。
    pub fn drain_context_candidates(&mut self) -> Flow<bool> {
        // local p kind n
        self.vars.enter();
        self.vars.local(&["p", "kind", "n"]);
        let result = self.drain_body();
        self.vars.leave();
        result
    }

    fn drain_body(&mut self) -> Flow<bool> {
        while self.config.drained < self.config.queue.len() {
            let n = self.config.drained;
            self.set_num("n", n as u64);
            self.config.drained += 1;
            self.set_num("CONFIG_DRAINED", self.config.drained as u64);
            let Some((p, kind)) = self.config.queue.get(n).cloned() else {
                break;
            };
            self.set("p", &p);
            self.set(
                "kind",
                if kind == Kind::Admin {
                    "admin"
                } else {
                    "config"
                },
            );
            let field = path_field(&p);
            if !self.record_row(
                sites::DRAIN_CANDIDATE,
                &[
                    Part::Text(b"candidate\t"),
                    Part::Arg(&field),
                    Part::Text(b"\n"),
                ],
            )? {
                return Ok(false);
            }
            self.config.cand.kind_file = false;
            self.config.cand.logical.clear();
            self.config.cand.real.clear();
            self.config.cand.parse_file = kind != Kind::Admin;
            self.set("CAND_KIND", b"");
            self.set("CAND_LOGICAL", b"");
            self.set("CAND_REAL", b"");
            self.set(
                "CAND_PARSE_FILE",
                if kind == Kind::Admin { "0" } else { "1" },
            );
            if !self.candidate_walk(&p)?.ok {
                return Ok(false);
            }
            if kind != Kind::Admin && self.config.cand.kind_file {
                let logical = self.config.cand.logical.clone();
                let links = self.config.cand.had_link;
                if !self.parse_candidate_includes(&logical, links)? {
                    return Ok(false);
                }
            }
        }
        Ok(true)
    }

    /// `context_config_value` :1021-1030(`CONFIG_VALUE`)。
    fn context_config_value(&mut self, file: &[u8], key: &[u8]) -> Flow<bool> {
        // local file="$1" key="$2" rc=0
        self.vars.enter();
        self.vars.local_set("file", file);
        self.vars.local_set("key", key);
        self.vars.local_set("rc", "0");
        let result = self.context_config_value_body(file, key);
        self.vars.leave();
        result
    }

    fn context_config_value_body(&mut self, file: &[u8], key: &[u8]) -> Flow<bool> {
        self.config.value.clear();
        self.set("CONFIG_VALUE", b"");
        if !paths::exists(file) {
            return Ok(true);
        }
        if !self.reserve_config_read(file)? {
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        let out = [work.as_slice(), b"/context-value.z"].concat();
        let rest: Vec<Vec<u8>> = vec![
            b"config".to_vec(),
            b"--file".to_vec(),
            file.to_vec(),
            b"--no-includes".to_vec(),
            b"--null".to_vec(),
            b"--get".to_vec(),
            key.to_vec(),
        ];
        let rc = self.bounded_config_parse(&out, rest)?;
        self.set("rc", rc.to_string());
        let empty = !self.has_bytes(&out);
        if rc == 1 && empty {
            return Ok(true);
        }
        if rc != 0 {
            return Ok(false);
        }
        // IFS= read -r -d '' CONFIG_VALUE <"$WORK/context-value.z" || return 1
        let data = std::fs::read(std::path::Path::new(
            <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(&out),
        ));
        self.vars.mark();
        let Ok(data) = data else {
            return Ok(false);
        };
        match data.iter().position(|b| *b == 0) {
            Some(end) => {
                let value = data.get(..end).unwrap_or_default().to_vec();
                self.config.value.clone_from(&value);
                self.set("CONFIG_VALUE", &value);
                Ok(true)
            }
            None => {
                self.config.value.clone_from(&data);
                self.set("CONFIG_VALUE", &data);
                Ok(false)
            }
        }
    }

    /// `context_format` :1108-1114。
    fn context_format(&mut self, id: usize) -> Flow<bool> {
        let root = [self.ctx(id).common.as_slice(), b"/config"].concat();
        if !self.context_config_value(&root, b"extensions.objectformat")? {
            return Ok(false);
        }
        let format: &[u8] = match self.config.value.as_slice() {
            b"" | b"sha1" => b"sha1",
            b"sha256" => b"sha256",
            _ => return Ok(false),
        };
        if let Some(ctx) = self.ctx_mut(id) {
            ctx.format = format.to_vec();
        }
        if !self.context_config_value(&root, b"extensions.refstorage")? {
            return Ok(false);
        }
        let refs: &[u8] = match self.config.value.as_slice() {
            b"" | b"files" => b"files",
            b"reftable" => b"reftable",
            _ => return Ok(false),
        };
        if let Some(ctx) = self.ctx_mut(id) {
            ctx.refs = refs.to_vec();
        }
        Ok(true)
    }

    /// `context_admin_read` :1117-1125(`ADMIN_TEXT`)。
    fn context_admin_read(&mut self, p: &[u8]) -> Flow<bool> {
        if !self.enqueue_admin_candidate(p) {
            return Ok(false);
        }
        if !self.drain_context_candidates()? {
            return Ok(false);
        }
        self.config.admin_text.clear();
        self.set("ADMIN_TEXT", b"");
        if !paths::exists(p) {
            return Ok(true);
        }
        if !self.reserve_config_read(p)? {
            return Ok(false);
        }
        let Some(text) = self.cat_substitution(sites::ADMIN_READ_CAT.line, p, "admin")? else {
            return Ok(false);
        };
        self.config.admin_text.clone_from(&text);
        self.set("ADMIN_TEXT", &text);
        Ok(true)
    }

    /// `context_resolve_child` :1126-1156。
    fn context_resolve_child(&mut self, parent: usize, wt: &[u8], name: &[u8]) -> Flow<bool> {
        // local parent="$1" wt="$2" name="$3" entry="$2/.git" raw gd common
        self.vars.enter();
        self.vars.local_set("parent", parent.to_string());
        self.vars.local_set("wt", wt);
        self.vars.local_set("name", name);
        let entry = [wt, b"/.git"].concat();
        self.vars.local_set("entry", &entry);
        self.vars.local(&["raw", "gd", "common"]);
        let result = self.context_resolve_child_body(parent, wt, name, &entry);
        self.vars.leave();
        result
    }

    fn context_resolve_child_body(
        &mut self,
        parent: usize,
        wt: &[u8],
        name: &[u8],
        entry: &[u8],
    ) -> Flow<bool> {
        self.config.child_gd.clear();
        self.config.child_common.clear();
        self.config.child_active = false;
        self.set("CHILD_GD", b"");
        self.set("CHILD_COMMON", b"");
        self.set("CHILD_ACTIVE", "0");
        if !self.enqueue_admin_entry(entry) || !self.drain_context_candidates()? {
            return Ok(false);
        }
        let mut gd: Vec<u8>;
        if paths::is_dir(entry) {
            gd = entry.to_vec();
            self.config.child_active = true;
            self.set("CHILD_ACTIVE", "1");
        } else if paths::is_file(entry) {
            if !self.reserve_config_read(entry)? {
                return Ok(false);
            }
            let Some(raw) =
                self.cat_substitution(sites::RESOLVE_CHILD_CAT.line, entry, "gitfile")?
            else {
                return Ok(false);
            };
            self.set("raw", &raw);
            let Some(value) = raw.strip_prefix(b"gitdir: ") else {
                return Ok(false);
            };
            gd = value.to_vec();
            if gd.is_empty() || gd.contains(&b'\n') {
                return Ok(false);
            }
            if gd.first() != Some(&b'/') {
                gd = [wt, b"/", gd.as_slice()].concat();
            }
            self.config.child_active = true;
            self.set("CHILD_ACTIVE", "1");
        } else {
            if name.is_empty() {
                return Ok(true);
            }
            if bad_name(name) {
                return Ok(false);
            }
            gd = [self.ctx(parent).common.as_slice(), b"/modules/", name].concat();
        }
        self.set("gd", &gd);
        if !self.enqueue_admin_entry(&gd) || !self.drain_context_candidates()? {
            return Ok(false);
        }
        if paths::is_dir(&gd) {
            let Some(real) = self.real_dir(&gd) else {
                return Ok(false);
            };
            gd = real;
            self.set("gd", &gd);
        } else if paths::exists(&gd) || paths::is_link(&gd) || self.config.child_active {
            return Ok(false);
        }
        if !self.context_admin_read(&[gd.as_slice(), b"/commondir"].concat())? {
            return Ok(false);
        }
        let mut common = gd.clone();
        self.set("common", &common);
        let admin = self.config.admin_text.clone();
        if !admin.is_empty() {
            if admin.contains(&b'\n') {
                return Ok(false);
            }
            common = if admin.first() == Some(&b'/') {
                admin
            } else {
                [gd.as_slice(), b"/", admin.as_slice()].concat()
            };
            self.set("common", &common);
            if !self.enqueue_admin_entry(&common) || !self.drain_context_candidates()? {
                return Ok(false);
            }
            let Some(real) = self.real_dir(&common) else {
                return Ok(false);
            };
            common = real;
            self.set("common", &common);
        }
        self.config.child_gd.clone_from(&gd);
        self.config.child_common.clone_from(&common);
        self.set("CHILD_GD", &gd);
        self.set("CHILD_COMMON", &common);
        Ok(true)
    }

    /// `selector_git` の結果のファイルを読む(`$(cat …)`)。
    fn selector_cat(&mut self, file: &[u8], label: &str) -> Flow<Option<Vec<u8>>> {
        // 警告の行番号。
        let site = match label {
            "blob-size" => sites::MODULES_SIZE_CAT,
            "context-head" => sites::SELECT_HEAD_CAT,
            _ => sites::MODULES_CAT,
        };
        self.cat_substitution(site.line, file, label)
    }

    /// `context_modules` :1157-1216。
    fn context_modules(&mut self, id: usize, stage_file: &[u8], tree_file: &[u8]) -> Flow<bool> {
        self.vars.enter();
        self.vars.local_set("id", id.to_string());
        self.vars.local_set("stage_file", stage_file);
        self.vars.local_set("tree_file", tree_file);
        let file = [self.ctx(id).wt.as_slice(), b"/.gitmodules"].concat();
        self.vars.local_set("file", &file);
        self.vars
            .local(&["row", "meta", "path", "mode", "oid", "stage"]);
        self.vars.local_set("unmerged", "0");
        for name in ["index_oid", "head_oid", "source"] {
            self.vars.local_set(name, b"");
        }
        self.vars.local_set("size", "0");
        self.vars.local_set("hash", b"");
        self.vars.local_set("rc", "0");
        self.vars.local(&[
            "text",
            "key",
            "value",
            "name",
            "oldsource",
            "oldoid",
            "oldhash",
        ]);
        let result = self.context_modules_body(id, stage_file, tree_file, file);
        self.vars.leave();
        result
    }

    fn context_modules_body(
        &mut self,
        id: usize,
        stage_file: &[u8],
        tree_file: &[u8],
        mut file: Vec<u8>,
    ) -> Flow<bool> {
        let ctx = self.ctx(id);
        // `${CTX_MSOURCE[$id]:-none}`・`${CTX_MOID[$id]:--}`・`${CTX_MHASH[$id]:--}`
        let or = |value: &[u8], empty: &[u8]| -> Vec<u8> {
            let chosen = if value.is_empty() { empty } else { value };
            chosen.to_vec()
        };
        let oldsource = or(&ctx.msource, b"none");
        let oldoid = or(&ctx.moid, b"-");
        let oldhash = or(&ctx.mhash, b"-");
        self.set("oldsource", &oldsource);
        self.set("oldoid", &oldoid);
        self.set("oldhash", &oldhash);
        self.config.module_name.clear();
        let stage_data = self.loop_input(sites::LOOP_MODULES_STAGE, stage_file);
        let mut unmerged = false;
        let mut index_oid: Vec<u8> = Vec::new();
        for row in read_nul_fields(&stage_data) {
            let (meta, path) = match row.iter().position(|b| *b == b'\t') {
                Some(tab) => (
                    row.get(..tab).unwrap_or_default().to_vec(),
                    row.get(tab + 1..).unwrap_or_default().to_vec(),
                ),
                None => (row.clone(), row.clone()),
            };
            if path != b".gitmodules" {
                continue;
            }
            let (_, oid, stage) = split3(&meta);
            if stage != b"0" {
                unmerged = true;
            } else {
                index_oid = oid;
            }
        }
        self.vars.mark();
        let set_module =
            |take: &mut Take<'_>, size: u64, source: &[u8], oid: &[u8], hash: &[u8]| {
                if let Some(ctx) = take.ctx_mut(id) {
                    ctx.msize = size;
                    ctx.msize_bad = None;
                    ctx.msource = source.to_vec();
                    ctx.moid = oid.to_vec();
                    ctx.mhash = hash.to_vec();
                }
            };
        if unmerged {
            set_module(self, 0, b"unmerged", b"-", b"-");
            return Ok(true);
        }
        let mut oid: Vec<u8> = Vec::new();
        let source: &[u8] = if paths::exists(&file) || paths::is_link(&file) {
            b"file"
        } else if !index_oid.is_empty() {
            oid.clone_from(&index_oid);
            b"blob"
        } else {
            let tree_data = self.loop_input(sites::LOOP_MODULES_TREE, tree_file);
            let mut head_oid: Vec<u8> = Vec::new();
            for row in read_nul_fields(&tree_data) {
                let (meta, path) = match row.iter().position(|b| *b == b'\t') {
                    Some(tab) => (
                        row.get(..tab).unwrap_or_default().to_vec(),
                        row.get(tab + 1..).unwrap_or_default().to_vec(),
                    ),
                    None => (row.clone(), row.clone()),
                };
                if path != b".gitmodules" {
                    continue;
                }
                let (_, _, last) = split3(&meta);
                head_oid = last;
            }
            self.vars.mark();
            if !head_oid.is_empty() {
                oid = head_oid;
                b"blob"
            } else {
                b"none"
            }
        };
        self.set("source", source);
        if source == b"none" {
            set_module(self, 0, b"none", b"-", b"-");
            return Ok(true);
        }
        let size: u64;
        let hash: Vec<u8>;
        if source == b"blob" {
            if self.config.select_compare && (oldsource != b"blob" || oldoid != oid) {
                self.set_origin_changed([ctx.wt.as_slice(), b"/.gitmodules"].concat());
                return Ok(false);
            }
            if !hex_only(&oid) {
                return Ok(false);
            }
            let work = self.shell.work.clone().unwrap_or_default();
            let blob_type = [work.as_slice(), b"/blob-type"].concat();
            let rest = vec![b"cat-file".to_vec(), b"-t".to_vec(), oid.clone()];
            if self.selector_git(&blob_type, 1, rest)? != 0 {
                return Ok(false);
            }
            if self.selector_cat(&blob_type, "blob-type")?.as_deref() != Some(b"blob".as_slice()) {
                return Ok(false);
            }
            let blob_size = [work.as_slice(), b"/blob-size"].concat();
            let rest = vec![b"cat-file".to_vec(), b"-s".to_vec(), oid.clone()];
            if self.selector_git(&blob_size, 1, rest)? != 0 {
                return Ok(false);
            }
            let text = self
                .selector_cat(&blob_size, "blob-size")?
                .unwrap_or_default();
            self.set("size", &text);
            if text.is_empty() || !text.iter().all(u8::is_ascii_digit) {
                return Ok(false);
            }
            let limit_digits = CONFIG_FILE_LIMIT.to_string().len();
            if text.len() > limit_digits {
                return Ok(false);
            }
            let value: u64 = std::str::from_utf8(&text)
                .ok()
                .and_then(|t| t.parse().ok())
                .unwrap_or(u64::MAX);
            if value > CONFIG_FILE_LIMIT {
                return Ok(false);
            }
            size = value;
            let cost = sat_mul(size, 4);
            self.config.budget.sat = Some(cost);
            let ok = self.config.budget.reserve_bytes(cost);
            self.sync_budget();
            if !ok {
                return Ok(false);
            }
            file = [work.as_slice(), format!("/module-{id}.config").as_bytes()].concat();
            self.set("file", &file);
            let rest = vec![b"cat-file".to_vec(), b"blob".to_vec(), oid.clone()];
            if self.selector_git(&file, 0, rest)? != 0 {
                return Ok(false);
            }
            let found = self.stat_size_loud(&file, "module-blob")?;
            if found != Some(size) {
                return Ok(false);
            }
            let Some(digest) = self.sha256_file_loud(&file, "module-blob")? else {
                return Ok(false);
            };
            if self.config.select_compare && oldhash != digest {
                self.set_origin_changed([ctx.wt.as_slice(), b"/.gitmodules"].concat());
                return Ok(false);
            }
            hash = digest;
        } else {
            if !(paths::is_file(&file) && paths::readable(&file)) {
                return Ok(false);
            }
            let found = self.target_size_loud(&file);
            self.shell.tool_point("stat-target-size")?;
            let Some(found) = found else {
                return Ok(false);
            };
            size = found;
            self.set_num("size", size);
            if !self.reserve_config_read(&file)? {
                return Ok(false);
            }
            let Some(digest) = self.sha256_file_loud(&file, "module-file")? else {
                return Ok(false);
            };
            hash = digest;
            if !self.reserve_config_read(&file)? {
                return Ok(false);
            }
            oid = b"-".to_vec();
            self.set("oid", "-");
        }
        self.set("hash", &hash);
        self.set("rc", "0");
        let work = self.shell.work.clone().unwrap_or_default();
        let paths_out = [work.as_slice(), b"/module-paths.z"].concat();
        let rest: Vec<Vec<u8>> = vec![
            b"config".to_vec(),
            b"--file".to_vec(),
            file.clone(),
            b"--no-includes".to_vec(),
            b"--null".to_vec(),
            b"--get-regexp".to_vec(),
            b"^submodule\\..*\\.path$".to_vec(),
        ];
        let rc = self.bounded_config_parse(&paths_out, rest)?;
        self.set("rc", rc.to_string());
        if rc != 0 {
            let empty = !self.has_bytes(&paths_out);
            if !(rc == 1 && empty) {
                return Ok(false);
            }
        }
        let data = self.loop_input(sites::LOOP_MODULES_PATHS, &paths_out);
        for row in read_nul_fields(&data) {
            let Some(newline) = row.iter().position(|b| *b == b'\n') else {
                return Ok(false);
            };
            let key = row.get(..newline).unwrap_or_default().to_vec();
            let value = row.get(newline + 1..).unwrap_or_default().to_vec();
            let mut name = key.strip_prefix(b"submodule.").unwrap_or(&key).to_vec();
            if let Some(stripped) = name.strip_suffix(b".path") {
                name = stripped.to_vec();
            }
            self.set("key", &key);
            self.set("value", &value);
            self.set("name", &name);
            if name.is_empty() || value.is_empty() {
                return Ok(false);
            }
            if bad_name(&name) {
                return Ok(false);
            }
            self.config.module_name.insert(value, name);
        }
        self.vars.mark();
        set_module(self, size, source, &oid, &hash);
        Ok(true)
    }

    /// `context_select` :1226-1286。
    pub(super) fn context_select(&mut self, id: usize) -> Flow<bool> {
        // local id="$1" row path meta mode oid stage head rc=0 tree out held wt child name i
        // local -A paths=() gitlinks=()
        self.vars.enter();
        self.vars.local_set("id", id.to_string());
        self.vars
            .local(&["row", "path", "meta", "mode", "oid", "stage", "head"]);
        self.vars.local_set("rc", "0");
        self.vars
            .local(&["tree", "out", "held", "wt", "child", "name", "i"]);
        self.vars.local_array(&["paths", "gitlinks"]);
        let result = self.context_select_body(id);
        self.vars.leave();
        result
    }

    fn context_select_body(&mut self, id: usize) -> Flow<bool> {
        if !self.ctx(id).active {
            return Ok(true);
        }
        if !self.selector_prepare(id)? {
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        let stage_out = [work.as_slice(), format!("/context-{id}-stage.z").as_bytes()].concat();
        self.set("out", &stage_out);
        let rest = vec![b"ls-files".to_vec(), b"--stage".to_vec(), b"-z".to_vec()];
        if self.selector_git(&stage_out, 0, rest)? != 0 {
            return Ok(false);
        }
        self.set("rc", "0");
        let head_out = [work.as_slice(), format!("/context-{id}-head").as_bytes()].concat();
        let rest = vec![
            b"rev-parse".to_vec(),
            b"--verify".to_vec(),
            b"--quiet".to_vec(),
            b"HEAD".to_vec(),
        ];
        let rc = self.selector_git(&head_out, 0, rest)?;
        self.set("rc", rc.to_string());
        let head: Vec<u8> = match rc {
            0 => self
                .selector_cat(&head_out, "context-head")?
                .unwrap_or_default(),
            1 => b"-".to_vec(),
            _ => return Ok(false),
        };
        self.set("head", &head);
        if head != b"-" && !hex_only(&head) {
            return Ok(false);
        }
        if let Some(ctx) = self.ctx_mut(id) {
            ctx.head.clone_from(&head);
        }
        if !self.config.select_compare
            && let Some(ctx) = self.ctx_mut(id)
        {
            ctx.held_head.clone_from(&head);
        }
        let tree = [work.as_slice(), format!("/context-{id}-tree.z").as_bytes()].concat();
        self.set("tree", &tree);
        // : >"$tree"(失敗を拾わない)。
        let _ = self.write_file(sites::SELECT_TREE_TRUNCATE.line, &tree, b"", "context-tree")?;
        if head != b"-" {
            let rest = vec![
                b"ls-tree".to_vec(),
                b"-r".to_vec(),
                b"-z".to_vec(),
                head.clone(),
            ];
            if self.selector_git(&tree, 0, rest)? != 0 {
                return Ok(false);
            }
        }
        let mut paths_map: Assoc<Vec<u8>> = Assoc::new();
        let mut gitlinks: std::collections::HashSet<Vec<u8>> = std::collections::HashSet::new();
        let stage_data = self.loop_input(sites::LOOP_SELECT_STAGE, &stage_out);
        for row in read_nul_fields(&stage_data) {
            let Some(tab) = row.iter().position(|b| *b == b'\t') else {
                return Ok(false);
            };
            let meta = row.get(..tab).unwrap_or_default().to_vec();
            let path = row.get(tab + 1..).unwrap_or_default().to_vec();
            let (mode, _, _) = split3(&meta);
            paths_map.insert(&[b":".as_slice(), path.as_slice()].concat(), path.clone());
            if mode == b"160000" {
                gitlinks.insert(path);
            }
        }
        self.vars.mark();
        // current と held の木(held が current と同じなら飛ばす。take では常に同じ)。
        for which in ["current", "held"] {
            self.set("i", which);
            let source = if which == "current" {
                tree.clone()
            } else {
                let held = self.ctx(id).held_head;
                self.set("held", &held);
                if held == b"-" || held == head {
                    continue;
                }
                let out = [
                    work.as_slice(),
                    format!("/context-{id}-held-tree.z").as_bytes(),
                ]
                .concat();
                self.set("out", &out);
                let rest = vec![b"ls-tree".to_vec(), b"-r".to_vec(), b"-z".to_vec(), held];
                if self.selector_git(&out, 0, rest)? != 0 {
                    return Ok(false);
                }
                out
            };
            let tree_data = self.loop_input(sites::LOOP_SELECT_TREE, &source);
            for row in read_nul_fields(&tree_data) {
                let Some(tab) = row.iter().position(|b| *b == b'\t') else {
                    return Ok(false);
                };
                let meta = row.get(..tab).unwrap_or_default().to_vec();
                let path = row.get(tab + 1..).unwrap_or_default().to_vec();
                let (mode, _, _) = split3(&meta);
                paths_map.insert(&[b":".as_slice(), path.as_slice()].concat(), path.clone());
                if mode == b"160000" {
                    gitlinks.insert(path);
                }
            }
            self.vars.mark();
        }
        // take: worktree の .gitmodules を通常の候補へ入れる。
        if !self.config.select_compare {
            let gitmodules = [self.ctx(id).wt.as_slice(), b"/.gitmodules"].concat();
            if !self.enqueue_admin_candidate(&gitmodules) || !self.drain_context_candidates()? {
                return Ok(false);
            }
        }
        if !self.context_modules(id, &stage_out, &tree)? {
            return Ok(false);
        }
        if let Some(ctx) = self.ctx_mut(id) {
            ctx.children.clear();
            ctx.children_set = true;
        }
        for key in paths_map.keys() {
            self.set("i", &key);
            let path = paths_map.get(&key).cloned().unwrap_or_default();
            self.set("path", &path);
            let bad = path.is_empty()
                || path.first() == Some(&b'/')
                || path.starts_with(b"../")
                || path.windows(4).any(|w| w == b"/../")
                || path.ends_with(b"/..")
                || path.starts_with(b"./")
                || path.windows(3).any(|w| w == b"/./");
            if bad {
                return Ok(false);
            }
            let wt = [self.ctx(id).wt.as_slice(), b"/", path.as_slice()].concat();
            self.set("wt", &wt);
            if !gitlinks.contains(&path) {
                let git = [wt.as_slice(), b"/.git"].concat();
                if !(paths::is_dir(&wt) && (paths::exists(&git) || paths::is_link(&git))) {
                    continue;
                }
            }
            let charged = self.config.budget.charge_path();
            self.set_num("SELECT_PATH_COUNT", self.config.budget.select_paths);
            if !charged {
                return Ok(false);
            }
            let child = match self.config.ctx.by_wt.get(&wt).copied() {
                Some(child) => child,
                None => {
                    if self.config.select_compare {
                        self.set_origin_changed([wt.as_slice(), b"/.git"].concat());
                        return Ok(false);
                    }
                    let name = self
                        .config
                        .module_name
                        .get(&path)
                        .cloned()
                        .unwrap_or_default();
                    self.set("name", &name);
                    if !self.context_resolve_child(id, &wt, &name)? {
                        return Ok(false);
                    }
                    let gd = self.config.child_gd.clone();
                    let common = self.config.child_common.clone();
                    let active = self.config.child_active;
                    let Some(child) = self.context_new(&wt, &gd, &common, id as i64, active) else {
                        return Ok(false);
                    };
                    if !gd.is_empty() {
                        if !self.context_roots(child, child) || !self.context_roots(child, id) {
                            return Ok(false);
                        }
                        if !self.drain_context_candidates()? {
                            return Ok(false);
                        }
                        let common = self.ctx(child).common;
                        if paths::exists(&[common.as_slice(), b"/config"].concat())
                            && !self.context_format(child)?
                        {
                            return Ok(false);
                        }
                    }
                    child
                }
            };
            self.set_num("child", child as u64);
            if let Some(ctx) = self.ctx_mut(id) {
                ctx.children.push(child);
            }
        }
        Ok(true)
    }

    /// `context_save` :1287-1302。
    fn context_save(&mut self, out: &[u8]) -> Flow<bool> {
        let written = self.with_stdout(
            sites::CONTEXT_SAVE_HEADER.line,
            out,
            false,
            "contexts",
            &mut |take| {
                take.printf(
                    sites::CONTEXT_SAVE_HEADER,
                    &[Part::Text(b"context-plan-v1\n")],
                )
            },
        )?;
        if written != Some(true) {
            return Ok(false);
        }
        for id in 0..self.config.ctx.list.len() {
            let ctx = self.ctx(id);
            let dash = |v: &[u8]| -> Vec<u8> {
                if v.is_empty() {
                    b"-".to_vec()
                } else {
                    v.to_vec()
                }
            };
            let fields: Vec<Vec<u8>> = vec![
                id.to_string().into_bytes(),
                ctx.parent.to_string().into_bytes(),
                ctx.depth.to_string().into_bytes(),
                if ctx.active {
                    b"1".to_vec()
                } else {
                    b"0".to_vec()
                },
                path_field(&ctx.wt),
                path_field(&dash(&ctx.gd)),
                path_field(&dash(&ctx.common)),
                ctx.format.clone(),
                ctx.refs.clone(),
                ctx.held_head.clone(),
                ctx.msize.to_string().into_bytes(),
                ctx.msource.clone(),
                ctx.moid.clone(),
                ctx.mhash.clone(),
            ];
            let mut parts: Vec<Part<'_>> = vec![Part::Text(b"context")];
            for field in &fields {
                parts.push(Part::Text(b"\t"));
                parts.push(Part::Arg(field));
            }
            parts.push(Part::Text(b"\n"));
            let written = self.with_stdout(
                sites::CONTEXT_SAVE_ROW.line,
                out,
                true,
                "contexts",
                &mut |take| take.printf(sites::CONTEXT_SAVE_ROW, &parts),
            )?;
            if written != Some(true) {
                return Ok(false);
            }
        }
        for (pair, list) in self.config.ctx.root_list.items() {
            for n in list {
                let field = path_field(
                    &self
                        .config
                        .ctx
                        .root_paths
                        .get(n)
                        .cloned()
                        .unwrap_or_default(),
                );
                let written = self.with_stdout(
                    sites::CONTEXT_SAVE_ROOT.line,
                    out,
                    true,
                    "contexts",
                    &mut |take| {
                        take.printf(
                            sites::CONTEXT_SAVE_ROOT,
                            &[
                                Part::Text(b"root\t"),
                                Part::Arg(&pair),
                                Part::Text(b"\t"),
                                Part::Arg(&field),
                                Part::Text(b"\n"),
                            ],
                        )
                    },
                )?;
                if written != Some(true) {
                    return Ok(false);
                }
            }
        }
        Ok(true)
    }

    /// `ORIGIN_CHANGED=…`。
    pub(super) fn set_origin_changed(&mut self, value: Vec<u8>) {
        self.set("ORIGIN_CHANGED", &value);
        self.g.origin_changed = value;
    }

    /// `${CTX_GD[$id]}` の添え字。旧版が止まる形なら、同じ文を出して同じ終わり方をする
    /// (記録の `root` の行の字面は、数字とコロンだけなら何でも通る)。
    fn plan_subscript(&mut self, site: sites::Site, text: &[u8], shown: &str) -> Flow<usize> {
        match subscript(text, self.config.ctx.list.len()) {
            Subscript::Index(index) => Ok(index),
            Subscript::Unbound => {
                Err(self.fatal(site, format!("{shown}: unbound variable").as_bytes(), 1))
            }
            Subscript::Bad => Err(self.fatal(site, b"CTX_GD: bad array subscript", 1)),
            Subscript::Base(token) => Err(self.arithmetic_error(site, &token, &token)),
            Subscript::Syntax { operand, token } => {
                let message: &[u8] = if operand {
                    b": syntax error: operand expected (error token is \""
                } else {
                    b": syntax error in expression (error token is \""
                };
                let text = [text, message, &token, b"\")"].concat();
                Err(self.fatal(site, &text, 0))
            }
        }
    }

    /// `context_plan_costs` :1332-1363。
    pub(super) fn context_plan_costs(&mut self) -> Flow<bool> {
        self.vars.enter();
        self.vars
            .local(&["id", "owner", "pair", "n", "cost", "total", "child"]);
        let keep_gd = self.config.gitdir.clone();
        let keep_common = self.config.common.clone();
        self.vars.local_set("keep_gd", &keep_gd);
        self.vars.local_set("keep_common", &keep_common);
        self.vars.local_array(&["original_roots"]);
        let original_roots = self.config.roots.clone();
        let result = self.context_plan_costs_body();
        self.config.roots = original_roots;
        self.config.gitdir = keep_gd.clone();
        self.config.common = keep_common.clone();
        self.set("CONFIG_GITDIR", &keep_gd);
        self.set("CONFIG_COMMON", &keep_common);
        if let Ok(true) = result {
            let cost = self.ctx(0).main_cost;
            self.config.budget.git_cost = cost;
            self.set_num("CONFIG_GIT_COST", cost);
        }
        self.vars.leave();
        result
    }

    fn context_plan_costs_body(&mut self) -> Flow<bool> {
        for (pair, list) in self.config.ctx.root_list.items() {
            self.set("pair", &pair);
            // id="${pair%%:*}"; owner="${pair#*:}"(`:` が無ければ、どちらも全部)
            let (id_text, owner_text) = match pair.iter().position(|b| *b == b':') {
                Some(colon) => (
                    pair.get(..colon).unwrap_or_default().to_vec(),
                    pair.get(colon + 1..).unwrap_or_default().to_vec(),
                ),
                None => (pair.clone(), pair.clone()),
            };
            self.set("id", &id_text);
            self.set("owner", &owner_text);
            self.config.roots = list
                .iter()
                .map(|n| {
                    self.config
                        .ctx
                        .root_paths
                        .get(*n)
                        .cloned()
                        .unwrap_or_default()
                })
                .collect();
            let id = self.plan_subscript(sites::PLAN_COSTS_ID, &id_text, "CTX_GD[$id]")?;
            self.config.gitdir = self.ctx(id).gd;
            self.config.common = self.ctx(id).common;
            let (gd, common) = (self.config.gitdir.clone(), self.config.common.clone());
            self.set("CONFIG_GITDIR", &gd);
            self.set("CONFIG_COMMON", &common);
            if !self.plan_config_git()? {
                return Ok(false);
            }
            let mut cost = self.config.budget.graph_cost.unwrap_or(0);
            self.set_num("cost", cost);
            if id_text != owner_text {
                let owner =
                    self.plan_subscript(sites::PLAN_COSTS_OWNER, &owner_text, "CTX_GD[$owner]")?;
                self.config.gitdir = self.ctx(owner).gd;
                self.config.common = self.ctx(owner).common;
                let (gd, common) = (self.config.gitdir.clone(), self.config.common.clone());
                self.set("CONFIG_GITDIR", &gd);
                self.set("CONFIG_COMMON", &common);
                if !self.plan_config_git()? {
                    return Ok(false);
                }
                let other = self.config.budget.graph_cost.unwrap_or(0);
                if cost < other {
                    cost = other;
                    self.set_num("cost", cost);
                }
            }
            self.config.ctx.pair_cost.insert(pair.clone(), cost);
        }
        for id in 0..self.config.ctx.list.len() {
            self.set_num("id", id as u64);
            let key = format!("{id}:{id}").into_bytes();
            let cost = self.config.ctx.pair_cost.get(&key).copied().unwrap_or(0);
            self.set_num("cost", cost);
            let mut total = sat_mul(cost, 16);
            self.config.budget.sat = Some(total);
            self.set_num("total", total);
            for child in self.ctx(id).children.clone() {
                self.set_num("child", child as u64);
                let gd = self.ctx(child).gd;
                if gd.is_empty() || !paths::is_dir(&gd) {
                    continue;
                }
                let key = format!("{child}:{id}").into_bytes();
                let pair = self.config.ctx.pair_cost.get(&key).copied().unwrap_or(0);
                let part = sat_mul(pair, 3);
                total = sat_add(total, part);
                self.config.budget.sat = Some(total);
                self.set_num("total", total);
            }
            if let Some(bad) = self.ctx(id).msize_bad {
                return Err(self.arithmetic_error(sites::SAT_MUL, &bad, &bad));
            }
            let part = sat_mul(self.ctx(id).msize, 2);
            let value = sat_add(total, part);
            self.config.budget.sat = Some(value);
            self.set_num("SAT", value);
            if let Some(ctx) = self.ctx_mut(id) {
                ctx.main_cost = value;
            }
        }
        Ok(true)
    }

    /// `context_reserve_command`。
    fn context_reserve_command(&mut self, id: usize) -> bool {
        let cost = self.ctx(id).main_cost;
        let ok = self.config.budget.reserve_bytes(cost);
        self.sync_budget();
        ok
    }

    /// `context_validate_formats` :1367-1379。
    fn context_validate_formats(&mut self) -> Flow<bool> {
        self.vars.enter();
        self.vars.local(&["id"]);
        let result = self.context_validate_formats_body();
        self.vars.leave();
        result
    }

    fn context_validate_formats_body(&mut self) -> Flow<bool> {
        self.set("id", "1");
        for id in 1..self.config.ctx.list.len() {
            self.set_num("id", id as u64);
            let ctx = self.ctx(id);
            if ctx.gd.is_empty() || !paths::is_dir(&ctx.gd) {
                continue;
            }
            let parent = ctx.parent.max(0) as usize;
            let own = self
                .config
                .ctx
                .pair_cost
                .get(format!("{id}:{id}").as_bytes())
                .copied()
                .unwrap_or(0);
            let with_parent = self
                .config
                .ctx
                .pair_cost
                .get(format!("{id}:{parent}").as_bytes())
                .copied()
                .unwrap_or(0);
            let sum = sat_add(own, with_parent);
            let cost = sat_mul(sum, 16);
            self.config.budget.sat = Some(cost);
            let ok = self.config.budget.reserve_bytes(cost);
            self.sync_budget();
            if !ok {
                return Ok(false);
            }
            self.g.git_used = true;
            self.set("GIT_USED", "1");
            let work = self.shell.work.clone().unwrap_or_default();
            let out = [work.as_slice(), b"/context-format"].concat();
            let mut args = argv(&[GIT_PRE]);
            args.push([b"--git-dir=".as_slice(), ctx.gd.as_slice()].concat());
            args.push(b"-C".to_vec());
            args.push(self.ctx(parent).wt);
            args.push(b"rev-parse".to_vec());
            args.push(b"--is-bare-repository".to_vec());
            let mut launch = Launch::new(
                sites::VALIDATE_FORMATS_GIT.line,
                Form::EnvUnset {
                    unset: vec!["GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"],
                    set: Vec::new(),
                    in_subshell: false,
                    pairs: None,
                },
                b"git",
                args,
            );
            launch.stdout = Out::File(out.clone());
            launch.stderr = Out::DevNull;
            launch.notice = Some(sites::NOTICE_VALIDATE_FORMATS);
            if self.foreground(launch, "validate-format")? != 0 {
                return Ok(false);
            }
            let value =
                self.cat_substitution(sites::VALIDATE_FORMATS_CAT.line, &out, "context-format")?;
            match value.as_deref() {
                Some(b"true") | Some(b"false") => {}
                Some(_) => return Ok(false),
                None => {
                    // `case "$(cat …)"` の置換の子の失敗で、受け継いだ ERR の罠が子で動く(親は続く)。
                    self.shell.err_echo(1, sites::VALIDATE_FORMATS_CAT.line);
                    return Ok(false);
                }
            }
        }
        Ok(true)
    }

    /// `collect_context_plan` :1380-1391。
    pub fn collect_context_plan(&mut self) -> Flow<bool> {
        // local id n p main_roots=("${CONFIG_ROOTS[@]}")
        self.vars.enter();
        self.vars.local(&["id", "n", "p"]);
        self.vars.local_array(&["main_roots"]);
        let result = self.collect_context_plan_body();
        self.vars.leave();
        result
    }

    fn collect_context_plan_body(&mut self) -> Flow<bool> {
        let main_roots = self.config.roots.clone();
        self.context_reset();
        self.config.select_compare = false;
        self.set("SELECT_MODE", "take");
        let (top, gitdir, common) = (
            self.g.top.clone(),
            self.config.gitdir.clone(),
            self.config.common.clone(),
        );
        let _ = &top;
        if self.context_new(&top, &gitdir, &common, -1, true).is_none() {
            return Ok(false);
        }
        for p in &main_roots {
            self.set("p", p);
            if !self.context_root(b"0:0", p) {
                return Ok(false);
            }
        }
        if !self.context_format(0)? {
            return Ok(false);
        }
        let mut id = 0usize;
        self.set("id", "0");
        while id < self.config.ctx.list.len() {
            if !self.context_select(id)? {
                return Ok(false);
            }
            id += 1;
            self.set_num("id", id as u64);
        }
        if !self.context_plan_costs()? {
            return Ok(false);
        }
        if !self.context_validate_formats()? {
            return Ok(false);
        }
        let out = [
            self.shell.take.new_state.as_slice(),
            b"/snapshot/config-contexts.txt",
        ]
        .concat();
        self.context_save(&out)
    }

    /// `context_real_git <id> …`(`env -u GIT_OBJECT_DIRECTORY -u GIT_ALTERNATE_OBJECT_DIRECTORIES git …`)。
    fn context_real_args(&self, id: usize, rest: &[&[u8]]) -> Vec<Vec<u8>> {
        let mut args = argv(&[GIT_PRE, &[b"-C"]]);
        args.push(self.ctx(id).wt);
        args.extend(rest.iter().map(|a| a.to_vec()));
        args
    }

    /// `context_real_git` の前景の起動。関数の `local id="$1"` は、`id` が export されていれば環境を作り直させる。
    fn context_real_git(&mut self, id: usize, launch: Launch, label: &str) -> Flow<i32> {
        self.vars.enter();
        self.vars.local_set("id", id.to_string());
        let result = self.foreground(launch, label);
        self.vars.leave();
        result
    }

    /// `printf … >>"$out/6-contexts.txt"` の 1 命令。書けたかを返す。
    fn contexts_row(
        &mut self,
        out: &[u8],
        site: sites::Site,
        head: &[u8],
        value: &[u8],
    ) -> Flow<bool> {
        let value = value.to_vec();
        let head = head.to_vec();
        let wrote = self.with_stdout(site.line, out, true, "6-contexts", &mut |take| {
            take.printf(
                site,
                &[Part::Arg(&head), Part::Arg(&value), Part::Text(b"\n")],
            )
        })?;
        Ok(wrote == Some(true))
    }

    /// `collect_context_snapshots` :1459-1489。
    pub fn collect_context_snapshots(&mut self, out: &[u8]) -> Flow<bool> {
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars
            .local(&["id", "base", "rc", "file", "hash", "part", "i"]);
        self.vars.local_array(&["made"]);
        // `context_real_git` の中の起動の行(子の環境の `LINENO`)。
        self.function_line = sites::CONTEXT_REAL_GIT.line;
        let result = self.collect_context_snapshots_body(out);
        self.function_line = 0;
        self.vars.leave();
        result
    }

    fn collect_context_snapshots_body(&mut self, out: &[u8]) -> Flow<bool> {
        let contexts = [out, b"/6-contexts.txt"].concat();
        if !self.write_file(sites::CONTEXTS_TRUNCATE.line, &contexts, b"", "6-contexts")? {
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        for id in 1..self.config.ctx.list.len() {
            self.set_num("id", id as u64);
            let ctx = self.ctx(id);
            if !ctx.active {
                continue;
            }
            self.parent_fork(sites::CONTEXTS_CONTEXT.line);
            self.contexts_row(
                &contexts,
                sites::CONTEXTS_CONTEXT,
                b"context\t",
                &path_field(&ctx.wt),
            )?;
            self.contexts_row(&contexts, sites::CONTEXTS_HEAD, b"head\t", &ctx.head)?;
            let stage = [work.as_slice(), format!("/context-{id}-stage.z").as_bytes()].concat();
            let Some(hash) = self.sha256_file_loud(&stage, "context-stage")? else {
                return Ok(false);
            };
            self.set("hash", &hash);
            self.contexts_row(&contexts, sites::CONTEXTS_INDEX, b"index\t", &hash)?;
            let reserved = self.reserve_context_env(id);
            self.set_num("i", super::super::guard_env::READS);
            if !reserved || !self.new_guard_env(&ctx.wt)? {
                return Ok(false);
            }
            let made = self.g.guard_env.clone();
            let mut base = ctx.head.clone();
            self.set("base", &base);
            if base == b"-" {
                if !self.context_reserve_command(id) {
                    return Ok(false);
                }
                let args =
                    self.context_real_args(id, &[b"hash-object", b"-t", b"tree", b"/dev/null"]);
                // 親は :1476 で fork する。子の中の `local id="$1"` は、`id` が export されていれば作り直させる。
                self.parent_fork(sites::CONTEXTS_HASH_OBJECT.line);
                self.vars.touch(&["id"]);
                let (rc, value) = self.substitution(
                    sites::CONTEXTS_HASH_OBJECT.line,
                    self.context_form(true),
                    args,
                    Out::DevNull,
                    Vec::new(),
                    "context-hash-object",
                )?;
                if rc != 0 {
                    return Ok(false);
                }
                base = value;
                self.set("base", &base);
            }
            if !self.context_reserve_command(id) {
                return Ok(false);
            }
            let file = [work.as_slice(), b"/context-diff.bin"].concat();
            self.set("file", &file);
            let mut rest: Vec<&[u8]> = DIFF_CFG.to_vec();
            rest.extend_from_slice(&[
                b"diff",
                b"--binary",
                b"--no-ext-diff",
                b"--no-textconv",
                b"--submodule=short",
                b"--ignore-submodules=dirty",
            ]);
            rest.push(&base);
            rest.extend_from_slice(&[b"--", b"."]);
            let args = self.context_real_args(id, &rest);
            let mut launch = Launch::new(
                sites::CONTEXTS_DIFF.line,
                self.context_form(false),
                b"git",
                args,
            );
            launch.stdout = Out::File(file.clone());
            launch.stderr = Out::DevNull;
            if self.context_real_git(id, launch, "context-diff")? != 0 {
                return Ok(false);
            }
            let Some(hash) = self.sha256_file_loud(&file, "context-diff")? else {
                return Ok(false);
            };
            self.set("hash", &hash);
            self.contexts_row(&contexts, sites::CONTEXTS_DIFF_ROW, b"diff\t", &hash)?;
            if !self.context_reserve_command(id) {
                return Ok(false);
            }
            let file = [work.as_slice(), b"/context-status.z"].concat();
            self.set("file", &file);
            let args = self.context_real_args(
                id,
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
            );
            let mut launch = Launch::new(
                sites::CONTEXTS_STATUS.line,
                self.context_form(false),
                b"git",
                args,
            );
            launch.stdout = Out::File(file.clone());
            launch.stderr = Out::DevNull;
            if self.context_real_git(id, launch, "context-status")? != 0 {
                return Ok(false);
            }
            let Some(hash) = self.sha256_file_loud(&file, "context-status")? else {
                return Ok(false);
            };
            self.set("hash", &hash);
            self.contexts_row(&contexts, sites::CONTEXTS_STATUS_ROW, b"status\t", &hash)?;
            if !self.reserve_context_env(id) || !self.same_guard_env(&ctx.wt, &made)? {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// 組を 1 回作る分の予約(下のリポジトリの読み取り 4 回)。
    fn reserve_context_env(&mut self, id: usize) -> bool {
        (0..super::super::guard_env::READS).all(|_| self.context_reserve_command(id))
    }
}
