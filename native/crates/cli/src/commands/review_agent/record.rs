//! 記録の頭(792〜811 行)。
use super::Context;
use super::common_record::{head_date, log_note, record_line};
use super::common_state;
use super::paths;
use super::shell::{Flow, Shell};
use super::sites;

/// `$(pwd)`(論理の cwd。無ければ getcwd)。
fn pwd(shell: &mut Shell) -> Vec<u8> {
    if let Some(cwd) = shell.world.place.logical.cwd.clone() {
        return paths::strip_newlines(cwd);
    }
    common_state::pwd_comsub(shell).unwrap_or_default()
}

/// 792〜811 行: `NOTE: ログ: …`・ログの記録の頭(10 個の `printf`)・上書きの NOTE。
// 行の並びと、環境を作り直す行は、`implement_agent` の側と違うので、各側に置く。
pub fn head(shell: &mut Shell, context: &Context) -> Flow<()> {
    log_note(shell)?;

    let args = shell.world.args.clone();
    let runner = args.runner.as_slice();
    record_line(
        shell,
        sites::HEAD_TITLE,
        &["# 外部ランナー実行記録: ".as_bytes(), runner, b"\n\n"],
    )?;
    shell.world.rebuild_environment(sites::HEAD_DATE.line);
    let date = head_date(shell)?;
    record_line(
        shell,
        sites::HEAD_DATE,
        &["- 実行日時: ".as_bytes(), &date, b"\n"],
    )?;
    shell.world.rebuild_environment(sites::HEAD_RUNNER.line);
    let known = if context.known { "あり" } else { "なし" };
    record_line(
        shell,
        sites::HEAD_RUNNER,
        &[
            "- ランナー: ".as_bytes(),
            runner,
            "(既定表: ".as_bytes(),
            known.as_bytes(),
            b")\n",
        ],
    )?;
    let approval = if args.command.is_empty() {
        "(上書きなし)"
    } else {
        "ユーザーの明示指定(profile 由来ではない)"
    };
    for (site, name, value) in [
        (
            sites::HEAD_SOURCE,
            "- コマンド出所: ",
            context.source.as_bytes(),
        ),
        (
            sites::HEAD_APPROVAL,
            "- 上書きの承認前提: ",
            approval.as_bytes(),
        ),
        (
            sites::HEAD_FLAG,
            "- 読み取り専用フラグ: ",
            &context.readonly_flag,
        ),
    ] {
        record_line(shell, site, &[name.as_bytes(), value, b"\n"])?;
    }
    let cwd = if args.cwd.is_empty() {
        shell.world.rebuild_environment(sites::HEAD_CWD.line);
        pwd(shell)
    } else {
        args.cwd.clone()
    };
    record_line(
        shell,
        sites::HEAD_CWD,
        &["- 実行ディレクトリ: ".as_bytes(), &cwd, b"\n"],
    )?;
    record_line(
        shell,
        sites::HEAD_PROMPT,
        &[
            "- プロンプトファイル: ".as_bytes(),
            &args.prompt_file,
            b"\n",
        ],
    )?;
    record_line(
        shell,
        sites::HEAD_TIMEOUT,
        &[
            "- タイムアウト: プローブ ".as_bytes(),
            &args.probe_timeout,
            " 秒 / 本実行 ".as_bytes(),
            &args.run_timeout,
            " 秒(TERM → ".as_bytes(),
            b"5",
            " 秒 → KILL)\n".as_bytes(),
        ],
    )?;
    shell.world.rebuild_environment(sites::HEAD_TARGETS.line);
    // `printf '%s '` なので、最後の対象の後ろにも空白が 1 つ残る。
    let targets = if args.targets.is_empty() {
        "(--target 指定なし)".as_bytes().to_vec()
    } else {
        args.targets
            .iter()
            .flat_map(|target| [target.as_slice(), b" "].concat())
            .collect()
    };
    record_line(
        shell,
        sites::HEAD_TARGETS,
        &["- 渡した対象: ".as_bytes(), &targets, b"\n"],
    )?;
    if !args.command.is_empty() {
        shell.echo_err(
            sites::OVERRIDE_NOTE,
            "NOTE: 起動コマンドを上書きしています(profile 由来ではなく、ユーザーの明示指定であることが前提)"
                .as_bytes(),
        )?;
    }
    Ok(())
}
