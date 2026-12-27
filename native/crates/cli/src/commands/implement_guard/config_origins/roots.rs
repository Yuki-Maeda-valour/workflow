//! 設定の root の候補(`config_env_row` :1494-1498・`add_config_roots` :1774-1841)。fd 1 は
//! `CONFIG_RECORD`(`add_config_roots >>"$CONFIG_RECORD"`)。
use super::super::git::{Form, Out};
use super::super::shell::{Flow, Part};
use super::super::sites;
use super::super::take::{GIT_PRE, Take};
use super::super::text::path_field;
use sha2::{Digest, Sha256};

/// 調べる環境の名前(この順)。
const ENV_NAMES: &[&str] = &[
    "HOME",
    "XDG_CONFIG_HOME",
    "GIT_CONFIG",
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
];

fn hex(bytes: &[u8]) -> Vec<u8> {
    bytes
        .iter()
        .flat_map(|b| format!("{b:02x}").into_bytes())
        .collect()
}

/// `^git version [^ ]+ \(Apple Git-[0-9]+(\.[0-9]+)*\)$`(C の地域設定の POSIX ERE)。
pub fn apple_version(value: &[u8]) -> bool {
    let Some(rest) = value.strip_prefix(b"git version ") else {
        return false;
    };
    let Some(space) = rest.iter().position(|b| *b == b' ') else {
        return false;
    };
    if space == 0 {
        return false;
    }
    let tail = rest.get(space..).unwrap_or_default();
    let Some(inner) = tail
        .strip_prefix(b" (Apple Git-")
        .and_then(|t| t.strip_suffix(b")"))
    else {
        return false;
    };
    // [0-9]+(\.[0-9]+)*
    let mut parts = inner.split(|b| *b == b'.');
    let first = parts.next().unwrap_or_default();
    if first.is_empty() || !first.iter().all(u8::is_ascii_digit) {
        return false;
    }
    parts.all(|p| !p.is_empty() && p.iter().all(u8::is_ascii_digit))
}

/// `^/.+/share/man$`。
pub fn man_layout(value: &[u8]) -> bool {
    value.first() == Some(&b'/')
        && value.ends_with(b"/share/man")
        && value.len() > b"/share/man".len() + 1
}

/// `sha256_str "$name:$state:$value"` の材料と値。
fn env_digest(name: &[u8], value: Option<&[u8]>) -> (&'static [u8], Vec<u8>) {
    let state: &[u8] = if value.is_some() { b"set" } else { b"unset" };
    let input = [name, b":", state, b":", value.unwrap_or_default()].concat();
    (state, hex(&Sha256::digest(&input)))
}

/// `${!name}` に使える名前か(名前・数字だけ・特別な 1 文字・配列の要素)。
fn indirect_name(name: &[u8]) -> bool {
    let identifier = super::super::childenv::identifier;
    if identifier(name) || (!name.is_empty() && name.iter().all(u8::is_ascii_digit)) {
        return true;
    }
    if let [one] = name {
        return b"@*#?-$!".contains(one);
    }
    match name.iter().position(|b| *b == b'[') {
        Some(open) => {
            identifier(name.get(..open).unwrap_or_default())
                && name.last() == Some(&b']')
                && name.len() > open + 2
        }
        None => false,
    }
}

impl Take<'_> {
    fn env_value(&self, name: &str) -> Option<Vec<u8>> {
        super::super::childenv::lookup(
            &super::super::childenv::imported(&self.context.startup.raw),
            name,
        )
        .map(<[u8]>::to_vec)
    }

    /// `config_env_row` の行(`env\t<名前>\t<set か unset>\t<sha256>`。改行なし)。compare の側だけが使う。
    /// 名前が `${!name}` に使えなければ、bash の文を出して空(コマンド置換の子がそこで終わる)。
    pub fn env_row_text(&mut self, name: &[u8]) -> Flow<Vec<u8>> {
        if !indirect_name(name) {
            let mut text = name.to_vec();
            text.extend_from_slice(b": invalid variable name");
            self.shell
                .redirect_error_text(sites::ENV_ROW_INDIRECT.line, b"", &text);
            self.shell.checkpoint()?;
            return Ok(Vec::new());
        }
        let value = std::str::from_utf8(name)
            .ok()
            .and_then(|name| self.env_value(name));
        let (state, digest) = env_digest(name, value.as_deref());
        self.shell.tool_point("sha256-env")?;
        Ok([b"env\t", name, b"\t", state, b"\t", &digest].concat())
    }

    /// `config_env_row`(値を保存せず、設定・未設定と sha256 だけ)。
    fn config_env_row(&mut self, name: &str) -> Flow<bool> {
        // local name="$1" value="" state=unset
        self.vars.enter();
        self.vars.local_set("name", name);
        self.vars.local_set("value", b"");
        self.vars.local_set("state", "unset");
        let value = self.env_value(name);
        if let Some(v) = &value {
            self.set("value", v);
            self.set("state", "set");
        }
        let (state, digest) = env_digest(name.as_bytes(), value.as_deref());
        self.shell.tool_point("sha256-env")?;
        let result = self.printf(
            sites::CONFIG_ENV_ROW,
            &[
                Part::Text(b"env\t"),
                Part::Arg(name.as_bytes()),
                Part::Text(b"\t"),
                Part::Arg(state),
                Part::Text(b"\t"),
                Part::Arg(&digest),
                Part::Text(b"\n"),
            ],
        );
        self.vars.leave();
        result
    }

    /// `capture_path git "${GIT_PRE[@]}" -C "$TOP" <args>`。
    fn top_capture(&mut self, line: u32, rest: &[&[u8]], label: &str) -> Flow<i32> {
        let top = self.g.top.clone();
        let mut args = self.git_args(GIT_PRE, &[b"-C", &top]);
        args.extend(rest.iter().map(|a| a.to_vec()));
        self.capture_path(line, args, label)
    }

    fn absolute_from_top(&self, value: &[u8]) -> Vec<u8> {
        if value.first() == Some(&b'/') {
            value.to_vec()
        } else {
            [self.g.top.as_slice(), b"/", value].concat()
        }
    }

    /// `add_config_roots` :1774-1841(真は `return 0`)。
    pub fn add_config_roots(&mut self) -> Flow<bool> {
        // local v p common gitdir system rc=0 i count="${GIT_CONFIG_COUNT:-0}" bool=""
        // local apple_re=… man_re=…
        self.vars.enter();
        self.vars.local(&["v", "p", "common", "gitdir", "system"]);
        self.vars.local_set("rc", "0");
        self.vars.local(&["i"]);
        let count = self
            .env_value("GIT_CONFIG_COUNT")
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| b"0".to_vec());
        self.vars.local_set("count", &count);
        self.vars.local_set("bool", b"");
        self.vars.local_set(
            "apple_re",
            "^git version [^ ]+ \\(Apple Git-[0-9]+(\\.[0-9]+)*\\)$",
        );
        self.vars.local_set("man_re", "^/.+/share/man$");
        let result = self.add_config_roots_body(&count);
        self.vars.leave();
        result
    }

    fn add_config_roots_body(&mut self, count: &[u8]) -> Flow<bool> {
        self.config.system_enabled = false;
        self.config.system_selected.clear();
        self.g.config_xcode_selected.clear();
        self.set("CONFIG_SYSTEM_ENABLED", "0");
        self.set("CONFIG_SYSTEM_SELECTED", b"");
        self.set("CONFIG_XCODE_SELECTED", b"");
        for name in ENV_NAMES {
            self.set("v", name);
            self.config_env_row(name)?;
        }
        if count.is_empty() || !count.iter().all(u8::is_ascii_digit) {
            return Ok(false);
        }
        let count: u64 = std::str::from_utf8(count)
            .ok()
            .and_then(|t| t.parse().ok())
            .unwrap_or(u64::MAX);
        // for ((i=0; i<count; i++))(初めの代入は回らなくても行う)。
        let mut i = 0u64;
        self.set_num("i", i);
        while i < count {
            self.config_env_row(&format!("GIT_CONFIG_KEY_{i}"))?;
            self.config_env_row(&format!("GIT_CONFIG_VALUE_{i}"))?;
            i += 1;
            self.set_num("i", i);
        }
        // rev-parse --git-path config
        let rc = self.top_capture(
            sites::ROOTS_GIT_PATH_CONFIG.line,
            &[b"rev-parse", b"--git-path", b"config"],
            "roots-config",
        )?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        if rc != 0 || self.g.cap.is_empty() {
            return Ok(false);
        }
        let p = self.absolute_from_top(&self.g.cap.clone());
        self.set("p", &p);
        if !self.config.enqueue_candidate(&p) {
            return Ok(false);
        }
        self.set("rc", "0");
        let rc = self.top_capture(
            sites::ROOTS_GIT_PATH_WORKTREE.line,
            &[b"rev-parse", b"--git-path", b"config.worktree"],
            "roots-config-worktree",
        )?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        if rc != 0 || self.g.cap.is_empty() {
            return Ok(false);
        }
        let p = self.absolute_from_top(&self.g.cap.clone());
        self.set("p", &p);
        if !self.config.enqueue_candidate(&p) {
            return Ok(false);
        }
        self.set("rc", "0");
        let rc = self.top_capture(
            sites::ROOTS_COMMON_DIR.line,
            &[b"rev-parse", b"--git-common-dir"],
            "roots-common-dir",
        )?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        if rc != 0 || self.g.cap.is_empty() {
            return Ok(false);
        }
        let common = self.absolute_from_top(&self.g.cap.clone());
        self.set("common", &common);
        if !self
            .config
            .enqueue_candidate(&[common.as_slice(), b"/config"].concat())
        {
            return Ok(false);
        }
        if !self
            .config
            .enqueue_candidate(&[common.as_slice(), b"/config.worktree"].concat())
        {
            return Ok(false);
        }
        self.set("rc", "0");
        let rc = self.top_capture(
            sites::ROOTS_GIT_DIR.line,
            &[b"rev-parse", b"--git-dir"],
            "roots-git-dir",
        )?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        if rc != 0 || self.g.cap.is_empty() {
            return Ok(false);
        }
        let gitdir = self.absolute_from_top(&self.g.cap.clone());
        self.set("gitdir", &gitdir);
        if !self
            .config
            .enqueue_candidate(&[gitdir.as_slice(), b"/config"].concat())
        {
            return Ok(false);
        }
        if !self
            .config
            .enqueue_candidate(&[gitdir.as_slice(), b"/config.worktree"].concat())
        {
            return Ok(false);
        }
        self.config.gitdir.clone_from(&gitdir);
        self.config.common.clone_from(&common);
        self.set("CONFIG_GITDIR", &gitdir);
        self.set("CONFIG_COMMON", &common);
        let gitdir_field = path_field(&gitdir);
        let common_field = path_field(&common);
        self.printf(
            sites::ROOTS_PLAN_ADMIN,
            &[
                Part::Text(b"plan-admin\t"),
                Part::Arg(&gitdir_field),
                Part::Text(b"\t"),
                Part::Arg(&common_field),
                Part::Text(b"\n"),
            ],
        )?;
        let top_git = [self.g.top.as_slice(), b"/.git"].concat();
        if !self.config.enqueue_admin_entry(&top_git)
            || !self.config.enqueue_admin_entry(&gitdir)
            || !self
                .config
                .enqueue_admin_candidate(&[gitdir.as_slice(), b"/commondir"].concat())
            || !self.config.enqueue_admin_entry(&common)
        {
            return Ok(false);
        }
        let places_home = self.env_value("HOME");
        match self.env_value("GIT_CONFIG_GLOBAL") {
            Some(global) => {
                if !global.is_empty() && global != b"/dev/null" {
                    // 失敗を拾わない(`[ … ] || enqueue_config_path …` の値は捨てる)。
                    let _ = self.enqueue_config_path(&global);
                }
            }
            None => {
                if let Some(home) = &places_home
                    && !self.enqueue_config_path(&[home.as_slice(), b"/.gitconfig"].concat())
                {
                    return Ok(false);
                }
                match self.env_value("XDG_CONFIG_HOME").filter(|v| !v.is_empty()) {
                    Some(xdg) => {
                        if !self.enqueue_config_path(&[xdg.as_slice(), b"/git/config"].concat()) {
                            return Ok(false);
                        }
                    }
                    None => {
                        if let Some(home) = &places_home
                            && !self.enqueue_config_path(
                                &[home.as_slice(), b"/.config/git/config"].concat(),
                            )
                        {
                            return Ok(false);
                        }
                    }
                }
            }
        }
        let system = match self.env_value("GIT_CONFIG_NOSYSTEM") {
            None => true,
            Some(value) => {
                self.set("rc", "0");
                let mut set: Vec<(&'static str, Vec<u8>)> = vec![
                    ("GIT_CONFIG_NOSYSTEM", b"1".to_vec()),
                    ("GIT_CONFIG_GLOBAL", b"/dev/null".to_vec()),
                    ("GIT_CONFIG_SYSTEM", b"/dev/null".to_vec()),
                    ("GIT_CONFIG_COUNT", b"0".to_vec()),
                ];
                set.push((
                    "GIT_DIR",
                    [self.config.parse_cwd.as_slice(), b"/repo.git"].concat(),
                ));
                let form = Form::EnvUnset {
                    unset: vec![
                        "GIT_CONFIG",
                        "GIT_CONFIG_GLOBAL",
                        "GIT_CONFIG_SYSTEM",
                        "GIT_CONFIG_NOSYSTEM",
                    ],
                    set,
                    in_subshell: true,
                };
                let mut config_arg = b"config.guard.bool=".to_vec();
                config_arg.extend_from_slice(&value);
                let mut args = self.git_args(GIT_PRE, &[b"-C"]);
                args.push(self.config.parse_cwd.clone());
                args.push(b"-c".to_vec());
                args.push(config_arg);
                for a in [
                    &b"config"[..],
                    b"--type=bool",
                    b"--get",
                    b"config.guard.bool",
                ] {
                    args.push(a.to_vec());
                }
                let (rc, bool_value) = self.substitution(
                    sites::ROOTS_NOSYSTEM_BOOL.line,
                    form,
                    args,
                    Out::DevNull,
                    Vec::new(),
                    "nosystem-bool",
                )?;
                if rc == 0 {
                    self.set("bool", &bool_value);
                }
                self.set("rc", rc.to_string());
                if rc != 0 {
                    return Ok(false);
                }
                match bool_value.as_slice() {
                    b"true" => false,
                    b"false" => true,
                    _ => return Ok(false),
                }
            }
        };
        self.set("system", if system { "1" } else { "0" });
        let system_var = self.env_value("GIT_CONFIG_SYSTEM");
        let use_system = system
            && system_var.as_deref() != Some(b"/dev/null".as_slice())
            && system_var.as_ref().is_none_or(|v| !v.is_empty());
        if use_system {
            self.set("rc", "0");
            let rc = self.top_capture(
                sites::ROOTS_VAR_SYSTEM.line,
                &[b"var", b"GIT_CONFIG_SYSTEM"],
                "roots-var-system",
            )?;
            if rc != 0 {
                self.set("rc", rc.to_string());
            }
            if rc != 0 || self.g.cap.is_empty() {
                self.g.config_origin_err = b"system-var".to_vec();
                self.set("CONFIG_ORIGIN_ERR", "system-var");
                return Ok(false);
            }
            let selected = self.g.cap.clone();
            self.config.system_enabled = true;
            self.config.system_selected.clone_from(&selected);
            self.set("CONFIG_SYSTEM_ENABLED", "1");
            self.set("CONFIG_SYSTEM_SELECTED", &selected);
            if selected != b"/dev/null" && !self.enqueue_config_path(&selected) {
                return Ok(false);
            }
            if let Some(var) = system_var.filter(|v| !v.is_empty() && v != b"/dev/null")
                && !self.enqueue_config_path(&var)
            {
                return Ok(false);
            }
        }
        if system {
            self.set("rc", "0");
            let rc = self.top_capture(sites::ROOTS_VERSION.line, &[b"version"], "roots-version")?;
            if rc != 0 {
                self.set("rc", rc.to_string());
                return Ok(false);
            }
            let version = self.g.cap.clone();
            if !version.contains(&b'\n') && apple_version(&version) {
                self.set("rc", "0");
                let rc = self.top_capture(
                    sites::ROOTS_MAN_PATH.line,
                    &[b"--man-path"],
                    "roots-man-path",
                )?;
                if rc != 0 {
                    self.set("rc", rc.to_string());
                    self.g.config_origin_err = b"apple-layout".to_vec();
                    self.set("CONFIG_ORIGIN_ERR", "apple-layout");
                    return Ok(false);
                }
                let man = self.g.cap.clone();
                if man.contains(&b'\n') || !man_layout(&man) {
                    self.g.config_origin_err = b"apple-layout".to_vec();
                    self.set("CONFIG_ORIGIN_ERR", "apple-layout");
                    return Ok(false);
                }
                let mut selected = man
                    .get(..man.len() - b"/share/man".len())
                    .unwrap_or_default()
                    .to_vec();
                selected.extend_from_slice(b"/share/git-core/gitconfig");
                self.g.config_xcode_selected.clone_from(&selected);
                self.set("CONFIG_XCODE_SELECTED", &selected);
                if !self.enqueue_config_path(&selected) {
                    return Ok(false);
                }
            }
        }
        if let Some(config) = self
            .env_value("GIT_CONFIG")
            .filter(|v| !v.is_empty() && v != b"/dev/null")
            && !self.enqueue_config_path(&config)
        {
            return Ok(false);
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn apple_version_matches_only_the_two_forms() {
        assert!(apple_version(b"git version 2.39.5 (Apple Git-154)"));
        assert!(apple_version(b"git version 2.39.5 (Apple Git-154.1.2)"));
        assert!(!apple_version(b"git version 2.43.0"));
        assert!(!apple_version(b"git version 2.39.5 (Apple Git-)"));
        assert!(!apple_version(b"git version  (Apple Git-1)"));
        assert!(man_layout(
            b"/Library/Developer/CommandLineTools/usr/share/man"
        ));
        assert!(!man_layout(b"/share/man"));
        assert!(!man_layout(b"usr/share/man"));
    }
}
