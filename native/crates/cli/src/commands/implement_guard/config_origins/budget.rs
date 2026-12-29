//! 設定の出典の予算(旧版 :708-759・:921-925・:974-982)。旧版の呼ぶ順・回数・額のまま数える。
//!
//! - 読み取りの予約 `CONFIG_READ_BYTES`(200 MiB。1 ファイル 16 MiB)。飽和の算術(上限 + 1 で止める)で、
//!   失敗しても累計は上がったまま残る。
//! - 解析と実効の出典の出力 `CONFIG_PARSE_BYTES`(200 MiB)と、selector のコピー `SELECT_COPY_BYTES`・
//!   出力 `SELECT_OUTPUT_BYTES`(200 MiB ずつ)は、別に数える。

/// `CONFIG_LIMIT`。
pub const CONFIG_LIMIT: u64 = 200 * 1024 * 1024;
/// `CONFIG_FILE_LIMIT`。
pub const CONFIG_FILE_LIMIT: u64 = 16 * 1024 * 1024;

/// 予算の状態(旧版の大域の変数)。
#[derive(Clone, Debug, Default)]
pub struct Budget {
    /// `CONFIG_READ_BYTES`。
    pub read_bytes: u64,
    /// `CONFIG_PARSE_BYTES`。
    pub parse_bytes: u64,
    /// `CONFIG_GIT_COST`。
    pub git_cost: u64,
    /// `CONFIG_GRAPH_COST`(一度も代入していなければ `None`)。
    pub graph_cost: Option<u64>,
    /// `GENERATED_COST`。
    pub generated_cost: Option<u64>,
    /// `CONFIG_READ_BYTES` へ代入した(`sync_budget` が写す)。
    pub read_set: bool,
    /// `SAT`(最後の飽和の算術の結果)。
    pub sat: Option<u64>,
    /// `SELECT_COPY_BYTES`・`SELECT_OUTPUT_BYTES`・`SELECT_PATH_COUNT`。
    pub select_copy: u64,
    pub select_output: u64,
    pub select_paths: u64,
}

/// `sat_config_add`(上限 + 1 で飽和)。
pub fn sat_add(a: u64, b: u64) -> u64 {
    let cap = CONFIG_LIMIT + 1;
    if a >= cap || b >= cap || a > cap - b {
        cap
    } else {
        a + b
    }
}

/// `sat_config_mul`(掛ける前に桁あふれを防ぐ)。
pub fn sat_mul(a: u64, b: u64) -> u64 {
    let cap = CONFIG_LIMIT + 1;
    if a == 0 || b == 0 {
        0
    } else if a >= cap || b >= cap || a > cap / b {
        cap
    } else {
        a * b
    }
}

impl Budget {
    fn add(&mut self, a: u64, b: u64) -> u64 {
        let value = sat_add(a, b);
        self.sat = Some(value);
        value
    }

    fn mul(&mut self, a: u64, b: u64) -> u64 {
        let value = sat_mul(a, b);
        self.sat = Some(value);
        value
    }

    /// `reserve_config_bytes`。
    pub fn reserve_bytes(&mut self, n: u64) -> bool {
        self.read_bytes = self.add(self.read_bytes, n);
        self.read_set = true;
        self.read_bytes <= CONFIG_LIMIT
    }

    /// `reserve_config_read`(`stat -Lc %s` が失敗するか 16 MiB を超えれば失敗。予約は足さない)。
    pub fn reserve_read(&mut self, path: &[u8]) -> bool {
        let Some(size) = target_size(path) else {
            return false;
        };
        if size > CONFIG_FILE_LIMIT {
            return false;
        }
        self.reserve_bytes(size)
    }

    /// `generated_config_cost`(`GENERATED_COST` に入れる)。
    pub fn generated(&mut self, g: u64, d: u64, n: u64) -> u64 {
        let total = self.mul(g, 16);
        let total = self.add(total, d);
        let meta = self.mul(n, 32);
        let value = self.add(total, meta);
        self.generated_cost = Some(value);
        value
    }

    /// `reserve_generated_config`。
    pub fn reserve_generated(&mut self, g: u64, d: u64, n: u64) -> bool {
        let cost = self.generated(g, d, n);
        self.reserve_bytes(cost)
    }

    /// `reserve_config_git`(`CONFIG_GIT_COST × n`)。
    pub fn reserve_git(&mut self, n: u64) -> bool {
        let cost = self.mul(self.git_cost, n);
        self.reserve_bytes(cost)
    }

    /// `selector_charge_path`。
    pub fn charge_path(&mut self) -> bool {
        self.select_paths += 1;
        self.select_paths <= 2000
    }

    /// `selector_charge_copy`(超えたら足さずに失敗)。
    pub fn charge_copy(&mut self, n: u64) -> bool {
        if n > CONFIG_LIMIT - self.select_copy.min(CONFIG_LIMIT) {
            return false;
        }
        self.select_copy += n;
        true
    }
}

/// `config_target_size`(`stat -Lc %s`。リンクを辿る)。
pub fn target_size(path: &[u8]) -> Option<u64> {
    target_size_detail(path).ok()
}

/// `target_size` の、失敗の番号つきの形。
pub fn target_size_detail(path: &[u8]) -> Result<u64, i32> {
    use dev_workflow_platform::implement_guard::errno;
    if path.is_empty() {
        return Err(errno::ENOENT);
    }
    std::fs::metadata(std::path::Path::new(
        <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(path),
    ))
    .map(|m| m.len())
    .map_err(|error| error.raw_os_error().unwrap_or(errno::EIO))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saturates_at_the_limit_plus_one() {
        assert_eq!(sat_add(CONFIG_LIMIT, 1), CONFIG_LIMIT + 1);
        assert_eq!(sat_add(CONFIG_LIMIT, 2), CONFIG_LIMIT + 1);
        assert_eq!(sat_add(1, 2), 3);
        assert_eq!(sat_mul(0, CONFIG_LIMIT + 5), 0);
        assert_eq!(sat_mul(CONFIG_LIMIT, 2), CONFIG_LIMIT + 1);
        assert_eq!(sat_mul(3, 4), 12);
    }

    #[test]
    fn a_failed_reservation_keeps_the_total() {
        let mut budget = Budget::default();
        assert!(budget.reserve_bytes(CONFIG_LIMIT));
        assert!(!budget.reserve_bytes(1));
        assert_eq!(budget.read_bytes, CONFIG_LIMIT + 1);
        assert!(!budget.reserve_bytes(0));
    }

    #[test]
    fn the_exact_remaining_amount_passes() {
        let mut budget = Budget::default();
        assert!(budget.reserve_bytes(CONFIG_LIMIT - 10));
        assert!(budget.reserve_bytes(10));
        assert!(!budget.reserve_bytes(1));
    }

    #[test]
    fn copy_charge_does_not_add_on_failure() {
        let mut budget = Budget {
            select_copy: CONFIG_LIMIT - 5,
            ..Budget::default()
        };
        assert!(!budget.charge_copy(6));
        assert_eq!(budget.select_copy, CONFIG_LIMIT - 5);
        assert!(budget.charge_copy(5));
    }
}
