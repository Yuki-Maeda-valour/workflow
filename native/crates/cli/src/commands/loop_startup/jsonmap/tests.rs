//! `pyjson` の誤りから呼出履歴のフレームへの対応表の単体テスト。期待は、本家 CPython 3.10.11 の実測(旧スクリプトの標準エラー)。
use super::*;
use crate::environment_guard::pyjson::{Hooks, PyCtx, loads_bytes};
use crate::loop_startup::test_support::rendered;

/// 保存ファイルの中身を `json.loads` に渡したときの、原因の例外の呼出履歴(`read_binding` の 172 行を足したもの)。
fn cause(raw: &[u8]) -> String {
    let error = loads_bytes(raw, Hooks::None, PyCtx::new(4)).unwrap_err();
    rendered(&exception(&error, raw).at("read_binding", 172))
}

fn frames(text: &str) -> Vec<String> {
    text.lines()
        .filter(|line| line.starts_with("  File"))
        .map(|line| {
            let line = line.replace("  File \"", "").replace("\", line ", ":");
            line.split(", in ").next().unwrap().to_owned()
        })
        .collect()
}

#[test]
fn each_kind_of_error_passes_through_its_own_library_frames() {
    let want = |frames_: &[&str]| frames_.iter().map(|s| (*s).to_owned()).collect::<Vec<_>>();
    let head = [
        "loop-startup.py:172",
        "<CPython3.10>/json/__init__.py:346",
        "<CPython3.10>/json/decoder.py:337",
    ];
    // 値の無い所(最上位でも入れ子の中でも)は、`raw_decode` の 355 行。
    for raw in [&b""[..], b"x", b"[1,]", b"{\"a\": }", b"[", b"nul"] {
        assert_eq!(
            frames(&cause(raw)),
            want(&[
                head[0],
                head[1],
                head[2],
                "<CPython3.10>/json/decoder.py:355"
            ]),
            "{raw:?}"
        );
    }
    // C の解析器が直接投げる誤りは、`scan_once` の呼出しの 353 行。
    for raw in [
        &b"{\"a\" 1}"[..],
        b"{1:2}",
        b"\"\x01\"",
        b"\"\\x\"",
        b"\"abc",
        b"[1 2]",
    ] {
        assert_eq!(
            frames(&cause(raw)),
            want(&[
                head[0],
                head[1],
                head[2],
                "<CPython3.10>/json/decoder.py:353"
            ]),
            "{raw:?}"
        );
    }
    // 後ろの余りは、`decode` の 340 行。
    assert_eq!(
        frames(&cause(b"{} x")),
        want(&[head[0], head[1], "<CPython3.10>/json/decoder.py:340"])
    );
    // 入れ子が深すぎる `RecursionError` と、桁が多すぎる整数の `ValueError` も 353 行。
    crate::environment_guard::testing::with_big_stack(|| {
        let deep = [vec![b'['; 993], vec![b']'; 993]].concat();
        let text = cause(&deep);
        assert!(text.ends_with("RecursionError: maximum recursion depth exceeded while decoding a JSON array from a unicode string\n"), "{text}");
        assert_eq!(
            frames(&text).last().unwrap(),
            "<CPython3.10>/json/decoder.py:353"
        );
    });
    let big = [b"{\"schema\": ".to_vec(), vec![b'9'; 4301], b"}".to_vec()].concat();
    let text = cause(&big);
    assert!(
        text.contains("ValueError: Exceeds the limit (4300) for integer string conversion"),
        "{text}"
    );
    assert_eq!(
        frames(&text).last().unwrap(),
        "<CPython3.10>/json/decoder.py:353"
    );
}

/// 文字コードの変換の失敗: `json/__init__.py` の 341 行の後に、判定された文字コードの `encodings` のフレーム。
#[test]
fn decode_errors_add_the_codec_frame_of_the_detected_encoding() {
    let loads = "<CPython3.10>/json/__init__.py:341";
    for (raw, codec) in [
        (b"\xff".to_vec(), None),
        (b"\xef\xbb\xbf\xff".to_vec(), Some("utf_8_sig.py:23")),
        (b"{\x00\"\x00a".to_vec(), Some("utf_16_le.py:16")),
        (b"\x00{\x00\"\x00ab".to_vec(), Some("utf_16_be.py:16")),
        (b"{\x00\x00\x00\"\x00\x00".to_vec(), Some("utf_32_le.py:11")),
        (
            b"\x00\x00\x00{\x00\x00\x00\"\x00".to_vec(),
            Some("utf_32_be.py:11"),
        ),
        // BOM のある UTF-16 と UTF-32 は、`encodings` のフレームが出ない。
        (b"\xff\xfe{\x00\"".to_vec(), None),
        (b"\xff\xfe\x00\x00{\x00\x00\x00\"".to_vec(), None),
    ] {
        let got = frames(&cause(&raw));
        let mut want = vec!["loop-startup.py:172".to_owned(), loads.to_owned()];
        if let Some(codec) = codec {
            want.push(format!("<CPython3.10>/encodings/{codec}"));
        }
        assert_eq!(got, want, "{raw:?}");
    }
    assert!(cause(b"\xef\xbb\xbf\xff").ends_with("UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte\n"));
}

#[test]
fn the_exception_names_and_modules_match_python() {
    let text = cause(b"x");
    assert!(
        text.ends_with("json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)\n")
    );
    let error = loads_bytes(b"x", Hooks::None, PyCtx::new(4)).unwrap_err();
    let exc = exception(&error, b"x");
    assert!(exc.caught_by_binding_reader() && exc.caught_by_main());
    let deep = exception(
        &crate::environment_guard::error::PyException::recursion(" while x"),
        b"[",
    );
    assert_eq!(deep.class, Class::Recursion);
}
