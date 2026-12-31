//! 事前検査(旧版 584〜601 行)。自分の実行ファイルを `argv[0]` = `diff-snapshot.sh` の子にして、S3D の検査を動かす。
//!
//! 実行ファイルの実体(装置・番号・大きさ・更新時刻・変更時刻)を、起動の直後・子の起動の直前・子が終わった後に比べ、
//! 1 つでも違えば止まる。差し替わった実行ファイルの結果を、合格にしない。
use super::args::Args;
use super::inject::{Inject, Phase, sites};
use super::paths::{fs_bytes, path_of};
use super::{Cps, Guard, child, guard_error, interrupt, shown};
use crate::commands::environment_guard::error::{PyException, from_io};
use crate::commands::environment_guard::pyjson::decode_utf8;
use crate::commands::environment_guard::pyops::{as_text, lit};
use crate::commands::environment_guard::pystr::{cps, encode_fs, strip};
use crate::commands::environment_guard::pyvalue::PyValue;
use dev_workflow_platform::adopt_candidate::own_executable_path;
use dev_workflow_platform::environment_guard::take_sigint;
use dev_workflow_platform::review_guard::{Failure, run};
use std::ffi::OsStr;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

/// 子の `argv[0]`。検査専用の入口は、これに完全に一致するときだけ S3D の入口へ入る。
pub const CHILD_NAME: &str = "diff-snapshot.sh";

const CHANGED: &str = "自分の実行ファイルが起動の後に変わった";

/// 装置・番号・大きさ・更新時刻(秒・ナノ秒)・変更時刻(秒・ナノ秒)。リンクはたどる。
type Identity = (u64, u64, u64, (i64, i64), (i64, i64));

fn identity(path: &Path) -> std::io::Result<Identity> {
    let found = std::fs::metadata(path)?;
    Ok((
        found.dev(),
        found.ino(),
        found.size(),
        (found.mtime(), found.mtime_nsec()),
        (found.ctime(), found.ctime_nsec()),
    ))
}

/// 起動の直後に控えた、自分の実行ファイル。控えられなかった理由は、事前検査の所で出す。
pub struct Executable(Result<(Vec<u8>, Identity), PyException>);

fn unknown(error: &std::io::Error) -> PyException {
    refusal("自分の実行ファイルを確かめられない", error)
}

fn refusal(message: &str, error: &std::io::Error) -> PyException {
    let text = super::lossy(from_io(error, None).message.as_codepoints());
    guard_error(&format!("{message}: {text}"))
}

impl Executable {
    pub fn capture(inject: &mut dyn Inject) -> Self {
        inject.at(sites::EXE_FIRST, Phase::Before, None);
        let result = own_executable_path()
            .map_err(|errno| unknown(&std::io::Error::from_raw_os_error(errno)))
            .and_then(|path| {
                let found = identity(Path::new(OsStr::from_bytes(&path)))
                    .map_err(|error| unknown(&error))?;
                running_file_matches(&found)?;
                Ok((path, found))
            });
        inject.at(sites::EXE_FIRST, Phase::After, None);
        Self(result)
    }

    /// 控えと今の実体を比べ、同じならパスを返す。
    pub(super) fn verified(&self) -> Result<&[u8], PyException> {
        let (path, first) = self.0.as_ref().map_err(Clone::clone)?;
        let now = identity(Path::new(OsStr::from_bytes(path))).map_err(|error| unknown(&error))?;
        if now != *first {
            return Err(guard_error(CHANGED));
        }
        Ok(path)
    }
}

/// Linux では、控えた実体が、動いている実体と同じかも確かめる。`/proc` が無ければ省く。
fn running_file_matches(found: &Identity) -> Result<(), PyException> {
    if !cfg!(target_os = "linux") {
        return Ok(());
    }
    match std::fs::metadata("/proc/self/exe") {
        Ok(running) if (running.dev(), running.ino()) == (found.0, found.1) => Ok(()),
        Ok(_) => Err(guard_error(CHANGED)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(unknown(&error)),
    }
}

/// 子へ渡す引数(`argv[0]` を除く)。
fn arguments(args: &Args) -> Result<Vec<Cps>, PyException> {
    let mut list = vec![
        lit("--cwd"),
        text_argument(&args.value("cwd"))?,
        lit("--precheck"),
    ];
    if args.given("accept") {
        list.extend([lit("--accept"), text_argument(&args.value("accept"))?]);
    }
    Ok(list)
}

fn text_argument(value: &PyValue) -> Result<Cps, PyException> {
    // 文字列でなければ、旧 `subprocess` と同じ `TypeError`。
    path_of(value)?;
    Ok(as_text(value).expect("文字列").to_vec())
}

/// 旧版 `precheck`(584 行)。
pub fn precheck(
    guard: &mut Guard<'_>,
    executable: &Executable,
    args: &Args,
) -> Result<(), PyException> {
    guard.through(sites::PRECHECK, None, |guard| {
        let output = start(guard, executable, &arguments(args)?)?;
        accept(guard, &output)
    })
}

fn start(
    guard: &mut Guard<'_>,
    executable: &Executable,
    arguments: &[Cps],
) -> Result<Vec<u8>, PyException> {
    let mut argv = vec![CHILD_NAME.as_bytes().to_vec()];
    for argument in arguments {
        argv.push(fs_bytes(argument)?);
    }
    let limit = guard.limits.precheck_timeout;
    let result = guard.through(sites::EXE_BEFORE_SPAWN, None, |guard| {
        guard.check()?;
        let path = executable.verified()?;
        Ok(run(path, &argv, limit.duration(), &mut take_sigint))
    })?;
    guard.check()?;
    let done = result.map_err(|failure| match failure {
        Failure::Interrupted => interrupt(),
        Failure::Timeout => {
            let words: Vec<String> = ["bash", CHILD_NAME]
                .iter()
                .map(|word| shown(&cps(word)))
                .chain(arguments.iter().map(|argument| shown(argument)))
                .collect();
            child::timeout_error(&format!("[{}]", words.join(", ")), limit)
        }
        Failure::Spawn(error) => refusal("自分の実行ファイルを起動できない", &error),
        Failure::Os(error) => refusal("事前検査の結果を受け取れない", &error),
    })?;
    guard.through(sites::EXE_AFTER_WAIT, None, |_| {
        executable.verified().map(|_| ())
    })?;
    if done.returncode != 0 {
        let reason = cps(&String::from_utf8_lossy(&done.stderr));
        let text = [&lit("precheck が拒否した: ")[..], strip(&reason)].concat();
        return Err(super::exception(super::GUARD_ERROR, text));
    }
    Ok(done.stdout)
}

/// `GIT_CONFIG_(COUNT|KEY_[0-9]+|VALUE_[0-9]+)`。
fn allowed_name(name: &str) -> bool {
    let Some(rest) = name.strip_prefix("GIT_CONFIG_") else {
        return false;
    };
    rest == "COUNT"
        || ["KEY_", "VALUE_"].iter().any(|prefix| {
            rest.strip_prefix(prefix).is_some_and(|digits| {
                !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit())
            })
        })
}

/// 子の標準出力(NUL 区切りの `名前=値`)を、後の `git` の環境へ入れる。
fn accept(guard: &mut Guard<'_>, output: &[u8]) -> Result<(), PyException> {
    if output.is_empty() {
        return Ok(());
    }
    let Some(tokens) = output.strip_suffix(b"\0") else {
        return Err(guard_error("precheck の NUL 出力が不正"));
    };
    if tokens.is_empty() && output.len() == 1 {
        // 空の項目 1 つ。`=` が無いので、下と同じ理由で止まる。
        return Err(guard_error("precheck の環境指定が不正"));
    }
    for token in tokens.split(|&byte| byte == 0) {
        let text = decode_utf8(token, false)?;
        let Some(at) = text.iter().position(|&c| c == u32::from('=')) else {
            return Err(guard_error("precheck の環境指定が不正"));
        };
        if !allowed_name(&super::lossy(&text[..at])) {
            return Err(guard_error("precheck の環境指定が不正"));
        }
        // 厳密な UTF-8 で読めた文字なので、元のバイトへ戻せる。
        let encode = |part: &[u32]| encode_fs(part).expect("UTF-8 の文字");
        guard
            .environ
            .insert(&encode(&text[..at]), &encode(&text[at + 1..]));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::testing::{guard, message};
    use super::*;

    #[test]
    fn only_the_git_config_names_reach_the_environment() {
        let mut held = guard();
        accept(&mut held, b"").unwrap();
        let output =
            b"GIT_CONFIG_COUNT=1\0GIT_CONFIG_KEY_0=a.b\0GIT_CONFIG_VALUE_0=x=\xe3\x81\x82\0";
        accept(&mut held, output).unwrap();
        assert_eq!(held.environ.get(b"GIT_CONFIG_COUNT"), Some(&b"1"[..]));
        assert_eq!(
            held.environ.get(b"GIT_CONFIG_VALUE_0"),
            Some("x=あ".as_bytes())
        );
        for (output, expected) in [
            (&b"GIT_CONFIG_COUNT=1"[..], "precheck の NUL 出力が不正"),
            (b"\0", "precheck の環境指定が不正"),
            (b"GIT_CONFIG_COUNT\0", "precheck の環境指定が不正"),
            (b"PATH=/x\0", "precheck の環境指定が不正"),
            (b"GIT_CONFIG_KEY_=x\0", "precheck の環境指定が不正"),
            (b"GIT_CONFIG_KEY_1a=x\0", "precheck の環境指定が不正"),
            (b"GIT_CONFIG_COUNT=1\0\0", "precheck の環境指定が不正"),
        ] {
            assert_eq!(message(accept(&mut held, output)), expected);
        }
        let error = accept(&mut held, b"GIT_CONFIG_COUNT=\xff\0").unwrap_err();
        assert_eq!(error.type_name, "UnicodeDecodeError");
        assert_eq!(held.environ.get(b"PATH"), guard().environ.get(b"PATH"));
    }

    #[test]
    fn a_changed_or_missing_executable_is_refused() {
        let dir = super::super::testing::Scratch::new();
        let path = dir.write("exe", b"one");
        let bytes = path.as_os_str().as_bytes().to_vec();
        let held = Executable(Ok((bytes.clone(), identity(&path).unwrap())));
        assert_eq!(held.verified().unwrap(), bytes);
        // 同じ中身の別の実体。
        let other = dir.write("other", b"one");
        std::fs::rename(&other, &path).unwrap();
        assert_eq!(message(held.verified()), CHANGED);
        std::fs::remove_file(&path).unwrap();
        assert!(message(held.verified()).starts_with("自分の実行ファイルを確かめられない: "));
        // 動いている実体と違う控えは、最初から使わない。
        if cfg!(target_os = "linux") {
            let other = dir.write("third", b"x");
            let found = identity(&other).unwrap();
            assert_eq!(message(running_file_matches(&found)), CHANGED);
        }
    }
}
