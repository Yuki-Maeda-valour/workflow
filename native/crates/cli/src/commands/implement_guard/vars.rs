//! S3I-B: 旧版の bash の変数のうち、子の環境に出るもの(呼出元が同じ名前を export した変数)の再現。
//!
//! bash 5.2.21 の規則(`variables.c`):
//! - 受け継いだ名前(export の印つき)へ代入すると、子の環境の値が変わる。受け継いでいない名前は
//!   export されないので、子へ渡らない(だから受け継いだ名前だけを追う)。
//! - `local x` は、外の x が export の印つきなら、印を継ぐ(`make_local_variable`)。値を入れる前の
//!   local は見えない(`att_invisible`)ので、子の環境には外の値が出る(`flatten` は見えない local を
//!   飛ばし、外の名前を拾う)。値を入れると local の値が出る。関数を出ると local は消える。
//! - 配列(`local -A x=()`・`x=()`)にした名前は、見える項目として外の名前を隠し、配列は子へ渡らない
//!   ので、その名前は子の環境から消える。
//! - `unset x` は、その名前を消す(外の値は出ない)。
//!
//! 追加の決定 4(2026-11-12 14:24)により、take の経路で旧版が代入する名前は、どれも起動の地点ごとに
//! 旧版と同じ値で子へ渡す。
use std::collections::{BTreeMap, BTreeSet};

/// 1 つの項目の値。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Slot {
    /// 値を入れる前の local(外の値が出る)。
    Invisible,
    /// 文字列の値。
    Value(Vec<u8>),
    /// 配列(子へ渡らず、外の値も隠す)。
    Array,
    /// `unset` した(子へ渡らない)。
    Unset,
}

/// 子へ渡る環境の値(追う名前ごと。`None` は渡さない)。
pub type Exported = Vec<(Vec<u8>, Option<Vec<u8>>)>;

/// 旧版の変数(子の環境に出る名前だけ)。
#[derive(Clone, Debug, Default)]
pub struct Vars {
    tracked: BTreeSet<Vec<u8>>,
    global: BTreeMap<Vec<u8>, Slot>,
    frames: Vec<Vec<(Vec<u8>, Slot)>>,
    /// 最後に環境を作った行(受け継いだ `LINENO` の値。受け継いでいなければ追わない)。
    pub lineno: Option<u32>,
    /// 環境を作り直す印(bash の `array_needs_making`)。
    dirty: bool,
    /// 最後に作った環境の値。印が立つまで、子はこの値を見る。
    made: Exported,
}

impl Vars {
    /// 受け継いだ名前(識別子)と、その値で始める。
    pub fn new(imported: &[(Vec<u8>, Vec<u8>)], lineno: bool) -> Self {
        let mut vars = Self {
            lineno: lineno.then_some(0),
            dirty: true,
            ..Self::default()
        };
        // 旧版が export する名前(子の環境の値は表で決めるが、local と代入は作り直しの印を立てる)。
        for name in ["LC_ALL", "GIT_NO_LAZY_FETCH", "GIT_OPTIONAL_LOCKS"] {
            vars.tracked.insert(name.as_bytes().to_vec());
        }
        for (name, value) in imported {
            if super::childenv::identifier(name) {
                vars.tracked.insert(name.clone());
                vars.global.insert(name.clone(), Slot::Value(value.clone()));
            }
        }
        vars
    }

    fn is_tracked(&self, name: &str) -> bool {
        self.tracked.contains(name.as_bytes())
    }

    /// 環境を作り直す印を立てる(`array_needs_making = 1`)。
    pub fn mark(&mut self) {
        self.dirty = true;
    }

    /// 名前のどれかを `local` にして、子を起動せずに出た関数(出るときに印が立つ)。
    pub fn touch(&mut self, names: &[&str]) {
        if names.iter().any(|name| self.is_tracked(name)) {
            self.mark();
        }
    }

    /// fork の前(`maybe_make_export_env`)。印が立っていれば、その行で作り直す。
    pub fn fork_at(&mut self, line: u32) {
        if self.dirty {
            self.dirty = false;
            self.made = self.current();
            if self.lineno.is_some() {
                self.lineno = Some(line);
            }
        }
    }

    /// 子へ渡る値と `LINENO`(bash 5.2.21。基準の容器で測った規則)。
    /// - 親が起動する外の命令とコマンド置換: 印が立っていれば、親がその行で作り直してから fork する
    ///   (`maybe_make_export_env`)。子は、最後に作り直した時点の値を見る。
    /// - 裏のサブシェルの最後の命令(`( git … ) &`): サブシェルが `SHLVL` を 1 下げて印を立てるので、子は
    ///   その行と今の値を見る。親の印は変わらない。
    /// - その命令だけの一時の代入つき: 子はその行と今の値を見る。
    pub fn child(
        &mut self,
        line: u32,
        background: bool,
        own_temp: bool,
    ) -> (Option<u32>, Exported) {
        if !background {
            self.fork_at(line);
        }
        if background || own_temp {
            return (self.lineno.map(|_| line), self.current());
        }
        (self.lineno, self.made.clone())
    }

    /// 一時の代入つきの組み込みの命令の後(`dispose_used_env_vars`。すぐ作り直す)。
    pub fn remake_at(&mut self, line: u32) {
        self.mark();
        self.fork_at(line);
    }

    /// `name=value`(内側から見て最初に見つかった項目へ。無ければ global)。
    pub fn set(&mut self, name: &str, value: impl AsRef<[u8]>) {
        if !self.is_tracked(name) {
            return;
        }
        let value = Slot::Value(value.as_ref().to_vec());
        for frame in self.frames.iter_mut().rev() {
            if let Some(slot) = frame
                .iter_mut()
                .find(|(n, _)| n.as_slice() == name.as_bytes())
            {
                slot.1 = value;
                self.mark();
                return;
            }
        }
        self.global.insert(name.as_bytes().to_vec(), value);
        self.mark();
    }

    /// `name=()`(global か、内側の項目を配列にする)。もう配列なら、印は立たない。
    pub fn set_array(&mut self, name: &str) {
        if !self.is_tracked(name) {
            return;
        }
        let slot = self
            .frames
            .iter_mut()
            .rev()
            .find_map(|frame| {
                frame
                    .iter_mut()
                    .find(|(n, _)| n.as_slice() == name.as_bytes())
            })
            .map(|(_, slot)| slot);
        let before = match slot {
            Some(slot) => Some(std::mem::replace(slot, Slot::Array)),
            None => self.global.insert(name.as_bytes().to_vec(), Slot::Array),
        };
        if before != Some(Slot::Array) {
            self.mark();
        }
    }

    /// `unset name`。
    pub fn unset(&mut self, name: &str) {
        if !self.is_tracked(name) {
            return;
        }
        for frame in self.frames.iter_mut().rev() {
            if let Some(slot) = frame
                .iter_mut()
                .find(|(n, _)| n.as_slice() == name.as_bytes())
            {
                slot.1 = Slot::Unset;
                self.mark();
                return;
            }
        }
        self.global.insert(name.as_bytes().to_vec(), Slot::Unset);
        self.mark();
    }

    /// 関数に入る。
    pub fn enter(&mut self) {
        self.frames.push(Vec::new());
    }

    /// 関数を出る(export の印つきの local を消すと、作り直しの印が立つ)。
    pub fn leave(&mut self) {
        if let Some(frame) = self.frames.pop()
            && !frame.is_empty()
        {
            self.mark();
        }
    }

    /// `local name`(値なし)。
    pub fn local(&mut self, names: &[&str]) {
        for name in names {
            self.local_slot(name, Slot::Invisible);
        }
    }

    /// `local name=value`。
    pub fn local_set(&mut self, name: &str, value: impl AsRef<[u8]>) {
        self.local_slot(name, Slot::Value(value.as_ref().to_vec()));
    }

    /// `local -A name=()`・`local name=()`(印は立たない。次に作り直すまで、子は外の値を見る)。
    pub fn local_array(&mut self, names: &[&str]) {
        for name in names {
            self.local_slot(name, Slot::Array);
        }
    }

    fn local_slot(&mut self, name: &str, slot: Slot) {
        if !self.is_tracked(name) {
            return;
        }
        let assigned = !matches!(slot, Slot::Invisible);
        let marks = matches!(slot, Slot::Value(_));
        if let Some(frame) = self.frames.last_mut() {
            if let Some(found) = frame
                .iter_mut()
                .find(|(n, _)| n.as_slice() == name.as_bytes())
            {
                if assigned {
                    found.1 = slot;
                }
            } else {
                frame.push((name.as_bytes().to_vec(), slot));
            }
        } else {
            // 関数の外の local は無い(旧版は関数の中だけで使う)。global への代入として扱う。
            self.global.insert(name.as_bytes().to_vec(), slot);
        }
        if marks {
            self.mark();
        }
    }

    /// 今作り直したときの、子の環境に出す値。
    fn current(&self) -> Exported {
        let mut out = Vec::new();
        for name in &self.tracked {
            out.push((name.clone(), self.visible(name)));
        }
        out
    }

    fn visible(&self, name: &[u8]) -> Option<Vec<u8>> {
        for frame in self.frames.iter().rev() {
            if let Some((_, slot)) = frame.iter().find(|(n, _)| n.as_slice() == name) {
                match slot {
                    Slot::Invisible => break,
                    Slot::Value(value) => return Some(value.clone()),
                    Slot::Array | Slot::Unset => return None,
                }
            }
        }
        // 見えない local は、外の local を飛ばして global の値を出す(`flatten` は外の文脈も順に拾う)。
        for frame in self.frames.iter().rev() {
            if let Some((_, slot)) = frame.iter().find(|(n, _)| n.as_slice() == name) {
                match slot {
                    Slot::Invisible => continue,
                    Slot::Value(value) => return Some(value.clone()),
                    Slot::Array | Slot::Unset => return None,
                }
            }
        }
        match self.global.get(name) {
            Some(Slot::Value(value)) => Some(value.clone()),
            _ => None,
        }
    }

    /// 今の値(旧版のスクリプトが読む値。追っていない名前は `None`)。
    pub fn value(&self, name: &str) -> Option<Vec<u8>> {
        self.visible(name.as_bytes())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn vars() -> Vars {
        Vars::new(
            &[
                (b"rc".to_vec(), b"outer".to_vec()),
                (b"p".to_vec(), b"P".to_vec()),
            ],
            false,
        )
    }

    #[test]
    fn invisible_local_shows_the_outer_value() {
        let mut v = vars();
        v.enter();
        v.local(&["rc"]);
        assert_eq!(v.value("rc"), Some(b"outer".to_vec()));
        v.set("rc", "0");
        assert_eq!(v.value("rc"), Some(b"0".to_vec()));
        v.leave();
        assert_eq!(v.value("rc"), Some(b"outer".to_vec()));
    }

    #[test]
    fn array_local_hides_the_name() {
        let mut v = vars();
        v.enter();
        v.local_array(&["p"]);
        assert_eq!(v.value("p"), None);
        v.leave();
        assert_eq!(v.value("p"), Some(b"P".to_vec()));
    }

    #[test]
    fn children_see_the_values_of_the_last_rebuild() {
        let mut v = vars();
        let p = |v: &mut Vars, line| {
            let (_, made) = v.child(line, false, false);
            made.into_iter()
                .find(|(n, _)| n == b"p")
                .and_then(|(_, p)| p)
        };
        assert_eq!(p(&mut v, 1), Some(b"P".to_vec()));
        v.enter();
        v.local_array(&["p"]);
        assert_eq!(p(&mut v, 2), Some(b"P".to_vec()));
        v.set("rc", "1");
        assert_eq!(p(&mut v, 3), None);
        v.leave();
        assert_eq!(p(&mut v, 4), Some(b"P".to_vec()));
    }

    #[test]
    fn untracked_names_are_ignored() {
        let mut v = vars();
        v.set("other", "x");
        assert!(v.current().iter().all(|(n, _)| n != b"other"));
    }

    #[test]
    fn nested_invisible_skips_to_an_outer_visible_local() {
        let mut v = vars();
        v.enter();
        v.local_set("rc", "a");
        v.enter();
        v.local(&["rc"]);
        assert_eq!(v.value("rc"), Some(b"a".to_vec()));
        v.leave();
        v.leave();
    }
}
