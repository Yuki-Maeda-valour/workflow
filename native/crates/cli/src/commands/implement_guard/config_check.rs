//! S3I-C: `cmd_config_check` :2714-2742 と、`cmd_compare` :2877-2886(`check_hooks_config` が戻るまで)。
//! `compare` の取り直しと判定(:2888-2925)は `compare`(S3I-C2)。
use super::Context;
use super::config_origins::verify::Origins;
use super::meta::{Meta, load_meta};
use super::paths;
use super::shell::{Exit, Flow, Part, Shell, Sub};
use super::sites;
use super::state::{self, Checked};
use super::take::Take;

/// `config-check` の本体。戻れば `trap - ERR; exit 0`。
pub fn config_check(shell: &mut Shell, context: &mut Context) -> Flow<()> {
    let (checked, meta) = open(shell, context)?;
    context.checked = Some(checked);
    let mut take = Take::new(shell, context, Sub::ConfigCheck);
    take.vars.enter();
    take.vars.local_set("config_rc", "0");
    take.assume_opened(&meta)?;
    take.cmd_config_check()
}

/// `compare` の本体。Git を呼ぶ前の照合が同じときだけ、取り直しと判定へ進む。
pub fn compare(shell: &mut Shell, context: &mut Context) -> Exit {
    compare_body(shell, context).unwrap_or_else(|exit| exit)
}

fn compare_body(shell: &mut Shell, context: &mut Context) -> Flow<Exit> {
    let (checked, meta) = open(shell, context)?;
    context.checked = Some(checked);
    let mut take = Take::new(shell, context, Sub::Compare);
    take.vars.enter();
    take.vars.local(&["c", "h", "result", "code"]);
    take.assume_opened(&meta)?;
    take.check_hooks_config(&meta)?;
    take.compare_elements(&meta)
}

/// `resolve_tools; init_excl; open_state; WORK=…; load_meta`。
fn open(shell: &mut Shell, context: &mut Context) -> Flow<(Checked, Meta)> {
    super::prelude(shell, context)?;
    let args = &context.args;
    let checked = state::open_state(
        shell,
        &args.state,
        &context.places,
        &context.excluded,
        &args.manifest_sha256,
        &args.snapshot_sha256,
    )?;
    state::make_work(shell, &checked.state)?;
    let meta = load_meta(shell, &checked.state, &args.cwd)?;
    Ok((checked, meta))
}

impl Take<'_> {
    /// `open` の間に旧版が代入した変数を写す(呼出元が同じ名前を export したときの、子の環境の値)。
    /// 比較が読む値(`TOP`・除外の置き場・タスク本文のパス)は `Globals` にも入れる。タスク本文の相対パスが
    /// 無いと、除外の置き場の中のタスク本文の変化を見落とす。
    fn assume_opened(&mut self, meta: &Meta) -> Flow<()> {
        self.vars.fork_at(404);
        #[cfg(not(target_os = "macos"))]
        let tools = [("SHA_CMD", "sha256sum"), ("STAT_FLAVOR", "gnu")];
        #[cfg(target_os = "macos")]
        let tools = [("SHA_CMD", "shasum"), ("STAT_FLAVOR", "bsd")];
        for (name, value) in tools {
            self.set(name, value);
        }
        self.g.excl_tmp = self.context.excluded.tmp.clone();
        self.g.excl_tmpdir = self.context.excluded.tmpdir.clone();
        let (tmp, tmpdir) = (self.g.excl_tmp.clone(), self.g.excl_tmpdir.clone());
        self.set("EXCL_TMP", &tmp);
        self.set("EXCL_TMPDIR", &tmpdir);
        // check_state_dir: 合う候補までの split_path・real_dir・resolve_future_path の値が残る。
        let state = self
            .context
            .checked
            .as_ref()
            .map(|checked| checked.state.clone())
            .unwrap_or_default();
        let (parent, _) = self.split_path(&state);
        let _ = self.real_dir(&parent);
        let places = &self.context.places;
        let home = places.home.clone().unwrap_or_default();
        let candidates = [
            places.xdg_state_home.clone().unwrap_or_default(),
            [home.as_slice(), b"/.local/state"].concat(),
            [home.as_slice(), b"/.cache"].concat(),
        ];
        for candidate in candidates {
            if candidate.first() != Some(&b'/')
                || candidate == b"/.local/state"
                || candidate == b"/.cache"
            {
                continue;
            }
            let target = [candidate.as_slice(), b"/dev-workflow"].concat();
            if self.resolve_future_path(&target).as_deref() == Some(parent.as_slice()) {
                break;
            }
        }
        self.set("STATE", &state);
        let work = self.shell.work.clone().unwrap_or_default();
        self.set("WORK", &work);
        // load_meta。
        self.vars.set_array("META");
        self.vars.set_array("TM");
        self.set("UNQ", &meta.unq);
        self.g.top.clone_from(&meta.toplevel);
        self.g.cwd_phys.clone_from(&meta.cwd);
        self.g.excl.clone_from(&meta.exclude);
        let (rel, sel_rel) = meta.rel();
        self.g.taskmd_sel.clone_from(&meta.selected);
        self.g.taskmd_real.clone_from(&meta.real);
        self.g.taskmd_kind.clone_from(&meta.kind);
        self.g.taskmd_rel.clone_from(&rel);
        self.g.taskmd_sel_rel.clone_from(&sel_rel);
        for (name, value) in [
            ("TOP", &meta.toplevel),
            ("CWD_PHYS", &meta.cwd),
            ("EXCL", &meta.exclude),
            ("TASKMD_SEL", &meta.selected),
            ("TASKMD_REAL", &meta.real),
            ("TASKMD_KIND", &meta.kind),
            ("TASKMD_REL", &rel),
            ("TASKMD_SEL_REL", &sel_rel),
        ] {
            self.set(name, value);
        }
        let cwd = self.context.args.cwd.clone();
        if paths::is_dir(&cwd)
            && let Some(now) = paths::realpath(&cwd)
        {
            self.set("CAP", &now);
            self.set("RP", &now);
        }
        self.shell.checkpoint()
    }

    fn cmd_config_check(&mut self) -> Flow<()> {
        match self.check_config_origins()? {
            Origins::Same => {}
            Origins::Missing => {
                self.shell.echo_err(
                    sites::CONFIG_CHECK_MISSING_ECHO,
                    "ERROR [config-origin-missing] 開始時の設定候補記録が無い。旧 state は比較できない"
                        .as_bytes(),
                )?;
                self.shell.printf(
                    sites::CONFIG_CHECK_MISSING_PRINTF,
                    &[Part::Text(
                        b"RESULT=incomparable\nREASON=config-origin-missing\nGIT_SKIPPED=yes\n",
                    )],
                )?;
                return Err(self.shell.finish(33));
            }
            Origins::Changed => {
                self.shell.echo_err(
                    sites::CONFIG_CHECK_CHANGED_ECHO,
                    "ERROR [config-changed] 起動前の設定候補が変わっている(以後の git を実行しない)"
                        .as_bytes(),
                )?;
                self.shell.printf(
                    sites::CONFIG_CHECK_CHANGED_PRINTF,
                    &[Part::Text(
                        b"RESULT=incomparable\nREASON=config-changed\nGIT_SKIPPED=yes\n",
                    )],
                )?;
                return Err(self.config_changed(sites::CONFIG_CHECK_CHANGED_CHANGE));
            }
        }
        if !self.check_context_plan()? {
            self.shell.printf(
                sites::CONFIG_CHECK_PLAN_PRINTF,
                &[Part::Text(b"RESULT=incomparable\nREASON=config-changed\n")],
            )?;
            let skipped: &[u8] = if self.g.git_used {
                b"GIT_SKIPPED=no\n"
            } else {
                b"GIT_SKIPPED=yes\n"
            };
            self.shell
                .printf(sites::CONFIG_CHECK_PLAN_SKIPPED, &[Part::Text(skipped)])?;
            return Err(self.config_changed(sites::CONFIG_CHECK_PLAN_CHANGE));
        }
        self.shell.printf(
            sites::CONFIG_CHECK_SAME,
            &[Part::Text(b"CONFIG=same\nGIT_SKIPPED=no\n")],
        )?;
        self.vars.leave();
        Ok(())
    }

    /// `printf 'CHANGE=config\t%s\n' …; trap - ERR; exit 33`。
    fn config_changed(&mut self, site: sites::Site) -> Exit {
        let changed = self.origin_changed_field();
        let printed = self.shell.printf(
            site,
            &[
                Part::Text(b"CHANGE=config\t"),
                Part::Arg(&changed),
                Part::Text(b"\n"),
            ],
        );
        match printed {
            Ok(_) => self.shell.finish(33),
            Err(exit) => exit,
        }
    }
}
