//! 地域設定: glibc 2.39 の `setlocale`(旧 bash の警告と、道具の `setlocale(LC_ALL, "")`)、
//! `LC_CTYPE` の文字コードの名前(`nl_langinfo(CODESET)`)、gettext の翻訳の選び方と翻訳ファイル
//! (`coreutils.mo`・`libc.mo`)の読み方、訳した文の文字コードへの変え方。
//!
//! - setlocale は R4G の `reviews_dir/locale.rs` の判定を写し、見つけた所(保管庫か、種類のファイル)を
//!   返すようにした(文字コードの名前を読むため)。glibc は一度試したファイルを覚え、2 回目は開かない
//!   ので `errno` が立たない。その状態を 1 つのプロセスの中で持つ。
//! - gettext(`dcigettext.c`・`l10nflist.c`・Ubuntu の `locale-langpack` の追加): 名前は `LANGUAGE`
//!   (`LC_MESSAGES` の地域設定が `C`・`POSIX`・`C.UTF-8` のときは見ない)か `LC_MESSAGES` の地域設定の名前。
//!   各名前は `locale.alias` で 1 段展開し、`/usr/share/locale` の全部の形、次に
//!   `/usr/share/locale-langpack` の全部の形を探す(基準の容器で strace で確かめた順)。
//! - 翻訳は実行時に読む(基準の表を埋め込まない)。見出しの charset が UTF-8 でなければ、Rust の中で
//!   変えずに道具を起動する(呼び出し側)。
//! - 変え方: 文字コードが `UTF-8` ならそのまま、`ANSI_X3.4-1968` なら ASCII で表せない字を 1 字ずつ `?`
//!   にする(glibc の `//TRANSLIT`。coreutils と libc の日本語の文で、基準の容器の道具と同じことを確かめた)。
use dev_workflow_platform::implement_agent as os;
use std::collections::HashMap;
use std::ffi::OsStr;
use std::io::Read;
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};

/// glibc の種類の番号の順(`LC_ALL` の 6 を除く)。`setlocale(LC_ALL, …)` はこの逆の順に読む。
pub const CATEGORIES: [&str; 12] = [
    "LC_CTYPE",
    "LC_NUMERIC",
    "LC_TIME",
    "LC_COLLATE",
    "LC_MONETARY",
    "LC_MESSAGES",
    "LC_PAPER",
    "LC_NAME",
    "LC_ADDRESS",
    "LC_TELEPHONE",
    "LC_MEASUREMENT",
    "LC_IDENTIFICATION",
];

pub const DEFAULT_PATH: &str = "/usr/lib/locale";
const ARCHIVE: &str = "/usr/lib/locale/locale-archive";
const ALIAS_FILE: &str = "/usr/share/locale/locale.alias";
/// gettext の翻訳ファイルを探す所(基準の容器の glibc。Ubuntu は `locale-langpack` を後に足す)。
pub const CATALOG_DIRS: [&str; 2] = ["/usr/share/locale", "/usr/share/locale-langpack"];
/// `LC_CTYPE` のデータの `CODESET` の番号(glibc 2.39 の `_NL_ITEM_INDEX(_NL_CTYPE_CODESET_NAME)`)。
pub const CODESET_INDEX: usize = 14;
/// `LC_CTYPE` のデータの印(glibc 2.39 の `LIMAGIC(LC_CTYPE)`)。
const CTYPE_MAGIC: u32 = 0x2009_0720;

/// glibc の `_nl_normalize_codeset`: 英数字だけを小文字で残し、数字だけなら `iso` を前に付ける。
pub fn normalize_codeset(codeset: &[u8]) -> Vec<u8> {
    let kept: Vec<u8> = codeset
        .iter()
        .filter(|byte| byte.is_ascii_alphanumeric())
        .map(u8::to_ascii_lowercase)
        .collect();
    if !kept.is_empty() && kept.iter().all(u8::is_ascii_digit) {
        let mut out = b"iso".to_vec();
        out.extend_from_slice(&kept);
        out
    } else {
        kept
    }
}

/// glibc の `valid_locale_name`。
fn valid_name(name: &[u8]) -> bool {
    let n = name.len();
    if n > 255 || name.windows(4).any(|window| window == b"/../") || name == b".." {
        return false;
    }
    if n >= 3 && (name.starts_with(b"../") || name.ends_with(b"/..")) {
        return false;
    }
    !(name.contains(&b'/') && name.first() != Some(&b'/'))
}

fn word(data: &[u8], offset: usize) -> Option<usize> {
    data.get(offset..offset + 4)
        .map(|b| u32::from_ne_bytes([b[0], b[1], b[2], b[3]]) as usize)
}

/// `locale-archive` の名前の表(名前と、その記録の位置)。読めなければ errno。
fn archive_names(data: &[u8]) -> Vec<(Vec<u8>, usize)> {
    let mut names = Vec::new();
    // struct locarhead { magic, serial, namehash_offset, namehash_used, namehash_size, ... }
    let (Some(magic), Some(offset), Some(size)) = (word(data, 0), word(data, 8), word(data, 16))
    else {
        return names;
    };
    if magic != 0xde02_0109 {
        return names;
    }
    for index in 0..size {
        // struct namehashent { hashval, name_offset, locrec_offset }
        let entry = offset + index * 12;
        let (Some(name_offset), Some(record)) = (word(data, entry + 4), word(data, entry + 8))
        else {
            break;
        };
        if name_offset == 0 || record == 0 {
            continue;
        }
        if let Some(rest) = data.get(name_offset..) {
            let end = rest
                .iter()
                .position(|byte| *byte == 0)
                .unwrap_or(rest.len());
            names.push((rest.get(..end).unwrap_or_default().to_vec(), record));
        }
    }
    names
}

/// `_nl_load_locale_from_archive` の名前(文字コードの部分を正規化した名前)。
fn archive_name(name: &[u8]) -> Vec<u8> {
    let Some(dot) = name.iter().position(|byte| *byte == b'.') else {
        return name.to_vec();
    };
    if matches!(name.get(dot + 1), None | Some(b'@')) {
        return name.to_vec();
    }
    let rest = name
        .get(dot + 1..)
        .unwrap_or_default()
        .iter()
        .position(|byte| *byte == b'@')
        .map_or(name.len(), |index| dot + 1 + index);
    let mut out = name.get(..=dot).unwrap_or_default().to_vec();
    out.extend_from_slice(&normalize_codeset(
        name.get(dot + 1..rest).unwrap_or_default(),
    ));
    out.extend_from_slice(name.get(rest..).unwrap_or_default());
    out
}

/// `_nl_expand_alias`(`locale.alias` の最初の行。名前は大文字小文字を区別しない)。
pub fn expand_alias(name: &[u8]) -> Option<Vec<u8>> {
    let data = std::fs::read(ALIAS_FILE).ok()?;
    for line in data.split(|byte| *byte == b'\n') {
        let mut fields = line
            .split(|byte| matches!(byte, b' ' | b'\t' | b'\r'))
            .filter(|field| !field.is_empty());
        let Some(alias) = fields.next() else {
            continue;
        };
        if alias.starts_with(b"#") {
            continue;
        }
        let Some(value) = fields.next() else {
            continue;
        };
        if alias.eq_ignore_ascii_case(name) {
            return Some(value.to_vec());
        }
    }
    None
}

/// `_nl_explode_name` の部分と `mask`。
pub struct Parts {
    pub language: Vec<u8>,
    pub territory: Vec<u8>,
    pub codeset: Option<Vec<u8>>,
    pub normalized: Vec<u8>,
    pub modifier: Vec<u8>,
    pub mask: u32,
}

const XPG_NORM_CODESET: u32 = 1;
const XPG_CODESET: u32 = 2;
const XPG_TERRITORY: u32 = 4;
const XPG_MODIFIER: u32 = 8;

pub fn explode(name: &[u8]) -> Parts {
    let mut parts = Parts {
        language: Vec::new(),
        territory: Vec::new(),
        codeset: None,
        normalized: Vec::new(),
        modifier: Vec::new(),
        mask: 0,
    };
    let language_end = name
        .iter()
        .position(|byte| matches!(byte, b'_' | b'.' | b'@'))
        .unwrap_or(name.len());
    let mut index;
    if language_end == 0 {
        parts.language = name.to_vec();
        index = name.len();
    } else {
        parts.language = name.get(..language_end).unwrap_or_default().to_vec();
        index = language_end;
        if name.get(index) == Some(&b'_') {
            let start = index + 1;
            let end = name
                .get(start..)
                .unwrap_or_default()
                .iter()
                .position(|byte| matches!(byte, b'.' | b'@'))
                .map_or(name.len(), |offset| start + offset);
            parts.territory = name.get(start..end).unwrap_or_default().to_vec();
            parts.mask |= XPG_TERRITORY;
            index = end;
        }
        if name.get(index) == Some(&b'.') {
            let start = index + 1;
            let end = name
                .get(start..)
                .unwrap_or_default()
                .iter()
                .position(|byte| *byte == b'@')
                .map_or(name.len(), |offset| start + offset);
            let codeset = name.get(start..end).unwrap_or_default().to_vec();
            parts.mask |= XPG_CODESET;
            if !codeset.is_empty() {
                let normalized = normalize_codeset(&codeset);
                if normalized != codeset {
                    parts.normalized = normalized;
                    parts.mask |= XPG_NORM_CODESET;
                }
            }
            parts.codeset = Some(codeset);
            index = end;
        }
    }
    if name.get(index) == Some(&b'@') {
        parts.modifier = name.get(index + 1..).unwrap_or_default().to_vec();
        if !parts.modifier.is_empty() {
            parts.mask |= XPG_MODIFIER;
        }
    }
    if parts.territory.is_empty() {
        parts.mask &= !XPG_TERRITORY;
    }
    if parts.codeset.as_deref() == Some(b"") {
        parts.mask &= !XPG_CODESET;
    }
    parts
}

/// `mask` の名前の部分(`<言語>[_地域][.文字コード][.正規化][@修飾]`)。
pub fn variant(parts: &Parts, mask: u32) -> Vec<u8> {
    let mut out = parts.language.clone();
    if mask & XPG_TERRITORY != 0 {
        out.push(b'_');
        out.extend_from_slice(&parts.territory);
    }
    if mask & XPG_CODESET != 0 {
        out.push(b'.');
        out.extend_from_slice(parts.codeset.as_deref().unwrap_or_default());
    }
    if mask & XPG_NORM_CODESET != 0 {
        out.push(b'.');
        out.extend_from_slice(&parts.normalized);
    }
    if mask & XPG_MODIFIER != 0 {
        out.push(b'@');
        out.extend_from_slice(&parts.modifier);
    }
    out
}

/// `_nl_make_l10nflist` が試す名前の順(文字コードと正規化した文字コードの両方を持つ形は除く)。
pub fn variants(name: &[u8]) -> Vec<Vec<u8>> {
    let parts = explode(name);
    let mask = parts.mask;
    let mut out = Vec::new();
    for value in (0..=mask).rev() {
        if value & !mask != 0 {
            continue;
        }
        if value & XPG_CODESET != 0 && value & XPG_NORM_CODESET != 0 {
            continue;
        }
        out.push(variant(&parts, value));
    }
    out
}

/// 1 つの種類の候補のファイル(`(パス, 試す)` の並び。試さないのは擬似の項目)。
fn candidates(parts: &Parts, dirs: &[PathBuf], category: &str) -> Vec<(PathBuf, bool)> {
    let mut out = Vec::new();
    let file = |dir: &Path, mask: u32| -> (PathBuf, bool) {
        let name = variant(parts, mask);
        let pseudo = mask & XPG_CODESET != 0 && mask & XPG_NORM_CODESET != 0;
        let mut path = dir.as_os_str().as_bytes().to_vec();
        path.push(b'/');
        path.extend_from_slice(&name);
        path.push(b'/');
        path.extend_from_slice(category.as_bytes());
        (PathBuf::from(OsStr::from_bytes(&path)), !pseudo)
    };
    let mask = parts.mask;
    let mut cnt: i64 = if dirs.len() == 1 {
        if let Some(first) = dirs.first() {
            out.push(file(first, mask));
        }
        i64::from(mask) - 1
    } else {
        i64::from(mask)
    };
    while cnt >= 0 {
        let value = cnt as u32;
        if value & !mask == 0 {
            for dir in dirs {
                out.push(file(dir, value));
            }
        }
        cnt -= 1;
    }
    out
}

/// glibc の `_nl_load_locale` の開き方(ディレクトリなら `SYS_<種類>`)。開いたファイルの場所と中身。開けなければ errno。
/// 中身は、開いたときの大きさまでを 1 回だけ読む。読めなければ空にする(壊れたデータとして扱われる)。
fn open_locale_file(path: &Path, category: &str) -> Result<(PathBuf, Vec<u8>), i32> {
    let open =
        |path: &Path| std::fs::File::open(path).map_err(|error| error.raw_os_error().unwrap_or(5));
    let mut found = path.to_path_buf();
    let mut file = open(path)?;
    if file.metadata().is_ok_and(|meta| meta.is_dir()) {
        found.push(format!("SYS_{category}"));
        file = open(&found)?;
    }
    let size = file.metadata().map_or(0, |meta| meta.len());
    let mut data = Vec::new();
    if file.take(size).read_to_end(&mut data).is_err() {
        data.clear();
    }
    Ok((found, data))
}

/// 確かめたデータから取り出した物。確かめた後に、同じファイルを開き直さない。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CategoryData {
    pub path: PathBuf,
    /// 項目の数。
    pub count: usize,
    /// 文字コードの名前。空のこともある(`localedef` が作る `i18n_ctype` の `LC_COLLATE` など。glibc は受ける)。
    pub codeset: Vec<u8>,
}

impl CategoryData {
    /// 形が正しくないか、文字コードの名前を読めなければ `None`。
    pub fn parse(category: &str, path: PathBuf, data: &[u8]) -> Option<Self> {
        if !data_is_valid(category, data) {
            return None;
        }
        let (magic, index) = data_layout(category)?;
        Some(Self {
            path,
            count: word(data, 4)?,
            codeset: codeset_in(data, magic, index)?,
        })
    }
}

/// 開けたファイルか、保管庫の記録の中身。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Tried {
    /// 壊れている(glibc は受けない)。
    Broken,
    Data(CategoryData),
}

/// 種類のデータを見つけた所。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Source {
    /// 組み込みの C の地域設定。
    Builtin,
    /// 保管庫の記録。
    Archive(CategoryData),
    /// 種類のファイル。
    File(CategoryData),
}

/// glibc の `setlocale` を 1 つのプロセスの中で続けて呼ぶ状態(試したファイルと、開いた結果)。
pub struct Glibc {
    locpath: Option<Vec<u8>>,
    decided: Vec<(PathBuf, Option<Tried>)>,
    archive_tried: bool,
    archive_data: Vec<u8>,
    archive: Vec<(Vec<u8>, usize)>,
    errno: i32,
}

impl Glibc {
    pub fn new(locpath: Option<&[u8]>) -> Self {
        Self {
            locpath: locpath
                .filter(|value| !value.is_empty())
                .map(<[u8]>::to_vec),
            decided: Vec::new(),
            archive_tried: false,
            archive_data: Vec::new(),
            archive: Vec::new(),
            errno: 0,
        }
    }

    /// `_nl_load_locale_from_archive`(1 つの種類)。名前が無ければ `None`。
    fn in_archive(&mut self, category: &str, name: &[u8]) -> Option<Tried> {
        if !self.archive_tried {
            self.archive_tried = true;
            match std::fs::read(ARCHIVE) {
                Ok(data) => {
                    self.archive = archive_names(&data);
                    self.archive_data = data;
                }
                Err(error) => self.errno = error.raw_os_error().unwrap_or(5),
            }
        }
        let wanted = archive_name(name);
        let (_, record) = self.archive.iter().find(|(stored, _)| *stored == wanted)?;
        let found = archive_slice(&self.archive_data, *record, category)
            .and_then(|data| CategoryData::parse(category, PathBuf::from(ARCHIVE), data));
        Some(found.map_or(Tried::Broken, Tried::Data))
    }

    /// `_nl_find_locale`(1 つの種類)。見つけた所を返す。壊れたデータは、入っていないのと同じに扱う。
    pub fn find(&mut self, category: &str, name: &[u8]) -> Option<Source> {
        self.search(category, name).0
    }

    /// `find` の結果と、決めるまでに中身を読んだ物。
    pub fn search(&mut self, category: &str, name: &[u8]) -> (Option<Source>, Vec<Tried>) {
        let mut seen = Vec::new();
        let source = self.search_into(category, name, &mut seen);
        (source, seen)
    }

    fn search_into(
        &mut self,
        category: &str,
        name: &[u8],
        seen: &mut Vec<Tried>,
    ) -> Option<Source> {
        if matches!(name, b"C" | b"POSIX") {
            return Some(Source::Builtin);
        }
        if !valid_name(name) {
            self.errno = 22;
            return None;
        }
        let mut lookup = name.to_vec();
        let dirs: Vec<PathBuf> = match &self.locpath {
            None => {
                match self.in_archive(category, name) {
                    Some(Tried::Data(data)) => return Some(Source::Archive(data)),
                    tried => seen.extend(tried),
                }
                if let Some(alias) = expand_alias(name) {
                    match self.in_archive(category, &alias) {
                        Some(Tried::Data(data)) => return Some(Source::Archive(data)),
                        tried => seen.extend(tried),
                    }
                    lookup = alias;
                }
                vec![PathBuf::from(DEFAULT_PATH)]
            }
            Some(path) => {
                if let Some(alias) = expand_alias(name) {
                    lookup = alias;
                }
                let mut dirs: Vec<PathBuf> = path
                    .split(|byte| *byte == b':')
                    .filter(|part| !part.is_empty())
                    .map(|part| PathBuf::from(OsStr::from_bytes(part)))
                    .collect();
                dirs.push(PathBuf::from(DEFAULT_PATH));
                dirs
            }
        };
        let parts = explode(&lookup);
        for (path, real) in candidates(&parts, &dirs, category) {
            if !real {
                continue;
            }
            let known = self
                .decided
                .iter()
                .find(|(known, _)| *known == path)
                .map(|(_, ok)| ok.clone());
            let opened = match known {
                Some(opened) => opened,
                None => {
                    let opened = match open_locale_file(&path, category) {
                        Ok((file, data)) => {
                            Some(CategoryData::parse(category, file, &data).map_or_else(
                                || {
                                    self.errno = 22;
                                    Tried::Broken
                                },
                                Tried::Data,
                            ))
                        }
                        Err(errno) => {
                            self.errno = errno;
                            None
                        }
                    };
                    self.decided.push((path.clone(), opened.clone()));
                    opened
                }
            };
            seen.extend(opened.clone());
            // 壊れたデータは飛ばして、次の候補を見る。
            if let Some(Tried::Data(data)) = opened {
                // 文字コードを名前に含むなら、データの文字コードと同じこと(フォルダの名前は見ない)。
                return match compare_codeset(parts.codeset.as_deref(), &data) {
                    CodesetMatch::Same | CodesetMatch::Unknown => Some(Source::File(data)),
                    CodesetMatch::Different => None,
                };
            }
        }
        None
    }

    /// `setlocale(LC_ALL, …)`。名前は種類ごと。成り立てば種類ごとの (名前, 所)。
    pub fn setlocale_all(
        &mut self,
        name_of: &dyn Fn(&str) -> Vec<u8>,
    ) -> Option<Vec<(Vec<u8>, Source)>> {
        let mut found: Vec<(Vec<u8>, Source)> = Vec::new();
        for category in CATEGORIES.iter().rev() {
            let name = name_of(category);
            let source = self.find(category, &name)?;
            let name = if matches!(name.as_slice(), b"POSIX") {
                b"C".to_vec()
            } else {
                name
            };
            found.push((name, source));
        }
        found.reverse();
        Some(found)
    }

    pub fn clear_errno(&mut self) {
        self.errno = 0;
    }

    pub fn errno(&self) -> i32 {
        self.errno
    }
}

/// 見つけたデータの文字コードの名前。
pub fn codeset_of(source: &Source) -> Vec<u8> {
    match source {
        Source::Builtin => b"ANSI_X3.4-1968".to_vec(),
        Source::Archive(data) | Source::File(data) => data.codeset.clone(),
    }
}

/// 保管庫の記録のうち、1 つの種類の中身。glibc と同じく、どれか 1 つの種類でも保管庫の外を指すなら `None`。
/// glibc は終わりの位置を 32 ビットで足す(あふれると小さい値になる)ので、大きすぎる長さは保管庫の終わりまでとする。
fn archive_slice<'a>(archive: &'a [u8], record: usize, category: &str) -> Option<&'a [u8]> {
    // struct locrecent { refs, record[13] { offset, len } }。6 番は LC_ALL なので使わない。
    let mut found = None;
    for (index, known) in CATEGORIES.iter().enumerate() {
        let number = if index < 6 { index } else { index + 1 };
        let at = record + 4 + number * 8;
        let (start, length) = (word(archive, at)?, word(archive, at + 4)?);
        if (start as u32).wrapping_add(length as u32) as usize > archive.len() {
            return None;
        }
        let rest = archive.get(start..)?;
        let data = rest.get(..length).unwrap_or(rest);
        if *known == category {
            found = Some(data);
        }
    }
    found
}

/// `struct locale_file { magic, nstrings, strindex[] }` の、文字コードの名前の項目。位置がちょうどファイルの終わりなら空
/// (`localedef` が作る `i18n_ctype` の `LC_COLLATE` がこの形。glibc は後ろの 0 を読む)。
fn codeset_in(data: &[u8], magic: u32, index: usize) -> Option<Vec<u8>> {
    if word(data, 0)? != magic as usize {
        return None;
    }
    let count = word(data, 4)?;
    if index >= count {
        return None;
    }
    let at = word(data, 8 + index * 4)?;
    let rest = data.get(at..)?;
    if rest.is_empty() {
        return Some(Vec::new());
    }
    let end = rest.iter().position(|b| *b == 0)?;
    Some(rest.get(..end)?.to_vec())
}

/// 種類のデータの印と、文字コードの名前の項目の番号(glibc 2.39 の `LIMAGIC` と `<langinfo.h>`)。
pub fn data_layout(category: &str) -> Option<(u32, usize)> {
    Some(match category {
        "LC_CTYPE" => (CTYPE_MAGIC, CODESET_INDEX),
        "LC_NUMERIC" => (0x2003_1114, 5),
        "LC_TIME" => (0x2003_1117, 110),
        "LC_COLLATE" => (0x2005_1017, 18),
        "LC_MONETARY" => (0x2003_1111, 45),
        "LC_MESSAGES" => (0x2003_1110, 4),
        "LC_PAPER" => (0x2003_1112, 2),
        "LC_NAME" => (0x2003_111d, 6),
        "LC_ADDRESS" => (0x2003_111c, 12),
        "LC_TELEPHONE" => (0x2003_111f, 4),
        "LC_MEASUREMENT" => (0x2003_111e, 1),
        "LC_IDENTIFICATION" => (0x2003_1119, 15),
        _ => return None,
    })
}

/// glibc 2.39 の、種類のデータの項目の数と、4 バイトの境目に置く項目の番号。`LC_CTYPE` だけは、表の分だけ項目が増える。
/// `setlocale` に、1 か所ずつ変えたデータを渡して測った。項目の数は glibc の版で違う(2.17 の `LC_TIME` は 111)。
pub fn data_items(category: &str) -> Option<(usize, &'static [usize])> {
    Some(match category {
        "LC_CTYPE" => (
            86,
            &[
                13, 17, 18, 19, 30, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60, 61, 66, 68, 70, 71,
            ],
        ),
        "LC_NUMERIC" => (6, &[3, 4]),
        "LC_TIME" => (159, &[50, 102]),
        "LC_COLLATE" => (19, &[0, 13]),
        "LC_MONETARY" => (46, &[38, 39, 40, 41, 43, 44]),
        "LC_MESSAGES" => (5, &[]),
        "LC_PAPER" => (3, &[0, 1]),
        "LC_NAME" => (7, &[]),
        "LC_ADDRESS" => (13, &[6]),
        "LC_TELEPHONE" => (5, &[]),
        "LC_MEASUREMENT" => (2, &[]),
        "LC_IDENTIFICATION" => (16, &[]),
        _ => return None,
    })
}

/// 種類のデータの形が正しいか。印・項目の表・それぞれの位置が、ファイルの大きさに合うことを見る。
/// 項目の数が 2.39 と違うことは、ここでは壊れているとしない(版の違いは `bash_text.rs` の `count_is_usable` が見る)。
/// 4 バイトの境目は、項目の番号の意味が分かるとき(数が 2.39 と合うとき)だけ見る。
pub fn data_is_valid(category: &str, data: &[u8]) -> bool {
    let (Some((magic, _)), Some((items, words))) = (data_layout(category), data_items(category))
    else {
        return false;
    };
    let mut head = data
        .as_chunks::<4>()
        .0
        .iter()
        .map(|bytes| u32::from_ne_bytes(*bytes));
    if head.next() != Some(magic) {
        return false;
    }
    let count = head.next().map_or(0, |count| count as usize);
    let table = count.checked_mul(4).and_then(|size| size.checked_add(8));
    if table.is_none_or(|end| end >= data.len()) {
        return false;
    }
    let known = count == items || (count > items && category == "LC_CTYPE");
    head.take(count).enumerate().all(|(index, at)| {
        at as usize <= data.len() && (at % 4 == 0 || !known || !words.contains(&index))
    })
}

/// 頼まれた文字コードと、データの文字コードの比べた結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CodesetMatch {
    Same,
    /// 違う(入っていない)。
    Different,
    /// 別名かどうかを決められない。データが動かさない文字コードのときだけ。
    Unknown,
}

/// 文字コードの名前のうち、比べるのに使う字。glibc は、英数字と `_ - . , : /` のほかを捨ててから比べる
/// (非 ASCII のバイトも捨てる。基準の容器で、NUL のほかの 255 個のバイトを 1 つずつ挟んで測った)。
fn compared_name(name: &[u8]) -> Vec<u8> {
    name.iter()
        .copied()
        .filter(|byte| byte.is_ascii_alphanumeric() || b"_-.,:/".contains(byte))
        .collect()
}

/// 頼まれた文字コード(無ければどれでもよい)と、データの文字コードを比べる。
/// データの側の名前も同じに扱う(`EUC+-JP` のデータと、終わりが `/` か `//` のデータで測った)。
pub fn compare_codeset(wanted: Option<&[u8]>, data: &CategoryData) -> CodesetMatch {
    let Some(wanted) = wanted else {
        return CodesetMatch::Same;
    };
    let (wanted, found) = (&compared_name(wanted), &compared_name(&data.codeset));
    let found = [&b"//"[..], b"/"]
        .iter()
        .find_map(|end| found.strip_suffix(*end))
        .unwrap_or(found);
    if wanted.is_empty() || found.is_empty() {
        // 空の名前(捨てると空になる物も)は、空の名前とだけ同じ。
        return if wanted.is_empty() && found.is_empty() {
            CodesetMatch::Same
        } else {
            CodesetMatch::Different
        };
    }
    let same = match (canonical_codeset(wanted), canonical_codeset(found)) {
        // データが動かす文字コードなら、glibc と同じく、大文字にした字面と別名だけで比べる(`UTF_8` は違う)。
        (wanted, Some(found)) => wanted == Some(found),
        (Some(_), None) => false,
        (None, None) if normalize_codeset(wanted) == normalize_codeset(found) => true,
        (None, None) => return CodesetMatch::Unknown,
    };
    if same {
        CodesetMatch::Same
    } else {
        CodesetMatch::Different
    }
}

/// 動かす文字コード(UTF-8・ASCII・EUC-JP・ISO-8859 系)の別名。先頭が正式な名前。大文字で書く。
///
/// 出典: IANA の Character Sets の登録(名前と別名。`ISO-IR-…`・`CS…`・`IBM…`・`CP…` を含む)、OSF の文字コードの
/// 登録番号(`OSF…`)、ISO/IEC 8859 の各部の通称(`LATIN…`・国の規格の番号)と、記号を省いた書き方。
/// IANA の名前でも、基準の glibc が別名と見なさない物(`CSUTF8` など)は入れない。
/// 基準の容器の glibc と同じ範囲かは、`native/ci/check_bash_text.py` が bash を流して確かめる。
#[rustfmt::skip]
const CODESET_ALIASES: &[&[&str]] = &[
    &["UTF-8", "UTF8", "ISO-IR-193", "OSF05010001"],
    &["ANSI_X3.4-1968", "ANSI_X3.4-1986", "ANSI_X3.4", "ASCII", "US-ASCII", "US", "ISO646-US", "ISO_646.IRV:1991", "ISO-IR-6",
      "IBM367", "CP367", "CSASCII", "OSF00010020"],
    &["EUC-JP", "EUCJP", "UJIS", "CSEUCPKDFMTJAPANESE", "OSF00030010"],
    &["ISO-8859-1", "ISO8859-1", "ISO88591", "ISO_8859-1", "ISO_8859-1:1987", "8859_1", "ISO-IR-100", "LATIN1", "L1",
      "IBM819", "CP819", "CSISOLATIN1", "OSF00010001"],
    &["ISO-8859-2", "ISO8859-2", "ISO88592", "ISO_8859-2", "ISO_8859-2:1987", "8859_2", "ISO-IR-101", "LATIN2", "L2",
      "IBM912", "CP912", "CSISOLATIN2", "OSF00010002"],
    &["ISO-8859-3", "ISO8859-3", "ISO88593", "ISO_8859-3", "ISO_8859-3:1988", "8859_3", "ISO-IR-109", "LATIN3", "L3",
      "CSISOLATIN3", "OSF00010003"],
    &["ISO-8859-4", "ISO8859-4", "ISO88594", "ISO_8859-4", "ISO_8859-4:1988", "8859_4", "ISO-IR-110", "LATIN4", "L4",
      "CSISOLATIN4", "OSF00010004"],
    &["ISO-8859-5", "ISO8859-5", "ISO88595", "ISO_8859-5", "ISO_8859-5:1988", "8859_5", "ISO-IR-144", "CYRILLIC",
      "IBM915", "CP915", "CSISOLATINCYRILLIC", "OSF00010005"],
    &["ISO-8859-6", "ISO8859-6", "ISO88596", "ISO_8859-6", "ISO_8859-6:1987", "8859_6", "ISO-IR-127", "ARABIC",
      "ECMA-114", "ASMO-708", "IBM1089", "CP1089", "CSISOLATINARABIC", "OSF00010006"],
    &["ISO-8859-7", "ISO8859-7", "ISO88597", "ISO_8859-7", "ISO_8859-7:1987", "ISO_8859-7:2003", "8859_7", "ISO-IR-126",
      "GREEK", "GREEK8", "ECMA-118", "ELOT_928", "IBM813", "CP813", "CSISOLATINGREEK", "OSF00010007"],
    &["ISO-8859-8", "ISO8859-8", "ISO88598", "ISO_8859-8", "ISO_8859-8:1988", "8859_8", "ISO-IR-138", "HEBREW",
      "IBM916", "CP916", "CSISOLATINHEBREW", "OSF00010008"],
    &["ISO-8859-9", "ISO8859-9", "ISO88599", "ISO_8859-9", "ISO_8859-9:1989", "8859_9", "ISO-IR-148", "LATIN5", "L5",
      "ECMA-128", "TS-5881", "IBM920", "CP920", "CSISOLATIN5", "OSF00010009"],
    &["ISO-8859-10", "ISO8859-10", "ISO885910", "ISO_8859-10", "ISO_8859-10:1992", "ISO-IR-157", "LATIN6", "L6",
      "CSISOLATIN6", "OSF0001000A"],
    &["ISO-8859-11", "ISO8859-11", "ISO885911"],
    &["ISO-8859-13", "ISO8859-13", "ISO885913", "ISO-IR-179", "LATIN7", "L7", "BALTIC"],
    &["ISO-8859-14", "ISO8859-14", "ISO885914", "ISO_8859-14", "ISO_8859-14:1998", "ISO-IR-199", "LATIN8", "L8",
      "ISO-CELTIC"],
    &["ISO-8859-15", "ISO8859-15", "ISO885915", "ISO_8859-15", "ISO_8859-15:1998", "ISO-IR-203", "LATIN-9", "LATIN9"],
    &["ISO-8859-16", "ISO8859-16", "ISO885916", "ISO_8859-16", "ISO_8859-16:2001", "ISO-IR-226", "LATIN10", "L10"],
];

/// 動かす文字コードの正式な名前。表に無ければ `None`(大文字と小文字は区別しない)。
fn canonical_codeset(name: &[u8]) -> Option<&'static str> {
    CODESET_ALIASES
        .iter()
        .find(|row| {
            row.iter()
                .any(|alias| alias.as_bytes().eq_ignore_ascii_case(name))
        })
        .and_then(|row| row.first().copied())
}

/// 訳した文の文字コード。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Codeset {
    Utf8,
    Ascii,
    /// UTF-8 でも ASCII でもない(Rust の中で変えず、道具を起動する)。
    Other(Vec<u8>),
}

impl Codeset {
    pub fn from_name(name: &[u8]) -> Self {
        match name {
            b"UTF-8" => Self::Utf8,
            b"ANSI_X3.4-1968" => Self::Ascii,
            other => Self::Other(other.to_vec()),
        }
    }
}

/// 翻訳ファイル(`.mo`)。
pub struct Catalog {
    data: Vec<u8>,
    big_endian: bool,
    count: usize,
    originals: usize,
    translations: usize,
    /// 見出しの charset が UTF-8 か。
    pub utf8: bool,
}

impl Catalog {
    pub fn parse(data: Vec<u8>) -> Option<Self> {
        let magic = data.get(..4)?;
        // 印 0x950412de を、書いた機械のバイト順で置く。
        let big_endian = match magic {
            [0xde, 0x12, 0x04, 0x95] => false,
            [0x95, 0x04, 0x12, 0xde] => true,
            _ => return None,
        };
        let mut catalog = Self {
            data,
            big_endian,
            count: 0,
            originals: 0,
            translations: 0,
            utf8: true,
        };
        catalog.count = catalog.u32_at(8)?;
        catalog.originals = catalog.u32_at(12)?;
        catalog.translations = catalog.u32_at(16)?;
        let header = catalog.lookup(b"").unwrap_or_default();
        catalog.utf8 = header_charset(&header)
            .map(|c| normalize_codeset(&c) == b"utf8")
            .unwrap_or(true);
        Some(catalog)
    }

    fn u32_at(&self, offset: usize) -> Option<usize> {
        let b = self.data.get(offset..offset + 4)?;
        let bytes = [b[0], b[1], b[2], b[3]];
        Some(if self.big_endian {
            u32::from_be_bytes(bytes)
        } else {
            u32::from_le_bytes(bytes)
        } as usize)
    }

    fn string(&self, table: usize, index: usize) -> Option<&[u8]> {
        let length = self.u32_at(table + index * 8)?;
        let offset = self.u32_at(table + index * 8 + 4)?;
        self.data.get(offset..offset + length)
    }

    /// msgid の訳(無ければ `None`)。
    pub fn lookup(&self, msgid: &[u8]) -> Option<Vec<u8>> {
        // 原文の表は並べてあるので二分探索する(glibc は hash を使うが、結果は同じ)。
        let (mut low, mut high) = (0usize, self.count);
        while low < high {
            let middle = (low + high) / 2;
            let original = self.string(self.originals, middle)?;
            match original.cmp(msgid) {
                std::cmp::Ordering::Equal => {
                    let translated = self.string(self.translations, middle)?;
                    // 複数形の訳は NUL で区切る。単数の形だけを使う。
                    let end = translated
                        .iter()
                        .position(|b| *b == 0)
                        .unwrap_or(translated.len());
                    return Some(translated.get(..end)?.to_vec());
                }
                std::cmp::Ordering::Less => low = middle + 1,
                std::cmp::Ordering::Greater => high = middle,
            }
        }
        None
    }
}

/// 見出しの `Content-Type: text/plain; charset=…` の値。
fn header_charset(header: &[u8]) -> Option<Vec<u8>> {
    let key = b"charset=";
    let at = header.windows(key.len()).position(|w| w == key)?;
    let rest = header.get(at + key.len()..)?;
    let end = rest
        .iter()
        .position(|b| matches!(b, b' ' | b'\t' | b'\n' | b';'))
        .unwrap_or(rest.len());
    Some(rest.get(..end)?.to_vec())
}

/// 訳を得られなかった(Rust の中で変えられない。道具を起動する)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct NeedTool;

/// 道具の `setlocale(LC_ALL, "")` と gettext の結果。
pub struct ToolLocale {
    /// `LC_MESSAGES` の地域設定の名前(`setlocale` が失敗したら `C`)。
    pub messages: Vec<u8>,
    /// gettext が試す名前の並び(空なら訳さない)。
    pub languages: Vec<Vec<u8>>,
    /// `LC_CTYPE` の文字コード。
    pub codeset: Codeset,
    /// 翻訳ファイルを探す所(既定は `CATALOG_DIRS`。単体テストは差し替える)。
    pub dirs: Vec<PathBuf>,
    cache: HashMap<PathBuf, Option<Catalog>>,
}

/// gettext が試す名前の並び(`guess_category_value` と `LANGUAGE` の読み方)。`LC_MESSAGES` の地域設定が
/// `C`・`POSIX`・`C.UTF-8` なら `LANGUAGE` を見ずに空(訳さない)。`LANGUAGE` は `:` で区切り、空の項目は捨てる。
pub fn select_languages(messages: &[u8], language: Option<&[u8]>) -> Vec<Vec<u8>> {
    if is_c_locale(messages) {
        return Vec::new();
    }
    let list = language.filter(|v| !v.is_empty()).unwrap_or(messages);
    list.split(|b| *b == b':')
        .filter(|entry| !entry.is_empty())
        .map(<[u8]>::to_vec)
        .collect()
}

/// 1 つの名前の翻訳ファイルの候補(探す順。`locale.alias` で 1 段展開した名前の、所ごとの全部の形)。
pub fn catalog_candidates(dirs: &[PathBuf], language: &[u8], domain: &str) -> Vec<PathBuf> {
    let name = expand_alias(language).unwrap_or_else(|| language.to_vec());
    let names = variants(&name);
    let mut out = Vec::new();
    for dir in dirs {
        for variant in &names {
            let mut path = dir.clone();
            path.push(OsStr::from_bytes(variant));
            path.push("LC_MESSAGES");
            path.push(format!("{domain}.mo"));
            out.push(path);
        }
    }
    out
}

impl ToolLocale {
    /// 道具の環境(bash が子へ渡す環境)から決める。`lookup` は環境の最初の値(libc の getenv)。
    pub fn from_env(lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>) -> Self {
        let present = |name: &[u8]| lookup(name).filter(|value| !value.is_empty());
        if cfg!(target_os = "macos") {
            // Mac の道具は BSD の dirname・basename で、gettext を使わない。文字コードだけを libSystem で決める。
            // 下の `mac_ctype_name` の規則は libintl を使う bash だけの物なので、道具には当てない。
            let name = present(b"LC_ALL")
                .or_else(|| present(b"LC_CTYPE"))
                .or_else(|| present(b"LANG"))
                .unwrap_or_else(|| b"C".to_vec());
            let codeset = match mac_codeset(&name).as_deref() {
                Some(b"UTF-8") => Codeset::Utf8,
                Some(b"US-ASCII") | None => Codeset::Ascii,
                Some(other) => Codeset::Other(other.to_vec()),
            };
            return Self {
                messages: b"C".to_vec(),
                languages: Vec::new(),
                codeset,
                dirs: Vec::new(),
                cache: HashMap::new(),
            };
        }
        let mut glibc = Glibc::new(present(b"LOCPATH").as_deref());
        let found = glibc.setlocale_all(&|category: &str| {
            present(b"LC_ALL")
                .or_else(|| present(category.as_bytes()))
                .or_else(|| present(b"LANG"))
                .unwrap_or_else(|| b"C".to_vec())
        });
        let (messages, codeset) = match &found {
            Some(list) => {
                let messages = list
                    .get(5)
                    .map(|(name, _)| name.clone())
                    .unwrap_or_else(|| b"C".to_vec());
                let codeset = list
                    .first()
                    .map(|(_, source)| Codeset::from_name(&codeset_of(source)))
                    .unwrap_or_else(|| Codeset::Other(b"?".to_vec()));
                (messages, codeset)
            }
            None => (b"C".to_vec(), Codeset::Ascii),
        };
        let languages = select_languages(&messages, present(b"LANGUAGE").as_deref());
        Self {
            messages,
            languages,
            codeset,
            dirs: CATALOG_DIRS.iter().map(PathBuf::from).collect(),
            cache: HashMap::new(),
        }
    }

    /// 決めた値から作る(単体テスト)。
    #[cfg(test)]
    pub fn fixed(messages: &[u8], languages: &[&[u8]], codeset: Codeset) -> Self {
        Self {
            messages: messages.to_vec(),
            languages: languages.iter().map(|l| l.to_vec()).collect(),
            codeset,
            dirs: CATALOG_DIRS.iter().map(PathBuf::from).collect(),
            cache: HashMap::new(),
        }
    }

    fn catalog(&mut self, path: PathBuf) -> Option<&Catalog> {
        let entry = self
            .cache
            .entry(path.clone())
            .or_insert_with(|| std::fs::read(&path).ok().and_then(Catalog::parse));
        entry.as_ref()
    }

    /// `dgettext(domain, msgid)` を、道具の出力の文字コードに変えて返す。訳が UTF-8 でない翻訳ファイルに
    /// あれば `NeedTool`。
    pub fn gettext(&mut self, domain: &str, msgid: &[u8]) -> Result<Vec<u8>, NeedTool> {
        Ok(self
            .translated(domain, msgid)?
            .unwrap_or_else(|| msgid.to_vec()))
    }

    /// 訳(翻訳ファイルに無ければ `None`)。
    pub fn translated(&mut self, domain: &str, msgid: &[u8]) -> Result<Option<Vec<u8>>, NeedTool> {
        if let Codeset::Other(_) = self.codeset {
            return Err(NeedTool);
        }
        let codeset = self.codeset.clone();
        for language in self.languages.clone() {
            if matches!(language.as_slice(), b"C" | b"POSIX") {
                break;
            }
            // glibc は、最初に見つけた翻訳ファイルに msgid が無ければ、同じ名前の後の候補(ほかの名前の形と
            // locale-langpack)でも探す(`_nl_find_msg` の `successor`)。在る候補を探す順に全部見る。
            for path in catalog_candidates(&self.dirs, &language, domain) {
                let Some(catalog) = self.catalog(path) else {
                    continue;
                };
                if let Some(text) = catalog.lookup(msgid) {
                    if !catalog.utf8 {
                        return Err(NeedTool);
                    }
                    return Ok(Some(convert(&text, &codeset)));
                }
            }
        }
        Ok(None)
    }

    /// 訳した errno の文(`strerror` を `libc.mo` で訳したもの)。
    pub fn strerror(&mut self, errno: i32) -> Result<Vec<u8>, NeedTool> {
        let english = super::strerror(errno);
        self.gettext("libc", english.as_bytes())
    }
}

#[cfg(target_os = "macos")]
fn mac_codeset(name: &[u8]) -> Option<Vec<u8>> {
    dev_workflow_platform::implement_agent::mac_codeset(name)
}

#[cfg(not(target_os = "macos"))]
fn mac_codeset(_name: &[u8]) -> Option<Vec<u8>> {
    None
}

/// Mac の `newlocale` に頼む種類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum MacMask {
    /// 全部の種類(`LC_ALL_MASK`)。
    All,
    /// `LC_CTYPE` だけ(`UTF-8` のように、これだけが入っている名前がある)。
    Ctype,
}

#[cfg(target_os = "macos")]
fn mac_installed(mask: MacMask, name: &[u8]) -> bool {
    match mask {
        MacMask::All => dev_workflow_platform::implement_agent::mac_all_installed(name),
        MacMask::Ctype => mac_codeset(name).is_some(),
    }
}

#[cfg(not(target_os = "macos"))]
fn mac_installed(_mask: MacMask, _name: &[u8]) -> bool {
    false
}

/// Mac の旧 bash の `LC_CTYPE` の地域設定の名前。`installed` は、その名前が入っているか。空の値は、無いのと同じ。
///
/// - `LC_ALL` が在る: `C`・`POSIX` なら `C`、全部の種類が入っていればその値。`LC_CTYPE` の種類だけが入っている値(例:
///   `la_LN.ISO8859-1`)も、`LC_CTYPE` の変数が無ければ使う(bash の `set_default_locale_vars` が、`LC_CTYPE` だけを同じ
///   値にする。警告は出る)。どれでもなければ `en_US.UTF-8`。
/// - `LC_ALL` が無い: `LC_CTYPE`・`LANG` の順で、`LC_CTYPE` の種類が入っている最初の値。無ければ `en_US.UTF-8`。
///
/// 規則の出どころは、gettext の libintl の `setlocale`(名前が使えないとき、Mac の言語の設定から選ぶ)。Homebrew の
/// bash 5.3.20 と、組んだ 5.2.21 で測った(2026-12-27・macOS 15.8.3・x86_64)。言語の設定が `en_US`・`ja_JP`・`en_JP`・
/// `de_DE` のどれでも、同じ選び方だった。gettext を使わない bash は範囲の外で、未確認。`LC_CTYPE` の種類だけが入っている
/// `LC_ALL` と、`LC_CTYPE` の変数(空を含む)が両方在る形も未実測。
///
/// 認めた差: `/` でつないだ値(例: `C/en_US.UTF-8/C/C/C/C`・`C/C`)は、旧版ではその並びの `LC_CTYPE` になり、警告は出ない。
/// Rust は、入っていない名前と同じに扱う。`LC_ALL` なら警告 1 行と UTF-8、`LC_CTYPE`・`LANG` なら次の候補か UTF-8(警告は
/// 出ない)。
pub fn mac_ctype_name(
    lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>,
    installed: &mut dyn FnMut(MacMask, &[u8]) -> bool,
) -> Vec<u8> {
    let present = |name: &[u8]| lookup(name).filter(|value| !value.is_empty());
    let candidates = match present(b"LC_ALL") {
        Some(value) => {
            let mut masks = vec![(MacMask::All, value.clone())];
            // 空の `LC_CTYPE` は、ここでは「在る」に数える(bash が見るのは、変数が在るかだけ)。
            if lookup(b"LC_CTYPE").is_none() {
                masks.push((MacMask::Ctype, value));
            }
            masks
        }
        None => [present(b"LC_CTYPE"), present(b"LANG")]
            .into_iter()
            .flatten()
            .map(|value| (MacMask::Ctype, value))
            .collect(),
    };
    for (mask, value) in candidates {
        if matches!(value.as_slice(), b"C" | b"POSIX") {
            return b"C".to_vec();
        }
        if installed(mask, &value) {
            return value;
        }
    }
    b"en_US.UTF-8".to_vec()
}

/// Mac の旧 bash が、空でない `LC_ALL` の値で警告を出すか(`setlocale(LC_ALL, 値)` が失敗するか)。
pub fn mac_lc_all_fails(value: &[u8], installed: &mut dyn FnMut(MacMask, &[u8]) -> bool) -> bool {
    !matches!(value, b"C" | b"POSIX") && !installed(MacMask::All, value)
}

/// `C`・`POSIX`・`C.UTF-8`(gettext は `LANGUAGE` を見ずに訳さない。基準の容器で確かめた)。
pub fn is_c_locale(name: &[u8]) -> bool {
    matches!(name, b"C" | b"POSIX")
        || name
            .strip_prefix(b"C.")
            .is_some_and(|codeset| normalize_codeset(codeset) == b"utf8")
}

/// UTF-8 の訳を、出力の文字コードへ変える。
pub fn convert(text: &[u8], codeset: &Codeset) -> Vec<u8> {
    match codeset {
        Codeset::Utf8 | Codeset::Other(_) => text.to_vec(),
        Codeset::Ascii => {
            let mut out = Vec::with_capacity(text.len());
            let mut index = 0usize;
            while let Some(&byte) = text.get(index) {
                if byte < 0x80 {
                    out.push(byte);
                    index += 1;
                    continue;
                }
                let length = match byte {
                    0xc0..=0xdf => 2,
                    0xe0..=0xef => 3,
                    0xf0..=0xf7 => 4,
                    _ => 1,
                };
                out.push(b'?');
                index += length;
            }
            out
        }
    }
}

/// 旧 bash 自身の `LC_CTYPE` の文字コード(`cd` の失敗の文の引用に使う)。bash は `LC_ALL` が空でなければその値、
/// 空なら `LC_CTYPE`・`LANG` の順に選び、入っていなければ `C` のままにする。Mac は `mac_ctype_name` の規則で選ぶ。
pub fn bash_codeset(lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>) -> Codeset {
    if cfg!(target_os = "macos") {
        let name = mac_ctype_name(lookup, &mut mac_installed);
        return match mac_codeset(&name).as_deref() {
            Some(b"UTF-8") => Codeset::Utf8,
            Some(b"US-ASCII") | None => Codeset::Ascii,
            Some(other) => Codeset::Other(other.to_vec()),
        };
    }
    let present = |name: &[u8]| lookup(name).filter(|value| !value.is_empty());
    let name = present(b"LC_ALL")
        .or_else(|| present(b"LC_CTYPE"))
        .or_else(|| present(b"LANG"))
        .unwrap_or_else(|| b"C".to_vec());
    let mut glibc = Glibc::new(present(b"LOCPATH").as_deref());
    glibc
        .setlocale_all(&|category: &str| {
            if category == "LC_CTYPE" {
                name.clone()
            } else {
                b"C".to_vec()
            }
        })
        .and_then(|list| {
            list.first()
                .map(|(_, source)| Codeset::from_name(&codeset_of(source)))
        })
        .unwrap_or(Codeset::Ascii)
}

/// 旧 bash の起動の `LC_ALL` の警告と、352 行の `LC_ALL=C` を戻すときの警告を決める状態。
pub struct BashLocale {
    glibc: Glibc,
}

impl BashLocale {
    /// 起動: `set_default_locale` の `setlocale(LC_ALL, "")`(名前は環境の最初の値)。Mac では何も探さない(結果を
    /// 覚えて後の errno が変わるのは、glibc だけ)。
    pub fn start(first: &dyn Fn(&[u8]) -> Option<Vec<u8>>) -> Self {
        let present = |name: &[u8]| first(name).filter(|value| !value.is_empty());
        let mut glibc = Glibc::new(present(b"LOCPATH").as_deref());
        if cfg!(target_os = "macos") {
            return Self { glibc };
        }
        let _ = glibc.setlocale_all(&|category: &str| {
            present(b"LC_ALL")
                .or_else(|| present(category.as_bytes()))
                .or_else(|| present(b"LANG"))
                .unwrap_or_else(|| b"C".to_vec())
        });
        Self { glibc }
    }

    /// `set_locale_var("LC_ALL", 値)`: 空でない値の `setlocale` が失敗したら、警告の文
    /// (`setlocale: LC_ALL: cannot change locale (<名前>)` と、errno が 0 でなければ `: <strerror>`)。
    ///
    /// Mac では `newlocale` で決め、errno はいつも `ENOENT`(2 回目からも同じ。実測)。`C.utf8` だけは旧版が `EBADF` の文に
    /// なるが、字面だけの差として認めた(2026-12-27 の決定)。長い名前(32 字から)・`.`・末尾の `/` などで旧版が `EINVAL` の
    /// 文になる差も同じ。
    pub fn set_lc_all(&mut self, value: &[u8]) -> Option<(Vec<u8>, i32)> {
        if value.is_empty() {
            return None;
        }
        if cfg!(target_os = "macos") {
            return mac_lc_all_fails(value, &mut mac_installed)
                .then(|| (cannot_change(value), os::errno::ENOENT));
        }
        self.glibc.clear_errno();
        let ok = if value == b"C" || value == b"POSIX" {
            true
        } else {
            self.glibc
                .setlocale_all(&|_: &str| value.to_vec())
                .is_some()
        };
        if ok {
            return None;
        }
        Some((cannot_change(value), self.glibc.errno()))
    }
}

fn cannot_change(value: &[u8]) -> Vec<u8> {
    [
        b"setlocale: LC_ALL: cannot change locale (".as_slice(),
        value,
        b")",
    ]
    .concat()
}

/// 正しい形のデータ。どの項目も、4 バイトの境目に置いた文字コードの名前を指す。
#[cfg(test)]
pub fn valid_data(category: &str, codeset: &[u8]) -> Vec<u8> {
    data_with(category, codeset, data_items(category).unwrap().0 as u32)
}

#[cfg(test)]
pub fn data_with(category: &str, codeset: &[u8], count: u32) -> Vec<u8> {
    let (magic, _) = data_layout(category).unwrap();
    let mut data = magic.to_ne_bytes().to_vec();
    data.extend_from_slice(&count.to_ne_bytes());
    for _ in 0..count {
        data.extend_from_slice(&(8 + count * 4).to_ne_bytes());
    }
    data.extend_from_slice(codeset);
    data.push(0);
    data
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_are_exploded_and_listed_like_glibc() {
        assert_eq!(normalize_codeset(b"UTF-8"), b"utf8");
        assert_eq!(normalize_codeset(b"8859-1"), b"iso88591");
        assert_eq!(archive_name(b"ja_JP.UTF-8@x"), b"ja_JP.utf8@x");
        // 基準の容器で strace で確かめた gettext の名前の順。
        assert_eq!(
            variants(b"ja_JP.UTF-8"),
            [
                &b"ja_JP.UTF-8"[..],
                b"ja_JP.utf8",
                b"ja_JP",
                b"ja.UTF-8",
                b"ja.utf8",
                b"ja"
            ]
        );
        assert_eq!(
            variants(b"ja_JP.eucJP@foo"),
            [
                &b"ja_JP.eucJP@foo"[..],
                b"ja_JP.eucjp@foo",
                b"ja_JP@foo",
                b"ja.eucJP@foo",
                b"ja.eucjp@foo",
                b"ja@foo",
                b"ja_JP.eucJP",
                b"ja_JP.eucjp",
                b"ja_JP",
                b"ja.eucJP",
                b"ja.eucjp",
                b"ja"
            ]
        );
        assert_eq!(variants(b"fr"), [&b"fr"[..]]);
        assert!(is_c_locale(b"C.UTF-8"));
        assert!(is_c_locale(b"C.utf8"));
        assert!(is_c_locale(b"POSIX"));
        assert!(!is_c_locale(b"ja_JP.UTF-8"));
    }

    /// Mac の実測の表(2026-12-27。組んだ bash 5.2.21。151 行)。行は、起動の環境に在る変数。1 つ目は、選んだ地域設定の
    /// 文字コードか名前、2 つ目は、`LC_ALL` の警告が出るか。
    #[test]
    fn mac_names_are_chosen_like_the_measured_bash() {
        let mut installed = |mask: MacMask, name: &[u8]| match name {
            b"UTF-8" => mask == MacMask::Ctype,
            b"C" | b"POSIX" | b"C.UTF-8" | b"en_US" | b"ja_JP" | b"en_US.UTF-8"
            | b"ja_JP.UTF-8" | b"ja_JP.eucJP" | b"en_US.ISO8859-1" | b"ja_JP.SJIS" => true,
            _ => false,
        };
        let mut count = 0;
        for (want, warns, rows) in [
            (
                "UTF-8",
                false,
                "(なし) | LANG= | LANG=UTF-8 | LANG=C.UTF-8 | LANG=C.utf8 | LANG=en_US | LANG=ja_JP |\
                LANG=en_US.UTF-8 | LANG=ja_JP.UTF-8 | LANG=xx_YY | LANG=xx_YY.UTF-8 | LC_CTYPE= |\
                LC_CTYPE=UTF-8 | LC_CTYPE=C.UTF-8 | LC_CTYPE=C.utf8 | LC_CTYPE=en_US | LC_CTYPE=ja_JP |\
                LC_CTYPE=en_US.UTF-8 | LC_CTYPE=ja_JP.UTF-8 | LC_CTYPE=xx_YY | LC_CTYPE=xx_YY.UTF-8 |\
                LC_ALL= | LC_ALL=C.UTF-8 | LC_ALL=en_US | LC_ALL=ja_JP | LC_ALL=en_US.UTF-8 |\
                LC_ALL=ja_JP.UTF-8 | LC_TIME= | LC_TIME=C | LC_TIME=POSIX | LC_TIME=UTF-8 | LC_TIME=C.UTF-8 |\
                LC_TIME=C.utf8 | LC_TIME=en_US | LC_TIME=ja_JP | LC_TIME=en_US.UTF-8 | LC_TIME=ja_JP.UTF-8 |\
                LC_TIME=xx_YY | LC_TIME=xx_YY.UTF-8 | LC_TIME=ja_JP.eucJP | LC_TIME=en_US.ISO8859-1 |\
                LC_TIME=ja_JP.SJIS | LC_ALL=en_US.UTF-8 LANG=C | LC_ALL=en_US.UTF-8 LANG=xx_YY |\
                LC_ALL=en_US.UTF-8 LANG=UTF-8 | LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8 |\
                LC_ALL=en_US.UTF-8 LANG=ja_JP.eucJP | LC_CTYPE=C.utf8 LANG=xx_YY |\
                LC_CTYPE=C.utf8 LANG=UTF-8 | LC_CTYPE=C.utf8 LANG=en_US.UTF-8 | LC_CTYPE=xx_YY LANG=xx_YY |\
                LC_CTYPE=xx_YY LANG=UTF-8 | LC_CTYPE=xx_YY LANG=en_US.UTF-8 | LC_CTYPE=UTF-8 LANG=C |\
                LC_CTYPE=UTF-8 LANG=xx_YY | LC_CTYPE=UTF-8 LANG=UTF-8 | LC_CTYPE=UTF-8 LANG=en_US.UTF-8 |\
                LC_CTYPE=UTF-8 LANG=ja_JP.eucJP | LC_CTYPE=en_US.UTF-8 LANG=C |\
                LC_CTYPE=en_US.UTF-8 LANG=xx_YY | LC_CTYPE=en_US.UTF-8 LANG=UTF-8 |\
                LC_CTYPE=en_US.UTF-8 LANG=en_US.UTF-8 | LC_CTYPE=en_US.UTF-8 LANG=ja_JP.eucJP |\
                LC_ALL=en_US.UTF-8 LC_CTYPE=C | LC_ALL=en_US.UTF-8 LC_CTYPE=xx_YY |\
                LC_ALL=en_US.UTF-8 LC_CTYPE=UTF-8 | LC_ALL=en_US.UTF-8 LC_CTYPE=en_US.UTF-8 |\
                LC_ALL=en_US.UTF-8 LC_CTYPE=ja_JP.eucJP",
            ),
            (
                "UTF-8",
                true,
                "LC_ALL=UTF-8 | LC_ALL=C.utf8 | LC_ALL=xx_YY | LC_ALL=xx_YY.UTF-8 | LC_ALL=C.utf8 LANG=C |\
                LC_ALL=C.utf8 LANG=xx_YY | LC_ALL=C.utf8 LANG=UTF-8 | LC_ALL=C.utf8 LANG=en_US.UTF-8 |\
                LC_ALL=C.utf8 LANG=ja_JP.eucJP | LC_ALL=xx_YY LANG=C | LC_ALL=xx_YY LANG=xx_YY |\
                LC_ALL=xx_YY LANG=UTF-8 | LC_ALL=xx_YY LANG=en_US.UTF-8 | LC_ALL=xx_YY LANG=ja_JP.eucJP |\
                LC_ALL=UTF-8 LANG=C | LC_ALL=UTF-8 LANG=xx_YY | LC_ALL=UTF-8 LANG=UTF-8 |\
                LC_ALL=UTF-8 LANG=en_US.UTF-8 | LC_ALL=UTF-8 LANG=ja_JP.eucJP | LC_ALL=C.utf8 LC_CTYPE=C |\
                LC_ALL=C.utf8 LC_CTYPE=xx_YY | LC_ALL=C.utf8 LC_CTYPE=UTF-8 |\
                LC_ALL=C.utf8 LC_CTYPE=en_US.UTF-8 | LC_ALL=C.utf8 LC_CTYPE=ja_JP.eucJP |\
                LC_ALL=xx_YY LC_CTYPE=C | LC_ALL=xx_YY LC_CTYPE=xx_YY | LC_ALL=xx_YY LC_CTYPE=UTF-8 |\
                LC_ALL=xx_YY LC_CTYPE=en_US.UTF-8 | LC_ALL=xx_YY LC_CTYPE=ja_JP.eucJP |\
                LC_ALL=UTF-8 LC_CTYPE=C | LC_ALL=UTF-8 LC_CTYPE=xx_YY | LC_ALL=UTF-8 LC_CTYPE=UTF-8 |\
                LC_ALL=UTF-8 LC_CTYPE=en_US.UTF-8 | LC_ALL=UTF-8 LC_CTYPE=ja_JP.eucJP",
            ),
            (
                "1 バイト",
                false,
                "LANG=C | LANG=POSIX | LANG=en_US.ISO8859-1 | LC_CTYPE=C | LC_CTYPE=POSIX |\
                LC_CTYPE=en_US.ISO8859-1 | LC_ALL=C | LC_ALL=POSIX | LC_ALL=en_US.ISO8859-1 |\
                LC_ALL=C LANG=C | LC_ALL=C LANG=xx_YY | LC_ALL=C LANG=UTF-8 | LC_ALL=C LANG=en_US.UTF-8 |\
                LC_ALL=C LANG=ja_JP.eucJP | LC_CTYPE=C LANG=C | LC_CTYPE=C LANG=xx_YY |\
                LC_CTYPE=C LANG=UTF-8 | LC_CTYPE=C LANG=en_US.UTF-8 | LC_CTYPE=C LANG=ja_JP.eucJP |\
                LC_CTYPE=C.utf8 LANG=C | LC_CTYPE=xx_YY LANG=C | LC_ALL=C LC_CTYPE=C |\
                LC_ALL=C LC_CTYPE=xx_YY | LC_ALL=C LC_CTYPE=UTF-8 | LC_ALL=C LC_CTYPE=en_US.UTF-8 |\
                LC_ALL=C LC_CTYPE=ja_JP.eucJP",
            ),
            (
                "ja_JP.eucJP",
                false,
                "LANG=ja_JP.eucJP | LC_CTYPE=ja_JP.eucJP | LC_ALL=ja_JP.eucJP | LC_ALL=ja_JP.eucJP LANG=C |\
                LC_ALL=ja_JP.eucJP LANG=xx_YY | LC_ALL=ja_JP.eucJP LANG=UTF-8 |\
                LC_ALL=ja_JP.eucJP LANG=en_US.UTF-8 | LC_ALL=ja_JP.eucJP LANG=ja_JP.eucJP |\
                LC_CTYPE=ja_JP.eucJP LANG=C | LC_CTYPE=ja_JP.eucJP LANG=xx_YY |\
                LC_CTYPE=ja_JP.eucJP LANG=UTF-8 | LC_CTYPE=ja_JP.eucJP LANG=en_US.UTF-8 |\
                LC_CTYPE=ja_JP.eucJP LANG=ja_JP.eucJP | LC_ALL=ja_JP.eucJP LC_CTYPE=C |\
                LC_ALL=ja_JP.eucJP LC_CTYPE=xx_YY | LC_ALL=ja_JP.eucJP LC_CTYPE=UTF-8 |\
                LC_ALL=ja_JP.eucJP LC_CTYPE=en_US.UTF-8 | LC_ALL=ja_JP.eucJP LC_CTYPE=ja_JP.eucJP |\
                LC_CTYPE=C.utf8 LANG=ja_JP.eucJP | LC_CTYPE=xx_YY LANG=ja_JP.eucJP",
            ),
            (
                "ja_JP.SJIS",
                false,
                "LANG=ja_JP.SJIS | LC_CTYPE=ja_JP.SJIS | LC_ALL=ja_JP.SJIS",
            ),
        ] {
            for row in rows.split('|').map(str::trim) {
                let lookup = |name: &[u8]| {
                    row.split(' ')
                        .filter_map(|pair| pair.split_once('='))
                        .find(|(key, _)| key.as_bytes() == name)
                        .map(|(_, value)| value.as_bytes().to_vec())
                };
                let name = mac_ctype_name(&lookup, &mut installed);
                let got = match name.as_slice() {
                    b"C" | b"en_US.ISO8859-1" => "1 バイト",
                    b"UTF-8" | b"C.UTF-8" | b"en_US" | b"ja_JP" | b"en_US.UTF-8"
                    | b"ja_JP.UTF-8" => "UTF-8",
                    other => std::str::from_utf8(other).unwrap(),
                };
                assert_eq!(got, want, "{row}");
                let failed = lookup(b"LC_ALL")
                    .filter(|value| !value.is_empty())
                    .is_some_and(|value| mac_lc_all_fails(&value, &mut installed));
                assert_eq!(failed, warns, "{row}");
                count += 1;
            }
        }
        assert_eq!(count, 151);
    }

    /// `LC_CTYPE` だけが入っている名前は、`LC_ALL` でも警告を出して使う。ただし `LC_CTYPE` の変数が在れば使わない。
    #[test]
    fn mac_name_with_only_the_ctype_data_is_used_with_a_warning() {
        for value in [&b"UTF-8"[..], b"la_LN.ISO8859-1"] {
            let mut installed = |mask: MacMask, name: &[u8]| {
                name == b"C" || (name == value && mask == MacMask::Ctype)
            };
            assert!(mac_lc_all_fails(value, &mut installed));
            for (variables, want) in [
                (vec![("LC_ALL", value)], value),
                (vec![("LC_CTYPE", value)], value),
                (vec![("LANG", value)], value),
                (vec![("LC_ALL", value), ("LANG", b"C")], value),
                (vec![("LC_ALL", value), ("LC_CTYPE", b"")], b"en_US.UTF-8"),
                (vec![("LC_ALL", value), ("LC_CTYPE", b"C")], b"en_US.UTF-8"),
                (vec![("LC_ALL", b"xx_YY"), ("LANG", value)], b"en_US.UTF-8"),
            ] {
                let lookup = |name: &[u8]| {
                    let found = variables.iter().find(|(key, _)| key.as_bytes() == name);
                    found.map(|(_, value)| value.to_vec())
                };
                let name = mac_ctype_name(&lookup, &mut installed);
                assert_eq!(name, want, "{variables:?}");
            }
        }
    }

    /// 本物の `newlocale` で、警告と文字コードを決める。
    #[cfg(target_os = "macos")]
    #[test]
    fn mac_warnings_and_codesets_follow_newlocale() {
        let mut state = BashLocale::start(&|_: &[u8]| None);
        for value in [
            "C",
            "POSIX",
            "en_US.UTF-8",
            "ja_JP.UTF-8",
            "C.UTF-8",
            "en_US",
            "",
        ] {
            assert_eq!(state.set_lc_all(value.as_bytes()), None, "{value}");
        }
        // 同じ値の 2 回目も、errno は同じ。
        for value in [
            "xx_YY",
            "xx_YY",
            "UTF-8",
            "C.utf8",
            "a/b",
            "la_LN.ISO8859-1",
        ] {
            let text = format!("setlocale: LC_ALL: cannot change locale ({value})");
            assert_eq!(
                state.set_lc_all(value.as_bytes()),
                Some((text.into_bytes(), os::errno::ENOENT)),
                "{value}"
            );
        }
        let latin = || Codeset::Other(b"ISO8859-1".to_vec());
        for (row, want) in [
            ("X=", Codeset::Utf8),
            ("LC_ALL=C", Codeset::Ascii),
            ("LC_ALL=xx_YY", Codeset::Utf8),
            ("LC_ALL=en_US", Codeset::Utf8),
            ("LC_ALL=la_LN.ISO8859-1", latin()),
            ("LC_CTYPE=UTF-8", Codeset::Utf8),
            ("LC_CTYPE=C.utf8 LANG=C", Codeset::Ascii),
            ("LANG=POSIX", Codeset::Ascii),
            ("LANG=xx_YY", Codeset::Utf8),
            ("LANG=ja_JP", Codeset::Utf8),
        ] {
            let lookup = |name: &[u8]| {
                row.split(' ')
                    .filter_map(|pair| pair.split_once('='))
                    .find(|(key, _)| key.as_bytes() == name)
                    .map(|(_, value)| value.as_bytes().to_vec())
            };
            assert_eq!(bash_codeset(&lookup), want, "{row}");
        }
        // 小文字の名前は、大文字と小文字を区別しない置き場でだけ見つかる。見つかれば UTF-8。
        for (variable, value, found) in [
            (
                "LC_ALL",
                "en_us.utf-8",
                os::mac_all_installed(b"en_us.utf-8"),
            ),
            ("LANG", "ja_JP.utf-8", mac_codeset(b"ja_JP.utf-8").is_some()),
        ] {
            println!("{variable}={value}: 見つかる {found}");
            if found {
                let lookup =
                    |name: &[u8]| (name == variable.as_bytes()).then(|| value.as_bytes().to_vec());
                assert_eq!(
                    mac_codeset(value.as_bytes()).as_deref(),
                    Some(&b"UTF-8"[..])
                );
                assert_eq!(bash_codeset(&lookup), Codeset::Utf8, "{variable}={value}");
            }
        }
        // 道具の側も、文字コードを書かない名前を UTF-8 と読む。
        let lookup = |name: &[u8]| (name == b"LC_ALL").then(|| b"en_US".to_vec());
        assert_eq!(ToolLocale::from_env(&lookup).codeset, Codeset::Utf8);
    }

    #[test]
    fn ascii_conversion_replaces_each_character() {
        let text = "無効なオプション -- 'x'".as_bytes();
        assert_eq!(convert(text, &Codeset::Ascii), b"???????? -- 'x'");
        assert_eq!(convert(text, &Codeset::Utf8), text);
    }

    #[test]
    fn mo_files_are_read_in_both_byte_orders() {
        // 2 つの項目(見出しと 1 つの訳)を持つ小さな .mo を組む。
        fn build(big: bool, charset: &str) -> Vec<u8> {
            let put = |v: u32| {
                if big {
                    v.to_be_bytes()
                } else {
                    v.to_le_bytes()
                }
            };
            let header = format!("Content-Type: text/plain; charset={charset}\n");
            let originals: [&[u8]; 2] = [b"", b"missing operand"];
            let translations: [&[u8]; 2] = [header.as_bytes(), "オペランドがありません".as_bytes()];
            let mut data = Vec::new();
            data.extend_from_slice(&put(0x9504_12de));
            data.extend_from_slice(&put(0));
            data.extend_from_slice(&put(2));
            data.extend_from_slice(&put(28));
            data.extend_from_slice(&put(44));
            data.extend_from_slice(&put(0));
            data.extend_from_slice(&put(0));
            let mut strings = Vec::new();
            let base = 60u32;
            let mut table = Vec::new();
            for s in originals.iter().chain(translations.iter()) {
                table.push((s.len() as u32, base + strings.len() as u32));
                strings.extend_from_slice(s);
                strings.push(0);
            }
            for (length, offset) in table {
                data.extend_from_slice(&put(length));
                data.extend_from_slice(&put(offset));
            }
            data.extend_from_slice(&strings);
            data
        }
        for big in [false, true] {
            let catalog = Catalog::parse(build(big, "UTF-8")).unwrap();
            assert!(catalog.utf8);
            assert_eq!(
                catalog.lookup(b"missing operand").unwrap(),
                "オペランドがありません".as_bytes()
            );
            assert_eq!(catalog.lookup(b"nothing"), None);
            let euc = Catalog::parse(build(big, "EUC-JP")).unwrap();
            assert!(!euc.utf8);
        }
    }

    #[test]
    fn codeset_aliases_are_unique_and_name_one_codeset() {
        let mut seen = std::collections::HashSet::new();
        for row in CODESET_ALIASES {
            for alias in *row {
                assert!(seen.insert(*alias), "{alias}");
                assert_eq!(alias.to_ascii_uppercase(), *alias);
                assert_eq!(
                    canonical_codeset(alias.to_ascii_lowercase().as_bytes()),
                    row.first().copied()
                );
            }
        }
        assert_eq!(CODESET_ALIASES.len(), 18);
        assert_eq!(canonical_codeset(b"latin1"), Some("ISO-8859-1"));
        assert_eq!(canonical_codeset(b"ujis"), Some("EUC-JP"));
        for name in [
            "GBK",
            "CP936",
            "foo",
            "",
            "ISO-8859-12",
            "ISO-8859-9E",
            "TIS-620",
        ] {
            assert_eq!(canonical_codeset(name.as_bytes()), None, "{name}");
        }
    }

    #[test]
    fn broken_data_is_refused() {
        for category in CATEGORIES {
            let good = valid_data(category, b"EUC-JP");
            let (items, words) = data_items(category).unwrap();
            let changed = |at: usize, value: usize| {
                let mut data = good.clone();
                data[at..at + 4].copy_from_slice(&(value as u32).to_ne_bytes());
                data_is_valid(category, &data)
            };
            assert!(data_is_valid(category, &good), "{category}");
            // 印だけ・項目の表の途中・表の終わり(後ろに 1 バイトも無い)まで。
            for size in [0, 1, 4, 8, 12, 8 + items * 4 - 1, 8 + items * 4] {
                assert!(!data_is_valid(category, &good[..size]), "{category} {size}");
            }
            // 文字列の途中で切れても、位置が大きさの中なら受ける。
            assert!(data_is_valid(category, &good[..8 + items * 4 + 1]));
            assert!(!changed(0, 0x2009_0721));
            assert!(!changed(4, good.len() / 4));
            // 項目の数が 2.39 と違うだけなら受ける。境目は、番号の意味が分からないので見ない。
            for count in [items as u32 - 1, items as u32 + 1] {
                let mut other = data_with(category, b"EUC-JP", count);
                assert!(data_is_valid(category, &other), "{category} {count}");
                let Some(word) = words.first() else { continue };
                other[8 + word * 4] += 1;
                let checked = category == "LC_CTYPE" && count as usize > items;
                assert_eq!(data_is_valid(category, &other), !checked);
            }
            // 位置は、ちょうど大きさまで。数の項目は 4 バイトの境目だけ。
            for index in 0..items {
                let at = 8 + index * 4;
                assert!(!changed(at, good.len() + 1), "{category} {index}");
                assert_eq!(changed(at, at + 1), !words.contains(&index));
                assert!(changed(at, at));
            }
        }
    }

    #[test]
    fn a_name_is_compared_without_the_dropped_bytes() {
        let data = |codeset: &[u8]| {
            let data = valid_data("LC_TIME", codeset);
            CategoryData::parse("LC_TIME", PathBuf::new(), &data).unwrap()
        };
        let utf8 = data(b"UTF-8");
        for byte in 1..=255u8 {
            let kept = byte.is_ascii_alphanumeric() || b"_-.,:/".contains(&byte);
            for at in [0, 3, 5] {
                let mut name = b"UTF-8".to_vec();
                name.insert(at, byte);
                let same = compare_codeset(Some(&name), &utf8) == CodesetMatch::Same;
                assert_eq!(same, !kept, "{byte} {at}");
            }
        }
        let compare = |wanted: &[u8], found: &[u8]| compare_codeset(Some(wanted), &data(found));
        assert_eq!(compare(b"GB+K", b"GBK"), CodesetMatch::Same);
        assert_eq!(compare(b"UTF+-8", b"GBK"), CodesetMatch::Different);
        assert_eq!(compare(b"!!", b"GBK"), CodesetMatch::Different);
        assert_eq!(compare(b"", b"GBK"), CodesetMatch::Different);
        assert_eq!(compare(b"CP936", b"GBK"), CodesetMatch::Unknown);
        for found in [&b"EUC-JP "[..], b"EUC+-JP", b"EUC-JP/", b"EUC-JP//"] {
            assert_eq!(compare(b"ujis", found), CodesetMatch::Same);
        }
        for found in [&b"E/UC-JP"[..], b"EUC-JP,", b"EUC-JP//TRANSLIT"] {
            assert_ne!(compare(b"ujis", found), CodesetMatch::Same);
        }
        // データの名前が空(捨てると空になる物も)なら、指定が在れば違う。空になる指定とだけ同じ。
        for found in [&b""[..], b"+"] {
            for wanted in [&b"UTF-8"[..], b"ujis", b"foo"] {
                assert_eq!(compare(wanted, found), CodesetMatch::Different);
            }
            for wanted in [&b""[..], b"+"] {
                assert_eq!(compare(wanted, found), CodesetMatch::Same);
            }
            assert_eq!(compare_codeset(None, &data(found)), CodesetMatch::Same);
        }
    }

    #[test]
    fn data_with_an_empty_codeset_name_is_used() {
        for category in CATEGORIES {
            let parse = |data: &[u8]| CategoryData::parse(category, PathBuf::new(), data);
            // 形は正しく、文字コードの項目だけが空の文字列を指す。
            let empty = valid_data(category, b"");
            assert!(data_is_valid(category, &empty), "{category}");
            assert_eq!(parse(&empty).unwrap().codeset, b"", "{category}");
            let mut moved = valid_data(category, b"EUC-JP");
            assert!(parse(&moved).is_some(), "{category}");
            let (_, index) = data_layout(category).unwrap();
            // 最後の NUL と、ちょうどファイルの終わり。
            for at in [moved.len() - 1, moved.len()] {
                moved[8 + index * 4..12 + index * 4].copy_from_slice(&(at as u32).to_ne_bytes());
                assert_eq!(parse(&moved).unwrap().codeset, b"", "{category} {at}");
            }
            // 終わりの NUL が無い名前と、ファイルの外は、読めないので壊れている。
            let at = (moved.len() - 7) as u32;
            moved[8 + index * 4..12 + index * 4].copy_from_slice(&at.to_ne_bytes());
            assert_eq!(parse(&moved).unwrap().codeset, b"EUC-JP", "{category}");
            moved.pop();
            assert!(data_is_valid(category, &moved), "{category}");
            assert_eq!(parse(&moved), None, "{category}");
            let out = moved.len() as u32 + 1;
            moved[8 + index * 4..12 + index * 4].copy_from_slice(&out.to_ne_bytes());
            assert_eq!(parse(&moved), None, "{category}");
        }
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_found_folder_is_compared_by_the_codeset_in_its_data() {
        let root = std::env::temp_dir().join(format!("r4x4-locale-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let write = |name: &str, codeset: &[u8]| {
            std::fs::create_dir(root.join(name)).unwrap();
            for category in CATEGORIES {
                let data = valid_data(category, codeset);
                std::fs::write(root.join(name).join(category), data).unwrap();
            }
        };
        write("xa_AA", b"EUC-JP");
        write("xb_BB", b"GBK");
        write("xc_CC", b"ISO-8859-1");
        write("xd_DD.utf8", b"EUC-JP");
        write("xe_EE", b"UTF-8");
        write("xg_GG", b"UTF-8");
        write("xh_HH", b"EUC+-JP");
        write("xi_II", b"EUC-JP//");
        write("xj_JJ", b"");
        std::fs::write(root.join("xe_EE/LC_TIME"), b"").unwrap();
        // LC_NUMERIC の印だけが違う(ほかの種類のデータ)。
        std::fs::write(
            root.join("xe_EE/LC_NUMERIC"),
            valid_data("LC_NAME", b"UTF-8"),
        )
        .unwrap();
        let mut results = Vec::new();
        for (name, _) in FOUND {
            for category in CATEGORIES {
                // 試したファイルの控えが効かないように、毎回作る。
                let mut glibc = Glibc::new(Some(root.as_os_str().as_bytes()));
                results.push((
                    *name,
                    category,
                    glibc.find(category, name.as_bytes()).is_some(),
                ));
            }
        }
        let compare = |category: &str, wanted: Option<&[u8]>, folder: &str| {
            let path = root.join(folder).join(category);
            let data = std::fs::read(&path).unwrap();
            CategoryData::parse(category, path, &data).map(|data| compare_codeset(wanted, &data))
        };
        let compared = [
            compare("LC_TIME", Some(b"ujis"), "xa_AA"),
            compare("LC_TIME", Some(b"foo"), "xa_AA"),
            compare("LC_TIME", Some(b"UTF-8"), "xb_BB"),
            compare("LC_TIME", Some(b"CP936"), "xb_BB"),
            compare("LC_TIME", Some(b"gbk"), "xb_BB"),
            compare("LC_TIME", None, "xb_BB"),
            compare("LC_TIME", None, "xe_EE"),
            compare("LC_NUMERIC", Some(b"UTF-8"), "xe_EE"),
            compare("LC_CTYPE", Some(b"UTF-8"), "xe_EE"),
        ];
        std::fs::remove_dir_all(&root).unwrap();
        for (name, category, found) in results {
            // 読めない種類だけは、入っていない。
            let unreadable =
                name.starts_with("xe_EE") && matches!(category, "LC_TIME" | "LC_NUMERIC");
            let want = !unreadable && FOUND.iter().any(|(known, want)| *known == name && *want);
            assert_eq!(found, want, "{name} {category}");
        }
        use CodesetMatch::{Different, Same, Unknown};
        assert_eq!(
            compared,
            [
                Some(Same),
                Some(Different),
                Some(Different),
                Some(Unknown),
                Some(Same),
                Some(Same),
                None,
                None,
                Some(Same)
            ]
        );
    }

    /// 壊れたファイルは飛ばして、次の置き場を見る。2 回目は開かないので errno が立たない。
    #[test]
    fn a_broken_file_is_skipped_like_glibc() {
        let root = std::env::temp_dir().join(format!("r4x4-broken-{}", std::process::id()));
        for (place, size) in [("bad", 100), ("good", usize::MAX)] {
            let folder = root.join(place).join("xa_AA");
            std::fs::create_dir_all(&folder).unwrap();
            let mut data = valid_data("LC_TIME", b"EUC-JP");
            data.truncate(size);
            std::fs::write(folder.join("LC_TIME"), data).unwrap();
        }
        let (bad, good) = (root.join("bad"), root.join("good"));
        let both = format!("{}:{}", bad.display(), good.display());
        let mut glibc = Glibc::new(Some(both.as_bytes()));
        let (source, seen) = glibc.search("LC_TIME", b"xa_AA.eucJP");
        let (first, second) = (glibc.errno(), {
            glibc.clear_errno();
            glibc.search("LC_TIME", b"xa_AA.eucJP")
        });
        let again = glibc.errno();
        let alone = Glibc::new(Some(bad.as_os_str().as_bytes())).search("LC_TIME", b"xa_AA");
        std::fs::remove_dir_all(&root).unwrap();
        let Some(Source::File(data)) = &source else {
            panic!("次の置き場を見ていない");
        };
        assert_eq!(data.path, good.join("xa_AA/LC_TIME"));
        assert_eq!((data.count, &data.codeset[..]), (159, &b"EUC-JP"[..]));
        assert_eq!(seen, [Tried::Broken, Tried::Data(data.clone())]);
        assert_eq!((first, again), (22, 0));
        assert_eq!(second, (source, seen));
        assert_eq!(alone, (None, vec![Tried::Broken]));
    }

    /// 切れたデータと大きすぎる値で、範囲外の読み取り・桁あふれ・panic が起きない(試験のビルドは桁あふれで止まる)。
    #[test]
    fn extreme_values_in_the_data_are_refused_without_a_panic() {
        let extremes = [
            0,
            1,
            0x3fff_fffd,
            0x3fff_fffe,
            0x3fff_ffff,
            0x4000_0000,
            0x7fff_ffff,
            0x8000_0000,
            u32::MAX - 1,
            u32::MAX,
        ];
        for category in CATEGORIES {
            let good = valid_data(category, b"UTF-8");
            let parse = |data: &[u8]| CategoryData::parse(category, PathBuf::new(), data);
            assert!(parse(&good).is_some());
            for size in 0..good.len() {
                // 終わりの NUL まで無いと、文字コードの名前を読めない。
                assert_eq!(parse(&good[..size]), None, "{category} {size}");
            }
            for at in (0..good.len() - 4).step_by(4) {
                for value in extremes {
                    let mut data = good.clone();
                    data[at..at + 4].copy_from_slice(&value.to_ne_bytes());
                    let found = parse(&data);
                    // 項目の数か位置がファイルの外を指すなら受けない。
                    if value > 0x3fff_0000 && at < data.len() - 10 {
                        assert_eq!(found, None, "{category} {at} {value:#x}");
                    }
                    for size in [at, at + 1, at + 4] {
                        let _ = parse(&data[..size]);
                    }
                }
            }
        }
        // 保管庫の記録も同じ。
        let mut archive = vec![0; 200];
        for value in extremes {
            for at in (0..108).step_by(4) {
                archive[at..at + 4].copy_from_slice(&value.to_ne_bytes());
                for record in [0, 96, 199, 200, u32::MAX as usize] {
                    for category in CATEGORIES {
                        let _ = archive_slice(&archive, record, category);
                    }
                }
                let _ = archive_names(&archive);
                archive[at..at + 4].fill(0);
            }
        }
        // どれか 1 つの種類が保管庫の外を指すと、ほかの種類も使えない。LC_ALL(6 番)は見ない。
        assert_eq!(archive_slice(&archive, 0, "LC_TIME"), Some(&[][..]));
        archive[4 + 6 * 8] = 255;
        assert_eq!(archive_slice(&archive, 0, "LC_TIME"), Some(&[][..]));
        archive[4 + 2 * 8] = 150;
        // 1 バイトでも外へ出れば使えない。
        archive[8 + 2 * 8] = 51;
        assert_eq!(archive_slice(&archive, 0, "LC_TIME"), None);
        archive[8 + 2 * 8..12 + 2 * 8].fill(0xff);
        assert_eq!(
            archive_slice(&archive, 0, "LC_TIME").map(<[u8]>::len),
            Some(50)
        );
        archive[4 + 12 * 8] = 255;
        assert_eq!(archive_slice(&archive, 0, "LC_TIME"), None);
    }

    /// 頼む名前と、「入っている」になるか。
    #[cfg(not(target_os = "macos"))]
    const FOUND: &[(&str, bool)] = &[
        ("xa_AA", true),
        ("xa_AA.eucJP", true),
        ("xa_AA.EUC-JP", true),
        ("xa_AA.ujis", true),
        ("xa_AA.UTF-8", false),
        ("xa_AA.foo", false),
        // `_` や `-` の位置が違う書き方は、別名の表に無ければ違う物(glibc と同じ)。
        ("xa_AA.EUC_JP", false),
        ("xa_AA.e-u-c-jp", false),
        ("xg_GG.UTF_8", false),
        ("xg_GG.utf8", true),
        ("xg_GG.UTF8", true),
        ("xc_CC.ISO8859_1", false),
        ("xc_CC.iso88591", true),
        ("xc_CC.ISO_8859-1", true),
        ("xb_BB.GBK", true),
        // 動かさない文字コードのデータは、決められない名前でも「入っている」(呼ぶ側が止まる)。
        ("xb_BB.CP936", true),
        ("xb_BB.foo", true),
        ("xb_BB.UTF-8", false),
        ("xb_BB.latin1", false),
        ("xc_CC.latin1", true),
        ("xc_CC.L1", true),
        ("xc_CC.latin2", false),
        // フォルダの名前でなく、データの文字コードを見る。
        ("xd_DD.UTF-8", false),
        // LC_TIME と LC_NUMERIC は読めない。
        ("xe_EE", true),
        ("xe_EE.UTF-8", true),
        ("xf_FF", false),
        ("xf_FF.UTF-8", false),
        ("C", true),
        ("POSIX", true),
        // 英数字と `_ - . , : /` のほかは、捨ててから比べる。
        ("xg_GG.UTF+-8", true),
        ("xg_GG.UTF-8 ", true),
        ("xg_GG.utf8!", true),
        ("xg_GG.あUTF-8", true),
        ("xg_GG.UTF-8,", false),
        ("xg_GG.UTF:8", false),
        ("xg_GG.UTF.-8", false),
        ("xg_GG.U/TF-8", false),
        ("xg_GG.UTF-8/", false),
        ("xg_GG.UTF-8//", false),
        ("xg_GG.UTF-8//TRANSLIT", false),
        ("xa_AA.EUC+-JP", true),
        ("xa_AA.E!U!C-JP", true),
        ("xa_AA.UTF+-8", false),
        ("xa_AA.EUC-JP//", false),
        ("xa_AA.+", false),
        ("xa_AA.!!", false),
        ("xa_AA.", false),
        ("xb_BB.GB+K", true),
        ("xb_BB.UTF+-8", false),
        ("xb_BB.+", false),
        ("xb_BB.", false),
        // データの側の名前に、捨てる字がある物。
        ("xh_HH", true),
        ("xh_HH.EUC-JP", true),
        ("xh_HH.UJ+IS", true),
        ("xh_HH.EUC_JP", false),
        ("xi_II.EUC-JP", true),
        ("xi_II.EUC_JP", false),
        // データの名前が空なら、文字コードの指定が無いときだけ使う(空になる指定は、指定が無いのと同じ)。
        ("xj_JJ", true),
        ("xj_JJ.UTF-8", false),
        ("xj_JJ.foo", false),
        ("xj_JJ.+", true),
        ("xj_JJ.", true),
    ];

    #[test]
    fn ctype_codeset_reads_index_14() {
        let mut data = Vec::new();
        data.extend_from_slice(&CTYPE_MAGIC.to_ne_bytes());
        data.extend_from_slice(&20u32.to_ne_bytes());
        let table_end = 8 + 20 * 4;
        for index in 0..20u32 {
            let at = if index == 14 { table_end as u32 } else { 0 };
            data.extend_from_slice(&at.to_ne_bytes());
        }
        data.extend_from_slice(b"EUC-JP\0");
        assert_eq!(
            codeset_in(&data, CTYPE_MAGIC, CODESET_INDEX).unwrap(),
            b"EUC-JP"
        );
    }
}
