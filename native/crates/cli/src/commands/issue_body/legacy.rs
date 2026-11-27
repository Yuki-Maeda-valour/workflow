//! 旧版 issue-body.py の `main`(:471-515)の写し。
//!
//! 単位 1 では引数の解析(`parser.parse_args()`)までを写す。解析した後の本処理(`run` :450-462 と各コマンド)は
//! 単位 2〜5 で写す。それまでは、解析に成功したら [`UNIMPLEMENTED`] の 1 行を標準エラーへ書いて終了 70 にする
//! (検査用の入口だけの仮の動き。製品には登録しない)。
use super::Limits;
use super::args::{self, Abort};
use super::pyio::{Py, Which};
use super::traceback::{Exception, Raised, frames};

/// 旧版の docstring(`main` が `ArgumentParser(description=__doc__)` に渡す)。
pub const DOC: &str = "GitHub Issue 本文を控え、競合を確かめてから書き換える。\n\
\n\
本文の機密検査、公開作成の承認、承認済み設計の値の保持は呼出元の責務。\n\
取得から書込までを原子的にする API ではない。競合時は再試行も自動統合もしない。\n";

/// 単位 1 の仮の動き(解析に成功した後)の文と終了値。
pub const UNIMPLEMENTED: &str = "R4J の入口: 解析の後の本処理は単位 2〜5 で写す(未実装)\n";
pub const UNIMPLEMENTED_CODE: u8 = 70;

/// 旧版を起動したときの設定。
#[derive(Clone, Copy, Debug)]
pub struct Settings {
    /// `__doc__`(`PYTHONOPTIMIZE` が 2 以上なら None)。
    pub doc: Option<&'static str>,
    /// `int()` の桁数の上限(0 は上限なし)。
    pub int_max_digits: u64,
    /// `HelpFormatter` の幅(端末の列の数 − 2)。
    pub width: i64,
    /// gh と `ssh -G` の時間の上限。
    pub limits: Limits,
}

/// `sys.exit(main())`。終了値か、捕まえない例外を返す。
pub fn main(py: &mut Py, argv: &[Vec<u8>], settings: Settings) -> Result<u8, Raised> {
    if py.eval_breaker().is_err() {
        return Err(Raised::single(
            vec![frames::MODULE],
            Exception::keyboard_interrupt(),
        ));
    }
    let namespace = match args::parse_args(
        py,
        argv,
        settings.doc,
        settings.int_max_digits,
        settings.width,
    ) {
        Ok(namespace) => namespace,
        Err(Abort::Exit(code)) => return Ok(code),
        Err(Abort::Raised(raised)) => return Err(raised),
    };
    let _ = (namespace, settings.limits);
    if !py.write_object(Which::Stderr, UNIMPLEMENTED.as_bytes()) {
        py.err = None;
    }
    Ok(UNIMPLEMENTED_CODE)
}
