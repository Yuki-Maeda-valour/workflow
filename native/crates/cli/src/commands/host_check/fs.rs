//! 旧版の安全な読み書き(`host-check.py`:54-120・273-305 と `probe_judge` の `os.path.lexists`)。
//!
//! - 旧版の呼出しを 1 対 1 に写す(`os.open('/')` → 各段の `os.open(name, O_RDONLY|O_DIRECTORY|O_NOFOLLOW, dir_fd=fd)` など)。
//!   OS の呼出しは S2E の `platform::environment_guard` と、R4H の `platform::r4h::renameat` だけ。
//! - 例外は旧版と同じ型と `[Errno N] <文>: '<名前の repr>'`(名前は `dir_fd` に渡した 1 要素)。`rename` は 2 つの名前。
//!   errno の文は S2E の `error::strerror`(Linux は glibc の表、Mac は OS の文)。
//! - `EINTR` は、`SIGINT` が来ていなければ繰り返し、来ていれば `KeyboardInterrupt`(S2E の `retry` と `os_err`)。
//! - 各呼出しの前後で差し込みの地点を通り(後は成功したときだけ)、その直後に `SIGINT` の印を見る。
//! - `umask` は変えない。旧版と同じく `mkdir` に 0o700、一時ファイルに 0o600 を渡す。
use super::runtime::{Cx, Phase, Site};
use crate::commands::environment_guard::error::{
    PyException, os_error_message, os_error_type, strerror,
};
use crate::commands::environment_guard::fsio::{enc, os_err};
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::{PyInt, PyValue};
use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_platform::environment_guard as os;
use std::io;
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};

/// `MAX_BINARY`(ホスト CLI の実体の大きさの上限)。
pub const MAX_BINARY: i64 = 2 * 1024 * 1024 * 1024;
/// `MAX_TEXT`(`--version`・`--help` の出力・結果の JSON・判定の記録)。
pub const MAX_TEXT: i64 = 4 * 1024 * 1024;
/// `MAX_PROOF`(証明のファイル)。
pub const MAX_PROOF: i64 = 64 * 1024;
/// 1 回の `os.read` の大きさ(`1 << 20`)。
pub const CHUNK: usize = 1 << 20;

pub type Stat = os::Stat;

fn stop(message: &str) -> PyException {
    PyException::stop(message)
}

/// 旧版の `file_identity(st)`: `(dev, ino, mode, size, mtime_ns, ctime_ns)`。
pub fn file_identity(st: &Stat) -> (u64, u64, u32, i64, i128, i128) {
    (st.dev, st.ino, st.mode, st.size, st.mtime_ns, st.ctime_ns)
}

/// `st.st_dev` の Python の値。3.10.11 の `posixmodule.c` は `PyLong_FromLongLong(st->st_dev)`
/// (`_PyLong_FromDev`)なので、符号付き 64 ビットとして読む(Mac の `dev_t` は符号付き 32 ビットで、platform が
/// 符号を広げて `u64` にしている。Linux の `dev_t` は符号なし 64 ビットで、`long long` への変換と同じ値になる)。
pub fn dev_value(st: &Stat) -> PyInt {
    PyInt::from_i64(st.dev as i64)
}

/// `st.st_ino`(`PyLong_FromUnsignedLongLong`)。
pub fn ino_value(st: &Stat) -> PyInt {
    PyInt::from_decimal(false, &st.ino.to_string())
}

/// ナノ秒の時刻(`fill_time` の `s * 10**9 + ns`)。
pub fn ns_value(value: i128) -> PyInt {
    PyInt::from_decimal(value < 0, &value.unsigned_abs().to_string())
}

/// `stat.S_ISREG(mode)`。
pub fn is_regular(mode: u32) -> bool {
    mode & os::S_IFMT == os::S_IFREG
}

/// 1 回の OS の呼出し(差し込みの地点・`EINTR`・例外の名前)。
fn call<T>(
    cx: &Cx<'_>,
    site: Site,
    filename: Option<&[u32]>,
    mut syscall: impl FnMut() -> io::Result<T>,
) -> Result<T, PyException> {
    cx.site(site, Phase::Before)?;
    let value = os::retry(&mut syscall).map_err(|error| os_err(error, filename))?;
    cx.site(site, Phase::After)?;
    Ok(value)
}

/// 旧版の `_split(path)`。文字列でないか `/` で始まらなければ `絶対パスが必要`、空・`.`・`..` の要素があれば
/// `正規化されていないパス`。
pub fn split(path: &PyValue) -> Result<Vec<Vec<u32>>, PyException> {
    let Some(text) = path.as_str().map(CodepointString::as_codepoints) else {
        return Err(stop("絶対パスが必要"));
    };
    if text.first() != Some(&0x2f) {
        return Err(stop("絶対パスが必要"));
    }
    let parts: Vec<Vec<u32>> = text[1..]
        .split(|&c| c == 0x2f)
        .map(<[u32]>::to_vec)
        .collect();
    if parts.is_empty()
        || parts
            .iter()
            .any(|p| p.is_empty() || p == &[0x2e] || p == &[0x2e, 0x2e])
    {
        return Err(stop("正規化されていないパス"));
    }
    Ok(parts)
}

/// `os.open('/', os.O_RDONLY | os.O_DIRECTORY)`。
pub fn open_root(cx: &Cx<'_>) -> Result<OwnedFd, PyException> {
    let slash = [0x2f];
    call(cx, Site::Open, Some(&slash), os::open_root)
}

/// `os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)`。
pub fn open_dir_at(cx: &Cx<'_>, fd: BorrowedFd<'_>, name: &[u32]) -> Result<OwnedFd, PyException> {
    cx.site(Site::Open, Phase::Before)?;
    let bytes = enc(name)?;
    let value =
        os::retry(|| os::open_dir_at(fd, &bytes)).map_err(|error| os_err(error, Some(name)))?;
    cx.site(Site::Open, Phase::After)?;
    Ok(value)
}

/// 旧版の `open_dir_chain(parts)`: `/` から parts を nofollow で辿ったディレクトリの fd。
pub fn open_dir_chain(cx: &Cx<'_>, parts: &[Vec<u32>]) -> Result<OwnedFd, PyException> {
    let mut fd = open_root(cx)?;
    for name in parts {
        let child = open_dir_at(cx, fd.as_fd(), name)?;
        fd = child;
    }
    Ok(fd)
}

/// `os.stat(name, dir_fd=fd, follow_symlinks=False)`。
pub fn stat_at(cx: &Cx<'_>, fd: BorrowedFd<'_>, name: &[u32]) -> Result<Stat, PyException> {
    cx.site(Site::Stat, Phase::Before)?;
    let bytes = enc(name)?;
    let value =
        os::retry(|| os::lstat_at(fd, &bytes)).map_err(|error| os_err(error, Some(name)))?;
    cx.site(Site::Stat, Phase::After)?;
    Ok(value)
}

/// `os.fstat(fd)`。
pub fn fstat(cx: &Cx<'_>, fd: BorrowedFd<'_>) -> Result<Stat, PyException> {
    call(cx, Site::Fstat, None, || os::fstat(fd))
}

/// `os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)`。
pub fn open_read_at(cx: &Cx<'_>, fd: BorrowedFd<'_>, name: &[u32]) -> Result<OwnedFd, PyException> {
    cx.site(Site::Open, Phase::Before)?;
    let bytes = enc(name)?;
    let value =
        os::retry(|| os::open_read_at(fd, &bytes)).map_err(|error| os_err(error, Some(name)))?;
    cx.site(Site::Open, Phase::After)?;
    Ok(value)
}

/// `os.read(fd, size)`(1 回)。読んだ長さを返す。
pub fn read_into(cx: &Cx<'_>, fd: BorrowedFd<'_>, buffer: &mut [u8]) -> Result<usize, PyException> {
    call(cx, Site::Read, None, || os::read(fd, buffer))
}

/// 旧版の `read_at(dir_fd, name, limit)`。
///
/// 順序: `stat`(リンクを辿らない)→ 通常ファイルか → 上限 → nofollow・非 block の `open` → `fstat` の比較 →
/// 1 MiB ずつの `read` → 1 バイトの追加の `read` → `fstat` と名前の `stat` の再照合。
pub fn read_at(
    cx: &Cx<'_>,
    dir_fd: BorrowedFd<'_>,
    name: &[u32],
    limit: i64,
) -> Result<Vec<u8>, PyException> {
    let before = stat_at(cx, dir_fd, name)?;
    if !is_regular(before.mode) {
        return Err(stop("通常ファイルでない"));
    }
    if before.size > limit {
        return Err(stop("読み取りの上限を超える"));
    }
    let fd = open_read_at(cx, dir_fd, name)?;
    if file_identity(&fstat(cx, fd.as_fd())?) != file_identity(&before) {
        return Err(stop("開く間に変わった"));
    }
    let mut out = Vec::with_capacity(usize::try_from(before.size).unwrap_or(0));
    let mut left = usize::try_from(before.size).unwrap_or(0);
    let mut buffer = vec![0u8; left.min(CHUNK)];
    while left > 0 {
        let want = left.min(CHUNK);
        let count = read_into(cx, fd.as_fd(), &mut buffer[..want])?;
        if count == 0 {
            return Err(stop("読み取り中に短くなった"));
        }
        out.extend_from_slice(&buffer[..count]);
        left -= count;
    }
    let mut extra = [0u8; 1];
    if read_into(cx, fd.as_fd(), &mut extra)? > 0 {
        return Err(stop("読み取り中に大きくなった"));
    }
    if file_identity(&fstat(cx, fd.as_fd())?) != file_identity(&before)
        || file_identity(&stat_at(cx, dir_fd, name)?) != file_identity(&before)
    {
        return Err(stop("読み取り中に変わった"));
    }
    Ok(out)
}

/// 旧版の `read_regular(path, limit)`。
pub fn read_regular(cx: &Cx<'_>, path: &PyValue, limit: i64) -> Result<Vec<u8>, PyException> {
    let parts = split(path)?;
    let fd = open_dir_chain(cx, &parts[..parts.len() - 1])?;
    read_at(cx, fd.as_fd(), &parts[parts.len() - 1], limit)
}

/// `os.mkdir(name, mode, dir_fd=fd)`。
fn mkdir_at(cx: &Cx<'_>, fd: BorrowedFd<'_>, name: &[u32], mode: u32) -> Result<(), PyException> {
    cx.site(Site::Mkdir, Phase::Before)?;
    let bytes = enc(name)?;
    os::retry(|| os::mkdir_at(fd, &bytes, mode)).map_err(|error| os_err(error, Some(name)))?;
    cx.site(Site::Mkdir, Phase::After)
}

/// 旧版の `ensure_store(store)`: `/` から各要素で `mkdir(0o700)`(`FileExistsError` は無視)してから開く。
pub fn ensure_store(cx: &Cx<'_>, store: &PyValue) -> Result<(), PyException> {
    let parts = split(store)?;
    let mut fd = open_root(cx)?;
    for name in &parts {
        match mkdir_at(cx, fd.as_fd(), name, 0o700) {
            Ok(()) => {}
            Err(error) if error.type_name == "FileExistsError" => {}
            Err(error) => return Err(error),
        }
        let child = open_dir_at(cx, fd.as_fd(), name)?;
        fd = child;
    }
    Ok(())
}

/// `rename` の `OSError` の文(`[Errno N] <文>: '<元>' -> '<先>'`)。
fn rename_error(error: io::Error, old: &[u32], new: &[u32]) -> PyException {
    if error.raw_os_error() == Some(os::EINTR) && os::take_sigint() {
        return super::runtime::keyboard_interrupt();
    }
    match error.raw_os_error() {
        Some(errno) => {
            let mut message = os_error_message(errno, &strerror(errno), Some(old))
                .as_codepoints()
                .to_vec();
            message.extend(cps(" -> "));
            message.extend(crate::commands::environment_guard::pystr::repr(new));
            PyException::with_cps(
                os_error_type(errno),
                CodepointString::try_from_codepoints(message).expect("範囲内"),
            )
        }
        None => PyException::new("OSError", &error.to_string()),
    }
}

/// 旧版の `write_new_file(directory, name, raw)`。
///
/// 一時の名前 `.<名>.<pid>.tmp` を `O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW` と 0o600 で作り、全部を書き(本文の全体を 1 回の
/// `write` から始め、短い書き込みは残りを書き直す)、`fsync`、閉じる、`rename` で置き換える、フォルダを `fsync` する。
/// 途中で止まっても一時ファイルを消さない(旧版と同じ)。
pub fn write_new_file(
    cx: &Cx<'_>,
    directory: &[u32],
    name: &[u32],
    raw: &[u8],
) -> Result<(), PyException> {
    let parts = split(&PyValue::Str(
        CodepointString::try_from_codepoints(directory.to_vec()).expect("範囲内"),
    ))?;
    let fd = open_dir_chain(cx, &parts)?;
    let mut tmp = cps(".");
    tmp.extend_from_slice(name);
    tmp.extend(cps(&format!(".{}.tmp", std::process::id())));
    cx.site(Site::Open, Phase::Before)?;
    let tmp_bytes = enc(&tmp)?;
    let out = os::retry(|| os::create_excl_at(fd.as_fd(), &tmp_bytes, 0o600))
        .map_err(|error| os_err(error, Some(&tmp)))?;
    cx.site(Site::Open, Phase::After)?;
    let mut view = raw;
    while !view.is_empty() {
        let count = call(cx, Site::Write, None, || os::write(out.as_fd(), view))?;
        view = &view[count..];
    }
    call(cx, Site::Fsync, None, || os::fsync(out.as_fd()))?;
    drop(out);
    cx.site(Site::Rename, Phase::Before)?;
    let name_bytes = enc(name)?;
    os::retry(|| {
        dev_workflow_platform::r4h::renameat(fd.as_fd(), &tmp_bytes, fd.as_fd(), &name_bytes)
    })
    .map_err(|error| rename_error(error, &tmp, name))?;
    cx.site(Site::Rename, Phase::After)?;
    call(cx, Site::Fsync, None, || os::fsync(fd.as_fd()))?;
    Ok(())
}

/// `os.path.lexists(path)`: `os.lstat(path)` の `OSError`・`ValueError` は「無い」。文字列でない値は `TypeError`
/// (`lstat: path should be string, bytes or os.PathLike, not <型>`)で、捕まえない。相対のパスは今のフォルダから見る。
pub fn lexists(cx: &Cx<'_>, path: &PyValue) -> Result<bool, PyException> {
    cx.site(Site::Lstat, Phase::Before)?;
    let Some(text) = path.as_str() else {
        return Err(PyException::type_error(&format!(
            "lstat: path should be string, bytes or os.PathLike, not {}",
            path.type_name()
        )));
    };
    let Ok(bytes) = enc(text.as_codepoints()) else {
        return Ok(false);
    };
    let found = match os::retry(|| lstat_path(&bytes)) {
        Ok(()) => true,
        Err(error) if error.raw_os_error() == Some(os::EINTR) && os::take_sigint() => {
            return Err(super::runtime::keyboard_interrupt());
        }
        Err(_) => false,
    };
    if found {
        cx.site(Site::Lstat, Phase::After)?;
    }
    Ok(found)
}

/// `lstat(path)` の成否(相対のパスは今のフォルダから)。
fn lstat_path(bytes: &[u8]) -> io::Result<()> {
    use std::os::unix::ffi::OsStrExt;
    std::fs::symlink_metadata(std::ffi::OsStr::from_bytes(bytes)).map(|_| ())
}

#[cfg(test)]
pub(super) mod tests {
    use super::super::runtime::{HostEnv, Inject, Plain};
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;
    use std::cell::RefCell;
    use std::path::{Path, PathBuf};

    /// テスト用の作業フォルダ(`TMPDIR` の下)。
    pub struct Scratch(pub PathBuf);

    impl Scratch {
        pub fn new(name: &str) -> Self {
            static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
            let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            let path = std::env::temp_dir().join(format!("r4h-{name}-{}-{n}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir_all(&path).unwrap();
            Self(std::fs::canonicalize(&path).unwrap())
        }

        pub fn path(&self, rel: &str) -> PathBuf {
            self.0.join(rel)
        }

        pub fn text(&self, rel: &str) -> PyValue {
            PyValue::from(self.path(rel).to_str().unwrap())
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = std::process::Command::new("chmod")
                .args(["-R", "u+rwx"])
                .arg(&self.0)
                .status();
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    /// `SIGINT` の印はプロセスで 1 つなので、差し込みの地点を通るテストを 1 つずつ流す。
    pub fn serial() -> std::sync::MutexGuard<'static, ()> {
        static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
        LOCK.lock().unwrap_or_else(|error| error.into_inner())
    }

    /// 自分へ `SIGINT` を送るテストを、別プロセスで流す(S2E の別プロセスの検査と同じ形)。印はプロセスで 1 つなので、
    /// 同じテストの実行ファイルに入ったほかのテスト(S2E の写しを含む。`serial` の錠が効かない)へ混ざらないようにする。
    /// `module` は呼ぶテストの `module_path!()`、`name` はテストの関数の名前。この名前だけを `--exact` で流す子の回なら
    /// 真を返す(本体を流す)。親の回は、テストの実行ファイルを起動し直し、子が 1 件を通したことを確かめて偽を返す。
    pub fn isolated(module: &str, name: &str) -> bool {
        // libtest の名前は、`module_path!()` の先頭の crate の名前を除いた形。
        let full = format!(
            "{}::{name}",
            module.split_once("::").map_or(module, |(_, rest)| rest)
        );
        let args: Vec<String> = std::env::args().collect();
        if args.iter().any(|arg| arg == "--exact") && args.contains(&full) {
            return true;
        }
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", &full, "--nocapture", "--test-threads=1"])
            .output()
            .unwrap();
        let text = format!(
            "{}\n{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(
            output.status.success(),
            "別プロセスの検査が失敗({full}): {text}"
        );
        assert!(
            text.contains("1 passed"),
            "別プロセスが検査を流していない({full}): {text}"
        );
        false
    }

    pub fn plain_env() -> HostEnv {
        HostEnv {
            terminal_columns: 80,
            ..HostEnv::default()
        }
    }

    fn with_cx<T>(inject: &dyn Inject, body: impl FnOnce(&Cx<'_>) -> T) -> T {
        let _serial = serial();
        let env = plain_env();
        let cx = Cx { inject, env: &env };
        body(&cx)
    }

    fn message(error: &PyException) -> String {
        format!(
            "{}: {}",
            error.type_name,
            to_string(error.message.as_codepoints())
        )
    }

    #[test]
    fn split_follows_the_legacy_checks() {
        let s = |text: &str| split(&PyValue::from(text)).map_err(|e| message(&e));
        assert_eq!(s("/a/b").unwrap(), vec![cps("a"), cps("b")]);
        assert_eq!(s("a").unwrap_err(), "Stop: 絶対パスが必要");
        assert_eq!(s("").unwrap_err(), "Stop: 絶対パスが必要");
        for bad in ["/", "/a/", "//a", "/a/./b", "/a/../b", "/."] {
            assert_eq!(s(bad).unwrap_err(), "Stop: 正規化されていないパス", "{bad}");
        }
        assert_eq!(
            message(&split(&PyValue::List(Vec::new())).unwrap_err()),
            "Stop: 絶対パスが必要"
        );
    }

    #[test]
    fn read_regular_reports_each_failure_in_the_legacy_order() {
        let scratch = Scratch::new("read");
        std::fs::write(scratch.path("f"), b"body").unwrap();
        std::fs::create_dir(scratch.path("d")).unwrap();
        std::os::unix::fs::symlink("f", scratch.path("link")).unwrap();
        std::fs::write(scratch.path("big"), vec![b'x'; 11]).unwrap();
        with_cx(&Plain, |cx| {
            let read = |rel: &str, limit: i64| {
                read_regular(cx, &scratch.text(rel), limit).map_err(|e| message(&e))
            };
            assert_eq!(read("f", 4).unwrap(), b"body");
            assert_eq!(read("d", 4).unwrap_err(), "Stop: 通常ファイルでない");
            assert_eq!(read("link", 4).unwrap_err(), "Stop: 通常ファイルでない");
            assert_eq!(read("big", 10).unwrap_err(), "Stop: 読み取りの上限を超える");
            assert_eq!(
                read("nonexist", 10).unwrap_err(),
                "FileNotFoundError: [Errno 2] No such file or directory: 'nonexist'"
            );
            assert_eq!(
                read("f/x", 10).unwrap_err(),
                "NotADirectoryError: [Errno 20] Not a directory: 'f'"
            );
            // 途中のシンボリックリンクも `O_DIRECTORY|O_NOFOLLOW` で ENOTDIR(Linux)。
            if cfg!(target_os = "linux") {
                std::os::unix::fs::symlink("d", scratch.path("dl")).unwrap();
                assert_eq!(
                    read("dl/x", 10).unwrap_err(),
                    "NotADirectoryError: [Errno 20] Not a directory: 'dl'"
                );
            }
        });
    }

    /// 地点ごとに、決まった回で 1 回だけ呼ぶ差し込み。
    pub struct OnceAt {
        pub site: Site,
        pub phase: Phase,
        pub nth: usize,
        pub seen: RefCell<usize>,
        pub action: Box<dyn Fn()>,
    }

    impl Inject for OnceAt {
        fn at(&self, site: Site, phase: Phase) {
            if site == self.site && phase == self.phase {
                let mut seen = self.seen.borrow_mut();
                *seen += 1;
                if *seen == self.nth {
                    (self.action)();
                }
            }
        }
    }

    fn once_at(site: Site, phase: Phase, nth: usize, action: impl Fn() + 'static) -> OnceAt {
        OnceAt {
            site,
            phase,
            nth,
            seen: RefCell::new(0),
            action: Box::new(action),
        }
    }

    #[test]
    fn changes_between_the_calls_are_reported() {
        let scratch = Scratch::new("change");
        let file = scratch.path("f");
        std::fs::write(&file, b"0123").unwrap();
        // 開く間(ファイルの `open` の後)に大きくなる。`/` と各段のフォルダを開いた後が、ファイルの `open`。
        let nth = scratch.0.components().count() + 1;
        let grow = file.clone();
        let inject = once_at(Site::Open, Phase::After, nth, move || {
            std::fs::write(&grow, b"01234").unwrap();
        });
        with_cx(&inject, |cx| {
            let error = read_regular(cx, &scratch.text("f"), 100).unwrap_err();
            assert_eq!(message(&error), "Stop: 開く間に変わった");
        });
        // 読み取りの後に短くなると、`fstat` の大きさが変わる。
        std::fs::write(&file, b"0123").unwrap();
        let shrink = file.clone();
        let inject = once_at(Site::Read, Phase::After, 1, move || {
            std::fs::OpenOptions::new()
                .write(true)
                .open(&shrink)
                .unwrap()
                .set_len(2)
                .unwrap();
        });
        with_cx(&inject, |cx| {
            let error = read_regular(cx, &scratch.text("f"), 100).unwrap_err();
            assert_eq!(message(&error), "Stop: 読み取り中に変わった");
        });
        // 読み取りの前に短くなる(0 バイトで終わる)。
        std::fs::write(&file, b"0123").unwrap();
        let shrink = file.clone();
        let inject = once_at(Site::Read, Phase::Before, 1, move || {
            std::fs::OpenOptions::new()
                .write(true)
                .open(&shrink)
                .unwrap()
                .set_len(0)
                .unwrap();
        });
        with_cx(&inject, |cx| {
            let error = read_regular(cx, &scratch.text("f"), 100).unwrap_err();
            assert_eq!(message(&error), "Stop: 読み取り中に短くなった");
        });
        // 読み切った後に大きくなる。
        std::fs::write(&file, b"0123").unwrap();
        let grow = file.clone();
        let inject = once_at(Site::Read, Phase::Before, 2, move || {
            use std::io::Write;
            std::fs::OpenOptions::new()
                .append(true)
                .open(&grow)
                .unwrap()
                .write_all(b"x")
                .unwrap();
        });
        with_cx(&inject, |cx| {
            let error = read_regular(cx, &scratch.text("f"), 100).unwrap_err();
            assert_eq!(message(&error), "Stop: 読み取り中に大きくなった");
        });
    }

    #[test]
    fn ensure_store_and_write_new_file_follow_the_legacy_steps() {
        let scratch = Scratch::new("write");
        let store = scratch.path("a/b");
        let store_text = PyValue::from(store.to_str().unwrap());
        with_cx(&Plain, |cx| {
            ensure_store(cx, &store_text).unwrap();
            ensure_store(cx, &store_text).unwrap();
            let dir = cps(store.to_str().unwrap());
            write_new_file(cx, &dir, &cps("p.json"), b"{}\n").unwrap();
            assert_eq!(std::fs::read(store.join("p.json")).unwrap(), b"{}\n");
            write_new_file(cx, &dir, &cps("p.json"), b"[]\n").unwrap();
            assert_eq!(std::fs::read(store.join("p.json")).unwrap(), b"[]\n");
            // 名前の所がフォルダなら、rename の 2 つの名前で止まり、一時ファイルが残る。
            std::fs::create_dir(store.join("q.json")).unwrap();
            let error = write_new_file(cx, &dir, &cps("q.json"), b"x").unwrap_err();
            let pid = std::process::id();
            assert_eq!(
                message(&error),
                format!(
                    "IsADirectoryError: [Errno 21] Is a directory: '.q.json.{pid}.tmp' -> 'q.json'"
                )
            );
            assert_eq!(
                std::fs::read(store.join(format!(".q.json.{pid}.tmp"))).unwrap(),
                b"x"
            );
            // 一時ファイルが既にあれば `FileExistsError`。
            let error = write_new_file(cx, &dir, &cps("q.json"), b"x").unwrap_err();
            assert_eq!(
                message(&error),
                format!("FileExistsError: [Errno 17] File exists: '.q.json.{pid}.tmp'")
            );
            // 置き場の途中がファイルなら `NotADirectoryError`。
            std::fs::write(scratch.path("file"), b"").unwrap();
            let error = ensure_store(cx, &scratch.text("file/x")).unwrap_err();
            assert_eq!(
                message(&error),
                "NotADirectoryError: [Errno 20] Not a directory: 'file'"
            );
            assert_eq!(
                message(&ensure_store(cx, &scratch.text("x/")).unwrap_err()),
                "Stop: 正規化されていないパス"
            );
        });
        use std::os::unix::fs::PermissionsExt;
        let mode = |path: &Path| std::fs::metadata(path).unwrap().permissions().mode() & 0o7777;
        // umask で 0o700 と 0o600 から落ちる(既定の umask 022 では、そのまま)。
        assert_eq!(mode(&store) & 0o077, 0);
        assert_eq!(mode(&store.join("p.json")) & 0o177, 0);
    }

    /// 本文の全体を 1 回の `write` から始め、地点が open(各段と一時ファイル)・write・fsync・rename・fsync の順に並ぶ。
    /// 短い書き込み(残りを書き直す形)は、ここでは起きない。段 B の比較器の `RLIMIT_FSIZE` の場面(本文の途中で
    /// 書けなくなる)で、旧版と同じ所で止まることを確かめる。
    #[test]
    fn the_whole_body_starts_with_one_write_in_the_legacy_order() {
        let scratch = Scratch::new("short");
        struct Writes(RefCell<Vec<(Site, Phase)>>);
        impl Inject for Writes {
            fn at(&self, site: Site, phase: Phase) {
                self.0.borrow_mut().push((site, phase));
            }
        }
        let writes = Writes(RefCell::new(Vec::new()));
        with_cx(&writes, |cx| {
            let dir = cps(scratch.0.to_str().unwrap());
            write_new_file(cx, &dir, &cps("x"), &vec![b'a'; 100_000]).unwrap();
        });
        let sites: Vec<&str> = writes
            .0
            .borrow()
            .iter()
            .filter(|(_, phase)| *phase == Phase::Before)
            .map(|(site, _)| site.name())
            .collect();
        let depth = scratch.0.components().count() - 1;
        let mut expected = vec!["open"; depth + 1];
        expected.extend(["open", "write", "fsync", "rename", "fsync"]);
        assert_eq!(sites, expected);
    }

    #[test]
    fn lexists_treats_failures_as_absent_but_not_type_errors() {
        let scratch = Scratch::new("lexists");
        std::os::unix::fs::symlink("missing", scratch.path("broken")).unwrap();
        with_cx(&Plain, |cx| {
            assert!(lexists(cx, &scratch.text("broken")).unwrap());
            assert!(!lexists(cx, &scratch.text("none")).unwrap());
            assert!(!lexists(cx, &PyValue::from("a\u{0}b")).unwrap());
            let error = lexists(cx, &PyValue::List(Vec::new())).unwrap_err();
            assert_eq!(
                message(&error),
                "TypeError: lstat: path should be string, bytes or os.PathLike, not list"
            );
        });
    }
}
