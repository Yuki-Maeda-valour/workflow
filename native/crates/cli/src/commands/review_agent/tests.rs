//! R4X-4 と、R4X-5 の正規化の手前まで(正規化は `normalize/tests.rs`)の単体テスト。旧版との比較で見えない部分
//! (行の表・字の写し・組み立ての規則・時刻帯の決定・Mac のフォルダの固定・旧版を止められない隙間・起動の手前の信号・
//! 起動する並びの照らし合わせ・一時フォルダの型)と、大きな入力の時間を確かめる。
//! 共用の部品も、`review_agent` の側の固定値と、各側に残した関数を通して、ここでもう一度確かめる。
//! 補助の関数と、両側で同じテスト(行の表・置き場・罠・時刻帯)は `common_tests`。
use super::bash_text::{BashCodeset, BashText};
use super::common_tests::{
    Capture, bytes, in_child_at, lock, mo, no_data, read_many_fifos, ready_shell, set_mode,
    shell_with, some_data, tempdir, written,
};
use super::shell::{Exit, Shell};
use super::*;

pub(super) const OLD: &[u8] =
    include_bytes!("../../../../../../plugins/dev-workflow/skills/do-task/scripts/review-agent.sh");
const NAMES: &str = include_str!("../../../../../ci/review_agent_fixtures/names.json");

/// 子のテスト実行物に渡す印(値はテストの名前)。
pub(super) const CHILD: &str = "R4X4_UNIT_CHILD";
/// 作業フォルダの名前の先頭。
pub(super) const TEMPORARY: &str = "r4x4-test";

/// 差し替えに気付いて止まる道のうち、この側にだけ在る物(無い)。
pub(super) const REPLACED_FIRST: &[(&str, Replaced)] = &[];
type Replaced = fn(&mut Shell, &mut Context, &std::path::Path) -> Option<Exit>;

/// ログの置き場を開くところまでの準備(起動時の cwd は、今のフォルダ)。
pub(super) fn ready(shell: &mut Shell) -> Context {
    Context {
        phys_pwd: ready_shell(shell),
        ..Context::default()
    }
}

/// 記録の頭を書くための値。
pub(super) fn head_context(_world: &World) -> Context {
    Context::default()
}

/// プロンプトを読んで長さを数える所。
pub(super) fn size_of_prompt(shell: &mut Shell, context: &Context) -> Option<Exit> {
    prompt::run(shell, context).err()
}

/// 旧版の行(1 から数える)。
fn old_lines() -> Vec<&'static [u8]> {
    OLD.split_inclusive(|b| *b == b'\n').collect()
}

fn owned(words: &[&[u8]]) -> Vec<Vec<u8>> {
    words.iter().map(|word| word.to_vec()).collect()
}

fn utf8() -> BashText {
    BashText::fixed(BashCodeset::Utf8)
}

#[test]
fn usage_and_schema_copies_match_old_lines() {
    let lines = old_lines();
    assert_eq!(args::USAGE, lines[1..71].concat().as_slice());
    // 使い方は 71 行目まで(290 行の `sed`)。
    assert_eq!(prompt::schema_block(), {
        let mut block = lines[104..108].concat();
        assert_eq!(block.pop(), Some(b'\n'));
        block
    });
    assert_eq!(lines[108], b"SCHEMA_EOF\n");
    assert_eq!(lines[sites::SCHEMA_END as usize - 1], b")\"\n");
}

#[test]
fn default_table_matches_old_lines() {
    for table in state::TABLE {
        for text in [table.command, table.readonly_flag] {
            let found = old_lines()
                .iter()
                .any(|line| line.windows(text.len()).any(|w| w == text));
            assert!(found, "{}", String::from_utf8_lossy(text));
        }
        // 既定のコマンドは、いつも自分の読み取り専用フラグを含む。
        let (mut shell, _, _guard) = shell_with(None);
        let cmd = state::build_cmd(&mut shell, table.command, b"p");
        let flag = state::read_tokens(&mut shell, sites::READ_FLAG, table.readonly_flag);
        assert!(common_record::words_in_argv(&cmd.unwrap(), &flag.unwrap()));
    }
    assert!(common_state::lookup(b"x").is_none());
}

/// `names.json` の 1 つの一覧。
fn names(key: &str) -> Vec<Vec<u8>> {
    let start = NAMES.find(&format!("\"{key}\": [")).unwrap();
    let list = NAMES.get(start..).unwrap().split_once('[').unwrap().1;
    // 名前に `[` と `]` が入るので、引用符の外の `]` で終わりを見る。
    let mut out = Vec::new();
    let mut rest = list;
    while let Some(after) = rest.trim_start_matches([',', ' ']).strip_prefix('"') {
        let (name, next) = after.split_once('"').unwrap();
        out.push(name.as_bytes().to_vec());
        rest = next;
    }
    assert!(rest.starts_with(']'), "{key}");
    out
}

#[test]
fn command_v_tables_match_the_fixed_names() {
    for (key, table, count) in [
        ("builtins", judge::BUILTINS, 61),
        ("keywords", judge::KEYWORDS, 22),
        ("functions_before", judge::FUNCTIONS, 30),
    ] {
        assert_eq!(names(key), owned(table), "{key}");
        assert_eq!(table.len(), count, "{key}");
    }
    // 871 行より後の関数は、まだ見つからない。
    for name in names("functions_after") {
        assert!(!judge::FUNCTIONS.contains(&name.as_slice()));
    }
}

#[test]
fn schema_length_depends_on_the_codeset() {
    let schema = prompt::schema_block();
    for (codeset, count) in [
        (BashCodeset::Ascii, 898),
        (BashCodeset::Utf8, 534),
        (BashCodeset::EucJp, 827),
    ] {
        let Some(text) = BashText::fixed_if_supported(codeset) else {
            continue;
        };
        assert_eq!(text.count_characters(schema), count, "{codeset:?}");
        assert_eq!(
            prompt::assemble(&text, b"x", &[]).window,
            count + 4096,
            "{codeset:?}"
        );
    }
}

#[test]
fn prompt_is_assembled_like_the_old_script() {
    let schema = prompt::schema_block();
    let text = utf8();
    let join = |parts: &[&[u8]]| parts.concat();
    let end = join(&[b"\n\n", schema]);
    let (added, moved) = ("付与", "入力末尾の既存ブロックを除去して付与");
    let wide = "\u{3000}".as_bytes();
    for (label, input, body, note) in [
        ("空", b"".to_vec(), b"".to_vec(), added),
        (
            "末尾の空白は残る",
            b"x \n".to_vec(),
            b"x \n".to_vec(),
            added,
        ),
        ("既存", join(&[b"x\n\n", schema]), b"x\n\n".to_vec(), moved),
        (
            "既存と空白",
            join(&[b"x\n\n", schema, b" \t\n", wide]),
            b"x\n\n".to_vec(),
            moved,
        ),
        (
            "2 つなら最後の 1 つだけ",
            join(&[schema, b"\n", schema]),
            join(&[schema, b"\n"]),
            moved,
        ),
        (
            "後ろに本文",
            join(&[schema, b"x"]),
            join(&[schema, b"x"]),
            added,
        ),
    ] {
        let made = prompt::assemble(&text, &input, &[]);
        assert_eq!(made.prompt, join(&[&body, &end]), "{label}");
        assert_eq!(made.note, note, "{label}");
    }
    // 窓(534 + 4096 字)より後ろへ、末尾の空白で押し出されたブロックは残る。境目の 1 字で変わる。
    for (spaces, note) in [(4096, moved), (4097, added)] {
        let input = join(&[b"x", schema, &vec![b' '; spaces]]);
        assert_eq!(prompt::assemble(&text, &input, &[]).note, note, "{spaces}");
    }
    // `\` をまたいで 1 字になる形は、ブロックを取り除いたときだけ `\` の後ろへ移る(旧版で測った値)。
    let far = vec![b'y'; 5000];
    let euc = BashText::fixed_if_supported(BashCodeset::EucJp);
    for (text, split, moved_split) in [
        (
            Some(&text),
            &b"x\xe3\\\x80\x81"[..],
            &b"x\\\xe3\x80\x81"[..],
        ),
        (
            euc.as_ref(),
            b"x\xa4\\\xa2",
            // 書式の指示が EUC-JP では不正なバイトを含むので、旧版もバイトのまま扱う。
            b"x\xa4\\\xa2",
        ),
    ] {
        let Some(text) = text else {
            continue;
        };
        for (label, input, body, note) in [
            (
                "既存",
                join(&[split, &end]),
                join(&[moved_split, b"\n\n"]),
                moved,
            ),
            (
                "既存と空白",
                join(&[split, &end, b" \t\n"]),
                join(&[moved_split, b"\n\n"]),
                moved,
            ),
            ("ブロックが無い", split.to_vec(), split.to_vec(), added),
            (
                "末尾が空白だけ",
                join(&[split, b" \n"]),
                join(&[split, b" \n"]),
                added,
            ),
            (
                "窓の外",
                join(&[split, &far, &end]),
                join(&[split, &far, b"\n\n"]),
                moved,
            ),
        ] {
            let made = prompt::assemble(text, &input, &[]);
            assert_eq!(made.prompt, join(&[&body, &end]), "{split:?} {label}");
            assert_eq!(made.note, note, "{split:?} {label}");
            let blocks = made.prompt.windows(schema.len()).filter(|w| *w == schema);
            assert_eq!(blocks.count(), 1, "{split:?} {label}");
        }
    }
    let targets = owned(&[b"a b", b"c"]);
    assert_eq!(
        prompt::assemble(&text, b"x", &targets).prompt,
        join(&[
            "x\n\n## レビュー対象(このパスだけを読む)\n- a b\n- c".as_bytes(),
            &end
        ])
    );
}

/// 値が決まらない形(値の始まりか `\` の直後の「切れた字 + `\`」)。本文の末尾に書式のブロックが在るとき、旧 bash は本文を
/// 壊す。Rust は渡された本文をそのまま残す(認めた差)。
#[test]
fn undecided_values_keep_the_given_prompt() {
    let schema = prompt::schema_block();
    let join = |parts: &[&[u8]]| parts.concat();
    let end = join(&[b"\n\n", schema]);
    let (added, moved) = ("付与", "入力末尾の既存ブロックを除去して付与");
    let form = b"\\\xe3\\".as_slice();
    let text = utf8();
    // 窓の中で、`E3 5C` と `\n\n` とブロックのほかに入る字の数。
    let room = text.count_characters(schema) + 4096 - text.count_characters(&end) - 2;
    let filled = |count: usize| [b"hh".as_slice(), form, &vec![b'y'; count]].concat();
    for space in [b"".as_slice(), b" "] {
        for (label, body, start) in [
            ("ブロックの直前", join(&[b"x", form]), None),
            (
                "窓の始まりが E3 5C",
                filled(room - space.len()),
                Some(b"\xe3\\y".as_slice()),
            ),
            (
                "窓の始まりが 5C E3 5C",
                filled(room - 1 - space.len()),
                Some(b"\\\xe3\\y"),
            ),
            (
                "窓の始まりが 5C",
                filled(room + 1 - space.len()),
                Some(b"\\yy"),
            ),
            ("窓の外", filled(6000), Some(b"yyy")),
            (
                "ブロックと同じ文が途中にも在る",
                join(&[b"x", &end, b"\n", form]),
                None,
            ),
        ] {
            let made = prompt::assemble(&text, &join(&[&body, &end, space]), &[]);
            assert_eq!(
                made.prompt,
                join(&[&body, b"\n\n", &end]),
                "{label} {space:?}"
            );
            assert_eq!(made.note, moved, "{label} {space:?}");
            assert_eq!(made.offset.is_some(), start.is_some(), "{label} {space:?}");
            if let Some(start) = start {
                assert!(made.tail.starts_with(start), "{label} {space:?}");
            }
        }
        // 1 字が `\` を 2 回またぐ形。EUC-JP でも本文は変わらない。
        let euc = BashText::fixed_if_supported(BashCodeset::EucJp);
        for (text, body) in [
            (Some(&text), b"x\xe3\\\x81\\\x81\x82".as_slice()),
            (Some(&text), b"x\xf0\\\x9f\\\x9f\x98\x80"),
            (euc.as_ref(), b"x\x8f\\\xa2\\\xa2\xaf"),
        ] {
            let Some(text) = text else {
                continue;
            };
            let made = prompt::assemble(text, &join(&[body, &end, space]), &[]);
            assert_eq!(made.prompt, join(&[body, b"\n\n", &end]), "{body:?}");
            assert_eq!(made.note, moved, "{body:?}");
        }
        // 末尾にブロックが無ければ、何も取り除かない。
        for body in [
            join(&[b"x", form, space]),
            join(&[b"x", &end, b"\n", form, b"z", space]),
        ] {
            let made = prompt::assemble(&text, &body, &[]);
            assert_eq!(made.prompt, join(&[&body, &end]), "{body:?}");
            assert_eq!(made.note, added, "{body:?}");
        }
    }
}

#[test]
fn undecided_values_in_the_prompt_do_not_change_the_command() {
    let end = [b"\n\n".as_slice(), prompt::schema_block()].concat();
    let text = utf8();
    let bodies = [
        b"plain".as_slice(),
        b"x\\\xe3\\",
        b"\xe3\\yz",
        b"\\\xe3\\ --ro x --approval-mode plan",
        b"x\xe3\\\x81\\\x81\x82",
        b"x\xf0\\\x9f\\\x9f\x98\x80",
    ]
    .map(|body| prompt::assemble(&text, &[body, &end].concat(), &[]).prompt);
    for (runner, template, flag, before, after, allowed) in [
        (
            "gemini",
            "",
            "",
            "gemini|--approval-mode|plan|-o|json|--prompt=",
            "",
            true,
        ),
        ("codex", "", "", "codex|exec|--sandbox|read-only|", "", true),
        (
            "mine",
            "mycli --ro x {prompt} z",
            "--ro x",
            "mycli|--ro|x|",
            "|z",
            true,
        ),
        (
            "mine",
            "mycli --ro -p={prompt} z",
            "--ro",
            "mycli|--ro|-p=",
            "|z",
            true,
        ),
        ("mine", "mycli {prompt}", "--ro x", "mycli|", "", false),
    ] {
        for body in &bodies {
            let (mut shell, _, _guard) = shell_with(None);
            shell.world.bash_codeset = Ok(utf8());
            shell.world.args.runner = runner.into();
            shell.world.args.command = template.into();
            shell.world.args.readonly_flag = flag.into();
            let mut context = Context::default();
            state::command_source(&mut shell, &mut context).unwrap();
            state::split_flag(&mut shell, &mut context).unwrap();
            let cmd = state::build_cmd(&mut shell, &context.template, body).unwrap();
            // 本文の部分のほかは、どの本文でも同じ。
            assert_eq!(
                cmd.join(&b'|'),
                [before.as_bytes(), body, after.as_bytes()].concat(),
                "{runner} {template}"
            );
            assert_eq!(
                common_record::words_in_argv(&cmd, &context.ro_tokens),
                allowed,
                "{runner} {template}"
            );
        }
    }
}

#[test]
fn removed_values_are_rebuilt_like_bash() {
    let euc = BashText::fixed_if_supported(BashCodeset::EucJp);
    let utf8 = utf8();
    // `\` をまたいで 1 字になるバイトは、`\` の後ろへ移る(基準の容器の bash 5.2.21 で測った値)。
    for (text, input, want) in [
        (
            Some(&utf8),
            &b" \xe3\\\x80\x80"[..],
            Some(&b" \\\xe3\x80\x80"[..]),
        ),
        (Some(&utf8), b"a\\b\\", Some(b"a\\b\\")),
        (Some(&utf8), b"a\xe3\\b", None),
        (Some(&utf8), b"a\xff", None),
        (Some(&utf8), b"a\xe3", None),
        (euc.as_ref(), b" \xa4\\\xa2", Some(b" \\\xa4\xa2")),
        // 値が決まらない形(bash は初期化していないメモリを使う)は、元のまま。
        (Some(&utf8), b"\\\xe3\\\\", None),
        // 1 字が `\` を 2 回またぐ形も、値が決まらない。
        (Some(&utf8), b"x\xe3\\\x81\\\x81\x82", None),
        (Some(&utf8), b"x\xf0\\\x9f\\\x9f\x98\x80", None),
        (euc.as_ref(), b"x\x8f\\\xa2\\\xa2\xaf", None),
    ] {
        let Some(text) = text else {
            continue;
        };
        assert_eq!(wide::rearranged(text, input).as_deref(), want, "{input:?}");
    }
    assert_eq!(
        judge::shown_command(&utf8, &owned(&[b"\xe3\\\x80\x80", b"b"])),
        b"\\\xe3\x80\x80 b"
    );
    // 1 字も削らなければ、並びは変わらない。
    let made = prompt::assemble(&utf8, b"x\xe3\\\x80\x81", &[]);
    assert_eq!(made.tail, b"x\xe3\\\x80\x81");
    let made = prompt::assemble(&utf8, b"x\xe3\\\x80\x81 ", &[]);
    assert_eq!(made.tail, b"x\\\xe3\x80\x81");
}

#[test]
fn lex_norm_follows_the_old_loop() {
    let text = utf8();
    for (input, want, segment) in [
        (&b"/a/./b//c/../d"[..], &b"/a/b/d"[..], Some(&b"d"[..])),
        (b"/..", b"/", Some(b"..")),
        (b"/a/../../b", b"/b", Some(b"b")),
        (b"/", b"/", None),
        (b"", b"/", None),
        (b"/x\n/y/", b"/x\n/y", Some(b"y")),
        (b"/w/\xe3\\\x80\x80/y", b"/w/\\\xe3\x80\x80/y", Some(b"y")),
    ] {
        assert_eq!(
            common_state::lex_norm(Some(&text), input),
            (want.to_vec(), segment.map(<[u8]>::to_vec)),
            "{input:?}"
        );
    }
}

#[test]
fn commands_are_built_and_shown_like_the_old_script() {
    let (mut shell, _, _guard) = shell_with(None);
    let mut build = |model: &[u8], template: &[u8], prompt: &[u8]| {
        shell.world.args.model = model.to_vec();
        state::build_cmd(&mut shell, template, prompt).unwrap()
    };
    assert_eq!(
        build(b"m", b"a -m {model} -p={prompt} z", b"P"),
        owned(&[b"a", b"-m", b"m", b"-p=P", b"z"])
    );
    // `--model` が無ければ、直前の選択肢も消す。本文の置き場が無ければ、最後に足す。
    assert_eq!(build(b"", b"a -m {model}", b"P"), owned(&[b"a", b"P"]));
    assert_eq!(build(b"", b"a m {model}", b"P"), owned(&[b"a", b"m", b"P"]));
    assert_eq!(build(b"", b"a", b"-P"), owned(&[b"a", b"--", b"-P"]));
    let text = utf8();
    let long = [b"a ".as_slice(), &[b'x'; 70]].concat();
    assert_eq!(
        judge::shown_command(&text, &[b"a".to_vec(), long.clone()]),
        [b"a \"".as_slice(), &long[..60], "…\"".as_bytes()].concat()
    );
}

/// 「`\`・途中で切れた字・`\`」の並びと、1 字が `\` を 2 回またぐ並び。旧 bash は、値を作り直すときに決まらないバイトを混ぜる(認めた差)。
fn cut_between_backslashes() -> Vec<(BashCodeset, Vec<u8>)> {
    let leads: [(BashCodeset, &[&[u8]]); 2] = [
        (BashCodeset::Utf8, &[b"\xe3", b"\xe3\x80", b"\xc2"]),
        (
            BashCodeset::EucJp,
            &[b"\xa4", b"\x8e", b"\x8f", b"\x8f\xb0"],
        ),
    ];
    let mut out = vec![
        (BashCodeset::Utf8, b"x\xe3\\\x81\\\x81\x82".to_vec()),
        (BashCodeset::Utf8, b"x\xf0\\\x9f\\\x9f\x98\x80".to_vec()),
        (BashCodeset::EucJp, b"x\x8f\\\xa2\\\xa2\xaf".to_vec()),
    ];
    for (codeset, leads) in leads {
        for lead in leads {
            for tail in [b"\\".as_slice(), b"\\\\", b"\\a"] {
                out.push((codeset, [b"\\", *lead, tail].concat()));
            }
        }
    }
    out
}

#[test]
fn cut_characters_between_backslashes_keep_the_given_command() {
    // 照合・起動・表示のどれも、渡した値と同じ 1 つの値を使う。
    for (codeset, value) in cut_between_backslashes() {
        if BashText::fixed_if_supported(codeset).is_none() {
            continue;
        }
        let joined = [b"--ro=".as_slice(), &value].concat();
        for (flag, tokens) in [
            // 1 語と 2 語。
            (joined.clone(), vec![joined.clone()]),
            (
                [b"--ro ".as_slice(), &value].concat(),
                vec![b"--ro".to_vec(), value.clone()],
            ),
        ] {
            let label = format!("{codeset:?} {value:?} {flag:?}");
            let template = [b"echo ".as_slice(), &value, b" ", &flag].concat();
            let (mut shell, out, _guard) = shell_with(None);
            shell.world.bash_codeset = Ok(BashText::fixed(codeset));
            shell.world.args.runner = b"mine".to_vec();
            shell.world.args.command.clone_from(&template);
            shell.world.args.readonly_flag.clone_from(&flag);
            let mut context = Context::default();
            state::command_source(&mut shell, &mut context).unwrap();
            state::split_flag(&mut shell, &mut context).unwrap();
            // 照合に使う値。
            assert_eq!(context.readonly_flag, flag, "{label}");
            assert_eq!(context.ro_tokens, tokens, "{label}");
            // 起動に使う値。
            let prompt = "<プロンプト>".as_bytes();
            let cmd = state::build_cmd(&mut shell, &context.template, prompt).unwrap();
            let mut want = vec![b"echo".to_vec(), value.clone()];
            want.extend(tokens);
            want.push(prompt.to_vec());
            assert_eq!(cmd, want, "{label}");
            // 表示する値: 引用した起動コマンド・実行記録・dry-run の出力。
            let shown = [&template, b" ".as_slice(), prompt].concat();
            record::head(&mut shell, &context).unwrap();
            let resolved = judge::run(&mut shell, &context).unwrap().resolved;
            assert_eq!(resolved, shown, "{label}");
            assert_eq!(
                common_record::dry_run(&mut shell, None, &resolved),
                Exit::Code(0)
            );
            assert_eq!(
                written(&out, 1),
                [&shown, b"\n".as_slice()].concat(),
                "{label}"
            );
            let log = written(&out, stdio::LOG_FD);
            let lines: Vec<&[u8]> = log.split(|b| *b == b'\n').collect();
            for line in [
                ["- 読み取り専用フラグ: ".as_bytes(), &flag].concat(),
                ["- 解決後のコマンド: `".as_bytes(), &shown, b"`"].concat(),
                [
                    "- 読み取り専用フラグ(argv 照合): '".as_bytes(),
                    &flag,
                    "' を確認".as_bytes(),
                ]
                .concat(),
            ] {
                assert!(lines.contains(&line.as_slice()), "{label}: {line:?}");
            }
        }
        // フラグが起動コマンドに無い形(1 つ目は値の側だけが違う): 判定は不可になる。
        for (command, flag) in [
            (
                b"echo --ro x".to_vec(),
                [b"--ro ".as_slice(), &value].concat(),
            ),
            ([b"echo ".as_slice(), &value].concat(), b"--ro".to_vec()),
        ] {
            let (mut shell, out, _guard) = shell_with(None);
            shell.world.bash_codeset = Ok(BashText::fixed(codeset));
            shell.world.args.runner = b"mine".to_vec();
            shell.world.args.command = command;
            shell.world.args.readonly_flag.clone_from(&flag);
            let mut context = Context::default();
            state::command_source(&mut shell, &mut context).unwrap();
            state::split_flag(&mut shell, &mut context).unwrap();
            let ended = judge::run(&mut shell, &context);
            assert_eq!(ended.err(), Some(Exit::Code(5)), "{value:?} {flag:?}");
            let line = [
                "ERROR [no-readonly] 起動コマンドの argv に読み取り専用フラグ '".as_bytes(),
                &flag,
                "' が無い".as_bytes(),
            ]
            .concat();
            assert!(written(&out, 2).starts_with(&line), "{value:?} {flag:?}");
        }
        // 実行ファイルの名前にしたとき: 見つからない文にも、渡した値がそのまま出る。
        let (mut shell, out, _guard) = shell_with(None);
        shell.world.bash_codeset = Ok(BashText::fixed(codeset));
        shell.world.args.runner = b"mine".to_vec();
        let context = Context {
            template: [&value, b" --ro".as_slice()].concat(),
            ..Context::default()
        };
        let ended = judge::run(&mut shell, &context);
        assert_eq!(ended.err(), Some(Exit::Code(3)), "{value:?}");
        assert!(
            written(&out, 2).starts_with(
                &[
                    "ERROR [not-found] ランナー 'mine' の実行ファイル '".as_bytes(),
                    &value,
                    "' が PATH に無い".as_bytes(),
                ]
                .concat()
            ),
            "{value:?}"
        );
    }
}

#[test]
fn cut_characters_between_backslashes_keep_the_given_log_file() {
    let name = "cut_characters_between_backslashes_keep_the_given_log_file";
    if !in_child_at(module_path!(), name, "cut-log", |dir| dir.to_path_buf()) {
        return;
    }
    let root = bytes(&std::env::current_dir().unwrap());
    for (index, (codeset, value)) in cut_between_backslashes().into_iter().enumerate() {
        if BashText::fixed_if_supported(codeset).is_none() {
            continue;
        }
        let label = format!("{codeset:?} {value:?}");
        let dir = [format!("d{index}/").as_bytes(), &value].concat();
        let given = [&dir, b"/".as_slice(), &value].concat();
        let want = [&root, b"/".as_slice(), &given].concat();
        let (mut shell, out, _guard) = shell_with(None);
        shell.world.bash_codeset = Ok(BashText::fixed(codeset));
        let mut context = ready(&mut shell);
        shell.world.args.log_file.clone_from(&given);
        common_state::log_file(&mut shell, &mut context).unwrap();
        assert_eq!(context.log_dir, [&root, b"/".as_slice(), &dir].concat());
        assert_eq!(context.log_name, value, "{label}");
        assert_eq!(context.log_norm, want, "{label}");
        // Mac のファイルシステムは UTF-8 でない名前を作れないので、置き場の値までを見る。
        if cfg!(target_os = "macos") {
            continue;
        }
        log_place::open(&mut shell, &context).unwrap();
        record::head(&mut shell, &context).unwrap();
        shell.flush_all();
        // NOTE に出る場所。
        assert_eq!(
            written(&out, 2),
            ["NOTE: ログ: ".as_bytes(), &want, b"\n"].concat(),
            "{label}"
        );
        // 書いた場所: 渡した名前の 1 つだけで、中身は実行記録。
        let made = |at: &[u8]| -> Vec<Vec<u8>> {
            std::fs::read_dir(std::path::Path::new(
                <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(at),
            ))
            .unwrap()
            .map(|entry| entry.unwrap().file_name().as_encoded_bytes().to_vec())
            .collect()
        };
        assert_eq!(made(format!("d{index}").as_bytes()), [value.clone()]);
        assert_eq!(made(&dir), [value.clone()], "{label}");
        let path = <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(&want);
        let log = std::fs::read(path).unwrap();
        assert!(log.starts_with("# 外部ランナー実行記録: ".as_bytes()));
        assert_eq!(log, written(&out, stdio::LOG_FD), "{label}");
    }
    println!("CHILD-OK");
}

#[test]
fn a_cut_character_before_a_newline_gives_one_argv_to_judge_launch_and_show() {
    // 途中で切れた字は、続く改行を越えて読まれる(基準の bash 5.2.21 で測った。この読み方に固定する)。改行の後ろの語も、
    // 判定・起動・表示のどれにも同じ並びで入る。`--yolo` のような語を断る確かめは、旧版に無い。
    let dir = tempdir("one-argv");
    std::fs::write(dir.join("mycli"), b"").unwrap();
    set_mode(&dir.join("mycli"), 0o755);
    let shown_prompt = "<プロンプト>".as_bytes();
    let body = "本文 です\n二行目".as_bytes();
    let inputs: [(&[u8], &[&[u8]]); 3] = [
        (
            b"mycli \xe3\n--ro x {prompt}",
            &[b"mycli", b"\xe3", b"--ro", b"x"],
        ),
        (
            b"mycli --ro \xe3\n--yolo {prompt}",
            &[b"mycli", b"--ro", b"\xe3", b"--yolo"],
        ),
        // gettext の無い Mac の bash(比べる相手にしない)が終了値 5 で止まる形。`--ro` は 1 つの引数として入っている。
        (b"mycli \xe3\n--ro", &[b"mycli", b"\xe3", b"--ro"]),
    ];
    let mut results = Vec::new();
    for (template, words) in inputs {
        let (mut shell, out, _guard) = shell_with(None);
        shell.world.bash_codeset = Ok(utf8());
        shell.world.path = Some(bytes(&dir));
        shell.world.args.runner = b"mine".to_vec();
        shell.world.args.command = template.to_vec();
        shell.world.args.readonly_flag = b"--ro".to_vec();
        let mut context = Context::default();
        state::command_source(&mut shell, &mut context).unwrap();
        state::split_flag(&mut shell, &mut context).unwrap();
        record::head(&mut shell, &context).unwrap();
        // 判定と、解決後のコマンドの行。
        let resolved = judge::run(&mut shell, &context).map(|judged| judged.resolved);
        // 並びを組み立てたのは 1 回だけ(組み立てるたびに、`bc_words` が配列になった印が 1 つ増える)。
        let built = |shell: &Shell| {
            let arrays = &shell.world.arrays;
            arrays.iter().filter(|name| **name == "bc_words").count()
        };
        let once = built(&shell);
        // 起動の手前で組み上がる並び(判定と同じ関数と同じ値から。違うのは本文だけ)。
        let launched = state::build_cmd(&mut shell, &context.template, body);
        if let Ok(resolved) = &resolved {
            let _ = common_record::dry_run(&mut shell, None, resolved);
        }
        results.push((
            words,
            resolved,
            once,
            launched,
            written(&out, 1),
            written(&out, stdio::LOG_FD),
        ));
    }
    std::fs::remove_dir_all(&dir).unwrap();
    for (words, resolved, once, launched, stdout, log) in results {
        let mut argv = owned(words);
        argv.push(shown_prompt.to_vec());
        let shown = argv.join(&b' ');
        assert_eq!(resolved, Ok(shown.clone()), "{words:?}");
        assert_eq!(once, 1, "{words:?}");
        assert_eq!(stdout, [&shown, b"\n".as_slice()].concat(), "{words:?}");
        let line = ["- 解決後のコマンド: `".as_bytes(), &shown, b"`"].concat();
        assert_eq!(
            log.split(|b| *b == b'\n').filter(|l| *l == line).count(),
            1,
            "{words:?}"
        );
        argv.pop();
        argv.push(body.to_vec());
        assert_eq!(launched, Ok(argv.clone()), "{words:?}");
        assert!(common_record::words_in_argv(&argv, &owned(&[b"--ro"])));
    }
}

#[test]
fn readonly_flag_must_be_in_the_argv() {
    let cmd = owned(&[b"foo", b"--mode", b"ask", b"--a=b=c", b"--mode=plan"]);
    for (tokens, want) in [
        (owned(&[b"--mode", b"ask"]), true),
        (owned(&[b"--mode", b"plan"]), true),
        (owned(&[b"ask", b"--mode"]), false),
        // `a=b` の形は、2 語のときだけ認める。
        (owned(&[b"--a", b"b", b"c"]), false),
        (owned(&[b"--mod"]), false),
        (Vec::new(), false),
    ] {
        assert_eq!(
            common_record::words_in_argv(&cmd, &tokens),
            want,
            "{tokens:?}"
        );
    }
}

#[test]
fn unsupported_codeset_stops_with_20_before_the_log() {
    // 名前に制御文字を入れた地域設定のデータ。
    let (mut shell, out, _guard) = shell_with(None);
    shell.world.bash_codeset = Err(UnsupportedCodeset {
        name: b"X\x1b[31m\n\xe3".to_vec(),
        unusable: false,
    });
    let mut context = Context {
        readonly_flag: b"--ro".to_vec(),
        ..Context::default()
    };
    let ended = state::split_flag(&mut shell, &mut context);
    assert_eq!(ended.err(), Some(Exit::Code(20)));
    assert_eq!(
        String::from_utf8(written(&out, 2)).unwrap(),
        "ERROR [codeset] この地域設定の文字コード 'X?[31m??' では動かない。UTF-8 の地域設定を付けて実行する(例: LC_ALL=C.UTF-8。Mac は LC_ALL=en_US.UTF-8)\n"
    );
    assert!(written(&out, stdio::LOG_FD).is_empty());
}

#[test]
fn an_unverified_locale_stops_only_when_a_judged_value_is_not_ascii() {
    let ascii: [&[u8]; 3] = [b"--mode ro", b"mycli -m {model} --mode ro", b"m1"];
    let japanese = "読む".as_bytes();
    for changed in [None, Some(0), Some(1), Some(2)] {
        let mut values = ascii;
        if let Some(index) = changed {
            values[index] = japanese;
        }
        for unverified in [true, false] {
            let (mut shell, out, _guard) = shell_with(None);
            let text = BashText::fixed(BashCodeset::Utf8);
            shell.world.bash_codeset = Ok(if unverified {
                text.into_unverified()
            } else {
                text
            });
            shell.world.args.model = values[2].to_vec();
            let mut context = Context {
                readonly_flag: values[0].to_vec(),
                template: values[1].to_vec(),
                ..Context::default()
            };
            let ended = state::split_flag(&mut shell, &mut context);
            let label = format!("{changed:?} {unverified}");
            let shown = String::from_utf8(written(&out, 2)).unwrap();
            if unverified && changed.is_some() {
                assert_eq!(ended.err(), Some(Exit::Code(20)), "{label}");
                assert!(shown.starts_with("ERROR [codeset] LOCPATH の"), "{label}");
                assert!(shown.ends_with("LC_ALL=C を付けて実行する\n"), "{label}");
                assert!(!shown.contains("読む"), "{label}");
            } else {
                assert_eq!((ended.is_ok(), shown.as_str()), (true, ""), "{label}");
            }
            assert!(written(&out, stdio::LOG_FD).is_empty());
        }
    }
}

#[test]
fn child_environment_drops_arrays_and_fixes_the_line() {
    let environment = |raw: &[&[u8]], arrays: &[&'static str]| {
        let mut world = World::new(owned(raw));
        world.arrays.extend(arrays);
        world
            .child_environment(612, b"/o/basename", &[], (0, 0))
            .iter()
            .map(|entry| String::from_utf8_lossy(entry).into_owned())
            .collect::<Vec<String>>()
    };
    let has = |list: &[String], entry: &str| list.iter().any(|item| item == entry);
    // 配列になる前は渡り、なった後は渡らない。始めからの配列は渡らない。
    let raw: [&[u8]; 4] = [b"ln_out=a", b"bc_words=b", b"TARGETS=c", b"LINENO=x"];
    let before = environment(&raw, &[]);
    assert!(has(&before, "ln_out=a") && has(&before, "bc_words=b"));
    assert!(!before.iter().any(|item| item.starts_with("TARGETS=")));
    let after = environment(&raw, &["ln_out", "bc_words"]);
    assert!(!after.iter().any(|item| item.starts_with("ln_out=")));
    assert!(!after.iter().any(|item| item.starts_with("bc_words=")));
    // `LINENO` は、環境の表を最後に作り直した行。
    assert!(has(&environment(&[b"LINENO=x"], &[]), "LINENO=0"));
    assert!(has(
        &environment(&[b"LINENO=x", b"LC_ALL=C"], &[]),
        "LINENO=110"
    ));
}

#[test]
fn large_prompts_take_time_in_proportion_to_their_length() {
    // 末尾の空白を 1 字ずつ削る所が長さの 2 乗になると、終わらない大きさ。
    let schema = prompt::schema_block();
    for codeset in [BashCodeset::Utf8, BashCodeset::EucJp, BashCodeset::Ascii] {
        let Some(text) = BashText::fixed_if_supported(codeset) else {
            continue;
        };
        for (label, input) in [
            ("空白", vec![b' '; 2 << 20]),
            ("逆斜線", vec![b'\\'; 2 << 20]),
            ("切れた字", b"\xe3\\".repeat(1 << 20)),
            (
                "本文とブロックと空白",
                [&vec![b'x'; 2 << 20], schema, &vec![b' '; 4000]].concat(),
            ),
        ] {
            let started = std::time::Instant::now();
            let made = prompt::assemble(&text, &input, &[]);
            assert!(made.prompt.ends_with(schema));
            let took = started.elapsed();
            println!("{codeset:?} {label}: {} バイト {took:?}", input.len());
            assert!(took.as_secs() < 30, "{codeset:?} {label}: {took:?}");
        }
    }
}

#[test]
fn the_launched_command_matches_the_judged_one() {
    let placeholder = judge::PLACEHOLDER.as_bytes();
    // 起動コマンド × 本文(`-` で始まる形も)。どちらの並びも、同じ関数から作る。
    let templates: [&[u8]; 6] = [
        b"echo --ro",
        b"echo --ro {prompt}",
        b"echo --ro -p={prompt}",
        b"echo --ro --prompt={prompt} x",
        "echo --ro <プロンプト>".as_bytes(),
        "echo --ro -p=<プロンプト> {prompt}".as_bytes(),
    ];
    let prompts: [&[u8]; 6] = [b"x", b"-x", b"--", b"", b"--ro", placeholder];
    for template in templates {
        for prompt in prompts {
            let (mut shell, _, _guard) = shell_with(None);
            shell.world.bash_codeset = Ok(utf8());
            let judged = state::build_cmd(&mut shell, template, placeholder).unwrap();
            let actual = state::build_cmd(&mut shell, template, prompt).unwrap();
            let label = format!("{} / {}", text_of(template), text_of(prompt));
            assert!(judge::same_command(&judged, &actual, prompt), "{label}");
            // 語を 1 つ足す・落とす・替えると、違う並びになる。
            let extra = [actual.clone(), vec![b"y".to_vec()]].concat();
            assert!(!judge::same_command(&judged, &extra, prompt), "{label}");
            let mut fewer = actual.clone();
            fewer.remove(1);
            assert!(!judge::same_command(&judged, &fewer, prompt), "{label}");
            let mut other = actual.clone();
            other[1] = b"--rw".to_vec();
            assert!(!judge::same_command(&judged, &other, prompt), "{label}");
        }
    }
    let words = |words: &[&str]| -> Vec<Vec<u8>> {
        words.iter().map(|word| word.as_bytes().to_vec()).collect()
    };
    let judged = words(&["echo", "--ro", "<プロンプト>"]);
    // `--` を足せるのは、本文の直前の 1 つだけで、本文が `-` で始まるときだけ。
    for (actual, prompt, same) in [
        (words(&["echo", "--ro", "--", "-x"]), "-x", true),
        (words(&["echo", "--ro", "--", "x"]), "x", false),
        (words(&["echo", "--ro", "--", "--", "-x"]), "-x", false),
        (words(&["echo", "--", "--ro", "-x"]), "-x", false),
        (words(&["echo", "--ro", "y"]), "x", false),
    ] {
        assert_eq!(
            judge::same_command(&judged, &actual, prompt.as_bytes()),
            same,
            "{actual:?}"
        );
    }
}

fn text_of(value: &[u8]) -> String {
    String::from_utf8_lossy(value).into_owned()
}

#[test]
fn the_template_of_the_temporary_folder_follows_gnu_mktemp() {
    for (tmpdir, expect) in [
        (None, "/tmp/tmp."),
        (Some(""), "/tmp/tmp."),
        (Some("/tmp"), "/tmp/tmp."),
        (Some("/tmp/"), "/tmp/tmp."),
        (Some("/tmp//"), "/tmp/tmp."),
        (Some("a"), "a/tmp."),
        (Some("."), "./tmp."),
        (Some("/"), "/tmp."),
        (Some("//"), "//tmp."),
    ] {
        assert_eq!(
            text_of(&execute::temporary_prefix(tmpdir.map(str::as_bytes))),
            expect,
            "{tmpdir:?}"
        );
    }
}

#[test]
fn the_boundary_only_stops_when_a_signal_arrives() {
    let name = "the_boundary_only_stops_when_a_signal_arrives";
    if !in_child_at(module_path!(), name, "boundary", |dir| dir.to_path_buf()) {
        return;
    }
    let (mut shell, out, _guard) = shell_with(None);
    shell.set_signal_traps();
    assert_eq!(shell.stop_point(Point::Boundary, false), Ok(()));
    assert_eq!(written(&out, 2), b"");
    drop(_guard);
    // 起動の手前で信号を受けたら、中止の処理。
    for (signal, code) in [(os::SIGTERM, 143), (os::SIGHUP, 129), (os::SIGINT, 130)] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        shell.hook = Some(Box::new(move |point| {
            (point == Point::Boundary.name()).then_some(signal)
        }));
        assert_eq!(
            shell.stop_point(Point::Boundary, false),
            Err(Exit::Code(code))
        );
        let text = String::from_utf8(written(&out, 2)).unwrap();
        assert!(text.starts_with("ERROR [aborted] "), "{text}");
        os::clear_all_pending();
    }
    println!("CHILD-OK");
}

/// ASCII の地域設定で、近い字に変わりうる字を含む訳のときは、`cat` と `dirname` を自分で真似せずに道具へ任せる。
#[test]
fn cat_and_dirname_are_delegated_for_other_translations() {
    use super::locale::{Codeset, ToolLocale};
    use super::tools::{self, Tool};
    let dir = tempdir("delegate");
    let place = dir.join("xx/LC_MESSAGES");
    std::fs::create_dir_all(&place).unwrap();
    let help = b"Try '%s --help' for more information.\n";
    let delegated = |denied: &str, more: &str, codeset: Codeset| {
        let libc = mo("UTF-8", &[(b"Permission denied", denied.as_bytes())]);
        std::fs::write(place.join("libc.mo"), libc).unwrap();
        std::fs::write(
            place.join("coreutils.mo"),
            mo("UTF-8", &[(help, more.as_bytes())]),
        )
        .unwrap();
        let mut locale = ToolLocale::fixed(b"xx", &[b"xx"], codeset);
        locale.dirs = vec![dir.clone()];
        let cat = prompt::cat_error(&mut locale, b"p.md", os::errno::EACCES).is_err();
        (
            cat,
            tools::run(Tool::Dirname, &mut locale, b"dirname", &[b"-x"]).is_err(),
        )
    };
    let (kana, french) = ("許可がありません", "Permission non accordée");
    let (more, plus) = ("詳しくは '%s --help'\n", "Saisissez « %s --help »\n");
    assert_eq!(delegated(kana, more, Codeset::Ascii), (false, false));
    assert_eq!(delegated(french, more, Codeset::Ascii), (true, false));
    assert_eq!(delegated(kana, plus, Codeset::Ascii), (false, true));
    assert_eq!(delegated(french, plus, Codeset::Utf8), (false, false));
    std::fs::remove_dir_all(dir).unwrap();
}

/// `LINENO` と、もう 1 つの名前だけを受け継いだ変数の表。
fn variables(name: &str) -> variables::Variables {
    variables::Variables::new(vec![b"LINENO".to_vec(), name.as_bytes().to_vec()])
}

#[test]
fn the_environment_is_rebuilt_only_after_an_inherited_name_changes() {
    let mut values = variables("rc");
    values.set("help_rc", b"0");
    values.rebuild(100);
    assert_eq!(values.line(), 0);
    values.set("rc", b"0");
    values.rebuild(200);
    values.rebuild(300);
    assert_eq!(values.line(), 200);
    values.renew(400);
    assert_eq!(values.line(), 400);
}

#[test]
fn the_run_rebuilds_the_environment_on_the_line_of_each_road() {
    // 道 1: 起動の行。成功したときの `rt_rc` は代入されない。
    let mut values = variables("rt_rc");
    values.set("rt_secs", b"9");
    values.set("rt_rc", b"0");
    values.set("CHILD_PID", b"12");
    assert_eq!(values.line(), sites::RUN_TOOL.line);
    values.set("CHILD_PID", b"");
    values.set("rt_rc", b"0");
    assert!(!values.changed());
    values.set("rt_rc", b"3");
    assert!(values.changed());
    // 道 2: 起動の後の `rt_pid` は、次の `sleep` で効く。
    let mut values = variables("rt_pid");
    values.set("rt_secs", b"9");
    values.set("rt_pid", b"12");
    values.set("CHILD_PID", b"12");
    assert_eq!(values.line(), 0);
    values.rebuild(sites::RUN_SLEEP.line);
    assert_eq!(values.line(), sites::RUN_SLEEP.line);
    // `pkill` の行。
    let mut values = variables("kt_pid");
    values.set("kt_pid", b"12");
    assert_eq!(values.line(), sites::KILL_CHILDREN_LINE);
}

#[test]
fn the_log_place_knows_the_line_of_the_next_pwd() {
    let mut values = variables("LOG_FILE");
    values.set("PIN_LABEL", b"x");
    assert_eq!(values.place_line(), sites::PIN_BASE_PWD.line);
    values.set("pd_seg", b".claude");
    assert_eq!(values.place_line(), sites::PIN_SEG_PWD.line);
    assert!(!values.changed());
    values.set("ol_path", b"a.md");
    assert_eq!(values.place_line(), sites::PWD_BACK.line);
    assert!(values.changed());
    // 無い階層だけ、`mkdir` の行で作り直す。
    for (path, line) in [
        (b"/".as_slice(), 0),
        (b"/no/such/folder", sites::PIN_MKDIR.line),
    ] {
        let mut values = variables("pd_child");
        values.set("pd_child", path);
        assert_eq!(values.line(), line);
    }
}

#[test]
fn leaving_the_probe_reader_rebuilds_the_environment_on_the_calling_line() {
    let _guard = lock();
    for (name, changes) in [("PR_VAL", true), ("PR_SRC", true), ("rc", false)] {
        let mut shell = Shell::new(Box::new(Capture::default()));
        shell.world.args.runner = b"gemini".to_vec();
        shell.world.extra = variables(name);
        for (wanted, line) in [
            (super::output::Wanted::Model, sites::MODEL_PROBE.line),
            (super::output::Wanted::Version, sites::VERSION_PROBE.line),
        ] {
            assert!(execute::model_line(&mut shell, wanted).is_none());
            assert_eq!(shell.world.extra.line(), if changes { line } else { 0 });
            assert!(!shell.world.extra.changed(), "{name}");
        }
    }
}

#[test]
fn the_cleanup_sees_the_line_of_the_halted_block() {
    let written = bytes(&std::env::current_exe().unwrap());
    let line = |log: &[u8], output: &[u8]| {
        let mut world = World::new(owned(&[b"LINENO=x", b"CHILD_PID=v"]));
        world.extra.set("os_sig", b"TERM");
        world.extra.set("LOG_FD_OPEN", log);
        world.extra.set("RAW_OUT", output);
        world.touch("CHILD_PID");
        // 起動するときの名前は、見つけた絶対パスになる。
        let list = world.child_environment(sites::CLEANUP_RM.line, b"/usr/bin/rm", &[], (0, 0));
        let entry = list.iter().find(|entry| entry.starts_with(b"LINENO="));
        String::from_utf8(entry.unwrap().clone()).unwrap()
    };
    let (block, own) = (sites::BLOCK_CAT.line, sites::CLEANUP_RM.line);
    assert_eq!(line(b"1", &written), format!("LINENO={block}"));
    assert_eq!(line(b"0", &written), format!("LINENO={own}"));
    assert_eq!(line(b"1", b""), format!("LINENO={own}"));
}

#[test]
fn the_trace_number_is_judged_by_the_inherited_descriptors() {
    use std::os::fd::AsRawFd;
    let path = std::env::current_exe().unwrap();
    let read_only = std::fs::File::open(path).unwrap();
    let writable = std::fs::OpenOptions::new()
        .write(true)
        .open("/dev/null")
        .unwrap();
    let warning = |value: &str| {
        let imported = vec![(b"BASH_XTRACEFD".to_vec(), value.as_bytes().to_vec())];
        trace_fd_warning(&imported).map(|text| String::from_utf8(text).unwrap())
    };
    let invalid =
        |value: &str| format!("BASH_XTRACEFD: {value}: invalid value for trace file descriptor");
    let number = read_only.as_raw_fd().to_string();
    assert_eq!(
        warning(&number),
        Some(format!("BASH_XTRACEFD: {number}: cannot open as FILE"))
    );
    assert_eq!(warning(&writable.as_raw_fd().to_string()), None);
    assert_eq!(warning(""), None);
    for value in ["x", "-1", "2000000000"] {
        assert_eq!(warning(value), Some(invalid(value)));
    }
}

/// 席取りより前に `BASH_XTRACEFD` を調べることを、7〜9 番が閉じた子のプロセスで `main_entry` を呼んで確かめる。
#[test]
fn the_trace_number_is_judged_before_the_seats_are_taken() {
    const NAME: &str = "review_agent::tests::the_trace_number_is_judged_before_the_seats_are_taken";
    const MARK: &str = "R4X5_TRACE_NUMBER";
    if std::env::var_os(MARK).is_some() {
        for fd in 7..10 {
            assert_eq!(os::xtrace_fd(fd), None);
        }
        assert_eq!(main_entry(&["--runner".into()], None, None, None), 2);
        // 席は、調べた後に取れている(読み取り専用の `/dev/null`)。
        for fd in 7..10 {
            assert_eq!(os::xtrace_fd(fd), Some(false));
        }
        return;
    }
    for value in ["7", "8", "9"] {
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", NAME, "--test-threads=1", "--nocapture"])
            .env(MARK, "1")
            .env("BASH_XTRACEFD", value)
            .output()
            .unwrap();
        let text = String::from_utf8_lossy(&output.stderr).into_owned();
        assert!(output.status.success(), "{text}");
        let want = format!("BASH_XTRACEFD: {value}: invalid value for trace file descriptor");
        assert!(text.contains(&want), "{text}");
    }
}

// ---- 書き手が閉じる FIFO(#599) ----

fn read_prompts(data: fn(u64) -> Vec<u8>) {
    let (mut shell, _out, _guard) = shell_with(None);
    read_many_fifos(data, |path, round| {
        let read = prompt::read_all(&mut shell, &bytes(path)).unwrap();
        assert!(
            read == (data(round), None),
            "{round} 回目: {} バイト",
            read.0.len()
        );
    });
}

#[test]
fn prompt_ends_when_the_writer_closes_without_writing() {
    let name = "prompt_ends_when_the_writer_closes_without_writing";
    if in_child_at(
        module_path!(),
        name,
        "promptw",
        std::path::Path::to_path_buf,
    ) {
        read_prompts(no_data);
    }
}

#[test]
fn prompt_ends_when_the_writer_closes_after_writing() {
    let name = "prompt_ends_when_the_writer_closes_after_writing";
    if in_child_at(
        module_path!(),
        name,
        "prompta",
        std::path::Path::to_path_buf,
    ) {
        read_prompts(some_data);
    }
}
