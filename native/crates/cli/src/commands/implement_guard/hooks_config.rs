//! S3I-C: hooks と設定の照合(`check_hooks_config` :2753-2779・`fs_meta_filter`・`add_change`・
//! `diff_fs_meta` :2055-2102)。
//!
//! 通常の設定か hooks が記録と違えば、Git を 1 回も起動せずに終わる(`GIT_SKIPPED=yes`)。同じだったときだけ、
//! 隔離した Git で使用先を確かめる(`check_context_plan`)。
//! `fsmeta.old`・`fsmeta.raw`・`fsmeta.new` はメモリに持つ。
use super::config_origins::verify::Origins;
use super::meta::{Meta, field_value_errexit, fields};
use super::shell::{Exit, Flow};
use super::sites;
use super::snapshot::{filter_rows, read_lines};
use super::state::emit_incomparable;
use super::take::Take;
use super::text::path_field;
use std::collections::HashMap;

/// `fs_meta_filter` が残す鍵。
pub const META_KEYS: &[&[u8]] = &[
    b"hooks-path",
    b"hooks-real",
    b"hooks-digest",
    b"hook",
    b"config-path",
    b"config-digest",
    b"config-worktree-path",
    b"config-worktree-digest",
];

/// `diff_fs_meta` が読む片側。
#[derive(Default)]
struct Side {
    /// `so`・`sn`(鍵 → 値)。
    scalars: HashMap<Vec<u8>, Vec<u8>>,
    /// `ho`・`hn`(名前の欄 → `<種別> <モード> <値>`)。
    hooks: HashMap<Vec<u8>, Vec<u8>>,
    /// `horder`・`norder`。
    order: Vec<Vec<u8>>,
}

impl Side {
    fn read(rows: &[u8]) -> Self {
        let mut side = Self::default();
        for line in read_lines(rows) {
            let mut row = fields(&line, 5).into_iter();
            let mut next = || row.next().unwrap_or_default();
            let (key, a, b, c, name) = (next(), next(), next(), next(), next());
            if key == b"hook" {
                side.hooks
                    .insert(name.clone(), [a, b, c].join(b" ".as_slice()));
                side.order.push(name);
            } else {
                side.scalars.insert(key, a);
            }
        }
        side
    }

    /// `${x[key]:-}`。
    fn get(&self, key: &str) -> &[u8] {
        self.scalars
            .get(key.as_bytes())
            .map(Vec::as_slice)
            .unwrap_or_default()
    }
}

impl Take<'_> {
    /// `add_change "$1" "$2"`。
    pub fn add_change(&mut self, kind: &str, value: &[u8]) {
        self.g
            .changes
            .push([b"CHANGE=", kind.as_bytes(), b"\t", value].concat());
    }

    /// `$(path_field "${ORIGIN_CHANGED:-unknown}")`。
    pub fn origin_changed_field(&self) -> Vec<u8> {
        if self.g.origin_changed.is_empty() {
            b"unknown".to_vec()
        } else {
            path_field(&self.g.origin_changed)
        }
    }

    /// `field_value`(errexit の働く所。`UNQ` にも入れる)。
    fn field_value(&mut self, value: &[u8]) -> Flow<Vec<u8>> {
        let value = field_value_errexit(self.shell, value)?;
        self.set("UNQ", &value);
        Ok(value)
    }

    /// `emit_incomparable <理由>`(終了値 33)。
    pub fn incomparable(&mut self, reason: &str) -> Exit {
        match emit_incomparable(self.shell, reason, self.g.git_used, &self.g.changes) {
            Ok(()) => self.shell.finish(33),
            Err(exit) => exit,
        }
    }

    /// `echo <文> >&2; emit_incomparable <理由>`。
    pub fn incomparable_with(&mut self, site: sites::Site, text: &[u8], reason: &str) -> Exit {
        match self.shell.echo_err(site, text) {
            Ok(_) => self.incomparable(reason),
            Err(exit) => exit,
        }
    }

    /// `check_hooks_config`。戻れば、設定も hooks も使用先も記録と同じ。
    pub fn check_hooks_config(&mut self, meta: &Meta) -> Flow<()> {
        // local config_rc=0 / local held=""
        self.vars.enter();
        self.vars.local_set("config_rc", "0");
        match self.check_config_origins()? {
            Origins::Same => {}
            Origins::Missing => {
                return Err(self.incomparable_with(
                    sites::HOOKS_CONFIG_MISSING,
                    "ERROR [config-origin-missing] 開始時の設定候補記録が無い。旧 state は比較できない".as_bytes(),
                    "config-origin-missing",
                ));
            }
            Origins::Changed => {
                self.g.fs_config_changed = true;
                let changed = self.origin_changed_field();
                self.add_change("config", &changed);
            }
        }
        self.vars.local_set("held", b"");
        let held = self
            .held_lines(sites::HOOKS_CONFIG_OLD, "4-meta.txt")
            .unwrap_or_default();
        let old = filter_rows(&held, META_KEYS);
        // 設定の出典が変わっていれば、設定のファイルは読み直さない(hooks だけを別に照らす)。
        let raw = self.fs_meta_memory(
            [
                &meta.hooks_path,
                &meta.config_path,
                &meta.config_worktree_path,
            ],
            self.g.fs_config_changed.then_some(held.as_slice()),
        )?;
        let new = filter_rows(&read_lines(&raw), META_KEYS);
        if !self.g.fs_config_changed {
            self.shell.tool_point("cmp-fsmeta")?;
            if old == new {
                if !self.check_context_plan()? {
                    let changed = self.origin_changed_field();
                    self.add_change("config", &changed);
                    return Err(self.incomparable("config-changed"));
                }
                self.vars.leave();
                return Ok(());
            }
        }
        self.diff_fs_meta(&old, &new)?;
        if self.g.fs_hooks_changed {
            return Err(self.incomparable_with(
                sites::HOOKS_CONFIG_HOOKS,
                "ERROR [hooks-changed] hooks が起動前から変わっている(以後の git を実行しない)"
                    .as_bytes(),
                "hooks-changed",
            ));
        }
        Err(self.incomparable_with(
            sites::HOOKS_CONFIG_CONFIG,
            "ERROR [config-changed] リポジトリの config が起動前から変わっている(以後の git を実行しない)".as_bytes(),
            "config-changed",
        ))
    }

    /// `diff_fs_meta`。変わった行を `CHANGES` に足す(記録の順 → 新しい側だけの順 → 値の行)。
    pub fn diff_fs_meta(&mut self, old: &[u8], new: &[u8]) -> Flow<()> {
        let (old, new) = (Side::read(old), Side::read(new));
        let mut dir = self.field_value(new.get("hooks-real"))?;
        if dir.is_empty() || dir == "(無し)".as_bytes() {
            dir = self.field_value(new.get("hooks-path"))?;
        }
        let changed = old
            .order
            .iter()
            .filter(|name| new.hooks.get(*name) != old.hooks.get(*name));
        let added = new
            .order
            .iter()
            .filter(|name| !old.hooks.contains_key(*name));
        let mut hit = false;
        for name in changed.chain(added) {
            let name = self.field_value(name)?;
            self.add_change(
                "hooks",
                &path_field(&[&dir, b"/".as_slice(), &name].concat()),
            );
            hit = true;
        }
        let differs = |keys: &[&str]| keys.iter().any(|key| old.get(key) != new.get(key));
        if differs(&["hooks-path", "hooks-real", "hooks-digest"]) {
            self.g.fs_hooks_changed = true;
            if !hit {
                self.add_change("hooks", new.get("hooks-path"));
            }
        }
        if hit {
            self.g.fs_hooks_changed = true;
        }
        if differs(&["config-path", "config-digest"]) {
            self.g.fs_config_changed = true;
            self.add_change("config", new.get("config-path"));
        }
        if differs(&["config-worktree-path", "config-worktree-digest"]) {
            self.g.fs_config_changed = true;
            self.add_change("config", new.get("config-worktree-path"));
        }
        Ok(())
    }
}
