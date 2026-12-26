//! 検査入口だけが当てる故障の規則(`R4N_FAULT`)と、書込みの包み。
//!
//! 旧版には、比較器が `native/ci/r4n_fault_shim.c` を共有ライブラリとして差し込み、同じ規則を libc の呼び出しに当てる。
//! Linux の CI の検査入口は musl の静的な実行物で差し込みが効かないので、Rust は検査入口が規則を渡し、この包みが当てる。
//! 製品の入口は規則を渡さない(規則が無ければ、包みは platform の `check_links::write` をそのまま 1 回呼ぶ)。
//!
//! 規則の形: `<対象>:<方式>:<数>` を `,` で区切って並べる(対象ごとに 1 つまで)。
//! - 対象 `write1`・`write2`(fd 1・2 の `write`)。方式は次の 3 つ(数は R4A の `R4A_FAULT` と同じ意味)。
//!   - `budget:N`: 合計 N バイトを通した後は 1 バイトも通さない(ENOSPC)。N を越える書込みは N までで切る。
//!   - `cut-first:K`: その fd への最初の書込みだけを K バイトで切る(K は 1 以上)。残りは普通に通る。
//!   - `short-fail:K`: 最初の書込みを K バイトで切り(K は 1 以上)、その後の書込みはすべて ENOSPC で失敗する。
//!     最初の書込みが K バイト以下なら、切らずに通し、その後も失敗させない。
//! - 対象 `read`(本文の `read`)。方式は `eio:N`(N 回目の `read` を EIO にする)・`change:N`(N 回目の `read` の後に
//!   本文のファイルを書き換える)・`pause:N`(N 回目の `read` の前で止まり、信号を待つ)。N は 1 以上。
//! - 対象 `fstat`(本文の fd の `fstat`)。方式は `eio:N`(N 回目の `fstat` を EIO にする。N は 1 以上。旧版が本文の fd に
//!   呼ぶのは 2 回で、読んだ後の確かめは `fstat:eio:2`)。
use dev_workflow_platform::check_links as os;
use dev_workflow_platform::publish_guard::{self as body, BodyStat, Errno};
use std::os::fd::OwnedFd;
use std::sync::{Mutex, OnceLock};

const ENOSPC: i32 = 28;

/// 故障の対象。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Target {
    Write1,
    Write2,
    Read,
    Fstat,
}

/// 故障の方式。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Method {
    Budget,
    CutFirst,
    ShortFail,
    Eio,
    Change,
    Pause,
}

/// 1 つの規則。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Rule {
    pub target: Target,
    pub method: Method,
    pub count: u64,
}

/// `R4N_FAULT` の誤りの 1 行(改行を含まない)。検査入口が標準エラーへ出して終了 2 にする。
pub const MESSAGE: &str = "R4N_FAULT は <対象>:<方式>:<数> を , で区切って書く。対象と方式は write1・write2 の budget・cut-first・short-fail、read の eio・change・pause、fstat の eio。数は先頭に余分な 0 を付けない 10 進で、budget のほかは 1 以上。同じ対象は 1 つまで";

/// `R4N_FAULT` の値を読む。形が違えば None。
pub fn parse(value: &[u8]) -> Option<Vec<Rule>> {
    let text = std::str::from_utf8(value).ok()?;
    let mut rules: Vec<Rule> = Vec::new();
    for item in text.split(',') {
        let mut parts = item.split(':');
        let (Some(target), Some(method), Some(count), None) =
            (parts.next(), parts.next(), parts.next(), parts.next())
        else {
            return None;
        };
        let target = match target {
            "write1" => Target::Write1,
            "write2" => Target::Write2,
            "read" => Target::Read,
            "fstat" => Target::Fstat,
            _ => return None,
        };
        let method = match (target, method) {
            (Target::Write1 | Target::Write2, "budget") => Method::Budget,
            (Target::Write1 | Target::Write2, "cut-first") => Method::CutFirst,
            (Target::Write1 | Target::Write2, "short-fail") => Method::ShortFail,
            (Target::Read | Target::Fstat, "eio") => Method::Eio,
            (Target::Read, "change") => Method::Change,
            (Target::Read, "pause") => Method::Pause,
            _ => return None,
        };
        let digits_ok = !count.is_empty()
            && count.bytes().all(|byte| byte.is_ascii_digit())
            && (count == "0" || !count.starts_with('0'));
        let count: u64 = if digits_ok {
            count.parse().ok()?
        } else {
            return None;
        };
        if method != Method::Budget && count == 0 {
            return None;
        }
        if rules.iter().any(|rule| rule.target == target) {
            return None;
        }
        rules.push(Rule {
            target,
            method,
            count,
        });
    }
    Some(rules)
}

/// 対象ごとの状態(差し込みの共有ライブラリと同じ数え方)。
#[derive(Debug, Default)]
struct State {
    /// 通したバイト数(budget)。
    accepted: u64,
    /// その対象への呼出しの回数。
    sequence: u64,
    /// short-fail で、最初の書込みを切った後。
    failing: bool,
}

struct Installed {
    rules: Vec<Rule>,
    states: Mutex<[State; 4]>,
}

static INSTALLED: OnceLock<Installed> = OnceLock::new();

/// 規則を置く(検査入口だけが、本処理の前に 1 回呼ぶ)。
pub fn install(rules: Vec<Rule>) {
    let _ = INSTALLED.set(Installed {
        rules,
        states: Mutex::new(Default::default()),
    });
}

fn index(target: Target) -> usize {
    match target {
        Target::Write1 => 0,
        Target::Write2 => 1,
        Target::Read => 2,
        Target::Fstat => 3,
    }
}

/// 置いた規則のうち、その対象のもの。
pub fn rule(target: Target) -> Option<Rule> {
    INSTALLED
        .get()?
        .rules
        .iter()
        .find(|rule| rule.target == target)
        .copied()
}

/// `write(2)` を 1 回呼ぶ(platform の `check_links::write`)。fd 1・2 に規則があれば当てる。EINTR もそのまま返す。
pub fn write(fd: i32, data: &[u8]) -> Result<usize, i32> {
    let target = match fd {
        1 => Target::Write1,
        2 => Target::Write2,
        _ => return os::write(fd, data),
    };
    let (Some(installed), Some(rule)) = (INSTALLED.get(), rule(target)) else {
        return os::write(fd, data);
    };
    let mut states = installed
        .states
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let state = &mut states[index(target)];
    state.sequence += 1;
    let size = data.len() as u64;
    match rule.method {
        Method::Budget => {
            let remaining = rule.count.saturating_sub(state.accepted);
            if remaining == 0 {
                return Err(ENOSPC);
            }
            let count = size.min(remaining) as usize;
            let result = os::write(fd, &data[..count]);
            if let Ok(written) = result {
                state.accepted += written as u64;
            }
            result
        }
        Method::CutFirst => {
            let count = if state.sequence == 1 && size > rule.count {
                rule.count as usize
            } else {
                data.len()
            };
            os::write(fd, &data[..count])
        }
        Method::ShortFail => {
            if state.failing {
                return Err(ENOSPC);
            }
            if state.sequence == 1 && size > rule.count {
                state.failing = true;
                return os::write(fd, &data[..rule.count as usize]);
            }
            os::write(fd, data)
        }
        Method::Eio | Method::Change | Method::Pause => os::write(fd, data),
    }
}

/// 本文の対象の規則と、その対象への何回目の呼出しか(呼ぶたびに 1 つ進める)。規則が無ければ None。
fn next_call(target: Target) -> Option<(Rule, u64)> {
    let (installed, rule) = (INSTALLED.get()?, rule(target)?);
    let mut states = installed
        .states
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    let state = &mut states[index(target)];
    state.sequence += 1;
    Some((rule, state.sequence))
}

/// 本文の `read` を 1 回呼ぶ(platform の `read_body`)。規則があれば、その回にだけ当てる。
pub fn read_body(file: &OwnedFd, buffer: &mut [u8]) -> Result<usize, Errno> {
    let hit = next_call(Target::Read)
        .filter(|(rule, sequence)| *sequence == rule.count)
        .map(|(rule, _)| rule.method);
    match hit {
        Some(Method::Eio) => return Err(Errno::IO),
        Some(Method::Pause) => body::stop_self(),
        _ => {}
    }
    let result = body::read_body(file, buffer);
    if hit == Some(Method::Change) {
        body::append_newline_to_body(file).expect("故障の規則 read:change の書き換え");
    }
    result
}

/// 本文の `fstat` を 1 回呼ぶ(platform の `fstat_body`)。規則があれば、その回だけ EIO にする。
pub fn fstat_body(file: &OwnedFd) -> Result<BodyStat, Errno> {
    if next_call(Target::Fstat).is_some_and(|(rule, sequence)| sequence == rule.count) {
        return Err(Errno::IO);
    }
    body::fstat_body(file)
}
