//! 品質コマンドの出力の、残す範囲と伏せ字(旧版 1080〜1176 行)。
//!
//! 一致は、値ごとに入力の長さに比例した時間で集める(旧版の `bytes.find` の繰り返しは、同じ文字の続く出力で遅い)。
//! 結果は旧版と全バイトで同じ。`native/ci/review_guard_fixtures/r4v3_mask.py` が作る固定の期待と照らす。
use crate::commands::environment_guard::pystr::decode_fs;
use dev_workflow_platform::publish_guard::PythonEnviron;
use std::collections::HashSet;

/// 旧版 1080 行。
pub const KEEP_OUTPUT_BYTES: usize = 1024 * 1024;
/// 旧版 1081 行。
const MASK_MIN_BYTES: usize = 8;

/// 置き換える値と、置き換えた後の字。入れた順に並び、同じ値は先の物が残る(旧 `dict.setdefault`)。
#[derive(Default)]
pub struct Table {
    entries: Vec<(Vec<u8>, Vec<u8>)>,
    known: HashSet<Vec<u8>>,
}

impl Table {
    fn set_default(&mut self, value: &[u8], replacement: &[u8]) {
        if self.known.insert(value.to_vec()) {
            self.entries.push((value.to_vec(), replacement.to_vec()));
        }
    }
}

fn trimmed(mut value: &[u8]) -> &[u8] {
    let blank = |byte: &u8| matches!(byte, b' ' | b'\t' | b'\r');
    while value.first().is_some_and(blank) {
        value = &value[1..];
    }
    while value.last().is_some_and(blank) {
        value = &value[..value.len() - 1];
    }
    value
}

/// 旧版 `mask_table`(1084 行)。`environ` は、`GIT_` の変数を除く前の環境。
pub fn mask_table(environ: &PythonEnviron, copies: &[Vec<u8>]) -> Table {
    let mut table = Table::default();
    for path in copies {
        table.set_default(path, "<検証用コピー>".as_bytes());
    }
    // 並べるのは文字番号の順。バイトの順とは、UTF-8 でない名前で違う。
    let mut items: Vec<_> = environ
        .iter()
        .map(|(name, value)| (decode_fs(name), name, value))
        .collect();
    items.sort();
    for (_, name, raw) in items {
        let mut replacement = "<環境変数 ".as_bytes().to_vec();
        for &byte in name {
            match byte {
                b'\n' => replacement.extend(b"\\n"),
                b'\r' => replacement.extend(b"\\r"),
                _ => replacement.push(byte),
            }
        }
        replacement.push(b'>');
        for part in std::iter::once(raw).chain(raw.split(|&byte| byte == b'\n')) {
            let part = trimmed(part);
            if part.len() >= MASK_MIN_BYTES {
                table.set_default(part, &replacement);
            }
        }
    }
    table
}

/// 1 つの値の探索(Knuth–Morris–Pratt)。`borders[n]` は、先頭の `n` バイトの、両端で重なる最も長い真の部分。
struct Search<'a> {
    value: &'a [u8],
    borders: Vec<usize>,
}

impl<'a> Search<'a> {
    fn new(value: &'a [u8]) -> Self {
        let mut borders = vec![0; value.len() + 1];
        let mut matched = 0;
        for at in 1..value.len() {
            while matched > 0 && value[matched] != value[at] {
                matched = borders[matched];
            }
            matched += usize::from(value[matched] == value[at]);
            borders[at + 1] = matched;
        }
        Self { value, borders }
    }

    /// `data` の中の一致の終わりを、重なりも含めて順に渡す。戻り値は、`data` の末尾にある、値の先頭の長さ。
    fn run(&self, data: &[u8], mut found: impl FnMut(usize)) -> usize {
        let Some(&first) = self.value.first() else {
            return 0;
        };
        let (mut matched, mut at) = (0, 0);
        while at < data.len() {
            if matched == 0 {
                // 合う字まで飛ばす。大半の値は、出力のほとんどの所で合わない。
                match data[at..].iter().position(|&byte| byte == first) {
                    Some(skipped) => at += skipped,
                    None => return 0,
                }
            } else if matched == self.value.len() || self.value[matched] != data[at] {
                matched = self.borders[matched];
                continue;
            }
            matched += 1;
            at += 1;
            if matched == self.value.len() {
                found(at);
            }
        }
        matched
    }
}

/// 控え。(置き換えた後の始まり, 元の始まり)。
type Span = (usize, usize);

/// 旧版 `mask_parts`(1100 行)。値の出る所を重なりも含めて集め、1 回で置き換える。
fn mask_parts(data: &[u8], table: &Table) -> (Vec<u8>, Vec<Span>) {
    if table.entries.is_empty() {
        return (data.to_vec(), vec![(0, 0)]);
    }
    let mut found: Vec<(usize, usize, &[u8])> = Vec::new();
    for (value, replacement) in &table.entries {
        Search::new(value).run(data, |end| {
            found.push((end - value.len(), end, replacement));
        });
    }
    // 残す範囲の先頭で切れた値。値ごとに、最も長い断片(値の全体より短い物)。
    for (value, replacement) in &table.entries {
        let head = &data[..data.len().min(value.len() - 1)];
        let size = Search::new(head).run(value, |_| {});
        if size >= MASK_MIN_BYTES {
            found.push((0, size, replacement));
        }
    }
    // 末尾で途中まで出た値。
    for (value, replacement) in &table.entries {
        let limit = value.len() - 1;
        let tail = &data[data.len().saturating_sub(limit)..];
        let size = Search::new(&value[..limit]).run(tail, |_| {});
        if size >= MASK_MIN_BYTES {
            found.push((data.len() - size, data.len(), replacement));
        }
    }
    // 同じ範囲は、先に見つけた物を使う(旧版の `sort` も順を保つ)。
    found.sort_by_key(|&(start, end, _)| (start, std::cmp::Reverse(end)));
    let mut groups: Vec<(usize, usize, Vec<&[u8]>)> = Vec::new();
    let mut farthest = 0;
    for (start, end, replacement) in found {
        if end <= farthest {
            continue;
        }
        farthest = end;
        match groups.last_mut() {
            Some((_, last, replacements)) if start < *last => {
                *last = end;
                if replacements.last() != Some(&replacement) {
                    replacements.push(replacement);
                }
            }
            _ => groups.push((start, end, vec![replacement])),
        }
    }
    let mut masked = Vec::with_capacity(data.len());
    let mut spans = Vec::new();
    let mut cursor = 0;
    for (start, end, replacements) in groups {
        if start > cursor {
            spans.push((masked.len(), cursor));
            masked.extend_from_slice(&data[cursor..start]);
        }
        masked.extend(replacements.concat());
        cursor = end;
    }
    if cursor < data.len() || spans.is_empty() {
        spans.push((masked.len(), cursor));
        masked.extend_from_slice(&data[cursor..]);
    }
    (masked, spans)
}

/// 旧版 `kept_part`(1161 行)。戻り値は、残す中身と、その始まりの元の位置。`total` は出力の全体の長さ。
pub fn kept_part(tail: &[u8], total: usize, table: &Table) -> (Vec<u8>, usize) {
    kept_within(KEEP_OUTPUT_BYTES, tail, total, table)
}

fn kept_within(keep: usize, tail: &[u8], total: usize, table: &Table) -> (Vec<u8>, usize) {
    let newline = |data: &[u8]| data.iter().position(|&byte| byte == b'\n');
    let mut rest = tail;
    if total > tail.len() {
        rest = newline(tail).map_or(&[], |at| &tail[at + 1..]);
    }
    let (mut masked, spans) = mask_parts(rest, table);
    if masked.len() <= keep {
        return (masked, total - rest.len());
    }
    let from = masked.len() - keep - 1;
    let Some(at) = newline(&masked[from..])
        .map(|at| from + at)
        .filter(|&at| at != masked.len() - 1)
    else {
        return (Vec::new(), total);
    };
    // 置き換えた字は改行を含まない。切った改行は、置き換えなかった区間の中にある。
    let span = spans[spans.partition_point(|span| span.0 <= at) - 1];
    let original = span.1 + at - span.0;
    (
        masked.split_off(at + 1),
        total - (rest.len() - original - 1),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pyjson::{Hooks, PyCtx, loads_bytes};
    use crate::commands::environment_guard::pyops::text_of;
    use crate::commands::environment_guard::pyvalue::PyValue;
    use sha2::{Digest, Sha256};
    use std::time::{Duration, Instant};

    fn table(variables: &[(&str, &[u8])]) -> Table {
        let mut environ = PythonEnviron::from_entries(Vec::<Vec<u8>>::new());
        for (name, value) in variables {
            environ.insert(name.as_bytes(), value);
        }
        mask_table(&environ, &[])
    }

    fn masked(data: &[u8], table: &Table) -> String {
        String::from_utf8_lossy(&mask_parts(data, table).0).into_owned()
    }

    #[test]
    fn values_are_masked_like_the_legacy_unit_tests() {
        let found = table(&[
            ("SECRET", b"SECRET-VALUE-123"),
            ("PART", b"abcdefghSECRET"),
            ("SHORT", b"1234567"),
            ("PADDED", b" \tpadded-value-1\r\n line-value-2 "),
            ("SAME_B", b"padded-value-1"),
        ]);
        for (data, expected) in [
            (
                "abcdefghSECRET-VALUE-123 end",
                "<環境変数 PART><環境変数 SECRET> end",
            ),
            ("x efghSECR", "x efghSECR"),
            ("x SECRET-V", "x <環境変数 SECRET>"),
            ("x SECRET-", "x SECRET-"),
            ("ALUE-123 x", "<環境変数 SECRET> x"),
            ("LUE-123 x", "LUE-123 x"),
            ("1234567", "1234567"),
            (
                "padded-value-1/line-value-2",
                "<環境変数 PADDED>/<環境変数 PADDED>",
            ),
        ] {
            assert_eq!(masked(data.as_bytes(), &found), expected, "{data}");
        }
        assert_eq!(masked(b"anything", &Table::default()), "anything");
    }

    #[test]
    fn names_are_ordered_by_code_points_and_stay_on_one_line() {
        // U+E000 は、バイトの順では 0xff より前、文字番号の順(U+DCFF)では後ろ。
        let mut environ = PythonEnviron::from_entries(Vec::<Vec<u8>>::new());
        environ.insert("\u{e000}".as_bytes(), b"same-value");
        environ.insert(b"\xff", b"same-value");
        environ.insert(b"a\nb\rc", b"line-value");
        let found = mask_table(&environ, &[b"/tmp/copy".to_vec(), b"/tmp/copy".to_vec()]);
        let shown = mask_parts(b"same-value line-value /tmp/copy/x", &found).0;
        let expected = [
            &"<環境変数 ".as_bytes()[..],
            b"\xff> ",
            "<環境変数 a\\nb\\rc> <検証用コピー>/x".as_bytes(),
        ];
        assert_eq!(shown, expected.concat());
    }

    #[test]
    fn only_whole_lines_within_the_limit_are_kept() {
        let empty = Table::default();
        let limit = KEEP_OUTPUT_BYTES;
        let line = |length: usize| [vec![b'a'; length - 1], b"\n".to_vec()].concat();
        // 全部が残る長さと、1 バイト多い長さ。
        assert_eq!(kept_part(&line(limit), limit, &empty), (line(limit), 0));
        let tail = [line(1), line(limit)].concat();
        assert_eq!(kept_part(&tail, limit + 1, &empty), (line(limit), 1));
        // 残す範囲より前が切れているときは、次の行の頭から。
        let tail = [line(5), line(7)].concat();
        assert_eq!(kept_part(&tail, 100, &empty), (line(7), 93));
        // 改行の無い大きな出力は、何も残さない。
        let tail = vec![b'a'; limit];
        assert_eq!(kept_part(&tail, limit + 1, &empty), (Vec::new(), limit + 1));
        let tail = line(limit + 1);
        assert_eq!(kept_part(&tail, limit + 1, &empty), (Vec::new(), limit + 1));
        // 伏せた後に長くなって、はみ出した行だけが落ちる。
        let found = table(&[("LONG_NAME_OF_A_VARIABLE", b"8-bytes!")]);
        let tail = [b"8-bytes!\n".to_vec(), line(limit - 9)].concat();
        assert_eq!(kept_part(&tail, limit, &found), (line(limit - 9), 9));
    }

    #[test]
    fn repeated_bytes_take_linear_time() {
        let long = vec![b'a'; 100_000];
        let found = table(&[("A", b"aaaaaaaa"), ("B", &long), ("C", b"aaaaaaaaaaaaaaab")]);
        let data = vec![b'a'; KEEP_OUTPUT_BYTES];
        let started = Instant::now();
        let shown = mask_parts(&data, &found);
        assert!(started.elapsed() < Duration::from_secs(20));
        assert_eq!(shown.1, [(shown.0.len(), KEEP_OUTPUT_BYTES)]);
        assert!(shown.0.starts_with("<環境変数 B>".as_bytes()));
    }

    // ------------------------------------------------------------ 旧版との照らし(`r4v3_mask.py` と同じ手順)

    struct Random(u64);

    impl Random {
        fn below(&mut self, limit: usize) -> usize {
            let next = self.0.wrapping_mul(6_364_136_223_846_793_005);
            self.0 = next.wrapping_add(1_442_695_040_888_963_407);
            (self.0 >> 33) as usize % limit
        }

        fn pick<T: Copy>(&mut self, items: &[T]) -> T {
            items[self.below(items.len())]
        }

        fn letters(&mut self, limit: usize) -> Vec<u8> {
            (0..self.below(limit)).map(|_| self.pick(b"ab")).collect()
        }

        fn segment(&mut self) -> Vec<u8> {
            match self.below(3) {
                0 => vec![b'a'; self.below(14)],
                1 => self.letters(14),
                _ => self.pick(&WORDS).to_vec(),
            }
        }
    }

    const NAMES: [&[u8]; 7] = [
        b"A",
        b"B\n",
        b"C\r",
        b"\xff",
        b"\xee\x80\x80",
        b"GIT_X",
        b"\xe5\x90\x8d",
    ];
    const WORDS: [&[u8]; 5] = [
        b"secret-value",
        b"value-secret",
        b"\x80\xfe\xffbinary!",
        b"abababab",
        b"aaaaaaab",
    ];
    const SEPARATORS: [&[u8]; 6] = [b"", b"\n", b" ", b"\t", b"\r\n", b" \n "];

    fn put(sum: &mut Sha256, raw: &[u8]) {
        sum.update((raw.len() as u64).to_be_bytes());
        sum.update(raw);
    }

    fn one_case(random: &mut Random, sum: &mut Sha256) {
        let mut environ = PythonEnviron::from_entries(Vec::<Vec<u8>>::new());
        let mut pool: Vec<Vec<u8>> = vec![b"/tmp/clean-x".to_vec()];
        pool.push(
            random
                .pick(&[&b"/tmp/clean-x"[..], b"/real/tmp/clean-x"])
                .to_vec(),
        );
        let copies = pool.clone();
        for _ in 0..random.below(5) {
            let name = random.pick(&NAMES);
            let mut value = Vec::new();
            for _ in 0..=random.below(3) {
                value.extend(random.segment());
                value.extend(random.pick(&SEPARATORS));
            }
            environ.insert(name, &value);
            pool.push(value);
        }
        let mut data = Vec::new();
        for _ in 0..random.below(9) {
            match random.below(5) {
                0 => data.extend(&pool[random.below(pool.len())]),
                1 => {
                    let value = &pool[random.below(pool.len())];
                    let start = random.below(value.len() + 1);
                    let end = start + random.below(value.len() - start + 1);
                    data.extend(&value[start..end]);
                }
                2 => data.extend(random.segment()),
                3 => data.push(b'\n'),
                _ => data.extend(b"xyz"),
            }
        }
        let table = mask_table(&environ, &copies);
        for (value, replacement) in &table.entries {
            put(sum, value);
            put(sum, replacement);
        }
        let (masked, spans) = mask_parts(&data, &table);
        put(sum, &masked);
        for (after, before) in spans {
            put(sum, format!("{after} {before}").as_bytes());
        }
        let total = data.len() + random.below(2) * random.below(50);
        for keep in [1 + random.below(40), KEEP_OUTPUT_BYTES] {
            let (kept, start) = kept_within(keep, &data, total, &table);
            put(sum, &kept);
            put(sum, start.to_string().as_bytes());
        }
    }

    #[test]
    fn random_inputs_match_the_legacy_results() {
        let raw = include_bytes!("../../../../../ci/review_guard_fixtures/r4v3_mask.json");
        let Ok(PyValue::Dict(fixed)) = loads_bytes(raw, Hooks::None, PyCtx::new(1)) else {
            panic!("固定の期待が JSON の辞書でない");
        };
        let number = |key: &str| match fixed.get_str(key) {
            Some(PyValue::Int(value)) => value.to_i64().unwrap(),
            _ => panic!("{key} が整数でない"),
        };
        let digests = fixed.get_str("digests").unwrap().as_list().unwrap();
        let (count, group) = (number("count") as usize, number("group") as usize);
        assert!(count >= 5000 && digests.len() == count.div_ceil(group));
        let mut random = Random(number("seed") as u64);
        for (index, expected) in digests.iter().enumerate() {
            let mut sum = Sha256::new();
            for _ in 0..group.min(count - index * group) {
                one_case(&mut random, &mut sum);
            }
            let found: String = sum.finalize().iter().map(|b| format!("{b:02x}")).collect();
            assert!(
                text_of(&found).py_eq(expected),
                "{index} 番目の組が旧版と違う"
            );
        }
    }
}
