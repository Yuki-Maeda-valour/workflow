//! 設定とスクリプトの比較(無人ループを始めたときと今で、設定とスクリプトが同じかを比べる検査)の例外(旧版の `environment_command`)。固定の本文と、保持した値に一致する `verify` だけを、許可リストを
//! 通さずに許す。控えと照合器は、保持した確認用の値と同じ中身かを、開いて確かめる。
use super::input::Environment;
use super::lex::Command;
use super::paths::{Ctx, Outcome, abspath, eq, refuse};
use crate::commands::environment_guard::fsio;
use crate::commands::environment_guard::pyops::Cps;
use dev_workflow_platform::environment_guard as os;
use std::os::fd::AsFd;

/// 照合器と控えの、大きさの上限。
const GUARD_LIMIT: u64 = 1_048_576;
const STATE_LIMIT: u64 = 8_388_608;

/// 照合器を読み込む固定の本文(旧版の `ENVIRONMENT_LOADER`)。比較器が、旧版と同じ字面かを確かめる。
pub const LOADER: &str = r##"import os,sys,stat,re,hashlib,json,signal

def load_guard(expected, path):
    if not re.fullmatch("[a-f0-9]{64}", expected):
        raise RuntimeError("hash")
    parts = path.split("/")
    if not path.startswith("/") or len(parts) > 129 or any(p in ("", ".", "..") for p in parts[1:]):
        raise RuntimeError("path")
    def expired(*unused):
        raise RuntimeError("timeout")
    def identity(st):
        return st.st_dev, st.st_ino, st.st_mode
    def version(st):
        return identity(st), st.st_size, st.st_mtime_ns, st.st_ctime_ns
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 15)
    fd = None
    try:
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        for name in parts[1:-1]:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISDIR(before.st_mode):
                raise RuntimeError("directory")
            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
            if identity(before) != identity(os.fstat(fd)):
                raise RuntimeError("directory changed")
        before = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_size > 1048576:
            raise RuntimeError("file")
        child = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            if version(before) != version(os.fstat(child)):
                raise RuntimeError("file changed")
            raw = b""
            while len(raw) < before.st_size:
                chunk = os.read(child, min(65536, before.st_size - len(raw)))
                if not chunk:
                    raise RuntimeError("short read")
                raw += chunk
            if os.read(child, 1) or version(before) != version(os.fstat(child)):
                raise RuntimeError("file changed")
            if version(before) != version(os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)):
                raise RuntimeError("path changed")
            if hashlib.sha256(raw).hexdigest() != expected:
                raise RuntimeError("hash mismatch")
            return raw
        finally:
            os.close(child)
    finally:
        if fd is not None:
            os.close(fd)
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)

args = []
try:
    expected, path, *args = sys.argv[1:]
    raw = load_guard(expected, path)
    sys.argv = [path, *args]
    exec(compile(raw, path, "exec"), {"__name__":"__main__", "__file__":path})
except (Exception, SystemExit) as exc:
    if isinstance(exc, SystemExit) and exc.code in (0, None):
        raise
    if args[:1] == ["hook"]:
        print(json.dumps({"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"deny","message":"環境の保持値との照合に失敗"}}}))
        raise SystemExit(0)
    print("ERROR [environment-guard] 保持した検査用コピーを安全に実行できない", file=sys.stderr)
    raise SystemExit(20)
"##;

/// 設定とスクリプトの比較のコマンドか。名前が一致する照合器を、ほかの形で呼ぶ物は拒否する。
pub fn environment_command(ctx: &Ctx<'_>, command: &Command) -> Outcome<bool> {
    let Some(held) = &ctx.settings.environment else {
        return Ok(false);
    };
    let is = |at: usize, value: &[u32]| command.words[at].text == value;
    let fixed = |at: usize, value: &str| eq(&command.words[at].text, value);
    let verify = command.words.len() == 12
        && ["python3", "-I", "-B", "-c", LOADER]
            .iter()
            .enumerate()
            .all(|(at, value)| fixed(at, value))
        && is(5, &held.guard_sha256)
        && is(6, &held.guard)
        && fixed(7, "verify")
        && fixed(8, "--state")
        && is(9, &held.state)
        && fixed(10, "--expect-sha256")
        && is(11, &held.state_sha256);
    if !verify {
        if command.words.iter().any(|word| word.text == held.guard) {
            return Err(refuse("環境照合器は固定本文と保持引数の verify だけ"));
        }
        return Ok(false);
    }
    if !command.assigns.is_empty() || !command.redirects.is_empty() {
        return Err(refuse("環境照合器に代入・リダイレクトを付けない"));
    }
    if !is_sha256(&held.state_sha256) || !is_sha256(&held.guard_sha256) {
        return Err(refuse("環境の保持 hash が不正"));
    }
    check_held(held, &held.guard, &held.guard_sha256)?;
    check_held(held, &held.state, &held.state_sha256)?;
    Ok(true)
}

fn is_sha256(text: &[u32]) -> bool {
    let hex = |c: &u32| matches!(c, 0x30..=0x39 | 0x61..=0x66);
    text.len() == 64 && text.iter().all(hex)
}

/// 1 つのファイルを、リンクをたどらずに開き、保持した値と比べる。
fn check_held(held: &Environment, path: &[u32], expected: &[u32]) -> Outcome<()> {
    let full = abspath(path)?;
    let parts: Vec<Cps> = full.split(|c| *c == 0x2f).map(<[u32]>::to_vec).collect();
    let (name, folders) = parts[1..].split_last().expect("絶対パスは `/` を含む");
    let mut folder = fsio::open_root()?;
    for part in folders {
        folder = fsio::open_dir_at(folder.as_fd(), part)?;
    }
    let before = fsio::lstat_at(folder.as_fd(), name)?;
    let limit = if path == held.guard {
        GUARD_LIMIT
    } else {
        STATE_LIMIT
    };
    let size = u64::try_from(before.size).unwrap_or(u64::MAX);
    if before.kind() != os::S_IFREG || size > limit {
        return Err(refuse("環境の控えが通常ファイルでないか上限を超える"));
    }
    let bytes = fsio::enc(name)?;
    let file = os::retry(|| os::open_read_at(folder.as_fd(), &bytes))
        .map_err(|error| fsio::os_err(error, Some(name)))?;
    if fsio::identity(&before) != fsio::identity(&fsio::fstat(file.as_fd())?) {
        return Err(refuse("環境の控えが読取前に変わった"));
    }
    let read = |buffer: &mut [u8]| {
        os::retry(|| os::read(file.as_fd(), buffer)).map_err(|error| fsio::os_err(error, None))
    };
    let mut raw = Vec::new();
    let mut buffer = vec![0; 65536];
    while (raw.len() as u64) < size {
        let want = usize::try_from(size - raw.len() as u64).unwrap_or(usize::MAX);
        let want = want.min(buffer.len());
        let count = read(&mut buffer[..want])?;
        if count == 0 {
            return Err(refuse("環境の控えが短くなった"));
        }
        raw.extend_from_slice(&buffer[..count]);
    }
    if read(&mut buffer[..1])? > 0 || !eq(expected, &fsio::sha(&raw)) {
        return Err(refuse("環境の控えが保持 hash と違う"));
    }
    Ok(())
}
