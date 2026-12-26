//! bash 5.2.21 の `${x#…}`・`${x%…}` が、取り除いた残りの値を作り直すときの動き。
//!
//! bash は、値を `\` の手前で区切って字に直す。区切りの手前に途中で切れた字があると、続きを `\` の後ろのバイトと
//! つないで 1 字にし、その字を `\` の後ろに置く。例: UTF-8 の `E3 5C 80 80` は `5C E3 80 80` になる。
//! 何も取り除かなければ、値は元のまま。規則は、基準の容器の bash で、`\` と途中で切れた字を混ぜた値を UTF-8・EUC-JP で
//! 3,000 件ずつ測って確かめた。
use super::bash_text::{BashText, Status};
use std::borrow::Cow;

/// 字に直して並べた値。直せない値(不正・不足が残る)は `None`(bash は元のバイト列のまま扱う)。何度直しても同じ値になる。
///
/// 区切りの中が途中で切れた字だけで、その直後が `\` のとき、bash は初期化していないメモリを字として使う。結果は起動か環境
/// ごとに変わり、`lex_norm` の繰り返しが終わらないこともある。再現できる値が無いので、`None`(元のまま)にする。
/// 1 字が `\` を 2 回またぐ形(UTF-8 の `E3 5C 81 5C 81 82` など)も、値が決まらない形に入る。
pub fn rearranged(text: &BashText, value: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(value.len());
    // 途中で切れて、次の区切りへ持ち越したバイト。
    let mut pending: Vec<u8> = Vec::new();
    let mut index = 0usize;
    while let Some(rest) = value.get(index..).filter(|rest| !rest.is_empty()) {
        let slash = rest.iter().position(|b| *b == b'\\');
        if slash == Some(0) {
            out.push(b'\\');
            index += 1;
            continue;
        }
        let length = slash.unwrap_or(rest.len());
        let mut chunk = std::mem::take(&mut pending);
        chunk.extend_from_slice(rest.get(..length).unwrap_or_default());
        let mut at = 0usize;
        while let Some(left) = chunk.get(at..).filter(|left| !left.is_empty()) {
            let step = text.step(left);
            match step.status {
                Status::Valid => at += step.length,
                Status::Invalid => return None,
                Status::Incomplete => {
                    pending = left.to_vec();
                    break;
                }
            }
        }
        if at == 0 {
            return None;
        }
        out.extend_from_slice(chunk.get(..at).unwrap_or_default());
        index += length;
        if pending.is_empty() && slash.is_some() {
            out.push(b'\\');
            index += 1;
        }
    }
    pending.is_empty().then_some(out)
}

/// 何かを取り除くときの元の値。`text` が無い(動かさない文字コード)か、直せなければ、値のまま。
pub fn whole<'a>(text: Option<&BashText>, value: &'a [u8]) -> Cow<'a, [u8]> {
    // `\` が無ければ、直しても変わらない。
    if !value.contains(&b'\\') {
        return Cow::Borrowed(value);
    }
    text.and_then(|text| rearranged(text, value))
        .map_or(Cow::Borrowed(value), Cow::Owned)
}
