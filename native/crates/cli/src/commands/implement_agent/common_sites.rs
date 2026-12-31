//! 失敗の場所の表の型と、知らせの行と、`run_timeout` の行の表。行の番号は、各側の `sites` から読む。
use super::sites::{
    BLOCK_FUNCTION, KILL_TREE, RUN_DIRECT, RUN_DIRECT_WAIT, RUN_FUNCTION, RUN_TOOL, RUN_TOOL_WAIT,
    TIMEOUT_CHECK, TIMEOUT_CHECK_END, TIMEOUT_CHECK_SECOND,
};

/// 失敗の場所。
// `name` と `text` は、単体テストだけが読む。
#[allow(dead_code)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Site {
    /// 表の名前(固定期待と差し込み点で使う)。
    pub name: &'static str,
    /// 旧版の行番号(bash の文の `line <行>` と ERR の罠の行)。
    pub line: u32,
    /// `line` の行に含まれる字面の一部。
    pub text: &'static str,
    /// 失敗したときに ERR の罠が働くか(`if`・`||` の中では働かない)。
    pub errexit: bool,
}

pub const fn site(name: &'static str, line: u32, text: &'static str, errexit: bool) -> Site {
    Site {
        name,
        line,
        text,
        errexit,
    }
}

/// bash の知らせの行(ジョブの行番号と、`jobs` の形に直した命令の字面)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Notice {
    pub line: u32,
    pub command: &'static [u8],
}

pub const fn notice(site: Site, command: &'static [u8]) -> Notice {
    Notice {
        line: site.line,
        command,
    }
}

/// `run_timeout`・`kill_tree` と、道具の確かめの行(基準の容器で測った)。
pub struct RunLines {
    /// 道具の確かめの行(1 つ目・2 つ目)と、信号で死んだときの知らせ。
    pub check: [u32; 2],
    pub check_notice: [Notice; 2],
    /// `timeout` の起動と、信号で死んだときの知らせ。
    pub tool: u32,
    pub tool_notice: Notice,
    /// 直接の起動・自分で死んだとき・`kill_tree` の後に死んでいたとき。
    pub direct: u32,
    pub direct_notice: Notice,
    /// 最初の生存の確かめより前に終わっていたとき(1 度も `sleep 1` に入らないので、564 行の `wait` が知らせる)。
    pub direct_early_notice: Notice,
    pub killed_notice: Notice,
    /// 道具で起動した子が、中止の処理の `kill_tree` の間に死んだとき。
    pub tool_killed_notice: Notice,
    /// 1 秒の待ちと、`kill_tree` の 5 秒の待ち。
    pub tick_notice: Notice,
    pub grace_notice: Notice,
}

const TOOL_TEXT: &[u8] = b"\"$TIMEOUT_BIN\" -k \"$KILL_GRACE\" \"$rt_secs\" \"$@\" 7>&- 8>&- 9>&-";
const DIRECT_TEXT: &[u8] = b"\"$@\" 7>&- 8>&- 9>&-";

pub const RUN: RunLines = RunLines {
    check: [TIMEOUT_CHECK.line, TIMEOUT_CHECK_SECOND.line],
    check_notice: [
        notice(TIMEOUT_CHECK_END, b"timeout -k 1 1 true > /dev/null 2>&1"),
        notice(TIMEOUT_CHECK_END, b"gtimeout -k 1 1 true > /dev/null 2>&1"),
    ],
    tool: RUN_TOOL.line,
    tool_notice: notice(RUN_TOOL_WAIT, TOOL_TEXT),
    direct: RUN_DIRECT.line,
    direct_notice: notice(RUN_FUNCTION, DIRECT_TEXT),
    direct_early_notice: notice(RUN_DIRECT_WAIT, DIRECT_TEXT),
    killed_notice: notice(KILL_TREE, DIRECT_TEXT),
    tool_killed_notice: notice(KILL_TREE, TOOL_TEXT),
    tick_notice: notice(RUN_FUNCTION, b"sleep 1"),
    grace_notice: notice(KILL_TREE, b"sleep \"$KILL_GRACE\""),
};

/// 1 つの `cat` の (環境の行, 信号で死んだときの知らせ)。
pub const BLOCK_CAT_NOTICE: Notice = notice(BLOCK_FUNCTION, b"cat \"$2\" 2> /dev/null");
