//! 正規化の単体テスト。旧版との比較で見えない部分(行と字面の表・名前の数え方・深さの式・`upper()` の 3 字・`awk` の
//! 2 つの処理・正規化で作るファイルの開き方)を確かめる。
use super::super::shell::{Exit, Shell};
use super::super::stdio::Io;
use super::*;
use std::cell::RefCell;
use std::io::Write;
use std::os::unix::ffi::OsStrExt;
use std::path::PathBuf;
use std::rc::Rc;

const OLD: &str = include_str!(
    "../../../../../../../plugins/dev-workflow/skills/do-task/scripts/review-agent.sh"
);

fn old_line(line: u32) -> &'static str {
    OLD.lines().nth(line as usize - 1).unwrap()
}

/// 深い入れ子は、広いスタックで流す。
fn deep(work: impl FnOnce() + Send + 'static) {
    std::thread::Builder::new()
        .stack_size(STACK)
        .spawn(work)
        .unwrap()
        .join()
        .unwrap();
}

fn outcome(text: &str) -> Outcome {
    python::normalize(&pystr::cps(text), 4300, &AtomicBool::new(false))
}

/// 見つけた (元の verdict, 印字する JSON)。
fn found(text: &str) -> (String, String) {
    match outcome(text) {
        Outcome::Found { verdict, json } => (pystr::to_string(&verdict), pystr::to_string(&json)),
        other => panic!("{text}: {other:?}"),
    }
}

fn raised(text: &str) -> String {
    match outcome(text) {
        Outcome::Raised(raised) => String::from_utf8(raised.render()).unwrap(),
        other => panic!("{other:?}"),
    }
}

// ---- 旧版の字面との照らし合わせ ----

#[test]
fn the_python_frames_point_at_the_legacy_lines() {
    let start = sites::PYTHON_RUN.line;
    assert!(old_line(start).ends_with("<<'PY'"));
    let mut function = "<module>";
    let functions: Vec<&str> = OLD
        .lines()
        .skip(start as usize)
        .take_while(|line| *line != "PY")
        .map(|line| {
            if let Some(rest) = line.strip_prefix("def ") {
                function = rest.split('(').next().unwrap();
            } else if line.starts_with(|c: char| !c.is_whitespace()) {
                function = "<module>";
            }
            function
        })
        .collect();
    for frame in trace::BODY {
        assert_eq!(frame.file, trace::STDIN);
        assert_eq!(old_line(start + frame.line).trim(), frame.source);
        // 内包表記は、名前の違うフレームになる。
        if frame.function != "<listcomp>" {
            assert_eq!(functions[frame.line as usize - 1], frame.function);
        }
    }
}

#[test]
fn the_jq_programs_match_the_legacy_text() {
    let from = OLD.find("JQ_MAP='").unwrap() + "JQ_MAP='".len();
    let length = OLD[from..].find('\'').unwrap();
    assert_eq!(jq::MAP, &OLD[from..from + length]);
    for (site, option, program) in [
        (sites::JQ_PICK, "jq -s ", jq::PICK),
        (sites::JQ_VERDICT, "jq -r ", jq::ORIGINAL),
        (sites::JQ_INNER, "jq -r -s ", jq::OPEN),
        (sites::SHAPE_JQ, "jq -e ", jq::SHAPE),
    ] {
        let want = format!("{option}'{program}'");
        assert!(old_line(site.line).contains(&want), "{want}");
    }
}

// ---- 取り出し方 ----

#[test]
fn the_names_are_counted_as_the_legacy_patterns_do() {
    for (text, expect) in [
        ("", 0),
        (r#""verdict":"#, 1),
        (r#""issues" :"#, 1),
        ("\"verdict\" \r\n\t:", 1),
        // JSON の 4 字のほかは、空白に数えない。
        ("\"verdict\"\u{3000}:", 0),
        ("\"verdict\"\u{a0}:", 0),
        ("\"verdict\"\u{b}:", 0),
        (r#"\\u\u0030041"#, 1),
        (r#"\u0030\u0039\u003a\u002f"#, 2),
        (r#""verdict""#, 0),
        (r#"verdict":"#, 0),
        (r#""verdicts":"#, 0),
        (r#""verdict"issues":"#, 1),
        (r#"{\"verdict\":\"APPROVED\",\"issues\":[]}"#, 2),
        (r#"\\\"verdict\\\":"#, 1),
        (r#"\u0022verdict\u0022\u003a"#, 1),
        (r#"\u0022issues\\u0022\u0020\\n\\\u000A\\u003A"#, 1),
        (r#"\"verdict\" \x:"#, 0),
        (r#"\"verdict\"\\:"#, 0),
        (r#"\u0076erdict"#, 1),
        (r#"\u0041\u005a\u0061\u007A\u005c"#, 5),
        (r#"\u0040\u005b\u0060\u007b\u0022\u00e1\u00"#, 0),
        (r#"\u0041"verdict":"#, 2),
    ] {
        assert_eq!(python::size(&pystr::cps(text)), expect, "{text}");
    }
}

#[test]
fn the_accepted_shapes_follow_the_legacy_script() {
    let good = r#"{"verdict":"APPROVED","issues":[]}"#;
    let bad = r#"{"verdict":"CHANGES_REQUESTED","issues":[{"file":"a"}]}"#;
    let quoted = |text: &str| pystr::to_string(&pyjson_text(text));
    for (text, verdict) in [
        (good.to_owned(), "APPROVED"),
        (format!("前 {good} 後"), "APPROVED"),
        (format!("{good}\n```json\n{good}\n```"), "APPROVED"),
        (format!("f() {{ x }}\n{bad}"), "CHANGES_REQUESTED"),
        (format!(r#"{{"a":{good},"b":1}}"#), "APPROVED"),
        (format!(r#"{{"result":{}}}"#, quoted(good)), "APPROVED"),
        (r#"{"verdict":"approved"}"#.to_owned(), "approved"),
        (
            r#"{"verdict":"APPROVED","issues":null}"#.to_owned(),
            "APPROVED",
        ),
        (
            format!(
                r#"{{"verdict":"APPROVED","issues":[{{"issue":{}}}]}}"#,
                quoted(bad)
            ),
            "APPROVED",
        ),
        // 深い所の文字列は、内側の `{` から読み直して見つける。
        (
            format!(r#"{{"a":{{"b":[{{"text":{}}}]}}}}"#, quoted(good)),
            "APPROVED",
        ),
    ] {
        assert_eq!(found(&text).0, verdict, "{text}");
    }
    let once = format!(r#"{{"result":{}}}"#, quoted(good));
    for text in [
        String::new(),
        "指摘なし".to_owned(),
        "[]".to_owned(),
        "{}".to_owned(),
        "{\"a\":1}".to_owned(),
        // 文字列の封筒は 1 重まで。
        format!(r#"{{"result":{}}}"#, quoted(&once)),
        format!("{good}{bad}"),
        format!("{bad}\n```json\n{good}\n```"),
        format!(r#"{{"a":{bad},"stdout":{good}}}"#),
        format!(r#"{{"verdict":"APPROVED","issues":[],"more":[{bad}]}}"#),
        format!(r#"{{"a":{},"a":{}}}"#, quoted(bad), quoted(good)),
        format!("{good}\n{}", &bad[..40]),
        format!("{}\n{good}", &bad[..40]),
        r#"{"verdict":"REJECTED","issues":[]}"#.to_owned(),
        r#"{"verdict":["APPROVED"],"issues":[]}"#.to_owned(),
        r#"{"issues":[]}"#.to_owned(),
        r#"{"verdict":"APPROVED","issues":["a"]}"#.to_owned(),
        r#"{"verdict":"APPROVED","issues":{}}"#.to_owned(),
        r#"{"verdict":"APPROVED","issues":false}"#.to_owned(),
        r#"{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED"}"#.to_owned(),
        r#"{"\u0076erdict":"CHANGES_REQUESTED","verdict":"APPROVED"}"#.to_owned(),
        // 名前の数え方の組。
        r#"{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","note":"\"verdict\"\u3000: "}"#
            .to_owned(),
        r#"{"verdict":"CHANGES_REQUESTED","verdict":"APPROVED","note":"\\u\u0030041"}"#.to_owned(),
    ] {
        assert!(matches!(outcome(&text), Outcome::Missing), "{text}");
    }
}

/// JSON の文字列にする。
fn pyjson_text(text: &str) -> Vec<u32> {
    use crate::commands::environment_guard::pyjson;
    use crate::commands::environment_guard::pyvalue::PyValue;
    let options = pyjson::DumpOptions::ALLOWLIST;
    pyjson::dumps(&PyValue::from(text), options, pyjson::PyCtx::new(2)).unwrap()
}

#[test]
fn the_printed_json_has_the_legacy_shape() {
    let (verdict, json) = found(
        r#"{"verdict":"changes_requested","issues":[{"path":"a\u00e9\n","file":0,"line":[],"severity":false,"issue":{"b":[1,-0.0]},"fix":true},{"line":1e400}]}"#,
    );
    assert_eq!(verdict, "changes_requested");
    assert_eq!(
        json,
        r#"{
  "verdict": "CHANGES_REQUESTED",
  "issues": [
    {
      "file": "aé\n",
      "line": [],
      "category": "",
      "severity": "minor",
      "description": "{\"b\": [1, -0.0]}",
      "suggestion": "true"
    },
    {
      "file": "",
      "line": Infinity,
      "category": "",
      "severity": "minor",
      "description": "",
      "suggestion": ""
    }
  ]
}"#
    );
    assert!(python::has_shape(json.as_bytes(), 4300));
    for bad in [
        "",
        "[]",
        "{}",
        r#"{"verdict":1,"issues":[]}"#,
        r#"{"verdict":"x","issues":{}}"#,
    ] {
        assert!(!python::has_shape(bad.as_bytes(), 4300), "{bad}");
    }
    assert!(!python::has_shape(
        b"{\"verdict\":\"\xff\",\"issues\":[]}",
        4300
    ));
}

#[test]
fn only_three_other_letters_become_the_known_words() {
    let known = |text: &str| python::known_verdict(&pystr::cps(text));
    assert_eq!(known("approved"), Some("APPROVED"));
    assert_eq!(known("Changes_Requested"), Some("CHANGES_REQUESTED"));
    assert_eq!(known("change\u{17f}_requested"), Some("CHANGES_REQUESTED"));
    for word in ["changes_reque\u{fb05}ed", "changes_reque\u{fb06}ed"] {
        assert_eq!(known(word), Some("CHANGES_REQUESTED"));
    }
    for word in [
        "",
        " approved",
        "approved\n",
        "ａpproved",
        "APPROVED|CHANGES_REQUESTED",
    ] {
        assert_eq!(known(word), None, "{word}");
    }
}

// ---- 深さの上限と呼出履歴 ----

#[test]
fn the_depth_limits_follow_the_measured_table() {
    deep(|| {
        let missing = |text: String| assert!(matches!(outcome(&text), Outcome::Missing));
        let last = |text: String| raised(&text).lines().last().unwrap().to_owned();
        let array = "RecursionError: maximum recursion depth exceeded while decoding a JSON array from a unicode string";
        let object = array.replace("array", "object");
        let encode =
            "RecursionError: maximum recursion depth exceeded while encoding a JSON object";
        let call = "RecursionError: maximum recursion depth exceeded while calling a Python object";
        let plain = "RecursionError: maximum recursion depth exceeded";
        let list = |n: usize| format!("{}{}", "[".repeat(n), "]".repeat(n));
        let dict = |n: usize| format!("{}1{}", "{\"a\":".repeat(n), "}".repeat(n));
        missing(list(994));
        assert_eq!(last(list(995)), array);
        missing(dict(994));
        assert_eq!(last(dict(995)), object);
        missing(format!("x {}", dict(996)));
        assert_eq!(last(format!("x {}", dict(997))), object);
        // 書き出すのは、見つけた物だけ。
        let judge = |n: usize| {
            format!(
                r#"{{"verdict":"APPROVED","issues":[{{"line":{}}}]}}"#,
                list(n)
            )
        };
        assert_eq!(found(&judge(989)).0, "APPROVED");
        assert_eq!(last(judge(990)), encode);
        assert_eq!(last(judge(992)), array);
        assert_eq!(found(&format!("x {}", judge(989))).0, "APPROVED");
        assert_eq!(last(format!("x {}", judge(990))), encode);
        assert_eq!(last(format!("x {}", judge(994))), array);
        missing(format!("x {}", list(2000)));
        // 文字列の封筒を 1 つ入ると、3 段早い。
        let wrap =
            |text: String| format!("{{\"result\":{}}}", pystr::to_string(&pyjson_text(&text)));
        missing(wrap(list(991)));
        assert_eq!(last(wrap(list(992))), array);
        assert_eq!(last(wrap(dict(992))), object);
        assert_eq!(found(&wrap(judge(986))).0, "APPROVED");
        assert_eq!(last(wrap(judge(987))), encode);
        assert_eq!(last(wrap(judge(989))), array);
        // 上限ちょうどの段の定数と、手前の 3 段の構文の誤り。
        let leaf = |n: usize, leaf: &str| format!("{}{leaf}{}", "[".repeat(n), "]".repeat(n));
        assert_eq!(last(leaf(994, "NaN")), call);
        for (levels, expect, inside) in [(992, call, true), (993, plain, false), (994, call, false)]
        {
            let text = raised(&leaf(levels, "1 1"));
            assert_eq!(text.lines().last().unwrap(), expect, "{levels}");
            assert_eq!(text.contains("line 32, in __init__"), inside, "{levels}");
        }
        missing(leaf(991, "1 1"));
        // 定数の後ろに、浅い段の構文の誤りがある形。落ちるのは定数。
        let both = format!("{}NaN{} 1", "[".repeat(994), "]".repeat(2));
        assert!(!raised(&both).contains("line 32, in __init__"));
        // 1 つ手前の段の定数は通り、その後ろの誤りで落ちる。
        let after = format!("{}NaN] 1", "[".repeat(993));
        assert!(raised(&after).contains("line 32, in __init__"));
    });
}

#[test]
fn the_call_history_has_the_legacy_frames() {
    deep(|| {
        let deep = format!("{}1{}", "{\"a\":".repeat(995), "}".repeat(995));
        let text = format!("[[{}]]", pystr::to_string(&pyjson_text(&deep)));
        assert_eq!(
            raised(&text),
            r#"Traceback (most recent call last):
  File "<stdin>", line 71, in <module>
  File "<stdin>", line 41, in search
  File "<stdin>", line 31, in held
  File "<stdin>", line 27, in find
  File "<stdin>", line 25, in find
  File "<stdin>", line 41, in search
  File "json/__init__.py", line 346, in loads
    return _default_decoder.decode(s)
  File "json/decoder.py", line 337, in decode
    obj, end = self.raw_decode(s, idx=_w(s, 0).end())
  File "json/decoder.py", line 353, in raw_decode
    obj, end = self.scan_once(s, idx)
RecursionError: maximum recursion depth exceeded while decoding a JSON object from a unicode string
"#
        );
        let line = format!("{}{}", "[".repeat(992), "]".repeat(992));
        assert_eq!(
            raised(&format!(
                r#"x {{"verdict":"APPROVED","issues":[{{"line":{line}}}]}}"#
            )),
            r#"Traceback (most recent call last):
  File "<stdin>", line 71, in <module>
  File "<stdin>", line 53, in search
  File "<stdin>", line 32, in held
  File "<stdin>", line 32, in <listcomp>
  File "json/__init__.py", line 238, in dumps
    **kw).encode(obj)
  File "json/encoder.py", line 199, in encode
    chunks = self.iterencode(o, _one_shot=True)
  File "json/encoder.py", line 257, in iterencode
    return _iterencode(o, 0)
RecursionError: maximum recursion depth exceeded while encoding a JSON object
"#
        );
    });
}

#[test]
fn a_million_braces_take_a_few_seconds() {
    deep(|| {
        let started = std::time::Instant::now();
        for text in [
            "{".repeat(1 << 20),
            format!("\u{1f600}{}", "[{".repeat(1 << 19)),
        ] {
            assert!(matches!(outcome(&text), Outcome::Missing));
        }
        assert!(started.elapsed().as_secs() < 60, "{:?}", started.elapsed());
        println!("{:?}", started.elapsed());
    });
}

#[test]
fn lone_surrogates_fail_with_the_legacy_message() {
    let error = python::encode_strict(&[0x61, 0xd800, 0xdc80, 0x62]).unwrap_err();
    assert_eq!(
        pystr::to_string(error.message.as_codepoints()),
        "'utf-8' codec can't encode characters in position 1-2: surrogates not allowed"
    );
    assert_eq!(python::encode_strict(&[0x3042]).unwrap(), "あ".as_bytes());
    assert_eq!(
        pystr::to_string(&python::read_text(b"a\r\n\r\xffb")),
        "a\n\n\u{fffd}b"
    );
}

// ---- `awk` の 2 つの処理 ----

#[test]
fn the_two_awk_steps_match_mawk() {
    for (input, expect) in [
        ("", ""),
        ("a", "a\n"),
        ("a\n", "a\n"),
        ("a\n\n", "a\n\n"),
        ("```json\n{}\n ```\nx```\n", "`\n{}\n`\nx```\n"),
        ("\t\r\u{b}\u{c}```\n``\n", "`\n``\n"),
        ("a\0b\n", "a\u{1}b\n"),
        ("\0```\n", "\u{1}```\n"),
    ] {
        let out = jq::drop_fences(input.as_bytes());
        assert_eq!(out, expect.as_bytes(), "{input:?}");
    }
    assert_eq!(jq::countable(b"a\0\x7f\x80\xf0\"\xff\n"), b"a?\x7f??\"?\n");
    for (input, expect) in [
        ("", ""),
        ("x\ny\n", ""),
        ("a {b} c {d}\n", "{b}\n"),
        ("a {b\n\n{c}\nd} e\n", "{b\n\n{c}\nd}\n"),
        ("{a", "{a\n"),
        // 始まる前の `}` も数えるので、早く閉じる。
        ("} {a{b}c}\n", "{a{b}\n"),
        ("{\0}\n", "{\0}\n"),
    ] {
        let out = jq::first_block(input.as_bytes());
        assert_eq!(out, expect.as_bytes(), "{input:?}");
    }
}

// ---- 正規化で作るファイル ----

/// 書き込みを覚える偽の書き先。
struct Capture(Rc<RefCell<Vec<u8>>>);

impl Io for Capture {
    fn attach_log(&mut self, _fd: OwnedFd) {}

    fn write(&mut self, fd: i32, data: &[u8]) -> std::io::Result<usize> {
        if fd == 2 {
            self.0.borrow_mut().extend_from_slice(data);
        }
        Ok(data.len())
    }

    fn blksize(&mut self, _fd: i32) -> Option<i64> {
        Some(4096)
    }
}

/// 一時フォルダを 1 つ持つ場面。
struct Scene {
    root: PathBuf,
    shell: Shell,
    context: Context,
    errors: Rc<RefCell<Vec<u8>>>,
}

impl Scene {
    fn new(name: &str) -> Self {
        let base = std::env::temp_dir().canonicalize().unwrap();
        let root = base.join(format!("r4x5-normalize-{name}-{}", std::process::id()));
        std::fs::create_dir(&root).unwrap();
        std::fs::create_dir(root.join("tmp")).unwrap();
        let errors = Rc::new(RefCell::new(Vec::new()));
        let mut shell = Shell::new(Box::new(Capture(errors.clone())));
        shell.real_signals = false;
        shell.err_trap = true;
        shell.log.file = b"LOG".to_vec();
        // EXIT の罠は置かない。フォルダは、この場面が消す。
        shell.state_dir = root.join("tmp").as_os_str().as_bytes().to_vec();
        shell.outputs.raw_out = root.join("tmp/raw.txt").as_os_str().as_bytes().to_vec();
        std::fs::write(root.join("tmp/raw.txt"), b"raw").unwrap();
        let folder = shell.world.place.here.descend(&shell.state_dir, false).ok();
        assert!(folder.is_some());
        let context = Context {
            folder,
            ..Context::default()
        };
        Self {
            root,
            shell,
            context,
            errors,
        }
    }

    fn file(&self, name: &str) -> PathBuf {
        self.root.join("tmp").join(name)
    }

    fn stopped(&self, name: &str) {
        let expect = format!(
            "ERROR [parse-failed] 正規化に使う一時フォルダの中のファイルが普通のファイルでない: {name}(生出力は LOG)\n"
        );
        assert_eq!(String::from_utf8_lossy(&self.errors.borrow()), expect);
        self.errors.borrow_mut().clear();
    }
}

impl Drop for Scene {
    fn drop(&mut self) {
        // 自分で作ったフォルダだけを消す。
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn write(fd: OwnedFd, data: &[u8]) {
    std::fs::File::from(fd).write_all(data).unwrap();
}

#[test]
fn ordinary_files_are_written_and_checked() {
    let mut scene = Scene::new("ordinary");
    std::fs::write(scene.file("normalized.json"), b"older contents").unwrap();
    let context = std::mem::take(&mut scene.context);
    let mut room = Room::new(&scene.shell, &context);
    let shell = &mut scene.shell;
    write(
        room.create(shell, NORMALIZED, false).unwrap().unwrap(),
        b"new",
    );
    write(room.create(shell, b"jq.err", true).unwrap().unwrap(), b"1");
    write(room.create(shell, b"jq.err", true).unwrap().unwrap(), b"2");
    assert_eq!(room.has_content(shell, NORMALIZED), Ok(true));
    let read = room.reopen(shell, b"jq.err").unwrap().unwrap();
    assert_eq!(read_all(&read).unwrap(), b"12");
    assert_eq!(room.has_content(shell, b"none"), Ok(false));
    std::fs::remove_file(scene.file("normalized.json")).unwrap();
    let shell = &mut scene.shell;
    assert_eq!(room.has_content(shell, NORMALIZED), Ok(false));
    assert_eq!(
        room.reopen(shell, NORMALIZED).unwrap().err(),
        Some(os::errno::ENOENT)
    );
    assert!(scene.errors.borrow().is_empty());
}

#[test]
fn other_kinds_of_files_stop_before_anything_is_written() {
    use std::os::unix::fs::symlink;
    use std::os::unix::net::UnixListener;
    let mut scene = Scene::new("kinds");
    let target = scene.root.join("target");
    std::fs::write(&target, b"keep").unwrap();
    // 置ける名前は 1 つずつ。
    let kinds: [(&str, &dyn Fn(&std::path::Path)); 5] = [
        ("symlink", &|path| symlink(&target, path).unwrap()),
        ("device", &|path| symlink("/dev/null", path).unwrap()),
        ("hardlink", &|path| {
            std::fs::hard_link(&target, path).unwrap()
        }),
        ("folder", &|path| std::fs::create_dir(path).unwrap()),
        ("socket", &|path| drop(UnixListener::bind(path).unwrap())),
    ];
    let context = std::mem::take(&mut scene.context);
    for (kind, put) in kinds {
        put(&scene.file(kind));
        let mut room = Room::new(&scene.shell, &context);
        let name = kind.as_bytes();
        let shell = &mut scene.shell;
        assert!(
            matches!(room.create(shell, name, false), Err(Exit::Code(10))),
            "{kind}"
        );
        scene.stopped(kind);
        let shell = &mut scene.shell;
        assert!(
            matches!(room.create(shell, name, true), Err(Exit::Code(10))),
            "{kind}"
        );
        scene.stopped(kind);
        let shell = &mut scene.shell;
        assert!(
            matches!(room.reopen(shell, name), Err(Exit::Code(10))),
            "{kind}"
        );
        scene.stopped(kind);
        let shell = &mut scene.shell;
        assert_eq!(room.has_content(shell, name), Err(Exit::Code(10)), "{kind}");
        scene.stopped(kind);
    }
    assert_eq!(std::fs::read(&target).unwrap(), b"keep");
}

#[test]
fn a_file_replaced_after_writing_stops() {
    let mut scene = Scene::new("replaced");
    let context = std::mem::take(&mut scene.context);
    let mut room = Room::new(&scene.shell, &context);
    let made = room
        .create(&mut scene.shell, NORMALIZED, false)
        .unwrap()
        .unwrap();
    write(made, b"{}");
    // 消して作り直すと、ファイルシステムは同じ番号を使い回すことがある。
    std::fs::remove_file(scene.file("normalized.json")).unwrap();
    std::fs::write(scene.file("normalized.json"), b"{}").unwrap();
    assert!(matches!(
        room.reopen(&mut scene.shell, NORMALIZED),
        Err(Exit::Code(10))
    ));
    scene.stopped("normalized.json");
    assert_eq!(
        room.has_content(&mut scene.shell, NORMALIZED),
        Err(Exit::Code(10))
    );
    scene.stopped("normalized.json");
}

#[test]
fn a_replaced_folder_is_never_written() {
    let mut scene = Scene::new("folder");
    let context = std::mem::take(&mut scene.context);
    let mut room = Room::new(&scene.shell, &context);
    let (made, moved) = (scene.root.join("tmp"), scene.root.join("moved"));
    std::fs::rename(&made, &moved).unwrap();
    // 何も無い: 「開けない」になる。
    let gone = room.create(&mut scene.shell, NORMALIZED, false).unwrap();
    assert_eq!(gone.err(), Some(Refusal::Errno(os::errno::ENOENT)));
    // 別のフォルダで、生出力が無い。
    std::fs::create_dir(&made).unwrap();
    let empty = room.create(&mut scene.shell, NORMALIZED, false).unwrap();
    assert_eq!(empty.err(), Some(Refusal::Replaced));
    // 別のフォルダで、生出力が在る。
    std::fs::write(made.join("raw.txt"), b"{}").unwrap();
    assert!(matches!(
        room.create(&mut scene.shell, NORMALIZED, false),
        Err(Exit::Code(10))
    ));
    scene.stopped("normalized.json");
    // どちらのフォルダにも、何も作られていない。
    for folder in [&made, &moved] {
        assert_eq!(std::fs::read_dir(folder).unwrap().count(), 1);
    }
    // 書いた後なら、生出力の有無によらず止まる。
    std::fs::remove_file(made.join("raw.txt")).unwrap();
    std::fs::remove_dir(&made).unwrap();
    std::fs::rename(&moved, &made).unwrap();
    drop(
        room.create(&mut scene.shell, NORMALIZED, false)
            .unwrap()
            .unwrap(),
    );
    std::fs::rename(&made, &moved).unwrap();
    std::fs::create_dir(&made).unwrap();
    assert_eq!(
        room.has_content(&mut scene.shell, NORMALIZED),
        Err(Exit::Code(10))
    );
    scene.stopped("normalized.json");
}
