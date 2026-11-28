//! 旧版の `gh`(:96-123)と `permission`(:136-144)の写し。
//!
//! - gh には、旧版の `os.environ` を写した辞書に `GH_PROMPT_DISABLED=1`・`GH_PAGER=cat` を足したものを渡す
//!   (あれば同じ位置で置き換え、無ければ末尾に足す)。実行ファイルは、その辞書の `PATH` で探す。
//! - 標準入力は、本文が無ければ `/dev/null`、あれば本文のパイプ(単位 5 の `update`・`create`)。
//! - 時間の上限は [`Limits::gh`](製品は 60 秒)。gh の標準エラーは出さない。
//!
//! [`Limits::gh`]: super::Limits
use super::errors::PyError;
use super::pyjson::{self, get};
use super::r4a::json::PyJson;
use super::subprocess::{self as sp, Call, Env, Kind, Timeout};
use super::traceback::{Frame, Raised, frames as f};
use super::values::{self, PyStr};
use dev_workflow_platform::issue_body::PythonEnviron;
use std::time::Duration;

const ENOENT: i32 = 2;

/// 旧 `gh` の呼び方(旧版の `*args` の先頭で決まる)。
pub enum Target<'a> {
    /// `("repo", "view", …)`: `gh repo view <repo> …`。
    RepoView(&'a [&'a [u8]]),
    /// `("issue", …)`: `gh issue … -R <repo>`。
    Issue(&'a [Vec<u8>]),
    /// `("api", …)`: `gh api … --hostname <host>`。引数は Python の文字列(`fetch` のカーソルを含む)で、起動の前に
    /// 順に surrogateescape で符号化する(旧 `_posixsubprocess.fork_exec` の `PyUnicode_FSConverter`。
    /// 符号化できなければ `UnicodeEncodeError`、NUL があれば `ValueError: embedded null byte`)。
    Api(&'a [PyStr]),
}

/// 旧 `gh(repo, *args, body=body)`。`outer` は `gh` を呼んだ段まで(`<module>` から)。成功すれば標準出力。
pub fn gh(
    repo: &[u8],
    target: Target<'_>,
    body: Option<&[u8]>,
    limit: Duration,
    outer: &[Frame],
) -> Result<Vec<u8>, PyError> {
    let mut env = PythonEnviron::from_process();
    env.insert(b"GH_PROMPT_DISABLED", b"1");
    env.insert(b"GH_PAGER", b"cat");
    let with = |more: &[Frame]| [outer, more].concat();
    let mut command = vec![b"gh".to_vec()];
    match target {
        Target::RepoView(rest) => {
            command.extend([b"repo".to_vec(), b"view".to_vec(), repo.to_vec()]);
            command.extend(rest.iter().map(|arg| arg.to_vec()));
        }
        Target::Issue(args) => {
            command.extend(args.iter().cloned());
            command.extend([b"-R".to_vec(), repo.to_vec()]);
        }
        Target::Api(args) => {
            let spawn = || {
                with(&[
                    f::GH_RUN,
                    f::SUBPROCESS_RUN_POPEN,
                    f::POPEN_EXECUTE,
                    f::EXECUTE_FORK,
                ])
            };
            for arg in args {
                let bytes = super::r4a::chars::to_os_bytes(arg).map_err(|error| {
                    PyError::unicode(
                        spawn(),
                        super::errors::utf8_encode_error(arg, error.start, error.end),
                    )
                })?;
                if bytes.contains(&0) {
                    return Err(PyError::uncaught(Raised::single(
                        spawn(),
                        super::traceback::Exception::new("ValueError", "embedded null byte"),
                    )));
                }
                command.push(bytes);
            }
            let host = repo.split(|byte| *byte == b'/').next().unwrap_or_default();
            command.extend([b"--hostname".to_vec(), host.to_vec()]);
        }
    }
    let env = Env::Mapping(env);
    let call = Call {
        args: &command,
        env: &env,
        input: body,
        timeout: Some(Timeout { limit }),
    };
    let done = match sp::run(&call) {
        Ok(done) => done,
        Err(failure) => {
            let cause = || {
                Raised::single(
                    [&[f::GH_RUN][..], &failure.below].concat(),
                    failure.exception.clone(),
                )
            };
            let (site, message) = match failure.kind {
                Kind::Os(ENOENT) => (
                    f::GH_NOT_FOUND,
                    "gh が見つからない。GitHub CLI を導入し、gh auth login で認証してください",
                ),
                Kind::Timeout => (
                    f::GH_TIMEOUT,
                    "gh が時間切れ。書込の有無を確認し、自動で再実行しないでください",
                ),
                Kind::Os(_) => (
                    f::GH_OS,
                    "gh を起動できない。GitHub CLI の導入を確認してください",
                ),
                // ValueError・KeyboardInterrupt は gh も main も捕まえない(text=False なので復号はしない)。
                Kind::Value | Kind::Interrupt | Kind::Unicode => {
                    return Err(PyError::uncaught(Raised::single(
                        with(&[&[f::GH_RUN][..], &failure.below].concat()),
                        failure.exception,
                    )));
                }
            };
            return Err(PyError::issue_from(cause(), with(&[site]), message));
        }
    };
    if done.returncode != 0 {
        // 外部のエラー本文は機密を含みうるため、そのまま出さない。
        let reason = if done.returncode == 4 {
            "認証が必要".to_owned()
        } else {
            format!("終了コード {}", done.returncode)
        };
        return Err(PyError::issue(
            with(&[f::GH_FAILED]),
            &format!("gh が失敗した({reason})。gh auth login の認証と対象の権限を確認してください"),
        ));
    }
    Ok(done.stdout)
}

/// REPO に合った値(ASCII の字だけ)のバイト列。ASCII でない字があれば(届かない)、確かめの文の誤りにする。
pub fn ascii_bytes(repo: &[u32], outer: &[Frame]) -> Result<Vec<u8>, PyError> {
    repo.iter()
        .map(|&code| u8::try_from(code).ok().filter(u8::is_ascii))
        .collect::<Option<Vec<u8>>>()
        .ok_or_else(|| {
            PyError::issue(
                [outer, &[f::RESOLVE_NOT_UNIQUE]].concat(),
                "origin のリポジトリを一意に確定できない。origin の設定を確認してください",
            )
        })
}

/// `permission` の結果(`{"repo": …, "isPrivate": …, "viewerPermission": …}`)。
pub struct Permission {
    pub repo: PyStr,
    pub is_private: bool,
    pub viewer_permission: PyStr,
}

impl Permission {
    pub fn to_json(&self) -> PyJson {
        PyJson::Object(vec![
            (values::from_str("repo"), PyJson::String(self.repo.clone())),
            (values::from_str("isPrivate"), PyJson::Bool(self.is_private)),
            (
                values::from_str("viewerPermission"),
                PyJson::String(self.viewer_permission.clone()),
            ),
        ])
    }
}

/// 旧 `permission(repo)`。`outer` は `permission` を呼んだ段まで。`depth` は、その場所で `json.loads` が
/// 通る入れ子の段の数(設計の「維持する動作」4 の表)。
pub fn permission(
    repo: &PyStr,
    limit: Duration,
    outer: &[Frame],
    depth: usize,
    int_max_digits: u64,
) -> Result<Permission, PyError> {
    let site = [outer, &[f::PERMISSION_GH]].concat();
    let repo_bytes = ascii_bytes(repo, &site)?;
    let raw = gh(
        &repo_bytes,
        Target::RepoView(&[b"--json", b"name,isPrivate,viewerPermission"]),
        None,
        limit,
        &site,
    )?;
    let result = pyjson::json_object(&raw, &site, depth, int_max_digits)?;
    let name = repo
        .rsplit(|code| *code == u32::from(b'/'))
        .next()
        .unwrap_or_default();
    let fail = || {
        PyError::issue(
            [outer, &[f::PERMISSION_RAISE]].concat(),
            "対象の書込権限を確認できない。WRITE・MAINTAIN・ADMIN の権限が必要",
        )
    };
    let Some(PyJson::String(found)) = get(&result, "name") else {
        return Err(fail());
    };
    // `result["name"].lower() != repo.rsplit("/", 1)[1].lower()`(repo の名前は ASCII)。
    if values::lower_for_ascii(found) != values::lower_for_ascii(name) {
        return Err(fail());
    }
    let Some(PyJson::Bool(is_private)) = get(&result, "isPrivate") else {
        return Err(fail());
    };
    let Some(PyJson::String(viewer)) = get(&result, "viewerPermission") else {
        return Err(fail());
    };
    if !["WRITE", "MAINTAIN", "ADMIN"]
        .iter()
        .any(|item| values::from_str(item) == *viewer)
    {
        return Err(fail());
    }
    Ok(Permission {
        repo: repo.clone(),
        is_private: *is_private,
        viewer_permission: viewer.clone(),
    })
}
