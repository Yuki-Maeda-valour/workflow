//! 検査だけの差し込みの口。製品の入口は [`NoHooks`] を渡す(どの点でも何もしない)。
//!
//! 点の名前と意味は、比較器(`native/ci/check_implementer_choice.py`)が旧版へ当てる起動器と同じにする。
use super::part::Plan;
use dev_workflow_platform::r4g::process::PythonEnviron;

/// 処理の途中の決まった所。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Point {
    /// 保存ファイルを開いて比べた後・読む前。
    StoreOpened,
    /// 保存ファイルを読み終えた後・後の照らしの前。
    StoreRead,
    /// 設定の項目を stat した後・開く前。
    ConfigEntry,
    /// `save` の最初。
    SaveStart,
    /// 足りないフォルダを作る前。
    Mkdir,
    /// 書く直前の照らし直しの前。
    StoreRecheck,
    /// 一時ファイルを作った後。
    TmpCreated,
    /// 一時ファイルへ書く前。
    Write,
    /// 一時ファイルへ半分書いた後。
    WriteHalf,
    /// 一時ファイルの `fsync` の前。
    FsyncFile,
    /// 一時ファイルの `fsync` の後。
    AfterFsync,
    /// 改名の前。
    Rename,
    /// 改名の後。
    AfterRename,
    /// 親のフォルダの `fsync` の前。
    FsyncDir,
}

impl Point {
    pub const ALL: [(&'static str, Point); 14] = [
        ("store-opened", Point::StoreOpened),
        ("store-read", Point::StoreRead),
        ("config-entry", Point::ConfigEntry),
        ("save-start", Point::SaveStart),
        ("mkdir", Point::Mkdir),
        ("store-recheck", Point::StoreRecheck),
        ("tmp-created", Point::TmpCreated),
        ("write", Point::Write),
        ("write-half", Point::WriteHalf),
        ("fsync-file", Point::FsyncFile),
        ("after-fsync", Point::AfterFsync),
        ("rename", Point::Rename),
        ("after-rename", Point::AfterRename),
        ("fsync-dir", Point::FsyncDir),
    ];

    pub fn from_name(name: &str) -> Option<Self> {
        Self::ALL
            .iter()
            .find(|(known, _)| *known == name)
            .map(|(_, point)| *point)
    }

    /// 操作を失敗させられる点か。
    pub fn can_fail(self) -> bool {
        matches!(
            self,
            Point::Mkdir | Point::Write | Point::FsyncFile | Point::Rename | Point::FsyncDir
        )
    }
}

/// 差し込みの口。どの関数も、既定では何もしない。
pub trait Hooks {
    /// `os.environ` の写しから消す名前。
    fn scrub(&self) -> &[&'static str] {
        &[]
    }

    /// `approved_at` に使う UTC の秒。
    fn now(&self) -> Option<i64> {
        None
    }

    /// 実行者の番号に足す数。
    fn euid_offset(&self) -> i64 {
        0
    }

    /// 真なら、パスの解決で symlink を解かず、正規化だけする。
    fn realpath_is_abspath(&self) -> bool {
        false
    }

    /// 自分の実行物の子を起動する直前に、子へ渡す環境へ足す。
    fn child_env(&self, _env: &mut PythonEnviron) {}

    /// 自分の実行物の子を起動する直前に、起動に使う指定そのもの(引数・環境・セッション)を記録する。
    fn record_child(&self, _label: &str, _plan: &Plan<'_>) {}

    /// その点で止まる。
    fn at(&self, _point: Point) {}

    /// その点の操作を実行せずに失敗させる errno。
    fn failure(&self, _point: Point) -> Option<i32> {
        None
    }

    /// 真なら、保存の書込みを半分で分ける([`Point::WriteHalf`] で止まるとき)。
    fn splits_write(&self) -> bool {
        false
    }
}

/// 何もしない差し込み(製品の入口が使う)。
#[allow(dead_code)]
pub struct NoHooks;

impl Hooks for NoHooks {}

/// 点を通ってから、操作を 1 回行う。
pub fn guarded<T>(
    hooks: &dyn Hooks,
    point: Point,
    call: impl FnOnce() -> Result<T, super::Stop>,
) -> Result<T, super::Stop> {
    hooks.at(point);
    super::checkpoint()?;
    match hooks.failure(point) {
        Some(errno) => Err(super::Stop::Os(errno)),
        None => call(),
    }
}
