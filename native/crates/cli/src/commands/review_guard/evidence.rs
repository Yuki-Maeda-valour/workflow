//! `pr-evidence` の枠。本体は R4V-2(#591) が書く。それまでは境界の印を返し、ファイルを作らない。
use super::args::Args;
use super::{Guard, boundary};
use crate::commands::environment_guard::error::PyException;

pub fn pr_evidence(_guard: &mut Guard<'_>, args: &Args) -> Result<i64, PyException> {
    Err(boundary(args.command()))
}
