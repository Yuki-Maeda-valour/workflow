//! 機密指定の読み取り(R4D-4)。旧版 `secret-profiles.py` の `current_profile_fd`(:91-153)・`ref_profile_backend`・
//! `paths_from_yaml`(:162-249)と同じ順で処理する。
//!
//! 機密指定が読めない・誤っているときは止まる。除外を弱めて進むことは無い。
use super::budget::{Budget, Failure};
use super::json::{MAX_STR_DIGITS, fingerprint};
use super::private::Private;
use super::reader::ReaderError;
use super::runtime::Runtime;
use super::state::{Error, is_lower_hex};
use dev_workflow_core::loop_state::{CodepointString, LegacyIntLimit};
use dev_workflow_core::s3d_profile::recursion::RecursionPolicy;
use dev_workflow_core::s3d_profile::{SnapshotYamlPolicy, snapshot_patterns};
use dev_workflow_platform::diagnostic::{self as os, DiagError, Stat};
use std::os::fd::{AsFd, BorrowedFd, OwnedFd};

/// 作業ツリーの根からの、機密指定のファイルの場所。
pub const PROFILE_PATH: &[u8] = b".claude/project-profile.yml";
const PROFILE_DIR: &[u8] = b".claude";
const PROFILE_NAME: &[u8] = b"project-profile.yml";
/// 機密指定のファイルの大きさの上限(1MiB)。
const MAX_PROFILE_BYTES: usize = 1024 * 1024;
/// 1 回に読む最大のバイト数。
const CHUNK: usize = 65536;
/// YAML を読む関数の再帰の上限。Python の上限は 1000 である。
///
/// `snapshot_patterns` の計算は、`secret-profiles.py` を単体で流したときの深さを前提にする。診断では、同じ関数が 2 段深い所
/// (`main` → `prepare_initial` か `extend` → `add_source`)から呼ばれる。計算は上限からの残りだけで決まるので、
/// 2 段深いことは、上限を 2 小さくすることと同じである。
const RECURSION_LIMIT: usize = 1000 - 2;

/// 機密指定の失敗。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ProfileError {
    /// 旧版の `ProfileError`。どこが誤りか・中身・errno は持たない。
    Invalid,
    /// 予算か Git の失敗と、閉じる失敗。
    Other(Error),
}

impl From<Failure> for ProfileError {
    fn from(failure: Failure) -> Self {
        ProfileError::Other(failure.into())
    }
}

impl From<Error> for ProfileError {
    fn from(error: Error) -> Self {
        ProfileError::Other(error)
    }
}

/// 中身と、読み終えた時の状態。
pub type Current = (Vec<u8>, Stat);

/// 開いたフォルダから、今の機密指定を読む。無ければ `None`。
///
/// 「無い」とするのは、`.claude` を開くときと、ファイルを調べるときの ENOENT だけである。開く・調べる・読むときの
/// ほかの OS の失敗は `Invalid` にする。閉じる失敗は errno のまま返し、元の結果に代わる。終わりにもう 1 回予算を確かめ、その失敗が元の結果に代わる。
pub fn current(
    folder: BorrowedFd<'_>,
    budget: &mut Budget,
) -> Result<Option<Current>, ProfileError> {
    let result = read_current(folder, budget);
    budget.check()?;
    result
}

/// EINTR で呼び直し、ほかの失敗を `Invalid` にする。
fn retry<T>(mut call: impl FnMut() -> Result<T, DiagError>) -> Result<T, ProfileError> {
    loop {
        match call() {
            Err(DiagError::Os(os::EINTR)) => continue,
            other => return other.map_err(|_| ProfileError::Invalid),
        }
    }
}

/// 閉じてから、元の結果を返す。閉じる失敗は、元の結果に代わる(旧版の `finally` の `os.close`)。
fn closing<T>(fd: OwnedFd, result: Result<T, ProfileError>) -> Result<T, ProfileError> {
    os::close(fd).map_err(|error| Error::from(ReaderError::from(error)))?;
    result
}

fn read_current(
    folder: BorrowedFd<'_>,
    budget: &mut Budget,
) -> Result<Option<Current>, ProfileError> {
    let missing = DiagError::Os(os::ENOENT);
    let opened = retry(|| match os::open_dir_at(folder, PROFILE_DIR) {
        Err(error) if error == missing => Ok(None),
        other => other.map(Some),
    })?;
    let Some(parent) = opened else {
        return Ok(None);
    };
    let result = read_in(parent.as_fd(), budget);
    closing(parent, result)
}

/// 開いた `.claude` の中の、機密指定のファイルを読む。
fn read_in(parent: BorrowedFd<'_>, budget: &mut Budget) -> Result<Option<Current>, ProfileError> {
    let before = match os::stat_at(parent, PROFILE_NAME) {
        Err(DiagError::Os(os::ENOENT)) => return Ok(None),
        other => other.map_err(|_| ProfileError::Invalid)?,
    };
    if !before.is_regular() || !fits(&before) {
        return Err(ProfileError::Invalid);
    }
    let file = retry(|| os::open_file_at(parent, PROFILE_NAME))?;
    let result = read_file(file.as_fd(), &before, budget);
    closing(file, result).map(Some)
}

fn fits(stat: &Stat) -> bool {
    stat.size <= MAX_PROFILE_BYTES as i64
}

/// 開いたファイルが `before` と同じ物であることを確かめて、読む。
fn read_file(
    file: BorrowedFd<'_>,
    before: &Stat,
    budget: &mut Budget,
) -> Result<Current, ProfileError> {
    let after = retry(|| os::fstat(file))?;
    if !after.is_regular() || fingerprint(before) != fingerprint(&after) || !fits(&after) {
        return Err(ProfileError::Invalid);
    }
    let mut raw = Vec::new();
    loop {
        budget.check()?;
        let block = retry(|| os::read(file, CHUNK))?;
        if block.is_empty() {
            break;
        }
        raw.extend_from_slice(&block);
        if raw.len() > MAX_PROFILE_BYTES {
            return Err(ProfileError::Invalid);
        }
    }
    let finished = retry(|| os::fstat(file))?;
    if raw.len() as i64 != after.size || fingerprint(&finished) != fingerprint(&after) {
        return Err(ProfileError::Invalid);
    }
    Ok((raw, finished))
}

/// commit の中の機密指定の、object の名前と中身。無ければ `None`。
pub fn from_ref(
    runtime: &mut Runtime,
    private: &Private,
    oid: &str,
    path: &[u8],
) -> Result<Option<(String, Vec<u8>)>, ProfileError> {
    read_ref(
        &mut |args| private.profile_backend(runtime, args),
        oid,
        path,
    )
}

fn is_space(byte: u8) -> bool {
    matches!(byte, b' ' | 0x09..=0x0d)
}

/// Git に問い合わせる関数。
type Backend<'a> = &'a mut dyn FnMut(&[&[u8]]) -> Result<Vec<u8>, Error>;

fn read_ref(
    git: Backend<'_>,
    oid: &str,
    path: &[u8],
) -> Result<Option<(String, Vec<u8>)>, ProfileError> {
    if path.is_empty()
        || path.contains(&0)
        || path
            .split(|&byte| byte == b'/')
            .any(|part| part.is_empty() || part == b"." || part == b"..")
    {
        return Err(ProfileError::Invalid);
    }
    let listed = git(&[b"ls-tree", b"-z", oid.as_bytes(), b"--", path])?;
    if listed.is_empty() {
        return Ok(None);
    }
    let blob = blob_name(&listed, path).ok_or(ProfileError::Invalid)?;
    let size = git(&[b"cat-file", b"-s", blob.as_bytes()])?;
    let size = blob_size(&size).ok_or(ProfileError::Invalid)?;
    let raw = git(&[b"cat-file", b"blob", blob.as_bytes()])?;
    if raw.len() != size {
        return Err(ProfileError::Invalid);
    }
    Ok(Some((blob, raw)))
}

/// `ls-tree -z` の答えが、通常のファイル 1 つだけなら、その object の名前。
fn blob_name(listed: &[u8], path: &[u8]) -> Option<String> {
    let row = listed.strip_suffix(b"\0").filter(|row| !row.contains(&0))?;
    let tab = row.iter().position(|&byte| byte == b'\t')?;
    let fields: Vec<&[u8]> = row[..tab]
        .split(|&byte| is_space(byte))
        .filter(|field| !field.is_empty())
        .collect();
    let &[mode, kind, name] = fields.as_slice() else {
        return None;
    };
    let good = &row[tab + 1..] == path
        && (mode == b"100644" || mode == b"100755")
        && kind == b"blob"
        && (is_lower_hex(name, 40) || is_lower_hex(name, 64));
    good.then(|| name.iter().copied().map(char::from).collect())
}

/// `cat-file -s` の答えが、10 桁以内で上限を超えない大きさなら、その値。
fn blob_size(raw: &[u8]) -> Option<usize> {
    let start = raw.iter().position(|&byte| !is_space(byte))?;
    let end = raw.iter().rposition(|&byte| !is_space(byte))? + 1;
    let digits = &raw[start..end];
    if digits.len() > 10 || !digits.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let size = digits
        .iter()
        .fold(0_u64, |sum, digit| sum * 10 + u64::from(digit - b'0'));
    usize::try_from(size)
        .ok()
        .filter(|&size| size <= MAX_PROFILE_BYTES)
}

/// 機密指定の中の `secret_paths`(旧版の `paths_from_yaml`)。既定の追加も、重なりの除去もしない。
///
/// `loop_state::profile_patterns` は、最上位が辞書でないとき・既定の 3 件・重なりの扱いが違うので使わない。
pub fn patterns(raw: &[u8]) -> Result<Vec<CodepointString>, ProfileError> {
    let integer_limit = LegacyIntLimit::from_python_value(MAX_STR_DIGITS as i64)
        .map_err(|_| ProfileError::Invalid)?;
    let policy = SnapshotYamlPolicy {
        integer_limit,
        recursion: RecursionPolicy {
            limit: RECURSION_LIMIT,
        },
    };
    snapshot_patterns(raw, policy).map_err(|_| ProfileError::Invalid)
}

#[cfg(test)]
mod tests {
    use super::super::budget::BudgetOp;
    use super::*;
    use std::fs;
    use std::path::PathBuf;

    const OID: &str = "0123456789012345678901234567890123456789";

    #[test]
    fn only_one_regular_file_is_taken_from_the_listing() {
        let row = |text: &str| blob_name(text.replace("OID", OID).as_bytes(), b"a/b");
        assert_eq!(row("100644 blob OID\ta/b\0").as_deref(), Some(OID));
        assert_eq!(row(" 100755 \x0b blob  OID \ta/b\0").as_deref(), Some(OID));
        assert!(row(&format!("100644 blob {}\ta/b\0", "a".repeat(64))).is_some());
        for bad in [
            "100644 blob OID\ta/b",
            "100644 blob OID\ta/b\0\0",
            "100644 blob OID\ta/b\x00100644 blob OID\ta/b\0",
            "100644 blob OID a/b\0",
            "100644 blob OID\ta/c\0",
            "100644 blob OID\ta/b\t\0",
            "120000 blob OID\ta/b\0",
            "160000 commit OID\ta/b\0",
            "100644 blob OID x\ta/b\0",
            "100644 blob OID0\ta/b\0",
            "100644 blob ABCDEF6789012345678901234567890123456789\ta/b\0",
        ] {
            assert_eq!(row(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn sizes_are_plain_decimals_within_the_limit() {
        for (raw, expected) in [
            (&b"12\n"[..], Some(12)),
            (b" 0000000007 ", Some(7)),
            (b"1048576", Some(1_048_576)),
            (b"1048577", None),
            (b"00000000007", None),
            (b"", None),
            (b"-1", None),
            (b"+1", None),
            (b"1 2", None),
        ] {
            assert_eq!(blob_size(raw), expected, "{raw:?}");
        }
    }

    type Asked = (Result<Option<(String, Vec<u8>)>, ProfileError>, Vec<String>);

    /// 決めた答えを順に返し、問い合わせの語を覚える。
    fn ask(answers: &[&[u8]]) -> Asked {
        let mut words = Vec::new();
        let mut rest = answers.iter();
        let result = read_ref(
            &mut |args| {
                words.push(String::from_utf8(args[..2].join(&b' ')).unwrap());
                rest.next().map(|raw| raw.to_vec()).ok_or(Error::Os(5))
            },
            OID,
            b"a",
        );
        (result, words)
    }

    #[test]
    fn a_commit_is_asked_in_the_order_of_the_listing_the_size_and_the_body() {
        let row = format!("100644 blob {OID}\ta\0");
        let all = ["ls-tree -z", "cat-file -s", "cat-file blob"];
        let (result, words) = ask(&[row.as_bytes(), b"3\n", b"abc"]);
        assert_eq!(result, Ok(Some((OID.to_owned(), b"abc".to_vec()))));
        assert_eq!(words, all);
        let (result, words) = ask(&[b""]);
        assert_eq!((result, words.len()), (Ok(None), 1));
        let (result, words) = ask(&[b"x"]);
        assert_eq!((result, words.len()), (Err(ProfileError::Invalid), 1));
        let (result, words) = ask(&[row.as_bytes(), b"x"]);
        assert_eq!((result, words.len()), (Err(ProfileError::Invalid), 2));
        let (result, _) = ask(&[row.as_bytes(), b"4", b"abc"]);
        assert_eq!(result, Err(ProfileError::Invalid));
        let (result, _) = ask(&[row.as_bytes()]);
        assert_eq!(result, Err(ProfileError::Other(Error::Os(5))));
    }

    struct Folder(PathBuf);

    impl Folder {
        fn new(name: &str) -> Self {
            let path =
                std::env::temp_dir().join(format!("r4d4-profile-{}-{name}", std::process::id()));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn the_budget_is_checked_before_every_read_and_once_at_the_end() {
        let folder = Folder::new("budget");
        let read = |budget: &mut Budget| {
            let handle = fs::File::open(&folder.0).unwrap();
            current(handle.as_fd(), budget).map(|found| found.map(|(raw, _)| raw.len()))
        };
        let mut budget = Budget::new();
        budget.set_test_log(true);
        assert_eq!(read(&mut budget), Ok(None));
        assert_eq!(budget.take_test_log(), [BudgetOp::Check]);
        fs::create_dir(folder.0.join(".claude")).unwrap();
        assert_eq!(read(&mut budget), Ok(None));
        fs::write(
            folder.0.join(".claude/project-profile.yml"),
            vec![b'#'; CHUNK + 1],
        )
        .unwrap();
        budget.take_test_log();
        assert_eq!(read(&mut budget), Ok(Some(CHUNK + 1)));
        assert_eq!(budget.take_test_log(), [BudgetOp::Check; 4]);
        // 中身の誤りの後でも、予算の失敗が代わる。
        fs::write(
            folder.0.join(".claude/project-profile.yml"),
            vec![b'#'; MAX_PROFILE_BYTES + 1],
        )
        .unwrap();
        assert_eq!(read(&mut budget), Err(ProfileError::Invalid));
        budget.request_stop();
        assert!(matches!(read(&mut budget), Err(ProfileError::Other(_))));
    }

    #[test]
    fn a_profile_that_is_not_a_mapping_is_refused_and_an_empty_one_is_not() {
        assert_eq!(patterns(b""), Ok(vec![]));
        assert_eq!(patterns(b"null"), Ok(vec![]));
        assert_eq!(patterns(b"[a]"), Err(ProfileError::Invalid));
        assert_eq!(patterns(b"secret_paths: [b, a, b]").unwrap().len(), 3);
        // 診断の深さでは、入れ子の並びの境目が 491 段である(単体の道具では 492 段)。
        let nested = |depth: usize| format!("{}{}", "[".repeat(depth), "]".repeat(depth));
        assert!(patterns(format!("x: {}", nested(400)).as_bytes()).is_ok());
        assert!(patterns(format!("x: {}", nested(700)).as_bytes()).is_err());
    }
}
