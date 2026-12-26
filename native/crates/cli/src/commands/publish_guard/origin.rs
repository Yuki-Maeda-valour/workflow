//! 確かめの子の origin の判定(旧 `origin-repo.py` :26-244)。
//!
//! 手順と文字列の照らし方は R4B(`commands/origin_repo/mod.rs`)の写し。R4B は子を std の `Command` で起動する
//! (mask を空にし、Python と違う PATH の探し方をし、SIGINT を捕まえない)ので、子の起動だけを `helper::launch`
//! (platform の `publish_guard::run`)に替えた。環境の読み(`GIT_SSL_NO_VERIFY`・`GIT_SSH_COMMAND`・`GIT_SSH`)も、
//! プロセスの環境ではなく、確かめの子の `os.environ` の写しから行う。R4B のファイルは変えない。
//! - git は上限なし(旧版の子の `subprocess.run` に `timeout` が無い)。`ssh -G` だけ上限(製品は 10 秒)。
//! - `ssh -G` の失敗(時間切れ・起動できない・終了値が 0 でない・出力を読めない・値が違う)は判定の `reason` にする
//!   (子の失敗にしない)。SIGINT は捕まえない(旧版の `except` は `TimeoutExpired`・`UnicodeError`・`OSError` だけ)。
use super::helper::{self, ChildLimits, Launch, Outcome};
use super::r4b_support as support;
use dev_workflow_platform::publish_guard as os;
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::collections::HashMap;
use std::ffi::OsString;
use std::os::unix::ffi::OsStrExt;

#[derive(Debug, PartialEq)]
struct Parsed {
    form: &'static str,
    user: Option<String>,
    host: String,
    owner: String,
    repo: String,
}

impl Parsed {
    fn value(&self) -> String {
        format!("{}/{}/{}", self.host, self.owner, self.repo)
    }

    fn comparable(&self) -> String {
        let value = self.value();
        if self.host == "github.com" {
            value.to_lowercase()
        } else {
            value
        }
    }
}

/// 旧版の `parse(url)`(HTTPS・SSH・SCP の 3 つの正規表現。R4B の写し)。
fn parse(url: &str) -> Option<Parsed> {
    // Pythonの$は末尾LFの直前にも一致する。スラッシュの省略条件は形ごとに保つ。
    let url = url.strip_suffix('\n').unwrap_or(url);
    let (form, authority, path) = if let Some(rest) = url.strip_prefix("https://") {
        let (host, path) = rest.split_once('/')?;
        ("https", host, path.strip_suffix('/').unwrap_or(path))
    } else if let Some(rest) = url.strip_prefix("ssh://") {
        let (host, path) = rest.split_once('/')?;
        ("ssh", host, path.strip_suffix('/').unwrap_or(path))
    } else {
        let (host, path) = url.split_once(':')?;
        ("scp", host, path)
    };
    let (user, host) = if let Some((user, host)) = authority.split_once('@') {
        if user.is_empty()
            || user.contains('@')
            || user.contains('/')
            || (form != "https" && user.contains(':'))
        {
            return None;
        }
        (Some(user.to_owned()), host)
    } else {
        (None, authority)
    };
    if host.is_empty()
        || !host
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b".-".contains(&c))
    {
        return None;
    }
    let (owner, repo) = path.split_once('/')?;
    let part = |s: &str| {
        !s.is_empty()
            && s.bytes()
                .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
    };
    if !part(owner) || !part(repo) {
        return None;
    }
    let repo = repo.strip_suffix(".git").unwrap_or(repo);
    if repo.is_empty() || matches!(repo, "." | "..") {
        return None;
    }
    Some(Parsed {
        form,
        user: if form == "https" { None } else { user },
        host: host.to_lowercase(),
        owner: owner.to_owned(),
        repo: repo.to_owned(),
    })
}

/// 子を止めるもの(旧版の子の `GitFailed` は終了 2、捕まえない `UnicodeDecodeError` は終了 1)。
enum Error {
    Git,
    Decode,
    Interrupted,
}

/// 旧版の子の `git(directory, *args)`(上限なし。出力は `text=True` で厳密な UTF-8)。
fn git(env: &PythonEnviron, directory: &[u8], args: &[&[u8]]) -> Result<(i32, String), Error> {
    let done =
        helper::launch(env, &helper::git_argv(directory, args), None).map_err(
            |error| match error {
                Launch::Interrupted => Error::Interrupted,
                // 起動の失敗と待つ間の OSError(旧版は GitFailed)。上限が無いので時間切れは起きない。
                Launch::Os | Launch::Timeout => Error::Git,
            },
        )?;
    let out = support::text(&done.stdout).map_err(|_| Error::Decode)?;
    let _err = support::text(&done.stderr).map_err(|_| Error::Decode)?;
    Ok((done.returncode, out))
}

fn lines(env: &PythonEnviron, directory: &[u8], args: &[&[u8]]) -> Result<Vec<String>, Error> {
    let (code, out) = git(env, directory, args)?;
    if code != 0 {
        return Err(Error::Git);
    }
    Ok(support::splitlines(&out)
        .into_iter()
        .map(str::to_owned)
        .collect())
}

fn config(env: &PythonEnviron, directory: &[u8], args: &[&[u8]]) -> Result<String, Error> {
    let args = [&[&b"config"[..]][..], args].concat();
    let (code, out) = git(env, directory, &args)?;
    if code == 1 {
        return Ok(String::new());
    }
    if code != 0 {
        return Err(Error::Git);
    }
    Ok(out.trim_matches(py_space).to_owned())
}

fn py_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

/// 旧版の子の `ssh_is_github()`。外の Err は SIGINT(子を終える)、内の Err は判定の `reason`。
fn ssh_settings(env: &PythonEnviron, limits: ChildLimits) -> Result<Result<(), String>, Error> {
    let argv: Vec<Vec<u8>> = ["ssh", "-G", "--", "git@github.com"]
        .iter()
        .map(|word| word.as_bytes().to_vec())
        .collect();
    let done: os::Completed = match helper::launch(env, &argv, Some(limits.ssh)) {
        Ok(done) => done,
        Err(Launch::Interrupted) => return Err(Error::Interrupted),
        Err(Launch::Timeout) => return Ok(Err("ssh -G が時間切れ".to_owned())),
        Err(Launch::Os) => return Ok(Err("ssh -G を起動できない".to_owned())),
    };
    let decoded =
        support::text(&done.stdout).and_then(|out| support::text(&done.stderr).map(|_| out));
    let Ok(out) = decoded else {
        return Ok(Err("ssh -G の出力を読めない".to_owned()));
    };
    if done.returncode != 0 {
        return Ok(Err(format!(
            "ssh -G が失敗した(終了コード {})",
            done.returncode
        )));
    }
    Ok(check_ssh(&out).map_err(str::to_owned))
}

/// 旧版の子の `ssh -G` の出力の照らし(R4B の写し)。
fn check_ssh(out: &str) -> Result<(), &'static str> {
    const CHECKED: &[&str] = &[
        "hostname",
        "port",
        "stricthostkeychecking",
        "userknownhostsfile",
        "globalknownhostsfile",
        "nohostauthenticationforlocalhost",
        "hostkeyalias",
    ];
    let mut settings = HashMap::new();
    for line in support::splitlines(out) {
        let line = line.trim_matches(py_space);
        let at = line.find(py_space).unwrap_or(line.len());
        let key = line[..at].to_lowercase();
        if !CHECKED.contains(&key.as_str()) {
            continue;
        }
        let value = line[at..].trim_matches(py_space).to_owned();
        if settings.insert(key, value).is_some() {
            return Err("ssh の判定に必要な設定が重複している");
        }
    }
    if CHECKED[..6]
        .iter()
        .any(|key| settings.get(*key).is_none_or(String::is_empty))
    {
        return Err("ssh の判定に必要な設定が欠落または空である");
    }
    if settings["hostname"] != "github.com" {
        return Err("ssh の設定で github.com の hostname が github.com でない");
    }
    if settings["port"] != "22" {
        return Err("ssh の設定で github.com の port が 22 でない");
    }
    let strict = settings["stricthostkeychecking"].to_lowercase();
    if !["yes", "true", "ask", "accept-new"].contains(&strict.as_str()) {
        return Err("ssh のホスト鍵検証を確認できない");
    }
    if settings
        .get("hostkeyalias")
        .is_some_and(|v| v != "github.com")
    {
        return Err("ssh のホスト鍵の照合名が github.com でない");
    }
    if !["no", "false"].contains(
        &settings["nohostauthenticationforlocalhost"]
            .to_lowercase()
            .as_str(),
    ) {
        return Err("ssh のローカル宛先のホスト鍵検証を確認できない");
    }
    let files = settings["userknownhostsfile"]
        .split(py_space)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>();
    if files[0].to_lowercase() == "none" {
        if files.len() != 1 {
            return Err("ssh のユーザー保存先を確認できない");
        }
    } else if strict == "accept-new" && files[0].starts_with('/') {
        let mut parts = Vec::new();
        for p in files[0].split('/') {
            match p {
                "" | "." => (),
                ".." => {
                    parts.pop();
                }
                _ => parts.push(p),
            }
        }
        if parts == ["dev", "null"] {
            return Err("ssh の新しいホスト鍵を保存できない");
        }
    }
    Ok(())
}

#[derive(Default)]
struct Judgment {
    origin: bool,
    same: bool,
    repo: Option<String>,
    form: Option<String>,
    vcs: bool,
    reason: String,
    push_url_sha256: Option<String>,
}

impl Judgment {
    /// `json.dumps(result, ensure_ascii=False)` と改行(`print`)。
    fn json(&self) -> Vec<u8> {
        let string = |v: &Option<String>| {
            v.as_ref()
                .map(|s| String::from_utf8(support::bytes::json(s.as_bytes())).unwrap())
                .unwrap_or_else(|| "null".to_owned())
        };
        let flag = |value: bool| if value { "true" } else { "false" };
        format!(
            "{{\"origin\": {}, \"same\": {}, \"repo\": {}, \"form\": {}, \"vcs\": {}, \"reason\": {}, \"push_url_sha256\": {}}}\n",
            flag(self.origin),
            flag(self.same),
            string(&self.repo),
            string(&self.form),
            flag(self.vcs),
            string(&Some(self.reason.clone())),
            string(&self.push_url_sha256)
        )
        .into_bytes()
    }
}

/// 旧版の子の `judge(directory)`。途中で結論が出たら、後の孫は起動しない。
fn judge(env: &PythonEnviron, directory: &[u8], limits: ChildLimits) -> Result<Judgment, Error> {
    let mut result = Judgment::default();
    if !lines(env, directory, &[b"remote"])?
        .iter()
        .any(|v| v == "origin")
    {
        result.reason = "origin が無い".to_owned();
        return Ok(result);
    }
    result.origin = true;
    if !config(env, directory, &[b"--get", b"remote.origin.vcs"])?.is_empty() {
        result.vcs = true;
        result.reason = "remote.origin.vcs がある".to_owned();
        return Ok(result);
    }
    let fetch = lines(
        env,
        directory,
        &[b"remote", b"get-url", b"--all", b"origin"],
    )?;
    let push = lines(
        env,
        directory,
        &[b"remote", b"get-url", b"--push", b"--all", b"origin"],
    )?;
    if fetch.len() != 1 || push.len() != 1 {
        result.reason = "fetch か push の URL が 1 つでない".to_owned();
        return Ok(result);
    }
    let (fetch_url, push_url) = (&fetch[0], &push[0]);
    result.push_url_sha256 = Some(support::hash(push_url.as_bytes()));
    let (fetch, push) = (parse(fetch_url), parse(push_url));
    result.form = Some(push.as_ref().map_or("other", |p| p.form).to_owned());
    result.same = match (&fetch, &push) {
        (Some(a), Some(b)) => a.comparable() == b.comparable(),
        _ => fetch_url == push_url,
    };
    if !result.same {
        result.reason = "fetch と push が別のリポジトリ".to_owned();
        return Ok(result);
    }
    let Some(push) = push else {
        result.reason = "push の URL が読める形でない".to_owned();
        return Ok(result);
    };
    let refusal = if push.form == "https" {
        // git は値が空でも、変数があれば検証を外す。
        if env.get(b"GIT_SSL_NO_VERIFY").is_some()
            || config(
                env,
                directory,
                &[
                    b"--type=bool",
                    b"--get-urlmatch",
                    b"http.sslverify",
                    push_url.as_bytes(),
                ],
            )? == "false"
        {
            Some("TLS の検証を外している".to_owned())
        } else {
            None
        }
    } else if push.user.as_deref() != Some("git") || push.host != "github.com" {
        Some("ssh の push 先が git@github.com でない".to_owned())
    } else if [&b"GIT_SSH_COMMAND"[..], b"GIT_SSH"]
        .iter()
        .any(|key| env.get(key).is_some_and(|value| !value.is_empty()))
        || !config(env, directory, &[b"--get", b"core.sshCommand"])?.is_empty()
    {
        Some("ssh を上書きする設定がある".to_owned())
    } else {
        ssh_settings(env, limits)?.err()
    };
    match refusal {
        Some(reason) => result.reason = reason,
        None => result.repo = Some(push.value()),
    }
    Ok(result)
}

/// 旧版の子の `main()`(`origin-repo.py --dir D`)。
pub fn main(env: &PythonEnviron, args: &[OsString], limits: ChildLimits) -> Outcome {
    let args = match support::args::parse(args, "origin-repo.py", false) {
        Ok(value) => value,
        Err(output) => return Outcome::from_parse(output),
    };
    let directory = args.root.as_bytes();
    if !os::is_dir(directory) {
        return Outcome::code(2);
    }
    match judge(env, directory, limits) {
        Ok(result) => Outcome::Exit {
            code: 0,
            stdout: result.json(),
        },
        Err(Error::Git) => Outcome::code(2),
        Err(Error::Decode) => Outcome::code(1),
        Err(Error::Interrupted) => Outcome::Interrupted,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_forms_preserve_case_and_reject_unknown() {
        for url in [
            "https://secret@GitHub.com/Owner/Repo.git/",
            "ssh://git@GitHub.com/Owner/Repo.git",
            "git@GitHub.com:Owner/Repo.git",
        ] {
            let p = parse(url).unwrap();
            assert_eq!(p.value(), "github.com/Owner/Repo");
            assert_eq!(p.comparable(), "github.com/owner/repo");
        }
        for url in [
            "https://github.com:443/o/r",
            "git@github.com:o/a/b",
            "https://github.com/o/.git",
            "ssh://git@github.com:22/o/r",
        ] {
            assert!(parse(url).is_none());
        }
    }

    #[test]
    fn json_has_python_order_and_spacing() {
        assert_eq!(
            String::from_utf8(Judgment::default().json()).unwrap(),
            "{\"origin\": false, \"same\": false, \"repo\": null, \"form\": null, \"vcs\": false, \"reason\": \"\", \"push_url_sha256\": null}\n"
        );
        let judged = Judgment {
            origin: true,
            same: true,
            repo: Some("github.com/o/r".to_owned()),
            form: Some("https".to_owned()),
            reason: "TLS の検証を外している".to_owned(),
            ..Judgment::default()
        };
        assert_eq!(
            String::from_utf8(judged.json()).unwrap(),
            "{\"origin\": true, \"same\": true, \"repo\": \"github.com/o/r\", \"form\": \"https\", \"vcs\": false, \"reason\": \"TLS の検証を外している\", \"push_url_sha256\": null}\n"
        );
    }

    #[test]
    fn ssh_settings_follow_the_legacy_checks() {
        let good = "hostname github.com\nport 22\nstricthostkeychecking yes\nuserknownhostsfile ~/.ssh/known_hosts\nglobalknownhostsfile /etc/ssh/ssh_known_hosts\nnohostauthenticationforlocalhost no\n";
        assert_eq!(check_ssh(good), Ok(()));
        assert_eq!(
            check_ssh(&good.replace("port 22", "port 2222")),
            Err("ssh の設定で github.com の port が 22 でない")
        );
        assert_eq!(
            check_ssh(&format!("{good}port 22\n")),
            Err("ssh の判定に必要な設定が重複している")
        );
        assert_eq!(
            check_ssh(
                &good
                    .replace(
                        "stricthostkeychecking yes",
                        "stricthostkeychecking accept-new"
                    )
                    .replace("~/.ssh/known_hosts", "/tmp/../dev/./null")
            ),
            Err("ssh の新しいホスト鍵を保存できない")
        );
    }
}
