//! パスの判定と論理の cwd: bash の `[ -f ]`・`[ -s ]`・`[ -d ]`・`[ -x ]`・`[ -e ]`・`[ -L ]`(物理で辿る)、
//! 論理の `cd`(`cd_builtin`・`change_to_directory`・`sh_canonpath`)、`pwd -P`、コマンド置換の中の
//! `real_dir`(699 行)、bash のコマンドの探し方(`search_for_command`)。
//!
//! Rust はプロセスの cwd を移さない。旧版が `cd` で移った後(ログの置き場の固定)は、字面の cwd(`Logical`)と、
//! いま居るフォルダ(platform の `Cwd`)を `Place` として一緒に持ち、相対の名前はそのフォルダから操作する。
use dev_workflow_platform::implement_agent as os;
use os::Cwd;
use std::ffi::OsStr;
use std::fs;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::MetadataExt;
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// 絶対パスか。
pub fn is_absolute(p: &[u8]) -> bool {
    p.first() == Some(&b'/')
}

/// `[ -f ]`(リンクを辿る)。
pub fn is_file(p: &[u8]) -> bool {
    !p.is_empty() && fs::metadata(path(p)).is_ok_and(|m| m.is_file())
}

/// `[ -d ]`。
pub fn is_dir(p: &[u8]) -> bool {
    !p.is_empty() && fs::metadata(path(p)).is_ok_and(|m| m.is_dir())
}

/// `[ -e ]`。
pub fn exists(p: &[u8]) -> bool {
    !p.is_empty() && fs::metadata(path(p)).is_ok()
}

/// `[ -s ]`(大きさが 0 より大きい)。
pub fn non_empty(p: &[u8]) -> bool {
    !p.is_empty() && fs::metadata(path(p)).is_ok_and(|m| m.size() > 0)
}

/// `[ -L ]`。
pub fn is_link(p: &[u8]) -> bool {
    !p.is_empty() && fs::symlink_metadata(path(p)).is_ok_and(|m| m.file_type().is_symlink())
}

/// `[ -x ]`(実効の uid)。
pub fn executable(p: &[u8]) -> bool {
    !p.is_empty() && os::effective_access(p, os::Access::Execute)
}

/// 現在のフォルダの物理パス(`getcwd`)。失敗の番号も返す。
pub fn getcwd() -> Result<Vec<u8>, i32> {
    os::getcwd().map_err(|e| e.raw_os_error().unwrap_or(os::errno::ENOENT))
}

/// リンクを辿った (device, inode)(`same_file`)。
pub fn identity_follow(p: &[u8]) -> Option<(u64, u64)> {
    fs::metadata(path(p)).ok().map(|m| (m.dev(), m.ino()))
}

/// bash がリンクを辿る段数の上限(`pathphys.c` の `MAXSYMLINKS`。値は `sys/param.h` のもので、glibc は 20、
/// Mac は 32)。
#[cfg(not(target_os = "macos"))]
pub const MAX_SYMLINKS: usize = 20;
#[cfg(target_os = "macos")]
pub const MAX_SYMLINKS: usize = 32;

/// 先頭の `/` の数(ちょうど 2 つなら 2、ほかは 1。`DOUBLE_SLASH`)。
fn root_length(p: &[u8]) -> usize {
    if p.starts_with(b"//") && !p.starts_with(b"///") {
        2
    } else {
        1
    }
}

/// bash 5.2 の `sh_physpath`(`lib/sh/pathphys.c`): 要素を前から 1 つずつ足し、symlink ならリンク先に替えて解く。
/// C ライブラリの `realpath` は、先頭の `//` の扱いが種類で違うので使わない。`realpath` と違う所:
/// - 先頭のちょうど 2 つの `/` を残す。絶対のリンク先では、リンク先と残りをつないだ字で数え直す(`/` を指す
///   リンクの後に `/x` が続くと `//x` になる)。
/// - 要素が在るかは `readlink` だけで見る。`.` と `..` の前がフォルダかは見ない。
/// - リンクの段数と長さの上限を超えたら失敗する(kernel では辿れる段数でも失敗する)。
pub fn physpath(p: &[u8]) -> Option<Vec<u8>> {
    if p.is_empty() {
        return None;
    }
    let mut work = p.to_vec();
    let mut at = root_length(&work);
    let mut base = at;
    let mut out = work.get(..at)?.to_vec();
    let mut links = 0usize;
    while let Some(&first) = work.get(at) {
        if first == b'/' {
            at += 1;
            continue;
        }
        let tail = work.get(at..)?;
        let length = tail.iter().position(|b| *b == b'/').unwrap_or(tail.len());
        let (name, rest) = tail.split_at(length);
        at += length;
        if name == b"." {
            continue;
        }
        if name == b".." {
            while out.len() > base && out.pop() != Some(b'/') {}
            continue;
        }
        let before = out.len();
        if before != base {
            out.push(b'/');
        }
        if out.len() + name.len() > os::PATH_MAX {
            return None;
        }
        out.extend_from_slice(name);
        let target = match fs::read_link(path(&out)) {
            Ok(target) => target.into_os_string().into_vec(),
            // symlink でない。
            Err(error) if error.raw_os_error() == Some(os::errno::EINVAL) => continue,
            Err(_) => return None,
        };
        links += 1;
        if links > MAX_SYMLINKS || rest.len() + target.len() + 2 >= os::PATH_MAX {
            return None;
        }
        work = [target.as_slice(), rest].concat();
        if target.first() == Some(&b'/') {
            at = root_length(&work);
            base = at;
            out = work.get(..at)?.to_vec();
        } else {
            at = 0;
            out.truncate(before);
        }
    }
    Some(out)
}

/// bash の `sh_canonpath(path, PATH_CHECKDOTDOT|PATH_CHECKEXISTS)`: 字面で `.` と `..` と重なった `/`
/// を消す。`..` の前はフォルダであること、結果が在ることを確かめる。先頭のちょうど 2 つの `/` は残す。
pub fn canonpath(p: &[u8]) -> Option<Vec<u8>> {
    if p.first() != Some(&b'/') {
        return None;
    }
    let double = p.starts_with(b"//") && !p.starts_with(b"///");
    let mut parts: Vec<&[u8]> = Vec::new();
    for segment in p.split(|b| *b == b'/') {
        match segment {
            b"" | b"." => {}
            b".." => {
                // PATH_CHECKDOTDOT: `..` の前までの字面がフォルダであること。
                let prefix = join(double, &parts);
                if !is_dir(&prefix) {
                    return None;
                }
                parts.pop();
            }
            other => parts.push(other),
        }
    }
    let out = join(double, &parts);
    // PATH_CHECKEXISTS。
    if !exists(&out) {
        return None;
    }
    Some(out)
}

fn join(double: bool, parts: &[&[u8]]) -> Vec<u8> {
    let mut out = if double { b"/".to_vec() } else { Vec::new() };
    for part in parts {
        out.push(b'/');
        out.extend_from_slice(part);
    }
    if out.is_empty() || out == b"/" {
        return if double {
            b"//".to_vec()
        } else {
            b"/".to_vec()
        };
    }
    out
}

/// bash の `make_absolute`(相対なら論理の cwd に `/` でつなぐ)。
fn make_absolute(dir: &[u8], cwd: Option<&[u8]>) -> Vec<u8> {
    if dir.first() == Some(&b'/') {
        return dir.to_vec();
    }
    let mut out = cwd.map(<[u8]>::to_vec).unwrap_or_default();
    if out.last() != Some(&b'/') {
        out.push(b'/');
    }
    out.extend_from_slice(dir);
    out
}

/// bash の論理の cwd(`the_current_working_directory`)と、`cd` が見る変数。
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Logical {
    /// `the_current_working_directory`(起動で決められなければ無し)。
    pub cwd: Option<Vec<u8>>,
    /// `HOME` の値(変数が無ければ無し)。
    pub home: Option<Vec<u8>>,
    /// `OLDPWD` の値(起動時にフォルダでなければ、値の無い変数)。
    pub oldpwd: Option<Vec<u8>>,
}

/// `cd` の結果。
#[derive(Debug)]
pub struct Cd {
    /// 成功したか(終了値 0)。
    pub ok: bool,
    /// stdout へ出したもの(`cd -` の行き先・`cd --help` の文)。
    pub stdout: Vec<u8>,
    /// 移った後の論理の cwd。
    pub cwd: Option<Vec<u8>>,
    /// 移った先のフォルダ(サブシェルが居る所。失敗なら無し)。
    pub place: Option<Cwd>,
    /// 失敗の理由(bash が文を出す。`real_dir` は捨てる)。
    pub error: Option<CdError>,
    /// 移れたが、移った先の getcwd が失敗したときの番号(bash が文を出す。`real_dir` は捨てる)。
    pub lost: Option<i32>,
    /// `-P` で移ったか(`PWD` は物理パス)。
    pub physical: bool,
}

/// `cd` の失敗の理由。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CdError {
    /// `cd --help`(文は stdout へ出て、終了値 2)。
    Help,
    /// 不明な選択肢の字。
    Option(u8),
    HomeNotSet,
    OldpwdNotSet,
    /// `chdir` の失敗(行き先の字面と errno)。
    Os(Vec<u8>, i32),
}

/// 組み込みの `cd --help` の文(bash 5.2.21)。
pub const CD_HELP: &[u8] = include_bytes!("cd_help.txt");

/// サブシェルの中の論理の `cd <arg>`(`-P` の無い `cd "$1"`。CDPATH は 107 行で消してある)。`state` は移る前の
/// 論理の cwd、`here` はいま居るフォルダ(字面の絶対パスで移れないときだけ使う)。移った先は `Cd::place` に持ち、
/// `here` は変えない。
pub fn cd(here: &Cwd, state: &Logical, arg: &[u8]) -> Cd {
    let fail = |error: CdError| Cd {
        ok: false,
        stdout: Vec::new(),
        cwd: state.cwd.clone(),
        place: None,
        error: Some(error),
        lost: None,
        physical: false,
    };
    // internal_getopt(list, "eLP"): `-` だけと、`-` で始まらない字は選択肢ではない。
    let mut no_symlinks = false;
    let mut operand: Option<&[u8]> = Some(arg);
    if arg == b"--" {
        operand = None;
    } else if arg == b"--help" {
        // CASE_HELPOPT: builtin_help の後に EX_USAGE。
        return Cd {
            stdout: CD_HELP.to_vec(),
            ..fail(CdError::Help)
        };
    } else if arg.len() > 1 && arg.first() == Some(&b'-') {
        for &ch in arg.get(1..).unwrap_or_default() {
            match ch {
                b'P' => no_symlinks = true,
                b'L' => no_symlinks = false,
                b'e' => {}
                other => return fail(CdError::Option(other)),
            }
        }
        operand = None;
    }
    let mut print = false;
    let dirname: Vec<u8> = match operand {
        None => match &state.home {
            Some(home) => home.clone(),
            None => return fail(CdError::HomeNotSet),
        },
        Some(b"-") => match &state.oldpwd {
            Some(old) => {
                print = true;
                old.clone()
            }
            None => return fail(CdError::OldpwdNotSet),
        },
        Some(other) => other.to_vec(),
    };
    let place = std::cell::RefCell::new(None);
    let mut chdir = |target: &[u8]| {
        let moved = here
            .descend(target, true)
            .map_err(|error| error.raw_os_error().unwrap_or(os::errno::EIO))?;
        *place.borrow_mut() = Some(moved);
        Ok(())
    };
    let lost = std::cell::Cell::new(None);
    let resetpwd = |_: &[u8]| {
        let place = place.borrow();
        getcwd_of(place.as_ref()?)
            .inspect_err(|errno| lost.set(Some(*errno)))
            .ok()
    };
    let cwd = match change_to_directory(state, &dirname, no_symlinks, &mut chdir, &resetpwd) {
        Ok(cwd) => cwd,
        Err(errno) => return fail(CdError::Os(dirname, errno)),
    };
    let mut stdout = Vec::new();
    if print {
        stdout.extend_from_slice(&dirname);
        stdout.push(b'\n');
    }
    Cd {
        ok: true,
        stdout,
        cwd: Some(cwd),
        place: place.into_inner(),
        error: None,
        lost: lost.get(),
        physical: no_symlinks,
    }
}

/// `change_to_directory`(移った後の論理の cwd を返す)。`chdir` は移る操作、`resetpwd` は、字面を整えられなかった
/// ときに移った先を読む操作。
fn change_to_directory(
    state: &Logical,
    newdir: &[u8],
    nolinks: bool,
    chdir: &mut dyn FnMut(&[u8]) -> Result<(), i32>,
    resetpwd: &dyn Fn(&[u8]) -> Option<Vec<u8>>,
) -> Result<Vec<u8>, i32> {
    let t = make_absolute(newdir, state.cwd.as_deref());
    let canon = if nolinks { physpath(&t) } else { canonpath(&t) };
    let (tdir, canon_failed) = match canon {
        Some(c) if !c.is_empty() => (c, false),
        _ => (t, true),
    };
    let target = if nolinks { newdir } else { &tdir };
    let errno = match chdir(target) {
        Ok(()) if canon_failed => return Ok(resetpwd(target).unwrap_or(tdir)),
        Ok(()) => return Ok(tdir),
        Err(errno) => errno,
    };
    if nolinks {
        return Err(errno);
    }
    // 字面のまま移り直す(POSIX モードでないとき)。
    if chdir(newdir).is_ok() {
        return Ok(resetpwd(newdir).unwrap_or(tdir));
    }
    Err(errno)
}

/// 旧版の今のフォルダ: 字面(`PWD`・`OLDPWD`・論理の cwd)と、いま居るフォルダ。
#[derive(Debug, Default)]
pub struct Place {
    /// 論理の cwd と `cd` が見る値。
    pub logical: Logical,
    /// いま居るフォルダ。
    pub here: Cwd,
    /// `PWD` の値(決められなければ無し)。
    pub pwd: Option<Vec<u8>>,
    /// スクリプトの本体で `cd` をしたか(した後は、`OLDPWD` に値があり、子へ渡る)。
    pub changed: bool,
}

impl Place {
    /// `bindpwd`: `OLDPWD` に前の `PWD` を、`PWD` に移った先を入れる。
    fn bind(&mut self, cwd: Vec<u8>, nolinks: bool) {
        let shown = if nolinks {
            physpath(&cwd).unwrap_or_else(|| cwd.clone())
        } else {
            cwd.clone()
        };
        self.logical.cwd = Some(cwd);
        self.logical.oldpwd = Some(self.pwd.take().unwrap_or_default());
        self.pwd = Some(shown);
        self.changed = true;
    }

    /// スクリプトの本体の `cd -P -- "<name>"`(767・789 行)。失敗したら居る所は変わらない。
    pub fn cd_physical(&mut self, name: &[u8]) -> Result<(), i32> {
        let logical = self.logical.clone();
        let cwd = {
            let here = std::cell::RefCell::new(&mut self.here);
            let mut chdir = |target: &[u8]| {
                here.borrow_mut()
                    .enter(target)
                    .map_err(|error| error.raw_os_error().unwrap_or(os::errno::EIO))
            };
            let resetpwd = |_: &[u8]| here.borrow().path().ok();
            change_to_directory(&logical, name, true, &mut chdir, &resetpwd)
        }?;
        self.bind(cwd, true);
        Ok(())
    }

    /// スクリプトの本体の `cd "<フォルダ>"`(995・1034 行)の成功を当てる。元の居る所を返す(`cd_home` に渡す)。
    pub fn move_to(&mut self, moved: Cd) -> Option<Cwd> {
        let (place, cwd) = (moved.place?, moved.cwd?);
        self.bind(cwd, moved.physical);
        Some(std::mem::replace(&mut self.here, place))
    }

    /// `move_to` の後の `cd "$ORIG_PWD"`(997・1036 行)。絶対のパスなら、元の居る所(起動時のフォルダかを知っている)で
    /// 戻る。失敗したら、移った先に居るまま。
    pub fn cd_home(&mut self, before: Cwd, name: &[u8]) -> Result<Option<i32>, i32> {
        if name.first() != Some(&b'/') {
            return self.cd_back(name);
        }
        let away = std::mem::replace(&mut self.here, before);
        let back = self.cd_back(name);
        if back.is_err() && !self.here.is_stuck() {
            self.here = away;
        }
        back
    }

    /// 861 行の `cd "$ORIG_PWD"`(起動時のフォルダへ戻る)。固定も外す(外せなければ `here.is_stuck()` が真)。
    /// 成功の値は、戻った先の getcwd の失敗の番号(bash が文を出して続ける)。
    pub fn cd_back(&mut self, name: &[u8]) -> Result<Option<i32>, i32> {
        let lost = std::cell::Cell::new(None);
        let logical = self.logical.clone();
        let cwd = {
            let here = std::cell::RefCell::new(&mut self.here);
            let mut chdir = |target: &[u8]| {
                here.borrow_mut()
                    .return_to(target)
                    .map_err(|error| error.raw_os_error().unwrap_or(os::errno::EIO))
            };
            let resetpwd = |_: &[u8]| {
                getcwd_of(&here.borrow())
                    .inspect_err(|errno| lost.set(Some(*errno)))
                    .ok()
            };
            change_to_directory(&logical, name, false, &mut chdir, &resetpwd)
        }?;
        self.bind(cwd, false);
        Ok(lost.get())
    }

    /// いま居るフォルダからの `[ -e ]`・`[ -d ]`(リンクを辿る)。
    fn kind(&self, name: &[u8], follow: bool) -> Option<os::EntryKind> {
        self.here.stat(name, follow).ok().map(|stat| stat.kind)
    }

    /// `[ -L ]`。
    pub fn is_link(&self, name: &[u8]) -> bool {
        self.kind(name, false) == Some(os::EntryKind::Symlink)
    }

    /// `[ -e ]`。
    pub fn exists(&self, name: &[u8]) -> bool {
        self.kind(name, true).is_some()
    }

    /// `[ -d ]`。
    pub fn is_dir(&self, name: &[u8]) -> bool {
        self.kind(name, true) == Some(os::EntryKind::Directory)
    }

    /// `pwd -P`。
    pub fn pwd_physical(&self) -> Result<Vec<u8>, i32> {
        pwd_physical(&self.here, self.logical.cwd.as_deref())
    }
}

/// `pwd -P`(`sh_physpath(the_current_working_directory)`。無いか解けなければ getcwd)。
/// 失敗の番号は getcwd のもの(bash は `pwd: error retrieving current directory: …` を出す)。
/// `here` は、論理の cwd が `cwd` の、いま居るフォルダ。
fn pwd_physical(here: &Cwd, cwd: Option<&[u8]>) -> Result<Vec<u8>, i32> {
    if let Some(cwd) = cwd
        && let Some(resolved) = physpath(cwd)
    {
        return Ok(resolved);
    }
    getcwd_of(here)
}

/// 居るフォルダの getcwd(失敗の番号は文に出る)。
fn getcwd_of(here: &Cwd) -> Result<Vec<u8>, i32> {
    here.path()
        .map_err(|error| error.raw_os_error().unwrap_or(os::errno::ENOENT))
}

/// サブシェルの中の `cd` の後の `pwd -P`。字面を解けないとき(リンクの段数の上限・親に検索の権限が無いなど)は、
/// 移った先のフォルダの getcwd。
pub fn pwd_after_cd(moved: &Cd) -> Option<Vec<u8>> {
    pwd_physical(moved.place.as_ref()?, moved.cwd.as_deref()).ok()
}

/// 単体テストが使う。699 行の `real_dir`: `$( ( cd "$1" 2>/dev/null && pwd -P ) || return 1 )` の値(末尾の改行を
/// 除いたもの)。失敗なら `None`。
#[cfg(test)]
pub fn real_dir(here: &Cwd, state: &Logical, arg: &[u8]) -> Option<Vec<u8>> {
    captured(&cd(here, state, arg))
}

/// 移った後の `pwd -P` の失敗の番号(サブシェルの bash が文を出す)。
pub fn pwd_error(moved: &Cd) -> Option<i32> {
    pwd_physical(moved.place.as_ref()?, moved.cwd.as_deref()).err()
}

/// `real_dir` の値(移った結果から)。
pub fn captured(moved: &Cd) -> Option<Vec<u8>> {
    if !moved.ok {
        return None;
    }
    let resolved = pwd_after_cd(moved)?;
    let mut out = moved.stdout.clone();
    out.extend_from_slice(&resolved);
    out.push(b'\n');
    Some(strip_newlines(out))
}

/// コマンド置換の末尾の改行を全部消す。
pub fn strip_newlines(mut out: Vec<u8>) -> Vec<u8> {
    while out.last() == Some(&b'\n') {
        out.pop();
    }
    out
}

/// bash の既定の `PATH`(PATH が無い起動で bash が置く値。子へは渡らない)。
pub const DEFAULT_PATH: &[u8] = b"/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";

/// bash の `file_status` の結果。
#[derive(Clone, Copy, PartialEq, Eq)]
struct Status {
    exists: bool,
    directory: bool,
    executable: bool,
}

fn file_status(here: &Cwd, p: &[u8]) -> Status {
    match here.stat(p, true) {
        Err(_) => Status {
            exists: false,
            directory: false,
            executable: false,
        },
        Ok(stat) if stat.kind == os::EntryKind::Directory => Status {
            exists: true,
            directory: true,
            executable: false,
        },
        Ok(_) => Status {
            exists: true,
            directory: false,
            executable: here.access(p, os::Access::Execute),
        },
    }
}

/// bash の `search_for_command`(ハッシュは空)。`path_list` は bash の `PATH` の値(受け継がなければ
/// 既定の値)、`home` は `HOME` の値(要素の先頭の `~` を展開する)。PATH が空なら名前のまま。
/// 見つからなければ `None`(bash は `command not found` で 127)。
pub fn search_for_command(
    here: &Cwd,
    name: &[u8],
    path_list: &[u8],
    home: Option<&[u8]>,
) -> Option<Vec<u8>> {
    search_noting_dot(here, name, path_list, home).map(|(found, _)| found)
}

/// `search_for_command` と、見つけるまでに今のフォルダを指す `.` で始まる要素を見たか(`dot_found_in_search`)。
pub fn search_noting_dot(
    here: &Cwd,
    name: &[u8],
    path_list: &[u8],
    home: Option<&[u8]>,
) -> Option<(Vec<u8>, bool)> {
    if name.contains(&b'/') {
        return Some((name.to_vec(), false));
    }
    if path_list.is_empty() {
        return Some((name.to_vec(), false));
    }
    let mut dot = false;
    let mut lose_on: Option<Vec<u8>> = None;
    let mut index = 0usize;
    let length = path_list.len();
    while index < length {
        // extract_colon_unit
        if index > 0 && path_list.get(index) == Some(&b':') {
            index += 1;
        }
        let start = index;
        while index < length && path_list.get(index) != Some(&b':') {
            index += 1;
        }
        let mut element = path_list.get(start..index).unwrap_or_default().to_vec();
        if start == index && index < length {
            index += 1;
        }
        if element.is_empty() {
            element = b".".to_vec();
        }
        if element.first() == Some(&b'~') {
            element = tilde(&element, home);
        }
        dot |= element.first() == Some(&b'.') && is_here(here, &element);
        let mut full = element.clone();
        if full.last() != Some(&b'/') {
            full.push(b'/');
        }
        full.extend_from_slice(name);
        let status = file_status(here, &full);
        if !status.exists || status.directory {
            continue;
        }
        if status.executable {
            return Some((full, dot));
        }
        if lose_on.is_none() {
            lose_on = Some(full);
        }
    }
    lose_on.map(|found| (found, dot))
}

/// `same_file(".", <パス>)`。
pub fn is_here(here: &Cwd, p: &[u8]) -> bool {
    let id = |name: &[u8]| here.stat(name, true).ok().map(|stat| (stat.dev, stat.ino));
    id(p).is_some_and(|found| Some(found) == id(b"."))
}

/// `executable_file`(フォルダでなく、実行できる)。
pub fn executable_file(here: &Cwd, p: &[u8]) -> bool {
    file_status(here, p).executable
}

/// 実行できるファイルが PATH にあるか(`command -v` で見つかり、起動もできる)。
pub fn has_executable(here: &Cwd, name: &[u8], path_list: &[u8], home: Option<&[u8]>) -> bool {
    search_for_command(here, name, path_list, home)
        .is_some_and(|found| file_status(here, &found).executable)
}

/// `command -v <名前>` が見つけるか(`/` の無い名前。実行権限の無いファイルでも見つかる)。PATH が空なら、いま居る
/// フォルダの、実行できるファイルだけが見つかる。
pub fn command_v(here: &Cwd, name: &[u8], path_list: &[u8], home: Option<&[u8]>) -> bool {
    if path_list.is_empty() {
        return file_status(here, name).executable;
    }
    search_for_command(here, name, path_list, home).is_some()
}

/// PATH の要素の先頭の `~`・`~/…` を `HOME` で展開する(`~利用者` はそのまま)。
fn tilde(element: &[u8], home: Option<&[u8]>) -> Vec<u8> {
    let rest = element.get(1..).unwrap_or_default();
    if (rest.is_empty() || rest.first() == Some(&b'/'))
        && let Some(home) = home
    {
        let mut out = home.to_vec();
        out.extend_from_slice(rest);
        return out;
    }
    element.to_vec()
}
