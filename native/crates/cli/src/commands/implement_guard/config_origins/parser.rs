//! 隔離 parser と include の展開の予約(`init_config_parser` :775-780・`isolated_config_git` :781-789・
//! `probe_config_depth` :790-818・`held_config_branch` :820-852・`config_edge_active` :853-874・
//! `plan_config_git` :875-920・`write_generated_config` :760-764・`parse_candidate_includes` :1718-1773)。
use super::super::git::{Form, Launch, Out};
use super::super::meta::{Data, read_data};
use super::super::paths;
use super::super::shell::{Flow, Part};
use super::super::sites;
use super::super::take::{Take, fault};
use super::super::text::quoteaf;
use super::budget::{CONFIG_FILE_LIMIT, CONFIG_LIMIT, sat_add};
use dev_workflow_platform::implement_guard as os;
use std::collections::{HashMap, HashSet};
use std::ffi::OsStr;
use std::os::fd::AsRawFd;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// C の地域設定の `[[:space:]]`。
fn space(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r')
}

fn contains(haystack: &[u8], needle: &[u8]) -> bool {
    haystack.windows(needle.len()).any(|w| w == needle)
}

impl Take<'_> {
    /// `mkdir -p -- <パス>…`(道具の文を出す)。全部作れたら真。
    pub fn mkdir_p(&mut self, line: u32, dirs: &[Vec<u8>], label: &str, quiet: bool) -> Flow<bool> {
        self.parent_fork(line);
        let mut ok = true;
        for dir in dirs {
            let result = match fault(self.shell, &format!("fail:mkdir:{label}")) {
                Some(errno) => Err(errno),
                None => {
                    let mut builder = std::fs::DirBuilder::new();
                    builder.recursive(true);
                    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o777);
                    match builder.create(path(dir)) {
                        Ok(()) if paths::is_dir(dir) => Ok(()),
                        Ok(()) => Err(os::errno::EEXIST),
                        Err(error) => Err(error.raw_os_error().unwrap_or(os::errno::EIO)),
                    }
                }
            };
            if let Err(errno) = result {
                ok = false;
                if !quiet {
                    let mut text = b"cannot create directory ".to_vec();
                    text.extend_from_slice(&quoteaf(dir));
                    if self
                        .shell
                        .tool_error(b"mkdir", &text, Some(errno))
                        .is_some()
                    {
                        break;
                    }
                }
            }
        }
        self.shell.tool_point(&format!("mkdir:{label}"))?;
        Ok(ok)
    }

    /// `printf '%s' "$content" >"$target"`(と `: >"$target"`)。書けたら真。
    pub fn write_file(
        &mut self,
        line: u32,
        target: &[u8],
        content: &[u8],
        label: &str,
    ) -> Flow<bool> {
        let site = sites::Site {
            name: "write-file",
            line,
            err_line: line,
            text: "",
            errexit: false,
        };
        let content = content.to_vec();
        let written = self.with_stdout(line, target, false, label, &mut |take| {
            if content.is_empty() {
                return Ok(true);
            }
            take.printf(site, &[Part::Arg(&content)])
        })?;
        Ok(written == Some(true))
    }

    /// `write_generated_config` :760-764(長さ ≤ `CONFIG_FILE_LIMIT`)。
    pub fn write_generated_config(&mut self, target: &[u8], content: &[u8]) -> Flow<bool> {
        // local target="$1" content="$2" LC_ALL=C
        self.vars.enter();
        self.vars.local_set("target", target);
        self.vars.local_set("content", content);
        self.vars.local_set("LC_ALL", "C");
        let result = if content.len() as u64 > CONFIG_FILE_LIMIT {
            Ok(false)
        } else {
            self.write_file(sites::WRITE_GENERATED.line, target, content, "generated")
        };
        self.vars.leave();
        result
    }

    /// `init_config_parser` :775-780。
    pub fn init_config_parser(&mut self) -> Flow<bool> {
        let cwd = self.config.parse_cwd.clone();
        let dirs = vec![
            [cwd.as_slice(), b"/repo.git/objects"].concat(),
            [cwd.as_slice(), b"/repo.git/refs"].concat(),
        ];
        if !self.mkdir_p(776, &dirs, "config-parse", false)? {
            return Ok(false);
        }
        let config = [cwd.as_slice(), b"/repo.git/config"].concat();
        if !self.write_file(
            sites::INIT_PARSER_CONFIG.line,
            &config,
            b"",
            "parser-config",
        )? {
            return Ok(false);
        }
        let head = [cwd.as_slice(), b"/repo.git/HEAD"].concat();
        self.write_file(
            sites::INIT_PARSER_HEAD.line,
            &head,
            b"ref: refs/heads/guard\n",
            "parser-head",
        )
    }

    /// `isolated_config_git … ><ファイル>`(前景。stderr は捨てる)。
    pub fn isolated_to_file(
        &mut self,
        line: u32,
        out: &[u8],
        rest: &[Vec<u8>],
        label: &str,
    ) -> Flow<i32> {
        // local home_env=()
        self.vars.enter();
        self.vars.local_array(&["home_env"]);
        let mut launch = Launch::new(
            line,
            Form::EnvClear {
                set: self.isolated_env(),
            },
            b"git",
            self.isolated_args(rest),
        );
        launch.stdout = Out::File(out.to_vec());
        launch.stderr = Out::DevNull;
        // env -i は isolated_config_git の :785 で動く。
        launch.fork_line = 785;
        launch.notice = Some(sites::NOTICE_ISOLATED);
        let status = self.foreground(launch, label);
        self.vars.leave();
        status
    }

    /// `$(cat "<ファイル>")`(コマンド置換。末尾の改行を全部落とす。NUL は落として警告)。
    pub fn cat_substitution(
        &mut self,
        line: u32,
        file: &[u8],
        label: &str,
    ) -> Flow<Option<Vec<u8>>> {
        let data = match fault(self.shell, &format!("fail:cat:{label}")) {
            Some(_) => None,
            None => match std::fs::read(path(file)) {
                Ok(data) => Some(data),
                Err(error) => {
                    let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                    self.shell.cat_notice(file, errno);
                    None
                }
            },
        };
        self.shell.tool_point(&format!("cat:{label}"))?;
        let Some(data) = data else {
            return Ok(None);
        };
        let (value, had_nul) = super::super::git::substitution(&data);
        if had_nul {
            self.shell.redirect_error_text(
                line,
                b"",
                b"warning: command substitution: ignored null byte in input",
            );
        }
        Ok(Some(value))
    }

    /// `probe_config_depth` :790-818。
    pub fn probe_config_depth(&mut self) -> Flow<bool> {
        // [ "${CONFIG_DEPTH_PROBED:-0}" -eq 0 ] || return 0(一度も代入していなければ、受け継いだ値を読む)。
        if self.config.depth_probed {
            return Ok(true);
        }
        if let Some(value) = self
            .vars
            .value("CONFIG_DEPTH_PROBED")
            .filter(|v| !v.is_empty())
        {
            match super::super::childenv::legal_number(&value) {
                Some(0) => {}
                Some(_) => return Ok(true),
                None => {
                    let mut text = value.clone();
                    text.extend_from_slice(b": integer expression expected");
                    self.shell
                        .redirect_error_text(sites::PROBE_DEPTH_TEST.line, b"[", &text);
                    return Ok(true);
                }
            }
        }
        // local n rc=0 graph=0 content LC_ALL=C
        self.vars.enter();
        self.vars.local(&["n"]);
        self.vars.local_set("rc", "0");
        self.vars.local_set("graph", "0");
        self.vars.local(&["content"]);
        self.vars.local_set("LC_ALL", "C");
        let result = self.probe_config_depth_body();
        self.vars.leave();
        result
    }

    fn probe_config_depth_body(&mut self) -> Flow<bool> {
        let cwd = self.config.parse_cwd.clone();
        let mut graph: u64 = 0;
        for n in 0..11u64 {
            self.set_num("n", n);
            let content = format!("[include]\npath = depth-{}\n", n + 1).into_bytes();
            self.set("content", &content);
            let target = [cwd.as_slice(), format!("/depth-{n}").as_bytes()].concat();
            if !self.write_generated_config(&target, &content)? {
                return Ok(false);
            }
            graph = sat_add(graph, content.len() as u64);
            self.config.budget.sat = Some(graph);
            self.set_num("SAT", graph);
            self.set_num("graph", graph);
        }
        self.set_num("n", 11);
        let content = b"[guard]\ndepth = reached\n".to_vec();
        self.set("content", &content);
        let target = [cwd.as_slice(), b"/depth-11"].concat();
        if !self.write_generated_config(&target, &content)? {
            return Ok(false);
        }
        graph = sat_add(graph, content.len() as u64);
        self.config.budget.sat = Some(graph);
        self.set_num("graph", graph);
        let ok = self.config.budget.reserve_generated(graph, 0, 0);
        self.sync_budget();
        if !ok {
            return Ok(false);
        }
        self.g.git_used = true;
        self.set("GIT_USED", "1");
        let work = self.shell.work.clone().unwrap_or_default();
        let out = [work.as_slice(), b"/depth.out"].concat();
        let depth0 = [cwd.as_slice(), b"/depth-0"].concat();
        let rest: Vec<Vec<u8>> = vec![
            b"config".to_vec(),
            b"--file".to_vec(),
            depth0.clone(),
            b"--includes".to_vec(),
            b"--get".to_vec(),
            b"guard.depth".to_vec(),
        ];
        let rc = self.isolated_to_file(sites::PROBE_DEPTH_FIRST.line, &out, &rest, "depth-11")?;
        self.set("rc", rc.to_string());
        let empty = !self.has_bytes(&out);
        if !(rc != 0 && empty) {
            return Ok(false);
        }
        let mut graph: u64 = 0;
        self.set("graph", "0");
        for n in 0..10u64 {
            self.set_num("n", n);
            let content = format!("[include]\npath = depth-{}\n", n + 1).into_bytes();
            self.set("content", &content);
            graph = sat_add(graph, content.len() as u64);
            self.config.budget.sat = Some(graph);
            self.set_num("graph", graph);
        }
        self.set_num("n", 10);
        let content = b"[guard]\ndepth = reached\n".to_vec();
        self.set("content", &content);
        let target = [cwd.as_slice(), b"/depth-10"].concat();
        if !self.write_generated_config(&target, &content)? {
            return Ok(false);
        }
        let total = sat_add(graph, content.len() as u64);
        self.config.budget.sat = Some(total);
        let ok = self.config.budget.reserve_generated(total, 0, 0);
        self.sync_budget();
        if !ok {
            return Ok(false);
        }
        let rc = self.isolated_to_file(sites::PROBE_DEPTH_SECOND.line, &out, &rest, "depth-10")?;
        if rc != 0 {
            return Ok(false);
        }
        let value = self.cat_substitution(sites::PROBE_DEPTH_CAT.line, &out, "depth")?;
        if value.as_deref() != Some(b"reached".as_slice()) {
            return Ok(false);
        }
        self.config.depth_probed = true;
        self.set("CONFIG_DEPTH_PROBED", "1");
        Ok(true)
    }

    /// `held_config_branch` :820-852(真は `return 0`)。
    pub fn held_config_branch(&mut self) -> Flow<bool> {
        // local p="$CONFIG_GITDIR/HEAD" raw ref n part rest current; local -A seen=()
        self.vars.enter();
        let mut p = [self.config.gitdir.as_slice(), b"/HEAD"].concat();
        self.vars.local_set("p", &p);
        self.vars
            .local(&["raw", "ref", "n", "part", "rest", "current"]);
        self.vars.local_array(&["seen"]);
        let result = self.held_config_branch_body(&mut p);
        self.vars.leave();
        result
    }

    fn held_config_branch_body(&mut self, p: &mut Vec<u8>) -> Flow<bool> {
        self.config.branch.clear();
        self.set("CONFIG_BRANCH", b"");
        let common = self.config.common.clone();
        if paths::exists(&[common.as_slice(), b"/reftable"].concat()) {
            return Ok(false);
        }
        let mut seen: HashSet<Vec<u8>> = HashSet::new();
        for n in 0..40u64 {
            self.set_num("n", n);
            if !paths::exists(p) && !paths::is_link(p) {
                return Ok(n > 0);
            }
            if !(paths::is_file(p) && !paths::is_link(p) && paths::readable(p)) {
                return Ok(false);
            }
            let reserved = self.config.budget.reserve_read(p);
            self.sync_budget();
            self.shell.tool_point("stat-target-size")?;
            if !reserved {
                return Ok(false);
            }
            let Some(raw) = self.cat_substitution(sites::HELD_BRANCH_CAT.line, p, "held-head")?
            else {
                return Ok(false);
            };
            self.set("raw", &raw);
            let Some(after) = raw.strip_prefix(b"ref:") else {
                return Ok(true);
            };
            let mut reference = after.to_vec();
            while reference.first().is_some_and(|b| space(*b)) {
                reference.remove(0);
            }
            while reference.last().is_some_and(|b| space(*b)) {
                reference.pop();
            }
            self.set("ref", &reference);
            if !reference.starts_with(b"refs/heads/") {
                return Ok(false);
            }
            if reference.contains(&b'\n')
                || contains(&reference, b"..")
                || contains(&reference, b"//")
                || reference.last() == Some(&b'/')
                || contains(&reference, b"\\\\")
            {
                return Ok(false);
            }
            if !seen.insert(reference.clone()) {
                return Ok(false);
            }
            self.config.branch.clone_from(&reference);
            self.set("CONFIG_BRANCH", &reference);
            let mut rest = reference.clone();
            let mut current = common.clone();
            self.set("rest", &rest);
            self.set("current", &current);
            while !rest.is_empty() {
                let (part, tail) = match rest.iter().position(|b| *b == b'/') {
                    Some(slash) => (
                        rest.get(..slash).unwrap_or_default().to_vec(),
                        rest.get(slash + 1..).unwrap_or_default().to_vec(),
                    ),
                    None => (rest.clone(), Vec::new()),
                };
                rest = tail;
                current.push(b'/');
                current.extend_from_slice(&part);
                self.set("part", &part);
                self.set("rest", &rest);
                self.set("current", &current);
                if paths::is_link(&current) {
                    return Ok(false);
                }
                if !rest.is_empty() && paths::exists(&current) && !paths::is_dir(&current) {
                    return Ok(false);
                }
            }
            *p = [common.as_slice(), b"/", reference.as_slice()].concat();
            self.set("p", p.as_slice());
        }
        Ok(false)
    }

    /// `config_edge_active` :853-874(`CONFIG_ACTIVE` を決める。真は `return 0`)。
    pub fn config_edge_active(&mut self, key: &[u8]) -> Flow<bool> {
        // local key="$1" condition escaped rc=0 content marker graph LC_ALL=C
        self.vars.enter();
        self.vars.local_set("key", key);
        self.vars.local(&["condition", "escaped"]);
        self.vars.local_set("rc", "0");
        self.vars.local(&["content", "marker", "graph"]);
        self.vars.local_set("LC_ALL", "C");
        let result = self.config_edge_active_body(key);
        self.vars.leave();
        result
    }

    fn config_edge_active_body(&mut self, key: &[u8]) -> Flow<bool> {
        self.config.active = true;
        self.set("CONFIG_ACTIVE", "1");
        let onbranch = key.starts_with(b"includeif.onbranch:")
            && key.ends_with(b".path")
            && key.len() >= b"includeif.onbranch:".len() + b".path".len();
        if !onbranch {
            return Ok(true);
        }
        if !self.config.branch_known {
            return Ok(true);
        }
        if self.config.branch.is_empty() {
            self.config.active = false;
            self.set("CONFIG_ACTIVE", "0");
            return Ok(true);
        }
        let condition = key
            .strip_prefix(b"includeif.")
            .unwrap_or(key)
            .strip_suffix(b".path")
            .unwrap_or(key)
            .to_vec();
        self.set("condition", &condition);
        let mut escaped = Vec::new();
        for &byte in &condition {
            if byte == b'\\' {
                escaped.extend_from_slice(b"\\\\");
            } else {
                escaped.push(byte);
            }
        }
        let mut quoted = Vec::new();
        for &byte in &escaped {
            if byte == b'"' {
                quoted.extend_from_slice(b"\\\"");
            } else {
                quoted.push(byte);
            }
        }
        let escaped = quoted;
        self.set("escaped", &escaped);
        let mut content = b"[includeIf \"".to_vec();
        content.extend_from_slice(&escaped);
        content.extend_from_slice(b"\"]\npath = marker\n");
        self.set("content", &content);
        let marker = b"[guard]\ncondition = active\n".to_vec();
        self.set("marker", &marker);
        let cwd = self.config.parse_cwd.clone();
        if !self.write_generated_config(&[cwd.as_slice(), b"/condition"].concat(), &content)? {
            return Ok(false);
        }
        if !self.write_generated_config(&[cwd.as_slice(), b"/marker"].concat(), &marker)? {
            return Ok(false);
        }
        let graph = sat_add(content.len() as u64, marker.len() as u64);
        self.config.budget.sat = Some(graph);
        self.set_num("graph", graph);
        let ok = self.config.budget.reserve_generated(graph, 0, 0);
        self.sync_budget();
        if !ok {
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        let out = [work.as_slice(), b"/condition.out"].concat();
        let rest: Vec<Vec<u8>> = vec![
            b"config".to_vec(),
            b"--file".to_vec(),
            [cwd.as_slice(), b"/condition"].concat(),
            b"--includes".to_vec(),
            b"--get".to_vec(),
            b"guard.condition".to_vec(),
        ];
        let rc = self.isolated_to_file(sites::EDGE_ACTIVE_GIT.line, &out, &rest, "condition")?;
        self.set("rc", rc.to_string());
        match rc {
            0 => {
                let value =
                    self.cat_substitution(sites::EDGE_ACTIVE_CAT.line, &out, "condition")?;
                if value.as_deref() != Some(b"active".as_slice()) {
                    return Ok(false);
                }
            }
            1 => {
                if self.has_bytes(&out) {
                    return Ok(false);
                }
                self.config.active = false;
                self.set("CONFIG_ACTIVE", "0");
            }
            _ => return Ok(false),
        }
        Ok(true)
    }

    /// `plan_config_git` :875-920。
    pub fn plan_config_git(&mut self) -> Flow<bool> {
        // local i p node from to level value total=0 cap=… branch_rc=0
        // local -A previous=() next=() active=() condition_result=()
        self.vars.enter();
        self.vars
            .local(&["i", "p", "node", "from", "to", "level", "value"]);
        self.vars.local_set("total", "0");
        self.vars.local_set("cap", (CONFIG_LIMIT + 1).to_string());
        self.vars.local_set("branch_rc", "0");
        self.vars
            .local_array(&["previous", "next", "active", "condition_result"]);
        let result = self.plan_config_git_body();
        self.vars.leave();
        result
    }

    fn plan_config_git_body(&mut self) -> Flow<bool> {
        let cap = CONFIG_LIMIT + 1;
        if !self.probe_config_depth()? {
            return Ok(false);
        }
        self.config.branch_known = true;
        self.set("CONFIG_BRANCH_KNOWN", "1");
        let branch_ok = self.held_config_branch()?;
        if !branch_ok {
            self.set("branch_rc", "1");
            self.config.branch_known = false;
            self.set("CONFIG_BRANCH_KNOWN", "0");
        }
        if self.config.branch_known && !self.config.branch.is_empty() {
            let head = [self.config.parse_cwd.as_slice(), b"/repo.git/HEAD"].concat();
            let mut content = b"ref: ".to_vec();
            content.extend_from_slice(&self.config.branch);
            content.push(b'\n');
            if !self.write_file(sites::PLAN_HEAD.line, &head, &content, "plan-head")? {
                return Ok(false);
            }
        }
        let mut condition_result: HashMap<Vec<u8>, bool> = HashMap::new();
        let mut active: Vec<bool> = Vec::with_capacity(self.config.edge_key.len());
        for index in 0..self.config.edge_key.len() {
            self.set_num("i", index as u64);
            let key = self.config.edge_key.get(index).cloned().unwrap_or_default();
            self.set("p", &key);
            let value = match condition_result.get(&key) {
                Some(value) => *value,
                None => {
                    if !self.config_edge_active(&key)? {
                        return Ok(false);
                    }
                    let value = self.config.active;
                    condition_result.insert(key.clone(), value);
                    value
                }
            };
            active.push(value);
        }
        let mut previous: HashMap<Vec<u8>, u64> = self.config.size.clone();
        for level in 0..10u64 {
            self.set_num("level", level);
            let mut next: HashMap<Vec<u8>, u64> = self.config.size.clone();
            for index in 0..self.config.edge_from.len() {
                if !active.get(index).copied().unwrap_or(false) {
                    continue;
                }
                let from = self
                    .config
                    .edge_from
                    .get(index)
                    .cloned()
                    .unwrap_or_default();
                let to_path = self.config.edge_to.get(index).cloned().unwrap_or_default();
                let Some(to) = self.config.node.get(&to_path).cloned() else {
                    continue;
                };
                let value =
                    next.get(&from).copied().unwrap_or(0) + previous.get(&to).copied().unwrap_or(0);
                next.insert(from, value.min(cap));
            }
            previous = next;
        }
        let mut total: u64 = 0;
        for root in self.config.roots.clone() {
            let Some(node) = self.config.node.get(&root).cloned() else {
                continue;
            };
            total = (total + previous.get(&node).copied().unwrap_or(0)).min(cap);
        }
        self.set_num("total", total);
        self.config.budget.graph_cost = Some(total);
        self.set_num("CONFIG_GRAPH_COST", total);
        let cost = super::budget::sat_mul(total, 16);
        self.config.budget.sat = Some(cost);
        self.config.budget.git_cost = cost;
        self.set_num("SAT", cost);
        self.set_num("CONFIG_GIT_COST", cost);
        Ok(true)
    }

    /// `parse_candidate_includes` :1718-1773(真は `return 0`)。
    pub fn parse_candidate_includes(&mut self, f: &[u8], linked: u64) -> Flow<bool> {
        // local f="$1" linked="${2:-0}" key value parent rc=0 before after bytes=0 before_walk after_walk seq parse_key file_ident parent_ident
        self.vars.enter();
        self.vars.local_set("f", f);
        self.vars.local_set("linked", linked.to_string());
        self.vars.local(&["key", "value", "parent"]);
        self.vars.local_set("rc", "0");
        self.vars.local(&["before", "after"]);
        self.vars.local_set("bytes", "0");
        self.vars.local(&[
            "before_walk",
            "after_walk",
            "seq",
            "parse_key",
            "file_ident",
            "parent_ident",
        ]);
        self.vars.local_array(&["queried"]);
        let result = self.parse_candidate_includes_body(f);
        self.vars.leave();
        result
    }

    fn parse_candidate_includes_body(&mut self, f: &[u8]) -> Flow<bool> {
        let mut parent = match f.iter().rposition(|b| *b == b'/') {
            Some(slash) => f.get(..slash).unwrap_or_default().to_vec(),
            None => f.to_vec(),
        };
        if parent.is_empty() {
            parent = b"/".to_vec();
        }
        self.set("parent", &parent);
        let Some(file_ident) = self.stat_identity(f, "parse-file")? else {
            return Ok(false);
        };
        self.set("file_ident", &file_ident);
        let Some(parent_ident) = self.stat_identity(&parent, "parse-parent")? else {
            return Ok(false);
        };
        self.set("parent_ident", &parent_ident);
        let mut parse_key = b"file:".to_vec();
        parse_key.extend_from_slice(&file_ident);
        parse_key.push(b'@');
        parse_key.extend_from_slice(&parent_ident);
        self.set("parse_key", &parse_key);
        self.config.node.insert(f.to_vec(), parse_key.clone());
        if self.config.parsed.contains(&parse_key) {
            return Ok(true);
        }
        self.config.parsed.insert(parse_key.clone());
        let size = self.target_size_loud(f);
        self.shell.tool_point("stat-target-size")?;
        let Some(size) = size else {
            return Ok(false);
        };
        self.config.size.insert(parse_key.clone(), size);
        let reserved = self.config.budget.reserve_read(f);
        self.sync_budget();
        self.shell.tool_point("stat-target-size")?;
        if !reserved {
            return Ok(false);
        }
        let Some(before) = self.sha256_file(f, "parse-before")? else {
            return Ok(false);
        };
        self.set("before", &before);
        self.config.parse_seq += 1;
        let seq = self.config.parse_seq;
        self.set_num("CONFIG_PARSE_SEQ", seq);
        self.set_num("seq", seq);
        let work = self.shell.work.clone().unwrap_or_default();
        self.set(
            "before_walk",
            [work.as_slice(), format!("/config-before-{seq}").as_bytes()].concat(),
        );
        self.set(
            "after_walk",
            [work.as_slice(), format!("/config-after-{seq}").as_bytes()].concat(),
        );
        let (ok, before_walk) = self.candidate_probe(f)?;
        if !ok {
            return Ok(false);
        }
        let reserved = self.config.budget.reserve_read(f);
        self.sync_budget();
        self.shell.tool_point("stat-target-size")?;
        if !reserved {
            return Ok(false);
        }
        let keys = [work.as_slice(), b"/config-keys.z"].concat();
        let rest: Vec<Vec<u8>> = vec![
            b"config".to_vec(),
            b"--file".to_vec(),
            f.to_vec(),
            b"--no-includes".to_vec(),
            b"--null".to_vec(),
            b"--name-only".to_vec(),
            b"--get-regexp".to_vec(),
            b"^(include\\.path|includeif\\..*\\.path)$".to_vec(),
        ];
        let rc = self.bounded_config_parse(&keys, rest)?;
        self.set("rc", rc.to_string());
        if rc != 0 {
            let empty = !self.has_bytes(&keys);
            if !(rc == 1 && empty) {
                return Ok(false);
            }
        } else if !self.include_keys(f, &keys, &parent, &parse_key)? {
            return Ok(false);
        }
        let reserved = self.config.budget.reserve_read(f);
        self.sync_budget();
        self.shell.tool_point("stat-target-size")?;
        if !reserved {
            return Ok(false);
        }
        let Some(after) = self.sha256_file(f, "parse-after")? else {
            return Ok(false);
        };
        self.set("after", &after);
        if before != after {
            return Ok(false);
        }
        let (ok, after_walk) = self.candidate_probe(f)?;
        if !ok {
            return Ok(false);
        }
        // cmp -s "$before_walk" "$after_walk"(道具の地点)
        self.parent_fork(1772);
        self.shell.tool_point("cmp")?;
        Ok(before_walk == after_walk)
    }

    /// 鍵のループ :1742-1766(`done 3<"$WORK/config-keys.z"`)。
    fn include_keys(
        &mut self,
        f: &[u8],
        keys_path: &[u8],
        parent: &[u8],
        parse_key: &[u8],
    ) -> Flow<bool> {
        let read = match fault(self.shell, "fail:open:config-keys") {
            Some(errno) => Data::Open(errno),
            None => read_data(keys_path, None),
        };
        let data = match read {
            // 途中で読めないとき、旧版は `read` の文を出して、読めた所までで続ける。
            Data::Read(data, failure) if failure.is_none() || self.shell.matches_old() => {
                let read = Data::Read(data, failure);
                self.shell
                    .loop_notice(sites::LOOP_INCLUDE_KEYS, keys_path, &read);
                match read {
                    Data::Read(data, _) => data,
                    Data::Open(_) => Vec::new(),
                }
            }
            Data::Open(errno) | Data::Read(_, Some(errno)) => {
                // `done 3<"$WORK/config-keys.z"` を開けない: bash の文(実際の errno)を出し、ループは走らない。
                // parse_candidate_includes は `||` の左辺で呼ばれるので、ループの失敗は無視して後へ進む。
                self.shell
                    .redirect_error(sites::INCLUDE_KEYS_LOOP.line, keys_path, errno);
                return Ok(true);
            }
            Data::Read(data, None) => data,
        };
        // 子へ渡す fd 3(`3<"$WORK/config-keys.z"`。位置は読んだ要素の NUL の直後)。
        let reader = super::super::take::open_high_read(keys_path);
        let mut queried: HashSet<Vec<u8>> = HashSet::new();
        let mut offset = 0usize;
        let work = self.shell.work.clone().unwrap_or_default();
        let values_path = [work.as_slice(), b"/config-values.z"].concat();
        let mut bytes: u64 = 0;
        loop {
            self.set("key", b"");
            // IFS= read -r -d '' key <&3
            let (key, complete) = match data
                .get(offset..)
                .and_then(|rest| rest.iter().position(|b| *b == 0).map(|end| (end, rest)))
            {
                Some((end, rest)) => {
                    let key = rest.get(..end).unwrap_or_default().to_vec();
                    offset += end + 1;
                    (key, true)
                }
                None => {
                    let key = data.get(offset..).unwrap_or_default().to_vec();
                    offset = data.len();
                    (key, false)
                }
            };
            self.vars.mark();
            self.set("key", &key);
            if !complete {
                if !key.is_empty() {
                    return Ok(false);
                }
                break;
            }
            if key.is_empty() {
                return Ok(false);
            }
            if queried.contains(&key) {
                continue;
            }
            queried.insert(key.clone());
            self.set("rc", "0");
            let reserved = self.config.budget.reserve_read(f);
            self.sync_budget();
            self.shell.tool_point("stat-target-size")?;
            if !reserved {
                return Ok(false);
            }
            let rest: Vec<Vec<u8>> = vec![
                b"config".to_vec(),
                b"--file".to_vec(),
                f.to_vec(),
                b"--no-includes".to_vec(),
                b"--null".to_vec(),
                b"--type=path".to_vec(),
                b"--get-all".to_vec(),
                key.clone(),
            ];
            let saved = std::mem::take(&mut self.loop_fds);
            if let Some(reader) = &reader {
                self.loop_fds = vec![(3, reader.as_raw_fd(), offset as u64)];
            }
            let rc = self.bounded_config_parse(&values_path, rest);
            self.loop_fds = saved;
            let rc = rc?;
            self.set("rc", rc.to_string());
            if rc != 0 {
                return Ok(false);
            }
            let values = self.loop_input(sites::LOOP_INCLUDE_VALUES, &values_path);
            let mut position = 0usize;
            loop {
                self.set("value", b"");
                let (value, complete) = match values
                    .get(position..)
                    .and_then(|rest| rest.iter().position(|b| *b == 0).map(|end| (end, rest)))
                {
                    Some((end, rest)) => {
                        let value = rest.get(..end).unwrap_or_default().to_vec();
                        position += end + 1;
                        (value, true)
                    }
                    None => {
                        let value = values.get(position..).unwrap_or_default().to_vec();
                        position = values.len();
                        (value, false)
                    }
                };
                self.vars.mark();
                self.set("value", &value);
                if !complete {
                    if !value.is_empty() {
                        return Ok(false);
                    }
                    break;
                }
                if value.is_empty() {
                    return Ok(false);
                }
                self.config.values += 1;
                bytes += value.len() as u64;
                self.set_num("CONFIG_VALUES", self.config.values);
                self.set_num("bytes", bytes);
                if self.config.values > 2000 || bytes > CONFIG_LIMIT {
                    return Ok(false);
                }
                let value = if value.first() == Some(&b'/') {
                    value
                } else {
                    [parent, b"/", value.as_slice()].concat()
                };
                self.set("value", &value);
                if !self.config.enqueue_candidate(&value) {
                    return Ok(false);
                }
                self.config.edge_from.push(parse_key.to_vec());
                self.config.edge_to.push(value);
                self.config.edge_key.push(key.clone());
            }
        }
        Ok(true)
    }
}
