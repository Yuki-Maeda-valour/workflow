//! 値を文に出すときの引用: coreutils 9.4 の `quote`(`mktemp`)・`quoteaf`(`rm`)・`quotef`(`wc`)と、bash 5.2.21 の
//! `printable_filename`(`cd` の失敗の文)。S3I-A の `implement_guard/text.rs` は C の地域設定だけを扱うので、
//! ここでは文字コード(ASCII・UTF-8)で、非 ASCII の字を字のまま出すかを分ける。
use super::locale::Codeset;
use super::wprint::printable;

/// 値の先頭の 1 字(`mbrtowc` に当たる): (バイト数, 印字できるか)。読めないバイトは 1 バイトで、印字できない。
fn next(value: &[u8], codeset: &Codeset) -> (usize, bool) {
    let first = value.first().copied().unwrap_or(0);
    if first < 0x80 {
        return (1, (0x20..0x7f).contains(&first));
    }
    match codeset {
        Codeset::Ascii => (1, false),
        Codeset::Utf8 => {
            let length = match first {
                0xc2..=0xdf => 2,
                0xe0..=0xef => 3,
                0xf0..=0xf4 => 4,
                _ => return (1, false),
            };
            match value
                .get(..length)
                .and_then(|bytes| std::str::from_utf8(bytes).ok())
                .and_then(|text| text.chars().next())
            {
                Some(ch) => (length, printable(u32::from(ch))),
                None => (1, false),
            }
        }
        // EUC-JP の形だけを見る(道具の文は、この文字コードでは道具を起動して出す。ここは bash の文だけ)。
        Codeset::Other(_) => {
            let trail = |index: usize| {
                value
                    .get(index)
                    .is_some_and(|byte| (0xa1..=0xfe).contains(byte))
            };
            match first {
                0x8e if trail(1) => (2, true),
                0x8f if trail(1) && trail(2) => (3, true),
                0xa1..=0xfe if trail(1) => (2, true),
                _ => (1, false),
            }
        }
    }
}

/// `\a`〜`\v` の字(gnulib と bash で同じ)。
fn letter(byte: u8) -> Option<u8> {
    Some(match byte {
        7 => b'a',
        8 => b'b',
        12 => b'f',
        10 => b'n',
        13 => b'r',
        9 => b't',
        11 => b'v',
        _ => return None,
    })
}

/// coreutils の `quote`(locale_quoting_style)。`left`・`right` は、訳か文字コードで決まる引用符。
pub fn quote(value: &[u8], left: &[u8], right: &[u8], codeset: &Codeset) -> Vec<u8> {
    let mut out = left.to_vec();
    let mut index = 0usize;
    while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
        let byte = rest.first().copied().unwrap_or(0);
        if !right.is_empty() && rest.starts_with(right) {
            // is_right_quote: `\` を前に置いて、その字を出す。
            out.push(b'\\');
            out.extend_from_slice(right);
            index += right.len();
            continue;
        }
        if let Some(letter) = letter(byte) {
            out.extend_from_slice(&[b'\\', letter]);
            index += 1;
            continue;
        }
        if byte == b'\\' {
            out.extend_from_slice(b"\\\\");
            index += 1;
            continue;
        }
        let (length, shown) = next(rest, codeset);
        for &byte in rest.get(..length).unwrap_or_default() {
            if shown {
                out.push(byte);
            } else {
                out.extend_from_slice(format!("\\{byte:03o}").as_bytes());
            }
        }
        index += length;
    }
    out.extend_from_slice(right);
    out
}

/// 引用の形を変えない字か(gnulib の `c_and_shell_quote_compat`)。
fn compatible(byte: u8, index: usize, length: usize) -> bool {
    match byte {
        b'%' | b'+' | b',' | b'-' | b'.' | b'/' | b':' | b']' | b'_' | b' ' | b'\'' => true,
        b'0'..=b'9' | b'A'..=b'Z' | b'a'..=b'z' => true,
        b'#' | b'~' => index == 0,
        b'{' | b'}' => length == 1,
        _ => false,
    }
}

struct Pass {
    out: Vec<u8>,
    pending: bool,
    single: bool,
    compatible: bool,
}

fn shell_pass(value: &[u8], codeset: &Codeset, pending_at_start: bool) -> Pass {
    let mut pass = Pass {
        out: vec![b'\''],
        pending: pending_at_start,
        single: false,
        compatible: true,
    };
    let mut index = 0usize;
    while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
        let byte = rest.first().copied().unwrap_or(0);
        if !compatible(byte, index, value.len()) {
            pass.compatible = false;
        }
        if byte == b'\'' {
            // `'\''`。`$'…'` の中なら最初の `'` がそれを閉じる。
            pass.single = true;
            pass.out.extend_from_slice(b"'\\''");
            pass.pending = false;
            index += 1;
            continue;
        }
        let (length, shown) = next(rest, codeset);
        let bytes = rest.get(..length).unwrap_or_default();
        if shown {
            if pass.pending {
                pass.out.extend_from_slice(b"''");
                pass.pending = false;
            }
            pass.out.extend_from_slice(bytes);
        } else {
            if !pass.pending {
                pass.out.extend_from_slice(b"'$'");
                pass.pending = true;
            }
            for &byte in bytes {
                pass.out.push(b'\\');
                match letter(byte) {
                    Some(letter) => pass.out.push(letter),
                    None => pass.out.extend_from_slice(format!("{byte:03o}").as_bytes()),
                }
            }
        }
        index += length;
    }
    pass.out.push(b'\'');
    pass
}

/// coreutils の `quoteaf`(shell_escape_always_quoting_style)。`'` を含むと、gnulib は 1 回目を数えるだけにして
/// 2 回目で書く(2 回目は、1 回目の終わりの `$'…'` の中かどうかを引き継ぐ)。
pub fn quoteaf(value: &[u8], codeset: &Codeset) -> Vec<u8> {
    let first = shell_pass(value, codeset, false);
    if !first.single {
        return first.out;
    }
    if first.compatible {
        let mut out = vec![b'"'];
        out.extend_from_slice(value);
        out.push(b'"');
        return out;
    }
    shell_pass(value, codeset, first.pending).out
}

/// 値の中の字が全部そのまま出せるか(bash の `ansic_shouldquote`)。
fn needs_ansic(value: &[u8], codeset: &Codeset) -> bool {
    let mut index = 0usize;
    while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
        let (length, shown) = next(rest, codeset);
        if !shown {
            return true;
        }
        index += length;
    }
    false
}

/// coreutils の `quotef`(shell_escape_quoting_style。シェルの特別な字か、そのまま出せない字があるときだけ囲む)。
pub fn quotef(value: &[u8], codeset: &Codeset) -> Vec<u8> {
    let quoted = quoteaf(value, codeset);
    let special = value.iter().enumerate().any(|(index, byte)| match byte {
        b'#' | b'~' => index == 0,
        b'{' | b'}' => value.len() == 1,
        _ => b" !\"$&()*;<=>[^`|?\\'".contains(byte),
    });
    if special || value.is_empty() || quoted != [b"'", value, b"'"].concat() {
        return quoted;
    }
    value.to_vec()
}

/// bash の `printable_filename`(要るときだけ `$'…'` にする)。
pub fn printable_filename(value: &[u8], codeset: &Codeset) -> Vec<u8> {
    if !needs_ansic(value, codeset) {
        return value.to_vec();
    }
    let mut out = b"$'".to_vec();
    let mut index = 0usize;
    while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
        let byte = rest.first().copied().unwrap_or(0);
        let escaped = match byte {
            0x1b => Some(b'E'),
            b'\\' | b'\'' => Some(byte),
            _ => letter(byte),
        };
        if let Some(escaped) = escaped {
            out.extend_from_slice(&[b'\\', escaped]);
            index += 1;
            continue;
        }
        let (length, shown) = next(rest, codeset);
        if shown {
            out.extend_from_slice(rest.get(..length).unwrap_or_default());
            index += length;
        } else {
            // 印字できない字は、1 バイトずつ 8 進にする。
            out.extend_from_slice(format!("\\{byte:03o}").as_bytes());
            index += 1;
        }
    }
    out.push(b'\'');
    out
}
