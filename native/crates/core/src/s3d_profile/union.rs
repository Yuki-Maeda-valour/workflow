//! 機密のパスの和集合を作る処理のうち、入出力を持たず、どのコマンドでも同じ所(#615)。
//! 旧 `secret-profiles.py` の 20・51〜62・162〜185・264〜279 行に当たる。
//!
//! 使うのは、差分のスナップショット(`diff_snapshot/secret_profiles.rs`)・実装の担当の選択の保存
//! (`implementer_choice/helper.rs`)・取り込みの確かめが使う旧補助の移植(`secret_profiles/`)・除外の計画
//! (`diagnostic_git/`)の 4 つ。次の違いは、使う側に残す。
//! - git の起動・環境・時間と量の上限(問い合わせる関数として渡す)と、失敗の文と終了値([`RefError`] を写す)。
//! - 空の tree かの確かめ。答えの読み方が、使う側ごとに違う。
//! - object format の答えの前後の空白を取る処理。`implementer_choice` は 0x0b を空白に数えない([`oid_width`] へは取ってから渡す)。
//! - 今の profile の読み取りと、YAML の再帰と桁の上限。
//! - 除外の計画は、計画の JSON へ足すので [`PathUnion`] を使わない。
use crate::loop_state::CodepointString;
use std::collections::HashSet;

/// 既定の機密のパス(旧版の `DEFAULT_PATHS`)。
pub const DEFAULT_PATHS: [&str; 3] = [".env", ".env.*", ".dev.vars"];
/// commit の中の profile の大きさの上限(1MiB)。
const MAX_PROFILE_BYTES: usize = 1024 * 1024;

/// 小文字 16 進で、ちょうど `width` 桁か。
pub fn is_oid(raw: &[u8], width: usize) -> bool {
    raw.len() == width && raw.iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// object format の名前から、OID の桁数。知らない名前は `None`。
pub fn oid_width(format: &[u8]) -> Option<usize> {
    match format {
        b"sha1" => Some(40),
        b"sha256" => Some(64),
        _ => None,
    }
}

/// `bytes.strip()`・`bytes.split()` の空白(C の `isspace`。0x0b を含む)。
fn blank(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c)
}

/// 旧 Python の `bytes.strip()`。
pub fn strip(raw: &[u8]) -> &[u8] {
    let start = raw.iter().position(|&b| !blank(b)).unwrap_or(raw.len());
    let end = raw
        .iter()
        .rposition(|&b| !blank(b))
        .map_or(start, |i| i + 1);
    &raw[start..end]
}

/// git に問い合わせる関数。引数の並びを受け、標準出力を返す。
pub type Ask<'a, E> = &'a mut dyn FnMut(&[&[u8]]) -> Result<Vec<u8>, E>;

/// commit の中の profile を読めない理由。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum RefError<E> {
    /// 問い合わせの失敗。
    Backend(E),
    /// `ls-tree -z` の答えが、NUL で終わる 1 項目でない。
    Listing,
    /// 決めたパスの通常ファイルでない。
    NotRegular,
    /// 大きさの答えが、10 桁以内で上限を超えない数でない。
    Size,
    /// 中身の長さが、大きさの答えと違う。
    Body,
}

/// commit(`oid`)の中の `path` の、object の名前と中身(旧版の `ref_profile_backend`)。無ければ `None`。
///
/// `git` へは `ls-tree`・`cat-file -s`・`cat-file blob` の順に 1 回ずつ問い合わせる。前の答えが誤りなら、次は問い合わせない。
/// `path` の形は確かめない(決まった値でない使う側が、先に確かめる)。
pub fn read_ref<E>(
    git: Ask<'_, E>,
    oid: &[u8],
    path: &[u8],
) -> Result<Option<(String, Vec<u8>)>, RefError<E>> {
    let mut ask = |args: &[&[u8]]| git(args).map_err(RefError::Backend);
    let listed = ask(&[b"ls-tree", b"-z", oid, b"--", path])?;
    if listed.is_empty() {
        return Ok(None);
    }
    let Some(record) = listed.strip_suffix(b"\0").filter(|r| !r.contains(&0)) else {
        return Err(RefError::Listing);
    };
    let blob = regular_blob(record, path).ok_or(RefError::NotRegular)?;
    let size = ask(&[b"cat-file", b"-s", blob.as_bytes()])?;
    let size = blob_size(&size).ok_or(RefError::Size)?;
    let raw = ask(&[b"cat-file", b"blob", blob.as_bytes()])?;
    if raw.len() != size {
        return Err(RefError::Body);
    }
    Ok(Some((blob, raw)))
}

/// `ls-tree` の 1 項目が、`path` の通常ファイルなら、その object の名前。
fn regular_blob(record: &[u8], path: &[u8]) -> Option<String> {
    let at = record.iter().position(|&byte| byte == b'\t')?;
    let fields: Vec<&[u8]> = record[..at]
        .split(|&byte| blank(byte))
        .filter(|field| !field.is_empty())
        .collect();
    let [mode, b"blob", oid] = fields[..] else {
        return None;
    };
    let regular = matches!(mode, b"100644" | b"100755")
        && record[at + 1..] == *path
        && (is_oid(oid, 40) || is_oid(oid, 64));
    regular.then(|| oid.iter().copied().map(char::from).collect())
}

/// `cat-file -s` の答え。
fn blob_size(raw: &[u8]) -> Option<usize> {
    let digits = strip(raw);
    if digits.is_empty() || digits.len() > 10 || !digits.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let size = std::str::from_utf8(digits).ok()?.parse::<usize>().ok()?;
    (size <= MAX_PROFILE_BYTES).then_some(size)
}

/// 機密のパスの和集合。既定の 3 つから始まり、足した順を保ち、同じ指定は最初の 1 つだけを残す。
pub struct PathUnion {
    seen: HashSet<CodepointString>,
    values: Vec<CodepointString>,
}

impl PathUnion {
    /// 既定の 3 つだけの和集合。
    pub fn with_defaults() -> Self {
        let mut union = Self {
            seen: HashSet::new(),
            values: Vec::new(),
        };
        union.add(DEFAULT_PATHS.into_iter().map(CodepointString::from));
        union
    }

    /// 無い物だけを、末尾に足す。
    pub fn add(&mut self, more: impl IntoIterator<Item = CodepointString>) {
        for value in more {
            if self.seen.insert(value.clone()) {
                self.values.push(value);
            }
        }
    }

    pub fn values(&self) -> &[CodepointString] {
        &self.values
    }
}
