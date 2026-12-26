//! 検査専用の故障と差し替え。`System` の層を包み、決めた呼出しの前か後で、ファイルの差し替え・故障・割込みを入れる。
//!
//! 本体の公開の入口 [`super::main`] は、この層を受け付けない。渡せるのは、検査専用の入口(`super::main_with_hooks`。
//! example だけが使う)で、example は環境変数 `DEV_WORKFLOW_R4L_TEST_HOOKS` が指すファイルがあるときだけ、それを読む。
//!
//! # ファイルの形(JSON)
//!
//! ```json
//! {"clock": [0.0, 5.0], "clock_log_hex": "<パスの 16 進>",
//!  "rules": [{"op": "stat", "suffix_hex": "2e676974", "nth": 2, "phase": "after",
//!             "effects": [{"kind": "remove", "path_hex": "…"}, {"kind": "mkfifo", "path_hex": "…"}]}]}
//! ```
//!
//! - `clock`: 台本の時計(順に返す。使い切ったら最後の値)。`clock_log_hex`: 終了のときに、時計を読んだ回数と、効果を行った規則の数を
//!   `<回数> <規則の数>` の 1 行で書くファイル。
//! - `op`: `open`・`stat`・`fstat`・`read`・`write`・`fsync`・`close`・`readlink`・`getcwd`・`lock`・`unlock`・`monotonic`。
//! - `suffix_hex`(省略可): 呼出しのパスの引数(`open`・`stat`・`readlink` の名前)の終わりがこれと同じ呼出しだけを数える。
//! - `nth`: 数える呼出しの N 回目(1 から)。`phase`: `before`(呼出しの前)か `after`(後)。
//! - `effects`: 順に行う。`rename`(`from_hex`・`to_hex`)・`remove`・`mkfifo`・`mkdir`(`path_hex`)・`write_file`(`path_hex`・`data_hex`)・
//!   `symlink`(`target_hex`・`path_hex`)・`fail`(`errno`。`before` だけ。呼出しを行わずに失敗にする)・`interrupt`(`before` だけ。`KeyboardInterrupt`)・
//!   `partial`(`bytes`。`write` の `before` だけ。書くバイトの先頭だけを書く部分書き込み)。
//!
//! 旧版の側(旧スクリプトを `runpy` で動かす包み)も、同じ形のファイルを同じ意味で受ける(比較器が作る)。
use super::system::{Fd, SysErr, SysResult, System};
use dev_workflow_platform::loop_startup::LockOutcome;
use dev_workflow_platform::r4g::fs::Stat;
use dev_workflow_platform::r4g::{Errno, OFlags};
use std::ffi::OsString;
use std::os::unix::ffi::OsStringExt;
use std::path::PathBuf;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Op {
    Open,
    Stat,
    Fstat,
    Read,
    Write,
    Fsync,
    Close,
    Readlink,
    Getcwd,
    Lock,
    Unlock,
    Monotonic,
}

impl Op {
    fn parse(name: &str) -> Option<Self> {
        Some(match name {
            "open" => Self::Open,
            "stat" => Self::Stat,
            "fstat" => Self::Fstat,
            "read" => Self::Read,
            "write" => Self::Write,
            "fsync" => Self::Fsync,
            "close" => Self::Close,
            "readlink" => Self::Readlink,
            "getcwd" => Self::Getcwd,
            "lock" => Self::Lock,
            "unlock" => Self::Unlock,
            "monotonic" => Self::Monotonic,
            _ => return None,
        })
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    Before,
    After,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Effect {
    Rename {
        from: Vec<u8>,
        to: Vec<u8>,
    },
    Remove {
        path: Vec<u8>,
    },
    Mkfifo {
        path: Vec<u8>,
    },
    Mkdir {
        path: Vec<u8>,
    },
    WriteFile {
        path: Vec<u8>,
        data: Vec<u8>,
    },
    Symlink {
        target: Vec<u8>,
        path: Vec<u8>,
    },
    Fail {
        errno: i32,
    },
    Interrupt,
    /// 呼出しを行うが、書くバイトの先頭 `bytes` だけにする(部分書き込み。`write` の `before` だけ)。
    Partial {
        bytes: usize,
    },
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rule {
    pub op: Op,
    pub suffix: Option<Vec<u8>>,
    pub nth: usize,
    pub phase: Phase,
    pub effects: Vec<Effect>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Plan {
    pub rules: Vec<Rule>,
}

fn path_of(bytes: &[u8]) -> PathBuf {
    PathBuf::from(OsString::from_vec(bytes.to_vec()))
}

/// 効果を行う(ファイルの差し替え)。失敗は、検査の準備の誤りなので、そのまま止める。
fn apply(effect: &Effect) {
    match effect {
        Effect::Rename { from, to } => std::fs::rename(path_of(from), path_of(to)).expect("rename"),
        Effect::Remove { path } => {
            let path = path_of(path);
            if std::fs::symlink_metadata(&path).is_ok_and(|m| m.is_dir()) {
                std::fs::remove_dir_all(&path).expect("remove_dir_all");
            } else {
                std::fs::remove_file(&path).expect("remove_file");
            }
        }
        Effect::Mkfifo { path } => {
            let path = std::ffi::CString::new(path.clone()).expect("パスに NUL が無い");
            dev_workflow_platform::loop_startup::make_fifo(path.as_c_str(), 0o600).expect("mkfifo");
        }
        Effect::Mkdir { path } => std::fs::create_dir(path_of(path)).expect("create_dir"),
        Effect::WriteFile { path, data } => std::fs::write(path_of(path), data).expect("write"),
        Effect::Symlink { target, path } => {
            std::os::unix::fs::symlink(path_of(target), path_of(path)).expect("symlink");
        }
        Effect::Fail { .. } | Effect::Interrupt | Effect::Partial { .. } => {}
    }
}

/// 故障と差し替えを与える包み。
pub struct FaultSystem<S: System> {
    inner: S,
    plan: Plan,
    /// 規則ごとの、数えた呼出しの回数。
    seen: Vec<usize>,
    clock_reads: usize,
    /// 効果を行った規則の数(`nth` 回目に当たった回数)。比較器が、差し込みが働いたことを確かめる。
    fired: usize,
}

impl<S: System> FaultSystem<S> {
    pub fn new(inner: S, plan: Plan) -> Self {
        let seen = vec![0; plan.rules.len()];
        Self {
            inner,
            plan,
            seen,
            clock_reads: 0,
            fired: 0,
        }
    }

    /// 時計を読んだ回数(`monotonic` の呼出し)。
    pub fn clock_reads(&self) -> usize {
        self.clock_reads
    }

    /// 効果を行った規則の数。
    pub fn fired(&self) -> usize {
        self.fired
    }

    /// `phase` の規則のうち、この呼出しが N 回目に当たるものの効果を行う。`before` の `fail`・`interrupt` は失敗を返す。
    fn hit(&mut self, op: Op, path: Option<&[u8]>, phase: Phase) -> SysResult<()> {
        self.hit_partial(op, path, phase).map(|_| ())
    }

    /// `hit` と同じ。`partial` の効果があれば、その先頭のバイト数も返す。
    fn hit_partial(
        &mut self,
        op: Op,
        path: Option<&[u8]>,
        phase: Phase,
    ) -> SysResult<Option<usize>> {
        let mut failure = None;
        let mut partial = None;
        for (index, rule) in self.plan.rules.iter().enumerate() {
            if rule.op != op || rule.phase != phase {
                continue;
            }
            if let Some(suffix) = &rule.suffix
                && !path.is_some_and(|path| path.ends_with(suffix))
            {
                continue;
            }
            self.seen[index] += 1;
            if self.seen[index] != rule.nth {
                continue;
            }
            self.fired += 1;
            for effect in &rule.effects {
                match effect {
                    Effect::Fail { errno } => {
                        failure = Some(SysErr::Os(Errno::from_raw_os_error(*errno)));
                    }
                    Effect::Interrupt => failure = Some(SysErr::Interrupt),
                    Effect::Partial { bytes } => partial = Some(*bytes),
                    other => apply(other),
                }
            }
        }
        failure.map_or(Ok(partial), Err)
    }

    fn run<T>(
        &mut self,
        op: Op,
        path: Option<&[u8]>,
        call: impl FnOnce(&mut S) -> SysResult<T>,
    ) -> SysResult<T> {
        self.hit(op, path, Phase::Before)?;
        let result = call(&mut self.inner);
        // `after` の効果は、呼出しの結果を変えない(差し替えだけ行う)。
        let _ = self.hit(op, path, Phase::After);
        result
    }
}

impl<S: System> System for FaultSystem<S> {
    fn open(
        &mut self,
        dir: Option<Fd>,
        path: &[u8],
        flags: OFlags,
        mode: Option<u32>,
    ) -> SysResult<Fd> {
        self.run(Op::Open, Some(path), |inner| {
            inner.open(dir, path, flags, mode)
        })
    }

    fn stat(&mut self, dir: Option<Fd>, path: &[u8]) -> SysResult<Stat> {
        self.run(Op::Stat, Some(path), |inner| inner.stat(dir, path))
    }

    fn fstat(&mut self, fd: Fd) -> SysResult<Stat> {
        self.run(Op::Fstat, None, |inner| inner.fstat(fd))
    }

    fn read(&mut self, fd: Fd, length: usize) -> SysResult<Vec<u8>> {
        self.run(Op::Read, None, |inner| inner.read(fd, length))
    }

    fn write(&mut self, fd: Fd, data: &[u8]) -> SysResult<usize> {
        let partial = self.hit_partial(Op::Write, None, Phase::Before)?;
        let part = partial.map_or(data, |bytes| &data[..bytes.min(data.len())]);
        let result = self.inner.write(fd, part);
        let _ = self.hit(Op::Write, None, Phase::After);
        result
    }

    fn fsync(&mut self, fd: Fd) -> SysResult<()> {
        self.run(Op::Fsync, None, |inner| inner.fsync(fd))
    }

    fn close(&mut self, fd: Fd) -> SysResult<()> {
        self.run(Op::Close, None, |inner| inner.close(fd))
    }

    fn readlink(&mut self, path: &[u8]) -> SysResult<Vec<u8>> {
        self.run(Op::Readlink, Some(path), |inner| inner.readlink(path))
    }

    fn getcwd(&mut self) -> SysResult<Vec<u8>> {
        self.run(Op::Getcwd, None, System::getcwd)
    }

    fn try_lock(&mut self, fd: Fd) -> SysResult<LockOutcome> {
        self.run(Op::Lock, None, |inner| inner.try_lock(fd))
    }

    fn unlock(&mut self, fd: Fd) -> SysResult<()> {
        self.run(Op::Unlock, None, |inner| inner.unlock(fd))
    }

    fn monotonic(&mut self) -> f64 {
        self.clock_reads += 1;
        let _ = self.hit(Op::Monotonic, None, Phase::Before);
        let value = self.inner.monotonic();
        let _ = self.hit(Op::Monotonic, None, Phase::After);
        value
    }
}

fn unhex(text: &str) -> Result<Vec<u8>, String> {
    if !text.len().is_multiple_of(2) {
        return Err(format!("16 進の長さが奇数: {text}"));
    }
    (0..text.len())
        .step_by(2)
        .map(|at| {
            u8::from_str_radix(&text[at..at + 2], 16).map_err(|_| format!("16 進でない: {text}"))
        })
        .collect()
}

fn field<'a>(value: &'a serde_json::Value, name: &str) -> Result<&'a serde_json::Value, String> {
    value.get(name).ok_or_else(|| format!("欄がない: {name}"))
}

fn hex_field(value: &serde_json::Value, name: &str) -> Result<Vec<u8>, String> {
    unhex(
        field(value, name)?
            .as_str()
            .ok_or_else(|| format!("文字列でない: {name}"))?,
    )
}

fn parse_effect(value: &serde_json::Value) -> Result<Effect, String> {
    let kind = field(value, "kind")?
        .as_str()
        .ok_or("kind が文字列でない")?;
    Ok(match kind {
        "rename" => Effect::Rename {
            from: hex_field(value, "from_hex")?,
            to: hex_field(value, "to_hex")?,
        },
        "remove" => Effect::Remove {
            path: hex_field(value, "path_hex")?,
        },
        "mkfifo" => Effect::Mkfifo {
            path: hex_field(value, "path_hex")?,
        },
        "mkdir" => Effect::Mkdir {
            path: hex_field(value, "path_hex")?,
        },
        "write_file" => Effect::WriteFile {
            path: hex_field(value, "path_hex")?,
            data: hex_field(value, "data_hex")?,
        },
        "symlink" => Effect::Symlink {
            target: hex_field(value, "target_hex")?,
            path: hex_field(value, "path_hex")?,
        },
        "fail" => Effect::Fail {
            errno: i32::try_from(
                field(value, "errno")?
                    .as_i64()
                    .ok_or("errno が整数でない")?,
            )
            .map_err(|_| "errno が大きすぎる")?,
        },
        "interrupt" => Effect::Interrupt,
        "partial" => Effect::Partial {
            bytes: usize::try_from(
                field(value, "bytes")?
                    .as_u64()
                    .ok_or("bytes が整数でない")?,
            )
            .map_err(|_| "bytes が大きすぎる")?,
        },
        other => return Err(format!("未知の効果: {other}")),
    })
}

fn parse_rule(value: &serde_json::Value) -> Result<Rule, String> {
    let op = field(value, "op")?.as_str().ok_or("op が文字列でない")?;
    let op = Op::parse(op).ok_or_else(|| format!("未知の op: {op}"))?;
    let suffix = match value.get("suffix_hex") {
        Some(text) => Some(unhex(text.as_str().ok_or("suffix_hex が文字列でない")?)?),
        None => None,
    };
    let nth = field(value, "nth")?.as_u64().ok_or("nth が整数でない")?;
    let nth = usize::try_from(nth).map_err(|_| "nth が大きすぎる")?;
    if nth == 0 {
        return Err("nth は 1 から".to_owned());
    }
    let phase = match field(value, "phase")?
        .as_str()
        .ok_or("phase が文字列でない")?
    {
        "before" => Phase::Before,
        "after" => Phase::After,
        other => return Err(format!("未知の phase: {other}")),
    };
    let effects = field(value, "effects")?
        .as_array()
        .ok_or("effects が配列でない")?
        .iter()
        .map(parse_effect)
        .collect::<Result<Vec<_>, _>>()?;
    if phase == Phase::After
        && effects.iter().any(|e| {
            matches!(
                e,
                Effect::Fail { .. } | Effect::Interrupt | Effect::Partial { .. }
            )
        })
    {
        return Err("fail・interrupt・partial は before だけ".to_owned());
    }
    Ok(Rule {
        op,
        suffix,
        nth,
        phase,
        effects,
    })
}

/// 検査専用の差し込みのファイルの中身(JSON)から作る。
pub fn parse_hooks(json: &[u8]) -> Result<super::TestHooks, String> {
    let value: serde_json::Value =
        serde_json::from_slice(json).map_err(|error| format!("JSON でない: {error}"))?;
    let clock = match value.get("clock") {
        None => None,
        Some(values) => {
            let values: Vec<f64> = values
                .as_array()
                .ok_or("clock が配列でない")?
                .iter()
                .map(|item| item.as_f64().filter(|v| v.is_finite()))
                .collect::<Option<_>>()
                .ok_or("clock に有限の数でない値がある")?;
            if values.is_empty() {
                return Err("clock が空".to_owned());
            }
            Some(values)
        }
    };
    let clock_log = match value.get("clock_log_hex") {
        Some(text) => Some(path_of(&unhex(
            text.as_str().ok_or("clock_log_hex が文字列でない")?,
        )?)),
        None => None,
    };
    let rules = match value.get("rules") {
        None => Vec::new(),
        Some(rules) => rules
            .as_array()
            .ok_or("rules が配列でない")?
            .iter()
            .map(parse_rule)
            .collect::<Result<Vec<_>, _>>()?,
    };
    Ok(super::TestHooks {
        clock,
        faults: Some(Plan { rules }),
        clock_log,
        ..super::TestHooks::default()
    })
}

#[cfg(test)]
mod tests;
