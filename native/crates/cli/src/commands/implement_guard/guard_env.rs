//! 状態を集める git に渡す環境(旧版 :1404-1455。`make_guard_env`・`same_guard_env`・`guard_git`・
//! `resolve_self_dir`)。
//!
//! 旧版は隣の `diff-snapshot.sh --git-env` を子として起動し、出力を読む。こちらは同じ手順の部品
//! (`dev_workflow_core::git_env`)を、このプロセスの中で動かす。補助のファイルが無い・形が違うときの失敗は無い。
//! 組を作れなければ、組の無いまま対象の git を起動しない。
use super::git::{Form, Launch, Out};
use super::meta::{Data, read_data};
use super::shell::{Exit, Flow};
use super::sites;
use super::take::{Take, argv};
use super::text::quoteaf;
use dev_workflow_core::git_env::{self, Answer, Fail, Kind, Options, Pair, Reader};
use dev_workflow_platform::implement_guard::errno::EIO;
use std::ffi::OsStr;
use std::fs::File;
use std::io::Write;
use std::os::unix::ffi::OsStrExt;
use std::path::Path;
use std::time::{Duration, Instant};

/// 組を 1 回作るときに数える、設定を読む git の数(`GUARD_ENV_READS` :1407)。
pub const READS: u64 = 4;
/// 親のリポジトリの環境から持ち込まない名前。
const UNSET: [&str; 2] = ["GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"];

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

fn code(error: &std::io::Error) -> i32 {
    error.raw_os_error().unwrap_or(EIO)
}

/// 組を、補助が出す形(NUL 区切り)にする。
fn lines_of(pairs: &[Pair]) -> Vec<u8> {
    let mut text = Vec::new();
    for (name, value) in pairs {
        text.extend_from_slice(name);
        text.push(b'=');
        text.extend_from_slice(value);
        text.push(0);
    }
    text
}

struct GuardReader<'t, 'a> {
    take: &'t mut Take<'a>,
    end: Instant,
    quiet: bool,
}

impl GuardReader<'_, '_> {
    fn line(&mut self, text: &[u8]) {
        if !self.quiet {
            self.take.shell.raw_stderr_line(text);
        }
    }
}

impl Reader<Exit> for GuardReader<'_, '_> {
    fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Flow<Answer> {
        if self.expired() {
            return Ok(None);
        }
        let prefix: Vec<&[u8]> = git_env::PREFIX.iter().map(|a| a.as_bytes()).collect();
        let work = self.take.shell.work.clone().unwrap_or_default();
        let mut launch = Launch::new(
            sites::GUARD_ENV_HELPER.line,
            Form::EnvUnset {
                unset: UNSET.to_vec(),
                set: vec![("TMPDIR", work), ("GIT_ALLOW_PROTOCOL", b"none".to_vec())],
                in_subshell: true,
                pairs: Some(extra.to_vec()),
            },
            b"git",
            argv(&[&prefix, &[b"-C", dir], args]),
        );
        launch.stdout = Out::Capture;
        launch.stderr = Out::DevNull;
        launch.deadline = Some(self.end);
        let done = self.take.launch(&launch, "git-env")?;
        Ok((done.status == 0).then_some(done.stdout))
    }

    fn exists(&mut self, path: &[u8]) -> bool {
        super::paths::exists(path)
    }

    fn expired(&mut self) -> bool {
        Instant::now() >= self.end
    }

    fn note(&mut self, kind: Kind, name: &[u8]) -> Flow<()> {
        let head = match kind {
            Kind::Hook => "NOTE: git の設定にある hook を無効にして実行: ",
            Kind::Filter => "NOTE: git の設定にある filter を無効にして実行: ",
        };
        let mut text = head.as_bytes().to_vec();
        text.extend_from_slice(&git_env::display(name));
        self.line(&text);
        Ok(())
    }
}

impl Take<'_> {
    /// `resolve_self_dir` :1410-1413。場所は使わない。使った変数は、旧版も最後に空へ戻す。
    pub fn resolve_self_dir(&mut self) {
        self.vars.touch(&["SP_DIR", "SP_BASE", "CAP", "RP"]);
        self.parent_fork(503);
        for name in ["SP_DIR", "SP_BASE", "CAP", "RP"] {
            self.set(name, b"");
        }
    }

    /// `make_guard_env` :1414-1440。作れなければ `None`。`quiet` は `2>/dev/null` の中。
    fn make_guard_env(&mut self, dir: &[u8], quiet: bool) -> Flow<Option<Vec<Pair>>> {
        let work = self.shell.work.clone().unwrap_or_default();
        self.vars.enter();
        self.vars
            .local_set("out", [work.as_slice(), b"/git-env.z"].concat());
        self.vars.local(&["helper", "rec", "n", "i", "k", "v"]);
        self.vars.set_array("GUARD_ENV");
        self.g.git_used = true;
        self.set("GIT_USED", "1");
        self.parent_fork(sites::GUARD_ENV_HELPER.line);
        let list = [work.as_slice(), b"/git-env.z"].concat();
        let made = match File::create(path(&list)) {
            Ok(file) => self.build_guard_env(dir, quiet, &work, file)?,
            Err(error) => {
                if !quiet {
                    self.shell
                        .redirect_error(sites::GUARD_ENV_HELPER.line, &list, code(&error));
                }
                None
            }
        };
        if quiet {
            self.shell.divert_errors(None);
        }
        self.shell.tool_point("git-env")?;
        let made = match made {
            Some(pairs) => self.read_guard_env(&list, quiet, pairs)?,
            None => None,
        };
        if let Some(pairs) = &made {
            // 出力を読む `while IFS= read … done`: 一時の代入を戻すので、次の起動で環境を作り直す。
            self.vars.set("rec", b"");
            // 個数と許す通信の 2 つを除いた、名前と値の組の数。
            let count = ((pairs.len() - 2) / 2).to_string();
            self.vars.set("n", count.clone());
            self.vars.set("i", count);
            self.vars.mark();
        }
        self.vars.leave();
        self.g.guard_env = made.clone().unwrap_or_default();
        Ok(made)
    }

    /// 補助の中の分: 一時のフォルダを作り、組を作って `file` へ書く。作れなければ `None`。
    /// フォルダには何も置かない(設定の中身はメモリに持つ)。作業用のフォルダに書けなくなったことを、旧版と同じ所で
    /// 見つけるために作る。作業用のフォルダは自分だけの物なので、名前は固定でよい。
    fn build_guard_env(
        &mut self,
        dir: &[u8],
        quiet: bool,
        work: &[u8],
        mut file: File,
    ) -> Flow<Option<Vec<Pair>>> {
        use std::os::unix::fs::DirBuilderExt;
        if !quiet {
            // 補助の bash の起動時の警告。呼出名は `BASH` の値。
            for text in self.context.startup.value_warnings.clone() {
                self.shell
                    .raw_stderr_line(&[self.runner.bash.as_slice(), b": ", &text].concat());
            }
        }
        let scratch = [work, b"/git-env.d"].concat();
        if let Err(error) = std::fs::DirBuilder::new()
            .mode(0o700)
            .create(path(&scratch))
        {
            if !quiet {
                let template = quoteaf(&[work, b"/tmp.XXXXXXXXXX"].concat());
                let text = [b"failed to create directory via template ", &template[..]].concat();
                self.shell.tool_error(b"mktemp", &text, Some(code(&error)));
            }
            return Ok(None);
        }
        let mut reader = GuardReader {
            take: self,
            end: Instant::now() + Duration::from_secs(git_env::SECONDS),
            quiet,
        };
        let options = Options {
            filters: true,
            submodules: false,
            ..Options::default()
        };
        let made = match git_env::build(&mut reader, dir, options) {
            Ok(pairs) => Some(pairs),
            Err(Fail::Stop(reason)) => {
                reader.line(format!("ERROR [internal] {reason}").as_bytes());
                None
            }
            Err(Fail::Reader(exit)) => return Err(exit),
        };
        let written = made
            .as_ref()
            .is_some_and(|pairs| file.write_all(&lines_of(pairs)).is_ok());
        if let Err(error) = std::fs::remove_dir(path(&scratch)) {
            // 補助の `rm -rf`。フォルダを消せない理由を、そのまま出す(`rm -f` の文とは違う)。
            if !quiet && error.kind() != std::io::ErrorKind::NotFound {
                let text = [b"cannot remove ".as_slice(), &quoteaf(&scratch)].concat();
                self.shell.tool_error(b"rm", &text, Some(code(&error)));
            }
            return Ok(None);
        }
        Ok(made.filter(|_| written))
    }

    /// `while IFS= read … done <"$out"`。書いた物と同じ中身が読めたときだけ、組を使う。開けないか、読めないときは、
    /// 旧版は `rec` に値が無いまま進み、`set -u` で終わる。
    fn read_guard_env(
        &mut self,
        list: &[u8],
        quiet: bool,
        pairs: Vec<Pair>,
    ) -> Flow<Option<Vec<Pair>>> {
        let read = read_data(list, None);
        if let Data::Read(data, None) = &read {
            return Ok((*data == lines_of(&pairs)).then_some(pairs));
        }
        if quiet {
            self.shell.discard_errors();
        }
        self.shell.loop_notice(sites::LOOP_GUARD_ENV, list, &read);
        self.shell
            .redirect_error_text(sites::GUARD_ENV_CHECK_LINE, b"", b"rec: unbound variable");
        Err(self.shell.finish(1))
    }

    /// 組を作って `GUARD_ENV` に置く。作れたか。
    pub fn new_guard_env(&mut self, dir: &[u8]) -> Flow<bool> {
        Ok(self.make_guard_env(dir, false)?.is_some())
    }

    /// `same_guard_env` :1441-1449。作り直して、前に作った組と同じか。
    pub fn same_guard_env(&mut self, dir: &[u8], before: &[Pair]) -> Flow<bool> {
        self.vars.enter();
        self.vars.local_set("dir", dir);
        self.vars.local(&["i"]);
        self.vars.local_array(&["before"]);
        let made = self.make_guard_env(dir, true)?;
        self.vars.leave();
        Ok(made.as_deref() == Some(before))
    }

    /// `guard_git` :1450-1453 の形(親のリポジトリの組)。
    pub fn guard_form(&self, in_subshell: bool) -> Form {
        Form::EnvUnset {
            unset: Vec::new(),
            set: Vec::new(),
            in_subshell,
            pairs: Some(self.g.top_env.clone()),
        }
    }

    /// `context_real_git` :1454-1458 の形(下のリポジトリの場所で作った組)。
    pub fn context_form(&self, in_subshell: bool) -> Form {
        Form::EnvUnset {
            unset: UNSET.to_vec(),
            set: Vec::new(),
            in_subshell,
            pairs: Some(self.g.guard_env.clone()),
        }
    }
}
