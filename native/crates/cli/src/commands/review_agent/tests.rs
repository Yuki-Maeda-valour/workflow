//! R4X-4 と、R4X-5 の正規化の手前まで(正規化は `normalize/tests.rs`)の単体テスト。旧版との比較で見えない部分(行の表・字の写し・組み立ての規則・時刻帯の決定・Mac のフォルダの固定・
//! 旧版を止められない隙間・起動の手前の信号・起動する並びの照らし合わせ・一時フォルダの型)と、大きな入力の時間を確かめる。
//! 共用の部品も、`review_agent` の側の固定値と写した関数を通して、ここでもう一度確かめる。
//! 補助の関数と、置き場・罠・時刻帯のテストは `implement_agent/tests.rs` の写し(1 か所へまとめるのは #582)。
use super::bash_text::{BashCodeset, BashText};
use super::shell::{Exit, Shell};
use super::stdio::Io;
use super::*;
use std::cell::RefCell;
use std::path::PathBuf;
use std::rc::Rc;

const OLD: &[u8] =
    include_bytes!("../../../../../../plugins/dev-workflow/skills/do-task/scripts/review-agent.sh");
const NAMES: &str = include_str!("../../../../../ci/review_agent_fixtures/names.json");

/// 受けた信号の印はプロセスの全体で1つなので、Shell を使う単体テストは1つずつ流す。
static SIGNALS: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn lock() -> std::sync::MutexGuard<'static, ()> {
    let guard = SIGNALS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    os::clear_all_pending();
    guard
}

/// 書き込みを覚える偽の書き先。`fail` は (fd, 何回目の write から失敗するか, errno)。`raise` は、書くたびに
/// 受けたことにする信号。
#[derive(Default)]
struct Capture {
    out: Rc<RefCell<Vec<(i32, Vec<u8>)>>>,
    fail: Option<(i32, usize, i32)>,
    count: usize,
    raise: Option<i32>,
    /// ログ(fd 7)へ結んだファイル。書いた物は `out` にも覚える。
    log: Option<std::fs::File>,
}

impl Io for Capture {
    fn write(&mut self, fd: i32, data: &[u8]) -> std::io::Result<usize> {
        if let Some(signal) = self.raise {
            os::simulate_signal(signal);
        }
        if let Some((target, from, errno)) = self.fail
            && target == fd
        {
            self.count += 1;
            if self.count >= from && self.count < from + 1 {
                return Err(std::io::Error::from_raw_os_error(errno));
            }
        }
        if fd == super::stdio::LOG_FD
            && let Some(log) = self.log.as_mut()
        {
            std::io::Write::write_all(log, data)?;
        }
        self.out.borrow_mut().push((fd, data.to_vec()));
        Ok(data.len())
    }

    fn attach_log(&mut self, fd: std::os::fd::OwnedFd) {
        self.log = Some(fd.into());
    }

    fn blksize(&mut self, _fd: i32) -> Option<i64> {
        Some(4096)
    }
}

type Written = Rc<RefCell<Vec<(i32, Vec<u8>)>>>;

fn shell_with(
    fail: Option<(i32, usize, i32)>,
) -> (Shell, Written, std::sync::MutexGuard<'static, ()>) {
    shell_raising(fail, None)
}

fn shell_raising(
    fail: Option<(i32, usize, i32)>,
    raise: Option<i32>,
) -> (Shell, Written, std::sync::MutexGuard<'static, ()>) {
    let guard = lock();
    let out = Rc::new(RefCell::new(Vec::new()));
    let capture = Capture {
        out: out.clone(),
        fail,
        count: 0,
        raise,
        log: None,
    };
    let mut shell = Shell::new(Box::new(capture));
    shell.real_signals = false;
    shell.set_exit_trap();
    shell.err_trap = true;
    (shell, out, guard)
}

fn written(out: &Rc<RefCell<Vec<(i32, Vec<u8>)>>>, fd: i32) -> Vec<u8> {
    out.borrow()
        .iter()
        .filter(|(f, _)| *f == fd)
        .flat_map(|(_, d)| d.clone())
        .collect()
}

/// 作業フォルダ。Mac の getcwd の子は、スレッドが 1 つのときだけ作られる。テストの枠組みのスレッドは数えない
/// ことにする(このテストのスレッドだけに効く)。
fn tempdir(label: &str) -> PathBuf {
    os::test_threads::pretend(Some(1));
    let base = std::env::temp_dir().canonicalize().unwrap();
    let dir = base.join(format!("r4x4-test-{label}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// `in_child` と同じ。作業フォルダは親だけが作り、子が終わったら消す(子は自分の cwd から知る)。`prepare` は、中の用意を
/// して、子の cwd を返す。
fn in_child_at(name: &str, label: &str, prepare: impl FnOnce(&std::path::Path) -> PathBuf) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        os::test_threads::pretend(Some(1));
        return true;
    }
    let dir = tempdir(label);
    let inside = in_child(name, Some(&prepare(&dir)));
    std::fs::remove_dir_all(dir).unwrap();
    inside
}

/// 子のテスト実行物に渡す印(値はテストの名前)。
const CHILD: &str = "R4X4_UNIT_CHILD";

/// プロセスの umask・cwd に触れるテストを、cwd を `dir` にした子のテスト実行物の中で流す。子の中なら真。
fn in_child(name: &str, dir: Option<&std::path::Path>) -> bool {
    if std::env::var(CHILD).as_deref() == Ok(name) {
        return true;
    }
    let mut command = std::process::Command::new(std::env::current_exe().unwrap());
    if let Some(dir) = dir {
        command.current_dir(dir);
    }
    let output = command
        .env(CHILD, name)
        .args([
            format!("review_agent::tests::{name}").as_str(),
            "--exact",
            "--nocapture",
            "--test-threads=1",
        ])
        .output()
        .unwrap();
    let stdout = String::from_utf8_lossy(&output.stdout);
    assert!(
        output.status.success() && stdout.contains("CHILD-OK"),
        "{name}: {stdout}\n{}",
        String::from_utf8_lossy(&output.stderr)
    );
    false
}

fn mode(path: &std::path::Path) -> u32 {
    use std::os::unix::fs::MetadataExt;
    std::fs::symlink_metadata(path).unwrap().mode() & 0o7777
}

fn set_mode(path: &std::path::Path, mode: u32) {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)).unwrap();
}

fn bytes(path: &std::path::Path) -> Vec<u8> {
    path.as_os_str().as_encoded_bytes().to_vec()
}

/// ログの置き場を開くところまでの準備(起動時の cwd は、今のフォルダ)。
fn ready(shell: &mut Shell) -> Context {
    shell.set_signal_traps();
    let cwd = bytes(&std::env::current_dir().unwrap());
    shell.world.args.runner = b"codex".to_vec();
    shell.world.args.cwd.clone_from(&cwd);
    shell.world.args.prompt_file = b"p.md".to_vec();
    shell.world.place.pwd = Some(cwd.clone());
    shell.world.place.logical.cwd = Some(cwd.clone());
    Context {
        phys_pwd: cwd,
        ..Context::default()
    }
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
}

#[test]
fn site_table_matches_old_lines() {
    let lines = old_lines();
    for site in sites::ALL {
        let line = lines[site.line as usize - 1];
        let text = site.text.as_bytes();
        assert!(
            line.windows(text.len()).any(|w| w == text),
            "{}: 行 {} に {:?} が無い: {:?}",
            site.name,
            site.line,
            site.text,
            String::from_utf8_lossy(line)
        );
    }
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
        assert!(judge::readonly_in_argv(&cmd.unwrap(), &flag.unwrap()));
    }
    assert!(state::lookup(b"x").is_none());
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
                judge::readonly_in_argv(&cmd, &context.ro_tokens),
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
        judge::quote_cmd(&utf8, &owned(&[b"\xe3\\\x80\x80", b"b"])),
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
            state::lex_norm(Some(&text), input),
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
        judge::quote_cmd(&text, &[b"a".to_vec(), long.clone()]),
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
            assert_eq!(judge::dry_run(&mut shell, &resolved), Exit::Code(0));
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
    if !in_child_at(name, "cut-log", |dir| dir.to_path_buf()) {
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
        state::log_file(&mut shell, &mut context).unwrap();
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
            let _ = judge::dry_run(&mut shell, resolved);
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
        assert!(judge::readonly_in_argv(&argv, &owned(&[b"--ro"])));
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
        assert_eq!(judge::readonly_in_argv(&cmd, &tokens), want, "{tokens:?}");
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
fn on_signal_writes_aborted_line_and_code() {
    for (signal, name, code) in [
        (os::SIGTERM, "TERM", 143u8),
        (os::SIGHUP, "HUP", 129),
        (os::SIGINT, "INT", 130),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        shell.set_signal_traps();
        assert_eq!(shell.on_signal(signal), Exit::Code(code));
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "ERROR [aborted] シグナル {name} を受信したため中止した(外部ランナーのプロセスグループと直接の子プロセスに終了のシグナルを送った)\n"
            )
        );
    }
    // 罠の中の書き込みの失敗は、ERR の罠を外した後の set -e で終了値 1。
    let (mut shell, _, _guard) = shell_with(Some((2, 1, 28)));
    shell.set_signal_traps();
    assert_eq!(shell.on_signal(os::SIGTERM), Exit::Code(1));
}

#[test]
fn mkdir_parents_modes_follow_gnu() {
    // 途中の階層は u+wx が残り、最後の階層だけが umask のとおりになる(GNU の mkdir -p)。
    if !in_child("mkdir_parents_modes_follow_gnu", None) {
        return;
    }
    let dir = tempdir("mkdir");
    let mut shell = Shell::new(Box::new(Capture::default()));
    for (umask, middle, last) in [
        (0o022, 0o755, 0o755),
        (0o077, 0o700, 0o700),
        (0o333, 0o744, 0o444),
        (0o777, 0o300, 0o000),
        (0o000, 0o777, 0o777),
    ] {
        let base = dir.join(format!("{umask:o}"));
        os::replace_umask(umask);
        let made = state::mkdir_parents(&mut shell, &bytes(&base.join("b/./c//")));
        assert_eq!(os::replace_umask(0o022), umask, "umask が元に戻る");
        assert!(made);
        assert_eq!(mode(&base), middle, "{umask:o}");
        assert_eq!(mode(&base.join("b")), middle, "{umask:o}");
        set_mode(&base, 0o755);
        set_mode(&base.join("b"), 0o755);
        assert_eq!(mode(&base.join("b/c")), last, "{umask:o}");
        set_mode(&base.join("b/c"), 0o755);
        // 既にあるフォルダは成功し、mode を変えない。
        assert!(state::mkdir_parents(&mut shell, &bytes(&base.join("b/c"))));
    }
    std::fs::write(dir.join("f"), b"x").unwrap();
    assert!(!state::mkdir_parents(&mut shell, &bytes(&dir.join("f"))));
    assert!(!state::mkdir_parents(&mut shell, &bytes(&dir.join("f/x"))));
    std::fs::remove_dir_all(dir).unwrap();
    println!("CHILD-OK");
}

#[test]
fn link_placed_on_a_folder_just_made_is_not_followed() {
    // 旧版をこの隙間(作った直後から、そこへ下るまで)で止める手段が無いので、差し込み点で差し替える。
    let name = "link_placed_on_a_folder_just_made_is_not_followed";
    if !in_child_at(name, "mkdir-gap", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let outside = root.join("outside");
    std::fs::create_dir(&outside).unwrap();
    // 差し替える時点: 作った階層へ下る前(`new`)と、その 1 つ下を作った後(`new/a`)。
    for (umask, made, passes) in [
        (0o022, "new", false),
        (0o777, "new", false),
        (0o022, "new/a", true),
    ] {
        for path in [b"new/a/b".to_vec(), bytes(&root.join("new/a/b"))] {
            let mut shell = Shell::new(Box::new(Capture::default()));
            let mut done = false;
            let target = outside.clone();
            shell.hook = Some(Box::new(move |point| {
                if point == "mkdir-gap" && !done && std::path::Path::new(made).is_dir() {
                    done = true;
                    std::fs::rename("new", "moved").unwrap();
                    std::os::unix::fs::symlink(&target, "new").unwrap();
                }
                None
            }));
            os::replace_umask(umask);
            let ok = state::mkdir_parents(&mut shell, &path);
            os::replace_umask(0o022);
            assert_eq!(ok, passes, "{umask:o} {made}");
            assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
            set_mode(std::path::Path::new("moved"), 0o755);
            assert_eq!(std::path::Path::new("moved/a/b").is_dir(), passes);
            std::fs::remove_file("new").unwrap();
            std::fs::remove_dir_all("moved").unwrap();
        }
    }
    // もとから在る階層のリンクは、旧版と同じく辿る。
    std::os::unix::fs::symlink("outside", "link").unwrap();
    let mut shell = Shell::new(Box::new(Capture::default()));
    assert!(state::mkdir_parents(&mut shell, b"link/x/y"));
    assert!(outside.join("x/y").is_dir());
    println!("CHILD-OK");
}

/// `closed` を、字は同じで別のフォルダ(中身は `st/keep` と `f`)に差し替える。元のフォルダの新しい場所を返す。
fn swap(place: &std::path::Path, mode: u32) -> PathBuf {
    let moved = (0..)
        .map(|n| place.with_extension(format!("old{n}")))
        .find(|moved| !moved.exists())
        .unwrap();
    std::fs::rename(place, &moved).unwrap();
    std::fs::create_dir_all(place.join("st/keep")).unwrap();
    std::fs::write(place.join("f"), b"x").unwrap();
    set_mode(place, mode);
    moved
}

#[test]
fn unreadable_folder_swapped_while_making_folders_stops() {
    // `--log-file` の置き場(基点の外)の途中に、読めないフォルダがある。その中へ下る前に、上の階層を差し替える。
    let name = "unreadable_folder_swapped_while_making_folders_stops";
    if !in_child_at(name, "swap-mkdir", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    std::fs::create_dir_all("work").unwrap();
    std::fs::create_dir_all("out/closed").unwrap();
    std::env::set_current_dir("work").unwrap();
    let closed = root.join("out/closed");
    set_mode(&closed, 0o333);
    let (mut shell, out, _guard) = shell_with(None);
    let mut context = ready(&mut shell);
    context.log_dir = bytes(&closed.join("a/b"));
    context.log_name = b"x.md".to_vec();
    context.log_norm = [context.log_dir.as_slice(), b"/x.md"].concat();
    shell.world.args.log_file.clone_from(&context.log_norm);
    let place = closed.clone();
    let mut done = false;
    shell.hook = Some(Box::new(move |point| {
        if point == "mkdir-gap" && !done && place.join("a").exists() {
            done = true;
            swap(&place, 0o755);
        }
        None
    }));
    assert_eq!(
        log_place::open(&mut shell, &context).err(),
        Some(Exit::Code(2))
    );
    // 差し替え先には何も作らない。
    assert_eq!(std::fs::read_dir(&closed).unwrap().count(), 2);
    let label = format!("--log-file の置き場 '{}/a/b'", closed.display());
    let norm = String::from_utf8(context.log_norm.clone()).unwrap();
    let want = if cfg!(target_os = "macos") {
        format!(
            "ERROR [usage] {label} を固定できない。置き場の経路が symlink か差し替えられた: {}(検査の後に差し替えられたか、同じフォルダと確かめられない)\n",
            closed.display()
        )
    } else {
        // Linux は fd で持つので、元のフォルダに作り終え、旧版と同じくログの字の先が無くて止まる。
        format!("ERROR [usage] {label} に書き込めない: {norm}(ログを作れない。別の置き場を渡す)\n")
    };
    assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
    for entry in std::fs::read_dir(root.join("out")).unwrap() {
        set_mode(&entry.unwrap().path(), 0o755);
    }
    println!("CHILD-OK");
}

#[test]
fn folder_swapped_after_going_back_stops() {
    // 780 行の `cd "$ORIG_PWD"` の先が、起動時とは別のフォルダ(パスの字は同じなので、781 行の照合は通る)。その後で
    // もう一度差し替える。Mac で読めないフォルダなら止まる。読めるフォルダと Linux は、旧版と同じく元の物を使う。
    let name = "folder_swapped_after_going_back_stops";
    if !in_child_at(name, "swap-back", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    for (index, (mode, action)) in [0o333, 0o755]
        .into_iter()
        .flat_map(|mode| ["cd", "read", "child", "cleanup"].map(|action| (mode, action)))
        .enumerate()
    {
        let label = format!("{mode:o} {action}");
        let work = root.join(format!("work{index}"));
        std::fs::create_dir(&work).unwrap();
        std::env::set_current_dir(&work).unwrap();
        let (mut shell, out, _guard) = shell_with(None);
        let context = ready(&mut shell);
        let place = work.clone();
        let mut done = false;
        shell.hook = Some(Box::new(move |point| {
            if point == "open-gap" && !done {
                done = true;
                swap(&place, mode);
            }
            None
        }));
        log_place::open(&mut shell, &context).unwrap();
        assert!(shell.world.place.here.moved(), "{label}");
        let used = swap(&work, 0o755);
        let stops = cfg!(target_os = "macos") && mode == 0o333;
        assert_eq!(shell.world.place.here.held_by_text(), stops, "{label}");
        shell.state_dir = b"st".to_vec();
        let ended = match action {
            // `cd .` は字面の `PWD` の絶対パスへ移るので、旧版と同じく差し替え先に入る(止まらない)。
            "cd" => {
                let done = record::absolute_prompt(&mut shell);
                assert_eq!(
                    shell.world.args.prompt_file,
                    bytes(&work.join("p.md")),
                    "{label}"
                );
                done.err()
            }
            "read" => {
                shell.world.args.prompt_file = b"f".to_vec();
                prompt::run(&mut shell, &context).err()
            }
            "child" => {
                let argv = [b"mkdir".to_vec(), b"made".to_vec()];
                let done = state::launch_captured(&mut shell, 1, &argv, None);
                assert_eq!(used.join("made").exists(), !stops, "{label}");
                done.err()
            }
            _ => Some(shell.exit(2)),
        };
        assert!(!work.join("made").exists(), "{label}");
        // 後片付けは、差し替え先の物を消さない。
        assert!(work.join("st/keep").exists(), "{label}");
        if action == "cleanup" {
            assert_eq!(used.join("st").exists(), stops, "{label}");
        }
        if stops && action != "cd" {
            assert_eq!(ended, Some(Exit::Code(20)), "{label}");
            assert_eq!(
                String::from_utf8(written(&out, 2)).unwrap(),
                format!(
                    "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: {}(検査の後に差し替えられたか、同じフォルダと確かめられない)\n",
                    work.display()
                ),
                "{label}"
            );
        } else {
            assert!(written(&out, 2).is_empty(), "{label}");
        }
    }
    std::env::set_current_dir(&root).unwrap();
    for entry in std::fs::read_dir(&root).unwrap() {
        set_mode(&entry.unwrap().path(), 0o755);
    }
    println!("CHILD-OK");
}

#[test]
fn missing_pin_function_stops_before_writing() {
    let name = "missing_pin_function_stops_before_writing";
    if !in_child_at(name, "missing", |dir| dir.to_path_buf()) {
        return;
    }
    for (log_file, label) in [
        (false, "既定のログ置き場 '.claude/reviews'".to_owned()),
        (
            true,
            format!(
                "--log-file の置き場 '{}/logs'",
                std::env::current_dir().unwrap().display()
            ),
        ),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Missing);
        if log_file {
            shell.world.args.log_file = b"logs/x.md".to_vec();
            context.log_dir = [context.phys_pwd.as_slice(), b"/logs"].concat();
            context.log_name = b"x.md".to_vec();
            context.log_norm = [context.log_dir.as_slice(), b"/x.md"].concat();
        }
        assert_eq!(
            log_place::open(&mut shell, &context).err(),
            Some(Exit::Code(2))
        );
        assert_eq!(
            String::from_utf8(written(&out, 2)).unwrap(),
            format!(
                "ERROR [usage] {label} を固定できない。この macOS にフォルダを固定する関数が無い\n"
            )
        );
        assert_eq!(std::fs::read_dir(".").unwrap().count(), 0, "何も作らない");
    }
    println!("CHILD-OK");
}

#[test]
fn replaced_folder_is_not_taken_for_a_missing_one() {
    // 移る先の差し替えに気付いたら、`real_dir` の「無い」や `cd` の失敗のまま先へ進まない(どの OS でも同じ形)。
    let name = "replaced_folder_is_not_taken_for_a_missing_one";
    if !in_child_at(name, "replaced", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    let tail = "(検査の後に差し替えられたか、同じフォルダと確かめられない)\n";
    let internal = "ERROR [internal] フォルダを固定できない。経路が symlink か差し替えられた: ";
    for (action, code, want) in [
        ("prompt", 20, format!("{internal}{}{tail}", root.display())),
        (
            "log",
            2,
            format!(
                "ERROR [usage] --log-file の置き場 '{}/logs' を固定できない。置き場の経路が symlink か差し替えられた: /{tail}",
                root.display()
            ),
        ),
    ] {
        let (mut shell, out, _guard) = shell_with(None);
        let mut context = ready(&mut shell);
        shell.world.place.here.set_fault(os::CwdFault::Replaced);
        let ended = match action {
            "prompt" => record::absolute_prompt(&mut shell).err(),
            _ => {
                context.log_dir = bytes(&root.join("logs"));
                context.log_name = b"x.md".to_vec();
                context.log_norm = bytes(&root.join("logs/x.md"));
                shell.world.args.log_file.clone_from(&context.log_norm);
                log_place::open(&mut shell, &context).err()
            }
        };
        assert_eq!(ended, Some(Exit::Code(code)), "{action}");
        assert_eq!(String::from_utf8(written(&out, 2)).unwrap(), want);
        assert_eq!(std::fs::read_dir(".").unwrap().count(), 0, "何も作らない");
    }
    println!("CHILD-OK");
}

#[test]
fn stuck_cwd_stops_with_20_and_leaves_relative_state() {
    let name = "stuck_cwd_stops_with_20_and_leaves_relative_state";
    if !in_child_at(name, "stuck", |dir| dir.to_path_buf()) {
        return;
    }
    let root = std::env::current_dir().unwrap();
    // 成功して戻るとき(780 行)と、固定したまま終わるとき(EXIT の罠)。
    // 1 回だけ外せないとき、`cd` の移り直しで 2 回目に外せても、先へ進まない。
    for (label, early, fault) in [
        ("戻るとき", false, os::CwdFault::Stuck),
        ("固定したまま", true, os::CwdFault::Stuck),
        ("戻るとき(1 回だけ)", false, os::CwdFault::StuckOnce),
        ("固定したまま(1 回だけ)", true, os::CwdFault::StuckOnce),
    ] {
        for absolute in [true, false] {
            let _ = std::fs::remove_dir_all(".claude");
            std::fs::create_dir_all("st/keep").unwrap();
            if early {
                std::fs::create_dir(".claude").unwrap();
                std::fs::write(".claude/reviews", b"x").unwrap();
            }
            let (mut shell, out, _guard) = shell_with(None);
            let context = ready(&mut shell);
            shell.state_dir = if absolute {
                bytes(&root.join("st"))
            } else {
                b"st".to_vec()
            };
            shell.world.place.here.set_fault(fault);
            assert_eq!(
                log_place::open(&mut shell, &context).err(),
                Some(Exit::Code(20)),
                "{label}"
            );
            let text = String::from_utf8(written(&out, 2)).unwrap();
            assert!(
                text.ends_with(
                    "ERROR [internal] 起動時のフォルダへ戻せない(スレッドの cwd を外せない)\n"
                ),
                "{label}: {text}"
            );
            assert!(shell.world.place.here.is_stuck());
            // 固定したまま終わるときの `rm -rf` は、固定したフォルダから相対の名前を探す(起動時の cwd の物は残る)。
            assert_eq!(root.join("st").exists(), !absolute, "{label}");
            // 以後は、子を起動せず、相対のパスに触れない。
            assert!(shell.world.place.here.mkdir(b"after", 0o700).is_err());
            assert!(!root.join("after").exists());
            assert!(
                os::spawn(&os::Spawn {
                    path: b"/bin/pwd",
                    argv: &[b"pwd".to_vec()],
                    env: &[],
                    stdout: os::ChildOut::Inherit,
                    stderr: os::ChildErr::Inherit,
                    stdin: None,
                    directory: Some(&shell.world.place.here),
                })
                .is_err()
            );
            let _ = std::fs::remove_dir_all(root.join("st"));
        }
    }
    println!("CHILD-OK");
}

#[test]
fn the_boundary_only_stops_when_a_signal_arrives() {
    let name = "the_boundary_only_stops_when_a_signal_arrives";
    if !in_child_at(name, "boundary", |dir| dir.to_path_buf()) {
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

/// 遷移の無い版 2 の TZif。types は (差の秒, 夏時間か, 略称の位置)。
#[cfg(not(target_os = "macos"))]
fn tzif(types: &[(i32, u8, u8)], names: &[u8], footer: &str) -> Vec<u8> {
    let mut block = b"TZif2".to_vec();
    block.extend_from_slice(&[0; 15]);
    for count in [0, 0, 0, 0, types.len() as u32, names.len() as u32] {
        block.extend_from_slice(&count.to_be_bytes());
    }
    for (offset, dst, index) in types {
        block.extend_from_slice(&offset.to_be_bytes());
        block.extend_from_slice(&[*dst, *index]);
    }
    block.extend_from_slice(names);
    let mut data = block.clone();
    data.extend_from_slice(&block);
    data.extend_from_slice(format!("\n{footer}\n").as_bytes());
    data
}

#[cfg(not(target_os = "macos"))]
#[test]
fn undefined_glibc_time_zones_have_fixed_dates() {
    // 2026-12-25 の時刻帯の決定の 3 種類(旧版と比べられない入力)。止まらず、範囲の外を読まない。
    const NOW: i64 = 1_800_000_000; // 2027-01-15 08:00:00 UTC
    let dir = tempdir("tz");
    let file = |name: &str, data: Vec<u8>| {
        let path = dir.join(name);
        std::fs::write(&path, data).unwrap();
        bytes(&path)
    };
    let text = |tz: &[u8]| String::from_utf8(record::date_text(Some(tz), None, NOW)).unwrap();
    assert_eq!(text(b"UTC"), "2027-01-15 08:00:00");
    // 型が 0 個のファイル: 日時の値だけが空。
    assert_eq!(text(&file("zero", tzif(&[], b"", ""))), "");
    // 略称の並びの外を指すファイル: 日時に略称は出ない。
    assert_eq!(
        text(&file("names", tzif(&[(32400, 0, 4)], b"JST\0", ""))),
        "2027-01-15 17:00:00"
    );
    // 月の番号が表を越える規則: 表の外は 0。14 月の 5 週目の土曜は 1 月 30 日、15 月の 1 週目の日曜は 1 月 3 日に当たる。
    assert_eq!(text(b"EST5EDT,M14.5.6,M15.1.0"), "2027-01-15 03:00:00");
    assert_eq!(text(b"EST5EDT,M3.2.0,M14.5.6"), "2027-01-15 04:00:00");
    std::fs::remove_dir_all(dir).unwrap();
}

#[cfg(not(target_os = "macos"))]
#[test]
fn file_without_types_keeps_the_log_line() {
    // 型が 0 個の時刻帯のファイル: 日時の行は残り、値だけが空。stderr には何も出さない。
    let dir = tempdir("tz-line");
    let zone = dir.join("zero");
    std::fs::write(&zone, tzif(&[], b"", "")).unwrap();
    let (mut shell, out, _guard) = shell_with(None);
    shell.world = World::new(vec![[b"TZ=".to_vec(), bytes(&zone)].concat()]);
    shell.set_signal_traps();
    let context = Context::default();
    record::head(&mut shell, &context).unwrap();
    let log = String::from_utf8(written(&out, super::stdio::LOG_FD)).unwrap();
    assert_eq!(log.lines().nth(2), Some("- 実行日時: "));
    assert!(log.lines().nth(3).unwrap().starts_with("- ランナー: "));
    assert_eq!(written(&out, 2), "NOTE: ログ: \n".as_bytes());
    std::fs::remove_dir_all(dir).unwrap();
}

/// 2 つの項目(見出しと訳)を持つ小さな `.mo` を組む。
fn mo(charset: &str, pairs: &[(&[u8], &[u8])]) -> Vec<u8> {
    let header = format!("Content-Type: text/plain; charset={charset}\n");
    let mut all: Vec<(Vec<u8>, Vec<u8>)> = vec![(Vec::new(), header.into_bytes())];
    for (a, b) in pairs {
        all.push((a.to_vec(), b.to_vec()));
    }
    all.sort();
    let count = all.len() as u32;
    let mut data = Vec::new();
    for value in [0x9504_12de_u32, 0, count, 28, 28 + count * 8, 0, 0] {
        data.extend_from_slice(&value.to_le_bytes());
    }
    let base = 28 + count * 16;
    let mut strings = Vec::new();
    let mut originals = Vec::new();
    let mut translations = Vec::new();
    for (original, _) in &all {
        originals.push((original.len() as u32, base + strings.len() as u32));
        strings.extend_from_slice(original);
        strings.push(0);
    }
    for (_, translated) in &all {
        translations.push((translated.len() as u32, base + strings.len() as u32));
        strings.extend_from_slice(translated);
        strings.push(0);
    }
    for (length, offset) in originals.into_iter().chain(translations) {
        data.extend_from_slice(&length.to_le_bytes());
        data.extend_from_slice(&offset.to_le_bytes());
    }
    data.extend_from_slice(&strings);
    data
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
