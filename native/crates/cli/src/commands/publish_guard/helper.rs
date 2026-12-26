//! 確かめの子(旧版が子の Python として起動する `origin-repo.py`・`git-config-digest.py` の代わり)。
//!
//! - 親(`publish.rs` の `tool`)は、自分の実行物を、`argv[0]` を `origin-repo.py` か `git-config-digest.py` にして
//!   直接の子として起動する(PATH を探さない)。検査入口は、`argv[0]` がこの 2 つの名前に完全に一致するときだけ、
//!   `main` の最初でここへ入る。
//! - 入口は 2 つ。`run` は固定の上限(`ssh -G` と設定の確認値の git は 10 秒)を使い、`R4N_TEST_CHILD_LIMITS` を
//!   読まない(製品へつなぐときに使う)。`run_with_test_limits` は、その変数の値を上限にし、`os.environ` の写しから
//!   消す(検査入口が、その変数があるときだけ使う)。
//! - 起動の検査と地域設定の強制は行わない(親と同じ環境を受け取る。旧版の子の Python でも結果は親と同じ)。
//!   信号は旧 Python と同じにする(SIGPIPE と SIGXFSZ を無視、SIGINT が既定なら捕まえる)。
//! - 標準エラーには何も書かない(旧版の親も子の標準エラーを出さない)。標準出力は旧版の子と同じ字面。
//! - 孫(git と `ssh -G`)は、親の直接の子と同じ部品(platform の `publish_guard::run`)で起動する。環境は受け取った
//!   ものの写しをそのまま渡す(旧版の子の `subprocess.run` は `env` を渡さない)。
//! - SIGINT は旧版の子の Python と同じ: 孫を待つ間なら、最大 0.25 秒待って SIGKILL を送り(その間の 2 回目ですぐ)、
//!   自分を SIGINT で終える。手順の途中(孫を待っていない間)なら、次の孫を起動せずに終える。
use super::r4b_support as support;
use dev_workflow_core::ExitCode;
use dev_workflow_platform::check_links as signals;
use dev_workflow_platform::publish_guard as os;
use dev_workflow_platform::r4g::process::PythonEnviron;
use std::ffi::{OsStr, OsString};
use std::os::unix::ffi::OsStrExt;
use std::time::Duration;

/// 検査入口だけが読む、確かめの子の上限の環境変数(親が `R4N_TEST_LIMITS` を受けたときだけ足す)。
pub const CHILD_LIMITS_NAME: &str = "R4N_TEST_CHILD_LIMITS";

/// 確かめの子の 2 つの種類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Helper {
    /// origin の判定(旧 `origin-repo.py --dir D`)。
    Origin,
    /// 設定の確認値(旧 `git-config-digest.py --dir D --expect X`)。
    Digest,
}

impl Helper {
    /// 起動するときの `argv[0]`(旧版の兄弟のスクリプトの名前)。
    pub fn argv0(self) -> &'static str {
        match self {
            Helper::Origin => "origin-repo.py",
            Helper::Digest => "git-config-digest.py",
        }
    }

    /// `argv[0]` が 2 つの名前のどちらかと完全に一致するときだけ、その種類。
    pub fn from_argv0(name: &OsStr) -> Option<Self> {
        [Helper::Origin, Helper::Digest]
            .into_iter()
            .find(|helper| name.as_bytes() == helper.argv0().as_bytes())
    }
}

/// 確かめの子の中の上限(`origin-repo.py` の `SSH_TIMEOUT`・`git-config-digest.py` の `GIT_TIMEOUT`)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ChildLimits {
    pub ssh: Duration,
    pub digest_git: Duration,
}

impl ChildLimits {
    /// 製品の上限(origin-repo.py:20・git-config-digest.py:20)。
    pub const PRODUCT: Self = Self {
        ssh: Duration::from_secs(10),
        digest_git: Duration::from_secs(10),
    };

    /// `R4N_TEST_CHILD_LIMITS` の値(`<ssh の秒>,<設定の確認値の git の秒>`。秒の形は `R4N_TEST_LIMITS` と同じ)。
    pub fn parse_test(value: &[u8]) -> Option<Self> {
        let fields: Vec<&[u8]> = value.split(|&byte| byte == b',').collect();
        let [ssh, digest_git] = fields.as_slice() else {
            return None;
        };
        Some(Self {
            ssh: super::test_seconds(ssh, Self::PRODUCT.ssh)?,
            digest_git: super::test_seconds(digest_git, Self::PRODUCT.digest_git)?,
        })
    }

    /// 親が子の環境へ足す値(`parse_test` が同じ値に読み戻す字面)。
    pub fn test_value(self) -> String {
        format!(
            "{},{}",
            seconds_text(self.ssh),
            seconds_text(self.digest_git)
        )
    }
}

/// 秒を `(0|[1-9][0-9]*)(\.[0-9]{3})?` の字面にする(ミリ秒まで。上限の値はミリ秒までで読んだもの)。
fn seconds_text(value: Duration) -> String {
    let millis = value.as_millis();
    if millis.is_multiple_of(1000) {
        format!("{}", millis / 1000)
    } else {
        format!("{}.{:03}", millis / 1000, millis % 1000)
    }
}

/// 孫の起動と待ちが止まった理由。
#[derive(Debug)]
pub enum Launch {
    /// 起動の失敗か、待つ間の `OSError`。
    Os,
    /// 時間切れ(SIGKILL を送って回収した後)。
    Timeout,
    /// SIGINT(旧 Python の `KeyboardInterrupt`)。
    Interrupted,
}

/// 孫を 1 つ起動して待つ(旧版の子の `subprocess.run(args, stdin=DEVNULL, capture_output=True, timeout=…)`)。
/// 起動の前にも SIGINT の印を見る(旧 Python は、次の命令の境目で `KeyboardInterrupt` になる)。
pub fn launch(
    env: &PythonEnviron,
    args: &[Vec<u8>],
    timeout: Option<Duration>,
) -> Result<os::Completed, Launch> {
    if signals::take_interrupt() {
        return Err(Launch::Interrupted);
    }
    let command = os::ChildCommand {
        args,
        env,
        executable: None,
        input: None,
    };
    os::run(&command, timeout, &mut signals::take_interrupt).map_err(|error| match error {
        os::RunError::Timeout { .. } => Launch::Timeout,
        os::RunError::Interrupted => Launch::Interrupted,
        os::RunError::Spawn(_) | os::RunError::Os(_) => Launch::Os,
    })
}

/// `git -C D <SAFE_GIT の 24 語> <引数>`(確かめの子の git。`core.quotePath=false` を含まない)。
pub fn git_argv(directory: &[u8], args: &[&[u8]]) -> Vec<Vec<u8>> {
    let mut argv = vec![b"git".to_vec(), b"-C".to_vec(), directory.to_vec()];
    argv.extend(
        support::SAFE_GIT
            .iter()
            .map(|word| word.as_bytes().to_vec()),
    );
    argv.extend(args.iter().map(|arg| arg.to_vec()));
    argv
}

/// 確かめの子の手順の終わり方。
pub enum Outcome {
    /// 標準出力へ書く字面と、終了値。
    Exit { code: u8, stdout: Vec<u8> },
    /// SIGINT で自分を終える(旧 Python の、捕まえない `KeyboardInterrupt`)。
    Interrupted,
}

impl Outcome {
    /// 子の argparse が止めた結果(標準エラーの文は書かない。`-h` の help だけは標準出力へ書く)。
    pub fn from_parse(output: dev_workflow_core::CommandOutput) -> Self {
        Outcome::Exit {
            code: output.code.as_u8(),
            stdout: output.stdout,
        }
    }

    /// 標準出力に何も書かない終わり方。
    pub fn code(code: u8) -> Self {
        Outcome::Exit {
            code,
            stdout: Vec::new(),
        }
    }
}

/// 固定の上限の入口(`R4N_TEST_CHILD_LIMITS` を読まない)。`args` は `argv[0]` の後の引数。
pub fn run(helper: Helper, args: &[OsString]) -> ExitCode {
    ExitCode::new(run_inner(helper, args, ChildLimits::PRODUCT, false))
}

/// 検査用の入口。`value` は `R4N_TEST_CHILD_LIMITS` の値で、読んだ後に `os.environ` の写しから消す。
/// 形が違えば、何もせずに終了 2(親は `公開前のローカル照合が失敗した` で止まる)。
pub fn run_with_test_limits(helper: Helper, args: &[OsString], value: &[u8]) -> ExitCode {
    match ChildLimits::parse_test(value) {
        Some(limits) => ExitCode::new(run_inner(helper, args, limits, true)),
        None => ExitCode::USAGE,
    }
}

fn run_inner(helper: Helper, args: &[OsString], limits: ChildLimits, scrub: bool) -> u8 {
    // _PySignal_Init: SIGPIPE と SIGXFSZ を無視にし、SIGINT が既定なら捕まえる。
    signals::ignore_sigpipe_and_sigxfsz();
    signals::install_sigint();
    let mut env = PythonEnviron::from_process();
    if scrub {
        env.remove(CHILD_LIMITS_NAME.as_bytes());
    }
    let outcome = match helper {
        Helper::Origin => super::origin::main(&env, args, limits),
        Helper::Digest => super::digest::main(&env, args, limits),
    };
    // 手順の後(出力の前)に届いた SIGINT も、旧 Python は次の命令の境目で KeyboardInterrupt になる。
    let outcome = match outcome {
        Outcome::Exit { .. } if signals::take_interrupt() => Outcome::Interrupted,
        other => other,
    };
    match outcome {
        Outcome::Exit { code, stdout } => {
            if write_all(&stdout) {
                code
            } else {
                // 旧 Python は終わりの flush の失敗で 120 にする。
                120
            }
        }
        Outcome::Interrupted => signals::exit_by_sigint(),
    }
}

fn write_all(mut data: &[u8]) -> bool {
    while !data.is_empty() {
        match signals::write(1, data) {
            Ok(0) => return false,
            Ok(count) => data = &data[count..],
            // EINTR(4)は書き直す(旧 Python の書込みも信号の後に続ける)。
            Err(4) => {}
            Err(_) => return false,
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn argv0_must_match_exactly() {
        assert_eq!(
            Helper::from_argv0(OsStr::new("origin-repo.py")),
            Some(Helper::Origin)
        );
        assert_eq!(
            Helper::from_argv0(OsStr::new("git-config-digest.py")),
            Some(Helper::Digest)
        );
        for name in [
            "./origin-repo.py",
            "/x/origin-repo.py",
            "origin-repo",
            "git-config-digest.py ",
            "",
        ] {
            assert_eq!(Helper::from_argv0(OsStr::new(name)), None, "{name:?}");
        }
    }

    #[test]
    fn child_limits_round_trip_and_reject_wrong_forms() {
        let limits = ChildLimits::parse_test(b"2,1.5").unwrap();
        assert_eq!(limits.ssh, Duration::from_secs(2));
        assert_eq!(limits.digest_git, Duration::from_millis(1500));
        assert_eq!(limits.test_value(), "2,1.500");
        assert_eq!(
            ChildLimits::parse_test(limits.test_value().as_bytes()),
            Some(limits)
        );
        let small = ChildLimits::parse_test(b"0.1,9.999").unwrap();
        assert_eq!(small.test_value(), "0.100,9.999");
        for bad in [
            &b""[..],
            b"2",
            b"2,2,2",
            b"10,1",
            b"1,10",
            b"01,1",
            b"1,0",
            b"1,1.0001",
        ] {
            assert_eq!(ChildLimits::parse_test(bad), None, "{bad:?}");
        }
    }
}
