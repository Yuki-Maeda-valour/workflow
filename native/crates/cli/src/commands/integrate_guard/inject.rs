//! 差し込みの地点の一覧。口([`Inject`])と、何もしない既定([`Plain`])は `secret_profiles` の `process.rs` と同じ物を使う。
//!
//! 地点の名前は「旧版の関数名:中の呼出し」。対象は、旧版がその呼出しに渡す名前(記述子を渡す呼出しは、開いたときの名前)。
//! 環境変数の読み取りと動作の実行は、検査専用の入口(`examples/integrate_guard_contract.rs`)だけが持つ。
pub use crate::commands::secret_profiles::process::{Inject, Phase, Plain};
use crate::commands::secret_profiles::sites as secret;

/// 地点の一覧。右の番号は旧版 `integrate-guard.py` の行。
pub mod sites {
    pub const RUN: &str = "run"; // 90
    pub const EXCLUDED_PATHS_RUN: &str = "excluded_paths:run"; // 183
    pub const OPEN_PARENT_OPEN: &str = "open_parent:open"; // 347・350
    pub const READ_ENTRY_STAT: &str = "read_entry:stat"; // 375・397
    pub const READ_ENTRY_READLINK: &str = "read_entry:readlink"; // 379
    pub const READ_ENTRY_OPEN: &str = "read_entry:open"; // 382
    pub const READ_ENTRY_FSTAT: &str = "read_entry:fstat"; // 384・396
    pub const READ_ENTRY_READ: &str = "read_entry:read"; // 389
    pub const READ_JSON_OPEN: &str = "read_json_file:open"; // 414・422
    pub const READ_JSON_STAT: &str = "read_json_file:stat"; // 419
    pub const READ_JSON_FSTAT: &str = "read_json_file:fstat"; // 424・433
    pub const READ_JSON_READ: &str = "read_json_file:read"; // 427・429
    pub const NAME_COLLISIONS_LSTAT: &str = "name_collisions:lstat"; // 609
    pub const EMIT: &str = "emit"; // 930
    pub use crate::commands::secret_profiles::process::{MAIN_RETURN, PRINT}; // `main` の中の `print` と、返った直後
    // Rust だけの地点: 自分の実行ファイルの控えを取る所と、照らす所。
    pub const EXE_FIRST: &str = "exe:first";
    pub const EXE_BEFORE_SPAWN: &str = "exe:before-spawn";
    pub const EXE_AFTER_WAIT: &str = "exe:after-wait";

    /// `integrate-guard.py` の地点の全部。
    pub const ALL: [&str; 19] = [
        RUN,
        EXCLUDED_PATHS_RUN,
        OPEN_PARENT_OPEN,
        READ_ENTRY_STAT,
        READ_ENTRY_READLINK,
        READ_ENTRY_OPEN,
        READ_ENTRY_FSTAT,
        READ_ENTRY_READ,
        READ_JSON_OPEN,
        READ_JSON_STAT,
        READ_JSON_FSTAT,
        READ_JSON_READ,
        NAME_COLLISIONS_LSTAT,
        EMIT,
        PRINT,
        MAIN_RETURN,
        EXE_FIRST,
        EXE_BEFORE_SPAWN,
        EXE_AFTER_WAIT,
    ];
}

/// 知っている地点か(検査専用の入口が、名前の書き間違いを見つける)。
pub fn known(name: &str) -> bool {
    sites::ALL.contains(&name) || secret::ALL.contains(&name)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn site_names_are_unique() {
        let mut names: Vec<&str> = sites::ALL.iter().chain(&secret::ALL).copied().collect();
        let count = names.len();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), count);
        assert!(names.iter().all(|name| known(name)) && !known("open"));
    }
}
