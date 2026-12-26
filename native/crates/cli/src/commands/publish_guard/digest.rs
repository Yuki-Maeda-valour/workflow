//! 確かめの子の設定の確認値(旧 `git-config-digest.py` :20-150)。
//!
//! 手順は R4B(`commands/git_config_digest/mod.rs`)の写し。子の起動だけを `helper::launch`(platform の
//! `publish_guard::run`)に替えた。git は上限つき(製品は 10 秒)。R4B のファイルは変えない。
//! - 一致なら 0、不一致なら 1、形の誤り・読めない・`--dir` の誤り・git の失敗と時間切れは 2(標準エラーは書かない)。
//! - 設定のファイルが通常のファイルか、通常のファイルを指す symlink のときだけ、項目を読む(旧版と同じ順)。
use super::helper::{self, ChildLimits, Launch, Outcome};
use super::r4b_support as support;
use dev_workflow_platform::publish_guard as os;
use dev_workflow_platform::r4b_process;
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::path::Path;

/// 子を止めるもの(旧版の子の `Unreadable` は終了 2)。
enum Error {
    Unreadable,
    Interrupted,
}

/// 旧版の子の `git(directory, *args)`(上限つき・出力はバイト列のまま)。
fn git(
    env: &PythonEnviron,
    directory: &[u8],
    args: &[&[u8]],
    limits: ChildLimits,
) -> Result<Vec<u8>, Error> {
    let done = helper::launch(
        env,
        &helper::git_argv(directory, args),
        Some(limits.digest_git),
    )
    .map_err(|error| match error {
        Launch::Interrupted => Error::Interrupted,
        Launch::Os | Launch::Timeout => Error::Unreadable,
    })?;
    if done.returncode != 0 {
        return Err(Error::Unreadable);
    }
    Ok(done.stdout)
}

fn locations(
    env: &PythonEnviron,
    directory: &[u8],
    limits: ChildLimits,
) -> Result<[OsString; 3], Error> {
    let out = git(
        env,
        directory,
        &[
            b"rev-parse",
            b"--path-format=absolute",
            b"--git-dir",
            b"--git-common-dir",
            b"--git-path",
            b"config.worktree",
        ],
        limits,
    )?;
    let paths = out.split(|&c| c == b'\n').collect::<Vec<_>>();
    if paths.len() != 4 || !paths[3].is_empty() || paths[..3].iter().any(|p| p.is_empty()) {
        return Err(Error::Unreadable);
    }
    Ok(std::array::from_fn(|index| {
        OsString::from_vec(paths[index].to_vec())
    }))
}

fn entries(
    env: &PythonEnviron,
    directory: &[u8],
    path: &OsStr,
    limits: ChildLimits,
) -> Result<String, Error> {
    let out = git(
        env,
        directory,
        &[
            b"config",
            b"--file",
            path.as_bytes(),
            b"--no-includes",
            b"--list",
            b"-z",
        ],
        limits,
    )?;
    let records = out
        .split(|&c| c == 0)
        .filter(|r| !r.is_empty())
        .map(|record| {
            let split = record.iter().position(|&c| c == b'\n');
            let (key, value) = split.map_or((record, "null".to_owned()), |at| {
                (&record[..at], support::ascii_json(&record[at + 1..]))
            });
            format!("[{},{}]", support::ascii_json(key), value)
        })
        .collect::<Vec<_>>();
    Ok(format!("[{}]", records.join(",")))
}

/// 種類(absent / file / symlink / other)・symlink の指す先の字面・通常ファイルの項目の並び(`sort_keys=True`)。
fn describe(
    env: &PythonEnviron,
    directory: &[u8],
    path: &OsStr,
    limits: ChildLimits,
) -> Result<String, Error> {
    let quoted = support::ascii_json(path.as_bytes());
    let Some(meta) =
        r4b_process::metadata(Path::new(path), false).map_err(|_| Error::Unreadable)?
    else {
        return Ok(format!("{{\"kind\":\"absent\",\"path\":{quoted}}}"));
    };
    let (kind, regular, target) = if meta.file_type().is_symlink() {
        let target = r4b_process::read_link(Path::new(path)).map_err(|_| Error::Unreadable)?;
        let regular = r4b_process::metadata(Path::new(path), true)
            .map_err(|_| Error::Unreadable)?
            .is_some_and(|m| m.is_file());
        (
            "symlink",
            regular,
            Some(support::ascii_json(target.as_os_str().as_bytes())),
        )
    } else if meta.is_file() {
        ("file", true, None)
    } else {
        ("other", false, None)
    };
    // sort_keys=True。entries・kind・path・targetの順に置く。
    let mut fields = Vec::new();
    if regular {
        fields.push(format!(
            "\"entries\":{}",
            entries(env, directory, path, limits)?
        ));
    }
    fields.push(format!("\"kind\":\"{kind}\""));
    fields.push(format!("\"path\":{quoted}"));
    if let Some(target) = target {
        fields.push(format!("\"target\":{target}"));
    }
    Ok(format!("{{{}}}", fields.join(",")))
}

fn join(base: &OsStr, name: &[u8]) -> OsString {
    // os.path.joinは末尾/を保つ。PathBufの部品正規化を使わない。
    let mut bytes = base.as_bytes().to_vec();
    if !bytes.is_empty() && !bytes.ends_with(b"/") {
        bytes.push(b'/');
    }
    bytes.extend_from_slice(name);
    OsString::from_vec(bytes)
}

fn digest(env: &PythonEnviron, directory: &[u8], limits: ChildLimits) -> Result<String, Error> {
    let [git_dir, common_dir, worktree] = locations(env, directory, limits)?;
    let config = describe(env, directory, &join(&common_dir, b"config"), limits)?;
    let config_worktree = describe(env, directory, &join(&git_dir, b"config.worktree"), limits)?;
    let material = format!(
        "{{\"config\":{config},\"config.worktree\":{config_worktree},\"config.worktree-git-path\":{},\"git-common-dir\":{},\"git-dir\":{}}}",
        support::ascii_json(worktree.as_bytes()),
        support::ascii_json(common_dir.as_bytes()),
        support::ascii_json(git_dir.as_bytes())
    );
    Ok(support::hash(material.as_bytes()))
}

/// 旧版の子の `EXPECT`(`\Asha256:[0-9a-f]{64}\Z`)。
fn valid_expect(value: &OsStr) -> bool {
    let value = value.as_bytes();
    value.len() == 71
        && value.starts_with(b"sha256:")
        && value[7..]
            .iter()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(c))
}

/// 旧版の子の `main()`(`git-config-digest.py --dir D [--expect X]`)。
pub fn main(env: &PythonEnviron, args: &[OsString], limits: ChildLimits) -> Outcome {
    let args = match support::args::parse(args, "git-config-digest.py", true) {
        Ok(value) => value,
        Err(output) => return Outcome::from_parse(output),
    };
    if args
        .task_dir
        .as_ref()
        .is_some_and(|value| !valid_expect(value))
    {
        return Outcome::code(2);
    }
    let directory = args.root.as_bytes();
    if !os::is_dir(directory) {
        return Outcome::code(2);
    }
    let value = match digest(env, directory, limits) {
        Ok(value) => value,
        Err(Error::Unreadable) => return Outcome::code(2),
        Err(Error::Interrupted) => return Outcome::Interrupted,
    };
    match args.task_dir {
        None => Outcome::Exit {
            code: 0,
            stdout: format!("{value}\n").into_bytes(),
        },
        Some(expected) if expected == OsStr::new(&value) => Outcome::code(0),
        Some(_) => Outcome::code(1),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expect_is_strict() {
        assert!(valid_expect(OsStr::new(&format!(
            "sha256:{}",
            "a".repeat(64)
        ))));
        for v in ["sha256:A", "sha256:", "sha256:00\n"] {
            assert!(!valid_expect(OsStr::new(v)));
        }
    }

    #[test]
    fn joins_preserve_lexical_path() {
        assert_eq!(
            join(OsStr::new("//a/./"), b"config"),
            OsStr::new("//a/./config")
        );
    }
}
