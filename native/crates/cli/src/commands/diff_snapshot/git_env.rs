//! `--git-env`(旧 454〜649): ほかの補助が起動する git に渡す環境だけを出す。
//!
//! 組の作り方は `dev_workflow_core::git_env`。ここは、git の起動・知らせ・出力を受け持つ。
//! 全体の上限は、`timeout` の有る無しに関わらず当てる。
use super::args::Args;
use super::bytes::{joined, os, raw};
use super::git::{Git, nul_warning};
use super::{Failure, Result, Snapshot, output, process, signal_checkpoint, temp};
use dev_workflow_core::git_env::{self, Answer, Fail, Kind, Options, Pair, Reader};
use std::ffi::{OsStr, OsString};
use std::path::Path;
use std::time::{Duration, Instant};

struct Shell<'a> {
    end: Instant,
    /// 本体の git に足した組(承認した filter の無効化)。
    held: &'a [(OsString, OsString)],
    /// 本体では、知らせを標準エラーへ出さずに集める。
    notes: Option<&'a mut Vec<Vec<u8>>>,
    /// 設定にある hook の名前。
    hooks: Vec<Vec<u8>>,
}

impl Reader<Failure> for Shell<'_> {
    fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Result<Answer> {
        signal_checkpoint()?;
        let left = self.end.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Ok(None);
        }
        let mut git = Git::new(None);
        git.env = self.held.to_vec();
        git.env
            .extend(extra.iter().map(|(key, value)| (os(key), os(value))));
        let mut words = vec![b"-C".to_vec(), dir.to_vec()];
        words.extend(args.iter().map(|a| a.to_vec()));
        let mut command = git.command(&words);
        // 旧版は `timeout`(無ければ `gtimeout`)を経て起動し、bash が `_` にそのパスを入れる。
        let timer = ["timeout", "gtimeout"]
            .iter()
            .find_map(|name| process::search(&command, OsStr::new(name)));
        let root = args == [&b"rev-parse"[..], b"--show-toplevel"];
        process::fork(match (root, &timer) {
            (true, _) => 477,
            (false, Some(_)) => 470,
            (false, None) => 472,
        });
        if let Some(path) = timer {
            command.env("_", path);
        }
        let done = process::capture(&mut command, b"", Some(left));
        if !root {
            // 旧版は、次の git の前に必ず `IFS= read` を通る(旧 487・526・547)。
            process::mark();
        }
        signal_checkpoint()?;
        let Ok(mut done) = done else {
            return Ok(None);
        };
        // 旧版が `$( )` で読む答え(旧 477)は、終了値に関わらず NUL を落として警告を出す。ほかの一覧はファイルへ取る。
        if root && done.stdout.contains(&0) {
            nul_warning(477)?;
            done.stdout.retain(|b| *b != 0);
        }
        Ok((done.code == 0).then_some(done.stdout))
    }
    fn exists(&mut self, path: &[u8]) -> bool {
        Path::new(&os(path)).exists()
    }
    fn expired(&mut self) -> bool {
        Instant::now() >= self.end
    }
    fn note(&mut self, kind: Kind, name: &[u8]) -> Result<()> {
        let what = match kind {
            Kind::Hook => {
                self.hooks.push(name.to_vec());
                "hook"
            }
            Kind::Filter => "filter",
        };
        let text = joined(&[
            format!("git の設定にある {what} を無効にして実行: ").as_bytes(),
            &git_env::display(name),
        ]);
        match &mut self.notes {
            Some(notes) => {
                notes.push(text);
                Ok(())
            }
            None => output::stderr(&joined(&[b"NOTE: ", &text, b"\n"])),
        }
    }
}

/// 旧 `git_env_main`。
pub fn run(args: &Args) -> Result<u8> {
    output::stdout(&collect(args)?, 629)?;
    Ok(0)
}

/// 続きの番号の始まり。`held` は、本体の git に足した組。
fn start(held: &[(OsString, OsString)]) -> Result<usize> {
    let count = held
        .iter()
        .find(|(name, _)| name == "GIT_CONFIG_COUNT")
        .map(|(_, value)| value.clone())
        .or_else(|| std::env::var_os("GIT_CONFIG_COUNT"));
    git_env::start_number(count.as_deref().map(raw))
        .ok_or_else(|| Failure::internal("GIT_CONFIG_COUNT が不正(--git-env)"))
}

/// 旧 `ge_build`。
fn build(
    held: &[(OsString, OsString)],
    notes: Option<&mut Vec<Vec<u8>>>,
    cwd: &[u8],
    options: Options<'_>,
) -> Result<(Vec<Pair>, Vec<Vec<u8>>)> {
    // `timeout` が使えるかの確かめ(旧 589)。
    process::fork(589);
    let mut shell = Shell {
        end: Instant::now() + Duration::from_secs(git_env::SECONDS),
        held,
        notes,
        hooks: Vec::new(),
    };
    let pairs = git_env::build(&mut shell, cwd, options).map_err(|fail| match fail {
        Fail::Stop(reason) => Failure::internal(reason),
        Fail::Reader(failure) => failure,
    })?;
    Ok((pairs, shell.hooks))
}

/// 本体が起動する git に、同じ組を足す(承認した filter の無効化の続きの番号から)。
pub fn apply(s: &mut Snapshot) -> Result<()> {
    let options = Options {
        start: start(&s.git.env)?,
        ..Options::default()
    };
    let mut notes = Vec::new();
    let root = raw(s.root.as_os_str()).to_vec();
    let (mut pairs, _) = build(&s.git.env, Some(&mut notes), &root, options)?;
    // 接続の種類は、起動した時に決めてある。
    pairs.pop();
    for note in notes {
        s.note(note);
    }
    s.git.env.retain(|(name, _)| name != "GIT_CONFIG_COUNT");
    for (name, value) in pairs {
        let (name, value) = (os(&name), os(&value));
        process::export(&name.to_string_lossy(), Some(value.clone()));
        s.git.env.push((name, value));
    }
    Ok(())
}

/// 標準出力へ書く内容(`名前=値` と NUL の並び)。
fn collect(args: &Args) -> Result<Vec<u8>> {
    if !Path::new(&os(&args.cwd)).is_dir() {
        return Err(Failure::usage_bytes(joined(&[
            "--cwd が存在しない: ".as_bytes(),
            &args.cwd,
        ])));
    }
    // 場所を環境で決めてあると、--cwd と中のリポジトリの設定を読めない。
    for name in [
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
    ] {
        if std::env::var_os(name).is_some() {
            return Err(Failure::internal(&format!(
                "{name} を外して起動する(--git-env)"
            )));
        }
    }
    process::fork(625);
    let _work = temp(None, 626)?;
    let allowed = std::env::var_os("GIT_ALLOW_PROTOCOL");
    let from_user = std::env::var_os("GIT_PROTOCOL_FROM_USER");
    let options = Options {
        filters: args.with_filters,
        submodules: args.with_submodules,
        start: start(&[])?,
        merge_branch: &args.merge_branch,
        net: args.with_net.then_some(git_env::Net {
            allowed: allowed.as_deref().map(raw),
            from_user: from_user.as_deref().map(raw),
        }),
    };
    let (pairs, hooks) = build(&[], None, &args.cwd, options)?;
    let mut text = Vec::new();
    if args.shell_names {
        // 名前は、AI が `-c hook.<名前>.enabled=false` としてシェルの文へ書く。
        let plain = |b: &u8| b.is_ascii_alphanumeric() || b"._-".contains(b);
        for name in &hooks {
            if name.is_empty() || !name.iter().all(plain) {
                return Err(Failure::internal(
                    "hook の名前に、git の引数へそのまま書けない文字がある(--shell-names)",
                ));
            }
            text.extend_from_slice(&joined(&[name, b"\n"]));
        }
        return Ok(text);
    }
    for (key, value) in &pairs {
        text.extend_from_slice(&joined(&[key, b"=", value, b"\0"]));
    }
    Ok(text)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::Command;

    fn git(cwd: &Path, args: &[&str]) {
        let done = Command::new("git")
            .arg("-C")
            .arg(cwd)
            .args(["-c", "maintenance.auto=false", "-c", "gc.auto=0"])
            .args(["-c", "protocol.file.allow=always"])
            .args(["-c", "user.name=t", "-c", "user.email=t@example.invalid"])
            .args(args)
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .output()
            .unwrap();
        assert!(done.status.success(), "{args:?}: {done:?}");
    }
    fn repo(path: &Path, name: &str) {
        std::fs::create_dir(path).unwrap();
        git(path, &["init", "-q", "-b", "main"]);
        git(path, &["commit", "-q", "--allow-empty", "-m", "s"]);
        git(path, &["config", &format!("hook.{name}.command"), "false"]);
        git(path, &["config", &format!("filter.{name}.clean"), "false"]);
    }
    /// この検査で作った名前(`t-`)の鍵だけを、出た順に取り出す。
    fn keys(cwd: &Path, with_filters: bool, with_submodules: bool) -> Vec<String> {
        let args = Args {
            cwd: raw(cwd.as_os_str()).to_vec(),
            with_filters,
            with_submodules,
            ..Args::default()
        };
        let text = String::from_utf8(collect(&args).unwrap()).unwrap();
        assert!(text.ends_with("\0GIT_ALLOW_PROTOCOL=none\0"), "{text:?}");
        let rows: Vec<&str> = text.trim_end_matches('\0').split('\0').collect();
        // テストを動かす環境にもう組があれば、その続きの番号になる。
        let held = std::env::var_os("GIT_CONFIG_COUNT");
        let start = git_env::start_number(held.as_deref().map(raw)).unwrap();
        let count = start + (rows.len() - 2) / 2;
        assert_eq!(rows[0], format!("GIT_CONFIG_COUNT={count}"));
        rows[1..rows.len() - 1]
            .chunks(2)
            .enumerate()
            .filter_map(|(i, pair)| {
                let i = start + i;
                let key = pair[0]
                    .strip_prefix(&format!("GIT_CONFIG_KEY_{i}="))
                    .unwrap();
                let value = pair[1]
                    .strip_prefix(&format!("GIT_CONFIG_VALUE_{i}="))
                    .unwrap();
                key.contains(".t-").then(|| format!("{key}={value}"))
            })
            .collect()
    }

    /// 旧版との突き合わせは、比較器の自己検査(group-72)が両方の版で流す。ここは範囲の指定の渡し方を見る。
    #[test]
    fn the_scope_options_select_the_disabled_names() {
        output::CAPTURE.with(|c| *c.borrow_mut() = Some(Vec::new()));
        let base = temp(None, 626).unwrap();
        let (lib, top) = (base.0.join("lib"), base.0.join("top"));
        repo(&lib, "t-lib");
        repo(&top, "t-top");
        git(
            &top,
            &["submodule", "--quiet", "add", lib.to_str().unwrap(), "sub"],
        );
        let sub = top.join("sub");
        git(&sub, &["config", "hook.t-sub.command", "false"]);
        git(&sub, &["config", "filter.t-sub.clean", "false"]);
        let off = |name: &str| {
            ["clean=", "smudge=", "process=", "required=false"]
                .map(|end| format!("filter.{name}.{end}"))
                .to_vec()
        };
        let hook = |name: &str| vec![format!("hook.{name}.enabled=false")];
        assert_eq!(keys(&top, false, false), hook("t-top"));
        assert_eq!(
            keys(&top, true, false),
            [hook("t-top"), off("t-top")].concat()
        );
        assert_eq!(
            keys(&top, false, true),
            [hook("t-top"), hook("t-sub"), off("t-sub")].concat()
        );
        assert_eq!(
            keys(&top, true, true),
            [hook("t-top"), hook("t-sub"), off("t-top"), off("t-sub")].concat()
        );
        let notes = output::CAPTURE.with(|c| c.borrow_mut().take()).unwrap();
        assert!(String::from_utf8(notes).unwrap().contains("t-sub"));
    }
}
