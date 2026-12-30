//! S3I-B: 設定の出典の収集(`collect_config_origins` :1877 から下。Task 2.4a・2.4b・2.4c)。
//!
//! 旧版は設定の本文を解釈しない。読むのは sha256 のためだけで、鍵・値・形式・include の深さ・onbranch の
//! 判定・実効の出典は、すべて git の出力。Rust も同じ git を同じ引数・環境・入出力の向きで起動する。
//! どれも旧版の `if !` の中なので、明示の `|| return 1` が無い失敗は黙って続く(Rust で新しく失敗にしない)。
//!
//! 予算・歩き・隔離 parser・文脈の読み書きは、take の状態に依らない部品(`State` とその関数)にする。
//! S3I-C(`config-check`・`compare`)の照合は `verify`(記録の行は `State::expected` に持つ)。
//!
//! # 旧版の関数との対応
//!
//! | 旧版(行) | Rust |
//! |---|---|
//! | `stat_identity` :696-702 | `Take::stat_identity` |
//! | `config_target_size`・`reserve_config_read`・`sat_config_*`・`reserve_config_bytes`・`generated_config_cost`・`reserve_generated_config` :708-759 | `budget` |
//! | `write_generated_config` :760-764 | `parser::write_generated_config` |
//! | `init_config_graph`・`init_config_parser` :771-780 | `State::init_graph`・`parser::init_config_parser` |
//! | `isolated_config_git` :781-789 | `parser::isolated_form` |
//! | `probe_config_depth` :790-818 | `parser::probe_config_depth` |
//! | `held_config_branch` :820-852 | `parser::held_config_branch` |
//! | `config_edge_active` :853-874 | `parser::config_edge_active` |
//! | `plan_config_git` :875-920・`reserve_config_git` :921-925 | `parser::plan_config_git`・`budget::Budget::reserve_git` |
//! | `context_reset`・`selector_charge_*`・`selector_copy_*`・`selector_git_raw`・`selector_git`・`selector_prepare` :969-1062 | `selector` |
//! | `context_config_value`・`context_root`・`context_env_root`・`context_roots`・`drain_context_candidates`・`context_format`・`context_admin_read`・`context_resolve_child`・`context_modules`・`context_new`・`context_select`・`context_save`・`context_plan_costs`・`context_reserve_command`・`context_validate_formats`・`collect_context_plan`・`context_real_git`・`collect_context_snapshots` :1021-1433 | `context` |
//! | `config_env_row` :1494-1498 | `roots::config_env_row` |
//! | `missing_leaf_still_missing`・`candidate_row`・`candidate_walk`・`candidate_probe` :1499-1613 | `walk` |
//! | `enqueue_candidate`・`enqueue_admin_candidate`・`enqueue_admin_entry`・`enqueue_config_path` :1614-1648 | `State::enqueue*`・`Take::enqueue_config_path` |
//! | `bounded_config_parse`・`bounded_effective_origins`・`bounded_config_stdout` :1649-1717 | `bounded` |
//! | `parse_candidate_includes` :1718-1773 | `parser::parse_candidate_includes` |
//! | `add_config_roots` :1774-1841 | `roots::add_config_roots` |
//! | `verify_effective_origins` :1842-1876 | `effective::verify_effective_origins` |
//! | `load_config_plan_roots`・`rebuild_config_plan` :926-966・`context_load` :1303-1331・`check_context_plan` :1392-1404・`verify_config_origins`・`check_config_origins` :1908-1942 | `verify` |
//! | `collect_config_origins` :1877-1907 | `Take::collect_config_origins` |
//!
//! `origin_walk`・`origin_row`(:1435-1493)は、どこからも呼ばれていないので移さない。
pub mod assoc;
pub mod bounded;
pub mod budget;
pub mod context;
pub mod effective;
pub mod parser;
pub mod roots;
pub mod selector;
pub mod verify;
pub mod walk;

use super::shell::{Flow, Part};
use super::sites::{self, Site};
use super::take::Take;
use super::text::path_field;
use assoc::Assoc;
use budget::Budget;
use std::collections::{HashMap, HashSet, VecDeque};

/// 候補の種類(`CONFIG_QUEUE_KIND`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Config,
    Admin,
}

/// `candidate_walk` が残す値(`CAND_*`)。
#[derive(Clone, Debug, Default)]
pub struct Cand {
    pub target: Vec<u8>,
    pub kind_file: bool,
    pub logical: Vec<u8>,
    pub real: Vec<u8>,
    pub parse_file: bool,
    pub had_link: u64,
    pub missing_accepted: bool,
    pub missing_pending: bool,
    pub missing_first: Vec<u8>,
    /// `CAND_CURRENT_MISSING`(compare だけが使う)。
    pub current_missing: Vec<u8>,
}

/// 1 つの文脈(`CTX_*` の 1 つの id)。
#[derive(Clone, Debug, Default)]
pub struct Ctx {
    pub wt: Vec<u8>,
    pub gd: Vec<u8>,
    pub common: Vec<u8>,
    pub parent: i64,
    pub depth: u64,
    pub active: bool,
    pub format: Vec<u8>,
    pub refs: Vec<u8>,
    pub held_head: Vec<u8>,
    pub head: Vec<u8>,
    pub msize: u64,
    /// 記録の大きさの字面を bash の算術で読めないとき、その字面(`08` など。S3I-C)。
    pub msize_bad: Option<Vec<u8>>,
    pub msource: Vec<u8>,
    pub moid: Vec<u8>,
    pub mhash: Vec<u8>,
    pub main_cost: u64,
    pub children: Vec<usize>,
    pub children_set: bool,
}

/// 文脈の全体。
#[derive(Default)]
pub struct Contexts {
    pub list: Vec<Ctx>,
    pub by_wt: HashMap<Vec<u8>, usize>,
    /// `CTX_ROOT_LIST`(鍵 `<id>:<owner>` の並びは bash の連想配列の並び)。
    pub root_list: Assoc<Vec<usize>>,
    pub root_seen: HashSet<Vec<u8>>,
    pub root_paths: Vec<Vec<u8>>,
    /// `CTX_PAIR_COST`。
    pub pair_cost: HashMap<Vec<u8>, u64>,
}

/// selector の状態(`SELECT_*`)。
#[derive(Clone, Debug, Default)]
pub struct Select {
    pub seq: u64,
    pub private: Vec<u8>,
    pub current: usize,
    pub objects: Vec<u8>,
    pub alternates: Vec<u8>,
    pub generated: u64,
}

/// 設定の出典の収集の状態。
#[derive(Default)]
pub struct State {
    pub budget: Budget,
    /// `CONFIG_RECORD`(歩きの記録をメモリに持つときは `memory`)。
    pub record: Vec<u8>,
    pub memory: Option<Vec<u8>>,
    /// `ORIGIN_MODE=compare` か。歩きは記録へ書かず、`expected`(FD 4 の残りの行)と比べる。
    pub compare: bool,
    pub expected: VecDeque<Vec<u8>>,
    /// `SELECT_MODE=compare` か。
    pub select_compare: bool,
    pub parse_cwd: Vec<u8>,
    pub parse_seq: u64,
    pub values: u64,
    pub queue: Vec<(Vec<u8>, Kind)>,
    pub seen: HashSet<Vec<u8>>,
    pub origin_seen: HashSet<Vec<u8>>,
    pub parsed: HashSet<Vec<u8>>,
    pub node: HashMap<Vec<u8>, Vec<u8>>,
    pub size: HashMap<Vec<u8>, u64>,
    pub roots: Vec<Vec<u8>>,
    pub edge_from: Vec<Vec<u8>>,
    pub edge_to: Vec<Vec<u8>>,
    pub edge_key: Vec<Vec<u8>>,
    pub depth_probed: bool,
    pub branch_known: bool,
    pub branch: Vec<u8>,
    pub active: bool,
    pub gitdir: Vec<u8>,
    pub common: Vec<u8>,
    pub system_enabled: bool,
    pub system_selected: Vec<u8>,
    pub drained: usize,
    pub cand: Cand,
    pub ctx: Contexts,
    pub select: Select,
    pub module_name: HashMap<Vec<u8>, Vec<u8>>,
    /// `ADMIN_TEXT`・`CHILD_GD`・`CHILD_COMMON`・`CHILD_ACTIVE`・`CONFIG_VALUE`。
    pub admin_text: Vec<u8>,
    pub child_gd: Vec<u8>,
    pub child_common: Vec<u8>,
    pub child_active: bool,
    pub value: Vec<u8>,
}

impl State {
    /// `init_config_graph`。
    pub fn init_graph(&mut self) {
        self.queue.clear();
        self.node.clear();
        self.size.clear();
        self.edge_from.clear();
        self.edge_to.clear();
        self.edge_key.clear();
    }

    fn push_queue(&mut self, path: &[u8], kind: Kind) -> bool {
        if path.first() != Some(&b'/') {
            return false;
        }
        if self.seen.contains(path) {
            return true;
        }
        if self.queue.len() >= 2000 {
            return false;
        }
        self.seen.insert(path.to_vec());
        self.queue.push((path.to_vec(), kind));
        true
    }

    /// `enqueue_candidate`。
    pub fn enqueue_candidate(&mut self, path: &[u8]) -> bool {
        self.push_queue(path, Kind::Config)
    }

    /// `enqueue_admin_candidate`。
    pub fn enqueue_admin_candidate(&mut self, path: &[u8]) -> bool {
        self.push_queue(path, Kind::Admin)
    }

    /// `enqueue_admin_entry`(フォルダなら、無い番兵を末尾にする)。
    pub fn enqueue_admin_entry(&mut self, path: &[u8]) -> bool {
        if super::paths::is_dir(path) {
            let mut sentinel = path.to_vec();
            sentinel.extend_from_slice(b"/.implement-guard-admin-entry");
            self.enqueue_admin_candidate(&sentinel)
        } else {
            self.enqueue_admin_candidate(path)
        }
    }
}

impl Take<'_> {
    /// `printf <書式> … >><CONFIG_RECORD>`(take の記録への 1 行)。歩きの記録をメモリに持つ間は、そこへ
    /// 足す。書けなければ偽。
    pub fn record_row(&mut self, site: Site, parts: &[Part<'_>]) -> Flow<bool> {
        if let Some(memory) = self.config.memory.as_mut() {
            for part in parts {
                match part {
                    Part::Text(t) | Part::Arg(t) => memory.extend_from_slice(t),
                }
            }
            return Ok(true);
        }
        let record = self.config.record.clone();
        let written = self.with_stdout(site.line, &record, true, "config-record", &mut |take| {
            take.printf(site, parts)
        })?;
        Ok(written == Some(true))
    }

    /// 旧版の関数の `local p` も写す。
    pub fn enqueue_candidate(&mut self, path: &[u8]) -> bool {
        self.vars.touch(&["p"]);
        self.config.enqueue_candidate(path)
    }

    /// 旧版の関数の `local p` も写す。
    pub fn enqueue_admin_candidate(&mut self, path: &[u8]) -> bool {
        self.vars.touch(&["p"]);
        self.config.enqueue_admin_candidate(path)
    }

    /// 旧版の関数の `local p` も写す。
    pub fn enqueue_admin_entry(&mut self, path: &[u8]) -> bool {
        self.vars.touch(&["p"]);
        self.config.enqueue_admin_entry(path)
    }

    /// `enqueue_config_path` :1642-1648。
    pub fn enqueue_config_path(&mut self, value: &[u8]) -> bool {
        if value.first() == Some(&b'/') {
            return self.enqueue_candidate(value);
        }
        let first = [self.g.cwd_phys.as_slice(), b"/", value].concat();
        if !self.enqueue_candidate(&first) {
            return false;
        }
        if self.g.cwd_phys != self.g.top {
            let second = [self.g.top.as_slice(), b"/", value].concat();
            return self.enqueue_candidate(&second);
        }
        true
    }

    /// `collect_config_origins` :1877-1907(成否)。
    pub fn collect_config_origins(&mut self, record: &[u8]) -> Flow<bool> {
        // local n=0 p kind
        self.vars.enter();
        self.vars.local_set("n", "0");
        self.vars.local(&["p", "kind"]);
        let result = self.collect_config_origins_body(record);
        self.vars.leave();
        result
    }

    fn collect_config_origins_body(&mut self, record: &[u8]) -> Flow<bool> {
        self.g.config_origin_err.clear();
        self.g.config_unknown_origin.clear();
        self.set("CONFIG_ORIGIN_ERR", b"");
        self.set("CONFIG_UNKNOWN_ORIGIN", b"");
        self.config.record = record.to_vec();
        self.set("CONFIG_RECORD", record);
        self.config.init_graph();
        // declare -A CONFIG_SEEN=() CONFIG_ORIGIN_SEEN=() CONFIG_PARSED=()(関数の中なので local)
        self.vars
            .local_array(&["CONFIG_SEEN", "CONFIG_ORIGIN_SEEN", "CONFIG_PARSED"]);
        self.config.seen.clear();
        self.config.origin_seen.clear();
        self.config.parsed.clear();
        self.set("ORIGIN_MODE", "take");
        let written = self.with_stdout(
            sites::CONFIG_RECORD_HEADER.line,
            record,
            false,
            "config-record",
            &mut |take| {
                take.printf(
                    sites::CONFIG_RECORD_HEADER,
                    &[Part::Text(b"config-origins-v3\n")],
                )
            },
        )?;
        if written != Some(true) {
            return Ok(false);
        }
        let work = self.shell.work.clone().unwrap_or_default();
        self.config.parse_cwd = [work.as_slice(), b"/config-parse"].concat();
        let parse_cwd = self.config.parse_cwd.clone();
        self.set("CONFIG_PARSE_CWD", &parse_cwd);
        if !self.init_config_parser()? {
            return Ok(false);
        }
        self.config.budget.read_bytes = 0;
        self.config.budget.parse_bytes = 0;
        self.config.values = 0;
        self.config.parse_seq = 0;
        self.set("CONFIG_READ_BYTES", "0");
        self.set("CONFIG_PARSE_BYTES", "0");
        self.set("CONFIG_VALUES", "0");
        self.set("CONFIG_PARSE_SEQ", "0");
        // add_config_roots >>"$CONFIG_RECORD" || return 1
        let mut roots_ok = false;
        let opened = self.with_stdout(
            sites::CONFIG_ADD_ROOTS.line,
            record,
            true,
            "config-record",
            &mut |take| {
                roots_ok = take.add_config_roots()?;
                Ok(roots_ok)
            },
        )?;
        if opened.is_none() || !roots_ok {
            return Ok(false);
        }
        for index in 0..self.config.queue.len() {
            self.set_num("n", index as u64);
            let Some((path, kind)) = self.config.queue.get(index).cloned() else {
                break;
            };
            if kind != Kind::Config {
                continue;
            }
            self.config.roots.push(path.clone());
            let field = path_field(&path);
            if !self.record_row(
                sites::CONFIG_PLAN_ROOT,
                &[
                    Part::Text(b"plan-root\t"),
                    Part::Arg(&field),
                    Part::Text(b"\n"),
                ],
            )? {
                return Ok(false);
            }
        }
        let mut n = 0usize;
        self.set("n", "0");
        while n < self.config.queue.len() {
            let Some((path, kind)) = self.config.queue.get(n).cloned() else {
                break;
            };
            self.set("p", &path);
            self.set(
                "kind",
                if kind == Kind::Admin {
                    "admin"
                } else {
                    "config"
                },
            );
            n += 1;
            self.set_num("n", n as u64);
            if n > 2000 {
                return Ok(false);
            }
            let field = path_field(&path);
            if !self.record_row(
                sites::CONFIG_CANDIDATE,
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
            let walk = self.candidate_walk(&path)?;
            if !walk.ok {
                return Ok(false);
            }
            if kind != Kind::Admin {
                // [ "$CAND_KIND" = file ] && parse_candidate_includes … || [ -z "$CAND_KIND" ] || return 1
                let parsed = if self.config.cand.kind_file {
                    let logical = self.config.cand.logical.clone();
                    let links = self.config.cand.had_link;
                    self.parse_candidate_includes(&logical, links)?
                } else {
                    false
                };
                if !parsed && self.config.cand.kind_file {
                    return Ok(false);
                }
            }
        }
        self.config.drained = self.config.queue.len();
        self.set_num("CONFIG_DRAINED", self.config.drained as u64);
        if !self.collect_context_plan()? {
            return Ok(false);
        }
        self.verify_effective_origins()
    }
}
