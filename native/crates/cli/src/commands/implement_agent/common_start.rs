//! 起動の警告と、起動で決める値・始めの信号の扱い・終わりの終了値・`World` の同じ関数・作り直しの知らせの型。
use super::shell::{Exit, Flow, Shell};
use super::{World, childenv, paths};
use dev_workflow_platform::implement_agent as os;

/// errno の文(R4R の `errno_text`。Linux は glibc 2.39 の生成した表、Mac は libSystem)。
pub fn strerror(number: i32) -> String {
    super::super::restore_taskmd::errno_text::strerror(number)
}

/// 共用の部品が、旧版の bash の動きの節目を、各側の `World::note` へ知らせる印。その時点で環境を作り直すか、変数の変わった
/// ことを覚えるかは、側ごとに違う。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Moment {
    /// `PHYS_PWD="$(pwd -P)"` の置換の前。
    PhysPwdBefore,
    /// `PHYS_PWD` の置換が済み、命令の区切りも過ぎた(代入の前)。
    PhysPwdDone,
    /// `LOG_DIR="$(dirname …)"` の置換の前。
    LogDirnameBefore,
    /// `LOG_NAME="$(basename …)"` の置換の前。
    LogBasenameBefore,
    /// `lex_norm` が `ln_out` を配列にした。
    LexArray,
    /// `dirname`・`basename` の置換の前(その行)。
    PathTool(u32),
    /// `$(pwd -P)` の前。
    PwdComsub,
    /// `real_dir` の置換の前。
    RealDir,
    /// `mkdir -p` の前。
    MkdirParents,
    /// `PROMPT_FILE` に絶対パスを代入した。
    PromptFile,
}

impl Default for World {
    fn default() -> Self {
        Self::new(Vec::new())
    }
}

impl World {
    /// 背景の子(ランナーと `timeout`)の環境。bash は、背景の子の中で `SHLVL` を 1 減らす(負なら 0)。
    pub fn background_environment(
        &self,
        line: u32,
        command: &[u8],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        let level = self.startup.shell_level.saturating_sub(1).max(0);
        self.environment(level, line, command, &[], epoch)
    }

    /// 子を起動する時点の環境。途中で配列になった名前(各側の `is_array`)は渡さない。
    pub(super) fn environment(
        &self,
        level: i32,
        line: u32,
        command: &[u8],
        temporary: &[(&str, &[u8])],
        epoch: (u64, u32),
    ) -> Vec<Vec<u8>> {
        let script = self.script_values();
        let mut startup = self.startup.clone();
        startup.shell_level = level;
        if self.place.changed {
            startup.pwd.clone_from(&self.place.pwd);
            startup.oldpwd.clone_from(&self.place.logical.oldpwd);
        }
        startup.raw.retain(|entry| {
            let name = entry.split(|b| *b == b'=').next().unwrap_or_default();
            !self.is_array(name)
        });
        childenv::child_environment(&startup, &script, line, command, temporary, epoch)
    }

    /// 探すときの `PATH`(受け継がなければ bash の既定の値)。
    pub fn path_value(&self) -> Vec<u8> {
        self.path
            .clone()
            .unwrap_or_else(|| paths::DEFAULT_PATH.to_vec())
    }

    pub fn home(&self) -> Option<&[u8]> {
        childenv::lookup(&self.imported, "HOME")
    }
}

/// bash の起動時の `BASH_XTRACEFD` の警告の文。番号が開いているかを見るので、呼ぶ時点は、各側が決める。
pub(super) fn trace_fd_warning(imported: &[(Vec<u8>, Vec<u8>)]) -> Option<Vec<u8>> {
    let value = childenv::lookup(imported, "BASH_XTRACEFD").filter(|value| !value.is_empty())?;
    let message = match strtol_int(value).and_then(os::xtrace_fd) {
        Some(true) => return None,
        Some(false) => "cannot open as FILE",
        None => "invalid value for trace file descriptor",
    };
    Some([b"BASH_XTRACEFD: ", value, b": ", message.as_bytes()].concat())
}

/// bash の起動時の警告(この順。基準の容器の bash 5.2.21 で測った)と、起動で決める値。
pub(super) fn startup(shell: &mut Shell, trace_warning: Option<Vec<u8>>) {
    let imported = shell.world.imported.clone();
    let get = |name: &str| childenv::lookup(&imported, name);
    // set_pwd。
    let (pwd, logical, failed) = childenv::pwd_value(get("PWD"));
    let posix = get("POSIXLY_CORRECT").is_some() || get("POSIX_PEDANTIC").is_some();
    let pwd = if posix && failed.is_none() && get("PWD").is_some() {
        logical.clone().or(pwd)
    } else {
        pwd
    };
    shell.world.startup.pwd.clone_from(&pwd);
    shell.world.place.pwd = pwd;
    shell.world.place.logical.cwd = logical;
    if let Some(errno) = failed {
        let mut text = b"shell-init: error retrieving current directory: getcwd: cannot access parent directories: ".to_vec();
        text.extend_from_slice(strerror(errno).as_bytes());
        shell.raw_stderr_line(&text);
    }
    // SHLVL。
    let (level, warned) = childenv::adjust_shell_level(get("SHLVL"), 1);
    shell.world.startup.shell_level = level;
    if let Some(value) = warned {
        shell.startup_message(
            format!("warning: shell level ({value}) too high, resetting to 1").as_bytes(),
        );
    }
    // BASH_XTRACEFD(判定は、呼ぶ側が `trace_fd_warning` で済ませた)。
    if let Some(text) = trace_warning {
        shell.startup_message(&text);
    }
    // BASH_COMPAT。
    if let Some(value) = get("BASH_COMPAT").filter(|v| !v.is_empty()) {
        let level = match value {
            [a, b'.', b] if a.is_ascii_digit() && b.is_ascii_digit() => {
                Some((a - b'0') * 10 + (b - b'0'))
            }
            [a, b] if a.is_ascii_digit() && b.is_ascii_digit() => {
                Some((a - b'0') * 10 + (b - b'0'))
            }
            _ => None,
        };
        if !level.is_some_and(|l| (31..=52).contains(&l)) {
            let mut text = b"BASH_COMPAT: ".to_vec();
            text.extend_from_slice(value);
            text.extend_from_slice(b": compatibility value out of range");
            shell.startup_message(&text);
        }
    }
    // set_default_lang の setlocale(LC_ALL)。
    if let Some(value) = shell.world.startup_lc_all.clone()
        && let Some((text, errno)) = shell.world.bash_locale.set_lc_all(&value)
    {
        let mut text = [b"warning: ".as_slice(), &text].concat();
        if errno != 0 {
            text.extend_from_slice(b": ");
            text.extend_from_slice(strerror(errno).as_bytes());
        }
        shell.startup_message(&text);
    }
    let path_list = shell.world.path_value();
    shell.world.startup.root = os::user_ids().1 == 0;
    shell.world.startup.bash = childenv::bash_value(
        &path_list,
        shell.world.startup.pwd.as_deref(),
        os::login_shell().unwrap_or_else(|| b"/bin/sh".to_vec()),
    );
}

/// `(int)strtol(t, &e, 10)` で、全部が数として読めたら値。
fn strtol_int(value: &[u8]) -> Option<i32> {
    let start = value
        .iter()
        .position(|b| !matches!(b, b' ' | b'\t' | b'\n' | 11 | 12 | b'\r'))
        .unwrap_or(value.len());
    let mut rest = value.get(start..).unwrap_or_default();
    let mut negative = false;
    if let Some((sign, tail)) = rest.split_first()
        && (*sign == b'+' || *sign == b'-')
    {
        negative = *sign == b'-';
        rest = tail;
    }
    if rest.is_empty() || !rest.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let mut magnitude: i128 = 0;
    for byte in rest {
        magnitude = (magnitude * 10 + i128::from(byte - b'0')).min(i128::from(i64::MAX) + 1);
    }
    let long = if negative {
        (-magnitude).max(i128::from(i64::MIN))
    } else {
        magnitude.min(i128::from(i64::MAX))
    };
    Some(long as i64 as i32)
}

/// 始めの信号の扱い(`Shell` を作る前に呼ぶ)。
pub(super) fn prepare_signals() {
    // 起動の前に記録した SIGPIPE の扱いへ戻す(Rust の実行時が無視にしたもの)。
    if let Some(disposition) = os::inherited_disposition(os::SIGPIPE) {
        let _ = os::set_disposition(os::SIGPIPE, disposition);
    }
    // bash の initialize_shell_signals: 自分は SIGQUIT を無視にし、SIGCHLD には自分の処理を置く(起動時に無視でも
    // 子を回収できる)。子には、起動時に受け継いだ扱いを戻す(platform の spawn)。
    let _ = os::set_disposition(os::SIGQUIT, os::Disposition::Ignore);
    let _ = os::set_disposition(os::SIGCHLD, os::Disposition::Default);
}

/// 区間の終わり方を、終了値にする。
pub(super) fn exit_code(ended: Flow<u8>) -> u8 {
    match ended {
        Ok(code) => code,
        Err(Exit::Code(code)) => code,
        // 信号で終われなかったとき(止められていたなど)は、bash と同じ 128 + 番号。
        Err(Exit::Signal(signal)) => u8::try_from(128 + signal).unwrap_or(255),
    }
}
