//! 文字列の変換(2026-11-11 22:24 の決定: 引数・環境変数・ファイル名は UTF-8+surrogateescape、標準出力は
//! UTF-8+surrogateescape、標準エラーは UTF-8+backslashreplace)。文字列は符号位置の列(`PyStr`)で持つ。
use super::pyjson::chars::{self, PyStr};

/// 符号位置の列を Rust の文字列にする。サロゲートを含まない列(repr の結果など)だけに使う。
pub fn to_string(text: &[u32]) -> String {
    text.iter()
        .map(|&code| char::from_u32(code).unwrap_or(char::REPLACEMENT_CHARACTER))
        .collect()
}

/// 標準エラーの符号化(UTF-8+backslashreplace)。サロゲートは `\udcXX` の形にする。
pub fn encode_stderr(text: &[u32]) -> Vec<u8> {
    let mut out = Vec::with_capacity(text.len());
    for &code in text {
        match char::from_u32(code) {
            Some(ch) => {
                let mut buffer = [0_u8; 4];
                out.extend_from_slice(ch.encode_utf8(&mut buffer).as_bytes());
            }
            None => out.extend_from_slice(format!("\\u{code:04x}").as_bytes()),
        }
    }
    out
}

/// 生のバイト列(引数・環境変数)を surrogateescape で復号する。
pub fn decode_os(raw: &[u8]) -> PyStr {
    chars::from_os_bytes(raw)
}

/// ASCII(か UTF-8)の固定の文字列を符号位置の列にする。
pub fn lit(text: &str) -> PyStr {
    chars::from_str(text)
}
