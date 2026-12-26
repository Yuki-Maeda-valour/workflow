//! 届いた `SIGINT` の印の持ち方。いつ届いた印かで扱いが変わるので、印を 3 つに分けて持つ。
//!
//! - 届いたまま(`dev_workflow_platform::loop_startup::signal`): 信号の処理が立てる。
//! - `during`: 標準出力・標準エラーの `write` の間に立った印([`Watched`] が、`write` が戻った直後に移す)。
//! - `held`: その `write` より前に立っていて、今の節では使わずに控える印。
//!
//! 旧版は、警告の書き直しと `flush_io` の書き出しでだけ、その `write` に届いた `SIGINT` を消して続ける。
//! 前後に立った印まで消すと、旧版の中断を成功にしてしまうので、分けておく。
use crate::r4g_support::python_io::{Raw, RawError};
use dev_workflow_platform::loop_startup::signal;
use std::cell::Cell;

/// 今どの節を動かしているか。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Phase {
    /// ふつう。どの印も使う。
    Body,
    /// `Python runtime initialized …` の警告の書き出しと書き直し。`write` の間に立った印だけを使う。
    Warning,
    /// 警告の後の 4 行の書き出し。控えた印だけは使わない。
    AfterWarning,
    /// `flush_io`。使う印は 4 行と同じ。`write` の前に立った印は控える。
    Flush,
}

thread_local! {
    static PHASE: Cell<Phase> = const { Cell::new(Phase::Body) };
    static HELD: Cell<bool> = const { Cell::new(false) };
    static DURING: Cell<bool> = const { Cell::new(false) };
    /// `write` の最中か。
    static WRITING: Cell<bool> = const { Cell::new(false) };
    /// 出力の文を書いているか([`output`])。
    static OUTPUT: Cell<bool> = const { Cell::new(false) };
    /// `write` の回数。
    static WRITES: Cell<usize> = const { Cell::new(0) };
}

/// 届いたままの印を消して返す。
fn arrived() -> bool {
    #[cfg(test)]
    if super::system::TEST_INTERRUPT.with(|mark| mark.replace(false)) {
        return true;
    }
    signal::take_pending()
}

/// 今の節で使う印があれば、消して真を返す。
pub fn take() -> bool {
    let phase = PHASE.get();
    let mut found = DURING.replace(false);
    if phase != Phase::Warning || WRITING.get() {
        found |= arrived();
    }
    if phase == Phase::Body {
        found |= HELD.replace(false);
    }
    found
}

/// `write` の外で立った印(控えた印を含む)があれば、消して真を返す。`write` の間に立って残った印には触れない。
pub fn take_outside_writes() -> bool {
    arrived() | HELD.replace(false)
}

/// `phase` の節として動かす。
pub fn within<T>(phase: Phase, run: impl FnOnce() -> T) -> T {
    let before = PHASE.replace(phase);
    let result = run();
    PHASE.set(before);
    result
}

/// 出力の文を書く。`write` の直前に印が立っていれば、その `write` をせずに書けたことにし、印を残す
/// (呼んだ側が次に印を見て `KeyboardInterrupt` にする。その出力は出ない)。
pub fn output<T>(run: impl FnOnce() -> T) -> T {
    OUTPUT.set(true);
    let result = run();
    OUTPUT.set(false);
    result
}

/// これまでの `write` の回数。溜めただけか、書いたかを見分ける。
pub fn writes() -> usize {
    WRITES.get()
}

/// `write` の直前。書いてよければ真。
fn before_write() -> bool {
    match PHASE.get() {
        Phase::Warning | Phase::Flush => {
            if arrived() {
                HELD.set(true);
            }
        }
        Phase::Body if OUTPUT.get() => {
            if arrived() {
                HELD.set(true);
            }
            if HELD.get() || DURING.get() {
                return false;
            }
        }
        Phase::Body | Phase::AfterWarning => {}
    }
    true
}

/// fd への `write` 1 回分(`run`)を、前後の印を分けながら行う。書かなかったら `None`。
pub fn around_write<T>(run: impl FnOnce() -> T) -> Option<T> {
    if !before_write() {
        return None;
    }
    WRITES.set(WRITES.get() + 1);
    WRITING.set(true);
    let result = run();
    if arrived() {
        DURING.set(true);
    }
    WRITING.set(false);
    Some(result)
}

/// 標準出力・標準エラーの fd への書き込みを、[`around_write`] で包む。
pub struct Watched<R: Raw>(pub R);

impl<R: Raw> Raw for Watched<R> {
    fn write(&mut self, bytes: &[u8]) -> Result<usize, RawError> {
        around_write(|| self.0.write(bytes)).unwrap_or(Ok(bytes.len()))
    }

    fn check_signals(&mut self) -> Result<(), RawError> {
        self.0.check_signals()
    }
}

/// 単体テストの始めに、前の起動の印を消す。
#[cfg(test)]
pub fn reset() {
    PHASE.set(Phase::Body);
    HELD.set(false);
    DURING.set(false);
    arrived();
}
