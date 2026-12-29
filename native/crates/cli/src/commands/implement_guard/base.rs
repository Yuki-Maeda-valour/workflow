//! S3I-B: 置き場の解決と記録の作成(Task 2.2)。`resolve_state_base` :615-643・`resolve_future_path`
//! :591-614・`norm_rest` :568-590・`forbidden_base` :565-567、`cmd_take` の :2569-2575(`mktemp -d`・
//! `chmod 700`・`mkdir --`)。`mkdir`・`chmod`・`mktemp` は起動せず、旧版の地点で見える文(道具の文と
//! ERR の行)は Rust が作る。
use super::paths;
use super::shell::Flow;
use super::sites;
use super::take::{Take, degrade, fault};
use super::text::{quote, quoteaf};
use dev_workflow_platform::implement_guard as os;
use std::ffi::OsStr;
use std::fs;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// mktemp の名前の文字(gnulib の `tempname` と同じ 62 文字)。
const LETTERS: &[u8] = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";
/// gnulib の `tempname` の試す回数(62 の 3 乗)。
const ATTEMPTS: u32 = 62 * 62 * 62;

impl Take<'_> {
    /// `under_dir` の 3 つ(`forbidden_base`)。
    fn forbidden(&self, real: &[u8]) -> bool {
        let under = |p: &[u8], parent: &[u8]| {
            !parent.is_empty()
                && (p == parent || (p.starts_with(parent) && p.get(parent.len()) == Some(&b'/')))
        };
        under(real, &self.g.excl_tmp)
            || under(real, &self.g.excl_tmpdir)
            || under(real, &self.g.top)
    }

    /// `norm_rest`(`NREST` に入れる)。
    fn norm_rest(&mut self, rest: &[u8]) -> Option<Vec<u8>> {
        self.g.nrest.clear();
        self.set("NREST", b"");
        self.vars.touch(&["rest", "seg", "out"]);
        let normalized = paths::norm_rest(rest)?;
        self.g.nrest.clone_from(&normalized);
        self.set("NREST", &normalized);
        Some(normalized)
    }

    /// `resolve_future_path`(`RP` に入れる)。
    pub fn resolve_future_path(&mut self, target: &[u8]) -> Option<Vec<u8>> {
        // local p="$1" rest="" base
        self.vars.enter();
        self.vars.local_set("p", target);
        self.vars.local_set("rest", b"");
        self.vars.local(&["base"]);
        let result = self.resolve_future_path_body(target);
        self.vars.leave();
        result
    }

    fn resolve_future_path_body(&mut self, target: &[u8]) -> Option<Vec<u8>> {
        let mut current = target.to_vec();
        let mut rest: Vec<u8> = Vec::new();
        loop {
            if paths::is_dir(&current) {
                let mut resolved = self.real_dir(&current)?;
                if !rest.is_empty() {
                    let normalized = self.norm_rest(&rest)?;
                    rest.clone_from(&normalized);
                    self.set("rest", &rest);
                    if !rest.is_empty() {
                        resolved.push(b'/');
                        resolved.extend_from_slice(&rest);
                        self.g.rp.clone_from(&resolved);
                        self.set("RP", &resolved);
                    }
                }
                return Some(resolved);
            }
            if paths::exists(&current) || paths::is_link(&current) {
                return None;
            }
            if current == b"/" || current == b"." || current.is_empty() {
                return None;
            }
            let (dir, base) = self.split_path(&current);
            self.set("base", &base);
            current = dir;
            self.set("p", &current);
            if rest.is_empty() {
                rest = base;
            } else {
                let mut joined = base;
                joined.push(b'/');
                joined.extend_from_slice(&rest);
                rest = joined;
            }
            self.set("rest", &rest);
        }
    }

    /// `resolve_state_base` :615-643。
    pub fn resolve_state_base(&mut self) -> Flow<()> {
        // local cand cand_want cand_real
        self.vars.enter();
        self.vars.local(&["cand", "cand_want", "cand_real"]);
        self.g.state_base.clear();
        self.g.state_tried.clear();
        self.set("STATE_BASE", b"");
        self.set("STATE_TRIED", b"");
        let places = self.context.places.clone();
        let home = places.home.clone().unwrap_or_default();
        let candidates = [
            places.xdg_state_home.clone().unwrap_or_default(),
            [home.as_slice(), b"/.local/state"].concat(),
            [home.as_slice(), b"/.cache"].concat(),
        ];
        for candidate in candidates {
            self.set("cand", &candidate);
            if candidate.is_empty() || candidate == b"/.local/state" || candidate == b"/.cache" {
                continue;
            }
            if candidate.first() != Some(&b'/') {
                continue;
            }
            let mut cand = candidate.clone();
            cand.extend_from_slice(b"/dev-workflow");
            self.set("cand", &cand);
            self.g.state_tried.push(b' ');
            self.g.state_tried.extend_from_slice(&cand);
            let tried = self.g.state_tried.clone();
            self.set("STATE_TRIED", &tried);
            let resolved = self.resolve_future_path(&cand);
            self.shell.checkpoint()?;
            let Some(want) = resolved else {
                continue;
            };
            self.set("cand_want", &want);
            if self.forbidden(&want) {
                continue;
            }
            // mkdir -p -- "$cand_want" 2>/dev/null || continue
            self.parent_fork(631);
            let made = match fault(self.shell, "fail:mkdir-base") {
                Some(_) => false,
                None => {
                    let mut builder = fs::DirBuilder::new();
                    builder.recursive(true);
                    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o777);
                    builder.create(path(&want)).is_ok() && paths::is_dir(&want)
                }
            };
            self.shell.tool_point("mkdir-base")?;
            if !made {
                continue;
            }
            // chmod 700 "$cand_want" 2>/dev/null || true
            self.parent_fork(632);
            let _ = fs::set_permissions(
                path(&want),
                std::os::unix::fs::PermissionsExt::from_mode(0o700),
            );
            self.shell.tool_point("chmod-base")?;
            let Some(real) = self.real_dir(&want) else {
                continue;
            };
            self.set("cand_real", &real);
            if self.forbidden(&real) {
                continue;
            }
            self.g.state_base.clone_from(&real);
            self.set("STATE_BASE", &real);
            break;
        }
        self.vars.leave();
        if self.g.state_base.is_empty() {
            let mut text = "保護領域を外部の書き込み範囲外に解決できない(試した候補:"
                .as_bytes()
                .to_vec();
            if self.g.state_tried.is_empty() {
                text.extend_from_slice(" なし".as_bytes());
            } else {
                text.extend_from_slice(&self.g.state_tried);
            }
            text.extend_from_slice(
                "。/tmp・$TMPDIR・toplevel の配下は使えない。$XDG_STATE_HOME を書き込み範囲外へ設定する)"
                    .as_bytes(),
            );
            return Err(degrade(self.shell, "no-protected-area", &text));
        }
        Ok(())
    }

    /// `mktemp -d "$STATE_BASE/guard-XXXXXX"`・`chmod 700`・`mkdir -- .work snapshot files` :2571-2574。
    pub fn make_state(&mut self) -> Flow<()> {
        let base = self.g.state_base.clone();
        let mut template = base.clone();
        template.extend_from_slice(b"/guard-XXXXXX");
        let created = match fault(self.shell, "fail:mktemp") {
            Some(errno) => Err(errno),
            None => make_temp_dir(&base),
        };
        // mktemp はコマンド置換の中(`2>/dev/null`)。文は出さない。
        // `NEW_STATE="$(mktemp …)"` の罠は、代入の命令が終わってから動く(旧版で測った: mktemp の地点で信号を
        // 受けると、作った記録は罠が消す)。だから区切りは NEW_STATE に入れた後に置く。
        let new_state = match created {
            Ok(name) => name,
            Err(_) => {
                self.shell.take.new_state.clear();
                self.set("NEW_STATE", b"");
                self.shell.tool_point("mktemp")?;
                let mut text = "保護領域にディレクトリを作れない: ".as_bytes().to_vec();
                text.extend_from_slice(&base);
                let _ = &template;
                return Err(degrade(self.shell, "no-protected-area", &text));
            }
        };
        self.shell.take.new_state.clone_from(&new_state);
        self.set("NEW_STATE", &new_state);
        self.shell.tool_point("mktemp")?;
        // chmod 700 "$NEW_STATE"(errexit)。
        self.parent_fork(sites::TAKE_CHMOD.line);
        let chmod = match fault(self.shell, "fail:chmod-state") {
            Some(errno) => Err(errno),
            None => fs::set_permissions(
                path(&new_state),
                std::os::unix::fs::PermissionsExt::from_mode(0o700),
            )
            .map_err(|e| e.raw_os_error().unwrap_or(os::errno::EIO)),
        };
        if let Err(errno) = chmod {
            let mut text = b"changing permissions of ".to_vec();
            text.extend_from_slice(&quoteaf(&new_state));
            self.shell.tool_error(b"chmod", &text, Some(errno));
            self.shell.tool_point("chmod-state")?;
            return Err(self.shell.err_trap(1, sites::TAKE_CHMOD.line));
        }
        self.shell.tool_point("chmod-state")?;
        let mut work = new_state.clone();
        work.extend_from_slice(b"/.work");
        self.shell.work = Some(work.clone());
        self.set("WORK", &work);
        // mkdir -- "$WORK" "$NEW_STATE/snapshot" "$NEW_STATE/files"(errexit)。
        self.parent_fork(sites::TAKE_MKDIR.line);
        let mut failed = false;
        for (name, label) in [
            (work.clone(), "fail:mkdir-work"),
            (
                [new_state.as_slice(), b"/snapshot"].concat(),
                "fail:mkdir-snapshot",
            ),
            (
                [new_state.as_slice(), b"/files"].concat(),
                "fail:mkdir-files",
            ),
        ] {
            let result = match fault(self.shell, label) {
                Some(errno) => Err(errno),
                None => {
                    let mut builder = fs::DirBuilder::new();
                    std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o777);
                    builder
                        .create(path(&name))
                        .map_err(|e| e.raw_os_error().unwrap_or(os::errno::EIO))
                }
            };
            if let Err(errno) = result {
                let mut text = b"cannot create directory ".to_vec();
                text.extend_from_slice(&quoteaf(&name));
                if self
                    .shell
                    .tool_error(b"mkdir", &text, Some(errno))
                    .is_some()
                {
                    break;
                }
                failed = true;
            }
        }
        self.shell.tool_point("mkdir-state")?;
        if failed {
            return Err(self.shell.err_trap(1, sites::TAKE_MKDIR.line));
        }
        let _ = quote;
        Ok(())
    }
}

/// gnulib の `tempname` と同じ 62 種の文字の 6 文字で `<base>/guard-XXXXXX` を 0700 で作る(在れば作り直す)。
pub fn make_temp_dir(base: &[u8]) -> Result<Vec<u8>, i32> {
    for _ in 0..ATTEMPTS {
        let mut random = [0u8; 6];
        let _ = dev_workflow_platform::restore_taskmd::random_bytes(&mut random);
        let mut name = base.to_vec();
        name.extend_from_slice(b"/guard-");
        for byte in random {
            name.push(
                *LETTERS
                    .get(usize::from(byte) % LETTERS.len())
                    .unwrap_or(&b'a'),
            );
        }
        let mut builder = fs::DirBuilder::new();
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        match builder.create(path(&name)) {
            Ok(()) => return Ok(name),
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(error) => return Err(error.raw_os_error().unwrap_or(os::errno::EIO)),
        }
    }
    Err(os::errno::EEXIST)
}
