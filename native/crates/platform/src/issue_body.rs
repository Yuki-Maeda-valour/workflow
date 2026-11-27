//! R4J(#498)専用の OS 部品。旧版 issue-body.py(本家 CPython 3.10.11)と同じ OS 呼出しを行う。
//!
//! 単位 1 で置くもの:
//! - C の標準入出力(`fprintf(stderr, …)`・`fputs(…, stderr)`)と同じ書き方の書込み([`write_c_stderr`])。
//!   旧 Python は、地域設定の書き換えの警告を `fprintf(stderr, …)` で、C のままである警告を書けなかったときの
//!   代わりを `fputs(…, stderr)` で書く。glibc の標準入出力は、libc の中の `__write` を直接呼ぶので、共有ライブラリの
//!   差し込み(`LD_PRELOAD` の `write`)を通らない。Linux は同じく libc を通らない rustix(linux_raw)で書く。
//!   Mac の libSystem の標準入出力は、別の像の `write` を呼ぶので差し込みを通ると推測する(未確認。Mac の CI で
//!   旧版と照らす)。Mac は libc の `write` で書く。
//!
//! stdout と stderr への Python の書込み(`sys.stdout`・`sys.stderr`)と信号の印は、R4U の
//! `platform::check_links` の公開関数を使う(印を 1 つにそろえるため)。単位 3 で、子の起動と待ちをここへ足す。
#![deny(unsafe_op_in_unsafe_fn)]

/// OS エラーの番号。
pub type Errno = i32;

#[cfg(target_os = "linux")]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    use rustix::fd::BorrowedFd;
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // SAFETY: 0〜2 は実行中ずっと開いている(Rust の起動処理が、閉じていた番号へ /dev/null を開く)。
    // ここでは閉じない。
    let borrowed = unsafe { BorrowedFd::borrow_raw(fd) };
    rustix::io::write(borrowed, data).map_err(|error| error.raw_os_error())
}

#[cfg(not(target_os = "linux"))]
fn write_once(fd: i32, data: &[u8]) -> Result<usize, Errno> {
    assert!((0..=2).contains(&fd), "標準入出力の fd だけに書く");
    // SAFETY: data は呼出しの間だけ有効な読取り専用の領域で、長さも data から取る。
    let written = unsafe { libc::write(fd, data.as_ptr().cast(), data.len()) };
    if written < 0 {
        Err(std::io::Error::last_os_error().raw_os_error().unwrap_or(0))
    } else {
        Ok(written.unsigned_abs())
    }
}

/// バッファなしの C の標準エラー(`fprintf`・`fputs`)と同じ書き方: 全部を書くまで繰り返し、失敗したら止める
/// (glibc の `_IO_new_file_write`。EINTR も繰り返さない)。失敗は捨てる(旧 Python は戻り値を見ない)。
/// 書けた長さを返す(単体検査のため)。
pub fn write_c_stderr(data: &[u8]) -> usize {
    let mut done = 0;
    while done < data.len() {
        match write_once(2, &data[done..]) {
            Ok(0) | Err(_) => break,
            Ok(count) => done += count,
        }
    }
    done
}
