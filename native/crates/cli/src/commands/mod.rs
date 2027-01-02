mod probe;
mod resolve_task_dir;
// D2(#542): S2L と S2E を製品へ登録する。製品の bin のテストのビルドでは 2 つのモジュールを組まず、
// 下の小さな置き換えを使う(2 つのモジュールの単体テストは、検査専用の入口を根にしたパスで別のプロセスを起動するので、
// `cargo test --example loop_state_fixture`・`--example s2e_contract` で流す)。
// D3(#626): S3I と S3D も同じ理由で、bin のテストのビルドでは組まない(単体テストは `--example implement_guard_contract`・
// `--example diff_snapshot_contract` で流す)。`restore_taskmd` は `implement_guard` の部品としてだけ組み、登録しない。
#[cfg(not(test))]
mod diff_snapshot;
#[cfg(not(test))]
mod environment_guard;
#[cfg(not(test))]
mod implement_guard;
#[cfg(not(test))]
mod loop_state;
#[cfg(not(test))]
mod restore_taskmd;

use dev_workflow_core::{CommandIo, CommandResult};
use std::ffi::OsString;

pub struct Command {
    pub name: &'static str,
    pub run: fn(&[OsString], &mut CommandIo<'_>) -> CommandResult,
}

// 移植する機能は commands/<名前>/mod.rs に置き、この固定表に加える。
pub const COMMANDS: &[Command] = &[
    Command {
        name: "probe",
        run: |args, _io| probe::run(args),
    },
    Command {
        name: "resolve-task-dir",
        run: |args, _io| resolve_task_dir::run(args),
    },
    // 下の 5 つは標準出力・標準エラーへ旧版と同じ順に直接書き、終了コードだけを返す(最終出力は空)。
    Command {
        name: "loop-state",
        run: |args, _io| Ok(exit_only(loop_state::main(args))),
    },
    Command {
        name: "environment-guard",
        run: |args, _io| {
            Ok(exit_only(environment_guard::run_product(
                args,
                environment_guard::Form::Direct,
            )))
        },
    },
    Command {
        name: "environment-guard-held",
        run: |args, _io| {
            Ok(exit_only(environment_guard::run_product(
                args,
                environment_guard::Form::Held,
            )))
        },
    },
    // 受け継いだ SIGPIPE の扱いは、製品の入口が控えた値を渡す(main より前の処理を増やさない)。
    // 下の 2 つは、閉じた標準出力・標準エラーを launch.sh が止める前提である(#626 の K4)。直接起動すると、旧版が
    // 0 以外で終わる場面で 0 を返すことがある。
    Command {
        name: "implement-guard",
        run: |args, _io| {
            dev_workflow_platform::implement_guard::adopt_inherited_pipe(
                dev_workflow_platform::environment_guard::inherited_sigpipe(),
            );
            Ok(exit_only(implement_guard::main_entry(args)))
        },
    },
    Command {
        name: "diff-snapshot",
        run: |args, _io| {
            dev_workflow_platform::diff_snapshot::signals::adopt_inherited_pipe(
                dev_workflow_platform::environment_guard::inherited_sigpipe(),
            );
            Ok(dev_workflow_core::CommandOutput {
                stdout: Vec::new(),
                stderr: Vec::new(),
                code: diff_snapshot::main_entry_with(args.to_vec()),
            })
        },
    },
];

/// 出力を返さず、終了コードだけを渡す最終出力。
fn exit_only(code: u8) -> dev_workflow_core::CommandOutput {
    dev_workflow_core::CommandOutput {
        stdout: Vec::new(),
        stderr: Vec::new(),
        code: dev_workflow_core::ExitCode::new(code),
    }
}

/// 製品の bin のテストのビルドだけで使う、登録表の名前と呼出し口だけの置き換え(D2 の決めたことの 10)。
#[cfg(test)]
mod environment_guard {
    #[derive(Clone, Copy)]
    pub enum Form {
        Direct,
        Held,
    }

    pub fn run_product(_args: &[std::ffi::OsString], form: Form) -> u8 {
        match form {
            Form::Direct => 200,
            Form::Held => 201,
        }
    }
}

/// 製品の bin のテストのビルドだけで使う、登録表の名前と呼出し口だけの置き換え(D2 の決めたことの 10)。
#[cfg(test)]
mod loop_state {
    pub fn main(_args: &[std::ffi::OsString]) -> u8 {
        202
    }
}

/// 製品の bin のテストのビルドだけで使う、登録表の名前と呼出し口だけの置き換え(D3)。
#[cfg(test)]
mod implement_guard {
    pub fn main_entry(args: &[std::ffi::OsString]) -> u8 {
        assert_eq!(args, ["argument"]);
        203
    }
}

/// 製品の bin のテストのビルドだけで使う、登録表の名前と呼出し口だけの置き換え(D3)。
#[cfg(test)]
mod diff_snapshot {
    pub fn main_entry_with(argv: Vec<std::ffi::OsString>) -> dev_workflow_core::ExitCode {
        assert_eq!(argv, ["argument"]);
        dev_workflow_core::ExitCode::new(204)
    }
}
