//! 旧版の bash 5.2.21 が使う文字コードの決め方と、字の区切りの規則(R4X-4)。
//!
//! `super::locale` と `dev_workflow_platform` のほかを参照しない。スクリプトごとの名前と行番号も持たない
//! (`implement-agent.sh` の側でも使うため。#583)。
//!
//! - 動かす文字コードは UTF-8・ASCII・EUC-JP・ISO-8859 系だけ。ほかは `UnsupportedCodeset` を返し、呼ぶ側が
//!   `message` を出して `STOP_EXIT` で止まる。Mac では EUC-JP も動かさない(旧版は Mac の `ja_JP.eucJP` では、
//!   `LC_CTYPE` が入っていない名前で `LANG` から選ぶ形のほかは、構文のエラーになる。2026-12-27 の決定)。
//! - Linux の規則は、基準の容器の glibc 2.39 の `mbrtowc`・`iswspace`・`iswprint` を全部のバイトで測った表。
//!   Mac は表を使わず、同じ libc の関数を呼ぶ(`dev_workflow_platform::bash_locale`)。
//! - `read`・`[[:space:]]`・`${#x}`・`printable_filename` の手順は bash の側の動きで、両方の OS で同じ物を使う。
//! - bash との突き合わせは `native/ci/check_bash_text.py`。
use super::locale::Codeset;
#[cfg(not(target_os = "macos"))]
use super::locale::{
    CATEGORIES, CategoryData, CodesetMatch, DEFAULT_PATH, Glibc, Source, Tried, codeset_of,
    compare_codeset, data_items, expand_alias, explode,
};
#[cfg(any(test, target_os = "macos"))]
use super::locale::{MacMask, mac_ctype_name};
#[cfg(not(target_os = "macos"))]
use dev_workflow_platform::task_digest::RegularPath;
#[cfg(target_os = "macos")]
use dev_workflow_platform::{
    bash_locale::{Decoded, Locale},
    implement_agent::mac_all_installed,
};
#[cfg(not(target_os = "macos"))]
use std::{
    cell::OnceCell,
    io::ErrorKind,
    os::unix::fs::{FileExt, MetadataExt},
    path::{Path, PathBuf},
};

/// 動かさない文字コードで止まるときの終了値。
pub const STOP_EXIT: u8 = 20;
/// 止める文に出す、文字コードの名前の長さの上限(バイト)。
const NAME_LIMIT: usize = 64;
/// bash の内部の印(`CTLESC`: 次の 1 字はそのままの字)。
const MARK: u8 = 0x01;
/// bash の内部の印(`CTLNUL`: 引用された空の値)。
const NULL_MARK: u8 = 0x7f;

/// この機械の glibc の実体の候補(x86_64 と aarch64)。標準の置き場に `LC_TIME` の基準が無いときだけ、版を読む。
#[cfg(not(target_os = "macos"))]
const LIBRARIES: [&str; 8] = [
    "/lib/x86_64-linux-gnu/libc.so.6",
    "/usr/lib/x86_64-linux-gnu/libc.so.6",
    "/lib/aarch64-linux-gnu/libc.so.6",
    "/usr/lib/aarch64-linux-gnu/libc.so.6",
    "/lib64/libc.so.6",
    "/usr/lib64/libc.so.6",
    "/lib/libc.so.6",
    "/usr/lib/libc.so.6",
];
/// glibc の実体を読む大きさの上限(バイト。普通は約 2 MiB)。
#[cfg(not(target_os = "macos"))]
const LIBRARY_LIMIT: usize = 32 * 1024 * 1024;
/// 地域設定のデータが機械に合うかを確かめられず、照らす値に ASCII でない字があるときの、止める文。
const UNVERIFIED: &str = "ERROR [codeset] LOCPATH の地域設定のデータが、この機械に合うかを確かめられない(標準の置き場 /usr/lib/locale に比べる物が無く、libc.so.6 の版も読めない)。判定に使う値に ASCII でない字があるので、読み違えないように止まる。機械に合う地域設定を /usr/lib/locale に入れるか、LC_ALL=C を付けて実行する";

/// 動かす文字コード。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BashCodeset {
    Utf8,
    Ascii,
    EucJp,
    /// ISO-8859 系の番号(1〜11・13〜16)。
    Iso8859(u8),
}

impl BashCodeset {
    /// 地域設定のデータの名前(`nl_langinfo(CODESET)`)から決める。大文字と小文字を区別する。
    pub fn from_name(name: &[u8]) -> Option<Self> {
        Self::from_os_name(name, cfg!(target_os = "macos"))
    }

    /// `mac` は、Mac の名前の書き方で読むか。
    fn from_os_name(name: &[u8], mac: bool) -> Option<Self> {
        let iso: &[u8] = if mac { b"ISO8859-" } else { b"ISO-8859-" };
        Some(match name {
            b"UTF-8" => Self::Utf8,
            b"ANSI_X3.4-1968" if !mac => Self::Ascii,
            b"US-ASCII" | b"" if mac => Self::Ascii,
            b"EUC-JP" if !mac => Self::EucJp,
            other => {
                let number = std::str::from_utf8(other.strip_prefix(iso)?).ok()?;
                // `01` や `+1` のような別の書き方は名前でない。
                (1..=16u8)
                    .find(|n| *n != 12 && n.to_string() == number)
                    .map(Self::Iso8859)?
            }
        })
    }

    /// 表示用の名前(両方の OS で同じ)。
    pub fn name(self) -> String {
        match self {
            Self::Utf8 => "UTF-8".to_string(),
            Self::Ascii => "ASCII".to_string(),
            Self::EucJp => "EUC-JP".to_string(),
            Self::Iso8859(number) => format!("ISO-8859-{number}"),
        }
    }

    /// 共用の部品(道具の文など)が使う形。
    pub fn shared(self) -> Codeset {
        match self {
            Self::Utf8 => Codeset::Utf8,
            Self::Ascii => Codeset::Ascii,
            other => Codeset::Other(other.name().into_bytes()),
        }
    }

    /// bash の `MB_CUR_MAX` が 1 か。
    fn single_byte(self) -> bool {
        matches!(self, Self::Ascii | Self::Iso8859(_))
    }
}

/// 動かさない文字コード。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnsupportedCodeset {
    /// 地域設定のデータの名前(そのまま)。
    pub name: Vec<u8>,
    /// 地域設定のデータが壊れているか、この機械の glibc に合わない(名前は空)。
    pub unusable: bool,
}

impl UnsupportedCodeset {
    /// 止める文(改行は付けない)。名前は ASCII の印字できる字だけを出し、ほかは `?` にして、64 バイトで切る。
    pub fn message(&self) -> String {
        if self.unusable {
            return "ERROR [codeset] 地域設定のデータが壊れているか、この機械の glibc に合わないので動かない。機械に合う地域設定を /usr/lib/locale に入れて LOCPATH を外すか、LC_ALL=C を付けて実行する".to_string();
        }
        if self.name.is_empty() {
            return "ERROR [codeset] この地域設定のデータには文字コードの名前が無いので動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)".to_string();
        }
        let name: String = self
            .name
            .iter()
            .take(NAME_LIMIT)
            .map(|&byte| match byte {
                0x20..=0x7e => char::from(byte),
                _ => '?',
            })
            .collect();
        format!(
            "ERROR [codeset] この地域設定の文字コード '{name}' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)"
        )
    }
}

/// 字の読み取りの結果の種類。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    Valid,
    Invalid,
    /// 値の終わりで続きが足りない。
    Incomplete,
}

/// 値の先頭からの 1 回の読み取り。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Step {
    /// 読んだバイト数(不正と分かったバイトを含む)。
    pub length: usize,
    pub status: Status,
    /// `wide_space` と `wide_print` へ渡す値(`Valid` のときだけ意味を持つ)。
    wide: u32,
}

/// `read -r -a <名前> <<< <値>` の結果。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadWords {
    pub words: Vec<Vec<u8>>,
    /// `read` の終了値(改行に当たらずに終わると 1)。
    pub status: u8,
}

/// bash が使う `LC_CTYPE` の文字の規則。
#[derive(Debug)]
pub struct BashText {
    codeset: BashCodeset,
    /// `LOCPATH` のデータが機械に合うかを確かめられなかったか(Mac では、いつも偽)。
    unverified: bool,
    #[cfg(target_os = "macos")]
    locale: Locale,
}

/// 開いた地域設定と、その文字コードの名前。入っていなければ `None`。
#[cfg(any(test, target_os = "macos"))]
type Opened<T> = Option<(T, Vec<u8>)>;

/// Mac の旧 bash の `LC_CTYPE` を、`mac_ctype_name` の規則で決める。`open` は、名前から、開いた物と文字コードの名前を返す
/// (単体テストのために引数で受ける)。
#[cfg(any(test, target_os = "macos"))]
fn mac_decide<T>(
    lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>,
    installed: &mut dyn FnMut(MacMask, &[u8]) -> bool,
    open: &dyn Fn(&[u8]) -> Opened<T>,
) -> Result<(BashCodeset, T), UnsupportedCodeset> {
    let name = mac_ctype_name(lookup, installed);
    let stop = |name: Vec<u8>| UnsupportedCodeset {
        name,
        unusable: false,
    };
    // 選んだ名前を開けないのは、`en_US.UTF-8` が入っていないときとメモリー不足だけなので、止まる側にする。
    let Some((opened, found)) = open(&name) else {
        return Err(stop(name));
    };
    match BashCodeset::from_os_name(&found, true) {
        Some(codeset) => Ok((codeset, opened)),
        None => Err(stop(found)),
    }
}

/// `setlocale(LC_ALL, 名前)` の、1 つの種類の名前。glibc は `LC_CTYPE=…;LC_TIME=…;…` の形も受ける(12 の種類が全部要る)。
#[cfg(not(target_os = "macos"))]
fn part_of<'a>(name: &'a [u8], category: &str) -> Option<&'a [u8]> {
    if !name.contains(&b';') {
        return Some(name);
    }
    let mut found = None;
    for item in name.split(|byte| *byte == b';') {
        let at = item.iter().position(|byte| *byte == b'=')?;
        let (key, value) = (item.get(..at)?, item.get(at + 1..)?);
        if !CATEGORIES.iter().any(|known| known.as_bytes() == key) {
            return None;
        }
        if key == category.as_bytes() {
            found = Some(value);
        }
    }
    found
}

/// `<フォルダ>/<種類>` のファイル。種類がディレクトリなら、その中の `SYS_<種類>`。
#[cfg(not(target_os = "macos"))]
fn category_file(folder: &Path, category: &str) -> PathBuf {
    let path = folder.join(category);
    if path.is_dir() {
        path.join(format!("SYS_{category}"))
    } else {
        path
    }
}

/// この機械の glibc が受ける項目の数か。確かめられなければ `None`。`standard` は、標準の置き場(`/usr/lib/locale`)。
///
/// 標準の置き場のデータは、この機械の glibc の物なので見ない。`LOCPATH` のデータは、別の版の glibc で作った物かも
/// しれない。glibc は項目の数の違うデータを受けないので、この機械の数と違えば使えないとする。
/// 標準の置き場に基準が無ければ、版で数の変わる `LC_TIME` だけを、`machine`(glibc の版から決めた数)と比べる。
#[cfg(not(target_os = "macos"))]
fn count_is_usable(
    category: &str,
    data: &CategoryData,
    standard: &Path,
    machine: &dyn Fn() -> Option<usize>,
) -> Option<bool> {
    // `<置き場>/<名前>/<種類>` か `<置き場>/<名前>/<種類>/SYS_<種類>`。
    let depth = if data.path.ends_with(category) { 2 } else { 3 };
    if data.path.ancestors().nth(depth) == Some(standard) {
        return Some(true);
    }
    if category == "LC_CTYPE" {
        // 設定ごとに数が違う。glibc が求めるのは下限だけで、機械の基準は要らない。
        return Some(data_items(category).is_some_and(|(items, _)| data.count >= items));
    }
    match standard_count(category, standard) {
        Some(known) => Some(data.count == known),
        None if category == "LC_TIME" => machine().map(|known| data.count == known),
        None => Some(true),
    }
}

/// glibc の実体の候補の版から決めた、`LC_TIME` の項目の数(2.26 までは 111、2.27 からは 159)。
///
/// 候補が 1 つも無い・在るのに版を読めない候補がある・版が食い違うときは `None`。読めない物を飛ばすと、bash が使わない
/// ほうの版で決めうるので、飛ばさない。
#[cfg(not(target_os = "macos"))]
fn machine_count(libraries: &[&Path]) -> Option<usize> {
    let mut entities = Vec::new();
    let mut found = None;
    for path in libraries {
        let entity = match std::fs::metadata(path) {
            Ok(data) => (data.dev(), data.ino()),
            Err(error)
                if matches!(error.kind(), ErrorKind::NotFound | ErrorKind::NotADirectory) =>
            {
                continue;
            }
            Err(_) => return None,
        };
        // 同じ実体への別の道は 1 つと数える。
        if entities.contains(&entity) {
            continue;
        }
        entities.push(entity);
        let version = library_version(&read_library(path)?)?;
        if found.is_some_and(|known| known != version) {
            return None;
        }
        found = Some(version);
    }
    match found? {
        (2, minor) => Some(if minor <= 26 { 111 } else { 159 }),
        _ => None,
    }
}

/// 通常のファイル(symlink は辿る)を、上限まで読む。FIFO と装置は開かない。
#[cfg(not(target_os = "macos"))]
fn read_library(path: &Path) -> Option<Vec<u8>> {
    let mut file = RegularPath::inspect(path).ok()?.open().ok()?;
    let mut data = Vec::new();
    let mut chunk = vec![0; 1 << 16];
    loop {
        match file.read_chunk(&mut chunk) {
            Ok(0) => return Some(data),
            Ok(length) => data.extend_from_slice(chunk.get(..length)?),
            Err(error) if error.kind() == ErrorKind::Interrupted => {}
            Err(_) => return None,
        }
        if data.len() > LIBRARY_LIMIT {
            return None;
        }
    }
}

/// `GNU C Library (…) stable release version 2.39.` の版。版の後ろは `.` か `,` で、数が続かない物だけを受ける
/// (途中で切れた物と、`2.26.9000` のような開発中の版は読めないとする)。
#[cfg(not(target_os = "macos"))]
fn library_version(data: &[u8]) -> Option<(u32, u32)> {
    const HEAD: &[u8] = b"GNU C Library (";
    const MIDDLE: &[u8] = b" release version ";
    let find =
        |data: &[u8], part: &[u8]| data.windows(part.len()).position(|window| window == part);
    let line = data.get(find(data, HEAD)? + HEAD.len()..)?;
    let line = line.split(|byte| matches!(byte, 0 | b'\n')).next()?;
    let mut rest = line.get(find(line, MIDDLE)? + MIDDLE.len()..)?;
    let mut number = || {
        let digits = rest.iter().take_while(|byte| byte.is_ascii_digit()).count();
        let value = std::str::from_utf8(rest.get(..digits)?)
            .ok()?
            .parse()
            .ok()?;
        let mark = *rest.get(digits)?;
        rest = rest.get(digits + 1..)?;
        Some((value, mark))
    };
    let ((major, b'.'), (minor, b'.' | b',')) = (number()?, number()?) else {
        return None;
    };
    (!rest.first().is_some_and(u8::is_ascii_digit)).then_some((major, minor))
}

/// この機械の glibc の、種類の項目の数。標準の置き場で最初に読める正しいデータの数で、無ければ `None`。
#[cfg(not(target_os = "macos"))]
fn standard_count(category: &str, standard: &Path) -> Option<usize> {
    let in_folder = |folder: &Path| {
        let data = std::fs::read(category_file(folder, category)).ok()?;
        CategoryData::parse(category, PathBuf::new(), &data).map(|data| data.count)
    };
    ["C.utf8", "C.UTF-8"]
        .iter()
        .find_map(|name| in_folder(&standard.join(name)))
        .or_else(|| archive_count(category, &standard.join("locale-archive")))
        .or_else(|| {
            let mut folders: Vec<PathBuf> = std::fs::read_dir(standard)
                .ok()?
                .filter_map(|entry| Some(entry.ok()?.path()))
                .collect();
            folders.sort();
            folders.iter().find_map(|folder| in_folder(folder))
        })
}

/// 保管庫(`locale-archive`)の記録のうち、最初に読める正しいデータの項目の数。大きいファイルなので、要る所だけを読む。
#[cfg(not(target_os = "macos"))]
fn archive_count(category: &str, path: &Path) -> Option<usize> {
    let file = std::fs::File::open(path).ok()?;
    let size = file.metadata().ok()?.len();
    let words = |at: u64, count: usize| -> Option<Vec<u32>> {
        let mut bytes = vec![0; count * 4];
        file.read_exact_at(&mut bytes, at).ok()?;
        let (chunks, _) = bytes.as_chunks::<4>();
        Some(
            chunks
                .iter()
                .map(|word| u32::from_ne_bytes(*word))
                .collect(),
        )
    };
    // glibc の種類の番号。6 は LC_ALL なので、7 番から後ろは 1 つずれる。
    let index = CATEGORIES.iter().position(|known| *known == category)?;
    let number = if index < 6 { index } else { index + 1 };
    // struct locarhead: 0 番は印、8 番は記録の表の位置、9 番は使っている記録の数。
    let head = words(0, 10)?;
    if *head.first()? != 0xde02_0109 {
        return None;
    }
    let (table, used) = (u64::from(*head.get(8)?), u64::from(*head.get(9)?));
    // struct locrecent { refs, record[13] { offset, len } }。
    (0..used)
        .map_while(|record| words(table + record * 108, 27))
        .find_map(|record| {
            let offset = u64::from(*record.get(1 + number * 2)?);
            let length = u64::from(*record.get(2 + number * 2)?);
            if *record.first()? == 0 || offset + length > size {
                return None;
            }
            let mut data = vec![0; length as usize];
            file.read_exact_at(&mut data, offset).ok()?;
            CategoryData::parse(category, PathBuf::new(), &data).map(|data| data.count)
        })
}

/// bash が起動の後に使う `LC_CTYPE` の地域設定の名前(glibc の `setlocale` の形。Mac は `mac_decide`)。`installed` は、
/// 種類と名前から、入っているかを返す。
#[cfg(not(target_os = "macos"))]
fn choose(
    lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>,
    installed: &mut dyn FnMut(&str, &[u8]) -> bool,
) -> Vec<u8> {
    let present = |name: &[u8]| lookup(name).filter(|value| !value.is_empty());
    let lc_all = present(b"LC_ALL");
    let lang = present(b"LANG");
    // `setlocale(LC_ALL, 名前)`: 全部の種類が入っていれば、`LC_CTYPE` の名前。
    let mut everywhere = |name: &[u8]| {
        let mut ctype = None;
        for category in CATEGORIES {
            let part = part_of(name, category)?;
            if !installed(category, part) {
                return None;
            }
            if category == "LC_CTYPE" {
                ctype = Some(part.to_vec());
            }
        }
        ctype
    };
    // `set_locale_var("LC_ALL", …)`: 使えなければ、起動時の `setlocale(LC_ALL, "")` も同じ名前で失敗しているので C。
    // ただし `LC_CTYPE` が未設定(空は除く)なら、`set_default_locale_vars` が `LC_CTYPE` だけを同じ名前にする。
    if let Some(name) = lc_all {
        if let Some(ctype) = everywhere(&name) {
            return ctype;
        }
        let alone = lookup(b"LC_CTYPE").is_none() && installed("LC_CTYPE", &name);
        return if alone { name } else { b"C".to_vec() };
    }
    // `set_lang` の `reset_locale_vars`: `LANG` の全部の種類が入っていれば使い、`LC_CTYPE` が入っていれば替える。
    if let Some(name) = lang.as_deref().and_then(&mut everywhere) {
        return present(b"LC_CTYPE")
            .filter(|own| installed("LC_CTYPE", own))
            .unwrap_or(name);
    }
    // 起動時の `setlocale(LC_ALL, "")`: 1 つの種類でも入っていなければ、全部が C のまま。
    let name_of = |category: &str| {
        present(category.as_bytes())
            .or_else(|| lang.clone())
            .unwrap_or_else(|| b"C".to_vec())
    };
    if CATEGORIES
        .iter()
        .all(|category| installed(category, &name_of(category)))
    {
        name_of("LC_CTYPE")
    } else {
        b"C".to_vec()
    }
}

impl BashText {
    /// 環境から決める。`lookup` は、環境の変数の値を引く。
    #[cfg(not(target_os = "macos"))]
    pub fn from_env(lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>) -> Result<Self, UnsupportedCodeset> {
        Self::from_env_with(lookup, Path::new(DEFAULT_PATH), &LIBRARIES.map(Path::new))
    }

    /// `standard` は標準の置き場、`libraries` は glibc の実体の候補(どちらも単体テストだけが替える)。
    #[cfg(not(target_os = "macos"))]
    fn from_env_with(
        lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>,
        standard: &Path,
        libraries: &[&Path],
    ) -> Result<Self, UnsupportedCodeset> {
        let locpath = lookup(b"LOCPATH");
        let mut glibc = Glibc::new(locpath.as_deref());
        // 別名かどうかを決められない名前の、データの文字コード。
        let mut doubtful: Option<Vec<u8>> = None;
        // 調べた種類に、壊れたデータがあったか。
        let mut broken = false;
        // 標準の置き場に基準が無いときだけ、1 回だけ読む。
        let machine = OnceCell::new();
        let machine = || *machine.get_or_init(|| machine_count(libraries));
        // 機械に合うかを確かめられないデータがあったか。
        let mut unverified = false;
        let mut decide = |accept: bool| {
            choose(lookup, &mut |category: &str, name: &[u8]| {
                let (source, seen) = glibc.search(category, name);
                // 見つけた物の前に読んだ物と、文字コードが違って使わなかった物も確かめる。
                if seen.iter().any(|tried| match tried {
                    Tried::Broken => true,
                    Tried::Data(data) => {
                        let usable = count_is_usable(category, data, standard, &machine);
                        unverified |= usable.is_none();
                        usable == Some(false)
                    }
                }) {
                    broken = true;
                    return false;
                }
                let data = match source {
                    Some(Source::File(data)) => data,
                    Some(_) => return true,
                    None => return false,
                };
                let asked = expand_alias(name).unwrap_or_else(|| name.to_vec());
                match compare_codeset(explode(&asked).codeset.as_deref(), &data) {
                    CodesetMatch::Same => true,
                    CodesetMatch::Different => false,
                    CodesetMatch::Unknown => {
                        doubtful.get_or_insert(data.codeset);
                        accept
                    }
                }
            })
        };
        // 決められない名前が、入っているときといないときで結果が違えば、旧版と違う動きをしうるので止める。
        let (name, other) = (decide(true), decide(false));
        if broken {
            return Err(UnsupportedCodeset {
                name: Vec::new(),
                unusable: true,
            });
        }
        let found = glibc
            .find("LC_CTYPE", &name)
            .map(|source| codeset_of(&source))
            .unwrap_or_default();
        if name != other && BashCodeset::from_name(&found).is_some() {
            return Err(UnsupportedCodeset {
                name: doubtful.unwrap_or_default(),
                unusable: false,
            });
        }
        match BashCodeset::from_name(&found) {
            Some(codeset) => Ok(Self {
                codeset,
                unverified,
            }),
            None => Err(UnsupportedCodeset {
                name: found,
                unusable: false,
            }),
        }
    }

    /// 環境から決める。`lookup` は、環境の変数の値を引く。
    #[cfg(target_os = "macos")]
    pub fn from_env(lookup: &dyn Fn(&[u8]) -> Option<Vec<u8>>) -> Result<Self, UnsupportedCodeset> {
        let mut installed = |mask: MacMask, name: &[u8]| match mask {
            MacMask::All => mac_all_installed(name),
            MacMask::Ctype => Locale::open(name).is_some(),
        };
        let open = |name: &[u8]| {
            let locale = Locale::open(name)?;
            let found = locale.codeset();
            Some((locale, found))
        };
        mac_decide(lookup, &mut installed, &open).map(|(codeset, locale)| Self {
            codeset,
            unverified: false,
            locale,
        })
    }

    /// この OS で動かす文字コードなら、`fixed` で作る(単体テスト)。動かさない文字コード(Mac の EUC-JP)なら、環境から
    /// 決めると止まることを確かめて `None`。
    #[cfg(test)]
    pub fn fixed_if_supported(codeset: BashCodeset) -> Option<Self> {
        if !cfg!(target_os = "macos") || codeset != BashCodeset::EucJp {
            return Some(Self::fixed(codeset));
        }
        let lookup = |name: &[u8]| (name == b"LC_ALL").then(|| b"ja_JP.eucJP".to_vec());
        let stopped = Self::from_env(&lookup).expect_err("Mac の EUC-JP は止まる");
        assert_eq!(
            (stopped.name.as_slice(), stopped.unusable),
            (&b"eucJP"[..], false)
        );
        None
    }

    /// 決めた文字コードから作る(単体テスト)。Mac では、OS に入っている地域設定を開く。
    #[cfg(test)]
    pub fn fixed(codeset: BashCodeset) -> Self {
        #[cfg(target_os = "macos")]
        let locale = {
            let name = match codeset {
                BashCodeset::Utf8 => "en_US.UTF-8".to_string(),
                BashCodeset::Ascii => "C".to_string(),
                BashCodeset::EucJp => panic!("Mac では EUC-JP を動かさない"),
                BashCodeset::Iso8859(number) => format!("en_US.ISO8859-{number}"),
            };
            Locale::open(name.as_bytes()).expect("OS に入っている地域設定")
        };
        Self {
            codeset,
            unverified: false,
            #[cfg(target_os = "macos")]
            locale,
        }
    }

    pub fn codeset(&self) -> BashCodeset {
        self.codeset
    }

    /// 地域設定のデータが機械に合うかを確かめられず、`values` のどれかに ASCII でない字があれば、止める文(改行は
    /// 付けない)。呼ぶ側は、これを出して `STOP_EXIT` で止まる。
    ///
    /// 合わないデータなら bash は C で動くので、字の区切りが変わりうる。ASCII だけの値は、どの文字コードでも同じに
    /// 読める。`values` は、読み違えると危ない値の一覧(無ければ空で、いつも `None`)。
    pub fn unverified_message(&self, values: &[&[u8]]) -> Option<&'static str> {
        (self.unverified && !values.iter().all(|value| value.is_ascii())).then_some(UNVERIFIED)
    }

    /// 地域設定のデータが機械に合うかを確かめられなかった物にする(単体テスト)。
    #[cfg(test)]
    pub fn into_unverified(self) -> Self {
        Self {
            unverified: true,
            ..self
        }
    }

    /// 値の先頭の 1 字を読む。bash の `read_mbchar` と同じく、1 バイトずつ足して、字か不正と分かるまで読む。
    /// 空の値は長さ 0。
    pub fn step(&self, bytes: &[u8]) -> Step {
        let Some(&first) = bytes.first() else {
            return Step {
                length: 0,
                status: Status::Incomplete,
                wide: 0,
            };
        };
        if first < 0x80 {
            return Step {
                length: 1,
                status: Status::Valid,
                wide: u32::from(first),
            };
        }
        self.step_high(first, bytes)
    }

    #[cfg(target_os = "macos")]
    fn step_high(&self, _first: u8, bytes: &[u8]) -> Step {
        for length in 1..=bytes.len() {
            let (status, wide) = match self.locale.decode(bytes.get(..length).unwrap_or_default()) {
                Decoded::Incomplete => continue,
                Decoded::Valid(_, wide) => (Status::Valid, wide),
                Decoded::Invalid => (Status::Invalid, 0),
            };
            return Step {
                length,
                status,
                // 同じ値を `iswspace_l` などへ戻す(符号は戻すときに元へ戻る)。
                wide: wide as u32,
            };
        }
        Step {
            length: bytes.len(),
            status: Status::Incomplete,
            wide: 0,
        }
    }

    #[cfg(not(target_os = "macos"))]
    fn step_high(&self, first: u8, bytes: &[u8]) -> Step {
        let (length, status) = match self.codeset {
            BashCodeset::Utf8 => glibc_rules::utf8(first, bytes),
            BashCodeset::EucJp => glibc_rules::eucjp(first, bytes),
            BashCodeset::Ascii => (1, Status::Valid),
            BashCodeset::Iso8859(number) => (
                1,
                if glibc_rules::iso8859_hole(number, first) {
                    Status::Invalid
                } else {
                    Status::Valid
                },
            ),
        };
        let taken = bytes.get(..length).unwrap_or_default();
        let wide = if self.codeset == BashCodeset::Utf8 {
            glibc_rules::utf8_code(taken)
        } else {
            // EUC-JP は、バイトを並べた値を字の番号の代わりにする。
            taken
                .iter()
                .fold(0u32, |code, byte| code << 8 | u32::from(*byte))
        };
        Step {
            length,
            status,
            wide,
        }
    }

    /// 1 字を読み、不正・不足なら 1 バイトを 1 文字とする(bash の文字数の数え方と、部分文字列の区切り)。
    pub fn character(&self, bytes: &[u8]) -> Step {
        let mut step = self.step(bytes);
        if step.status != Status::Valid {
            step.length = step.length.min(1);
        }
        step
    }

    /// 読んだ 1 字が `[[:space:]]` か(`iswspace`)。不正・不足の 1 バイトは `isspace` で見る。
    pub fn step_is_space(&self, bytes: &[u8], step: &Step) -> bool {
        if step.status == Status::Valid && !self.codeset.single_byte() {
            self.wide_space(step.wide)
        } else {
            bytes.first().is_some_and(|byte| self.byte_space(*byte))
        }
    }

    #[cfg(target_os = "macos")]
    fn wide_space(&self, wide: u32) -> bool {
        self.locale.wide_space(wide as i32)
    }

    #[cfg(not(target_os = "macos"))]
    fn wide_space(&self, wide: u32) -> bool {
        if wide < 0x80 {
            return ascii_space(wide as u8);
        }
        match self.codeset {
            BashCodeset::Utf8 => glibc_rules::unicode_space(wide),
            BashCodeset::EucJp => wide == 0xa1a1,
            BashCodeset::Ascii | BashCodeset::Iso8859(_) => false,
        }
    }

    #[cfg(target_os = "macos")]
    fn byte_space(&self, byte: u8) -> bool {
        self.locale.byte_space(byte)
    }

    /// glibc では、動かす文字コードのどれでも、`80`〜`FF` の 1 バイトは空白でない。
    #[cfg(not(target_os = "macos"))]
    fn byte_space(&self, byte: u8) -> bool {
        ascii_space(byte)
    }

    /// 読んだ 1 字を、字のまま出せるか。`unicode` は、UTF-8 の `iswprint`(Mac では使わない)。
    #[cfg(target_os = "macos")]
    fn printable(&self, step: &Step, _unicode: &dyn Fn(u32) -> bool) -> bool {
        if step.status != Status::Valid {
            return false;
        }
        match u8::try_from(step.wide) {
            Ok(byte) if byte < 0x80 => self.locale.byte_print(byte),
            _ => self.locale.wide_print(step.wide as i32),
        }
    }

    /// 読んだ 1 字を、字のまま出せるか。`unicode` は、UTF-8 の `iswprint`。
    #[cfg(not(target_os = "macos"))]
    fn printable(&self, step: &Step, unicode: &dyn Fn(u32) -> bool) -> bool {
        if step.status != Status::Valid {
            return false;
        }
        if step.wide < 0x80 {
            return (0x20..0x7f).contains(&step.wide);
        }
        match self.codeset {
            BashCodeset::Utf8 => unicode(step.wide),
            BashCodeset::EucJp => step.length > 1,
            BashCodeset::Ascii => false,
            BashCodeset::Iso8859(_) => step.wide >= 0xa0,
        }
    }

    /// `read -r -a <名前> <<< "$値"`(IFS は既定)。最初の改行までを、空白・タブで分ける。
    /// 切れた字の直後の改行は字の一部として読むので、そこでは終わらない。
    ///
    /// bash は、読んだ `01` と `7F` の前に内部の印 `01` を置き、分けた後で外す。切れた字の続きとして読んだ
    /// `01` と `7F` には置かないので、`E3 01 20` の空白は区切りにならず、`E3 7F` の `7F` は消える。
    pub fn read_words(&self, value: &[u8]) -> ReadWords {
        let mut input = value.to_vec();
        input.push(b'\n');
        let mut line = Vec::with_capacity(input.len());
        let mut index = 0usize;
        let mut status = 1u8;
        let mut escaped = false;
        while let Some(rest) = input.get(index..).filter(|rest| !rest.is_empty()) {
            let first = rest.first().copied().unwrap_or(0);
            if first == b'\n' {
                status = 0;
                break;
            }
            if matches!(first, MARK | NULL_MARK) {
                line.push(MARK);
                escaped = true;
            }
            let length = self.step(rest).length;
            line.extend_from_slice(rest.get(..length).unwrap_or_default());
            index += length;
        }
        let words = self
            .split_line(&line)
            .iter()
            .map(|word| {
                if escaped {
                    self.unmark(word)
                } else {
                    self.drop_null_marks(word)
                }
            })
            .collect();
        ReadWords { words, status }
    }

    /// bash の `list_string`(IFS は既定)。`01` の次の 1 バイトは区切りにしない。
    fn split_line(&self, line: &[u8]) -> Vec<Vec<u8>> {
        let blank = |byte: &u8| matches!(byte, b' ' | b'\t' | b'\n');
        let mut words = Vec::new();
        let mut index = 0usize;
        loop {
            while line.get(index).is_some_and(blank) {
                index += 1;
            }
            if index >= line.len() {
                return words;
            }
            let start = index;
            while let Some(byte) = line.get(index).filter(|byte| !blank(byte)) {
                index += if *byte == MARK {
                    2
                } else {
                    self.character(line.get(index..).unwrap_or_default()).length
                };
            }
            index = index.min(line.len());
            let word = line.get(start..index).unwrap_or_default();
            // `7F` だけの語は「空の値」の印。語としては残る。
            words.push(if word == [NULL_MARK] {
                Vec::new()
            } else {
                self.drop_null_marks(word)
            });
        }
    }

    /// bash の `remove_quoted_nulls`: `01` の付かない `7F` を消す。
    fn drop_null_marks(&self, word: &[u8]) -> Vec<u8> {
        let mut out = Vec::with_capacity(word.len());
        let mut index = 0usize;
        while let Some(byte) = word.get(index) {
            match *byte {
                NULL_MARK => {
                    index += 1;
                    continue;
                }
                MARK => {
                    out.push(MARK);
                    index += 1;
                }
                _ => {}
            }
            index += self.copy_character(word.get(index..).unwrap_or_default(), &mut out);
        }
        out
    }

    /// bash の `dequote_string`: `01` を外して、次の 1 字をそのまま残す。
    fn unmark(&self, word: &[u8]) -> Vec<u8> {
        if word == [MARK] {
            return word.to_vec();
        }
        let mut out = Vec::with_capacity(word.len());
        let mut index = 0usize;
        while let Some(byte) = word.get(index) {
            if *byte == MARK {
                index += 1;
            }
            index += self.copy_character(word.get(index..).unwrap_or_default(), &mut out);
        }
        out
    }

    /// 1 字(不正・不足なら 1 バイト)を写し、進めるバイト数を返す。
    fn copy_character(&self, rest: &[u8], out: &mut Vec<u8>) -> usize {
        let length = self.character(rest).length;
        out.extend_from_slice(rest.get(..length).unwrap_or_default());
        length
    }

    /// `${#値}`。
    pub fn count_characters(&self, value: &[u8]) -> usize {
        let mut count = 0usize;
        let mut index = 0usize;
        while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
            index += self.character(rest).length;
            count += 1;
        }
        count
    }

    /// `case "$値" in *[[:space:]]*)` に当たるか。
    pub fn has_space(&self, value: &[u8]) -> bool {
        // ASCII の空白は、字に直せても直せなくても当たる。
        if value.iter().any(|byte| ascii_space(*byte)) {
            return true;
        }
        if value.is_ascii() {
            return false;
        }
        if !self.codeset.single_byte()
            && let Some(hit) = self.wide_match(value)
        {
            return hit;
        }
        // 字に直せない値は、bash が 1 バイトずつ `isspace` で見る。
        value.iter().any(|byte| self.byte_space(*byte))
    }

    /// 値の全体を字に直して、空白の字があるかを返す。直せなければ `None`。
    fn wide_match(&self, value: &[u8]) -> Option<bool> {
        if !self.has_multibyte(value) {
            return None;
        }
        let mut hit = false;
        let mut note = |steps: &[Step]| hit |= steps.iter().any(|step| self.wide_space(step.wide));
        if !value.contains(&b'\\') {
            let (steps, rest) = self.convert(value)?;
            if !rest.is_empty() {
                return None;
            }
            note(&steps);
            return Some(hit);
        }
        // `xdupmbstowcs2`: `\` の前後で区切って直す。切れた字は、次の区切りの頭とつながる。
        let mut index = 0usize;
        let mut pending: Vec<u8> = Vec::new();
        while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
            let backslash = rest.iter().position(|byte| *byte == b'\\');
            if backslash == Some(0) {
                // `\` は 1 バイトで取る。抱えている切れた字は残す。
                index += 1;
                continue;
            }
            let length = backslash.unwrap_or(rest.len());
            let mut piece = pending.clone();
            piece.extend_from_slice(rest.get(..length).unwrap_or_default());
            let (steps, left) = self.convert(&piece)?;
            if backslash.is_none() && !left.is_empty() {
                return None;
            }
            if steps.is_empty() {
                // 1 字も直せない区切りは、先頭の 1 バイトをそのまま取る。抱えている分は変えない。
                index += 1;
                continue;
            }
            note(&steps);
            pending = left;
            index += length;
            if pending.is_empty() && backslash.is_some() {
                index += 1;
            }
        }
        pending.is_empty().then_some(hit)
    }

    /// bash の `mbsmbchar`: 複数バイトの字が 1 つも無い値は、字に直さずに 1 バイトずつ見る。
    /// `\` をまたいでつながる字は、ここでは数えない(UTF-8 では、続きのバイトがあるかだけを見る)。
    fn has_multibyte(&self, value: &[u8]) -> bool {
        if self.codeset == BashCodeset::Utf8 {
            return value.iter().any(|byte| byte & 0xc0 == 0x80);
        }
        (0..value.len()).any(|index| {
            let step = self.step(value.get(index..).unwrap_or_default());
            step.status == Status::Valid && step.length > 1
        })
    }

    /// 字の並びと、終わりの切れた字。不正なら `None`。
    fn convert(&self, bytes: &[u8]) -> Option<(Vec<Step>, Vec<u8>)> {
        let mut steps = Vec::new();
        let mut index = 0usize;
        while let Some(rest) = bytes.get(index..).filter(|rest| !rest.is_empty()) {
            let step = self.step(rest);
            match step.status {
                Status::Valid => steps.push(step),
                Status::Invalid => return None,
                Status::Incomplete => return Some((steps, rest.to_vec())),
            }
            index += step.length;
        }
        Some((steps, Vec::new()))
    }

    /// bash の `printable_filename`(`cd` の失敗の文の名前。印字できない字があるときだけ `$'…'` にする)。
    /// `unicode` は、UTF-8 の `iswprint`(基準の容器の表。Mac では使わない)。
    pub fn printable_filename(&self, value: &[u8], unicode: &dyn Fn(u32) -> bool) -> Vec<u8> {
        let mut plain = true;
        let mut out = b"$'".to_vec();
        let mut index = 0usize;
        while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
            let step = self.character(rest);
            let shown = self.printable(&step, unicode);
            plain &= shown;
            let first = rest.first().copied().unwrap_or(0);
            if let Some(letter) = escape_letter(first) {
                out.extend_from_slice(&[b'\\', letter]);
                index += 1;
            } else if shown {
                out.extend_from_slice(rest.get(..step.length).unwrap_or_default());
                index += step.length;
            } else {
                // 印字できない字は、1 バイトずつ 8 進にする。
                out.extend_from_slice(format!("\\{first:03o}").as_bytes());
                index += 1;
            }
        }
        if plain {
            return value.to_vec();
        }
        out.push(b'\'');
        out
    }
}

fn ascii_space(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | 0x0b | 0x0c | b'\r')
}

/// `$'…'` の中で `\` を前に置く字(bash の `ansic_quote`)。
fn escape_letter(byte: u8) -> Option<u8> {
    Some(match byte {
        7 => b'a',
        8 => b'b',
        9 => b't',
        10 => b'n',
        11 => b'v',
        12 => b'f',
        13 => b'r',
        0x1b => b'E',
        b'\\' | b'\'' => byte,
        _ => return None,
    })
}

/// glibc 2.39 の規則(基準の容器の `mbrtowc` を全部のバイトで測った)。
#[cfg(not(target_os = "macos"))]
mod glibc_rules {
    use super::Status;

    /// 続きのバイトを 1 つずつ見る。値が終われば不足、続きでなければそこまでを読んで不正。
    pub fn utf8(first: u8, bytes: &[u8]) -> (usize, Status) {
        let length = match first {
            0xc2..=0xdf => 2,
            0xe0..=0xef => 3,
            0xf0..=0xf7 => 4,
            0xf8..=0xfb => 5,
            0xfc..=0xfd => 6,
            _ => return (1, Status::Invalid),
        };
        for index in 1..length {
            match bytes.get(index) {
                None => return (index, Status::Incomplete),
                Some(0x80..=0xbf) => {}
                Some(_) => return (index + 1, Status::Invalid),
            }
        }
        // 長すぎる形とサロゲートは、全部を読んでから不正になる。
        let second = bytes.get(1).copied().unwrap_or(0);
        let wrong = match first {
            0xe0 => second < 0xa0,
            0xed => second >= 0xa0,
            0xf0 => second < 0x90,
            0xf8 => second < 0x88,
            0xfc => second < 0x84,
            _ => false,
        };
        (
            length,
            if wrong {
                Status::Invalid
            } else {
                Status::Valid
            },
        )
    }

    /// 正しい並びの字の番号(5・6 バイトの形を含む)。
    pub fn utf8_code(bytes: &[u8]) -> u32 {
        let first = bytes.first().copied().unwrap_or(0);
        let mask: u8 = match bytes.len() {
            2 => 0x1f,
            3 => 0x0f,
            4 => 0x07,
            5 => 0x03,
            _ => 0x01,
        };
        bytes
            .iter()
            .skip(1)
            .fold(u32::from(first & mask), |code, byte| {
                code << 6 | u32::from(byte & 0x3f)
            })
    }

    /// `iswspace`(`C.UTF-8` と `ja_JP.UTF-8` で同じ)。U+0085・U+00A0・U+2007・U+202F は空白でない。
    pub fn unicode_space(code: u32) -> bool {
        matches!(
            code,
            0x1680 | 0x2000..=0x2006 | 0x2008..=0x200a | 0x2028 | 0x2029 | 0x205f | 0x3000
        )
    }

    pub fn eucjp(first: u8, bytes: &[u8]) -> (usize, Status) {
        let status = |valid: bool| {
            if valid {
                Status::Valid
            } else {
                Status::Invalid
            }
        };
        if !matches!(first, 0x8e | 0x8f | 0xa0..=0xfe) {
            return (1, status(first <= 0x9f));
        }
        let Some(&second) = bytes.get(1) else {
            return (1, Status::Incomplete);
        };
        match first {
            0x8e => (2, status((0xa1..=0xdf).contains(&second))),
            0x8f => {
                if !(0xa2..=0xed).contains(&second) {
                    return (2, Status::Invalid);
                }
                match bytes.get(2) {
                    None => (2, Status::Incomplete),
                    Some(&third) => (3, status(jisx0212(second, third))),
                }
            }
            _ => (2, status(jisx0208(first, second))),
        }
    }

    /// JIS X 0208 の割り当て(基準の容器の glibc を全部のバイトで測った)。
    fn jisx0208(row: u8, cell: u8) -> bool {
        match row {
            0xa1 | 0xb0..=0xce | 0xd0..=0xf3 => matches!(cell, 0xa1..=0xfe),
            0xa2 => matches!(
                cell,
                0xa1..=0xae | 0xba..=0xc1 | 0xca..=0xd0 | 0xdc..=0xea | 0xf2..=0xf9 | 0xfe
            ),
            0xa3 => matches!(cell, 0xb0..=0xb9 | 0xc1..=0xda | 0xe1..=0xfa),
            0xa4 => matches!(cell, 0xa1..=0xf3),
            0xa5 => matches!(cell, 0xa1..=0xf6),
            0xa6 => matches!(cell, 0xa1..=0xb8 | 0xc1..=0xd8),
            0xa7 => matches!(cell, 0xa1..=0xc1 | 0xd1..=0xf1),
            0xa8 => matches!(cell, 0xa1..=0xc0),
            0xcf => matches!(cell, 0xa1..=0xd3),
            0xf4 => matches!(cell, 0xa1..=0xa6),
            _ => false,
        }
    }

    /// JIS X 0212 の割り当て(基準の容器の glibc を全部のバイトで測った)。
    fn jisx0212(row: u8, cell: u8) -> bool {
        match row {
            0xa2 => matches!(cell, 0xaf..=0xb9 | 0xc2..=0xc4 | 0xeb..=0xf1),
            0xa6 => matches!(cell, 0xe1..=0xe5 | 0xe7 | 0xe9..=0xea | 0xec | 0xf1..=0xfc),
            0xa7 => matches!(cell, 0xc2..=0xce | 0xf2..=0xfe),
            0xa9 => matches!(
                cell,
                0xa1..=0xa2 | 0xa4 | 0xa6 | 0xa8..=0xa9 | 0xab..=0xad | 0xaf..=0xb0 | 0xc1..=0xd0
            ),
            0xaa => matches!(cell, 0xa1..=0xb8 | 0xba..=0xf7),
            0xab => matches!(cell, 0xa1..=0xbb | 0xbd..=0xc3 | 0xc5..=0xf7),
            0xb0..=0xec => matches!(cell, 0xa1..=0xfe),
            0xed => matches!(cell, 0xa1..=0xe3),
            _ => false,
        }
    }

    /// ISO-8859 系の割り当ての無いバイト(基準の容器で 15 種を測った。ほかの番号には無い)。
    pub fn iso8859_hole(number: u8, byte: u8) -> bool {
        match number {
            3 => matches!(byte, 0xa5 | 0xae | 0xbe | 0xc3 | 0xd0 | 0xe3 | 0xf0),
            6 => matches!(
                byte,
                0xa1..=0xa3 | 0xa5..=0xab | 0xae..=0xba | 0xbc..=0xbe | 0xc0 | 0xdb..=0xdf | 0xf3..=0xff
            ),
            7 => matches!(byte, 0xae | 0xd2 | 0xff),
            8 => matches!(byte, 0xa1 | 0xbf..=0xde | 0xfb | 0xfc | 0xff),
            11 => matches!(byte, 0xdb..=0xde | 0xfc..=0xff),
            _ => false,
        }
    }
}

#[cfg(test)]
mod tests {
    #[cfg(not(target_os = "macos"))]
    use super::super::locale::{data_with, valid_data};
    use super::*;
    #[cfg(not(target_os = "macos"))]
    use std::os::unix::ffi::OsStrExt;

    fn env(pairs: &[(&str, &[u8])]) -> impl Fn(&[u8]) -> Option<Vec<u8>> {
        let pairs: Vec<(Vec<u8>, Vec<u8>)> = pairs
            .iter()
            .map(|(name, value)| (name.as_bytes().to_vec(), value.to_vec()))
            .collect();
        move |name: &[u8]| {
            pairs
                .iter()
                .find(|(key, _)| key == name)
                .map(|(_, value)| value.clone())
        }
    }

    /// `choose` は glibc の側だけが使う。Mac の選び方は `mac_codesets_are_chosen_like_the_measured_bash`。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_locale_is_chosen_like_bash() {
        // `UTF-8` は、`LC_CTYPE` だけが入っている名前。
        let mut installed = |category: &str, name: &[u8]| {
            matches!(name, b"C" | b"POSIX" | b"ja" | b"en")
                || (name == b"UTF-8" && category == "LC_CTYPE")
        };
        type Case<'a> = (&'a [(&'a str, &'a [u8])], &'a [u8]);
        let cases: &[Case] = &[
            (&[], b"C"),
            (&[("LC_ALL", b"")], b"C"),
            (&[("LANG", b"ja")], b"ja"),
            (&[("LC_CTYPE", b"ja")], b"ja"),
            (
                &[("LC_ALL", b"en"), ("LC_CTYPE", b"ja"), ("LANG", b"ja")],
                b"en",
            ),
            // 入っていない LC_ALL は、ほかの変数を見ない。
            (
                &[("LC_ALL", b"bad"), ("LC_CTYPE", b"ja"), ("LANG", b"ja")],
                b"C",
            ),
            // LC_CTYPE だけが入っている名前の LC_ALL は、LC_CTYPE の変数が無いときだけ、LC_CTYPE に使う。
            (&[("LC_ALL", b"UTF-8"), ("LANG", b"ja")], b"UTF-8"),
            (&[("LC_ALL", b"UTF-8"), ("LC_CTYPE", b"")], b"C"),
            (&[("LC_ALL", b"UTF-8"), ("LC_CTYPE", b"ja")], b"C"),
            // 空の LC_ALL は、無いのと同じ。
            (
                &[("LC_ALL", b""), ("LC_CTYPE", b"en"), ("LANG", b"ja")],
                b"en",
            ),
            // 「最初の空でない値」ではない: 入っていない LC_CTYPE では LANG を使う。
            (&[("LC_CTYPE", b"bad"), ("LANG", b"ja")], b"ja"),
            (&[("LC_CTYPE", b"UTF-8"), ("LANG", b"ja")], b"UTF-8"),
            (&[("LC_CTYPE", b"UTF-8")], b"UTF-8"),
            (&[("LANG", b"UTF-8")], b"C"),
            // LANG が無ければ、1 つの種類でも入っていないと全部が C になる。
            (&[("LC_CTYPE", b"ja"), ("LC_TIME", b"bad")], b"C"),
            (
                &[("LC_CTYPE", b"ja"), ("LC_TIME", b"bad"), ("LANG", b"en")],
                b"ja",
            ),
            (&[("LC_CTYPE", b"ja"), ("LANG", b"bad")], b"C"),
            (&[("LC_CTYPE", b"POSIX"), ("LANG", b"ja")], b"POSIX"),
        ];
        for (pairs, want) in cases {
            let got = choose(&env(pairs), &mut installed);
            assert_eq!(got, *want, "{pairs:?}");
        }
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn a_name_for_every_category_is_split_like_glibc() {
        let mut installed = |_: &str, name: &[u8]| matches!(name, b"C" | b"ja" | b"en");
        let joined = |skip: &str| {
            CATEGORIES
                .iter()
                .filter(|category| **category != skip)
                .map(|category| {
                    format!(
                        "{category}={}",
                        if *category == "LC_CTYPE" { "ja" } else { "en" }
                    )
                })
                .collect::<Vec<_>>()
                .join(";")
                .into_bytes()
        };
        let mut decide = |key: &str, value: &[u8]| choose(&env(&[(key, value)]), &mut installed);
        assert_eq!(decide("LC_ALL", &joined("")), b"ja");
        assert_eq!(decide("LANG", &joined("")), b"ja");
        // 1 つの変数の値としては使えない。種類が足りない物と、知らない種類のある物も使えない。
        assert_eq!(decide("LC_CTYPE", &joined("")), b"C");
        assert_eq!(decide("LC_ALL", &joined("LC_PAPER")), b"C");
        assert_eq!(
            decide("LC_ALL", &[&joined("")[..], b";LC_X=C"].concat()),
            b"C"
        );
        assert_eq!(decide("LC_ALL", b"ja;en"), b"C");
    }

    #[test]
    fn codeset_names_are_the_fixed_list() {
        let mac = cfg!(target_os = "macos");
        let (prefix, ascii) = if mac {
            ("ISO8859-", "US-ASCII")
        } else {
            ("ISO-8859-", "ANSI_X3.4-1968")
        };
        let from = |name: &str| BashCodeset::from_name(name.as_bytes());
        assert_eq!(from("UTF-8"), Some(BashCodeset::Utf8));
        // EUC-JP は、Linux だけで動かす。
        assert_eq!(from("EUC-JP"), (!mac).then_some(BashCodeset::EucJp));
        assert_eq!(from("eucJP"), None);
        assert_eq!(from(ascii), Some(BashCodeset::Ascii));
        for number in 0..=20u8 {
            let want = matches!(number, 1..=11 | 13..=16).then_some(BashCodeset::Iso8859(number));
            assert_eq!(from(&format!("{prefix}{number}")), want);
        }
        for name in [
            "utf-8",
            "UTF8",
            "euc-jp",
            "GBK",
            "GB18030",
            "SHIFT_JIS",
            "EUC-KR",
            "KOI8-R",
            "CP1251",
            "TCVN5712-1",
            "TIS-620",
        ] {
            assert_eq!(from(name), None, "{name}");
        }
        assert_eq!(from(&format!("{prefix}01")), None);
        assert_eq!(from(&format!("{prefix}+1")), None);
        assert_eq!(from(&format!("{prefix}1 ")), None);
        // 名前が決まらないときは、Mac だけが ASCII にする。
        assert_eq!(from(""), mac.then_some(BashCodeset::Ascii));
        assert_eq!(BashCodeset::Utf8.shared(), Codeset::Utf8);
        assert_eq!(BashCodeset::Ascii.shared(), Codeset::Ascii);
        assert_eq!(
            BashCodeset::EucJp.shared(),
            Codeset::Other(b"EUC-JP".to_vec())
        );
        assert_eq!(BashCodeset::Iso8859(15).name(), "ISO-8859-15");
    }

    /// Mac の実測の表(2026-12-27。組んだ bash 5.2.21。151 行)の全部の行で、選ぶ文字コードを照らす。1 字が 1 行で、
    /// `U` は UTF-8、`1` は 1 バイトの文字コード、`E` は eucJP、`S` は SJIS。`E` と `S` は止まる。
    #[test]
    fn mac_codesets_are_chosen_like_the_measured_bash() {
        // `UTF-8` は、`LC_CTYPE` だけが入っている名前。
        let codeset_of = |name: &[u8]| {
            Some(match name {
                b"C" => "US-ASCII",
                b"UTF-8" | b"C.UTF-8" | b"en_US" | b"ja_JP" | b"en_US.UTF-8" | b"ja_JP.UTF-8" => {
                    "UTF-8"
                }
                b"en_US.ISO8859-1" => "ISO8859-1",
                b"ja_JP.eucJP" => "eucJP",
                b"ja_JP.SJIS" => "SJIS",
                _ => return None,
            })
        };
        let check = |pairs: &[(&str, &str)], want: char| {
            let pairs: Vec<(&str, &[u8])> = pairs
                .iter()
                .map(|(name, value)| (*name, value.as_bytes()))
                .collect();
            let mut installed = |mask: MacMask, name: &[u8]| {
                codeset_of(name).is_some() && (mask == MacMask::Ctype || name != b"UTF-8")
            };
            let open = |name: &[u8]| Some(((), codeset_of(name)?.as_bytes().to_vec()));
            let got = mac_decide(&env(&pairs), &mut installed, &open).map(|(codeset, ())| codeset);
            let stop = |name: &str| {
                Err(UnsupportedCodeset {
                    name: name.as_bytes().to_vec(),
                    unusable: false,
                })
            };
            let same = match want {
                'U' => got == Ok(BashCodeset::Utf8),
                '1' => matches!(got, Ok(BashCodeset::Ascii | BashCodeset::Iso8859(1))),
                'E' => got == stop("eucJP"),
                _ => got == stop("SJIS"),
            };
            assert!(same, "{pairs:?}: 期待 {want}・実際 {got:?}");
        };
        check(&[], 'U');
        let mut count = 1;
        let values = "|C|POSIX|UTF-8|C.UTF-8|C.utf8|en_US|ja_JP|en_US.UTF-8|ja_JP.UTF-8|xx_YY|xx_YY.UTF-8|\
            ja_JP.eucJP|en_US.ISO8859-1|ja_JP.SJIS";
        for (variable, wants) in [
            ("LANG", "U11UUUUUUUUUE1S"),
            ("LC_CTYPE", "U11UUUUUUUUUE1S"),
            ("LC_ALL", "U11UUUUUUUUUE1S"),
            ("LC_TIME", "UUUUUUUUUUUUUUU"),
        ] {
            assert_eq!(values.split('|').count(), wants.len());
            for (value, want) in values.split('|').zip(wants.chars()) {
                check(&[(variable, value)], want);
                count += 1;
            }
        }
        // 2 つの変数の組。行は 1 つ目の値、列は 2 つ目の値。
        let rows = [
            "C",
            "C.utf8",
            "xx_YY",
            "UTF-8",
            "en_US.UTF-8",
            "ja_JP.eucJP",
        ];
        let columns = ["C", "xx_YY", "UTF-8", "en_US.UTF-8", "ja_JP.eucJP"];
        for (first, second, wants) in [
            (
                "LC_ALL",
                "LANG",
                ["11111", "UUUUU", "UUUUU", "UUUUU", "UUUUU", "EEEEE"],
            ),
            (
                "LC_CTYPE",
                "LANG",
                ["11111", "1UUUE", "1UUUE", "UUUUU", "UUUUU", "EEEEE"],
            ),
            (
                "LC_ALL",
                "LC_CTYPE",
                ["11111", "UUUUU", "UUUUU", "UUUUU", "UUUUU", "EEEEE"],
            ),
        ] {
            for (row, wants) in rows.iter().zip(wants) {
                for (column, want) in columns.iter().zip(wants.chars()) {
                    check(&[(first, row), (second, column)], want);
                    count += 1;
                }
            }
        }
        assert_eq!(count, 151);
        // `en_US.UTF-8` も開けない機械では、その名前を出して止まる。
        let none = mac_decide(&env(&[]), &mut |_, _| false, &|_| None::<((), Vec<u8>)>);
        assert_eq!(none.unwrap_err().name, b"en_US.UTF-8");
    }

    /// 本物の地域設定で決める。`en_US`・`ja_JP` は、`nl_langinfo` が空を返しても UTF-8 と分かる。
    #[cfg(target_os = "macos")]
    #[test]
    fn mac_codesets_are_read_from_the_installed_locales() {
        for (row, want) in [
            ("X=", BashCodeset::Utf8),
            ("LANG=en_US", BashCodeset::Utf8),
            ("LC_ALL=ja_JP", BashCodeset::Utf8),
            ("LC_ALL=C", BashCodeset::Ascii),
            ("LC_ALL=xx_YY", BashCodeset::Utf8),
            ("LC_ALL=en_US", BashCodeset::Utf8),
            ("LC_ALL=la_LN.ISO8859-1", BashCodeset::Iso8859(1)),
            ("LC_CTYPE=UTF-8", BashCodeset::Utf8),
            ("LC_CTYPE=C.utf8 LANG=C", BashCodeset::Ascii),
            ("LANG=POSIX", BashCodeset::Ascii),
            ("LANG=xx_YY", BashCodeset::Utf8),
            ("LANG=ja_JP", BashCodeset::Utf8),
        ] {
            let pairs: Vec<(&str, &[u8])> = row
                .split(' ')
                .filter_map(|pair| pair.split_once('='))
                .map(|(name, value)| (name, value.as_bytes()))
                .collect();
            let text = BashText::from_env(&env(&pairs)).unwrap();
            assert_eq!(text.codeset(), want, "{row}");
        }
        // 小文字の名前は、大文字と小文字を区別しない置き場でだけ見つかる。見つかれば UTF-8。
        for (variable, value, found) in [
            ("LC_ALL", "en_us.utf-8", mac_all_installed(b"en_us.utf-8")),
            (
                "LANG",
                "ja_JP.utf-8",
                Locale::open(b"ja_JP.utf-8").is_some(),
            ),
        ] {
            println!("{variable}={value}: 見つかる {found}");
            if found {
                let text = BashText::from_env(&env(&[(variable, value.as_bytes())])).unwrap();
                assert_eq!(text.codeset(), BashCodeset::Utf8, "{variable}={value}");
            }
        }
    }

    /// Mac で、入っていない `LC_CTYPE` の後に `LANG` の eucJP が選ばれる形も止まる。旧版はこの形では最後まで進むが、止めると
    /// 決めた(2026-12-27)。
    #[test]
    fn mac_eucjp_from_lang_stops_when_lc_ctype_is_not_installed() {
        for ctype in ["C.utf8", "xx_YY"] {
            let pairs: [(&str, &[u8]); 2] =
                [("LC_CTYPE", ctype.as_bytes()), ("LANG", b"ja_JP.eucJP")];
            let mut installed = |_: MacMask, name: &[u8]| name == b"ja_JP.eucJP";
            let open = |name: &[u8]| (name == b"ja_JP.eucJP").then(|| ((), b"eucJP".to_vec()));
            let stopped = mac_decide(&env(&pairs), &mut installed, &open).unwrap_err();
            assert_eq!(
                stopped.message(),
                "ERROR [codeset] この地域設定の文字コード 'eucJP' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)",
                "{ctype}"
            );
        }
        // 呼ぶ側は、この文を出して 20 で終わる(`review_agent` の `unsupported_codeset_stops_with_20_before_the_log`)。
        assert_eq!(STOP_EXIT, 20);
    }

    #[test]
    fn the_stop_message_shows_only_printable_ascii() {
        let message = |name: &[u8]| {
            UnsupportedCodeset {
                name: name.to_vec(),
                unusable: false,
            }
            .message()
        };
        assert_eq!(
            message(b"GBK"),
            "ERROR [codeset] この地域設定の文字コード 'GBK' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)"
        );
        assert!(message(b"A\x1b[2J\n\xe3\x81\x82~ \x7f").contains(" 'A?[2J????~ ?' "));
        assert!(message(&[b'x'; 64]).contains(&format!("'{}'", "x".repeat(64))));
        assert!(message(&[b'x'; 65]).contains(&format!("'{}'", "x".repeat(64))));
        // 名前が空のときは、空の名前を出さず、理由ごとの文にする。
        assert_eq!(
            message(b""),
            "ERROR [codeset] この地域設定のデータには文字コードの名前が無いので動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)"
        );
        let unusable = UnsupportedCodeset {
            name: Vec::new(),
            unusable: true,
        };
        assert_eq!(
            unusable.message(),
            "ERROR [codeset] 地域設定のデータが壊れているか、この機械の glibc に合わないので動かない。機械に合う地域設定を /usr/lib/locale に入れて LOCPATH を外すか、LC_ALL=C を付けて実行する"
        );
        assert_eq!(STOP_EXIT, 20);
    }

    /// 地域設定のデータのファイル(名前の表の 14 番に文字コードの名前を置いた物)を読んで決める。
    /// 標準の置き場に保管庫だけがある機械(centos:7 の形)。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_item_count_is_read_from_the_archive() {
        let root = std::env::temp_dir().join(format!("r4x4-archive-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        // 1 つ目の記録は使われていない(refs が 0)。2 つ目は LC_TIME だけが壊れている。
        let mut head = vec![0u32; 14];
        (head[0], head[8], head[9]) = (0xde02_0109, 56, 3);
        let mut table = vec![0u32; 27 * 3];
        let mut body = Vec::new();
        let start = (56 + 108 * 3) as u32;
        for record in 0..3 {
            table[record * 27] = u32::from(record != 0);
            for (index, category) in CATEGORIES.iter().enumerate() {
                let number = if index < 6 { index } else { index + 1 };
                let mut data = valid_data(category, b"UTF-8");
                if *category == "LC_TIME" {
                    data = data_with(category, b"UTF-8", [170, 110, 111][record]);
                }
                table[record * 27 + 1 + number * 2] = start + body.len() as u32;
                table[record * 27 + 2 + number * 2] = data.len() as u32;
                body.extend_from_slice(&data);
            }
        }
        let bytes = |words: &[u32]| {
            words
                .iter()
                .flat_map(|w| w.to_ne_bytes())
                .collect::<Vec<_>>()
        };
        let archive = [bytes(&head), bytes(&table), body].concat();
        std::fs::write(root.join("locale-archive"), &archive).unwrap();
        let counts: Vec<_> = CATEGORIES
            .iter()
            .map(|category| (standard_count(category, &root), data_items(category)))
            .collect();
        std::fs::write(root.join("locale-archive"), &archive[..100]).unwrap();
        let cut = standard_count("LC_TIME", &root);
        std::fs::remove_dir_all(&root).unwrap();
        for (category, (got, known)) in CATEGORIES.iter().zip(counts) {
            let known = known.map(|(items, _)| items);
            let want = if *category == "LC_TIME" {
                Some(111)
            } else {
                known
            };
            assert_eq!(got, want, "{category}");
        }
        assert_eq!(cut, None);
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_codeset_name_comes_from_the_locale_data() {
        let root = std::env::temp_dir().join(format!("r4x4-bash-text-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        let write = |name: &str, codeset: &[u8]| {
            let dir = root.join(name);
            std::fs::create_dir(&dir).unwrap();
            for category in CATEGORIES {
                let data = valid_data(category, codeset);
                std::fs::write(dir.join(category), data).unwrap();
            }
        };
        write("xx_AA", b"EUC-JP");
        write("xx_BB", b"GB\x1b[2JK\n");
        write("xx_CC", b"");
        write("xx_DD.eucjp", b"EUC-JP");
        write("xx_EE", b"GBK");
        write("xx_FF", b"EUC-JP");
        std::fs::write(root.join("xx_FF/LC_TIME"), b"").unwrap();
        write("xx_GG", b"EUC-JP");
        std::fs::remove_file(root.join("xx_GG/LC_TIME")).unwrap();
        // 別の版の glibc の LC_TIME: 111 項目(2.17)と、159 より多い項目。110 項目では、文字コードの項目が無い。
        for (name, count) in [("xx_HH", 111), ("xx_II", 170), ("xx_JJ", 110)] {
            write(name, b"EUC-JP");
            let data = data_with("LC_TIME", b"EUC-JP", count);
            std::fs::write(root.join(name).join("LC_TIME"), data).unwrap();
        }
        // LC_CTYPE は 86 項目より少なければ使えない。
        for (name, count) in [("xx_KK", 85), ("xx_LL", 86), ("xx_MM", 87)] {
            write(name, b"EUC-JP");
            let data = data_with("LC_CTYPE", b"EUC-JP", count);
            std::fs::write(root.join(name).join("LC_CTYPE"), data).unwrap();
        }
        let decide_with = |standard: &Path, pairs: &[(&str, &[u8])]| {
            let mut all = vec![("LOCPATH", root.as_os_str().as_bytes())];
            all.extend_from_slice(pairs);
            BashText::from_env_with(&env(&all), standard, &[]).map(|text| text.codeset())
        };
        // フォルダは標準の置き場にある物とする(項目の数を見ない)。
        let decide = |pairs: &[(&str, &[u8])]| decide_with(&root, pairs);
        // LOCPATH のデータは、標準の置き場(下の 4 つ)の項目の数と比べる。
        let base = root.join("standard");
        let place = |name: &str, folder: &str, count: u32| {
            let dir = base.join(name).join(folder);
            std::fs::create_dir_all(&dir).unwrap();
            let data = data_with("LC_TIME", b"UTF-8", count);
            std::fs::write(dir.join("LC_TIME"), data).unwrap();
        };
        place("old", "C.utf8", 111);
        // 前の候補の壊れたデータ(文字コードの項目が無い)は飛ばす。C.UTF-8 は、ほかのフォルダより先。
        place("new", "C.utf8", 110);
        place("new", "C.UTF-8", 170);
        place("new", "AA", 111);
        // ほかのフォルダは名前の順。
        place("other", "b", 111);
        place("other", "a", 170);
        let mut versions = Vec::new();
        for (standard, wanted) in [
            ("old", Some(111)),
            ("new", Some(170)),
            ("other", Some(170)),
            // 基準も glibc の実体も無ければ、数を比べない(別の関数で知らせる)。
            ("none", None),
        ] {
            for (name, count) in [("xx_AA", 159), ("xx_HH", 111), ("xx_II", 170)] {
                for key in ["LC_ALL", "LANG"] {
                    let got = decide_with(&base.join(standard), &[(key, name.as_bytes())]);
                    let usable = wanted.is_none_or(|wanted| wanted == count);
                    versions.push((standard, name, key, got, usable));
                }
            }
        }
        for (name, usable) in [("xx_KK", false), ("xx_LL", true), ("xx_MM", true)] {
            for key in ["LC_ALL", "LANG"] {
                let got = decide_with(&base.join("none"), &[(key, name.as_bytes())]);
                versions.push(("none", name, key, got, usable));
            }
        }
        let results = [
            decide(&[]),
            decide(&[("LC_ALL", b"xx_AA")]),
            decide(&[("LC_ALL", b"xx_none")]),
            decide(&[("LC_CTYPE", b"xx_none"), ("LANG", b"xx_AA")]),
            decide(&[("LC_ALL", b"POSIX"), ("LANG", b"xx_BB")]),
            decide(&[("LC_CTYPE", b"xx_BB"), ("LANG", b"xx_AA")]),
            decide(&[("LC_CTYPE", b"xx_BB"), ("LC_TIME", b"xx_none")]),
            decide(&[("LANG", b"xx_CC")]),
            // 文字コードの付かないフォルダは、データの文字コードが頼まれた物と同じときだけ使う。
            decide(&[("LC_ALL", b"xx_AA.eucJP")]),
            decide(&[("LC_ALL", b"xx_AA.EUC-JP@mod")]),
            decide(&[("LC_ALL", b"xx_AA.UTF-8")]),
            decide(&[("LC_ALL", b"xx_DD.EUC-JP")]),
            decide(&[("LC_ALL", b"xx_DD")]),
            // 知らない別名: 動かす文字コードのデータなら C、動かさない文字コードのデータなら止まる。
            decide(&[("LC_ALL", b"xx_AA.foo")]),
            decide(&[("LC_ALL", b"xx_EE.CP936")]),
            decide(&[("LC_ALL", b"xx_EE.foo")]),
            decide(&[("LC_ALL", b"xx_EE.UTF-8")]),
            // LC_CTYPE のほかの種類だけが決められないときも、結果が変わりうるなら止まる。
            decide(&[("LC_CTYPE", b"xx_AA"), ("LC_TIME", b"xx_EE.foo")]),
            decide(&[("LC_CTYPE", b"xx_AA"), ("LANG", b"xx_EE.foo")]),
            decide(&[("LC_CTYPE", b"xx_AA"), ("LANG", b"xx_EE.gbk")]),
            decide(&[("LC_ALL", b"xx_FF")]),
            decide(&[
                ("LC_ALL", b"xx_AA"),
                ("LANG", b"xx_EE.foo"),
                ("LC_TIME", b"xx_FF"),
            ]),
            decide(&[("LC_TIME", b"xx_FF"), ("LC_CTYPE", b"xx_none")]),
            // 使わない値の壊れでは止まらない。使う値は、文字コードが違っていても止まる。
            decide(&[("LC_CTYPE", b"xx_FF")]),
            decide(&[("LANG", b"xx_FF"), ("LC_CTYPE", b"xx_AA")]),
            decide(&[("LC_TIME", b"xx_FF.UTF-8"), ("LC_CTYPE", b"xx_AA")]),
            decide(&[("LC_ALL", b"C"), ("LANG", b"xx_FF")]),
            // `LC_ALL` の一部の種類だけが使えないときは、`LC_CTYPE` が未設定なら、それだけが同じ名前になる。
            decide(&[("LC_ALL", b"xx_GG")]),
            decide(&[("LC_ALL", b"xx_GG"), ("LANG", b"C")]),
            decide(&[("LC_ALL", b"xx_GG"), ("LC_CTYPE", b"")]),
            decide(&[("LC_ALL", b"xx_GG"), ("LC_CTYPE", b"xx_AA")]),
            decide(&[("LANG", b"xx_GG")]),
            decide(&[("LC_ALL", b"xx_HH")]),
            decide(&[("LC_ALL", b"xx_II.EUC-JP")]),
            decide(&[("LC_ALL", b"xx_JJ")]),
        ];
        std::fs::remove_dir_all(&root).unwrap();
        let stop = |name: &[u8]| {
            Err(UnsupportedCodeset {
                name: name.to_vec(),
                unusable: false,
            })
        };
        let unusable = || {
            Err(UnsupportedCodeset {
                name: Vec::new(),
                unusable: true,
            })
        };
        for (standard, name, key, got, usable) in versions {
            let want = if usable {
                Ok(BashCodeset::EucJp)
            } else {
                unusable()
            };
            assert_eq!(got, want, "{standard} {name} {key}");
        }
        assert_eq!(
            results,
            [
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                stop(b"GB\x1b[2JK\n"),
                Ok(BashCodeset::Ascii),
                // 名前だけが空のデータは、壊れているのとは別の文で止まる。
                stop(b""),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::Ascii),
                stop(b"GBK"),
                stop(b"GBK"),
                Ok(BashCodeset::Ascii),
                stop(b"GBK"),
                stop(b"GBK"),
                Ok(BashCodeset::EucJp),
                unusable(),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                unusable(),
                unusable(),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::Ascii),
                Ok(BashCodeset::EucJp),
                Ok(BashCodeset::EucJp),
                unusable(),
            ]
        );
        let Err(stopped) = &results[5] else {
            panic!("止まらない");
        };
        assert!(stopped.message().contains(" 'GB?[2JK?' "));
    }

    #[cfg(not(target_os = "macos"))]
    const BANNER: &str =
        "\0GNU C Library (Ubuntu GLIBC 2.39-0ubuntu8.4) stable release version 2.39.\nCopyright";

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_library_version_is_read_only_from_a_whole_line() {
        let read = |text: &str| library_version(text.as_bytes());
        for (text, want) in [
            (BANNER, Some((2, 39))),
            (
                "GNU C Library (GNU libc) stable release version 2.17, by Roland McGrath et al.\n",
                Some((2, 17)),
            ),
            (
                "GNU C Library (x) stable release version 2.26.",
                Some((2, 26)),
            ),
            (
                "GNU C Library (x) development release version 2.26.9000.\n",
                None,
            ),
            ("GNU C Library (x) stable release version 2.39", None),
            ("GNU C Library (x) stable release version 2.", None),
            ("GNU C Library (x) stable release version 2", None),
            ("GNU C Library (x) stable release version ", None),
            ("GNU C Library (x) stable release version 2.x.", None),
            ("GNU C Library (x) stable release version .39.", None),
            (
                "GNU C Library (x) stable release version 2.99999999999.",
                None,
            ),
            ("GNU C Library (x)\n stable release version 2.39.", None),
            ("GNU C Library (x)\0 stable release version 2.39.", None),
            ("GNU C Library (", None),
            ("musl libc (x86_64)\nVersion 1.2.5\n", None),
            ("", None),
        ] {
            assert_eq!(read(text), want, "{text:?}");
        }
        // どこで切れても落ちない。
        for end in 0..BANNER.len() {
            let whole = end > BANNER.find("2.39.").unwrap() + 4;
            assert_eq!(
                library_version(&BANNER.as_bytes()[..end]).is_some(),
                whole,
                "{end}"
            );
        }
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_glibc_version_decides_without_a_standard_locale() {
        let root = std::env::temp_dir().join(format!("r4x4-machine-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        for (name, count) in [("xx_NEW", 159), ("xx_OLD", 111)] {
            let dir = root.join("data").join(name);
            std::fs::create_dir_all(&dir).unwrap();
            for category in CATEGORIES {
                let data = match category {
                    "LC_TIME" => data_with(category, b"EUC-JP", count),
                    _ => valid_data(category, b"EUC-JP"),
                };
                std::fs::write(dir.join(category), data).unwrap();
            }
        }
        // 基準の在る置き場。
        let place = root.join("standard/C.utf8");
        std::fs::create_dir_all(&place).unwrap();
        std::fs::write(place.join("LC_TIME"), data_with("LC_TIME", b"UTF-8", 159)).unwrap();

        let at = |name: &str| root.join(name);
        let banner = |version: &str| BANNER.replace("version 2.39", &format!("version {version}"));
        for (name, version) in [("new", "2.39"), ("same", "2.39"), ("first", "2.27")] {
            std::fs::write(at(name), banner(version)).unwrap();
        }
        for (name, version) in [("old", "2.17"), ("last", "2.26"), ("three", "3.1")] {
            std::fs::write(at(name), banner(version)).unwrap();
        }
        std::fs::write(at("broken"), b"\x7fELF\0\0").unwrap();
        std::fs::write(at("cut"), &BANNER.as_bytes()[..BANNER.len() - 13]).unwrap();
        std::fs::write(at("empty"), b"").unwrap();
        // 版の文字列は先頭にあるが、上限を 1 バイト超える物と、ちょうど上限の物。
        for (name, size) in [("large", LIBRARY_LIMIT + 1), ("limit", LIBRARY_LIMIT)] {
            std::fs::write(at(name), BANNER).unwrap();
            let file = std::fs::File::options().write(true).open(at(name)).unwrap();
            file.set_len(size as u64).unwrap();
        }
        std::fs::create_dir(at("folder")).unwrap();
        let made = std::process::Command::new("mkfifo")
            .arg(at("fifo"))
            .status();
        assert!(made.unwrap().success());
        let link = |to: &str, name: &str| std::os::unix::fs::symlink(to, at(name)).unwrap();
        link("new", "link");
        link("fifo", "to_fifo");
        link("none", "dangling");
        link("loop", "loop");

        let decide = |standard: &str, libraries: &[&str], name: &str, key: &str| {
            let paths: Vec<PathBuf> = libraries.iter().map(|name| at(name)).collect();
            let paths: Vec<&Path> = paths.iter().map(PathBuf::as_path).collect();
            let data = at("data");
            BashText::from_env_with(
                &env(&[
                    ("LOCPATH", data.as_os_str().as_bytes()),
                    (key, name.as_bytes()),
                ]),
                &at(standard),
                &paths,
            )
        };
        let japanese: &[u8] = "読む".as_bytes();
        let ascii: &[u8] = b"mycli --ro\n\t{prompt}\x7f";
        let mut results = Vec::new();
        for (libraries, count) in [
            // 版を読める。
            (&["new"][..], Some(159)),
            (&["first"], Some(159)),
            (&["old"], Some(111)),
            (&["last"], Some(111)),
            (&["none", "new", "same", "link", "dangling"], Some(159)),
            (&["new/libc.so.6", "old"], Some(111)),
            (&["limit"], Some(159)),
            // 版を読めない。
            (&[], None),
            (&["none", "dangling"], None),
            (&["broken"], None),
            (&["cut"], None),
            (&["empty"], None),
            (&["large"], None),
            (&["folder"], None),
            (&["fifo"], None),
            (&["to_fifo"], None),
            (&["loop"], None),
            (&["/dev/null"], None),
            (&["/dev/zero"], None),
            (&["three"], None),
            // 食い違う(項目の数が同じ版でも)。
            (&["new", "old"], None),
            (&["link", "none", "old"], None),
            (&["new", "first"], None),
            // 在るのに読めない候補は、飛ばさない。
            (&["new", "broken"], None),
            (&["large", "new"], None),
        ] {
            for (name, items) in [("xx_NEW", 159), ("xx_OLD", 111)] {
                for key in ["LC_ALL", "LANG", "LC_TIME"] {
                    let got = decide("nowhere", libraries, name, key);
                    let asked = got.as_ref().ok().map(|text| {
                        (
                            text.unverified_message(&[]),
                            text.unverified_message(&[ascii, b""]),
                            text.unverified_message(&[ascii, japanese]),
                            text.unverified_message(&[b"\xe3"]),
                        )
                    });
                    let want = match count {
                        // 合わないと分かれば、一覧を見ずに止まる。
                        Some(count) if count != items => None,
                        Some(_) => Some((None, None, None, None)),
                        None => Some((None, None, Some(UNVERIFIED), Some(UNVERIFIED))),
                    };
                    let stopped = got.err().map(|stopped| stopped.unusable);
                    let label = format!("{libraries:?} {name} {key}");
                    results.push((label, (asked, stopped), want));
                }
            }
        }
        // 基準が在れば、版は見ない。`LOCPATH` の `LC_TIME` を使わないときも見ない。
        let known = decide("standard", &["old"], "xx_NEW", "LC_ALL").unwrap();
        let wrong = decide("standard", &["old"], "xx_OLD", "LC_ALL").is_err();
        let unused = decide("nowhere", &[], "xx_OLD", "LC_CTYPE").unwrap();
        let plain = decide("nowhere", &[], "C", "LC_ALL").unwrap();
        std::fs::remove_dir_all(&root).unwrap();
        for (label, (asked, stopped), want) in results {
            let name = want.is_none().then_some(true);
            assert_eq!((asked, stopped), (want, name), "{label}");
        }
        assert!(wrong);
        for text in [known, unused, plain] {
            assert_eq!(text.unverified_message(&[japanese]), None);
        }
    }

    /// `[[:print:]]` の代わり(試験の値だけ)。基準の容器の表は `wprint` にある。
    fn unicode(code: u32) -> bool {
        !matches!(code, 0x80..=0x9f | 0x2028 | 0x2029 | 0xd800..=0xdfff | 0x11_0000..)
    }

    fn words(list: &[&[u8]], status: u8) -> ReadWords {
        ReadWords {
            words: list.iter().map(|word| word.to_vec()).collect(),
            status,
        }
    }

    #[test]
    fn plain_values_are_read_the_same_in_every_codeset() {
        for codeset in [BashCodeset::Ascii, BashCodeset::Utf8, BashCodeset::EucJp] {
            let Some(text) = BashText::fixed_if_supported(codeset) else {
                continue;
            };
            assert_eq!(text.read_words(b""), words(&[], 0));
            assert_eq!(text.read_words(b" a\t b "), words(&[b"a", b"b"], 0));
            assert_eq!(text.read_words(b"a b\nc"), words(&[b"a", b"b"], 0));
            assert_eq!(text.read_words(b"\nfoo"), words(&[], 0));
            assert!(text.has_space(b"a\rb") && text.has_space(b"a\x0bb"));
            assert!(!text.has_space(b"") && !text.has_space(b"a\\b"));
            assert_eq!(text.count_characters(b"abc\n"), 4);
            assert_eq!(text.count_characters(b""), 0);
            let name = |value: &[u8]| text.printable_filename(value, &unicode);
            assert_eq!(name(b"/a b\\'c$"), b"/a b\\'c$");
            assert_eq!(
                name(b"\x07\x08\t\n\x0b\x0c\r\x1b\\'\x01\x7f$"),
                b"$'\\a\\b\\t\\n\\v\\f\\r\\E\\\\\\'\\001\\177$'"
            );
        }
    }

    #[test]
    fn utf8_values_follow_bash() {
        let text = BashText::fixed(BashCodeset::Utf8);
        // 切れた字の直後の改行は区切りにならず、次の行まで読む。切れた字で終わると終了値 1。
        assert_eq!(
            text.read_words(b"\xe3\n--ro\nx"),
            words(&[b"\xe3", b"--ro"], 0)
        );
        assert_eq!(text.read_words(b"--ro\xe3"), words(&[b"--ro\xe3"], 1));
        assert_eq!(
            text.read_words(b"foo \xe3 --rx"),
            words(&[b"foo", b"\xe3", b"--rx"], 0)
        );
        assert_eq!(
            text.read_words(b"\xe3\x81\xe3\nq"),
            words(&[b"\xe3\x81\xe3"], 0)
        );
        let name = |value: &[u8]| text.printable_filename(value, &unicode);
        assert_eq!(name("/あ".as_bytes()), "/あ".as_bytes());
        assert_eq!(
            name(b"/\xe3\x81\x82\xe3\x81"),
            b"$'/\xe3\x81\x82\\343\\201'"
        );
        assert_eq!(text.count_characters(b"\xe3\x81\x82\xe3\x81a"), 4);
        assert!(text.has_space("a\u{3000}b".as_bytes()));
        assert!(!text.has_space("a\u{3042}b".as_bytes()));
        // 直せない値は、全角の空白では当たらず、ASCII の空白では当たる。
        assert!(!text.has_space(b"\xe3\x80\x80\xff"));
        assert!(text.has_space(b"\xe3\x80\x80\xff "));
        assert!(text.has_space(b"\\\xe3\x80\x80"));
        assert!(text.has_space(b"\xe3\x80\x80\\"));
        assert!(!text.has_space(b"\xe3\x80\x80\\\xe3"));
    }

    #[test]
    fn control_bytes_after_a_cut_character_follow_bash() {
        // `01` と `7F` は bash の内部の印と同じ値。ふつうの所では残り、切れた字の直後では印として働く。
        let text = BashText::fixed(BashCodeset::Utf8);
        assert_eq!(
            text.read_words(b"\x01 a\x7fb \x7f \x01x"),
            words(&[b"\x01", b"a\x7fb", b"\x7f", b"\x01x"], 0)
        );
        assert_eq!(text.read_words(b"\xe3\x7f x"), words(&[b"\xe3", b"x"], 0));
        assert_eq!(
            text.read_words(b"\xe3\x01 --ro b"),
            words(&[b"\xe3\x01 --ro", b"b"], 0)
        );
        // ほかの所に `01` か `7F` があると、印が外れる。
        assert_eq!(
            text.read_words(b"\xe3\x01 --ro \x7f"),
            words(&[b"\xe3 --ro", b"\x7f"], 0)
        );
        assert_eq!(text.read_words(b"\xe3\x01"), words(&[b"\xe3\x01"], 0));
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn glibc_utf8_steps_are_fixed() {
        let text = BashText::fixed(BashCodeset::Utf8);
        let step = |bytes: &[u8]| {
            let step = text.step(bytes);
            (step.length, step.status)
        };
        for first in 0x80..=0xffu8 {
            let length = match first {
                0xc2..=0xdf => 2,
                0xe0..=0xef => 3,
                0xf0..=0xf7 => 4,
                0xf8..=0xfb => 5,
                0xfc..=0xfd => 6,
                _ => 0,
            };
            if length == 0 {
                assert_eq!(step(&[first]), (1, Status::Invalid), "{first:x}");
                continue;
            }
            // 続きの最大の値(E0・F0 などの長すぎる形に当たらない)。ED はサロゲートを避ける。
            let second = if first == 0xed { 0x9f } else { 0xbf };
            let mut value = vec![first, second, 0xbf, 0xbf, 0xbf, 0xbf];
            assert_eq!(step(&value), (length, Status::Valid), "{first:x}");
            for cut in 1..length {
                assert_eq!(
                    step(value.get(..cut).unwrap()),
                    (cut, Status::Incomplete),
                    "{first:x} {cut}"
                );
                let kept = std::mem::replace(&mut value[cut], b'\n');
                assert_eq!(step(&value), (cut + 1, Status::Invalid), "{first:x} {cut}");
                value[cut] = kept;
            }
        }
        for (value, length, status) in [
            (&b"\xe0\x9f\xbf"[..], 3, Status::Invalid),
            (b"\xe0\xa0\x80", 3, Status::Valid),
            (b"\xed\xa0\x80", 3, Status::Invalid),
            (b"\xed\xbf\xbf", 3, Status::Invalid),
            (b"\xf0\x8f\xbf\xbf", 4, Status::Invalid),
            (b"\xf0\x90\x80\x80", 4, Status::Valid),
            (b"\xf4\x90\x80\x80", 4, Status::Valid),
            (b"\xf8\x87\xbf\xbf\xbf", 5, Status::Invalid),
            (b"\xf8\x88\x80\x80\x80", 5, Status::Valid),
            (b"\xfc\x83\xbf\xbf\xbf\xbf", 6, Status::Invalid),
            (b"\xfc\x84\x80\x80\x80\x80", 6, Status::Valid),
        ] {
            assert_eq!(step(value), (length, status), "{value:x?}");
        }
        // 空白の全部。
        let spaces: Vec<u32> = (0..=0x10_ffffu32)
            .filter(|code| {
                char::from_u32(*code).is_some_and(|ch| text.has_space(ch.to_string().as_bytes()))
            })
            .collect();
        let want: Vec<u32> = [0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x20, 0x1680]
            .into_iter()
            .chain(0x2000..=0x2006)
            .chain(0x2008..=0x200a)
            .chain([0x2028, 0x2029, 0x205f, 0x3000])
            .collect();
        assert_eq!(spaces, want);
        assert_eq!(
            text.count_characters(b"\xf4\x90\x80\x80\xf7\xbf\xbf\xbf"),
            2
        );
        assert_eq!(text.count_characters(b"\xf8\x87\xbf\xbf\xbf"), 5);
        // 5 バイト以上の形と、U+10FFFF を超える字は、印字できない。
        assert_eq!(
            text.printable_filename(b"\xf4\x90\x80\x80", &unicode),
            b"$'\\364\\220\\200\\200'"
        );
        assert_eq!(
            text.read_words(b"foo \xf8\n--rx"),
            words(&[b"foo", b"\xf8", b"--rx"], 0)
        );
    }

    /// 期待の並び(`a1-ae ba` の形)に入っているか。
    #[cfg(not(target_os = "macos"))]
    fn listed(list: &str, byte: u8) -> bool {
        list.split_whitespace().any(|item| {
            let (first, last) = item.split_once('-').unwrap_or((item, item));
            let parse = |hex: &str| u8::from_str_radix(hex, 16).unwrap();
            (parse(first)..=parse(last)).contains(&byte)
        })
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn glibc_eucjp_steps_are_fixed() {
        // 基準の容器で測った結果の写し(行: 列)。
        const X0208: &[(&str, &str)] = &[
            ("a1 b0-ce d0-f3", "a1-fe"),
            ("a2", "a1-ae ba-c1 ca-d0 dc-ea f2-f9 fe"),
            ("a3", "b0-b9 c1-da e1-fa"),
            ("a4", "a1-f3"),
            ("a5", "a1-f6"),
            ("a6", "a1-b8 c1-d8"),
            ("a7", "a1-c1 d1-f1"),
            ("a8", "a1-c0"),
            ("cf", "a1-d3"),
            ("f4", "a1-a6"),
        ];
        const X0212: &[(&str, &str)] = &[
            ("a2", "af-b9 c2-c4 eb-f1"),
            ("a6", "e1-e5 e7 e9-ea ec f1-fc"),
            ("a7", "c2-ce f2-fe"),
            ("a9", "a1-a2 a4 a6 a8-a9 ab-ad af-b0 c1-d0"),
            ("aa", "a1-b8 ba-f7"),
            ("ab", "a1-bb bd-c3 c5-f7"),
            ("b0-ec", "a1-fe"),
            ("ed", "a1-e3"),
        ];
        let assigned = |table: &[(&str, &str)], row: u8, cell: u8| {
            table
                .iter()
                .any(|(rows, cells)| listed(rows, row) && listed(cells, cell))
        };
        let text = BashText::fixed(BashCodeset::EucJp);
        let step = |bytes: &[u8]| {
            let step = text.step(bytes);
            (step.length, step.status)
        };
        let status = |valid: bool| {
            if valid {
                Status::Valid
            } else {
                Status::Invalid
            }
        };
        for first in 0x80..=0xffu8 {
            let lead = listed("8e-8f a0-fe", first);
            assert_eq!(
                step(&[first]),
                (
                    1,
                    if lead {
                        Status::Incomplete
                    } else {
                        status(first != 0xff)
                    }
                )
            );
            for second in 0..=0xffu8 {
                let want = match first {
                    _ if !lead => (1, status(first != 0xff)),
                    0x8e => (2, status(listed("a1-df", second))),
                    0x8f if listed("a2-ed", second) => (2, Status::Incomplete),
                    0x8f => (2, Status::Invalid),
                    _ => (2, status(assigned(X0208, first, second))),
                };
                assert_eq!(step(&[first, second]), want, "{first:x} {second:x}");
                for third in 0..=0xffu8 {
                    if first == 0x8f && listed("a2-ed", second) {
                        assert_eq!(
                            step(&[first, second, third]),
                            (3, status(assigned(X0212, second, third))),
                            "8f {second:x} {third:x}"
                        );
                    }
                }
            }
        }
        // 空白は ASCII の 6 つと A1 A1 だけ。
        for first in 0x80..=0xffu8 {
            for second in 0x80..=0xffu8 {
                assert_eq!(
                    text.has_space(&[first, second]),
                    (first, second) == (0xa1, 0xa1)
                );
            }
        }
        // `\` をまたいで A1 A1 になるだけの値は当たらず、ほかに複数バイトの字があれば当たる。
        assert!(!text.has_space(b"\x85\xa1\\\\\xa1\x85\x81"));
        assert!(text.has_space(b"\x85\xa1\\\\\xa1\x85\x81\xa4\xa2"));
        assert_eq!(
            text.read_words(b"\xa4\n--ro"),
            words(&[b"\xa4", b"--ro"], 0)
        );
        assert_eq!(text.read_words(b"x\xa4"), words(&[b"x\xa4"], 1));
        assert_eq!(text.count_characters(b"\xa4\xa2\xe3\x81\x82"), 4);
        let name = |value: &[u8]| text.printable_filename(value, &unicode);
        assert_eq!(
            name(b"/\xa4\xa2\x8e\xb1\x8f\xb0\xa1"),
            b"/\xa4\xa2\x8e\xb1\x8f\xb0\xa1"
        );
        assert_eq!(name(b"\xa4\xa2\x85\xa9\xa1"), b"$'\xa4\xa2\\205\\251\\241'");
    }

    #[test]
    fn single_byte_codesets_read_one_byte_at_a_time() {
        for codeset in [BashCodeset::Ascii, BashCodeset::Iso8859(1)] {
            let text = BashText::fixed(codeset);
            assert_eq!(text.read_words(b"\xe3\n--ro"), words(&[b"\xe3"], 0));
            assert_eq!(text.read_words(b"--ro\xe3"), words(&[b"--ro\xe3"], 0));
            assert_eq!(text.count_characters(b"\xe3\x81\x82\xf0\x9f"), 5);
            assert!(!text.has_space(b"\xe3\x80\x81"));
        }
    }

    #[cfg(not(target_os = "macos"))]
    #[test]
    fn glibc_single_byte_names_are_fixed() {
        // 基準の容器で測った、`80`〜`9F` のほかに 8 進で出るバイト(番号ごと)。
        let holes = |number: u8| match number {
            3 => "a5 ae be c3 d0 e3 f0",
            6 => "a1-a3 a5-ab ae-ba bc-be c0 db-df f3-ff",
            7 => "ae d2 ff",
            8 => "a1 bf-de fb fc ff",
            11 => "db-de fc-ff",
            _ => "",
        };
        // 字のまま出るバイトの数(基準の容器の測定の数)。
        let shown = |number: u8| match number {
            3 => 89,
            6 => 51,
            7 => 93,
            8 => 60,
            11 => 88,
            _ => 96,
        };
        for number in (1..=16u8).filter(|number| *number != 12) {
            let text = BashText::fixed(BashCodeset::Iso8859(number));
            let mut count = 0;
            for byte in 0x80..=0xffu8 {
                let want = if byte < 0xa0 || listed(holes(number), byte) {
                    format!("$'q\\{byte:03o}z'").into_bytes()
                } else {
                    count += 1;
                    vec![b'q', byte, b'z']
                };
                assert_eq!(
                    text.printable_filename(&[b'q', byte, b'z'], &unicode),
                    want,
                    "{number} {byte:x}"
                );
                assert!(!text.has_space(&[byte]));
                assert_eq!(text.count_characters(&[byte]), 1);
            }
            assert_eq!(count, shown(number), "{number}");
        }
        let text = BashText::fixed(BashCodeset::Ascii);
        for byte in 0x80..=0xffu8 {
            assert_eq!(
                text.printable_filename(&[byte], &unicode),
                format!("$'\\{byte:03o}'").into_bytes()
            );
        }
    }

    #[test]
    fn one_character_is_classified_for_trimming() {
        let text = BashText::fixed(BashCodeset::Utf8);
        let one = |bytes: &[u8]| {
            let step = text.character(bytes);
            (step.length, text.step_is_space(bytes, &step))
        };
        assert_eq!(one("\u{3000}x".as_bytes()), (3, true));
        assert_eq!(one("\u{3042}x".as_bytes()), (3, false));
        assert_eq!(one(b"\n"), (1, true));
        assert_eq!(one(b"\xe3\x80"), (1, false));
        assert_eq!(one(b"\xff "), (1, false));
        assert_eq!(text.step(b"").length, 0);
    }

    /// 旧版の `SCHEMA_BLOCK` の文字数(基準の容器の bash で測った 898・534・827)。
    #[cfg(not(target_os = "macos"))]
    #[test]
    fn the_schema_block_is_counted_like_bash() {
        let script = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../../plugins/dev-workflow/skills/do-task/scripts/review-agent.sh");
        let script = std::fs::read_to_string(script).unwrap();
        let (_, rest) = script
            .split_once("SCHEMA_BLOCK=\"$(cat <<'SCHEMA_EOF'\n")
            .unwrap();
        let (block, _) = rest.split_once("\nSCHEMA_EOF\n").unwrap();
        for (codeset, want) in [
            (BashCodeset::Ascii, 898),
            (BashCodeset::Utf8, 534),
            (BashCodeset::EucJp, 827),
            (BashCodeset::Iso8859(1), 898),
        ] {
            let text = BashText::fixed(codeset);
            assert_eq!(text.count_characters(block.as_bytes()), want, "{codeset:?}");
        }
    }
}
