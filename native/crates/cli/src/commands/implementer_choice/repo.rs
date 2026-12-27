//! リポジトリの鍵と、外部 CLI がリポジトリの中から読む設定の値(旧版の `Repo`・`runner_config_sha256`・`walk_config`・
//! `visit_config`・`read_config_file`)。
//!
//! - 鍵は Git の共通のフォルダ、`repo_id` はその inode の番号である。
//! - 設定のフォルダは、最上位から `--project` までの段ごとに歩く。symlink が 1 つでもあれば、値を求められないとする。
//! - 項目と中身の上限は、超えた時点で読むのを止める。
use super::files::{self, sha256};
use super::hooks::{Hooks, Point};
use super::part::{git_path, with_reason};
use super::pyjson::chars::{self, PyStr};
use super::{Context, Stop, checkpoint, joined};
use dev_workflow_platform::environment_guard::{self as os, ScanError};
use dev_workflow_platform::publish_guard::is_dir;
use dev_workflow_platform::r4g::process::PythonEnviron;
use dev_workflow_platform::restore_taskmd;
use sha2::{Digest, Sha256};
use std::os::fd::{AsFd, BorrowedFd};

/// 外部 CLI がリポジトリの中から読む設定のフォルダの名前(ランナーごと)。一覧に無いランナーは値を求められない。
pub const RUNNER_CONFIG_DIRS: [(&str, &[&str]); 1] = [("codex", &[".codex"])];
pub const MAX_CONFIG_ITEMS: usize = 2000;
pub const MAX_CONFIG_BYTES: usize = 16 * 1024 * 1024;

const UNREADABLE: &str = "外部 CLI のリポジトリの設定を読めない";

/// リポジトリの鍵と設定の値。
pub struct Repo {
    /// 鍵のバイト列(UTF-8)。
    key_bytes: Vec<u8>,
    /// 保存ファイルの中の鍵と比べる形。
    pub key: PyStr,
    pub repo_id: String,
    pub top: Vec<u8>,
    pub runner: String,
    /// 設定の値。
    pub config: String,
}

impl Repo {
    pub fn read(
        context: &Context,
        project: &[u8],
        runner: &str,
        env: &PythonEnviron,
    ) -> Result<Self, Stop> {
        if !is_dir(project) {
            return Err(Stop::failure("--project がディレクトリでない"));
        }
        let hooks = context.hooks;
        let common = git_path(
            context,
            project,
            env,
            &["rev-parse", "--path-format=absolute", "--git-common-dir"],
        )?;
        let common = files::realpath(hooks, &common)?;
        let top = git_path(context, project, env, &["rev-parse", "--show-toplevel"])?;
        let top = files::realpath(hooks, &top)?;
        if std::str::from_utf8(&common).is_err() {
            return Err(Stop::failure("リポジトリの鍵を UTF-8 で表せない"));
        }
        if common.contains(&0) {
            // リンクの輪の先では realpath が調べずに返すので、旧版は `os.stat` で止まる。
            return Err(Stop::Named("ValueError"));
        }
        let repo_id = match files::call(|| restore_taskmd::stat_path(&common)) {
            Ok(stat) => stat.ino.to_string(),
            Err(Stop::Os(errno)) => {
                return Err(Stop::failure(with_reason(
                    "リポジトリの鍵を stat できない",
                    errno,
                )));
            }
            Err(stop) => return Err(stop),
        };
        let project = files::realpath(hooks, project)?;
        if !files::under(&project, &top) {
            return Err(Stop::failure(
                "--project がリポジトリの作業ツリーの中でない",
            ));
        }
        Ok(Self {
            key: chars::from_os_bytes(&common),
            key_bytes: common,
            repo_id,
            config: runner_config_sha256(hooks, runner, &top, &project)?,
            top,
            runner: runner.to_owned(),
        })
    }

    /// 承認の組の値。機密ファイルの集合を求められていない(`unknown`)なら None。
    pub fn tuple_sha256(&self, launch_sha: &str, secret: &str) -> Option<String> {
        if secret == "unknown" {
            return None;
        }
        let mut digest = Sha256::new();
        for field in [
            self.key_bytes.as_slice(),
            self.repo_id.as_bytes(),
            self.runner.as_bytes(),
            launch_sha.as_bytes(),
            secret.as_bytes(),
            self.config.as_bytes(),
        ] {
            digest.update(field);
            digest.update(b"\0");
        }
        Some(files::hex(&digest.finalize()))
    }
}

/// 設定の 1 つの項目(最上位からの相対パス・種類・値)。
struct Item {
    path: Vec<u8>,
    kind: &'static [u8],
    value: String,
}

/// `runner_config_sha256`。
fn runner_config_sha256(
    hooks: &dyn Hooks,
    runner: &str,
    top: &[u8],
    project: &[u8],
) -> Result<String, Stop> {
    let Some((_, names)) = RUNNER_CONFIG_DIRS.iter().find(|(name, _)| *name == runner) else {
        return Err(Stop::failure(format!(
            "ランナー {runner} の、リポジトリの中の設定のフォルダの一覧が無い\
             (implementer-choice.py の RUNNER_CONFIG_DIRS に無いので求められない)"
        )));
    };
    if names.is_empty() {
        return Ok(sha256(b""));
    }
    let mut walk = Walk {
        hooks,
        items: Vec::new(),
        count: 0,
        bytes: 0,
    };
    let mut items = match walk.chain(top, project, names) {
        Ok(()) => walk.items,
        Err(Stop::Unusable(message)) => {
            return Err(Stop::failure(joined(&[
                UNREADABLE.as_bytes(),
                b"(",
                &message,
                b")",
            ])));
        }
        Err(Stop::Os(errno)) => return Err(Stop::failure(with_reason(UNREADABLE, errno))),
        Err(stop) => return Err(stop),
    };
    items.sort_by(|a, b| a.path.cmp(&b.path));
    let mut digest = Sha256::new();
    for item in &items {
        for part in [item.path.as_slice(), item.kind, item.value.as_bytes()] {
            digest.update(part);
            digest.update(b"\0");
        }
    }
    Ok(files::hex(&digest.finalize()))
}

/// 設定のフォルダの歩き方と、使った量。
struct Walk<'a> {
    hooks: &'a dyn Hooks,
    items: Vec<Item>,
    count: usize,
    bytes: usize,
}

impl Walk<'_> {
    /// 最上位から `project` までの段ごとに、設定のフォルダを歩く。
    fn chain(&mut self, top: &[u8], project: &[u8], names: &[&str]) -> Result<(), Stop> {
        // `project` は `top` と同じか、その下(呼出元が確かめた)。
        let rest = project.strip_prefix(top).unwrap_or_default();
        let steps = rest.split(|&byte| byte == b'/').filter(|s| !s.is_empty());
        let mut fd = files::open_dir_chain(&files::split_abs(top)?)?;
        let mut prefix = Vec::new();
        for step in std::iter::once(None).chain(steps.map(Some)) {
            if let Some(step) = step {
                fd = files::open_dir(fd.as_fd(), step)?;
                prefix.extend_from_slice(step);
                prefix.push(b'/');
            }
            for name in names {
                let path = joined(&[&prefix, name.as_bytes()]);
                self.visit(fd.as_fd(), name.as_bytes(), path)?;
            }
        }
        Ok(())
    }

    fn add(&mut self, path: &[u8], kind: &'static [u8], value: String) {
        self.items.push(Item {
            path: path.to_vec(),
            kind,
            value,
        });
    }

    /// 項目を 1 つ数える。上限を超えたら、その時点で止める。
    fn count_item(&mut self) -> Result<(), Stop> {
        self.count += 1;
        if self.count > MAX_CONFIG_ITEMS {
            return Err(Stop::failure(format!(
                "外部 CLI のリポジトリの設定の項目が {MAX_CONFIG_ITEMS} 個を超える"
            )));
        }
        Ok(())
    }

    /// 1 つの項目を足す。フォルダなら、中を 1 つずつ読みながら歩く。
    fn visit(&mut self, parent: BorrowedFd<'_>, entry: &[u8], path: Vec<u8>) -> Result<(), Stop> {
        checkpoint()?;
        let info = match files::call(|| os::lstat_at(parent, entry)) {
            Ok(info) => info,
            Err(Stop::Os(files::ENOENT)) => {
                self.count_item()?;
                self.add(&path, b"absent", String::new());
                return Ok(());
            }
            Err(stop) => return Err(stop),
        };
        self.hooks.at(Point::ConfigEntry);
        checkpoint()?;
        match info.mode & files::S_IFMT {
            files::S_IFLNK => Err(Stop::failure(joined(&[
                "外部 CLI のリポジトリの設定に symlink がある(".as_bytes(),
                &path,
                "。リンク先の変化を値に入れられないので求められない)".as_bytes(),
            ]))),
            files::S_IFDIR => {
                self.count_item()?;
                self.add(&path, b"dir", String::new());
                let child = files::open_dir(parent, entry)?;
                let scanned = os::scan_dir(child.as_fd(), |name| {
                    self.visit(child.as_fd(), name, joined(&[&path, b"/", name]))
                });
                match scanned {
                    Ok(()) => Ok(()),
                    Err(ScanError::Dup(error) | ScanError::Os(error)) => Err(Stop::os(&error)),
                    Err(ScanError::Callback(stop)) => Err(stop),
                }
            }
            files::S_IFREG => self.count_file(parent, entry, &path),
            _ => {
                self.count_item()?;
                self.add(&path, b"other", String::new());
                Ok(())
            }
        }
    }

    /// 通常のファイル。旧版は中身を読んでから項目を数える。
    fn count_file(
        &mut self,
        parent: BorrowedFd<'_>,
        entry: &[u8],
        path: &[u8],
    ) -> Result<(), Stop> {
        let value = self.read_file(parent, entry)?;
        self.count_item()?;
        self.add(path, b"file", value);
        Ok(())
    }

    /// `read_config_file`。
    fn read_file(&mut self, parent: BorrowedFd<'_>, entry: &[u8]) -> Result<String, Stop> {
        let fd = files::call(|| os::open_read_at(parent, entry))?;
        if !files::is_regular(&files::call(|| os::fstat(fd.as_fd()))?) {
            return Err(Stop::failure(
                "外部 CLI のリポジトリの設定が読む間に変わった",
            ));
        }
        let mut digest = Sha256::new();
        let mut buffer = vec![0_u8; files::CHUNK];
        loop {
            let count = files::call(|| os::read(fd.as_fd(), &mut buffer))?;
            if count == 0 {
                return Ok(files::hex(&digest.finalize()));
            }
            self.bytes += count;
            if self.bytes > MAX_CONFIG_BYTES {
                return Err(Stop::failure(
                    "外部 CLI のリポジトリの設定の中身が 16 MiB を超える",
                ));
            }
            digest.update(&buffer[..count]);
            checkpoint()?;
        }
    }
}

#[cfg(test)]
pub(super) mod probe {
    use super::*;

    /// 1 つのフォルダの下を歩き、数えた項目の数と結果を返す(上限で止まることの検査)。
    pub fn walk(top: &[u8], names: &[&str]) -> (usize, Result<(), Stop>) {
        let mut walk = Walk {
            hooks: &super::super::hooks::NoHooks,
            items: Vec::new(),
            count: 0,
            bytes: 0,
        };
        let result = walk.chain(top, top, names);
        (walk.count, result)
    }
}
