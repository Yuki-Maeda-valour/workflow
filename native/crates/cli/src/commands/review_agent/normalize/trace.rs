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

pub const FIND_SEARCH: Frame = body(25, "find", "search(v, depth + 1)");
pub const FIND_FIND: Frame = body(27, "find", "find(v, depth + 1)");
pub const HELD_FIND: Frame = body(31, "held", "find(obj, depth)");
pub const HELD_DUMPS: Frame = body(
    32,
    "held",
    "written = [json.dumps(kept, ensure_ascii=False) for kept in found[before:]]",
);
pub const HELD_EACH: Frame = body(
    32,
    "<listcomp>",
    "written = [json.dumps(kept, ensure_ascii=False) for kept in found[before:]]",
);
pub const SEARCH_WHOLE: Frame = body(
    41,
    "search",
    "if held(json.loads(text.strip()), text, depth + 1):",
);
pub const SEARCH_DECODE: Frame = body(
    50,
    "search",
    "obj, end = DECODER.raw_decode(text[m.start():])",
);
pub const SEARCH_HELD: Frame = body(
    53,
    "search",
    "if held(obj, text[m.start():][:end], depth + 1):",
);
pub const MODULE_OPEN: Frame = body(
    70,
    "<module>",
    "raw = open(sys.argv[1], encoding=\"utf-8\", errors=\"replace\").read()",
);
pub const MODULE_SEARCH: Frame = body(71, "<module>", "search(raw, 0)");
pub const MODULE_VERDICT: Frame = body(
    90,
    "<module>",
    "f.write(as_text(found[0].get(\"verdict\")))",
);
pub const MODULE_PRINT: Frame = body(91, "<module>", "print(results[0])");
/// 本文のフレームの全部(単体テストが旧版の行と照らす)。
#[cfg(test)]
pub const BODY: [Frame; 12] = [
    FIND_SEARCH,
    FIND_FIND,
    HELD_FIND,
    HELD_DUMPS,
    HELD_EACH,
    SEARCH_WHOLE,
    SEARCH_DECODE,
    SEARCH_HELD,
    MODULE_OPEN,
    MODULE_SEARCH,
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
