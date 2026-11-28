//! 旧版の `resolve_repo`(:82-93)と、旧 `ship-task/scripts/origin-repo.py` の `judge`(:192-225)の写し。
//!
//! - 手順・正規表現の形・`ssh -G` の設定の読み方は旧 `origin-repo.py` と同じ順で写す(R4B の Rust は、子の起動が
//!   Python と違い、`judge` も非公開なので使わない。設計の「維持する動作」8)。子の起動は [`super::subprocess`]。
//! - 旧版の `resolve_repo` が使うのは `judge` の結果の `repo` だけなので、`reason` などの値は作らない(子を起動する
//!   順と、どこで判定を終えるかは旧版と同じ)。
//! - git と `ssh -G` は `env=None`(今の環境をそのまま渡す)。git は時間の上限なし、`ssh -G` は [`Limits::ssh`]。
//! - git の出力の復号の失敗(`UnicodeDecodeError`)は `GitFailed` にならず、`main` が捕まえる。
//!
//! [`Limits::ssh`]: super::Limits
use super::args::Value;
use super::errors::PyError;
use super::subprocess::{self as sp, Call, Env, Kind, Timeout};
use super::traceback::{Exception, Frame, Raised, frames as f};
use super::values::{self, PyStr};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;

/// 旧 `SAFE_GIT`(:26-29)。
const SAFE_GIT: [&str; 24] = [
    "--no-pager",
    "--no-replace-objects",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.ignoreCase=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.ignoreStat=false",
    "-c",
    "commit.gpgSign=false",
    "-c",
    "push.gpgSign=false",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.clean=",
    "-c",
    "filter.lfs.process=",
    "-c",
    "filter.lfs.required=false",
];

const GIT_FAILED: &str = "issue_origin_repo.GitFailed";

/// `judge` の中の例外。
enum JudgeError {
    /// `GitFailed`(連鎖の最後の段は `<module>` から)。
    GitFailed(Raised),
    /// `GitFailed` でない例外(`main` が捕まえるか、捕まえない)。
    Py(PyError),
}

impl From<PyError> for JudgeError {
    fn from(error: PyError) -> Self {
        Self::Py(error)
    }
}

/// 連鎖の最後の段の段を、捕まえた段 `frame` から並べる。
fn caught_at(mut chain: Raised, frame: &Frame) -> Raised {
    if let Some(last) = chain.0.last_mut()
        && let Some(at) = last.frames.iter().position(|item| item == frame)
    {
        last.frames.drain(..at);
    }
    chain
}

fn ascii(text: &str) -> PyStr {
    values::from_str(text)
}

fn bytes(text: &[u32]) -> Vec<u8> {
    // 旧版の引数の os.fsencode(surrogateescape)。git の出力は厳密に復号したので surrogate を含まない。
    super::r4a::chars::to_os_bytes(text).unwrap_or_default()
}

/// 旧 `judge` の作業(`--dir` の字面と、`judge` を呼んだ段までの段)。
struct Judge<'a> {
    directory: &'a [u8],
    outer: Vec<Frame>,
    ssh: Timeout,
}

impl Judge<'_> {
    fn stack(&self, more: &[Frame]) -> Vec<Frame> {
        [&self.outer[..], more].concat()
    }

    /// 旧 `git`(:36-46)。`stack` は `git` を呼んだ段まで。
    fn git(&self, stack: &[Frame], args: &[Vec<u8>]) -> Result<sp::Done<PyStr>, JudgeError> {
        let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), self.directory.to_vec()];
        argv.extend(SAFE_GIT.iter().map(|item| item.as_bytes().to_vec()));
        argv.extend(args.iter().cloned());
        let call = Call {
            args: &argv,
            env: &Env::Inherit,
            input: None,
            timeout: None,
        };
        let failure = match sp::run_text(&call) {
            Ok(done) => return Ok(done),
            Err(failure) => failure,
        };
        let frames = |more: &[Frame]| [stack, &[f::GIT_RUN], more].concat();
        Err(match failure.kind {
            // except OSError as exc: raise GitFailed(f"git を起動できない: {exc}") from exc
            Kind::Os(_) => {
                let message = format!("git を起動できない: {}", failure.exception.value);
                let cause = Raised::single(
                    [&[f::GIT_RUN][..], &failure.below].concat(),
                    failure.exception,
                );
                JudgeError::GitFailed(cause.caused(
                    [stack, &[f::GIT_RAISE]].concat(),
                    Exception::new(GIT_FAILED, message),
                ))
            }
            Kind::Unicode => {
                JudgeError::Py(PyError::unicode(frames(&failure.below), failure.exception))
            }
            Kind::Value | Kind::Interrupt | Kind::Timeout => JudgeError::Py(PyError::uncaught(
                Raised::single(frames(&failure.below), failure.exception),
            )),
        })
    }

    /// 旧 `lines`(:49-53)。
    fn lines(&self, stack: &[Frame], args: &[&str]) -> Result<Vec<PyStr>, JudgeError> {
        let argv: Vec<Vec<u8>> = args.iter().map(|arg| arg.as_bytes().to_vec()).collect();
        let done = self.git(&[stack, &[f::LINES_GIT]].concat(), &argv)?;
        if done.returncode != 0 {
            return Err(JudgeError::GitFailed(Raised::single(
                [stack, &[f::LINES_RAISE]].concat(),
                Exception::new(
                    GIT_FAILED,
                    format!("git {} が失敗した(終了コード {})", args[0], done.returncode),
                ),
            )));
        }
        Ok(values::splitlines(&done.stdout, false)
            .into_iter()
            .filter(|line| !line.is_empty())
            .map(<[u32]>::to_vec)
            .collect())
    }

    /// 旧 `config_value`(:56-63)。
    fn config_value(&self, stack: &[Frame], args: &[Vec<u8>]) -> Result<PyStr, JudgeError> {
        let mut argv = vec![b"config".to_vec()];
        argv.extend(args.iter().cloned());
        let done = self.git(&[stack, &[f::CONFIG_GIT]].concat(), &argv)?;
        if done.returncode == 1 {
            return Ok(Vec::new());
        }
        if done.returncode != 0 {
            return Err(JudgeError::GitFailed(Raised::single(
                [stack, &[f::CONFIG_RAISE]].concat(),
                Exception::new(
                    GIT_FAILED,
                    format!("git config が失敗した(終了コード {})", done.returncode),
                ),
            )));
        }
        Ok(values::strip(&done.stdout).to_vec())
    }

    /// 旧 `ssh_overridden`(:160-163)。
    fn ssh_overridden(&self, stack: &[Frame]) -> Result<bool, JudgeError> {
        let environ = sp_environ();
        let set = |name: &[u8]| environ.get(name).is_some_and(|value| !value.is_empty());
        if set(b"GIT_SSH_COMMAND") || set(b"GIT_SSH") {
            return Ok(true);
        }
        let args = [b"--get".to_vec(), b"core.sshCommand".to_vec()];
        Ok(!self
            .config_value(&[stack, &[f::SSH_OVERRIDDEN_CONFIG]].concat(), &args)?
            .is_empty())
    }

    /// 旧 `tls_verify_off`(:166-171)。
    fn tls_verify_off(&self, stack: &[Frame], url: &[u32]) -> Result<bool, JudgeError> {
        if sp_environ().get(b"GIT_SSL_NO_VERIFY").is_some() {
            return Ok(true);
        }
        let args = [
            b"--type=bool".to_vec(),
            b"--get-urlmatch".to_vec(),
            b"http.sslverify".to_vec(),
            bytes(url),
        ];
        Ok(self.config_value(&[stack, &[f::TLS_CONFIG]].concat(), &args)? == ascii("false"))
    }

    /// 旧 `ssh_is_github`(:100-157)。真偽だけを返す(理由は旧版の `resolve_repo` が使わない)。
    fn ssh_is_github(&self, stack: &[Frame]) -> Result<bool, JudgeError> {
        let argv = [
            b"ssh".to_vec(),
            b"-G".to_vec(),
            b"--".to_vec(),
            b"git@github.com".to_vec(),
        ];
        let call = Call {
            args: &argv,
            env: &Env::Inherit,
            input: None,
            timeout: Some(self.ssh),
        };
        let done = match sp::run_text(&call) {
            Ok(done) => done,
            // except TimeoutExpired / UnicodeError / OSError: 判定の理由になる。
            Err(failure) if matches!(failure.kind, Kind::Timeout | Kind::Unicode | Kind::Os(_)) => {
                return Ok(false);
            }
            Err(failure) => {
                return Err(JudgeError::Py(PyError::uncaught(Raised::single(
                    [stack, &[f::SSH_RUN], &failure.below].concat(),
                    failure.exception,
                ))));
            }
        };
        if done.returncode != 0 {
            return Ok(false);
        }
        Ok(ssh_settings_trusted(&done.stdout))
    }

    /// 旧 `trusted_repo`(:174-189)。
    fn trusted_repo(
        &self,
        stack: &[Frame],
        push: Option<&Parsed>,
        push_url: &[u32],
    ) -> Result<Option<PyStr>, JudgeError> {
        let Some(push) = push else {
            return Ok(None);
        };
        if push.form == Form::Https {
            if self.tls_verify_off(&[stack, &[f::TRUSTED_TLS]].concat(), push_url)? {
                return Ok(None);
            }
            return Ok(Some(push.value()));
        }
        if push.user.as_deref() != Some(&ascii("git")[..]) || push.host != ascii("github.com") {
            return Ok(None);
        }
        if self.ssh_overridden(&[stack, &[f::TRUSTED_OVERRIDDEN]].concat())? {
            return Ok(None);
        }
        if !self.ssh_is_github(&[stack, &[f::TRUSTED_SSH]].concat())? {
            return Ok(None);
        }
        Ok(Some(push.value()))
    }

    /// 旧 `judge`(:192-225)の `repo`。
    fn judge(&self) -> Result<Option<PyStr>, JudgeError> {
        let remotes = self.lines(&self.stack(&[f::JUDGE_REMOTE]), &["remote"])?;
        if !remotes.contains(&ascii("origin")) {
            return Ok(None);
        }
        let vcs = [b"--get".to_vec(), b"remote.origin.vcs".to_vec()];
        if !self
            .config_value(&self.stack(&[f::JUDGE_VCS]), &vcs)?
            .is_empty()
        {
            return Ok(None);
        }
        let fetch_urls = self.lines(
            &self.stack(&[f::JUDGE_FETCH_URLS]),
            &["remote", "get-url", "--all", "origin"],
        )?;
        let push_urls = self.lines(
            &self.stack(&[f::JUDGE_PUSH_URLS]),
            &["remote", "get-url", "--push", "--all", "origin"],
        )?;
        if fetch_urls.len() != 1 || push_urls.len() != 1 {
            return Ok(None);
        }
        let (fetch_url, push_url) = (&fetch_urls[0], &push_urls[0]);
        let (fetch, push) = (parse(fetch_url), parse(push_url));
        let same = match (&fetch, &push) {
            (Some(fetch), Some(push)) => fetch.comparable() == push.comparable(),
            _ => fetch_url == push_url,
        };
        if !same {
            return Ok(None);
        }
        self.trusted_repo(&self.stack(&[f::JUDGE_TRUSTED]), push.as_ref(), push_url)
    }
}

/// 旧版の `os.environ`(呼んだ時のプロセスの環境から作る)。
fn sp_environ() -> dev_workflow_platform::issue_body::PythonEnviron {
    dev_workflow_platform::issue_body::PythonEnviron::from_process()
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Form {
    Https,
    Ssh,
    Scp,
}

/// 旧 `parse` の結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Parsed {
    pub form: Form,
    pub user: Option<PyStr>,
    pub host: PyStr,
    pub owner: PyStr,
    pub repo: PyStr,
}

impl Parsed {
    /// 旧 `value`。
    fn value(&self) -> PyStr {
        let mut text = self.host.clone();
        text.push(u32::from(b'/'));
        text.extend(&self.owner);
        text.push(u32::from(b'/'));
        text.extend(&self.repo);
        text
    }

    /// 旧 `comparable`(github.com は ASCII の小文字。各部品は ASCII だけ)。
    fn comparable(&self) -> PyStr {
        let value = self.value();
        if self.host == ascii("github.com") {
            values::lower_for_ascii(&value)
        } else {
            value
        }
    }
}

fn is_host_char(code: u32) -> bool {
    matches!(code, 0x41..=0x5a | 0x61..=0x7a | 0x30..=0x39 | 0x2e | 0x2d)
}

fn is_part_char(code: u32) -> bool {
    is_host_char(code) || code == u32::from(b'_')
}

fn all_nonempty(text: &[u32], allowed: fn(u32) -> bool) -> bool {
    !text.is_empty() && text.iter().all(|&code| allowed(code))
}

const SLASH: u32 = 0x2f;
const AT: u32 = 0x40;
const COLON: u32 = 0x3a;

/// `(?:<利用者>@)?<HOST>` を `segment` 全体に当てる(`segment` に `@` があれば、最初の `@` までが利用者)。
/// `user_ok` は利用者の字の確かめ。合えば (利用者, HOST)。
fn user_host(segment: &[u32], user_ok: fn(&[u32]) -> bool) -> Option<(Option<PyStr>, PyStr)> {
    match segment.iter().position(|&code| code == AT) {
        Some(at) => {
            let (user, host) = (&segment[..at], &segment[at + 1..]);
            (!user.is_empty() && user_ok(user) && all_nonempty(host, is_host_char))
                .then(|| (Some(user.to_vec()), host.to_vec()))
        }
        None => all_nonempty(segment, is_host_char).then(|| (None, segment.to_vec())),
    }
}

/// `/<OWNER>/<REPO>` の後(`trailing` なら `/?`)が終わりまで合うか。合えば (OWNER, REPO)。
fn owner_repo(rest: &[u32], trailing: bool) -> Option<(PyStr, PyStr)> {
    let slash = rest.iter().position(|&code| code == SLASH)?;
    let (owner, mut repo) = (&rest[..slash], &rest[slash + 1..]);
    if trailing && repo.last() == Some(&SLASH) {
        repo = &repo[..repo.len() - 1];
    }
    (all_nonempty(owner, is_part_char) && all_nonempty(repo, is_part_char))
        .then(|| (owner.to_vec(), repo.to_vec()))
}

/// 旧 `HTTPS`・`SSH`・`SCP`(:23-25)を `re.match` で当てる。`$` の前の改行は、行に分けた値なので無い。
fn match_form(form: Form, url: &[u32]) -> Option<(Option<PyStr>, PyStr, PyStr, PyStr)> {
    let any_user = |_: &[u32]| true;
    let ssh_user = |user: &[u32]| !user.iter().any(|&code| code == SLASH || code == COLON);
    let prefix = match form {
        Form::Https => &b"https://"[..],
        Form::Ssh => b"ssh://",
        Form::Scp => b"",
    };
    let prefix: PyStr = prefix.iter().map(|&byte| u32::from(byte)).collect();
    let rest = url.strip_prefix(&prefix[..])?;
    let (separator, user_ok): (u32, fn(&[u32]) -> bool) = match form {
        // `[^@/]+@` は `/` の手前で探す(`/` は HOST の後にしか来ない)。
        Form::Https => (SLASH, any_user),
        Form::Ssh => (SLASH, ssh_user),
        Form::Scp => (COLON, ssh_user),
    };
    let end = rest.iter().position(|&code| code == separator)?;
    let (user, host) = user_host(&rest[..end], user_ok)?;
    let tail = &rest[end + 1..];
    let (owner, repo) = owner_repo(tail, form != Form::Scp)?;
    // HTTPS の利用者の部分は名前の無い組(`groupdict()` に "user" が無い)。
    let user = if form == Form::Https { None } else { user };
    Some((user, host, owner, repo))
}

/// 旧 `parse`(:70-86)。`strip_git` の後の REPO が空・`.`・`..` なら、ほかの形を試さずに `None`。
pub fn parse(url: &[u32]) -> Option<Parsed> {
    for form in [Form::Https, Form::Ssh, Form::Scp] {
        let Some((user, host, owner, repo)) = match_form(form, url) else {
            continue;
        };
        let git = ascii(".git");
        let repo = repo.strip_suffix(&git[..]).unwrap_or(&repo).to_vec();
        if repo.is_empty() || repo == ascii(".") || repo == ascii("..") {
            return None;
        }
        return Some(Parsed {
            form,
            user,
            host: values::lower_for_ascii(&host),
            owner,
            repo,
        });
    }
    None
}

/// `str.split(None, 1)`(前後の空白を除いた行)。
fn split_once_space(text: &[u32]) -> Vec<&[u32]> {
    let text = values::strip(text);
    if text.is_empty() {
        return Vec::new();
    }
    match text.iter().position(|&code| values::is_space(code)) {
        None => vec![text],
        Some(at) => {
            let rest = &text[at..];
            let skip = rest
                .iter()
                .position(|&code| !values::is_space(code))
                .unwrap_or(rest.len());
            vec![&text[..at], &rest[skip..]]
        }
    }
}

/// `str.split()`。
fn split_space(text: &[u32]) -> Vec<&[u32]> {
    text.split(|&code| values::is_space(code))
        .filter(|part| !part.is_empty())
        .collect()
}

/// 旧 `ssh_is_github` の `ssh -G` の出力の確かめ(:119-157)。
pub fn ssh_settings_trusted(stdout: &[u32]) -> bool {
    const CHECKED: [&str; 7] = [
        "hostname",
        "port",
        "stricthostkeychecking",
        "userknownhostsfile",
        "globalknownhostsfile",
        "nohostauthenticationforlocalhost",
        "hostkeyalias",
    ];
    let mut settings: Vec<(&str, PyStr)> = Vec::new();
    for line in values::splitlines(stdout, false) {
        let parts = split_once_space(line);
        if parts.is_empty() {
            continue;
        }
        let key = values::lower_for_ascii(parts[0]);
        let Some(name) = CHECKED.iter().find(|name| ascii(name) == key) else {
            continue;
        };
        if settings.iter().any(|(seen, _)| seen == name) {
            return false;
        }
        let value = if parts.len() == 2 {
            values::strip(parts[1]).to_vec()
        } else {
            Vec::new()
        };
        settings.push((name, value));
    }
    let get = |name: &str| {
        settings
            .iter()
            .find(|(seen, _)| *seen == name)
            .map(|(_, value)| value.clone())
    };
    if CHECKED[..6]
        .iter()
        .any(|name| get(name).is_none_or(|value| value.is_empty()))
    {
        return false;
    }
    let required = |name: &str| get(name).expect("確かめた");
    if required("hostname") != ascii("github.com") || required("port") != ascii("22") {
        return false;
    }
    let strict = values::lower_for_ascii(&required("stricthostkeychecking"));
    if !["yes", "true", "ask", "accept-new"]
        .iter()
        .any(|item| ascii(item) == strict)
    {
        return false;
    }
    if get("hostkeyalias").is_some_and(|alias| alias != ascii("github.com")) {
        return false;
    }
    let local = values::lower_for_ascii(&required("nohostauthenticationforlocalhost"));
    if local != ascii("no") && local != ascii("false") {
        return false;
    }
    let user_files = required("userknownhostsfile");
    let user_files = split_space(&user_files);
    if values::lower_for_ascii(user_files[0]) == ascii("none") {
        if user_files.len() != 1 {
            return false;
        }
    } else if strict == ascii("accept-new") {
        let first = user_files[0];
        if first.first() == Some(&SLASH) {
            let stripped = &first[first.iter().take_while(|&&code| code == SLASH).count()..];
            let mut path = b"/".to_vec();
            path.extend(bytes(stripped));
            if super::posix::normpath(&path) == b"/dev/null" {
                return false;
            }
        }
    }
    true
}

/// 旧版の `Path(directory).is_dir()`(`pathlib` の `is_dir`。無い・フォルダでない・`ELOOP` などは偽、
/// ほかの `OSError` は投げる)。
fn is_dir(raw: &[u8], outer: &[Frame]) -> Result<bool, PyError> {
    // pathlib の _IGNORED_ERROS: ENOENT・ENOTDIR・EBADF・ELOOP(ELOOP だけ Linux と Mac で番号が違う)。
    const ELOOP: i32 = if cfg!(target_os = "linux") { 40 } else { 62 };
    const IGNORED: [i32; 4] = [2, 20, 9, ELOOP];
    let path = super::path::PurePath::new(raw).to_bytes();
    match std::fs::metadata(OsStr::from_bytes(&path)) {
        Ok(metadata) => Ok(metadata.is_dir()),
        Err(error) => {
            let errno = error.raw_os_error().unwrap_or(0);
            if IGNORED.contains(&errno) {
                return Ok(false);
            }
            Err(PyError::os(
                [outer, &[f::RESOLVE_IS_DIR, f::PATH_IS_DIR, f::PATH_STAT]].concat(),
                errno,
                Some(&path),
            ))
        }
    }
}

/// 旧版の `resolve_repo(directory)`(:82-93)。`outer` は `resolve_repo` を呼んだ段まで(`<module>` から)。
pub fn resolve_repo(
    directory: &Value,
    outer: &[Frame],
    ssh: std::time::Duration,
) -> Result<PyStr, PyError> {
    let raw = match directory {
        Value::Text(raw) => raw.as_slice(),
        // `--dir=--` の値 `[]`: `Path([])` の TypeError(捕まえない)。
        _ => {
            return Err(PyError::uncaught(Raised::single(
                [
                    outer,
                    &[
                        f::RESOLVE_IS_DIR,
                        f::PATH_NEW,
                        f::PATH_FROM_PARTS,
                        f::PATH_PARSE_ARGS,
                    ],
                ]
                .concat(),
                Exception::new(
                    "TypeError",
                    "expected str, bytes or os.PathLike object, not list",
                ),
            )));
        }
    };
    if !is_dir(raw, outer)? {
        return Err(PyError::issue(
            [outer, &[f::RESOLVE_NOT_DIR]].concat(),
            "--dir がディレクトリでない",
        ));
    }
    let judge = Judge {
        directory: raw,
        outer: [outer, &[f::RESOLVE_JUDGE]].concat(),
        ssh: Timeout { limit: ssh },
    };
    let repo = match judge.judge() {
        Ok(repo) => repo,
        Err(JudgeError::GitFailed(chain)) => {
            return Err(PyError::issue_from(
                caught_at(chain, &f::RESOLVE_JUDGE),
                [outer, &[f::RESOLVE_GIT_FAILED]].concat(),
                "origin のリポジトリを調べられない",
            ));
        }
        Err(JudgeError::Py(error)) => return Err(error),
    };
    match repo {
        Some(repo) if values::is_repo(&repo) => Ok(repo),
        _ => Err(PyError::issue(
            [outer, &[f::RESOLVE_NOT_UNIQUE]].concat(),
            "origin のリポジトリを一意に確定できない。origin の設定を確認してください",
        )),
    }
}
