#![deny(unsafe_op_in_unsafe_fn)]

//! OS 固有の機能の境界。保持した実体を使う読み取り専用操作を提供する。

pub mod fs;

#[cfg(test)]
mod test_timing;

/// 開いたフォルダの名前の一覧。S2E・R4K・R4Vが使う。
pub mod listing;
pub mod process;

pub mod check_links;
pub mod task_digest;

/// R4B専用の生バイト入出力と直接子の回収。
pub mod r4b_process;

/// R4R専用のタスク本文の復元の OS の操作。
pub mod restore_taskmd;

/// R4G専用。起動前の状態・fd相対の読取り・旧subprocessと旧bashの子の実行。
pub mod r4g;

/// loop-state専用の保持入力・保存・直接子の接続。
pub mod loop_state;

#[cfg(target_os = "linux")]
pub mod loop_state_watch;

/// R4E専用の起動前の状態の記録・信号・時刻・端末の OS の操作。
pub mod r4e;

/// S3I-A専用の implement-guard の検査専用入口の OS の操作。
pub mod implement_guard;

/// S3D専用の差分スナップショットの OS の操作。
pub mod diff_snapshot;

/// R4A残り5本専用の標準入出力・端末幅・スレッド値・SIGINT・permlog の OS の操作。
pub mod r4a_rest;

/// R4C専用の候補の採用の OS の操作。
pub mod adopt_candidate;

/// S2E専用のenvironment-guardのOSの操作。
pub mod environment_guard;

/// R4D専用の診断の OS の操作。
pub mod diagnostic;
/// R4D-2b専用の診断の子の起動・信号・待ちの OS の操作。
pub mod diagnostic_process;

pub mod issue_body;
pub mod loop_permission;
pub mod r4h;

/// R4X-1専用のimplement-agentの検査専用入口のOSの操作。
pub mod implement_agent;
/// R4X-5専用のreview-agentの、正規化で作るファイルの開き方と、jqへ7・8・9番を渡す起動のOSの操作。
pub mod review_agent;
/// R4X-3専用の外部ランナーの起動・待ち・直接の子の一覧・信号の送信のOSの操作。
pub mod runner_process;

/// R4X-4専用。Macの地域設定で、bashと同じlibcの関数(字の長さ・空白・印字)を呼ぶ。
#[cfg(target_os = "macos")]
pub mod bash_locale;

pub mod r4q_process;

pub mod publish_guard;

pub mod integrate_guard;
/// R4L専用の`loop-startup`のOSの操作(`flock`・`open`・排他の新規作成・`fsync`の`EINTR`の呼び直し〈呼び直す前に割り込みの印を確かめる〉・本体のスレッドへ`SIGINT`を届けるスレッドごとの止め・検査用のFIFOの作成・起動前に受け継いだ`SIGPIPE`の扱いの控え)。
pub mod loop_startup;
pub mod review_guard;
