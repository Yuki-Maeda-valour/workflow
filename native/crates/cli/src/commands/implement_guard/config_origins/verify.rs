//! S3I-C: 記録と今の設定の照合(`load_config_plan_roots`・`rebuild_config_plan` :926-966・`context_load`
//! :1303-1331・`check_context_plan` :1392-1404・`verify_config_origins`・`check_config_origins` :1908-1942)。
//!
//! - `check_config_origins` は Git を 1 回も起動しない(ファイルを読むだけ)。
//! - `check_context_plan` は、通常の設定が同じと分かった後にだけ呼ぶ。ここから先の Git は隔離したものだけ。
//! - 記録はダイジェストで守られているが、字面の検査を通る不正な値もある。旧版が bash の算術で止まる形
//!   (`08` など)では、同じ文と同じ終了値で止まる(基準の容器で測った)。
//! - 旧版はどれも `||`・`if` の中で呼ぶので、中の失敗で ERR の罠は動かない。
use super::super::meta::{field_value_quiet, fields};
use super::super::paths;
use super::super::shell::{Exit, Flow};
use super::super::sites::{self, Site};
use super::super::snapshot::read_lines;
use super::super::take::Take;
use super::budget::CONFIG_FILE_LIMIT;
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

/// `check_config_origins` の結果(終了値 0・1・2)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Origins {
    Same,
    Changed,
    /// 古い記録か、記録が無い。
    Missing,
}

/// 配列の添え字(数字とコロンだけの字面)を bash の算術で読んだ結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Subscript {
    Index(usize),
    /// その要素が無い。
    Unbound,
    /// 負の添え字が先頭より前。
    Bad,
    /// 基数に合わない数字(`08`)。
    Base(Vec<u8>),
    /// 式の誤り。`operand` は、値の要る所に演算子がある形。
    Syntax {
        operand: bool,
        token: Vec<u8>,
    },
}

/// 数字だけの字面を bash の算術の値にする(先頭の `0` は 8 進。桁あふれは 64 ビットで回る)。
pub fn arithmetic(digits: &[u8]) -> Option<i64> {
    let base: i64 = if digits.len() > 1 && digits.first() == Some(&b'0') {
        8
    } else {
        10
    };
    digits.iter().try_fold(0i64, |value, digit| {
        let digit = i64::from(digit - b'0');
        (digit < base).then(|| value.wrapping_mul(base).wrapping_add(digit))
    })
}

/// `${CTX_GD[$text]}` の添え字(要素は `count` 個で、欠けは無い)。
pub fn subscript(text: &[u8], count: usize) -> Subscript {
    let end = text
        .iter()
        .position(|b| !b.is_ascii_digit())
        .unwrap_or(text.len());
    let (digits, tail) = text.split_at(end);
    if digits.is_empty() {
        return Subscript::Syntax {
            operand: true,
            token: tail.to_vec(),
        };
    }
    let Some(value) = arithmetic(digits) else {
        return Subscript::Base(digits.to_vec());
    };
    if !tail.is_empty() {
        return Subscript::Syntax {
            operand: false,
            token: tail.to_vec(),
        };
    }
    let value = if value < 0 {
        value + i64::try_from(count).unwrap_or(i64::MAX)
    } else {
        value
    };
    if value < 0 {
        return Subscript::Bad;
    }
    match usize::try_from(value) {
        Ok(index) if index < count => Subscript::Index(index),
        _ => Subscript::Unbound,
    }
}

fn digits_only(value: &[u8]) -> bool {
    !value.is_empty() && value.iter().all(u8::is_ascii_digit)
}

/// 最初のタブの前と後(`${x%%<タブ>*}`・`${x#*<タブ>}`。タブが無ければ、どちらも全部)。
fn split_tab(value: &[u8]) -> (&[u8], &[u8]) {
    match value.iter().position(|b| *b == b'\t') {
        Some(tab) => (
            value.get(..tab).unwrap_or_default(),
            value.get(tab + 1..).unwrap_or_default(),
        ),
        None => (value, value),
    }
}

impl Take<'_> {
    /// `$STATE/snapshot/<名前>`。
    fn held_file(&self, name: &str) -> Vec<u8> {
        let state = self
            .context
            .checked
            .as_ref()
            .map(|checked| checked.state.clone())
            .unwrap_or_default();
        [state.as_slice(), b"/snapshot/", name.as_bytes()].concat()
    }

    /// 記録のファイルの行。開けなければ bash の文を出して `None`。
    pub fn held_lines(&mut self, site: Site, name: &str) -> Option<Vec<Vec<u8>>> {
        let file = self.held_file(name);
        match std::fs::read(Path::new(OsStr::from_bytes(&file))) {
            Ok(data) => Some(read_lines(&data)),
            Err(error) => {
                let errno = error
                    .raw_os_error()
                    .unwrap_or(dev_workflow_platform::implement_guard::errno::EIO);
                self.shell.redirect_error(site.line, &file, errno);
                None
            }
        }
    }

    /// `field_value`(`UNQ` にも入れる。`||` の中なので ERR の罠は動かない)。
    fn field_quiet(&mut self, value: &[u8]) -> Vec<u8> {
        let value = field_value_quiet(self.shell, value);
        self.set("UNQ", &value);
        value
    }

    /// 展開と算術の誤りで旧版が止まる形。`code` は終了値(配列の要素が無いときは 1。算術の誤りは、いちばん
    /// 外の命令へ戻って `trap - ERR; exit 0` へ進むので 0)。
    pub(super) fn fatal(&mut self, site: Site, text: &[u8], code: u8) -> Exit {
        self.shell.redirect_error_text(site.line, b"", text);
        self.shell.finish(code)
    }

    /// `<式>: value too great for base (error token is "<字面>")`。
    pub(super) fn arithmetic_error(&mut self, site: Site, text: &[u8], token: &[u8]) -> Exit {
        let message = [
            text,
            b": value too great for base (error token is \"",
            token,
            b"\")",
        ]
        .concat();
        self.fatal(site, &message, 0)
    }

    /// `[ "$value" -… ]` の値(10 進)。大きすぎれば bash の文を出して `None`(その `[` は 2 で終わる)。
    pub fn test_number(&mut self, site: Site, value: &[u8]) -> Option<i64> {
        let number = std::str::from_utf8(value).ok().and_then(|t| t.parse().ok());
        if number.is_none() {
            let text = [value, b": integer expression expected"].concat();
            self.shell.redirect_error_text(site.line, b"[", &text);
        }
        number
    }

    /// `check_config_origins` :1936-1942。
    pub fn check_config_origins(&mut self) -> Flow<Origins> {
        let record = self.held_file("config-origins.txt");
        let contexts = self.held_file("config-contexts.txt");
        if !paths::is_file(&record) || paths::is_link(&record) || !paths::is_file(&contexts) {
            return Ok(Origins::Missing);
        }
        self.config.budget.read_bytes = 0;
        self.config.roots.clear();
        self.set("CONFIG_READ_BYTES", "0");
        self.set_origin_changed(Vec::new());
        let Some(lines) = self.held_lines(sites::VERIFY_ORIGINS_OPEN, "config-origins.txt") else {
            return Ok(Origins::Changed);
        };
        self.config.expected = lines.into();
        let result = self.verify_config_origins();
        self.config.expected.clear();
        result
    }

    /// `verify_config_origins` :1908-1935。FD 4 の残りの行は `State::expected`(歩きも同じ列から読む)。
    fn verify_config_origins(&mut self) -> Flow<Origins> {
        if self.config.expected.pop_front().as_deref() != Some(b"config-origins-v3") {
            return Ok(Origins::Missing);
        }
        self.config.compare = true;
        self.set("ORIGIN_MODE", "compare");
        let mut admins = 0u32;
        let mut roots = 0u32;
        while let Some(line) = self.config.expected.pop_front() {
            let (tag, rest) = split_tab(&line);
            let tabs = line.iter().filter(|b| **b == b'\t').count();
            match tag {
                b"env" if tabs >= 3 => {
                    let name = fields(&line, 4).get(1).cloned().unwrap_or_default();
                    if self.env_row_text(&name)? != line {
                        self.set_origin_changed(b"environment".to_vec());
                        return Ok(Origins::Changed);
                    }
                }
                b"plan-admin" if tabs >= 1 => {
                    admins += 1;
                    if admins != 1 || !self.plan_admin(rest) {
                        return Ok(Origins::Changed);
                    }
                }
                b"plan-root" if tabs >= 1 => {
                    roots += 1;
                    if roots > 2000 || !self.plan_root(rest) {
                        return Ok(Origins::Changed);
                    }
                }
                b"candidate" if tabs >= 1 && !rest.is_empty() => {
                    let path = self.field_quiet(rest);
                    self.set_origin_changed(path.clone());
                    if !self.candidate_walk(&path)?.ok {
                        return Ok(Origins::Changed);
                    }
                }
                _ => return Ok(Origins::Changed),
            }
        }
        if admins == 1 && roots > 0 {
            Ok(Origins::Same)
        } else {
            Ok(Origins::Missing)
        }
    }

    /// `plan-admin` の行の 2 つの欄(どちらも絶対パス)。
    fn plan_admin(&mut self, rest: &[u8]) -> bool {
        let (gitdir, common) = split_tab(rest);
        let gitdir = self.field_quiet(gitdir);
        self.set("CONFIG_GITDIR", &gitdir);
        let common = self.field_quiet(common);
        self.set("CONFIG_COMMON", &common);
        self.config.gitdir = gitdir;
        self.config.common = common;
        self.config.gitdir.first() == Some(&b'/') && self.config.common.first() == Some(&b'/')
    }

    /// `plan-root` の行(絶対パス)。
    fn plan_root(&mut self, rest: &[u8]) -> bool {
        let root = self.field_quiet(rest);
        if root.first() != Some(&b'/') {
            return false;
        }
        self.config.roots.push(root);
        true
    }

    /// `load_config_plan_roots` :926-947。
    fn load_config_plan_roots(&mut self) -> bool {
        self.config.roots.clear();
        let lines = self
            .held_lines(sites::LOAD_PLAN_ROOTS, "config-origins.txt")
            .unwrap_or_default();
        let (mut admins, mut roots) = (0u32, 0u32);
        for line in lines {
            let (tag, rest) = split_tab(&line);
            if tag.len() == line.len() {
                continue;
            }
            match tag {
                b"plan-admin" => {
                    admins += 1;
                    if admins != 1 || !self.plan_admin(rest) {
                        return false;
                    }
                }
                b"plan-root" => {
                    roots += 1;
                    if roots > 2000 || !self.plan_root(rest) {
                        return false;
                    }
                }
                _ => {}
            }
        }
        admins == 1 && roots > 0
    }

    /// `rebuild_config_plan` :948-966。照合の済んだ root から、今の branch の計画を作り直す。
    fn rebuild_config_plan(&mut self) -> Flow<bool> {
        // local n=0 p kind / local -A CONFIG_SEEN=() CONFIG_ORIGIN_SEEN=() CONFIG_PARSED=()
        self.vars.enter();
        self.vars.local_set("n", "0");
        self.vars.local(&["p", "kind"]);
        self.vars
            .local_array(&["CONFIG_SEEN", "CONFIG_ORIGIN_SEEN", "CONFIG_PARSED"]);
        let result = self.rebuild_config_plan_body();
        self.vars.leave();
        result
    }

    fn rebuild_config_plan_body(&mut self) -> Flow<bool> {
        self.config.seen.clear();
        self.config.origin_seen.clear();
        self.config.parsed.clear();
        if !self.load_config_plan_roots() {
            return Ok(false);
        }
        self.config.init_graph();
        // `config-plan-record` は後で読まないので、メモリに持つ(前後の歩きの記録と同じ)。
        let work = self.shell.work.clone().unwrap_or_default();
        self.set(
            "CONFIG_RECORD",
            [work.as_slice(), b"/config-plan-record"].concat(),
        );
        self.config.memory = Some(Vec::new());
        self.config.compare = false;
        self.set("ORIGIN_MODE", "take");
        self.config.budget.parse_bytes = 0;
        self.config.values = 0;
        self.config.parse_seq = 0;
        self.set("CONFIG_PARSE_BYTES", "0");
        self.set("CONFIG_VALUES", "0");
        self.set("CONFIG_PARSE_SEQ", "0");
        if !self.init_config_parser()? {
            return Ok(false);
        }
        for path in self.config.ctx.root_paths.clone() {
            self.set("p", &path);
            if !self.config.enqueue_candidate(&path) {
                return Ok(false);
            }
        }
        let mut n = 0usize;
        while let Some((path, _)) = self.config.queue.get(n).cloned() {
            n += 1;
            self.set("p", &path);
            self.set_num("n", n as u64);
            self.config.cand.kind_file = false;
            self.set("CAND_KIND", b"");
            if !self.candidate_walk(&path)?.ok {
                return Ok(false);
            }
            if self.config.cand.kind_file {
                let logical = self.config.cand.logical.clone();
                let links = self.config.cand.had_link;
                if !self.parse_candidate_includes(&logical, links)? {
                    return Ok(false);
                }
            }
        }
        self.plan_config_git()
    }

    /// `context_load` :1303-1331(成否。旧版の 1 と 2 は、呼ぶ側が分けない)。
    fn context_load(&mut self) -> Flow<bool> {
        let file = self.held_file("config-contexts.txt");
        if !paths::is_file(&file) || paths::is_link(&file) {
            return Ok(false);
        }
        self.context_reset();
        let Some(lines) = self.held_lines(sites::CONTEXT_LOAD_FIRST, "config-contexts.txt") else {
            return Ok(false);
        };
        if lines.first().map(Vec::as_slice) != Some(b"context-plan-v1") {
            return Ok(false);
        }
        for line in &lines {
            let row = fields(line, 15);
            let get = |index: usize| row.get(index).map(Vec::as_slice).unwrap_or_default();
            let ok = match get(0) {
                b"context-plan-v1" => true,
                b"context" => self.load_context(&row)?,
                b"root" => {
                    let path = self.field_quiet(get(2));
                    self.load_root(get(1), path)
                }
                _ => false,
            };
            if !ok {
                return Ok(false);
            }
        }
        Ok(self
            .config
            .ctx
            .list
            .first()
            .is_some_and(|first| first.wt == self.g.top))
    }

    /// `context` の行 :1311-1323。
    fn load_context(&mut self, row: &[Vec<u8>]) -> Flow<bool> {
        let get = |index: usize| row.get(index).map(Vec::as_slice).unwrap_or_default();
        let count = self.config.ctx.list.len();
        let (id, parent, size) = (get(1), get(2), get(11));
        // case "$id:$depth:$active:$size" in *[!0-9:]*|*::*|:*|*:)
        let numbers = [id, get(3), get(4), size].join(&b':');
        if id != count.to_string().as_bytes()
            || !numbers.iter().all(|b| b.is_ascii_digit() || *b == b':')
            || numbers.windows(2).any(|w| w == b"::")
            || numbers.last() == Some(&b':')
        {
            return Ok(false);
        }
        if count >= 2000 {
            return Ok(false);
        }
        let mut numbers = [0i64; 3];
        for (slot, (value, limit)) in numbers.iter_mut().zip([
            (get(3), 40),
            (get(4), 1),
            (size, i64::try_from(CONFIG_FILE_LIMIT).unwrap_or(i64::MAX)),
        ]) {
            match self.test_number(sites::CONTEXT_LOAD_NUMBERS, value) {
                Some(number) if number <= limit => *slot = number,
                _ => return Ok(false),
            }
        }
        let [_, active, size_number] = numbers;
        if parent == b"-1" {
            if count != 0 {
                return Ok(false);
            }
        } else if !digits_only(parent)
            || !self
                .test_number(sites::CONTEXT_LOAD_PARENT, parent)
                .is_some_and(|number| usize::try_from(number).is_ok_and(|n| n < count))
        {
            return Ok(false);
        }
        let wt = self.field_quiet(get(5));
        let mut gd = self.field_quiet(get(6));
        let mut common = self.field_quiet(get(7));
        if wt.first() != Some(&b'/') {
            return Ok(false);
        }
        for value in [&mut gd, &mut common] {
            if value == b"-" {
                value.clear();
            }
        }
        let parent = if parent == b"-1" {
            -1
        } else {
            match arithmetic(parent) {
                Some(value) => value,
                None => {
                    return Err(self.arithmetic_error(sites::NEW_CONTEXT_DEPTH, parent, parent));
                }
            }
        };
        let Some(new) = self.context_new(&wt, &gd, &common, parent, active == 1) else {
            return Ok(false);
        };
        let (format, refs) = (get(8), get(9));
        if !matches!(format, b"sha1" | b"sha256") || !matches!(refs, b"files" | b"reftable") {
            return Ok(false);
        }
        // CTX_MSIZE は後で bash の算術で読む(先頭の 0 は 8 進)。0 は、その前の比較で 0 になる。
        let (msize, msize_bad) = match arithmetic(size) {
            Some(value) => (u64::try_from(value).unwrap_or(0), None),
            None if size_number == 0 => (0, None),
            None => (0, Some(size.to_vec())),
        };
        if let Some(ctx) = self.ctx_mut(new) {
            ctx.format = format.to_vec();
            ctx.refs = refs.to_vec();
            ctx.held_head = get(10).to_vec();
            ctx.msize = msize;
            ctx.msize_bad = msize_bad;
            ctx.msource = get(12).to_vec();
            ctx.moid = get(13).to_vec();
            ctx.mhash = get(14).to_vec();
        }
        Ok(true)
    }

    /// `root` の行 :1324-1328。
    fn load_root(&mut self, pair: &[u8], path: Vec<u8>) -> bool {
        let allowed = pair.iter().all(|b| b.is_ascii_digit() || *b == b':');
        if !allowed || pair.first() == Some(&b':') || pair.last() == Some(&b':') {
            return false;
        }
        if path.first() != Some(&b'/') {
            return false;
        }
        let ctx = &mut self.config.ctx;
        let index = ctx.root_paths.len();
        ctx.root_paths.push(path);
        let mut list = ctx.root_list.get(pair).cloned().unwrap_or_default();
        list.push(index);
        ctx.root_list.insert(pair, list);
        true
    }

    /// `check_context_plan` :1392-1404。通常の設定と hooks が同じと分かった後にだけ呼ぶ。
    pub fn check_context_plan(&mut self) -> Flow<bool> {
        // local id rc=0
        self.vars.enter();
        self.vars.local(&["id"]);
        self.vars.local_set("rc", "0");
        let result = self.check_context_plan_body();
        self.vars.leave();
        result
    }

    fn check_context_plan_body(&mut self) -> Flow<bool> {
        if !self.context_load()? {
            return Ok(false);
        }
        self.config.select_compare = true;
        self.set("SELECT_MODE", "compare");
        let work = self.shell.work.clone().unwrap_or_default();
        let parse_cwd = [work.as_slice(), b"/config-parse"].concat();
        self.set("CONFIG_PARSE_CWD", &parse_cwd);
        self.config.parse_cwd = parse_cwd;
        if !self.init_config_parser()? {
            return Ok(false);
        }
        self.config.budget.parse_bytes = 0;
        self.config.parse_seq = 0;
        self.set("CONFIG_PARSE_BYTES", "0");
        self.set("CONFIG_PARSE_SEQ", "0");
        for id in 0..self.config.ctx.list.len() {
            self.set_num("id", id as u64);
            if !self.context_select(id)? {
                return Ok(false);
            }
        }
        if !self.rebuild_config_plan()? {
            return Ok(false);
        }
        self.context_plan_costs()
    }
}
