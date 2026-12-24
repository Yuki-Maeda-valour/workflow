//! R4H(host-check の移植)専用の OS の部品。安全な関数だけを公開する。
//!
//! - `renameat`: 旧版の `os.rename(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)` と同じ呼出し(1 回だけ。
//!   `EINTR` の再試行は呼び出し側が決める)。
//! - `raise_terminate`: 自分へ `SIGTERM` を送る(検査専用の入口の差し込みだけが使う)。
//! - `strftime_probe_date`: Mac の旧 Python の `time.strftime('%Y-%m-%dT%H:%M:%S%z')` と同じく、`tzset`・`localtime_r`・
//!   `strftime` を呼ぶ(Mac の libc の `%Y` の桁の埋め方は glibc と違うので、書式も libc に任せる)。Mac の部品が使う。
//! - `local_zone`: Mac の旧 Python の `import time`(`init_timezone`)が読む `localtime_r` の `tm_gmtoff` と `tm_zone`。
//!   Mac の部品が使う。
//! - Linux の旧 Python は glibc の手順で時刻帯を読むので、Linux の部品は cli の側で glibc の手順を写す(musl の
//!   `localtime_r` は `TZ=EST5EDT` などで旧版と違う)。上の 2 つは Linux の部品から呼ばない。
//!
//! unsafe は `localtime`(`tzset`・`localtime_r` の呼出しと `struct tm` の初期値)・`strftime_probe_date`(`strftime` の
//! 呼出し)・`local_zone`(`tm_zone` の文字列の読み取り)の中だけに置く。`libc` に無い `tzset` だけを `sys` に手で宣言する。
use rustix::fd::BorrowedFd;
use std::io;

mod sys {
    unsafe extern "C" {
        /// `TZ` を読んで時刻帯の情報を作る(POSIX の `tzset`)。`libc` 0.2.191 は Unix 向けに宣言しないので、
        /// ここで宣言する(R4E の `r4e.rs` と同じ)。glibc・musl・Mac の宣言は、どれも `void tzset(void)`。
        pub fn tzset();
    }
}

fn errno(error: rustix::io::Errno) -> io::Error {
    io::Error::from_raw_os_error(error.raw_os_error())
}

/// `renameat(old_dir, old, new_dir, new)`。名前はバイト列(NUL を含めば `EINVAL`)。
pub fn renameat(
    old_dir: BorrowedFd<'_>,
    old: &[u8],
    new_dir: BorrowedFd<'_>,
    new: &[u8],
) -> io::Result<()> {
    rustix::fs::renameat(old_dir, old, new_dir, new).map_err(errno)
}

/// 自分のプロセスへ `SIGTERM` を送る(既定の扱いなら、その場で終わる)。
pub fn raise_terminate() -> io::Result<()> {
    rustix::process::kill_process(rustix::process::getpid(), rustix::process::Signal::TERM)
        .map_err(errno)
}

/// `tzset` の後の `localtime_r(seconds)`。失敗は `errno`(0 なら `EINVAL`)。
fn localtime(seconds: i64) -> io::Result<libc::tm> {
    // SAFETY: `struct tm` の欄は整数と文字列の番地だけで、全ビットが 0(番地は null)は有効な値。
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    // SAFETY: tzset は環境の TZ を読んで時刻帯の情報を作るだけである。環境を書く関数は unsafe なので、
    // 安全なコードからは同時に書かれない。
    unsafe { sys::tzset() };
    // SAFETY: seconds と tm は有効な読み書き先で、localtime_r は tm にだけ書く。
    if unsafe { libc::localtime_r(&seconds, &mut tm) }.is_null() {
        let code = io::Error::last_os_error().raw_os_error().unwrap_or(0);
        return Err(io::Error::from_raw_os_error(if code == 0 {
            libc::EINVAL
        } else {
            code
        }));
    }
    Ok(tm)
}

/// Mac の旧 Python の `time.strftime('%Y-%m-%dT%H:%M:%S%z')` と同じ呼出し(`tzset`・`localtime_r`・`strftime`)。
/// 年の桁の埋め方などは libc の `strftime` に任せる(Mac の libc は glibc と形が違う)。
pub fn strftime_probe_date(seconds: i64) -> io::Result<Vec<u8>> {
    let tm = localtime(seconds)?;
    let format = c"%Y-%m-%dT%H:%M:%S%z";
    let mut buffer = vec![0u8; 256];
    // SAFETY: buffer は長さ分の書き先、format は NUL で終わる文字列、tm は localtime_r が満たした値。
    let written = unsafe {
        libc::strftime(
            buffer.as_mut_ptr().cast(),
            buffer.len(),
            format.as_ptr(),
            &tm,
        )
    };
    buffer.truncate(written);
    Ok(buffer)
}

/// `localtime_r(seconds)` の `tm_gmtoff` と `tm_zone`(NUL の前までのバイト。番地が null なら `None`)。
/// Mac の旧 Python の `init_timezone` が、1 月と 7 月の時刻で読む値。
pub fn local_zone(seconds: i64) -> io::Result<(i64, Option<Vec<u8>>)> {
    let tm = localtime(seconds)?;
    let zone = if tm.tm_zone.is_null() {
        None
    } else {
        // SAFETY: tm_zone は localtime_r が設定した、NUL で終わる文字列の番地(libc の時刻帯の情報の中を指す)。
        // 次の tzset・localtime_r の前に写す。
        Some(
            unsafe { std::ffi::CStr::from_ptr(tm.tm_zone) }
                .to_bytes()
                .to_vec(),
        )
    };
    // `c_long` は、対象の 4 種の機械(どれも 64 ビット)で `i64`。
    Ok((tm.tm_gmtoff, zone))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::fd::AsFd;

    #[test]
    fn renameat_replaces_and_reports_the_errno() {
        let dir = std::env::temp_dir().join(format!("r4h-platform-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("a"), b"1").unwrap();
        std::fs::write(dir.join("b"), b"2").unwrap();
        let fd = std::fs::File::open(&dir).unwrap();
        renameat(fd.as_fd(), b"a", fd.as_fd(), b"b").unwrap();
        assert_eq!(std::fs::read(dir.join("b")).unwrap(), b"1");
        let error = renameat(fd.as_fd(), b"a", fd.as_fd(), b"b").unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::ENOENT));
        std::fs::create_dir(dir.join("d")).unwrap();
        std::fs::write(dir.join("c"), b"3").unwrap();
        let error = renameat(fd.as_fd(), b"c", fd.as_fd(), b"d").unwrap_err();
        assert_eq!(error.raw_os_error(), Some(libc::EISDIR));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn strftime_formats_the_probe_date() {
        let date = String::from_utf8(strftime_probe_date(0).unwrap()).unwrap();
        // 時差の分だけずれた 1970-01-01 か 1969-12-31 と、`+hhmm` の時差。
        assert!(
            date.starts_with("1970-01-01T") || date.starts_with("1969-12-31T"),
            "{date}"
        );
        assert_eq!(date.len(), 24, "{date}");
    }

    #[test]
    fn local_zone_reads_the_offset_and_the_abbreviation() {
        let (gmtoff, zone) = local_zone(0).unwrap();
        // 時差は ±26 時間の中、略称は NUL を含まない。
        assert!(gmtoff.abs() <= 26 * 3600, "{gmtoff}");
        assert!(zone.is_none_or(|zone| !zone.contains(&0)));
    }
}
