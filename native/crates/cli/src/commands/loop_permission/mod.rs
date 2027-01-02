//! 無人ループの許可の仲介(旧 `plugins/dev-workflow/skills/ship-task/scripts/loop-permission.py`)の移植(R4P-1 #601・R4P-2 #602)。
//! 開発用ソースで、製品の登録表にはつなげない(検査専用の入口 `examples/loop_permission_contract.rs` だけが使う)。
//!
//! - 判定(引数なし)と、保護パスの確かめ(`--is-protected <パス>`)。
//! - 起動する子は、`git` の 3 つの形と、origin の確かめ(自分の実行物を `argv[0]` = `origin-repo.py` で起動する)だけ。
//!   入口は、`main` の最初で `argv[0]` を見て `publish_guard::helper` へ入る。
//! - 応答は、判定と記録が終わった後に、1 回で書く。旧版が応答を出さずに落ちる入力と、途中の異常終了は、`deny`・終了 0 に
//!   する。標準エラーには何も書かない。
//! - 判定の起動の形は hook(`python3 -I -B -c <読み込み器> … hook`)なので、`PYTHON*` を読まない。`--is-protected` の形は
//!   `python3 -B` なので、起動を止める `PYTHONHASHSEED`・`PYTHONINTMAXSTRDIGITS` だけを読む。
//! - Python の値・JSON・例外・出力の部品は S2E(`environment_guard`)、パスの解決と時刻は R4H(`host_check`)のものを使う。
//! - 比較だけに使う差し込み(時刻・わざと起こす異常終了)は、[`Probe`] の引数で受け取る。既定の [`Plain`] は何もしない。
pub mod bash;
mod char_tables;
pub mod chars;
mod effect;
pub mod environment;
mod fold;
mod gh;
mod git;
mod git_child;
pub mod input;
pub mod lex;
pub mod output;
pub mod paths;
mod place;
pub mod scripts;
pub mod transfer;
pub mod words;

use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::Cps;
use crate::commands::environment_guard::pystr::{cps, decode_fs, truncate};
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::runtime::{
    INT_MAX_STR_DIGITS_FATAL, PyStream, StreamKind, finalize, int_max_str_digits_from,
};
use crate::commands::environment_guard::startup::{
    HASH_SEED_FATAL, directory_fatal, hash_seed_is_valid,
};
use crate::commands::host_check::localtime::{import_time, probe_date};
use crate::commands::host_check::runtime::{self as host, Cx, HostEnv, Inject};
use dev_workflow_platform::environment_guard as os;
use input::{Environ, Settings};
use output::Verdict;
use paths::{
    Ctx, Located, Outcome, Stop, eq, git_named, inside, is_protected, one_of, other, text,
};
use std::ffi::OsString;
use std::fs::File;
use std::io::{IsTerminal, Write};
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::panic::{AssertUnwindSafe, catch_unwind};

/// 旧版の `main` のフレームの再帰の深さ(hook の起動の形)。
pub const MAIN_DEPTH: usize = 8;

/// 差し込みの地点。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Point {
    Decide,
    Record,
    IsProtected,
}

/// 差し込みの取り決め。既定の実装は何もしない。
pub trait Probe {
    /// 記録の時刻(UNIX 時刻の秒)。
    fn now(&self) -> i64 {
        host::Plain.now()
    }

    fn at(&self, _point: Point) {}

    /// 判定に使う環境変数。
    fn environ(&self) -> Environ {
        Environ::from_process()
    }
}

/// 何もしない差し込み。
pub struct Plain;

impl Probe for Plain {}

/// 判定 1 回の結果。
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Judged {
    pub exit: u8,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
    /// 記録のファイルへ書いた分。書かなければ `None`。
    pub record: Option<Vec<u8>>,
    /// `SIGINT` で止まったか(応答は無い)。
    pub interrupted: bool,
    /// 判定を最後まで行えなかったか(応答は決まった文の `deny`)。
    pub unfinished: bool,
}

impl Judged {
    fn stopped(stop: &Stop) -> Self {
        match stop {
            Stop::Interrupt => Self {
                exit: 130,
                interrupted: true,
                ..Self::default()
            },
            _ => Self {
                stdout: output::unfinished_response(),
                unfinished: true,
                ..Self::default()
            },
        }
    }
}

/// 標準入力の中身と環境変数から、判定・記録・応答の組み立てまでを行う(旧版の `main`)。応答は書かない。
/// `raw` が `Err` なら、旧版は判定を始める前に落ちている。
pub fn judge(raw: Result<&[u8], Stop>, environ: &Environ, probe: &dyn Probe) -> Judged {
    let main = || -> Outcome<Judged> {
        // 時刻帯の誤りの `import time` の失敗。旧版は、標準入力を読む前に落ちる。
        import_time(&environ.host, host::Plain.now()).map_err(|_| Stop::Crash)?;
        let judged = run_main(raw?, environ, probe)?;
        host::check_signals()?;
        Ok(judged)
    };
    match catch_unwind(AssertUnwindSafe(main)) {
        Ok(Ok(judged)) => judged,
        Ok(Err(stop)) => Judged::stopped(&stop),
        Err(_) => Judged::stopped(&Stop::Crash),
    }
}

fn run_main(raw: &[u8], environ: &Environ, probe: &dyn Probe) -> Outcome<Judged> {
    let settings = input::load_env(environ, MAIN_DEPTH + 1)?;
    let input = input::load_input(raw, MAIN_DEPTH)?;
    let verdict = match (&settings, &input) {
        (None, _) => Verdict::deny(cps("環境変数が無い(か許可リストが読めない)"), Vec::new()),
        (_, None) => Verdict::deny(cps("入力の JSON が読めない"), Vec::new()),
        (Some(settings), Some(input)) => {
            probe.at(Point::Decide);
            decide(input, settings, &environ.host, MAIN_DEPTH + 1)?
        }
    };
    let stdout = output::response(&verdict, MAIN_DEPTH + 1)?;
    let mut record = None;
    if !environ.permlog.is_empty() {
        probe.at(Point::Record);
        let field = |name: &str| {
            let found = input.as_ref().and_then(|input| input.get_str(name));
            found.cloned().unwrap_or(PyValue::None)
        };
        let time =
            probe_date(&environ.host, probe.now(), host::Plain.now()).map_err(|_| Stop::Crash)?;
        let line = output::record_line(
            &verdict,
            time,
            field("tool_name"),
            field("cwd"),
            MAIN_DEPTH + 1,
        )?;
        record = output::append_record(&environ.permlog, &line);
    }
    Ok(Judged {
        stdout,
        record,
        ..Judged::default()
    })
}

/// 旧版の `decide`。`Denied` と、`OSError`・`ValueError` は `deny` にする。
fn decide(input: &PyDict, settings: &Settings, env: &HostEnv, d: usize) -> Outcome<Verdict> {
    let string = |name: &str| {
        let value = input.get_str(name).and_then(PyValue::as_str);
        value.map(|value| value.as_codepoints())
    };
    let tool_input = input.get_str("tool_input").and_then(PyValue::as_dict);
    let (Some(tool), Some(tool_input), Some(cwd)) = (
        string("tool_name"),
        tool_input,
        string("cwd").filter(|cwd| !cwd.is_empty()),
    ) else {
        return Ok(Verdict::deny(
            cps("入力の形が違う(tool_name・tool_input・cwd)"),
            Vec::new(),
        ));
    };
    let cx = Cx {
        inject: &host::Plain,
        env,
    };
    // 旧版の `Ctx(env, cwd)` は `try` の外なので、ここの例外は捕まえられない。
    let mut ctx = Ctx::new(settings, &cx, cwd, d + 2).map_err(outside_try)?;
    let mut subject = Vec::new();
    match judge_tool(&mut ctx, d, tool, tool_input, &mut subject) {
        Ok(()) => Ok(Verdict {
            denied: ctx.pending_denial().map(|found| (found.kind, found.reason)),
            subject,
        }),
        Err(Stop::Denied(found)) => Ok(Verdict {
            denied: Some((found.kind, found.reason)),
            subject,
        }),
        Err(Stop::Caught(error)) => {
            let message = error.message.as_codepoints();
            Ok(Verdict::deny(
                text(["判定できない: ".into(), message.into()]),
                subject,
            ))
        }
        Err(stop) => Err(stop),
    }
}

fn outside_try(error: PyException) -> Stop {
    match Stop::from(error) {
        Stop::Caught(_) => Stop::Crash,
        stop => stop,
    }
}

/// 道具ごとの判定(旧版の `decide` の `try` の中)。`subject` は、決まった時点で入れる。
fn judge_tool(
    ctx: &mut Ctx<'_>,
    d: usize,
    tool: &[u32],
    input: &PyDict,
    subject: &mut Cps,
) -> Outcome<()> {
    let refuse_tool = |what: &str, value: &[u32]| {
        Err(other(text([
            tool.into(),
            what.into(),
            truncate(value, 200).into(),
        ])))
    };
    if one_of(tool, &["Write", "Edit", "MultiEdit", "NotebookEdit"]) {
        let key = if eq(tool, "NotebookEdit") {
            "notebook_path"
        } else {
            "file_path"
        };
        let target = input.get_str(key).and_then(PyValue::as_str);
        let Some(target) = target.map(|target| target.as_codepoints()) else {
            return Err(paths::refuse(&format!("{key} が無い")));
        };
        if target.is_empty() {
            return Err(paths::refuse(&format!("{key} が無い")));
        }
        *subject = target.to_vec();
        let Located { loc, full, link } = ctx.locate(d + 1, &ctx.resolve(target, false)?)?;
        if !(inside(&loc, &ctx.wt) && inside(&full, &ctx.wt)) {
            return refuse_tool(" の対象がイテレーションの worktree の外: ", target);
        }
        let rel = ctx.rel(&loc);
        if link || !ctx.in_w(&rel, false) || git_named(&rel) {
            if !is_protected(&rel) {
                return refuse_tool(" の対象が W の外: ", &rel);
            }
            ctx.protected(text([
                tool.into(),
                " の対象が保護パスの下で W の外: ".into(),
                truncate(&rel, 200).into(),
            ]));
        }
        Ok(())
    } else if one_of(tool, &["Read", "Glob", "Grep"]) {
        let key = if eq(tool, "Read") {
            "file_path"
        } else {
            "path"
        };
        let target = match input.get_str(key).filter(|target| target.truthy()) {
            None => ctx.cwd.clone(),
            Some(PyValue::Str(target)) => target.as_codepoints().to_vec(),
            Some(_) => return Err(paths::refuse(&format!("{key} が文字列でない"))),
        };
        subject.clone_from(&target);
        let full = ctx.realpath(d, &ctx.resolve(&target, false)?)?;
        if !inside(&full, &ctx.pr) {
            return refuse_tool(" の対象がプラグインルートの外: ", &target);
        }
        Ok(())
    } else if eq(tool, "Bash") {
        let Some(command) = input.get_str("command").and_then(PyValue::as_str) else {
            return Err(paths::refuse("command が無い"));
        };
        *subject = command.as_codepoints().to_vec();
        match input.get_str("dangerouslyDisableSandbox") {
            None | Some(PyValue::Bool(false)) => {}
            Some(PyValue::Bool(true)) => {
                return Err(paths::refuse("dangerouslyDisableSandbox が true"));
            }
            Some(_) => {
                return Err(paths::refuse("dangerouslyDisableSandbox が boolean でない"));
            }
        }
        bash::decide_bash(ctx, d + 1, command.as_codepoints())
    } else {
        Err(paths::refuse_with("扱わないツール: ", tool))
    }
}

// ---------------------------------------------------------------- プロセスの入口

/// 標準入出力の 1 本を、`write(2)` を直接呼ぶ `File` と `st_blksize` にする。
fn raw_sink(fd: impl AsFd) -> std::io::Result<(File, usize)> {
    let file = File::from(fd.as_fd().try_clone_to_owned()?);
    let blksize = file
        .metadata()
        .map_or(0, |meta| usize::try_from(meta.blksize()).unwrap_or(0));
    Ok((file, blksize))
}

/// 標準入力・標準出力・標準エラーが、それぞれフォルダか(旧 Python は起動の時点で止まる)。
fn standard_directories() -> [bool; 3] {
    let is_directory = |fd: std::os::fd::BorrowedFd<'_>| {
        os::fstat(fd).is_ok_and(|stat| stat.kind() == os::S_IFDIR)
    };
    [
        is_directory(std::io::stdin().as_fd()),
        is_directory(std::io::stdout().as_fd()),
        is_directory(std::io::stderr().as_fd()),
    ]
}

/// プロセスの引数・環境・標準入出力で、起動から終了までを動かす。戻り値は終了コード。
pub fn run_process(args: &[OsString], probe: &dyn Probe) -> u8 {
    // 異常終了の文には入力の値が入りうるので、出さない。
    std::panic::set_hook(Box::new(|_| {}));
    let args: Vec<Cps> = args.iter().map(|arg| decode_fs(arg.as_bytes())).collect();
    if args.first().is_some_and(|arg| eq(arg, "--is-protected")) {
        return catch_unwind(AssertUnwindSafe(|| run_is_protected(&args, probe))).unwrap_or(101);
    }
    let _ = os::ignore_parent_signals();
    let _ = os::install_sigint_handler();
    let started = catch_unwind(|| !standard_directories().contains(&true)).unwrap_or(false);
    let raw = if started {
        input::read_stdin()
    } else {
        Err(Stop::Crash)
    };
    let raw = raw.as_deref().map_err(Clone::clone);
    // 旧 Python が起動の時に足す `LC_CTYPE` を、子にも渡す。
    os::coerce_c_locale();
    let judged = judge(raw, &probe.environ(), probe);
    write_judged(&judged)
}

fn write_judged(judged: &Judged) -> u8 {
    let (Ok((mut out_file, out_block)), Ok((mut err_file, err_block))) =
        (raw_sink(std::io::stdout()), raw_sink(std::io::stderr()))
    else {
        return 1;
    };
    let tty = std::io::stdout().is_terminal();
    let mut stdout = PyStream::new(&mut out_file, StreamKind::Stdout, false, out_block, tty);
    let mut stderr = PyStream::new(&mut err_file, StreamKind::Stderr, false, err_block, false);
    if judged.interrupted || os::take_sigint() {
        let _ = stderr.write_text(&host::keyboard_interrupt().uncaught_report());
        let _ = stderr.flush();
        return u8::try_from(os::die_by_sigint()).unwrap_or(130);
    }
    let _ = stderr.write_text(&decode_fs(&judged.stderr));
    if judged.unfinished {
        // 旧版が落ちる入力では、書けなくても標準エラーに何も出さない。
        let _ = stdout.write_text(&decode_fs(&judged.stdout));
        let _ = stdout.flush();
        return judged.exit;
    }
    let written = stdout.write_text(&decode_fs(&judged.stdout));
    let status = match written {
        Ok(()) => i32::from(judged.exit),
        Err(error) => {
            let _ = stderr.write_text(&error.uncaught_report());
            1
        }
    };
    let status = finalize(&mut stdout, &mut stderr).unwrap_or(status);
    u8::try_from(status).unwrap_or(1)
}

/// `import time` で起きた例外の呼出履歴の行。`time` を最初に読むのは、旧版の 36 行目の `import subprocess` の中。
/// パスは固定名にする(2026-11-11 17:58 の全コマンド共通の決定)。
const IMPORT_TIME_FRAME: &str = "  File \"loop-permission.py\", line 36, in <module>
    import subprocess
  File \"subprocess.py\", line 47, in <module>
    import time
";

/// `python3 -B loop-permission.py --is-protected <パス>` の起動から終了まで。0 は保護パスの下、1 は下でない、2 は使い方の誤り。
fn run_is_protected(args: &[Cps], probe: &dyn Probe) -> u8 {
    let environ = Environ::from_process();
    let var = |name: &str| std::env::var_os(name);
    if !hash_seed_is_valid(var("PYTHONHASHSEED").as_deref().map(OsStrExt::as_bytes)) {
        return config_fatal(HASH_SEED_FATAL);
    }
    let digits = var("PYTHONINTMAXSTRDIGITS");
    if int_max_str_digits_from(digits.as_deref().map(OsStrExt::as_bytes)).is_err() {
        return config_fatal(INT_MAX_STR_DIGITS_FATAL);
    }
    let _ = os::ignore_parent_signals();
    let _ = os::install_sigint_handler();
    if let Some(diagnostic) = directory_fatal(standard_directories(), os::current_thread_id()) {
        let _ = std::io::stderr().write_all(diagnostic.as_bytes());
        return 1;
    }
    let (Ok((mut out_file, out_block)), Ok((mut err_file, err_block))) =
        (raw_sink(std::io::stdout()), raw_sink(std::io::stderr()))
    else {
        return 1;
    };
    let mut stdout = PyStream::new(&mut out_file, StreamKind::Stdout, false, out_block, false);
    let mut stderr = PyStream::new(&mut err_file, StreamKind::Stderr, false, err_block, false);
    let (status, report) = if let Err(error) = import_time(&environ.host, host::Plain.now()) {
        let mut report = cps("Traceback (most recent call last):\n");
        report.extend(cps(IMPORT_TIME_FRAME));
        report.extend(cps(&format!("{}: ", error.type_name)));
        report.extend_from_slice(error.message.as_codepoints());
        report.push(0x0a);
        (1, report)
    } else if let [_, rel] = args {
        probe.at(Point::IsProtected);
        (i32::from(!is_protected(rel)), Vec::new())
    } else {
        let usage = "使い方: loop-permission.py --is-protected <管理ルート相対パス>\n";
        (2, cps(usage))
    };
    let status = match stderr.write_text(&report) {
        Ok(()) => status,
        Err(error) => {
            let _ = stderr.write_text(&error.uncaught_report());
            1
        }
    };
    if os::take_sigint() {
        let _ = stderr.write_text(&host::keyboard_interrupt().uncaught_report());
        let _ = stderr.flush();
        return u8::try_from(os::die_by_sigint()).unwrap_or(130);
    }
    let status = finalize(&mut stdout, &mut stderr).unwrap_or(status);
    u8::try_from(status).unwrap_or(1)
}

/// 起動を止める環境変数の誤り。旧 Python は `SIGPIPE` を無視にする前に書くので、受け継いだ扱いに戻してから書く。
fn config_fatal(text: &str) -> u8 {
    if os::inherited_sigpipe() != Some(os::Disposition::Ignore) {
        let _ = os::signal_set_default(os::SIGPIPE);
    }
    let _ = std::io::stderr().write_all(text.as_bytes());
    1
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;
    use std::path::PathBuf;

    /// テスト用の作業フォルダ。名前は作れた物だけを使い、終わりに自分の物だけを消す。
    pub struct Scratch(PathBuf);

    impl Scratch {
        pub fn new(name: &str) -> Self {
            static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
            let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            let path = std::env::temp_dir().join(format!("r4p-{name}-{}-{n}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(std::fs::canonicalize(&path).unwrap())
        }

        pub fn path(&self, rel: &str) -> PathBuf {
            self.0.join(rel)
        }

        fn text(&self, rel: &str) -> String {
            self.path(rel).to_str().unwrap().to_owned()
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// 深い入れ子とリンクの連なりを、検査の構成の大きな枠でも流せるスタックで流す。
    pub fn with_big_stack(test: impl FnOnce() + Send + 'static) {
        let thread = std::thread::Builder::new().stack_size(256 * 1024 * 1024);
        thread.spawn(test).unwrap().join().unwrap();
    }

    /// `wt`(作業フォルダ)と `pr`(プラグインルート)を持つ場面。
    struct Scene {
        scratch: Scratch,
        allow: String,
        /// 設定とスクリプトの比較の、保持した 4 つの値(控え・その値・照合器・その値)。
        held: Option<[String; 4]>,
    }

    impl Scene {
        fn new(name: &str) -> Self {
            // 機械を起動した後の最初の `git` は、判定の時間の上限(3 秒)より長くかかる機械がある。上限の外で先に 1 回動かす。
            static WARM: std::sync::Once = std::sync::Once::new();
            WARM.call_once(|| {
                let git = std::process::Command::new("git").arg("--version").output();
                assert!(git.unwrap().status.success());
            });
            let scratch = Scratch::new(name);
            for rel in ["wt/.claude/reviews/d", "wt/.git", "wt/sub", "pr", "out"] {
                std::fs::create_dir_all(scratch.path(rel)).unwrap();
            }
            for rel in ["wt/in", "pr/f", "out/f", "wt/.claude/reviews/r"] {
                std::fs::write(scratch.path(rel), b"").unwrap();
            }
            let link = |to: &str, rel: &str| {
                std::os::unix::fs::symlink(scratch.path(to), scratch.path(rel)).unwrap();
            };
            link("out/f", "wt/escape");
            link("wt/sub", "wt/folder");
            Self {
                scratch,
                allow: r#"[{"kind":"all"}]"#.to_owned(),
                held: None,
            }
        }

        fn environ(&self) -> Environ {
            let entries = [
                ("DEV_WORKFLOW_LOOP_WORKTREE", self.scratch.text("wt")),
                ("DEV_WORKFLOW_LOOP_PLUGIN_ROOT", self.scratch.text("pr")),
                ("DEV_WORKFLOW_LOOP_PERMLOG", self.scratch.text("log")),
                ("DEV_WORKFLOW_LOOP_ALLOW", self.allow.clone()),
                ("TZ", "UTC0".to_owned()),
                // 無いと、Mac では `/usr/bin/git`(本物の git を探してから起動する中継ぎのコマンド)を使い、探す時間が上限に入る。
                ("PATH", std::env::var("PATH").unwrap()),
            ];
            let entry = |(name, value): (&str, String)| (name.into(), value.into_bytes());
            let mut entries = entries.map(entry).to_vec();
            if let Some(held) = &self.held {
                let names = ["STATE", "SHA256", "GUARD", "GUARD_SHA256"];
                let names = names.map(|name| format!("DEV_WORKFLOW_ENV_{name}").into_bytes());
                entries.extend(names.into_iter().zip(held.clone().map(String::into_bytes)));
            }
            Environ::new(entries, None)
        }

        fn judge(&self, tool: &str, input: serde_json::Value, probe: &dyn Probe) -> Judged {
            let input = serde_json::json!({
                "tool_name": tool, "tool_input": input, "cwd": self.scratch.text("wt"),
            });
            judge(Ok(input.to_string().as_bytes()), &self.environ(), probe)
        }

        /// 応答の種類と理由。`allow` は空の文字列。
        fn run(&self, tool: &str, input: serde_json::Value) -> String {
            let judged = self.judge(tool, input, &Plain);
            assert_eq!(judged.exit, 0);
            let record: serde_json::Value =
                serde_json::from_slice(&judged.record.unwrap()).unwrap();
            let kind = record["kind"].as_str().unwrap_or("");
            let reason = record["reason"].as_str().unwrap();
            format!("{kind} {reason}")
                .replace(&self.scratch.text(""), "")
                .trim()
                .to_owned()
        }

        fn bash(&self, command: &str) -> String {
            let command = command.replace("<T>", self.scratch.text("").trim_end_matches('/'));
            self.run("Bash", serde_json::json!({ "command": command }))
        }
    }

    #[test]
    fn the_accepted_commands_are_allowed() {
        let scene = Scene::new("allow");
        for command in [
            "echo a 2>&1 >o 2>>p",
            "echo a &>o | cat <in",
            "cat <<T>/pr/f >/dev/null",
            "LC_ALL=C CDPATH= npm test",
            "export LANG=C",
            "sed -n '1,$p' in",
            "sed -i -e s,a,b,g in",
            "awk '{print $0}' in",
            "find . -name x",
            "mkdir sub/new",
            "mkdir .claude/reviews",
            "rm -rf .claude/reviews/d",
            "cp in sub",
            "mv in .claude/reviews/r",
            "tee -a new",
            "command -v git",
            "bash -c 'echo a'",
            "echo @{upstream}",
            "CDPATH= cd -P -- <T>/pr && pwd -P",
            "CDPATH= cd -P -- <T>/wt/sub && echo a || touch b; ls",
        ] {
            assert_eq!(scene.bash(command), "", "{command}");
        }
    }

    #[test]
    fn the_refusals_have_the_legacy_reasons() {
        let scene = Scene::new("deny");
        for (command, reason) in [
            ("echo $X", "other 単引用符の外の $ かバッククォート"),
            ("echo a &", "other 単独の & か &>>"),
            ("echo a &&", "other 空のコマンド(演算子の前後が空)"),
            ("echo >", "other リダイレクトの先が無い"),
            ("ls *", "other 引用符の外のグロブ: *"),
            ("X=1 ls", "other 代入を許さない環境変数の名: X"),
            ("time ls", "other 追跡しない予約語の前置き: time"),
            ("command cd sub", "other 追跡しないディレクトリ移動: cd"),
            ("cd sub", "other 決まった形でない cd"),
            ("env ls", "other env ラッパーを受け付けない"),
            (
                "/bin/git log",
                "other Git/GH の path ラッパーを受け付けない",
            ),
            (
                "bash -c 'echo a && git log'",
                "other bash -c 経由の Git/GH を受け付けない",
            ),
            (
                "echo a | gh pr list",
                "other gh に pipe の stdin を渡せない",
            ),
            (
                "sed s/a/b/w in",
                "other sed の read/write/execute または未知の script",
            ),
            (
                "sed -ibak p in",
                "other sed の in-place 接尾辞を受け付けない",
            ),
            (
                "find . -delete",
                "other find の書き込み/実行 action を受け付けない: -delete",
            ),
            ("awk 1 in", "other awk の任意 program を受け付けない"),
            (
                "echo a >../o",
                "other リダイレクトの先がイテレーションの worktree の外: wt/../o",
            ),
            (
                "echo a >escape",
                "other リダイレクトの先がイテレーションの worktree の外: wt/escape",
            ),
            (
                "cat escape",
                "other パスがイテレーションの worktree とプラグインルートの外: wt/escape",
            ),
            (
                "cat .git/config",
                "other パスが保護パスの下で W の外: .git/config",
            ),
            (
                "touch .git/x",
                "protected touch の対象が保護パスの下で W の外: .git/x",
            ),
            (
                "rm -r .claude",
                "protected rm の対象が保護パスの下で W の外: .claude; 再帰削除の子孫が保護パスの下で W の外: .claude/reviews",
            ),
            (
                "rm -rf <T>/wt",
                "other rm の対象がイテレーションの worktree 自体: wt",
            ),
            ("rm -x in", "other rm のオプションを受け付けない: -x"),
            ("cp in", "other cp の行き先が無い"),
            (
                "touch .git/x && touch .npmrc",
                "protected touch の対象が保護パスの下で W の外: .git/x; touch の対象が保護パスの下で W の外: .npmrc",
            ),
            (
                "CDPATH= cd -P -- <T>/wt/sub && touch ../.git/x; rm ../in",
                "other touch の対象が保護パスの下で W の外: .git/x; パスがイテレーションの worktree とプラグインルートの外: wt/../in",
            ),
        ] {
            let found = scene.bash(command);
            assert!(found.ends_with(reason), "{command}: {found}");
        }
    }

    #[test]
    fn recursive_removal_checks_every_descendant() {
        let scene = Scene::new("recursive");
        assert_eq!(scene.bash("rm -r sub"), "");
        std::fs::create_dir_all(scene.scratch.path("wt/sub/a/.husky")).unwrap();
        let found = scene.bash("rm -r sub");
        assert_eq!(
            found,
            "protected 再帰削除の子孫が保護パスの下で W の外: sub/a/.husky"
        );
        assert_eq!(scene.bash("rm sub"), "");
        // 末尾の `/` は、リンクでなくリンク先を消す。
        assert_eq!(scene.bash("rm -r folder"), "");
        assert_eq!(scene.bash("rm -r folder/"), found);
    }

    #[test]
    fn git_is_limited_to_fixed_forms() {
        let scene = Scene::new("git");
        for command in [
            "git status",
            "git -c core.fsmonitor= --no-pager log -5 --format=%H",
            "git -C sub diff --cached",
            "git symbolic-ref -q HEAD",
            "git remote get-url --all origin",
            "git ls-remote origin refs/heads/main",
            "git switch --no-track -c task/a",
            "git reflog show --format=%H refs/stash",
            "git hash-object in",
            "git format-patch -1 -o .claude/reviews/p",
            "git commit -F .claude/reviews/r",
            "GIT_NO_LAZY_FETCH=1 git status",
        ] {
            assert_eq!(scene.bash(command), "", "{command}");
        }
        for (command, reason) in [
            ("git", "other Git の subcommand が無い"),
            ("git *", "other 引用符の外のグロブ: *"),
            (
                "git -c a=b status",
                "other Git -c の key=value を受け付けない",
            ),
            ("git -C", "other Git -C の行き先が無い"),
            (
                "git -C <T>/out status",
                "other パスがイテレーションの worktree とプラグインルートの外: out",
            ),
            (
                "git --exec-path=/x status",
                "other Git の global option を受け付けない: --exec-path=/x",
            ),
            (
                "git log --output=x",
                "other Git log の option を受け付けない: --output=x",
            ),
            (
                "git config a b",
                "other Git の直接状態変更を受け付けない: config",
            ),
            (
                "git switch main",
                "other Git switch は task/ の --no-track -c だけ",
            ),
            (
                "git switch -c task/a..b",
                "other Git switch は task/ の --no-track -c だけ",
            ),
            ("git add .", "other Git の広域 pathspec を受け付けない"),
            (
                "git add sub",
                "other Git のディレクトリ pathspec を受け付けない",
            ),
            (
                "git add 'a*'",
                "other Git の magic/glob pathspec を受け付けない",
            ),
            (
                "git add in",
                "other Git の pathspec が index/HEAD の通常ファイル 1 件と整合しない",
            ),
            (
                "git reset HEAD",
                "other Git reset の暗黙の全体操作を受け付けない",
            ),
            ("git commit -m a", "other Git commit は reviews の -F だけ"),
            (
                "git push origin main",
                "other Git push の親が固定した送信先が無い",
            ),
            ("git fetch", "other Git の subcommand を受け付けない: fetch"),
            (
                "GIT_NO_LAZY_FETCH=0 git status",
                "other GIT_NO_LAZY_FETCH の値は 1 だけ",
            ),
        ] {
            assert_eq!(scene.bash(command), reason, "{command}");
        }
    }

    #[test]
    fn git_runs_only_where_no_other_repository_can_be_found() {
        let scene = Scene::new("place");
        let foreign = "other Git の作業フォルダに別のリポジトリの形がある";
        let changed = "other Git の作業フォルダの中身を、同じ行の別の部分が変えうる";
        assert_eq!(scene.bash("git -C sub status; echo a"), "");
        assert_eq!(scene.bash("touch sub/x; git status"), "");
        assert_eq!(scene.bash("touch sub/HEAD; git -C sub status"), changed);
        for name in ["HEAD", "objects", "refs"] {
            assert_eq!(scene.bash("git -C sub status"), "", "{name} の前");
            std::fs::create_dir(scene.scratch.path(&format!("wt/sub/{name}"))).unwrap();
        }
        assert_eq!(scene.bash("git -C sub status"), foreign);
        assert_eq!(scene.bash("git status"), "");
        std::fs::write(scene.scratch.path("pr/f.py"), b"").unwrap();
        assert_eq!(scene.bash("python3 <T>/pr/f.py --dir ."), "");
        assert_eq!(scene.bash("python3 <T>/pr/f.py --dir sub"), foreign);
        assert_eq!(scene.bash("python3 <T>/pr/f.py --any=sub"), foreign);
    }

    #[test]
    fn gh_is_limited_to_fixed_forms() {
        let scene = Scene::new("gh");
        let create = "gh pr create -R a/b --base main --head task/a --title t --body-file -";
        for command in [
            "gh auth status",
            "gh repo view a/b --json isPrivate -q .isPrivate",
            "gh pr view 12 --json state",
            &format!("{create} <.claude/reviews/r"),
        ] {
            assert_eq!(scene.bash(command), "", "{command}");
        }
        for (command, reason) in [
            (
                "gh repo view a/b --json name -q .url",
                "gh repo view の argv を受け付けない",
            ),
            (
                "gh pr view x --json state",
                "gh の subcommand を受け付けない",
            ),
            ("gh pr merge 1", "gh の subcommand を受け付けない"),
            (
                "gh pr create --body-file a",
                "gh pr create は --body-file - だけ",
            ),
            (
                &format!("{create} --web"),
                "gh pr create の flag を受け付けない",
            ),
            (create, "gh pr create の stdin は reviews の 1 ファイルだけ"),
            (
                &format!("{create} <in"),
                "reviews の入力が通常ファイルでない",
            ),
        ] {
            assert_eq!(scene.bash(command), format!("other {reason}"), "{command}");
        }
    }

    #[test]
    fn the_environment_check_needs_the_held_files() {
        use crate::commands::environment_guard::fsio::sha;
        let mut scene = Scene::new("environment");
        // 許可リストが空でも、保持した値に一致する形だけは通る。
        scene.allow = "[]".to_owned();
        let (guard, state) = (scene.scratch.text("out/f"), scene.scratch.text("out/s"));
        std::fs::write(&guard, b"guard").unwrap();
        std::fs::write(&state, b"state").unwrap();
        scene.held = Some([state.clone(), sha(b"state"), guard.clone(), sha(b"guard")]);
        let words = |loader: &str, last: &str| {
            format!(
                "python3 -I -B -c '{loader}' {} {guard} verify --state {state} --expect-sha256 {last}",
                sha(b"guard")
            )
        };
        let good = words(environment::LOADER, &sha(b"state"));
        let fixed = "other 環境照合器は固定本文と保持引数の verify だけ";
        assert_eq!(scene.bash(&good), "");
        assert_eq!(scene.bash(&words("pass", &sha(b"state"))), fixed);
        assert_eq!(
            scene.bash(&words(environment::LOADER, &sha(b"guard"))),
            fixed
        );
        assert_eq!(
            scene.bash(&format!("LANG=C {good}")),
            "other 環境照合器に代入・リダイレクトを付けない"
        );
        std::fs::write(&state, b"other").unwrap();
        assert_eq!(scene.bash(&good), "other 環境の控えが保持 hash と違う");
    }

    #[test]
    fn places_that_differ_for_each_process_are_refused() {
        let scene = Scene::new("fixed");
        let reason = "other プロセスごとに行き先が変わる場所を通るパス: ";
        std::os::unix::fs::symlink("/proc/self", scene.scratch.path("wt/self")).unwrap();
        for command in ["cat /proc/self/cwd/in", "cat /dev/fd/3", "cat self/cwd/in"] {
            assert!(scene.bash(command).starts_with(reason), "{command}");
        }
    }

    #[test]
    fn the_allow_list_is_read_in_order() {
        let mut scene = Scene::new("rules");
        let crash = "other 判定を最後まで行えない";
        for (allow, command, expected) in [
            (
                r#"[{"kind":"prefix","words":["npm","test"]}]"#,
                "npm test a",
                "allow",
            ),
            (
                r#"[{"kind":"prefix","words":["npm","test"]}]"#,
                "npm",
                "deny",
            ),
            (r#"[{"kind":"exact","words":["ls"]}]"#, "ls", "allow"),
            (r#"[{"kind":"exact","words":["ls"]}]"#, "ls a", "deny"),
            (r#"[{"kind":"prefix","words":0}]"#, "ls", "allow"),
            (r#"[{"kind":"prefix","words":{}}]"#, "ls", "allow"),
            (r#"[{"kind":"prefix","words":"ls"}]"#, "ls", "deny"),
            (r#"[{"kind":"exact","words":1}]"#, "ls", "deny"),
            (r#"[{"kind":"prefix","words":1}]"#, "ls", crash),
            (
                r#"[{"kind":"prefix","words":true},{"kind":"all"}]"#,
                "ls",
                crash,
            ),
            (
                r#"[{"kind":"all"},{"kind":"prefix","words":1}]"#,
                "ls",
                "allow",
            ),
            (r#"[{"kind":1}]"#, "ls", "deny"),
        ] {
            scene.allow = allow.to_owned();
            let input = serde_json::json!({ "command": command });
            let judged = scene.judge("Bash", input, &Plain);
            let stdout = String::from_utf8(judged.stdout).unwrap();
            let found = match () {
                () if judged.unfinished => {
                    assert_eq!(judged.record, None);
                    crash
                }
                () if stdout.contains(r#""behavior": "allow""#) => "allow",
                () => "deny",
            };
            assert_eq!(found, expected, "{allow} {command}");
        }
    }

    #[test]
    fn file_tools_are_limited_to_the_state_files_and_the_plugin_root() {
        let scene = Scene::new("tools");
        let write =
            |tool: &str, key: &str, path: &str| scene.run(tool, serde_json::json!({ key: path }));
        assert_eq!(write("Write", "file_path", ".claude/reviews/x"), "");
        assert_eq!(write("Edit", "file_path", ".claude/grasp.md"), "");
        assert_eq!(
            write("NotebookEdit", "notebook_path", ".claude/reviews/n"),
            ""
        );
        for (tool, key, path, expected) in [
            (
                "Write",
                "file_path",
                "in",
                "other Write の対象が W の外: in",
            ),
            (
                "Write",
                "file_path",
                ".git/x",
                "protected Write の対象が保護パスの下で W の外: .git/x",
            ),
            (
                "NotebookEdit",
                "file_path",
                "in",
                "other notebook_path が無い",
            ),
            (
                "Read",
                "file_path",
                "in",
                "other Read の対象がプラグインルートの外: in",
            ),
            ("Task", "a", "b", "other 扱わないツール: Task"),
        ] {
            assert_eq!(write(tool, key, path), expected);
        }
        let inside = scene.scratch.text("pr/f");
        assert_eq!(write("Read", "file_path", &inside), "");
        assert_eq!(write("Grep", "path", &inside), "");
        let input = serde_json::json!({ "path": 1 });
        assert_eq!(scene.run("Glob", input), "other path が文字列でない");
        for (value, reason) in [
            (
                serde_json::json!(true),
                "other dangerouslyDisableSandbox が true",
            ),
            (
                serde_json::json!(0),
                "other dangerouslyDisableSandbox が boolean でない",
            ),
            (serde_json::json!(false), ""),
        ] {
            let input = serde_json::json!({ "command": "ls", "dangerouslyDisableSandbox": value });
            assert_eq!(scene.run("Bash", input), reason);
        }
    }

    #[test]
    fn a_panic_becomes_a_refusal() {
        struct PanicAt(Point);
        impl Probe for PanicAt {
            fn at(&self, point: Point) {
                assert!(point != self.0, "差し込み");
            }
        }
        let scene = Scene::new("panic");
        for point in [Point::Decide, Point::Record] {
            let input = serde_json::json!({ "command": "ls" });
            let judged = scene.judge("Bash", input, &PanicAt(point));
            assert!(judged.unfinished);
            assert_eq!((judged.exit, judged.record), (0, None));
            assert_eq!(judged.stdout, output::unfinished_response());
            assert!(judged.stderr.is_empty());
        }
    }

    #[test]
    fn a_missing_environment_wins_over_a_bad_input() {
        let read = |environ: &Environ, raw: &[u8]| {
            String::from_utf8(judge(Ok(raw), environ, &Plain).stdout).unwrap()
        };
        let none = Environ::default();
        assert!(read(&none, b"").contains("環境変数が無い(か許可リストが読めない)"));
        let scene = Scene::new("input");
        assert!(read(&scene.environ(), b"").contains("入力の JSON が読めない"));
        assert!(read(&scene.environ(), b"{}").contains("入力の形が違う"));
        let stopped = judge(Err(Stop::Crash), &scene.environ(), &Plain);
        assert!(stopped.unfinished && stopped.record.is_none());
    }
}
