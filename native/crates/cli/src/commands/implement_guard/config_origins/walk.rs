//! 候補の経路の歩き(`candidate_row` :1513-1543・`candidate_walk` :1544-1605・`candidate_probe`
//! :1606-1613)。綴りは正規化しない(`.git/..` も `node` の行になる。相対のリンクは、リンクの親から
//! 歩き直す)。重複した `/` は、同じ所の `node` の行をもう一度書く(旧版の `continue`)。
//! 前後の歩きの記録(`config-before-<n>`・`config-after-<n>`)はメモリに持つ(決定の表)。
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

impl Take<'_> {
    /// `candidate_row`(take。記録へ 1 行足す)。旧版 :1515 は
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
        let _ = self.record_row(
            sites::CANDIDATE_ROW,
            &[Part::Arg(&actual), Part::Text(b"\n")],
        )?;
        Ok(true)
    }

    /// `candidate_walk`(take)。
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
                let field = path_field(&p);
                if !self.candidate_row(&[Part::Text(b"missing\t"), Part::Arg(&field)])? {
                    return fail;
                }
                return Ok(Walk { ok: true });
            }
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
                self.config.origin_seen.insert(p.clone());
                self.config.origin_seen.insert(real);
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
        self.config.memory = Some(Vec::new());
        self.config.cand.parse_file = true;
        let result = self.candidate_walk(target);
        let recorded = self.config.memory.take().unwrap_or_default();
        self.config.memory = keep_memory;
        self.config.cand.parse_file = keep_parse;
        let walk = result?;
        Ok((walk.ok, recorded))
    }
}
