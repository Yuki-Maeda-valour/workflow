//! 旧版の Python(本家 CPython 3.10.11)が、捕まえない例外で終わるときに stderr へ出す呼出履歴。
//!
//! 旧版の Python の本文は、標準入力から渡す。だから、本文のフレームの名前は `<stdin>` で、ソースの行は付かない。行番号は、
//! スクリプトの行番号から 978 を引いた値。標準ライブラリのパスは、フォルダを除いた固定名(2026-11-11 の決定)。
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pystr;

/// 1 つのフレーム。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub file: &'static str,
    pub line: u32,
    pub function: &'static str,
    /// ソースの行(`<stdin>` では、出さない。単体テストが旧版の行と照らす)。
    pub source: &'static str,
}

const fn body(line: u32, function: &'static str, source: &'static str) -> Frame {
    Frame {
        file: STDIN,
        line,
        function,
        source,
    }
}

const fn library(
    file: &'static str,
    line: u32,
    function: &'static str,
    source: &'static str,
) -> Frame {
    Frame {
        file,
        line,
        function,
        source,
    }
}

/// 本文のフレームの名前。
pub const STDIN: &str = "<stdin>";

pub const CANDIDATES_DECODE: Frame = body(14, "candidates", "obj, _ = dec.raw_decode(text[i:])");
pub const CANDIDATES_DUMPS: Frame = body(
    17,
    "candidates",
    "yield json.dumps(obj, ensure_ascii=False)",
);
pub const FIND_IN_DICT: Frame = body(
    29,
    "find",
    "got = find_in_text(v, depth + 1) if isinstance(v, str) else find(v, depth + 1)",
);
pub const FIND_IN_LIST: Frame = body(
    34,
    "find",
    "got = find_in_text(v, depth + 1) if isinstance(v, str) else find(v, depth + 1)",
);
pub const TEXT_CANDIDATES: Frame = body(43, "find_in_text", "for cand in candidates(text):");
pub const TEXT_LOADS: Frame = body(48, "find_in_text", "obj = json.loads(cand)");
pub const TEXT_FIND: Frame = body(51, "find_in_text", "got = find(obj, depth + 1)");
pub const MODULE_OPEN: Frame = body(
    68,
    "<module>",
    "raw = open(sys.argv[1], encoding=\"utf-8\", errors=\"replace\").read()",
);
pub const MODULE_FIND: Frame = body(69, "<module>", "found = find_in_text(raw)");
pub const MODULE_VERDICT: Frame = body(93, "<module>", "f.write(raw_verdict)");
pub const MODULE_PRINT: Frame = body(
    94,
    "<module>",
    "print(json.dumps({\"verdict\": verdict, \"issues\": norm}, ensure_ascii=False, indent=2))",
);
/// 本文のフレームの全部(単体テストが旧版の行と照らす)。
#[cfg(test)]
pub const BODY: [Frame; 11] = [
    CANDIDATES_DECODE,
    CANDIDATES_DUMPS,
    FIND_IN_DICT,
    FIND_IN_LIST,
    TEXT_CANDIDATES,
    TEXT_LOADS,
    TEXT_FIND,
    MODULE_OPEN,
    MODULE_FIND,
    MODULE_VERDICT,
    MODULE_PRINT,
];

pub const LOADS: Frame = library(
    "json/__init__.py",
    346,
    "loads",
    "return _default_decoder.decode(s)",
);
pub const DECODE: Frame = library(
    "json/decoder.py",
    337,
    "decode",
    "obj, end = self.raw_decode(s, idx=_w(s, 0).end())",
);
pub const RAW_DECODE: Frame = library(
    "json/decoder.py",
    353,
    "raw_decode",
    "obj, end = self.scan_once(s, idx)",
);
/// `JSONDecodeError` を作る途中。
pub const ERROR_INIT: Frame = library(
    "json/decoder.py",
    32,
    "__init__",
    "lineno = doc.count('\\n', 0, pos) + 1",
);
pub const DUMPS: Frame = library("json/__init__.py", 238, "dumps", "**kw).encode(obj)");
pub const ENCODE: Frame = library(
    "json/encoder.py",
    199,
    "encode",
    "chunks = self.iterencode(o, _one_shot=True)",
);
pub const ITERENCODE: Frame = library(
    "json/encoder.py",
    257,
    "iterencode",
    "return _iterencode(o, 0)",
);

/// 捕まえない例外。
#[derive(Debug)]
pub struct Raised {
    pub error: PyException,
    /// 内側から外側の順。
    pub frames: Vec<Frame>,
}

impl Raised {
    /// `frames` は、内側から外側の順。
    pub fn new(error: PyException, frames: &[Frame]) -> Self {
        Self {
            error,
            frames: frames.to_vec(),
        }
    }

    /// stderr へ出す文。
    pub fn render(&self) -> Vec<u8> {
        let mut out = b"Traceback (most recent call last):\n".to_vec();
        for frame in self.frames.iter().rev() {
            let Frame {
                file,
                line,
                function,
                source,
            } = frame;
            out.extend_from_slice(
                format!("  File \"{file}\", line {line}, in {function}\n").as_bytes(),
            );
            if *file != STDIN {
                out.extend_from_slice(format!("    {source}\n").as_bytes());
            }
        }
        out.extend_from_slice(self.error.type_name.as_bytes());
        out.extend_from_slice(b": ");
        out.extend_from_slice(&pystr::encode_backslashreplace(
            self.error.message.as_codepoints(),
        ));
        out.push(b'\n');
        out
    }
}
