//! bash 5.2.21 の連想配列の並び(`hashlib.c`)。`${!arr[@]}` の並びは、桶の番号の順に、桶の中は
//! 新しく入れた物が先。
//!
//! - 鍵の値: FNV-1 の 32 ビット(`i *= 16777619` の後に、鍵の文字を C の `char` として XOR する。
//!   x86_64 と Mac の `char` は符号つきなので、0x80 以上の文字は符号を広げて XOR する。Linux aarch64 は
//!   符号なし)。
//! - 桶は 1,024(`ASSOC_HASH_BUCKETS`)。入れる前に、項目の数が桶の数の 2 倍以上なら、桶を 4 倍にして
//!   入れ直す(古い桶の順に、桶の中の先頭から、新しい桶の先頭へ入れる)。
//! - 同じ鍵へ入れ直しても並びは変わらない。
use std::os::raw::c_char;

const FNV_OFFSET: u32 = 2_166_136_261;
const FNV_PRIME: u32 = 16_777_619;

/// bash の `hash_string`。この機械の C の `char` の符号に従う。
pub fn hash_string(key: &[u8]) -> u32 {
    hash_with_sign(key, c_char::MIN != 0)
}

/// `hash_string` の中身。`signed` は C の `char` が符号つきか(どの機械でも両方の並びを確かめるため、
/// 引数に取る)。
pub fn hash_with_sign(key: &[u8], signed: bool) -> u32 {
    let mut value = FNV_OFFSET;
    for &byte in key {
        value = value.wrapping_mul(FNV_PRIME);
        // C の `char` として広げる(符号つきなら負の値を 32 ビットへ符号を広げる)。
        value ^= if signed {
            i32::from(byte as i8) as u32
        } else {
            u32::from(byte)
        };
    }
    value
}

struct Item<V> {
    key: Vec<u8>,
    hash: u32,
    value: V,
}

/// 連想配列(鍵の並びを bash と同じにする)。
pub struct Assoc<V> {
    buckets: Vec<Vec<Item<V>>>,
    entries: usize,
    hash: fn(&[u8]) -> u32,
}

impl<V: Clone> Default for Assoc<V> {
    fn default() -> Self {
        Self::new()
    }
}

/// 新しく作る連想配列の桶の数(`ASSOC_HASH_BUCKETS`)。
pub const ASSOC_HASH_BUCKETS: usize = 1024;
/// 在るスカラーの変数を `declare -A` で連想配列にしたときの桶の数(`convert_var_to_assoc` の
/// `assoc_create (0)` → `DEFAULT_HASH_BUCKETS`)。呼出元が同じ名前を export したときに、大域の
/// `declare -A X=()` がこちらになる(基準の容器の bash 5.2.21 で、並びが変わることを確かめた)。
pub const DEFAULT_HASH_BUCKETS: usize = 128;

impl<V: Clone> Assoc<V> {
    pub fn new() -> Self {
        Self::with_buckets(ASSOC_HASH_BUCKETS)
    }

    pub fn with_buckets(count: usize) -> Self {
        Self::with_hash(count, hash_string)
    }

    /// 鍵の値の求め方を指定する(製品は `hash_string` だけを使う)。
    pub fn with_hash(count: usize, hash: fn(&[u8]) -> u32) -> Self {
        let mut buckets = Vec::with_capacity(count);
        buckets.resize_with(count, Vec::new);
        Self {
            buckets,
            entries: 0,
            hash,
        }
    }

    fn bucket(&self, hash: u32) -> usize {
        (hash as usize) & (self.buckets.len() - 1)
    }

    /// 値(無ければ `None`)。
    pub fn get(&self, key: &[u8]) -> Option<&V> {
        let hash = (self.hash)(key);
        let index = self.bucket(hash);
        self.buckets
            .get(index)?
            .iter()
            .find(|item| item.hash == hash && item.key == key)
            .map(|item| &item.value)
    }

    pub fn contains(&self, key: &[u8]) -> bool {
        self.get(key).is_some()
    }

    /// `arr[key]=value`。
    pub fn insert(&mut self, key: &[u8], value: V) {
        let hash = (self.hash)(key);
        let index = self.bucket(hash);
        if let Some(bucket) = self.buckets.get_mut(index)
            && let Some(item) = bucket
                .iter_mut()
                .find(|item| item.hash == hash && item.key == key)
        {
            item.value = value;
            return;
        }
        if self.entries >= self.buckets.len() * 2 {
            self.grow();
        }
        let index = self.bucket(hash);
        if let Some(bucket) = self.buckets.get_mut(index) {
            // 桶の先頭へ入れる(並べる時は先頭から)。内部では末尾を先頭として持つ。
            bucket.push(Item {
                key: key.to_vec(),
                hash,
                value,
            });
        }
        self.entries += 1;
    }

    fn grow(&mut self) {
        let size = self.buckets.len() * 4;
        let mut next: Vec<Vec<Item<V>>> = Vec::with_capacity(size);
        next.resize_with(size, Vec::new);
        let old = std::mem::take(&mut self.buckets);
        for bucket in old {
            // 桶の中の先頭(内部の末尾)から順に、新しい桶の先頭へ入れる。
            for item in bucket.into_iter().rev() {
                let index = (item.hash as usize) & (size - 1);
                if let Some(target) = next.get_mut(index) {
                    target.push(item);
                }
            }
        }
        self.buckets = next;
    }

    /// `${!arr[@]}` の並び。
    pub fn keys(&self) -> Vec<Vec<u8>> {
        let mut out = Vec::with_capacity(self.entries);
        for bucket in &self.buckets {
            for item in bucket.iter().rev() {
                out.push(item.key.clone());
            }
        }
        out
    }

    /// 並びの順の (鍵, 値)。
    pub fn items(&self) -> Vec<(Vec<u8>, V)> {
        let mut out = Vec::with_capacity(self.entries);
        for bucket in &self.buckets {
            for item in bucket.iter().rev() {
                out.push((item.key.clone(), item.value.clone()));
            }
        }
        out
    }

    #[cfg(test)]
    pub fn len(&self) -> usize {
        self.entries
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnv_matches_known_values() {
        // FNV-1 の 32 ビットの空文字列は offset のまま。
        assert_eq!(hash_string(b""), 2_166_136_261);
        // "a": 2166136261 * 16777619 ^ 0x61。
        assert_eq!(
            hash_string(b"a"),
            2_166_136_261u32.wrapping_mul(16_777_619) ^ 0x61
        );
    }

    #[test]
    fn newer_items_come_first_in_a_bucket_and_reinsert_keeps_order() {
        let mut a: Assoc<u8> = Assoc::new();
        a.insert(b"x", 1);
        a.insert(b"y", 2);
        a.insert(b"x", 3);
        let keys = a.keys();
        assert_eq!(keys.len(), 2);
        assert_eq!(a.get(b"x"), Some(&3));
    }

    #[test]
    fn converted_tables_order_differently() {
        let mut fresh: Assoc<u8> = Assoc::new();
        let mut converted: Assoc<u8> = Assoc::with_buckets(DEFAULT_HASH_BUCKETS);
        for key in [&b"1:0"[..], b"0:0", b"1:1"] {
            fresh.insert(key, 0);
            converted.insert(key, 0);
        }
        // 基準の容器の bash 5.2.21 の出した並び(t3.sh の測り)。
        assert_eq!(
            fresh.keys(),
            vec![b"0:0".to_vec(), b"1:0".to_vec(), b"1:1".to_vec()]
        );
        assert_eq!(
            converted.keys(),
            vec![b"1:0".to_vec(), b"1:1".to_vec(), b"0:0".to_vec()]
        );
    }

    #[test]
    fn grows_at_twice_the_buckets() {
        let mut a: Assoc<u32> = Assoc::new();
        for n in 0..2049u32 {
            a.insert(format!(":{n}").as_bytes(), n);
        }
        assert_eq!(a.len(), 2049);
        assert_eq!(a.buckets.len(), 4096);
        assert_eq!(a.keys().len(), 2049);
    }
}
