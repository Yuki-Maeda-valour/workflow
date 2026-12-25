//! host-check(旧 `plugins/dev-workflow/skills/ship-task/scripts/host-check.py`)の移植(R4H-1 #550・R4H-2 #548)。開発用ソースで、
//! 製品の登録表にはつなげない(検査専用の入口 `examples/r4h_contract.rs` だけが使う)。
//!
//! - 6 コマンド(`identity`・`same`・`proof-get`・`proof-match`・`probe-judge`・`proof-write`)の本体と、9 コマンド全部の
//!   引数の解析。`grants`・`component-policy`・`init-sanitize` は、引数の解析の後に境界の印で止める(本体は R4H-3 で移す)。
//! - R4H-3 の本体が使う部品(R4H-2)。`frontmatter` は frontmatter の `allowed-tools` の読み取り(旧版の 422〜765 行)、
//!   `rules` は許可の規則の解析と判定(旧版の 768〜974 行)。どちらもファイルを読まない。今は検査専用の入口だけが呼ぶ。
//! - 旧版の起動の形は `python3 -I -B host-check.py …`。`-I` なので `PYTHON*` を読まない。
//! - Python の値・JSON・例外・出力の部品は S2E(`environment_guard`)のものを使う。呼出しは `crate::commands::…` で書き、
//!   検査専用の入口が `commands` の中継を置く(R4C の形)。
//! - 差し込み(時計・期限・信号・ファイルの変更)は `runtime::Inject` の引数で受け取る。既定の `Plain` は何もしない。
pub mod args;
pub mod dispatch;
pub mod frontmatter;
pub mod fs;
pub mod held;
pub mod identity;
pub mod localtime;
pub mod manifest;
pub mod policy;
pub mod probe;
pub mod proof;
pub mod py;
pub mod realpath;
pub mod refuse;
pub mod rules;
pub mod runtime;
pub mod sanitize;
// Python 3.10(Unicode 13)の小文字化の表。R4E の生成物を、変えずに読む。
#[path = "../md_tables_to_xlsx/unicode13.rs"]
mod unicode13;

use crate::commands::environment_guard::pystr::decode_fs;
use crate::commands::environment_guard::runtime::{PyStream, StreamKind};
use crate::commands::environment_guard::startup;
use runtime::{Cx, HostEnv, Inject};
use std::ffi::OsString;
use std::fs::File;
use std::io::{IsTerminal, Write};
use std::os::fd::AsFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;

/// 標準入出力の 1 本を、`write(2)` を直接呼ぶ `File` と `st_blksize` にする。
fn raw_sink(fd: impl AsFd) -> std::io::Result<(File, usize)> {
    let file = File::from(fd.as_fd().try_clone_to_owned()?);
    let blksize = file
        .metadata()
        .map_or(0, |m| usize::try_from(m.blksize()).unwrap_or(0));
    Ok((file, blksize))
}

/// プロセスの引数と標準入出力で、旧版の起動から終了までを動かす。戻り値は終了コード。
///
/// 順序(旧 Python 3.10 の起動の順): `SIGPIPE`・`SIGXFSZ` を無視 → `SIGINT` は既定の扱いのときだけ印を立てる扱いにする →
/// 標準入力・標準出力・標準エラーがディレクトリなら `Fatal Python error`(終了 1)→ `main`。
/// S2E の `prepare_process` は呼ばない(`PYTHONCOERCECLOCALE` を読む変更が D2 #542 で入るため。この単位は子を起動しない
/// ので、`LC_CTYPE` の書き換えは結果に効かない)。捕まえない `KeyboardInterrupt` の後は信号で終わる(終われなければ 130)。
pub fn run_process(args: &[OsString], env: &HostEnv, inject: &dyn Inject) -> u8 {
    use dev_workflow_platform::environment_guard as os;
    let _ = os::ignore_parent_signals();
    let _ = os::install_sigint_handler();
    let is_directory = |fd: std::os::fd::BorrowedFd<'_>| {
        os::fstat(fd).is_ok_and(|stat| stat.kind() == os::S_IFDIR)
    };
    let directories = [
        is_directory(std::io::stdin().as_fd()),
        is_directory(std::io::stdout().as_fd()),
        is_directory(std::io::stderr().as_fd()),
    ];
    if let Some(diagnostic) = startup::directory_fatal(directories, os::current_thread_id()) {
        let _ = std::io::stderr().write_all(diagnostic.as_bytes());
        return 1;
    }
    let (Ok((mut out_file, out_block)), Ok((mut err_file, err_block))) =
        (raw_sink(std::io::stdout()), raw_sink(std::io::stderr()))
    else {
        return 1;
    };
    let args: Vec<Vec<u32>> = args.iter().map(|arg| decode_fs(arg.as_bytes())).collect();
    let mut stdout = PyStream::new(
        &mut out_file,
        StreamKind::Stdout,
        false,
        out_block,
        std::io::stdout().is_terminal(),
    );
    let mut stderr = PyStream::new(&mut err_file, StreamKind::Stderr, false, err_block, false);
    let cx = Cx { inject, env };
    let (status, interrupted) = runtime::run_main(
        &args,
        &cx,
        &mut stdout,
        &mut stderr,
        &mut |parsed, cx, stdout, stderr| dispatch::dispatch(parsed, cx, stdout, stderr),
    );
    if interrupted {
        return u8::try_from(os::die_by_sigint()).unwrap_or(130);
    }
    u8::try_from(status).unwrap_or(1)
}
