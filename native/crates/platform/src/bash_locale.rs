//! Mac の地域設定で、bash と同じ libc の関数を呼ぶ(R4X-4)。
//!
//! 旧版の bash は、字の区切り・空白・印字できるかを libc の `mbrtowc`・`iswspace`・`iswprint`・`isspace`・`isprint` で
//! 決める。Mac の libc の規則は glibc と違いうるので、表を写さず、同じ libc の `*_l` の関数を呼ぶ。
//! プロセス全体の地域設定(`setlocale`)は変えない。
use crate::implement_agent::{MbState, mac_codeset_of, mbrtowc_l};
use std::ffi::CString;
use std::os::raw::{c_char, c_int};

// `libc` の crate に無い、libSystem の `<xlocale.h>` の関数。`wint_t` は Mac では `int`。
unsafe extern "C" {
    fn iswspace_l(wide: c_int, locale: libc::locale_t) -> c_int;
    fn iswprint_l(wide: c_int, locale: libc::locale_t) -> c_int;
    fn isspace_l(byte: c_int, locale: libc::locale_t) -> c_int;
    fn isprint_l(byte: c_int, locale: libc::locale_t) -> c_int;
}

/// `mbrtowc` の結果。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Decoded {
    /// 1 字(バイト数と、ワイド文字の値)。
    Valid(usize, i32),
    Invalid,
    /// 続きのバイトが足りない。
    Incomplete,
}

/// `newlocale` で作った地域設定。捨てるときに必ず `freelocale` する。
#[derive(Debug)]
pub struct Locale(libc::locale_t);

impl Drop for Locale {
    fn drop(&mut self) {
        // SAFETY: `open` が確かめた null でない locale で、この型だけが持つ。解放はここの 1 回だけ。
        unsafe { libc::freelocale(self.0) };
    }
}

impl Locale {
    /// `LC_CTYPE` だけを `name` にした地域設定。入っていなければ `None`。
    pub fn open(name: &[u8]) -> Option<Self> {
        let name = CString::new(name).ok()?;
        // SAFETY: NUL で終わる名前と、null の基(C の地域設定)を渡す。どちらも呼出しの間は有効。
        let locale =
            unsafe { libc::newlocale(libc::LC_CTYPE_MASK, name.as_ptr(), std::ptr::null_mut()) };
        (!locale.is_null()).then_some(Self(locale))
    }

    /// 文字コードの名前(`mac_codeset_of`。無ければ空)。
    pub fn codeset(&self) -> Vec<u8> {
        // SAFETY: `open` が確かめた null でない locale で、まだ解放していない。
        unsafe { mac_codeset_of(self.0) }.unwrap_or_default()
    }

    /// 始めの状態からの `mbrtowc`(空の値は「足りない」)。
    pub fn decode(&self, bytes: &[u8]) -> Decoded {
        let mut wide: libc::wchar_t = 0;
        let mut state = MbState([0; 128]);
        // SAFETY: 読む長さは `bytes` の長さ。`wide` と、全部 0(始めの状態)の `state` は呼出しの間だけ貸す。locale は有効。
        let length = unsafe {
            mbrtowc_l(
                &mut wide,
                bytes.as_ptr().cast::<c_char>(),
                bytes.len(),
                &mut state,
                self.0,
            )
        };
        const INVALID: usize = usize::MAX;
        const INCOMPLETE: usize = usize::MAX - 1;
        match length {
            INVALID => Decoded::Invalid,
            INCOMPLETE => Decoded::Incomplete,
            // NUL は 0 が返る。1 バイトの字として扱う。
            length => Decoded::Valid(length.max(1), wide),
        }
    }

    /// `iswspace`。`wide` は、この locale の `decode` が返した値。
    pub fn wide_space(&self, wide: i32) -> bool {
        // SAFETY: 値を渡すだけで、メモリーは貸さない。locale は有効。
        unsafe { iswspace_l(wide, self.0) != 0 }
    }

    /// `iswprint`。`wide` は、この locale の `decode` が返した値。
    pub fn wide_print(&self, wide: i32) -> bool {
        // SAFETY: 値を渡すだけで、メモリーは貸さない。locale は有効。
        unsafe { iswprint_l(wide, self.0) != 0 }
    }

    /// 1 バイトの `isspace`。
    pub fn byte_space(&self, byte: u8) -> bool {
        // SAFETY: 0〜255 の値は `isspace` の引数の範囲に入る。locale は有効。
        unsafe { isspace_l(c_int::from(byte), self.0) != 0 }
    }

    /// 1 バイトの `isprint`。
    pub fn byte_print(&self, byte: u8) -> bool {
        // SAFETY: 0〜255 の値は `isprint` の引数の範囲に入る。locale は有効。
        unsafe { isprint_l(c_int::from(byte), self.0) != 0 }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_c_locale_and_a_utf8_locale_are_opened() {
        // `UTF-8` は、`LC_CTYPE` だけが入っている名前。
        for name in ["C", "en_US.UTF-8", "UTF-8"] {
            assert!(Locale::open(name.as_bytes()).is_some(), "{name}");
        }
        assert!(Locale::open(b"xx_NONE.none").is_none());
        // 文字コードを書かない名前は、`nl_langinfo_l` が空を返しても UTF-8 と分かる。
        for (name, want) in [("en_US", "UTF-8"), ("ja_JP", "UTF-8"), ("C", "US-ASCII")] {
            let locale = Locale::open(name.as_bytes()).unwrap();
            assert_eq!(locale.codeset(), want.as_bytes(), "{name}");
        }
        let locale = Locale::open(b"en_US.UTF-8").unwrap();
        assert_eq!(locale.codeset(), b"UTF-8");
        assert_eq!(locale.decode(b"a"), Decoded::Valid(1, 0x61));
        assert_eq!(
            locale.decode("\u{3042}x".as_bytes()),
            Decoded::Valid(3, 0x3042)
        );
        assert_eq!(locale.decode(b"\xe3\x81"), Decoded::Incomplete);
        assert_eq!(locale.decode(b"\xe3\n"), Decoded::Invalid);
        assert!(locale.wide_space(0x3000) && !locale.wide_space(0x3042));
        assert!(locale.wide_print(0x3042) && !locale.wide_print(0x07));
        assert!(locale.byte_space(b'\t') && !locale.byte_space(b'a'));
        assert!(locale.byte_print(b'a') && !locale.byte_print(7));
    }
}
