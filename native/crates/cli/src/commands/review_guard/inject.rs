//! 決まった地点で変化を起こす差し込みの口と、地点の一覧。製品の経路は [`Plain`](何もしない)を使う。
//!
//! 地点の名前は「旧版の関数名」か「旧版の関数名:中の呼出し」。`before` は呼出しの直前、`after` は呼出しが成功した直後。
//! 旧版の側は `native/ci/review_guard_fixtures/wrap.py` が、同じ名前の関数と呼出しを包む。環境変数の読み取りと動作の
//! 実行は、検査専用の入口(`examples/review_guard_contract.rs`)だけが持つ。
use super::Cps;

/// 地点の前後。
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Phase {
    Before,
    After,
}

impl Phase {
    pub fn name(self) -> &'static str {
        match self {
            Phase::Before => "before",
            Phase::After => "after",
        }
    }
}

/// 地点の一覧。右の番号は旧版 `review-guard.py` の行。
pub mod sites {
    // 関数(入った所と、成功して返る所)。
    pub const OPEN_DIRECTORY: &str = "open_directory"; // 58
    pub const SAME_DIRECTORY: &str = "same_directory"; // 76
    pub const SAFE_LSTAT: &str = "safe_lstat"; // 86
    pub const SAFE_READLINK: &str = "safe_readlink"; // 94
    pub const READ_REGULAR: &str = "read_regular"; // 111
    pub const CREATE_BYTES: &str = "create_bytes"; // 154
    pub const WALK: &str = "walk"; // 293
    pub const GIT_INDEX: &str = "git_index"; // 362
    pub const TREE: &str = "tree"; // 388
    pub const TASK_FILES: &str = "task_files"; // 453
    pub const CURRENT: &str = "current"; // 484
    pub const WRITE_MANIFEST: &str = "write_manifest"; // 541
    pub const PRECHECK: &str = "precheck"; // 584
    pub const EXTERNAL_IGNORE: &str = "external_ignore"; // 615
    pub const SAFE_OUTPUT: &str = "safe_output"; // 662
    pub const BODY_DIGEST: &str = "body_digest"; // 679
    // 関数の中の呼出し。
    pub const OPEN_DIRECTORY_OPEN: &str = "open_directory:open"; // 64・67
    pub const SAME_DIRECTORY_FSTAT: &str = "same_directory:fstat"; // 79
    pub const READ_REGULAR_STAT: &str = "read_regular:stat"; // 116・140
    pub const READ_REGULAR_OPEN: &str = "read_regular:open"; // 119
    pub const READ_REGULAR_FSTAT: &str = "read_regular:fstat"; // 120・139
    pub const READ_REGULAR_READ: &str = "read_regular:read"; // 132
    pub const CREATE_BYTES_OPEN: &str = "create_bytes:open"; // 159
    pub const CREATE_BYTES_WRITE: &str = "create_bytes:write"; // 161〜162
    pub const CREATE_BYTES_FSYNC: &str = "create_bytes:fsync"; // 163
    pub const GIT: &str = "git"; // 179
    pub const GREP: &str = "grep"; // 250
    pub const WALK_SCANDIR: &str = "walk:scandir"; // 309
    pub const TASK_FILES_SCANDIR: &str = "task_files:scandir"; // 461
    pub const WRITE_MANIFEST_MKDIR: &str = "write_manifest:mkdir"; // 548
    pub const WRITE_MANIFEST_OPEN: &str = "write_manifest:open"; // 549・555
    pub const WRITE_MANIFEST_WRITE: &str = "write_manifest:write"; // 557〜558
    pub const WRITE_MANIFEST_FSYNC: &str = "write_manifest:fsync"; // 559
    pub const WRITE_MANIFEST_REPLACE: &str = "write_manifest:replace"; // 560
    pub const WRITE_MANIFEST_UNLINK: &str = "write_manifest:unlink"; // 568
    pub const START_MKDIR: &str = "start:mkdir"; // 791
    pub const PRINT: &str = "print"; // 675・795・813・867・1445
    pub const MAIN_RETURN: &str = "main:return"; // 1450(`main` が返る直前)
    // Rust だけの地点: 自分の実行ファイルの控えを取る所。
    pub const EXE_FIRST: &str = "exe:first";
    pub const EXE_BEFORE_SPAWN: &str = "exe:before-spawn";
    pub const EXE_AFTER_WAIT: &str = "exe:after-wait";

    /// この単位の地点の全部。
    pub const ALL: [&str; 39] = [
        OPEN_DIRECTORY,
        SAME_DIRECTORY,
        SAFE_LSTAT,
        SAFE_READLINK,
        READ_REGULAR,
        CREATE_BYTES,
        WALK,
        GIT_INDEX,
        TREE,
        TASK_FILES,
        CURRENT,
        WRITE_MANIFEST,
        PRECHECK,
        EXTERNAL_IGNORE,
        SAFE_OUTPUT,
        BODY_DIGEST,
        OPEN_DIRECTORY_OPEN,
        SAME_DIRECTORY_FSTAT,
        READ_REGULAR_STAT,
        READ_REGULAR_OPEN,
        READ_REGULAR_FSTAT,
        READ_REGULAR_READ,
        CREATE_BYTES_OPEN,
        CREATE_BYTES_WRITE,
        CREATE_BYTES_FSYNC,
        GIT,
        GREP,
        WALK_SCANDIR,
        TASK_FILES_SCANDIR,
        WRITE_MANIFEST_MKDIR,
        WRITE_MANIFEST_OPEN,
        WRITE_MANIFEST_WRITE,
        WRITE_MANIFEST_FSYNC,
        WRITE_MANIFEST_REPLACE,
        WRITE_MANIFEST_UNLINK,
        START_MKDIR,
        PRINT,
        MAIN_RETURN,
        EXE_FIRST,
    ];

    // 監督の子(R4V-3)の、起動の前と、返った後。
    pub const EXE_BEFORE_MONITOR: &str = "exe:before-monitor";
    pub const EXE_AFTER_MONITOR: &str = "exe:after-monitor";

    /// 実行ファイルの控えの、起動の前と後の地点。
    pub const EXE: [&str; 4] = [
        EXE_BEFORE_SPAWN,
        EXE_AFTER_WAIT,
        EXE_BEFORE_MONITOR,
        EXE_AFTER_MONITOR,
    ];

    /// R4V-2(#591)の地点。
    pub mod r4v2 {
        pub const EVIDENCE: &str = "evidence"; // 929(対象は根拠のファイル)
        pub const FINAL_BYTES: &str = "final_bytes"; // 942
        pub const COMPARE: &str = "compare"; // 999
        pub const ATTEST_TODAY: &str = "attest:today"; // 1337

        pub const ALL: [&str; 4] = [EVIDENCE, FINAL_BYTES, COMPARE, ATTEST_TODAY];
    }

    /// R4V-3(#592)の地点。
    pub mod r4v3 {
        pub const MKDTEMP: &str = "run_checks:mkdtemp"; // 1209・1210
        pub const COPY: &str = "run_checks:copy"; // 1220〜1233(1 件ごと。対象は写す元のファイル)
        pub const GIT: &str = "run_checks:git"; // 1239・1241・1244・1248
        pub const COMMAND: &str = "run_checks:command"; // 1257
        pub const SIGNALS: &str = "run_checks:signals"; // 1214 の `with` の終わり
        pub const RMTREE: &str = "run_checks:rmtree"; // 1280・1281
        pub const CHECK_CURRENT: &str = "check_current"; // 1191・1282
        pub const KEPT_PART: &str = "kept_part"; // 1287
        pub const OUTPUT_JSON: &str = "output_json"; // 1298

        pub const ALL: [&str; 9] = [
            MKDTEMP,
            COPY,
            GIT,
            COMMAND,
            SIGNALS,
            RMTREE,
            CHECK_CURRENT,
            KEPT_PART,
            OUTPUT_JSON,
        ];
    }

    /// 知っている地点か(検査専用の入口が、名前の書き間違いを見つける)。
    pub fn known(name: &str) -> bool {
        ALL.contains(&name)
            || EXE.contains(&name)
            || r4v2::ALL.contains(&name)
            || r4v3::ALL.contains(&name)
    }
}

/// 差し込み。どの関数も、既定では何も変えない。
pub trait Inject {
    /// 地点の対象のパスを使うか(使わなければ、絶対パスを求めない)。
    fn active(&self) -> bool {
        false
    }

    /// 地点を通る。`Some(errno)` なら、その呼出しを行わず、その番号の `OSError` にする(`Before` だけ)。
    fn at(&mut self, _site: &'static str, _phase: Phase, _subject: Option<&Cps>) -> Option<i32> {
        None
    }

    /// `read_regular` の単調な時計へ足す秒。
    fn clock(&self) -> f64 {
        0.0
    }

    /// 利用者の登録情報が無いことにするか。
    fn no_passwd(&self) -> bool {
        false
    }

    /// 次の一時フォルダの名前の 8 文字。`None` なら乱数で作る。
    fn temp_name(&mut self) -> Option<String> {
        None
    }
}

/// 差し込みなし。
pub struct Plain;

impl Inject for Plain {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn site_names_are_unique_and_known() {
        let own = sites::ALL.iter().chain(&sites::EXE);
        let later = sites::r4v2::ALL.iter().chain(&sites::r4v3::ALL);
        let mut names: Vec<&str> = own.chain(later).copied().collect();
        let count = names.len();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), count);
        assert!(names.iter().all(|name| sites::known(name)));
        assert!(!sites::known("open"));
    }
}
