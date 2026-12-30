//! SHA-1(FIPS 180)。git の blob の番号と合わせるための計算で、セキュリティの用途には使わない。

/// 渡した順に計算を進める状態。
pub struct Sha1 {
    state: [u32; 5],
    block: [u8; 64],
    /// 受け取ったバイト数。`% 64` が `block` の中の位置。
    length: u64,
}

impl Sha1 {
    pub fn new() -> Self {
        Self {
            state: [
                0x6745_2301,
                0xefcd_ab89,
                0x98ba_dcfe,
                0x1032_5476,
                0xc3d2_e1f0,
            ],
            block: [0; 64],
            length: 0,
        }
    }

    pub fn update(&mut self, mut data: &[u8]) {
        while !data.is_empty() {
            let at = (self.length % 64) as usize;
            let count = data.len().min(64 - at);
            self.block[at..at + count].copy_from_slice(&data[..count]);
            self.length += count as u64;
            data = &data[count..];
            if at + count == 64 {
                self.compress();
            }
        }
    }

    /// 小文字の 16 進。
    pub fn finish(mut self) -> String {
        let bits = self.length * 8;
        self.update(&[0x80]);
        while self.length % 64 != 56 {
            self.update(&[0]);
        }
        self.update(&bits.to_be_bytes());
        self.state
            .iter()
            .map(|word| format!("{word:08x}"))
            .collect()
    }

    fn compress(&mut self) {
        let mut words = [0u32; 80];
        for (word, bytes) in words.iter_mut().zip(self.block.as_chunks().0) {
            *word = u32::from_be_bytes(*bytes);
        }
        for t in 16..80 {
            words[t] = (words[t - 3] ^ words[t - 8] ^ words[t - 14] ^ words[t - 16]).rotate_left(1);
        }
        let [mut a, mut b, mut c, mut d, mut e] = self.state;
        for (t, word) in words.iter().enumerate() {
            let (f, k) = match t {
                0..20 => ((b & c) | (!b & d), 0x5a82_7999),
                20..40 => (b ^ c ^ d, 0x6ed9_eba1),
                40..60 => ((b & c) | (b & d) | (c & d), 0x8f1b_bcdc),
                _ => (b ^ c ^ d, 0xca62_c1d6),
            };
            let next = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(*word);
            (e, d, c, b, a) = (d, c, b.rotate_left(30), a, next);
        }
        for (held, value) in self.state.iter_mut().zip([a, b, c, d, e]) {
            *held = held.wrapping_add(value);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(data: &[u8]) -> String {
        let mut sum = Sha1::new();
        sum.update(data);
        sum.finish()
    }

    /// `bytes(i % 251 for i in range(length))`。
    fn pattern(length: usize) -> Vec<u8> {
        (0..length).map(|i| (i % 251) as u8).collect()
    }

    #[test]
    fn the_standard_vectors_match() {
        let long = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
        let longer = "abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu";
        for (data, expected) in [
            ("", "da39a3ee5e6b4b0d3255bfef95601890afd80709"),
            ("abc", "a9993e364706816aba3e25717850c26c9cd0d89d"),
            (long, "84983e441c3bd26ebaae4aa1f95129e5e54670f1"),
            (longer, "a49b2446a02c645bf419f995b67091253a04a259"),
        ] {
            assert_eq!(hex(data.as_bytes()), expected, "{data}");
        }
        let million = vec![b'a'; 1_000_000];
        assert_eq!(hex(&million), "34aa973cd4c4daa4f61eeb2bdbad27316534016f");
    }

    /// 期待は Python の `hashlib.sha1` の値。
    #[test]
    fn every_padding_boundary_matches_hashlib() {
        for (length, expected) in [
            (1, "5ba93c9db0cff93f52b521d7420e43f6eda2784f"),
            (55, "8ae2d46729cfe68ff927af5eec9c7d1b66d65ac2"),
            (56, "636e2ec698dac903498e648bd2f3af641d3c88cb"),
            (57, "7cb1330f35244b57437539253304ea78a6b7c443"),
            (63, "6d942da0c4392b123528f2905c713a3ce28364bd"),
            (64, "c6138d514ffa2135bfce0ed0b8fac65669917ec7"),
            (65, "69bd728ad6e13cd76ff19751fde427b00e395746"),
            (119, "41c89d06001bab4ab78736b44efe7ce18ce6ae08"),
            (120, "d3dbd653bd8597b7475321b60a36891278e6a04a"),
            (128, "e6434bc401f98603d7eda504790c98c67385d535"),
        ] {
            assert_eq!(hex(&pattern(length)), expected, "{length}");
        }
    }

    /// 作業ツリーの上限(64 MiB)と見出しの和。期待は `hashlib` の値で、`git hash-object` との一致は `files.rs` が見る。
    #[test]
    fn the_largest_accepted_file_with_its_header_matches_hashlib() {
        let length = 64 * 1024 * 1024;
        let mut sum = Sha1::new();
        sum.update(b"blob 67108864\0");
        sum.update(&pattern(length));
        assert_eq!(sum.finish(), "42ba1c977089a5c41722faca6d3f05b150ebc84b");
    }

    #[test]
    fn a_split_input_gives_the_same_value() {
        let data = pattern(300);
        let whole = hex(&data);
        for size in [1, 3, 55, 63, 64, 65, 128] {
            let mut sum = Sha1::new();
            for part in data.chunks(size) {
                sum.update(part);
                sum.update(b"");
            }
            assert_eq!(sum.finish(), whole, "{size}");
        }
    }
}
