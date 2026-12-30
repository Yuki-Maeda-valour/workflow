//! 値を文に出すときの引用。道具の文の `quote`・`quoteaf` は共用の物をそのまま渡し、bash の `cd` の失敗の文の
//! `printable_filename` だけを自分で持つ(共用の側は、UTF-8 と ASCII のほかを全部 EUC-JP の形で読むため)。
use super::bash_text::{BashText, UnsupportedCodeset};
use super::locale::Codeset;
use super::shared_quoting;
use super::wprint::printable;

pub use shared_quoting::{quote, quoteaf};

/// bash の `printable_filename`(要るときだけ `$'…'` にする)。動かさない文字コードは 443 行の所で止まるので、
/// `cd` の文(780・787 行)までは来ない。
pub fn printable_filename(value: &[u8], text: &Result<BashText, UnsupportedCodeset>) -> Vec<u8> {
    match text {
        Ok(text) => text.printable_filename(value, &printable),
        Err(_) => value.to_vec(),
    }
}

/// coreutils の `quotef`(shell_escape_quoting_style と、引用する字の `:`): 引用が要らなければそのまま、要るなら
/// `quoteaf` と同じ。
pub fn quotef(value: &[u8], codeset: &Codeset) -> Vec<u8> {
    let quoted = quoteaf(value, codeset);
    let special = value.is_empty()
        || matches!(value.first(), Some(b'#' | b'~'))
        || matches!(value, [b'{' | b'}'])
        || value.iter().any(|b| b" !\"$&()*:;<=>?[\\^`|'".contains(b));
    // `'` のほかに引用の中身が変わるのは、印字できない字があるとき。
    if special || quoted != [b"'".as_slice(), value, b"'"].concat() {
        return quoted;
    }
    value.to_vec()
}
