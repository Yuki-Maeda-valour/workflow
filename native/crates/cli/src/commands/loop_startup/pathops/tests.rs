//! `os.path` の再現の単体テスト。固定期待は、本家 CPython 3.10.11 の `posixpath` の実測値。
use super::*;
use crate::loop_startup::system::{Fd, SysResult, System};
use crate::loop_startup::test_support::rendered;
use dev_workflow_platform::loop_startup::LockOutcome;
use dev_workflow_platform::r4g::fs::Stat;
use dev_workflow_platform::r4g::{Errno, OFlags};

const NORMPATH: &[(&str, &str, &str, &str)] = &[
    ("/", "/", "/", ""),
    ("//", "//", "//", ""),
    ("///", "/", "///", ""),
    ("//a", "//a", "//", "a"),
    ("///a//b/../c/.", "/a/c", "///a//b/../c", "."),
    ("/a/b/..", "/a", "/a/b", ".."),
    ("/..", "/", "/", ".."),
    ("/../..", "/", "/..", ".."),
    ("/a/../..", "/", "/a/..", ".."),
    ("a/b", "a/b", "a", "b"),
    ("", ".", "", ""),
    (".", ".", "", "."),
    ("a//b///c", "a/b/c", "a//b", "c"),
    ("/a/./b/", "/a/b", "/a/./b", ""),
    ("//a/..//b", "//b", "//a/..", "b"),
    ("////", "/", "////", ""),
    ("/a/b/c/", "/a/b/c", "/a/b/c", ""),
    ("x/../..", "..", "x/..", ".."),
    ("..", "..", "", ".."),
    ("../..", "../..", "..", ".."),
    ("/a/..", "/", "/a", ".."),
    ("//..", "//", "//", ".."),
];

const JOIN: &[(&str, &str, &str)] = &[
    ("/a", "b", "/a/b"),
    ("/a/", "b", "/a/b"),
    ("/a", "/b", "/b"),
    ("", "b", "b"),
    ("a", "", "a/"),
    ("/", "x", "/x"),
    ("//", "x", "//x"),
    ("/a", "", "/a/"),
];

#[test]
fn normpath_dirname_basename_and_join_match_python() {
    for (path, norm, dir, base) in NORMPATH {
        assert_eq!(
            normpath(path.as_bytes()),
            norm.as_bytes(),
            "normpath {path:?}"
        );
        assert_eq!(dirname(path.as_bytes()), dir.as_bytes(), "dirname {path:?}");
        assert_eq!(
            basename(path.as_bytes()),
            base.as_bytes(),
            "basename {path:?}"
        );
    }
    for (a, b, joined) in JOIN {
        assert_eq!(
            join(a.as_bytes(), b.as_bytes()),
            joined.as_bytes(),
            "join {a:?} {b:?}"
        );
    }
}

/// 木を持たない層。リンク `/c<i>` が `/c<i+1>` を指し、最後が実のフォルダ `/real` を指す。
struct Links {
    count: usize,
    cwd: std::result::Result<Vec<u8>, Errno>,
}

fn stat_with(mode: u32) -> Stat {
    Stat {
        dev: 1,
        ino: 1,
        mode,
        nlink: 1,
        uid: 0,
        gid: 0,
        rdev: 0,
        size: 0,
        blksize: 0,
        atime_ns: 0,
        mtime_ns: 0,
        ctime_ns: 0,
    }
}

impl System for Links {
    fn open(&mut self, _: Option<Fd>, _: &[u8], _: OFlags, _: Option<u32>) -> SysResult<Fd> {
        unreachable!()
    }
    fn stat(&mut self, _: Option<Fd>, path: &[u8]) -> SysResult<Stat> {
        let text = String::from_utf8_lossy(path);
        if let Some(n) = text
            .strip_prefix("/c")
            .and_then(|n| n.parse::<usize>().ok())
            && (1..=self.count).contains(&n)
        {
            return Ok(stat_with(0o120777));
        }
        if text == "/real" {
            return Ok(stat_with(0o040755));
        }
        Err(Errno::NOENT.into())
    }
    fn fstat(&mut self, _: Fd) -> SysResult<Stat> {
        unreachable!()
    }
    fn read(&mut self, _: Fd, _: usize) -> SysResult<Vec<u8>> {
        unreachable!()
    }
    fn write(&mut self, _: Fd, _: &[u8]) -> SysResult<usize> {
        unreachable!()
    }
    fn fsync(&mut self, _: Fd) -> SysResult<()> {
        unreachable!()
    }
    fn close(&mut self, _: Fd) -> SysResult<()> {
        unreachable!()
    }
    fn readlink(&mut self, path: &[u8]) -> SysResult<Vec<u8>> {
        let text = String::from_utf8_lossy(path);
        let n: usize = text.strip_prefix("/c").unwrap().parse().unwrap();
        Ok(if n < self.count {
            format!("/c{}", n + 1).into_bytes()
        } else {
            b"/real".to_vec()
        })
    }
    fn getcwd(&mut self) -> SysResult<Vec<u8>> {
        self.cwd.clone().map_err(Into::into)
    }
    fn try_lock(&mut self, _: Fd) -> SysResult<LockOutcome> {
        unreachable!()
    }
    fn unlock(&mut self, _: Fd) -> SysResult<()> {
        unreachable!()
    }
    fn monotonic(&mut self) -> f64 {
        0.0
    }
}

fn links(count: usize) -> Links {
    Links {
        count,
        cwd: Ok(b"/cwd".to_vec()),
    }
}

/// リンクの連鎖の長さと、呼んだフレームの深さ(`resolve` は 3、`bind` の中の `resolve` は 4)で決まる境目。
/// リンクは 1 つごとに `_joinrealpath` を 1 段深くし、`isabs` → `_get_sep` → `isinstance` を足す。
#[test]
fn the_recursion_boundary_depends_on_the_chain_and_the_caller_depth() {
    crate::environment_guard::testing::with_big_stack(|| {
        for (caller, last_ok) in [(3usize, 992usize), (4, 991)] {
            let mut ok = links(last_ok);
            assert_eq!(
                realpath(&mut ok, Calls(caller), b"/c1").unwrap(),
                b"/real",
                "caller {caller}"
            );
            let mut over = links(last_ok + 1);
            let error = realpath(&mut over, Calls(caller), b"/c1").unwrap_err();
            let text = rendered(&error);
            assert!(
                text.ends_with("RecursionError: maximum recursion depth exceeded while calling a Python object\n"),
                "{text}"
            );
            // 456 行の再帰は、3 回出して残りを回数にまとめる。
            assert!(text.contains("more times]"), "{text}");
            assert!(text.contains("line 411, in _joinrealpath\n    if isabs(rest):"));
            assert!(text.contains("line 63, in isabs\n    sep = _get_sep(s)"));
            assert!(text.contains("line 42, in _get_sep\n    if isinstance(path, bytes):"));
        }
    });
}

#[test]
fn the_repeated_line_count_matches_the_old_traceback() {
    crate::environment_guard::testing::with_big_stack(|| {
        // 旧版の実測: `--repo` に 993 個のリンクで、456 行を 3 回と「990 回の繰り返し」(`--bind` は 989 回)。
        for (caller, links_count, repeated) in [(3usize, 993usize, 990usize), (4, 992, 989)] {
            let mut system = links(links_count);
            let error = realpath(&mut system, Calls(caller), b"/c1").unwrap_err();
            let mut exc = error;
            exc = exc.at("resolve", 200);
            let text = rendered(&exc);
            assert!(
                text.contains(&format!("[Previous line repeated {repeated} more times]")),
                "{text}"
            );
        }
    });
}

#[test]
fn a_relative_path_asks_for_the_working_directory() {
    let mut system = links(0);
    assert_eq!(abspath(&mut system, b"a/../b/./c").unwrap(), b"/cwd/b/c");
    assert_eq!(abspath(&mut system, b"//x").unwrap(), b"//x");
    // 作業場所が消えていると `os.getcwd()` が失敗する(`posixpath.py` の 384 行)。
    let mut gone = Links {
        count: 0,
        cwd: Err(Errno::NOENT),
    };
    let error = abspath(&mut gone, b"rel").unwrap_err();
    assert_eq!(
        rendered(&error),
        "Traceback (most recent call last):\n  File \"<CPython3.10>/posixpath.py\", line 384, in abspath\n    cwd = os.getcwd()\nFileNotFoundError: [Errno 2] No such file or directory\n"
    );
}

#[test]
fn a_list_value_is_a_type_error_at_abspath() {
    assert_eq!(
        rendered(&abspath_of_list()),
        "Traceback (most recent call last):\n  File \"<CPython3.10>/posixpath.py\", line 379, in abspath\n    path = os.fspath(path)\nTypeError: expected str, bytes or os.PathLike object, not list\n"
    );
}

#[test]
fn the_call_depth_counts_python_calls_and_builtins_separately() {
    // 関数の呼出しは深さを 1 つ足し、上限(1000)を超えると `RecursionError`。組込みの呼出しは、戻れば深さが戻る。
    assert!(Calls(999).enter().is_ok());
    assert!(Calls(1000).enter().is_err());
    assert!(Calls(1000).builtin().is_err());
    assert!(Calls(999).builtin().is_ok());
    assert_eq!(Calls(10).enter().unwrap().0, 11);
    assert!(Calls(1000).compare().is_err());
    let message = |e: Exc| {
        String::from_utf8(
            e.message
                .iter()
                .map(|c| char::from_u32(*c).unwrap() as u8)
                .collect(),
        )
        .unwrap()
    };
    assert_eq!(
        message(Calls(1000).enter().unwrap_err()),
        "maximum recursion depth exceeded"
    );
    assert_eq!(
        message(Calls(1000).builtin().unwrap_err()),
        "maximum recursion depth exceeded while calling a Python object"
    );
    assert_eq!(
        message(Calls(1000).compare().unwrap_err()),
        "maximum recursion depth exceeded in comparison"
    );
}
