//! 共用の `shell.rs` が呼ぶ、ランナーの起動から後の部品の代わり。
//! この版の `review-agent` は、起動の手前の境界で必ず止まる。止める子も、途中までの生出力も、まだ無い。
//! 起動を移す R4X-5(#568)で、`implement_agent` の `runner.rs`・`output.rs` に替え、このファイルは消す。
use super::shell::{Flow, Shell};

/// `runner.rs` の代わり。
pub mod runner {
    use super::{Flow, Shell};

    /// 見張りの状態(`shell.rs` が罠の前後で動かす 2 つだけ)。
    #[derive(Default)]
    pub struct Running {
        pub last: Option<&'static [u8]>,
        pub before_trap: Option<&'static [u8]>,
    }

    /// 走っている子は無い。
    pub fn stop_child(_shell: &mut Shell, _strict: bool) -> Flow<()> {
        Ok(())
    }
}

/// `output.rs` の代わり。
pub mod output {
    use super::{Flow, Shell};

    /// 出力のファイルは、まだ作っていない。
    #[derive(Default)]
    pub struct Files(());

    pub enum Wanted {
        Model,
        Version,
    }

    pub enum Halted {
        Failed,
        Signal,
    }

    /// 途中までの生出力は無い。
    pub fn result_blocks(_shell: &mut Shell, _halted: Halted) -> Flow<()> {
        Ok(())
    }
}

/// `execute.rs` の代わり。
pub mod execute {
    use super::Shell;
    use super::output::Wanted;

    /// プローブの出力が無いので、読む値も無い。
    pub fn model_line(_shell: &mut Shell, _wanted: Wanted) -> Option<Vec<u8>> {
        None
    }
}
