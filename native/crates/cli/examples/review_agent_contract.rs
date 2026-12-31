//! R4X-4・R4X-5専用の検査入口。製品の登録表(`commands/mod.rs`)を変えず、旧版 `review-agent.sh` と同じ argv
//! (プログラム名の後ろ)を受ける。製品の CLI には登録しない。
//!
//! 比較のための操作は、この実行物だけが受ける先頭の隠しの引数で有効にする(下の順に書く)。
//! - `--r4x1-stop <フォルダ>`: フォルダの `point` に書いた止め所(`<地点>` か `<地点>:<何回目>`。行を分けて 2 つ以上
//!   書ける。空の行は飛ばす。`<地点>-child` なら、その地点の後で最初に `cat` などの代わりの子を置いた所)で、`stop-<地点>` の印を書いてから、フォルダの `fifo` の 1 バイトの合図を待つ。地点の名前は `shell::Point` に
//!   ある。待ちに入るたびに、`waits` へ `<秒> <待ちの子の番号>` の 1 行を足す(秒が 0 の行は、`cat` などの代わりの子)。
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
use review_agent::runner::WaitHook;
use review_agent::shell::{Point, StopHook};
use review_agent::wprint::printable;
use std::cell::RefCell;
use std::ffi::OsString;
use std::io::{Read, Write};
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::FileTypeExt;
use std::path::PathBuf;
use std::rc::Rc;

// この実行物だけが、main の前の信号の扱いと止めを記録する(Rust の実行時は main の前に SIGPIPE を
// 無視にする)。製品の実行ファイルは同じ platform を組み込むが、この初期化を持たない。
// 初期化の表への登録が、このファイルで唯一の unsafe の項目。
#[allow(unsafe_code)]
#[used]
#[cfg_attr(target_os = "linux", unsafe(link_section = ".init_array"))]
#[cfg_attr(target_os = "macos", unsafe(link_section = "__DATA,__mod_init_func"))]
static REMEMBER_STARTUP_STATE: extern "C" fn() =
    dev_workflow_platform::implement_agent::remember_startup_state;

/// 隠しの引数の誤り(旧版の文と区別できる専用の文)と終了値 2。
fn stop_error(reason: &str) -> std::process::ExitCode {
    let _ = std::io::stderr().write_all(format!("ERROR [r4x-1-stop] {reason}\n").as_bytes());
    std::process::ExitCode::from(2)
}

/// 止め所の 1 行。
struct Stop {
    point: Point,
    count: u32,
    seen: u32,
    /// `<地点>-child`: 地点ではなく、その後で最初に置いた代わりの子の待ちの前で止まる。
    child: bool,
}

impl Stop {
    fn parse(line: &[u8]) -> Option<Self> {
        let colon = line.iter().position(|b| *b == b':').unwrap_or(line.len());
        let (name, count) = line.split_at_checked(colon)?;
        let short = name.strip_suffix(b"-child");
        let (point, count) = Point::from_spec(&[short.unwrap_or(name), count].concat())?;
        Some(Self {
            point,
            count,
            seen: 0,
            child: short.is_some(),
        })
    }
}

/// 印を書いて、合図を待つ所。
struct Gate {
    dir: PathBuf,
    /// 次に代わりの子を置いたら書く印の名前。
    armed: RefCell<Option<String>>,
}

impl Gate {
    fn wait(&self, name: &str, abort: &dyn Fn() -> bool) {
        // 読み手を先に開く(O_RDWR なので書き手を待たない)。次に印を書き、合図を待つ。
        let Ok(mut gate) = std::fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(self.dir.join("fifo"))
        else {
            return;
        };
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(self.dir.join(format!("stop-{name}")))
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
    }
}

/// `--r4x1-stop` のフォルダを確かめ、止め所と待ちの呼び返しを作る。
fn hooks(dir: &[u8]) -> Result<(StopHook, WaitHook), String> {
    let dir = PathBuf::from(std::ffi::OsStr::from_bytes(dir));
    if !dir.is_absolute() {
        return Err(format!("フォルダが絶対パスでない: {}", dir.display()));
    }
    let point = std::fs::read(dir.join("point"))
        .map_err(|e| format!("{} の point を読めない: {e}", dir.display()))?;
    let mut stops = point
        .strip_suffix(b"\n")
        .unwrap_or(&point)
        .split(|b| *b == b'\n')
        .filter(|line| !line.is_empty())
        .map(|line| {
            Stop::parse(line)
                .ok_or_else(|| format!("point の地点が不明: {}", String::from_utf8_lossy(line)))
        })
        .collect::<Result<Vec<_>, String>>()?;
    let fifo = dir.join("fifo");
    let kind = std::fs::symlink_metadata(&fifo)
        .map_err(|e| format!("{} を調べられない: {e}", fifo.display()))?;
    if !kind.file_type().is_fifo() {
        return Err(format!("{} が FIFO でない", fifo.display()));
    }
    let waits = dir.join("waits");
    let gate = Rc::new(Gate {
        dir,
        armed: RefCell::new(None),
    });
    let shared = Rc::clone(&gate);
    let stop = move |at: Point, abort: &dyn Fn() -> bool| {
        let mut here = false;
        for stop in &mut stops {
            if at == stop.point {
                stop.seen += 1;
                if stop.seen == stop.count {
                    if stop.child {
                        *gate.armed.borrow_mut() = Some(format!("{}-child", at.name()));
                    } else {
                        here = true;
                    }
                }
            }
        }
        if here {
            gate.wait(at.name(), abort);
        }
    };
    let wait = move |seconds: u32, pid: i32| {
        if let Ok(mut file) = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(&waits)
        {
            let _ = file.write_all(format!("{seconds} {pid}\n").as_bytes());
        }
        if seconds == 0 {
            let armed = shared.armed.borrow_mut().take();
            if let Some(name) = armed {
                shared.wait(&name, &|| false);
            }
        }
    };
    Ok((Box::new(stop), Box::new(wait)))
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
    let mut wait = None;
    if let Some((_, after)) = rest
        .split_first()
        .filter(|(first, _)| first.as_bytes() == b"--r4x1-stop")
    {
        let Some((dir, after)) = after.split_first() else {
            return stop_error("--r4x1-stop にフォルダが必要です");
        };
        (hook, wait) = match hooks(dir.as_bytes()) {
            Ok((hook, waits)) => (Some(hook), Some(waits)),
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
    std::process::ExitCode::from(review_agent::main_entry(rest, hook, wait, prompt_out))
}
