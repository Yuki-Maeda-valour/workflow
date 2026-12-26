//! R4X-4専用の検査入口。製品の登録表(`commands/mod.rs`)を変えず、旧版 `review-agent.sh` と同じ argv
//! (プログラム名の後ろ)を受ける。製品の CLI には登録しない。
//!
//! 比較のための操作は、この実行物だけが受ける先頭の隠しの引数で有効にする(下の順に書く)。
//! - `--r4x1-stop <フォルダ>`: フォルダの `point` に書いた止め所(`<地点>` か `<地点>:<何回目>`。行を分けて 2 つ以上
//!   書ける)で、`stop-<地点>` の印を書いてから、フォルダの `fifo` の 1 バイトの合図を待つ。地点の名前は `shell::Point` に
//!   あり、旧版の 817 行の `cat` と、853 行の `wc` の前の地点だけは、`RENAMED` で読み替える。
//! - `--r4x4-prompt-out <ファイル>`: 853 行の時点で、組み立てたプロンプトをファイルへ書く。
//! - `--r4x4-bash-text`(ほかの引数と組にしない): 標準入力の、NUL で終わる値を順に読み、`bash_text` の結果を標準出力へ
//!   書く(`native/ci/check_bash_text.py` が bash の結果と比べる)。項目はどれも NUL で終わる。
//!   - 最初の項目は、環境から決めた文字コードの名前。
//!   - 値ごとに 4 項目: `r<read の終了値>` の後に語を改行で続けた物・空白の有無(`S` か `N`)・文字数・`cd` の失敗の文の
//!     名前(値から `/` を除き、頭に `/none/` を付けた物)。語は空白・タブ・改行を含まないので、改行で区切れる。
//!   - 動かさない文字コードなら、標準入力を読まず、止める文を標準エラーへ書いて、終了値 20。
//!
//! 先頭でない所の隠しの引数は、旧版と同じく不明な引数として扱う。
#![deny(unsafe_code)]
#[path = "../src/commands/environment_guard/mod.rs"]
mod environment_guard;
#[path = "../src/commands/host_check/mod.rs"]
#[allow(dead_code)]
mod host_check;
#[path = "../src/commands/restore_taskmd/mod.rs"]
#[allow(dead_code, unused_imports)]
mod restore_taskmd;
#[path = "../src/commands/review_agent/mod.rs"]
mod review_agent;

// 製品の `commands` の形を、この入口の中に作る(記録の日時が `host_check` の時刻帯の部品を使う。登録表には載せない)。
mod commands {
    pub(crate) use super::environment_guard;
    #[cfg(not(target_os = "macos"))]
    pub(crate) use super::host_check;
}

use review_agent::bash_text::{BashText, STOP_EXIT};
use review_agent::shell::Point;
use review_agent::wprint::printable;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::FileTypeExt;
use std::path::PathBuf;

// この実行物だけが、main の前の信号の扱いと止めを記録する(Rust の実行時は main の前に SIGPIPE を
// 無視にする)。製品の実行ファイルは同じ platform を組み込むが、この初期化を持たない。
// 初期化の表への登録が、このファイルで唯一の unsafe の項目。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(target_os = "macos", unsafe(link_section = "__DATA,__mod_init_func"))]
static REMEMBER_STARTUP_STATE: extern "C" fn() =
    dev_workflow_platform::implement_agent::remember_startup_state;

/// 共用の `Point` に無い地点の読み替え: この区間で使わない `mktemp`・`mkdir` の地点を、817 行の `cat` と、853 行の
/// `wc` の前に当てる。
/// (567 行の `cut` は、旧版の包みと同じく `bin-basename` の回数に数える。)
const RENAMED: [(&str, Point); 3] = [
    ("cat", Point::Mktemp),
    ("cat-before", Point::MktempBefore),
    ("wc-before", Point::MkdirBefore),
];

/// `<地点>[:<何回目>]`。読み替える地点の元の名前は受けない。
fn point_from(spec: &[u8]) -> Option<(Point, u32)> {
    let name = spec.split(|b| *b == b':').next().unwrap_or_default();
    for (shown, point) in RENAMED {
        if name == shown.as_bytes() {
            let count = spec.get(name.len()..).unwrap_or_default();
            return Point::from_spec(&[point.name().as_bytes(), count].concat());
        }
        if name == point.name().as_bytes() {
            return None;
        }
    }
    Point::from_spec(spec)
}

/// 印のファイルに使う、地点の名前。
fn point_name(at: Point) -> &'static str {
    RENAMED
        .iter()
        .find(|(_, point)| *point == at)
        .map_or(at.name(), |(shown, _)| shown)
}

/// 隠しの引数の誤り(旧版の文と区別できる専用の文)と終了値 2。
fn stop_error(reason: &str) -> std::process::ExitCode {
    let _ = std::io::stderr().write_all(format!("ERROR [r4x-1-stop] {reason}\n").as_bytes());
    std::process::ExitCode::from(2)
}

/// `--r4x1-stop` のフォルダを確かめ、止め所の呼び返しを作る。
fn stop_hook(dir: &[u8]) -> Result<review_agent::shell::StopHook, String> {
    let dir = PathBuf::from(std::ffi::OsStr::from_bytes(dir));
    if !dir.is_absolute() {
        return Err(format!("フォルダが絶対パスでない: {}", dir.display()));
    }
    let point = std::fs::read(dir.join("point"))
        .map_err(|e| format!("{} の point を読めない: {e}", dir.display()))?;
    let mut points = point
        .strip_suffix(b"\n")
        .unwrap_or(&point)
        .split(|b| *b == b'\n')
        .map(|line| {
            point_from(line)
                .map(|(point, count)| (point, count, 0u32))
                .ok_or_else(|| format!("point の地点が不明: {}", String::from_utf8_lossy(line)))
        })
        .collect::<Result<Vec<_>, String>>()?;
    let fifo = dir.join("fifo");
    let kind = std::fs::symlink_metadata(&fifo)
        .map_err(|e| format!("{} を調べられない: {e}", fifo.display()))?;
    if !kind.file_type().is_fifo() {
        return Err(format!("{} が FIFO でない", fifo.display()));
    }
    Ok(Box::new(move |at: Point, abort: &dyn Fn() -> bool| {
        let mut here = false;
        for (point, count, seen) in &mut points {
            if at == *point {
                *seen += 1;
                here |= *seen == *count;
            }
        }
        if !here {
            return;
        }
        // 読み手を先に開く(O_RDWR なので書き手を待たない)。次に印を書き、合図を待つ。
        let Ok(mut gate) = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(&fifo)
        else {
            return;
        };
        let mark = dir.join(format!("stop-{}", point_name(at)));
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&mark)
        {
            let _ = file.write_all(format!("rust {}\n", std::process::id()).as_bytes());
        }
        let mut byte = [0u8; 1];
        loop {
            match gate.read(&mut byte) {
                Ok(1) => break,
                Err(error) if error.kind() == std::io::ErrorKind::Interrupted => {
                    if abort() {
                        break;
                    }
                }
                _ => break,
            }
        }
    }))
}

/// `--r4x4-bash-text` の本体。
fn bash_text() -> std::io::Result<std::process::ExitCode> {
    let lookup = |name: &[u8]| {
        std::env::var_os(std::ffi::OsStr::from_bytes(name)).map(OsStringExt::into_vec)
    };
    let text = match BashText::from_env(&lookup) {
        Ok(text) => text,
        Err(stopped) => {
            writeln!(std::io::stderr(), "{}", stopped.message())?;
            return Ok(std::process::ExitCode::from(STOP_EXIT));
        }
    };
    let mut input = Vec::new();
    std::io::stdin().read_to_end(&mut input)?;
    let mut out = text.codeset().name().into_bytes();
    out.push(0);
    for value in input.split_inclusive(|byte| *byte == 0) {
        let Some(value) = value.strip_suffix(&[0]) else {
            return Err(std::io::Error::other("最後の値が NUL で終わらない"));
        };
        let read = text.read_words(value);
        out.extend_from_slice(format!("r{}", read.status).as_bytes());
        for word in &read.words {
            out.push(b'\n');
            out.extend_from_slice(word);
        }
        out.push(0);
        out.extend_from_slice(if text.has_space(value) {
            b"S\0"
        } else {
            b"N\0"
        });
        out.extend_from_slice(text.count_characters(value).to_string().as_bytes());
        out.push(0);
        let mut name = b"/none/".to_vec();
        name.extend(value.iter().filter(|byte| **byte != b'/'));
        out.extend_from_slice(&text.printable_filename(&name, &printable));
        out.push(0);
    }
    std::io::stdout().write_all(&out)?;
    Ok(std::process::ExitCode::SUCCESS)
}

fn main() -> std::process::ExitCode {
    let argv = std::env::args_os().skip(1).collect::<Vec<OsString>>();
    let mut rest = argv.as_slice();
    if let [only] = rest
        && only.as_bytes() == b"--r4x4-bash-text"
    {
        return bash_text().unwrap_or_else(|error| {
            let _ = writeln!(std::io::stderr(), "ERROR [r4x-4-bash-text] {error}");
            std::process::ExitCode::FAILURE
        });
    }
    let mut hook = None;
    if let Some((_, after)) = rest
        .split_first()
        .filter(|(first, _)| first.as_bytes() == b"--r4x1-stop")
    {
        let Some((dir, after)) = after.split_first() else {
            return stop_error("--r4x1-stop にフォルダが必要です");
        };
        hook = match stop_hook(dir.as_bytes()) {
            Ok(hook) => Some(hook),
            Err(reason) => return stop_error(&reason),
        };
        rest = after;
    }
    let mut prompt_out = None;
    if let Some((_, after)) = rest
        .split_first()
        .filter(|(first, _)| first.as_bytes() == b"--r4x4-prompt-out")
    {
        let Some((file, after)) = after.split_first() else {
            return stop_error("--r4x4-prompt-out にファイルが必要です");
        };
        prompt_out = Some(file.clone());
        rest = after;
    }
    std::process::ExitCode::from(review_agent::main_entry(rest, hook, prompt_out))
}
