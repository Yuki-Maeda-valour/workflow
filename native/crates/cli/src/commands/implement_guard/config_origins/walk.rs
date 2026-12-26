//! 候補の経路の歩き(`candidate_row` :1513-1543・`candidate_walk` :1544-1605・`candidate_probe`
//! :1606-1613)。綴りは正規化しない(`.git/..` も `node` の行になる。相対のリンクは、リンクの親から
//! 歩き直す)。重複した `/` は、同じ所の `node` の行をもう一度書く(旧版の `continue`)。
//! `ORIGIN_MODE=compare`(S3I-C)では、記録へ書く代わりに、記録の次の行(`State::expected`)と比べる。
//! 前後の歩きの記録(`config-before-<n>`・`config-after-<n>`)はメモリに持つ(決定の表)。
use super::super::meta::field_value_quiet;
use super::super::paths;
use super::super::shell::{Flow, Part};
use super::super::sites;
use super::super::take::Take;
use super::super::text::path_field;

/// 歩きの結果(`return 0` か `return 1`)。
#[derive(Clone, Copy, Debug)]
pub struct Walk {
    pub ok: bool,
}

/// 先頭から `count` 個のタブの後(`${x#*<タブ>}` を `count` 回。タブが足りなければ残りのまま)。
fn after_tabs(line: &[u8], count: usize) -> &[u8] {
    let mut rest = line;
    for _ in 0..count {
        match rest.iter().position(|b| *b == b'\t') {
            Some(tab) => rest = rest.get(tab + 1..).unwrap_or_default(),
            None => break,
        }
    }
    rest
}

/// `case "$path" in "$top"|"$top"/*)`。
fn at_or_below(path: &[u8], top: &[u8]) -> bool {
    path.strip_prefix(top)
        .is_some_and(|rest| rest.is_empty() || rest.first() == Some(&b'/'))
}

/// `[ -d "$p" ] && [ ! -L "$p" ]`。
fn real_directory(path: &[u8]) -> bool {
    paths::is_dir(path) && !paths::is_link(path)
}

/// `missing_leaf_still_missing` :1499-1512。`first` は開始時に無かった最初のパス、`current` は今の無い所。
/// 間にあってよいのは通常のフォルダだけ。
fn missing_leaf_still_missing(current: &[u8], first: &[u8]) -> bool {
    if !at_or_below(current, first) || paths::exists(current) || paths::is_link(current) {
        return false;
    }
    let allowed = |p: &[u8]| {
        if paths::exists(p) || paths::is_link(p) {
            real_directory(p)
        } else {
            true
        }
    };
    if !allowed(first) {
        return false;
    }
    let mut p = first.to_vec();
    let rest = current.get(first.len()..).unwrap_or_default();
    // 旧版は先頭の `/` を 1 つだけ外すので、空の要素も 1 回ずつ確かめる(綴りは変わっても同じ所)。
    for part in rest.split(|b| *b == b'/').filter(|part| !part.is_empty()) {
        p.push(b'/');
        p.extend_from_slice(part);
        if !allowed(&p) {
            return false;
        }
    }
    true
}

impl Take<'_> {
    /// `candidate_row`。compare なら記録の行と比べる。take なら記録へ 1 行足す。旧版 :1515 は
    /// `printf '%s\n' "$actual" >>"$CONFIG_RECORD"; return 0` なので、追記の失敗(bash の文は出る)を歩きの
    /// 成否に使わず、真で続ける。
    fn candidate_row(&mut self, parts: &[Part<'_>]) -> Flow<bool> {
        // `printf '%s\n' "$actual"`: 値は 1 つの引数。
        let mut actual = Vec::new();
        for part in parts {
            match part {
                Part::Text(t) | Part::Arg(t) => actual.extend_from_slice(t),
            }
        }
        if self.config.compare {
            return Ok(self.compare_row(&actual));
        }
        let _ = self.record_row(
            sites::CANDIDATE_ROW,
            &[Part::Arg(&actual), Part::Text(b"\n")],
        )?;
        Ok(true)
    }

    /// `candidate_row` の compare の枝 :1516-1542。
    fn compare_row(&mut self, actual: &[u8]) -> bool {
        let Some(expected) = self.config.expected.pop_front() else {
            return false;
        };
        if expected == actual {
            return true;
        }
        // 末端の通常ファイルは、番号の欄だけが違ってもよい(同じ中身での置き換え)。
        if expected.starts_with(b"node\tf\t") && actual.starts_with(b"node\tf\t") {
            return after_tabs(&expected, 3) == after_tabs(actual, 3);
        }
        // 開始時に無かった親の下に、通常のフォルダだけを作り、末端がまだ無いことは許す。
        if !expected.starts_with(b"missing\t") {
            return false;
        }
        let first = field_value_quiet(self.shell, after_tabs(&expected, 1));
        self.set("UNQ", &first);
        self.set("CAND_MISSING_FIRST", &first);
        self.config.cand.missing_first.clone_from(&first);
        if actual.starts_with(b"node\td\t") {
            let last = actual
                .iter()
                .rposition(|b| *b == b'\t')
                .map_or(0, |tab| tab + 1);
            let current = field_value_quiet(self.shell, actual.get(last..).unwrap_or_default());
            self.set("UNQ", &current);
            self.set("CAND_CURRENT_MISSING", &current);
            self.config.cand.current_missing.clone_from(&current);
            if !at_or_below(&current, &first) || !real_directory(&current) {
                return false;
            }
            self.config.cand.missing_pending = true;
            self.set("CAND_MISSING_PENDING", "1");
            return true;
        }
        if actual.starts_with(b"missing\t") {
            let current = field_value_quiet(self.shell, after_tabs(actual, 1));
            self.set("UNQ", &current);
            self.set("CAND_CURRENT_MISSING", &current);
            self.config.cand.current_missing.clone_from(&current);
            if missing_leaf_still_missing(&current, &first) {
                self.config.cand.missing_accepted = true;
                self.set("CAND_MISSING_ACCEPTED", "1");
                return true;
            }
        }
        false
    }

    /// `candidate_walk`。
    pub fn candidate_walk(&mut self, target: &[u8]) -> Flow<Walk> {
        // local rest="${1#/}" p=/ part kind ident link links=0 h
        self.vars.enter();
        let rest = target.strip_prefix(b"/").unwrap_or(target).to_vec();
        self.vars.local_set("rest", &rest);
        self.vars.local_set("p", "/");
        self.vars.local(&["part", "kind", "ident", "link"]);
        self.vars.local_set("links", "0");
        self.vars.local(&["h"]);
        let result = self.candidate_walk_body(target, rest);
        self.vars.leave();
        result
    }

    fn candidate_walk_body(&mut self, target: &[u8], mut rest: Vec<u8>) -> Flow<Walk> {
        let fail = Ok(Walk { ok: false });
        let cand = &mut self.config.cand;
        cand.target = target.to_vec();
        cand.logical = target.to_vec();
        cand.missing_accepted = false;
        cand.missing_pending = false;
        cand.missing_first.clear();
        cand.had_link = 0;
        self.set("CAND_TARGET", target);
        self.set("CAND_LOGICAL", target);
        self.set("CAND_MISSING_ACCEPTED", "0");
        self.set("CAND_MISSING_PENDING", "0");
        self.set("CAND_MISSING_FIRST", b"");
        self.set("CAND_HAD_LINK", "0");
        if target.first() != Some(&b'/') {
            return fail;
        }
        let mut p: Vec<u8> = b"/".to_vec();
        let mut links: u64 = 0;
        loop {
            let mut link: Vec<u8> = b"-".to_vec();
            self.set("link", "-");
            let kind: u8;
            if paths::is_link(&p) {
                kind = b'l';
                self.set("kind", "l");
                let Some(target) = self.read_link(&p)? else {
                    return fail;
                };
                link = target;
                self.set("link", &link);
            } else if paths::is_dir(&p) {
                kind = b'd';
                self.set("kind", "d");
            } else if paths::is_file(&p) {
                kind = b'f';
                self.set("kind", "f");
            } else if paths::exists(&p) {
                return fail;
            } else {
                if self.config.cand.missing_pending {
                    self.config.cand.current_missing.clone_from(&p);
                    self.set("CAND_CURRENT_MISSING", &p);
                    if !missing_leaf_still_missing(&p, &self.config.cand.missing_first) {
                        return fail;
                    }
                    self.config.cand.missing_accepted = true;
                    self.set("CAND_MISSING_ACCEPTED", "1");
                    return Ok(Walk { ok: true });
                }
                let field = path_field(&p);
                if !self.candidate_row(&[Part::Text(b"missing\t"), Part::Arg(&field)])? {
                    return fail;
                }
                return Ok(Walk { ok: true });
            }
            if self.config.cand.missing_pending {
                // 開始時に無かった所の下: 記録に行は無い。通常のフォルダだけを許す。
                if !at_or_below(&p, &self.config.cand.missing_first)
                    || kind != b'd'
                    || paths::is_link(&p)
                {
                    return fail;
                }
            } else {
                let Some(ident) = self.stat_identity(&p, "candidate")? else {
                    return fail;
                };
                self.set("ident", &ident);
                let link_field = path_field(&link);
                let p_field = path_field(&p);
                if !self.candidate_row(&[
                    Part::Text(b"node\t"),
                    Part::Text(&[kind]),
                    Part::Text(b"\t"),
                    Part::Arg(&ident),
                    Part::Text(b"\t"),
                    Part::Arg(&link_field),
                    Part::Text(b"\t"),
                    Part::Arg(&p_field),
                ])? {
                    return fail;
                }
            }
            if self.config.cand.missing_accepted {
                return Ok(Walk { ok: true });
            }
            if kind == b'l' {
                links += 1;
                self.set_num("links", links);
                if links > 40 || link.is_empty() {
                    return fail;
                }
                if !rest.is_empty() {
                    link.push(b'/');
                    link.extend_from_slice(&rest);
                    self.set("link", &link);
                }
                if link.first() == Some(&b'/') {
                    p = b"/".to_vec();
                    rest = link.get(1..).unwrap_or_default().to_vec();
                } else {
                    let (dir, _) = self.split_path(&p);
                    p = dir;
                    rest = link;
                }
                self.set("p", &p);
                self.set("rest", &rest);
                continue;
            }
            if rest.is_empty() {
                if kind != b'f' || !paths::readable(&p) {
                    return fail;
                }
                if !self.config.budget.reserve_read(&p) {
                    self.shell.tool_point("stat-target-size")?;
                    return fail;
                }
                self.shell.tool_point("stat-target-size")?;
                let digest = self.sha256_file(&p, "candidate")?;
                let Some(digest) = digest.filter(|d| !d.is_empty()) else {
                    return fail;
                };
                self.set("h", &digest);
                if !self.candidate_row(&[Part::Text(b"data\t"), Part::Arg(&digest)])? {
                    return fail;
                }
                if !self.real_path(&p)? {
                    return fail;
                }
                let real = self.g.rp.clone();
                self.config.cand.kind_file = true;
                self.config.cand.real.clone_from(&real);
                self.config.cand.had_link = links;
                self.set("CAND_KIND", "file");
                self.set("CAND_REAL", &real);
                self.set_num("CAND_HAD_LINK", links);
                if !self.config.compare {
                    self.config.origin_seen.insert(p.clone());
                    self.config.origin_seen.insert(real);
                }
                return Ok(Walk { ok: true });
            }
            if kind != b'd' {
                return fail;
            }
            let (part, tail) = match rest.iter().position(|b| *b == b'/') {
                Some(slash) => (
                    rest.get(..slash).unwrap_or_default().to_vec(),
                    rest.get(slash + 1..).unwrap_or_default().to_vec(),
                ),
                None => (rest.clone(), Vec::new()),
            };
            rest = tail;
            self.set("part", &part);
            self.set("rest", &rest);
            if part.is_empty() {
                continue;
            }
            if p.last() == Some(&b'/') {
                p.pop();
            }
            p.push(b'/');
            p.extend_from_slice(&part);
            self.set("p", &p);
        }
    }

    /// `candidate_probe`(歩きの記録をメモリに取る)。成否と記録。
    pub fn candidate_probe(&mut self, target: &[u8]) -> Flow<(bool, Vec<u8>)> {
        let keep_memory = self.config.memory.take();
        let keep_parse = self.config.cand.parse_file;
        let keep_mode = std::mem::replace(&mut self.config.compare, false);
        self.config.memory = Some(Vec::new());
        self.config.cand.parse_file = true;
        let result = self.candidate_walk(target);
        let recorded = self.config.memory.take().unwrap_or_default();
        self.config.memory = keep_memory;
        self.config.cand.parse_file = keep_parse;
        self.config.compare = keep_mode;
        let walk = result?;
        Ok((walk.ok, recorded))
    }
}
