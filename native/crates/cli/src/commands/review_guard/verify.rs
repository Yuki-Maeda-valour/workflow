//! `verify`(旧版 1056〜1064 行)。今の対象が、レビューした記録と同じかを答える。
use super::args::Args;
use super::check::check_current;
use super::seal::read_context;
use super::state::{add_text, get};
use super::{Guard, frame};
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::lit;

pub fn verify(guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    let _frame = frame();
    let context = read_context(guard, args)?;
    if !check_current(guard, args, &context)? {
        guard.print(&lit("RESULT=mismatch"))?;
        guard.print(&lit("CHANGE=review-or-commit-set"))?;
        return Ok(1);
    }
    guard.print(&lit("RESULT=match"))?;
    let sum = get(&context.saved, "review_binding_sha256")?;
    guard.print(&add_text("REVIEW_BINDING_SHA256=", sum)?)?;
    Ok(0)
}
