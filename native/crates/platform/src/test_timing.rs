//! 機械の一時的な遅れを、製品の誤りと取り違えないための、単体テストの補助(#618・#623)。
//!
//! 測り直すのは、時間の条件が外れた回と、子が期限の中で進めなかった回だけ。最初の 1 回を含めて 3 回まで。

use std::time::{Duration, Instant};

/// 流し直したことを、合格のときも見えるように、標準エラーへ直に書く(`eprintln!` は、合格したテストの分が出ない)。
pub(crate) fn remeasured(reason: &str) {
    use std::io::Write as _;
    let _ = std::io::stderr().write_all(format!("流し直す: {reason}\n").as_bytes());
}

/// 期限が切れた段と、それまでの出力を、旧 `subprocess.run` の側と同じ字面にする。
pub(crate) fn stage_line(waiting: bool, stdout: Vec<u8>) -> String {
    let output = if stdout.is_empty() {
        "None".to_string()
    } else {
        let text = String::from_utf8(stdout).unwrap();
        format!("b'{}'", text.replace('\n', "\\n"))
    };
    format!("{} {output}", if waiting { "waiting" } else { "reading" })
}

/// 期限切れの 3 つの形を、旧 `subprocess.run` と比べる。`python` は script と引数を受けて標準出力を返す。
/// `ours` は sh の文と期限を受けて `stage_line` の字面を返す。
///
/// 子が期限の中で出力を閉じる(書く)所まで進めなかった回と、終わりが期限から 1 秒以上遅れた回だけ、両方を、
/// 延ばした期限で流し直す。ほかの字面の違いと、期限より早い終わりは、その場で落ちる。
pub(crate) fn assert_timeout_stages(
    python: impl Fn(&str, &[&[u8]]) -> Vec<u8>,
    ours: impl Fn(&str, Duration) -> String,
) {
    // 孫が持つ pipe を待つ誤りは、眠りの 30 秒で見つかる。
    let cases = [
        ("sleep 30", "reading None"),
        ("exec >&- 2>&-; sleep 30", "waiting None"),
        ("sleep 30 & echo started", "reading b'started\\n'"),
    ];
    let script = "import subprocess, sys\nlimit = float(sys.argv[1])\ntry:\n    subprocess.run(['sh', '-c', sys.argv[2]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=limit)\n    print('done')\nexcept subprocess.TimeoutExpired as e:\n    print('reading' if e.timeout == limit else 'waiting', repr(e.output))\n";
    for (case, wanted) in cases {
        let mut reasons = Vec::new();
        for seconds in ["1.0", "4.0", "12.0"] {
            let args = [seconds.as_bytes(), case.as_bytes()];
            let old = String::from_utf8(python(script, &args)).unwrap();
            let limit = Duration::from_secs_f64(seconds.parse().unwrap());
            let started = Instant::now();
            let new = ours(case, limit);
            let elapsed = started.elapsed();
            assert!(elapsed >= limit, "{case}: {elapsed:?}");
            let sides = [("旧版", old.trim_end()), ("Rust", new.as_str())];
            for (side, line) in sides {
                assert!(
                    line == wanted || line == "reading None",
                    "{case}: {side}: {line}"
                );
            }
            let behind: Vec<&str> = sides
                .iter()
                .filter(|(_, line)| *line != wanted)
                .map(|(side, _)| *side)
                .collect();
            let late = elapsed >= limit + Duration::from_secs(1);
            if behind.is_empty() && !late {
                break;
            }
            let reason = format!(
                "{case}: 期限 {seconds} 秒: 子が進めなかった側 {behind:?}・Rust の終わりまで {elapsed:?}"
            );
            remeasured(&reason);
            reasons.push(reason);
        }
        assert!(reasons.len() < 3, "{reasons:?}");
    }
}
