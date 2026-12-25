//! 書く役の子の本体。旧版 `diagnostic-output.py` と同じ動作にする。
//!
//! 完成した応答を標準入力で受け取り、標準出力か標準エラーへ書くだけである。診断の文は出さない。
//! 受け継いだ fd の旗(`O_NONBLOCK` など)は書き換えない。製品でどう起動するかは、入口を移す R4D-5(#487)が決める。
use dev_workflow_platform::diagnostic_process as os;
use std::os::fd::{AsFd, BorrowedFd};

/// 失敗の終了値。
const FAILED: u8 = 20;
/// 1 回に読む最大のバイト数。
const CHUNK: usize = 65536;
/// 書けないときの 1 回の待ち(秒)。
const RETRY_SECONDS: f64 = 0.05;

/// 引数の列(起動する側が最後に足した `stdout` か `stderr` だけ)を受け、終了値を返す。
pub fn run(args: &[Vec<u8>]) -> u8 {
    // Python の起動時と同じ信号の扱い。SIGINT は、旧版では KeyboardInterrupt になり 20 で終わる。
    if os::ignore_write_signals().is_err() || os::exit_on_interrupt().is_err() {
        return FAILED;
    }
    let (stdout, stderr) = (std::io::stdout(), std::io::stderr());
    let sink = match args {
        [name] if name == b"stdout" => stdout.as_fd(),
        [name] if name == b"stderr" => stderr.as_fd(),
        _ => return FAILED,
    };
    let stdin = std::io::stdin();
    let mut buffer = vec![0u8; CHUNK];
    loop {
        match os::read(stdin.as_fd(), &mut buffer) {
            Ok(0) => return 0,
            Ok(count) => {
                if !write_all(
                    &buffer[..count],
                    |data| os::write(sink, data),
                    || wait_writable(sink),
                ) {
                    return FAILED;
                }
            }
            Err(os::EINTR) => continue,
            Err(_) => return FAILED,
        }
    }
}

fn wait_writable(sink: BorrowedFd<'_>) -> bool {
    os::wait_writable(sink, RETRY_SECONDS).is_ok()
}

/// 全部を書く。EINTR は呼び直し、EAGAIN は待って書き直す。0 バイトの書き込みと、ほかの失敗は偽。
fn write_all(
    mut data: &[u8],
    mut write: impl FnMut(&[u8]) -> Result<usize, i32>,
    mut wait: impl FnMut() -> bool,
) -> bool {
    while !data.is_empty() {
        match write(data) {
            Ok(0) => return false,
            Ok(count) => data = &data[count..],
            Err(os::EINTR) => continue,
            Err(os::EAGAIN) => {
                if !wait() {
                    return false;
                }
            }
            Err(_) => return false,
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_writes_interrupts_and_eagain_are_retried() {
        let (mut calls, mut waits) = (0, 0);
        let mut received = Vec::new();
        let done = write_all(
            b"abcdef",
            |data| {
                calls += 1;
                match calls {
                    1 => Err(os::EINTR),
                    2 => Err(os::EAGAIN),
                    _ => {
                        let count = data.len().min(2);
                        received.extend_from_slice(&data[..count]);
                        Ok(count)
                    }
                }
            },
            || {
                waits += 1;
                true
            },
        );
        assert!(done);
        assert_eq!(received, b"abcdef");
        assert_eq!((calls, waits), (5, 1));
    }

    #[test]
    fn zero_byte_writes_and_other_failures_stop() {
        assert!(!write_all(b"x", |_| Ok(0), || true));
        assert!(!write_all(b"x", |_| Err(os::EPIPE), || true));
        assert!(!write_all(b"x", |_| Err(os::EAGAIN), || false));
        assert!(write_all(b"", |_| unreachable!(), || unreachable!()));
    }
}
