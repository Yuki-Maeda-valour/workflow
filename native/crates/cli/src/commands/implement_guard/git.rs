//! S3I-B: 旧版が git と退避の cp を起動する形の再現(Task 2.1)。
//!
//! - 起動の形(`Form`): 前景・コマンド置換・`capture_path`(bash が fork して exec する。`SHLVL` は起動の値、
//!   `_` は PATH で見つけた絶対パス)、裏のサブシェルの最後の命令(`( … ) &`。`SHLVL` は 1 下がる)、
//!   `env -u … git`(`_` は PATH で見つけた env。git は glibc の `execvp` で探す)、`env -i … git`(書いた
//!   変数だけ)。
//! - リダイレクト(`<`・`>`・`>>`・`2>`)は、bash と同じ順・flags・mode 0666 で開く。前景の起動は親が
//!   開いて子へ fd を渡す(開けなければ、bash の文をその時の fd 2 へ書き、終了値 1。子は起動しない)。
//!   裏のサブシェルの FIFO の書き口は、子が開く(読み手が開くまで待つ。旧版と同じ)。
//! - 探し方: bash 5.2.21 の `search_for_command`(親で見つけた名前は控え、以後は控えた場所を使う。
//!   サブシェルの中で見つけた名前は親に控えない)。env を通す起動は、子の中で glibc の `execvp` と同じ
//!   順に PATH を試す(`ENOEXEC` の `/bin/sh` での実行し直しは再現しない。決定の表)。
//! - 引数・パス・環境の値はバイト列のまま扱う。
use super::childenv;
use super::paths;
use super::shell::{SCRIPT_NAME, Shell};
use super::sites;
use super::vars::Vars;
use dev_workflow_platform::implement_guard as os;
use std::collections::BTreeMap;
use std::ffi::CString;
use std::os::fd::{AsFd, AsRawFd, OwnedFd, RawFd};

/// 起動の形。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Form {
    /// 前景(bash が fork して exec する)。
    Foreground,
    /// コマンド置換の中(`$(git …)`・`capture_path`)。探した名前を親に控えない。
    Substitution,
    /// 裏のサブシェルの最後の命令(`( git … ) &`)。
    Subshell,
    /// `env -u <名前>… [<名前>=<値>…] git …`。`in_subshell` はコマンド置換か裏のサブシェルの中。
    EnvUnset {
        unset: Vec<&'static str>,
        set: Vec<(&'static str, Vec<u8>)>,
        in_subshell: bool,
        /// 状態を集める git に渡す組(関数 `guard_git`・`context_real_git` を通す起動)。空なら起動しない。
        pairs: Option<Vec<dev_workflow_core::git_env::Pair>>,
    },
    /// `env -i <名前>=<値>… git …`。
    EnvClear { set: Vec<(&'static str, Vec<u8>)> },
}

/// 標準入力の向き。
#[derive(Clone, Debug)]
pub enum In {
    /// bash の fd 0(`exec </dev/null` の後なので /dev/null)。
    Inherit,
    /// `<<パス>`。
    File(Vec<u8>),
}

/// 標準出力・標準エラー出力の向き。
#[derive(Clone, Debug)]
pub enum Out {
    /// bash の fd をそのまま継ぐ。
    Inherit,
    /// `>/dev/null`(`2>/dev/null`)。
    DevNull,
    /// `><パス>`。
    File(Vec<u8>),
    /// コマンド置換のパイプ(stdout だけ)。
    Capture,
    /// 子が開く FIFO の書き口(裏のサブシェルの stdout だけ)。
    Fifo(Vec<u8>),
}

/// 1 回の起動の指定。
pub struct Launch {
    /// 旧版の行(bash の文の `line <行>` と `LINENO`)。
    pub line: u32,
    pub form: Form,
    /// `git` か `cp`。
    pub program: &'static [u8],
    /// argv[1..]。
    pub args: Vec<Vec<u8>>,
    /// その起動だけの代入(`GIT_INDEX_FILE=… git`)。
    pub temp: Vec<(&'static str, Vec<u8>)>,
    pub stdin: In,
    pub stdout: Out,
    pub stderr: Out,
    /// 子へ渡す fd(`3<…` のループの中の起動。(子の番号, 親の fd, 位置))。
    pub extra: Vec<(RawFd, RawFd, u64)>,
    /// 一時の代入つきの親の命令の後に、bash が export の配列を作り直す行(関数の始まりの行)。
    pub restore_line: u32,
    /// git(か env)を実際に起動する旧版の行(`capture_path` の :503 など。0 なら `line`)。`LINENO` と、
    /// 子が出す文(`command not found` など)の行。
    pub fork_line: u32,
    /// 前景の子が信号で終わったとき、bash が知らせの行を出す起動(行と、命令の字面)。出ない起動は `None`。
    pub notice: Option<sites::Notice>,
    /// この時刻を過ぎたら止めて、終了値 124 にする(stdout を取る起動だけ)。
    pub deadline: Option<std::time::Instant>,
}

impl Launch {
    pub fn new(line: u32, form: Form, program: &'static [u8], args: Vec<Vec<u8>>) -> Self {
        Self {
            line,
            form,
            program,
            args,
            temp: Vec::new(),
            stdin: In::Inherit,
            stdout: Out::Inherit,
            stderr: Out::Inherit,
            extra: Vec::new(),
            restore_line: 0,
            fork_line: 0,
            notice: None,
            deadline: None,
        }
    }

    /// 旧版の関数(`guard_git`・`context_real_git`)を通す起動か。
    pub fn guarded(&self) -> bool {
        matches!(&self.form, Form::EnvUnset { pairs: Some(_), .. })
    }
}

/// 信号で終わった前景の子。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Killed {
    pub pid: i32,
    pub signal: i32,
    /// core を残したか(終わり方の状態の印)。
    pub core: bool,
}

/// 起動の結果。
#[derive(Clone, Debug, Default)]
pub struct Done {
    /// bash の `$?`。
    pub status: i32,
    /// コマンド置換の出力(加工の前)。
    pub stdout: Vec<u8>,
    /// 裏のサブシェルの pid(`$!`)。
    pub pid: Option<i32>,
    /// 前景の子が信号で終わったときの番号など(知らせの行に使う。`Shell::job_notice`)。
    pub killed: Option<Killed>,
    /// `fork` の失敗の errno(bash は文を出して 254 で終わる。`Take::launch` が扱う)。
    pub fork_failed: Option<i32>,
}

/// bash の起動の状態(探した名前の控え・`PWD`・`OLDPWD`)。
#[derive(Clone, Debug, Default)]
pub struct Runner {
    /// bash が親で控えた探した名前(`hash`)。
    hashed: BTreeMap<Vec<u8>, Vec<u8>>,
    /// bash の `PATH` の値(受け継がなければ bash の既定。子へは渡らない)。
    pub path_value: Vec<u8>,
    /// `PATH` を受け継いだか(受け継いでいなければ、子へ `PATH` は渡らない)。
    pub path_exported: bool,
    /// `PWD` の値(無ければ渡さない)。
    pub pwd: Option<Vec<u8>>,
    /// `PWD` を子へ渡すか。起動時に作業場所を読めず、受け継いだ `PWD` も無ければ、bash は後の `cd` で決めた値を export しない。
    pwd_exported: bool,
    /// `OLDPWD` の値(見えない間は `None`)。
    pub oldpwd: Option<Vec<u8>>,
    /// bash の起動で決めた `SHLVL`。
    pub shell_level: i32,
    /// 子の環境の土台(受け継いだ項目のうち、識別子でない名前と、子の環境で決め直す名前のほか)。
    pub passthrough: Vec<(Vec<u8>, Vec<u8>)>,
    /// `BASH` の値。
    pub bash: Vec<u8>,
    /// 実効の uid が 0 か(`PS4`)。
    pub root: bool,
    /// 受け継いだ `EPOCHSECONDS`・`EPOCHREALTIME`。
    pub epoch: (bool, bool),
    /// この入口が直前に作った子の pid(`fork` の失敗の後の `wait_for: No record of process <pid>` の文に出す)。
    /// 旧版の番号は bash が待った子の物で、直前の子とは限らない。`take.rs` の `launch` を参照。
    pub last_pid: Option<i32>,
    /// 受け継いだ名前のうち、bash が値を決め直す名前(`IFS`・`OPTIND`・`OPTERR`・`PS4`・`BASH`・
    /// `BASH_VERSION`)。
    pub special: Vec<Vec<u8>>,
}

/// bash が子へ渡さない名前(受け継いでも消える。旧版の unset を含む)。
const NOT_PASSED: &[&str] = &[
    "_",
    "BASHPID",
    "BASH_ARGV0",
    "BASH_COMMAND",
    "BASH_REMATCH",
    "BASH_SUBSHELL",
    "BASH_VERSINFO",
    "COMP_WORDBREAKS",
    "HISTCMD",
    "PPID",
    "PS1",
    "PS2",
    "RANDOM",
    "SRANDOM",
];

/// 旧版が unset する名前(:216)。
pub const UNSET_AT_START: &[&str] = &[
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_PREFIX",
];

/// bash が値を決め直す名前(子の環境の表)。
const RESET: &[&str] = &[
    "BASH",
    "BASH_VERSION",
    "IFS",
    "LINENO",
    "OPTIND",
    "OPTERR",
    "EPOCHSECONDS",
    "EPOCHREALTIME",
    "PS4",
    "OLDPWD",
    "PWD",
    "SHLVL",
    "LC_ALL",
    "GIT_NO_LAZY_FETCH",
    "GIT_OPTIONAL_LOCKS",
];

impl Runner {
    /// 起動時の状態から作る。
    pub fn new(startup: &childenv::Startup, path: Option<&[u8]>) -> Self {
        let imported = childenv::imported(&startup.raw);
        let mut passthrough = Vec::new();
        let mut special = Vec::new();
        let mut epoch = (false, false);
        let mut oldpwd = None;
        for (name, value) in &imported {
            let text = std::str::from_utf8(name).unwrap_or("");
            if childenv::identifier(name) {
                if NOT_PASSED.contains(&text) {
                    continue;
                }
                match text {
                    "EPOCHSECONDS" => epoch.0 = true,
                    "EPOCHREALTIME" => epoch.1 = true,
                    "OLDPWD" => {
                        if paths::is_dir(value) {
                            oldpwd = Some(value.clone());
                        }
                    }
                    "BASH" | "BASH_VERSION" | "IFS" | "OPTIND" | "OPTERR" | "PS4" => {
                        special.push(name.clone());
                    }
                    _ => {}
                }
                continue;
            }
            passthrough.push((name.clone(), value.clone()));
        }
        Self {
            hashed: BTreeMap::new(),
            path_value: path
                .map(<[u8]>::to_vec)
                .unwrap_or_else(|| paths::DEFAULT_PATH.to_vec()),
            path_exported: path.is_some(),
            pwd: startup.pwd.clone(),
            pwd_exported: startup.pwd.is_some(),
            oldpwd,
            shell_level: startup.shell_level,
            passthrough,
            bash: startup.bash.clone(),
            root: startup.root,
            epoch,
            last_pid: None,
            special,
        }
    }

    /// bash の `search_for_command`。`in_subshell` なら、見つけても親に控えない。
    pub fn search(&mut self, name: &[u8], in_subshell: bool) -> Option<Vec<u8>> {
        if let Some(found) = self.hashed.get(name) {
            return Some(found.clone());
        }
        let found = paths::find_command(name, &self.path_value)?;
        let found = if found.first() == Some(&b'/') {
            found
        } else {
            // 相対の PATH の要素で見つけたとき、bash は現在のフォルダからの字面を渡す。
            found
        };
        if !in_subshell {
            self.hashed.insert(name.to_vec(), found.clone());
        }
        Some(found)
    }

    /// `cd -P -- <dir>` の後の `PWD`・`OLDPWD`。
    pub fn changed_directory(&mut self, dir: &[u8]) {
        self.oldpwd = self.pwd.clone();
        self.pwd = Some(dir.to_vec());
    }

    /// 子の環境(`名前=値` の列。並びは比べないので名前の順)。
    pub fn environment(
        &self,
        vars: &Vars,
        (lineno, made): (Option<u32>, super::vars::Exported),
        form: &Form,
        underscore: Option<&[u8]>,
        temp: &[(&'static str, Vec<u8>)],
    ) -> Vec<Vec<u8>> {
        if let Form::EnvClear { set } = form {
            return set
                .iter()
                .map(|(name, value)| entry(name.as_bytes(), value))
                .collect();
        }
        let mut map: BTreeMap<Vec<u8>, Vec<u8>> = BTreeMap::new();
        for (name, value) in &self.passthrough {
            map.insert(name.clone(), value.clone());
        }
        for (name, value) in made {
            let text = std::str::from_utf8(&name).unwrap_or("");
            if NOT_PASSED.contains(&text) || RESET.contains(&text) {
                continue;
            }
            if let Some(value) = value {
                map.insert(name, value);
            }
        }
        for name in &self.special {
            let value: Vec<u8> = match name.as_slice() {
                b"BASH" => self.bash.clone(),
                b"BASH_VERSION" => childenv::BASH_VERSION.to_vec(),
                b"IFS" => b" \t\n".to_vec(),
                b"OPTIND" | b"OPTERR" => b"1".to_vec(),
                b"PS4" => match vars.value("PS4") {
                    _ if self.root => b"+ ".to_vec(),
                    Some(value) => value,
                    None => continue,
                },
                _ => continue,
            };
            map.insert(name.clone(), value);
        }
        if let Some(lineno) = lineno {
            map.insert(b"LINENO".to_vec(), lineno.to_string().into_bytes());
        }
        if self.epoch.0 || self.epoch.1 {
            let now = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default();
            if self.epoch.0 {
                map.insert(
                    b"EPOCHSECONDS".to_vec(),
                    now.as_secs().to_string().into_bytes(),
                );
            }
            if self.epoch.1 {
                map.insert(
                    b"EPOCHREALTIME".to_vec(),
                    format!("{}.{:06}", now.as_secs(), now.subsec_micros()).into_bytes(),
                );
            }
        }
        if self.path_exported {
            map.insert(b"PATH".to_vec(), self.path_value.clone());
        }
        let level = match form {
            Form::Subshell => {
                childenv::adjust_shell_level(Some(self.shell_level.to_string().as_bytes()), -1).0
            }
            _ => self.shell_level,
        };
        map.insert(b"SHLVL".to_vec(), level.to_string().into_bytes());
        if let Some(pwd) = self.pwd.as_ref().filter(|_| self.pwd_exported) {
            map.insert(b"PWD".to_vec(), pwd.clone());
        }
        if let Some(oldpwd) = &self.oldpwd {
            map.insert(b"OLDPWD".to_vec(), oldpwd.clone());
        }
        map.insert(b"LC_ALL".to_vec(), b"C".to_vec());
        map.insert(b"GIT_NO_LAZY_FETCH".to_vec(), b"1".to_vec());
        map.insert(b"GIT_OPTIONAL_LOCKS".to_vec(), b"0".to_vec());
        for (name, value) in temp {
            map.insert(name.as_bytes().to_vec(), value.clone());
        }
        match underscore {
            Some(path) => {
                map.insert(b"_".to_vec(), path.to_vec());
            }
            None => {
                map.remove(b"_".as_slice());
            }
        }
        if let Form::EnvUnset {
            unset, set, pairs, ..
        } = form
        {
            for name in unset {
                map.remove(name.as_bytes());
            }
            // 組を作る git は、旧版では隣の bash の子。その bash は起動の時に、フォルダでない `OLDPWD` を捨て、
            // `PWD` をいつも渡す。
            if set.iter().any(|(name, _)| *name == "GIT_ALLOW_PROTOCOL") {
                map.retain(|name, old| name != b"OLDPWD" || super::paths::is_dir(old));
                if let Some(pwd) = &self.pwd {
                    map.insert(b"PWD".to_vec(), pwd.clone());
                }
            }
            for (name, value) in set {
                map.insert(name.as_bytes().to_vec(), value.clone());
            }
            for (name, value) in pairs.iter().flatten() {
                map.insert(name.clone(), value.clone());
            }
        }
        map.into_iter().map(|(n, v)| entry(&n, &v)).collect()
    }
}

fn entry(name: &[u8], value: &[u8]) -> Vec<u8> {
    let mut out = name.to_vec();
    out.push(b'=');
    out.extend_from_slice(value);
    out
}

fn cstring(bytes: &[u8]) -> CString {
    // NUL を含む値は bash の変数に入らない(NUL で切れる)。同じに切る。
    let end = bytes.iter().position(|b| *b == 0).unwrap_or(bytes.len());
    CString::new(bytes.get(..end).unwrap_or_default()).unwrap_or_default()
}

/// bash の文の先頭(`implement-guard.sh: line <行>: `)。
fn prolog(line: u32) -> Vec<u8> {
    let mut text = SCRIPT_NAME.to_vec();
    text.extend_from_slice(format!(": line {line}: ").as_bytes());
    text
}

/// errno の表を作る(子の中で確保しないように)。
const ERRNOS: &[i32] = &[
    os::errno::ENOENT,
    os::errno::EACCES,
    os::errno::ENOTDIR,
    os::errno::EISDIR,
    os::errno::ELOOP,
    os::errno::ENAMETOOLONG,
    os::errno::EINTR,
    os::errno::ENOSPC,
    os::errno::EROFS,
    os::errno::EIO,
    os::errno::EPERM,
    os::errno::EEXIST,
    os::errno::EDQUOT,
    os::errno::EINVAL,
    os::errno::EFBIG,
    os::errno::EBADF,
];

/// `<パス>: <strerror>` の文の表(リダイレクトの失敗)。
fn redirect_texts(line: u32, path: &[u8]) -> os::ErrnoText {
    let make = |errno: i32| {
        let mut text = prolog(line);
        text.extend_from_slice(path);
        text.extend_from_slice(b": ");
        text.extend_from_slice(super::strerror(errno).as_bytes());
        text.push(b'\n');
        text
    };
    os::ErrnoText {
        table: ERRNOS.iter().map(|&e| (e, make(e))).collect(),
        other: make(os::errno::EIO),
    }
}

/// bash 5.2.21 の `shell_execve` の失敗の文と終了値(fork の前に、見つけたファイルを調べて決める)。
/// `execve` の失敗の (errno, 文, 終了値) の表と、表に無い errno の (文, 終了値)。
type ExecFailures = (Vec<(i32, Vec<u8>, i32)>, (Vec<u8>, i32));

fn exec_failures(line: u32, command: &[u8]) -> ExecFailures {
    let text = |body: &[u8]| {
        let mut out = prolog(line);
        out.extend_from_slice(body);
        out.push(b'\n');
        out
    };
    let file_error = |errno: i32| {
        let mut body = command.to_vec();
        body.extend_from_slice(b": ");
        body.extend_from_slice(super::strerror(errno).as_bytes());
        text(&body)
    };
    let is_dir = paths::is_dir(command);
    let executable = paths::executable_file(command);
    let sample = read_sample(command);
    let interpreter = sample.as_deref().and_then(shebang);
    let mut table = Vec::new();
    for &errno in ERRNOS
        .iter()
        .chain([libc_e2big(), libc_enomem(), os::errno::EINVAL].iter())
    {
        let code = if errno == os::errno::ENOENT { 127 } else { 126 };
        let message = if is_dir {
            let mut body = command.to_vec();
            body.extend_from_slice(b": ");
            body.extend_from_slice(super::strerror(os::errno::EISDIR).as_bytes());
            text(&body)
        } else if !executable || errno == libc_e2big() || errno == libc_enomem() {
            file_error(errno)
        } else if errno == os::errno::ENOENT {
            // 解釈器が無いスクリプトも、この文になる(基準の容器の bash 5.2.21 で確かめた)。
            let mut body = command.to_vec();
            body.extend_from_slice(b": cannot execute: required file not found");
            text(&body)
        } else if let Some(interp) = &interpreter {
            let mut body = command.to_vec();
            body.extend_from_slice(b": ");
            body.extend_from_slice(interp);
            body.extend_from_slice(b": bad interpreter: ");
            body.extend_from_slice(super::strerror(errno).as_bytes());
            text(&body)
        } else {
            file_error(errno)
        };
        table.push((errno, message, code));
    }
    // ENOEXEC(決定の表: bash の子のシェルとしての実行は再現しない)。
    let mut body = command.to_vec();
    body.extend_from_slice(b": cannot execute binary file: ");
    body.extend_from_slice(super::strerror(libc_enoexec()).as_bytes());
    table.push((libc_enoexec(), text(&body), 126));
    (table, (file_error(os::errno::EIO), 126))
}

fn libc_enoexec() -> i32 {
    8
}

fn libc_e2big() -> i32 {
    7
}

fn libc_enomem() -> i32 {
    12
}

/// `READ_SAMPLE_BUF`(先頭の 80 バイト)。
fn read_sample(path: &[u8]) -> Option<Vec<u8>> {
    use std::io::Read;
    let mut file = std::fs::File::open(std::path::Path::new(
        <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(path),
    ))
    .ok()?;
    let mut buffer = [0u8; 80];
    let n = file.read(&mut buffer).ok()?;
    Some(buffer.get(..n).unwrap_or_default().to_vec())
}

/// `#!` の行の解釈器(bash の `getinterp`)。
fn shebang(sample: &[u8]) -> Option<Vec<u8>> {
    if sample.len() <= 2 || !sample.starts_with(b"#!") {
        return None;
    }
    let mut sample = sample.to_vec();
    if let Some(last) = sample.last_mut() {
        *last = 0;
    }
    let rest = sample.get(2..).unwrap_or_default();
    let start = rest
        .iter()
        .position(|b| *b != b' ' && *b != b'\t')
        .unwrap_or(rest.len());
    let rest = rest.get(start..).unwrap_or_default();
    let end = rest
        .iter()
        .position(|b| matches!(b, b' ' | b'\t' | b'\n' | 0))
        .unwrap_or(rest.len());
    let mut interp = rest.get(..end).unwrap_or_default().to_vec();
    if interp.last() == Some(&b'\r') {
        interp.pop();
        interp.extend_from_slice(b"^M");
    }
    Some(interp)
}

/// glibc の `execvp` が試すパスの並び(`/` を含む名前はそのまま)。
fn execvp_candidates(name: &[u8], path: &[u8]) -> Vec<Vec<u8>> {
    if name.contains(&b'/') {
        return vec![name.to_vec()];
    }
    let mut out = Vec::new();
    for element in path.split(|b| *b == b':') {
        let mut full = element.to_vec();
        if !full.is_empty() {
            full.push(b'/');
        }
        full.extend_from_slice(name);
        out.push(full);
    }
    out
}

/// 開いた fd と、その文の向き先。
struct Opened {
    fds: Vec<(RawFd, OwnedFd)>,
}

/// 起動の失敗(親がリダイレクトを開けない)。
pub struct RedirectFailed;

/// リダイレクトを旧版の順に開く。失敗したら、bash の文をその時の fd 2 へ書く。
fn open_redirects(
    shell: &mut Shell,
    launch: &Launch,
    fault: &mut dyn FnMut(&[u8]) -> Option<i32>,
) -> Result<Opened, RedirectFailed> {
    let mut opened = Opened { fds: Vec::new() };
    let mut order: Vec<(RawFd, Vec<u8>, os::Redirect)> = Vec::new();
    if let In::File(path) = &launch.stdin {
        order.push((0, path.clone(), os::Redirect::Read));
    }
    // 裏のサブシェル(`( git … >"$fifo" 2>/dev/null ) &`)は、子が FIFO を開いてから 2> を開く。親では開かない。
    let in_child = matches!(launch.stdout, Out::Fifo(_));
    for (fd, out) in [(1, &launch.stdout), (2, &launch.stderr)] {
        if in_child && fd == 2 {
            continue;
        }
        match out {
            Out::DevNull => order.push((fd, b"/dev/null".to_vec(), os::Redirect::Write)),
            Out::File(path) => order.push((fd, path.clone(), os::Redirect::Write)),
            Out::Inherit | Out::Capture | Out::Fifo(_) => {}
        }
    }
    for (fd, path, kind) in order {
        let result = match fault(&path) {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => os::open_redirect(&path, kind),
        };
        match result {
            Ok(file) => opened.fds.push((fd, file)),
            Err(error) => {
                let errno = error.raw_os_error().unwrap_or(os::errno::EIO);
                let mut text = prolog(launch.line);
                text.extend_from_slice(&path);
                text.extend_from_slice(b": ");
                text.extend_from_slice(super::strerror(errno).as_bytes());
                text.push(b'\n');
                // fd 2 を先に開いていれば、そこへ書く(bash の子の fd 2)。
                match opened.fds.iter().find(|(n, _)| *n == 2) {
                    Some((_, file)) => {
                        let _ = os::write_once(file.as_fd(), &text);
                    }
                    None => shell.raw_stderr_line(text.strip_suffix(b"\n").unwrap_or(&text)),
                }
                let _ = errno;
                return Err(RedirectFailed);
            }
        }
    }
    Ok(opened)
}

/// 起動して待つ。`trapped` は、親が処理を置いた信号(子で既定へ戻す)。
pub fn run(
    shell: &mut Shell,
    runner: &mut Runner,
    vars: &mut Vars,
    launch: &Launch,
    fault: &mut dyn FnMut(&[u8]) -> Option<i32>,
    fork_point: &str,
) -> Done {
    let opened = match open_redirects(shell, launch, fault) {
        Ok(opened) => opened,
        Err(_) => {
            return Done {
                status: 1,
                ..Done::default()
            };
        }
    };
    let in_subshell = matches!(
        launch.form,
        Form::Substitution | Form::Subshell | Form::EnvClear { .. }
    ) || matches!(
        launch.form,
        Form::EnvUnset {
            in_subshell: true,
            ..
        }
    );
    // 探す(env を通す起動は env の場所だけを `_` のために探す)。
    let (program, underscore, env_path) = match &launch.form {
        Form::EnvUnset { .. } => {
            let env = runner.search(b"env", in_subshell);
            (None, env, true)
        }
        Form::EnvClear { .. } => (None, None, true),
        _ => {
            let found = runner.search(launch.program, in_subshell);
            (found.clone(), found, false)
        }
    };
    let subshell = match &launch.form {
        Form::Substitution | Form::Subshell => true,
        Form::EnvUnset { in_subshell, .. } => *in_subshell,
        Form::EnvClear { .. } => matches!(launch.stdout, Out::Fifo(_)),
        Form::Foreground => false,
    };
    // 裏のサブシェル(FIFO へ書く起動)は、親の export の配列を作り直さない。
    let background = matches!(launch.stdout, Out::Fifo(_));
    let fork_line = if launch.fork_line != 0 {
        launch.fork_line
    } else {
        launch.line
    };
    let exported = vars.child(fork_line, background, !launch.temp.is_empty());
    let environment = runner.environment(
        vars,
        exported,
        &launch.form,
        underscore.as_deref(),
        &launch.temp,
    );
    let mut argv: Vec<CString> = vec![cstring(launch.program)];
    argv.extend(launch.args.iter().map(|a| cstring(a)));
    let env: Vec<CString> = environment.iter().map(|e| cstring(e)).collect();
    let mut fds: Vec<os::ChildFd> = Vec::new();
    let mut capture: Option<(OwnedFd, OwnedFd)> = None;
    if matches!(launch.stdout, Out::Capture) {
        match os::pipe_cloexec() {
            Ok(pair) => capture = Some(pair),
            Err(_) => {
                return Done {
                    status: 1,
                    ..Done::default()
                };
            }
        }
    }
    // stdin・stdout・stderr の順に割り当てる(bash のリダイレクトの順)。
    for (fd, file) in &opened.fds {
        if *fd == 0 {
            fds.push(os::ChildFd::Dup {
                from: file.as_raw_fd(),
                to: 0,
            });
        }
    }
    if let Some((_, write)) = &capture {
        fds.push(os::ChildFd::Dup {
            from: write.as_raw_fd(),
            to: 1,
        });
    }
    if let Out::Fifo(path) = &launch.stdout {
        fds.push(os::ChildFd::Open {
            path: cstring(path),
            flags: libc_wronly_creat_trunc(),
            mode: 0o666,
            to: 1,
            failure: redirect_texts(launch.line, path),
        });
        // 2>/dev/null・2>file は FIFO の後に子が開く。開けなければ子は文を書いて 1 で終わり、FIFO を閉じる
        // (読み口は EOF。旧版の bounded_config_stdout は書き手の終了値 1 を返す)。
        let stderr_path = match &launch.stderr {
            Out::DevNull => Some(b"/dev/null".to_vec()),
            Out::File(p) => Some(p.clone()),
            _ => None,
        };
        if let Some(p) = stderr_path {
            match fault(&p) {
                Some(errno) => {
                    let mut text = prolog(launch.line);
                    text.extend_from_slice(&p);
                    text.extend_from_slice(b": ");
                    text.extend_from_slice(super::strerror(errno).as_bytes());
                    text.push(b'\n');
                    fds.push(os::ChildFd::Fail { text });
                }
                None => fds.push(os::ChildFd::Open {
                    path: cstring(&p),
                    flags: libc_wronly_creat_trunc(),
                    mode: 0o666,
                    to: 2,
                    failure: redirect_texts(launch.line, &p),
                }),
            }
        }
    }
    for (fd, file) in &opened.fds {
        if *fd != 0 {
            fds.push(os::ChildFd::Dup {
                from: file.as_raw_fd(),
                to: *fd,
            });
        }
    }
    for (to, from, position) in &launch.extra {
        if let Some(borrowed) = os::borrow_fd(*from) {
            let _ = os::seek_to(borrowed, *position);
        }
        fds.push(os::ChildFd::Dup {
            from: *from,
            to: *to,
        });
    }
    let mut not_found = prolog(fork_line);
    not_found.extend_from_slice(launch.program);
    not_found.extend_from_slice(b": command not found\n");
    let reset: Vec<i32> = shell.handled_signals();
    let mut spawn: Box<dyn FnMut() -> std::io::Result<i32>> = if env_path {
        // env の execvp: PATH の候補を順に試す(子の中)。
        let path_value = execvp_path(&launch.form, runner.path_exported, &runner.path_value);
        let candidates: Vec<CString> = execvp_candidates(launch.program, &path_value)
            .iter()
            .map(|c| cstring(c))
            .collect();
        let spec = os::ExecvpSpec {
            argv,
            env,
            fds,
            candidates,
            reset,
        };
        Box::new(move || os::spawn_execvp(&spec))
    } else {
        let (exec_failure, exec_other) = match &program {
            Some(found) => exec_failures(fork_line, found),
            None => (Vec::new(), (Vec::new(), 127)),
        };
        let spec = os::ChildSpec {
            program: program.as_deref().map(cstring),
            argv,
            env,
            fds,
            exec_failure,
            exec_other,
            not_found,
            reset,
        };
        Box::new(move || os::spawn_child(&spec))
    };
    // 前景の `guard_git` は関数なので、bash の fork の文は、関数のリダイレクトの先へ入る。
    let redirected = launch.guarded()
        && !matches!(
            launch.form,
            Form::EnvUnset {
                in_subshell: true,
                ..
            }
        );
    let messages = redirected.then_some(&launch.stderr);
    let pid = make_child(shell, fork_point, messages, &mut spawn);
    drop(spawn);
    drop(opened);
    let pid = match pid {
        Ok(pid) => pid,
        Err(errno) => {
            return Done {
                status: FORK_FAILED,
                fork_failed: Some(errno),
                ..Done::default()
            };
        }
    };
    runner.last_pid = Some(pid);
    if matches!(launch.form, Form::Subshell) || matches!(launch.stdout, Out::Fifo(_)) {
        return Done {
            status: 0,
            stdout: Vec::new(),
            pid: Some(pid),
            killed: None,
            fork_failed: None,
        };
    }
    let mut stdout = Vec::new();
    let mut stopped = false;
    if let Some((read, write)) = capture {
        drop(write);
        let mut buffer = vec![0u8; 65536];
        let mut stop = launch.deadline.map(|end| Stop { end, sent: 0 });
        loop {
            if let Some(stop) = stop.as_mut()
                && !stop.wait(read.as_fd(), pid)
            {
                break;
            }
            match os::read_once(read.as_fd(), &mut buffer) {
                Ok(0) => break,
                Ok(n) => stdout.extend_from_slice(buffer.get(..n).unwrap_or_default()),
                Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => continue,
                Err(_) => break,
            }
        }
        stopped = stop.is_some_and(|stop| stop.sent > 0);
    }
    let (mut status, mut killed) = wait_foreground(pid);
    if stopped {
        (status, killed) = (124, None);
    }
    if !launch.temp.is_empty() && !subshell {
        if launch.guarded() {
            // 関数の一時の代入は、関数を出るときに消える(次の fork で作り直す)。
            vars.mark();
        } else if launch.restore_line != 0 {
            vars.remake_at(launch.restore_line);
        }
    }
    Done {
        status,
        stdout,
        pid: None,
        killed,
        fork_failed: None,
    }
}

/// 上限の時刻を過ぎた子の止め方(`timeout -k 1`: SIGTERM の 1 秒後に SIGKILL)。
struct Stop {
    end: std::time::Instant,
    sent: u8,
}

impl Stop {
    /// 読めるようになるまで待つ。子を止め切ったら偽。
    fn wait(&mut self, fd: std::os::fd::BorrowedFd<'_>, pid: i32) -> bool {
        use dev_workflow_platform::runner_process::wait_readable;
        loop {
            let now = std::time::Instant::now();
            if self.end > now {
                if wait_readable(fd, self.end - now) {
                    return true;
                }
                continue;
            }
            let signal = match self.sent {
                0 => os::SIGTERM,
                1 => os::SIGKILL,
                _ => return false,
            };
            self.sent += 1;
            self.end = now + std::time::Duration::from_secs(1);
            let _ = os::send_signal(pid, signal);
        }
    }
}

/// `fork` の失敗の後の bash の終了値(基準の容器で測った)。
pub const FORK_FAILED: i32 = 254;

/// bash の `make_child`: `EAGAIN` なら `fork: retry: <文>` を出し、1・2・4・8 秒待って 4 回まで試し直す(待ちの間に
/// 罠の信号を受けたら、試し直さない)。それでも失敗すれば `fork: <文>` を出して errno を返す。
fn make_child(
    shell: &mut Shell,
    point: &str,
    messages: Option<&Out>,
    spawn: &mut dyn FnMut() -> std::io::Result<i32>,
) -> Result<i32, i32> {
    let mut wait = 1u64;
    loop {
        let result = match super::take::fault(shell, point) {
            Some(errno) => Err(std::io::Error::from_raw_os_error(errno)),
            None => spawn(),
        };
        let errno = match result {
            Ok(pid) => return Ok(pid),
            Err(error) => error.raw_os_error().unwrap_or(os::errno::EIO),
        };
        if errno == os::errno::EAGAIN && wait < 16 {
            fork_message(shell, messages, "fork: retry: ", errno);
            if pause(shell, wait) {
                wait *= 2;
                continue;
            }
        }
        fork_message(shell, messages, "fork: ", errno);
        return Err(errno);
    }
}

/// bash の `sys_error`(行の番号を付けない形)。`messages` は、関数のリダイレクトの先。
fn fork_message(shell: &mut Shell, messages: Option<&Out>, head: &str, errno: i32) {
    let mut text = SCRIPT_NAME.to_vec();
    text.extend_from_slice(b": ");
    text.extend_from_slice(head.as_bytes());
    text.extend_from_slice(super::strerror(errno).as_bytes());
    match messages {
        Some(Out::DevNull) => {}
        Some(Out::File(path)) => {
            text.push(b'\n');
            if let Ok(file) = os::open_redirect(path, os::Redirect::Append) {
                let _ = os::write_once(std::os::fd::AsFd::as_fd(&file), &text);
            }
        }
        _ => shell.raw_stderr_line(&text),
    }
}

/// `sleep(<秒>)`。罠の信号を受けたら途中で戻り、偽を返す。
fn pause(shell: &Shell, seconds: u64) -> bool {
    let end = std::time::Instant::now() + std::time::Duration::from_secs(seconds);
    while std::time::Instant::now() < end {
        if shell.trap_waiting() {
            return false;
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    true
}

/// env の `execvp` が探す場所。`env -i … git` は書いた `PATH`。`env -u … git` は、bash が受け継いだ `PATH` だけを
/// 子へ渡す。受け継いでいなければ env の環境に `PATH` が無く、`execvp` は libc の既定の場所で探す(Linux の glibc は
/// confstr の `_CS_PATH` = `/bin:/usr/bin`。基準の容器で測った)。Mac の libc の既定は確かめていないので、bash の
/// `PATH` の値で探す。
fn execvp_path(form: &Form, exported: bool, bash_path: &[u8]) -> Vec<u8> {
    match form {
        Form::EnvClear { set } => set
            .iter()
            .find(|(n, _)| *n == "PATH")
            .map(|(_, v)| v.clone())
            .unwrap_or_default(),
        _ if !exported && cfg!(target_os = "linux") => b"/bin:/usr/bin".to_vec(),
        _ => bash_path.to_vec(),
    }
}

fn libc_wronly_creat_trunc() -> i32 {
    os::open_flags_write_truncate()
}

/// 前景の待ち(罠の信号の `EINTR` では待ち直し、子が終わってから戻る)。bash の `$?` と、信号で終わったときの
/// 終わり方を返す(core の印が要るので、`implement_agent` の OS の操作を使う)。
pub fn wait_foreground(pid: i32) -> (i32, Option<Killed>) {
    use dev_workflow_platform::implement_agent::{ChildStatus, wait_once};
    loop {
        match wait_once(pid) {
            Ok(ChildStatus::Exited(code)) => return (code, None),
            Ok(ChildStatus::Signaled(signal, core)) => {
                return (128 + signal, Some(Killed { pid, signal, core }));
            }
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => continue,
            // 回収できない子(`ECHILD`)は、bash と同じく終了値 127。
            Err(_) => return (127, None),
        }
    }
}

/// 組み込みの `wait <pid>` の待ち(罠の信号の `EINTR` では、子を待たずにすぐ戻る)。
pub fn wait_builtin(shell: &Shell, pid: i32) -> Option<(i32, Option<Killed>)> {
    use dev_workflow_platform::implement_agent::{ChildStatus, wait_once};
    loop {
        match wait_once(pid) {
            Ok(ChildStatus::Exited(code)) => return Some((code, None)),
            Ok(ChildStatus::Signaled(signal, core)) => {
                return Some((128 + signal, Some(Killed { pid, signal, core })));
            }
            Err(error) if error.raw_os_error() == Some(os::errno::EINTR) => {
                if shell.trap_waiting() {
                    return None;
                }
            }
            Err(_) => return Some((127, None)),
        }
    }
}

/// `capture_path`: stdout の末尾の改行を 1 個だけ落とす。
pub fn strip_one_newline(mut data: Vec<u8>) -> Vec<u8> {
    if data.last() == Some(&b'\n') {
        data.pop();
    }
    data
}

/// bash のコマンド置換は NUL を落とす。落とした物と、NUL があったかを返す。
pub fn drop_nul(data: &[u8]) -> (Vec<u8>, bool) {
    let out: Vec<u8> = data.iter().copied().filter(|b| *b != 0).collect();
    let had_nul = out.len() != data.len();
    (out, had_nul)
}

/// コマンド置換の加工: NUL を落とし(落としたら警告の文を返す)、末尾の改行を全部落とす。
pub fn substitution(data: &[u8]) -> (Vec<u8>, bool) {
    let (mut out, had_nul) = drop_nul(data);
    while out.last() == Some(&b'\n') {
        out.pop();
    }
    (out, had_nul)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn substitution_strips_all_trailing_newlines_and_nul() {
        assert_eq!(substitution(b"a\n\n"), (b"a".to_vec(), false));
        assert_eq!(substitution(b"a\0b\n"), (b"ab".to_vec(), true));
        assert_eq!(strip_one_newline(b"a\n\n".to_vec()), b"a\n".to_vec());
    }

    #[test]
    fn execvp_path_follows_the_form_and_the_inherited_path() {
        let unset = Form::EnvUnset {
            unset: vec!["GIT_OBJECT_DIRECTORY"],
            set: Vec::new(),
            in_subshell: false,
            pairs: None,
        };
        let clear = |set| Form::EnvClear { set };
        // 受け継いだ PATH は、そのまま使う。
        assert_eq!(execvp_path(&unset, true, b"/a:/b"), b"/a:/b".to_vec());
        // 受け継いでいなければ、Linux は glibc の既定(bash の既定の PATH ではない)。
        let want: &[u8] = if cfg!(target_os = "linux") {
            b"/bin:/usr/bin"
        } else {
            paths::DEFAULT_PATH
        };
        assert_eq!(execvp_path(&unset, false, paths::DEFAULT_PATH), want);
        assert_ne!(paths::DEFAULT_PATH, b"/bin:/usr/bin");
        // env -i は、書いた PATH だけを見る。
        assert_eq!(
            execvp_path(&clear(vec![("PATH", b"/c".to_vec())]), false, b"/a"),
            b"/c".to_vec()
        );
        assert_eq!(execvp_path(&clear(Vec::new()), true, b"/a"), b"".to_vec());
    }

    #[test]
    fn execvp_tries_every_path_element_in_order() {
        assert_eq!(
            execvp_candidates(b"git", b"/a::/b"),
            vec![b"/a/git".to_vec(), b"git".to_vec(), b"/b/git".to_vec()]
        );
        assert_eq!(execvp_candidates(b"./x", b"/a"), vec![b"./x".to_vec()]);
    }

    #[test]
    fn shebang_reads_the_interpreter() {
        assert_eq!(shebang(b"#!/bin/sh -e\n"), Some(b"/bin/sh".to_vec()));
        assert_eq!(shebang(b"#! /x\r\n"), Some(b"/x^M".to_vec()));
        assert_eq!(shebang(b"ab"), None);
    }
}
