//! 1 文字の判定(旧版の `str.isdigit`・`str.isalnum` と、名前の正規表現)。
//!
//! 判定の基準は CPython 3.10.11(Unicode 13.0.0)の表である。版によって判定が分かれる文字(13.0.0 で未割り当てで、後の版で
//! 数字・英数字になった文字)は別の表に置き、使う所が、拒否の側になるように読む(sed の区切りは両方の表を英数字と見る。
//! sed の番地は 3.10.11 の表だけを数字と見る)。
use super::char_tables::{ALNUM, DIGIT, LATER_ALNUM, LATER_DIGIT};

fn within(c: u32, table: &[(u32, u32)]) -> bool {
    let at = table.partition_point(|&(_, end)| end < c);
    table.get(at).is_some_and(|&(start, _)| start <= c)
}

/// `str.isdigit()` の 1 文字版。
pub fn is_digit(c: u32) -> bool {
    within(c, DIGIT)
}

/// 後の版で数字になった文字か。
pub fn is_later_digit(c: u32) -> bool {
    within(c, LATER_DIGIT)
}

/// どれかの版で数字の文字か。
pub fn is_any_digit(c: u32) -> bool {
    is_digit(c) || is_later_digit(c)
}

/// どれかの版で英数字の文字か。
pub fn is_any_alnum(c: u32) -> bool {
    within(c, ALNUM) || within(c, LATER_ALNUM)
}

/// `[A-Za-z_][A-Za-z0-9_]*` の全体の一致(旧版の `IDENT`)。
pub fn is_ident(text: &[u32]) -> bool {
    !(0x30..=0x39).contains(text.first().unwrap_or(&0x30)) && text.iter().all(|&c| is_word(c))
}

/// `[A-Za-z0-9_]`。
pub fn is_word(c: u32) -> bool {
    u8::try_from(c).is_ok_and(|c| c.is_ascii_alphanumeric() || c == b'_')
}

#[cfg(test)]
mod tests {
    use super::super::char_tables::{LATER_COUNTS, UNASSIGNED};
    use super::*;
    use crate::commands::environment_guard::pystr::cps;

    fn count(table: &[(u32, u32)]) -> usize {
        table
            .iter()
            .map(|(start, end)| (end - start + 1) as usize)
            .sum()
    }

    #[test]
    fn the_tables_are_sorted_and_have_the_recorded_sizes() {
        for table in [DIGIT, ALNUM, LATER_DIGIT, LATER_ALNUM, UNASSIGNED] {
            assert!(table.iter().all(|(start, end)| start <= end));
            assert!(table.windows(2).all(|pair| pair[0].1 + 1 < pair[1].0));
        }
        assert_eq!((count(DIGIT), count(ALNUM)), (778, 133_022));
        assert_eq!(count(UNASSIGNED), 830_672);
        assert_eq!((count(LATER_DIGIT), count(LATER_ALNUM)), LATER_COUNTS);
        assert_eq!(LATER_COUNTS, (143, 14_648));
    }

    #[test]
    fn the_later_tables_cover_the_standard_library_and_nothing_assigned() {
        for c in char::MIN..=char::MAX {
            let code = u32::from(c);
            let unassigned = within(code, UNASSIGNED);
            if unassigned && c.is_numeric() {
                assert!(is_later_digit(code), "{code:x}");
            }
            if unassigned && c.is_alphanumeric() {
                assert!(within(code, LATER_ALNUM), "{code:x}");
            }
            if is_later_digit(code) || within(code, LATER_ALNUM) {
                assert!(unassigned, "{code:x}");
            }
            if is_digit(code) || within(code, ALNUM) {
                assert!(!unassigned, "{code:x}");
            }
        }
    }

    #[test]
    fn names_follow_the_ascii_pattern() {
        for (text, expected) in [
            ("LC_ALL", true),
            ("_a9", true),
            ("", false),
            ("9a", false),
            ("a-b", false),
            ("é", false),
        ] {
            assert_eq!(is_ident(&cps(text)), expected, "{text}");
        }
    }
}
