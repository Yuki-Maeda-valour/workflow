//! ファイル操作の行き先と中身の検査、同じ行の前の部分の控え。
//! `d` は、その関数が動くフレームの再帰の深さ(`paths` の説明)。
use super::fold::fold;
use super::paths::{
    Ctx, Outcome, WriteOptions, basename, eq, inside, inspect_failure, isdir, islink, join,
    listing, lstat, one_of, other, refuse, text, trim_slashes,
};
use super::place::Piped;
use crate::commands::environment_guard::pyops::Cps;
use crate::commands::environment_guard::pystr::truncate;
use std::collections::HashSet;
use std::time::{Duration, Instant};

const SEP: u32 = 0x2f;

/// 1 回の判定で並べる項目の数と時間の上限。
const TREE_ITEMS: usize = 20000;
const TREE_TIME: Duration = Duration::from_secs(15);

/// 同じ行の前の部分の控え。
#[derive(Default)]
pub struct Track {
    /// 変えうる場所(`fold` した形)と、作り直し・削除・移動か。
    pub changed: Vec<(Cps, bool)>,
    /// 何を変えるか分からないコマンドがある。
    pub unknown: bool,
    /// 作業ツリーとリンクを変えうる Git がある。
    pub git_tree: bool,
    /// 今見ている部分の、同じパイプラインの後ろに、何かを変えうる物がある。
    pub piped_change: bool,
    /// 今見ている部分の、同じパイプラインの後ろに、リンクを戻すか置く物がある。
    pub piped_links: bool,
    /// Git が動くフォルダの中身を変えうる物が、前にある。
    pub place_unknown: bool,
    /// 同じパイプラインの後ろの部分が、Git が動くフォルダの中身を変えうる度合い。
    pub place_piped: Piped,
    /// 今見ている部分が、リンクを置いてよい(後ろとパイプの相手が、ファイルに触らない物だけ)。
    pub may_place: bool,
    /// 今見ているコマンドがリンクを消す。
    pub dropped_link: bool,
    /// リンクを動かすか消す。
    pub links_moved: bool,
    /// リンクを置く場所(`fold` した形)。
    new_links: HashSet<Cps>,
    items: usize,
    start: Option<Instant>,
}

/// フォルダの直下の 1 項目。
struct Entry {
    path: Cps,
    link: bool,
    folder: bool,
}

fn refused(name: &str, reason: &str, source: &[u32]) -> super::paths::Stop {
    other(text([
        name.into(),
        reason.into(),
        truncate(source, 200).into(),
    ]))
}

/// 中身の検査を始めてからの時間が、上限を超えていれば拒否する。
fn check_time(start: Option<Instant>) -> Outcome<()> {
    if start.is_some_and(|start| start.elapsed() > TREE_TIME) {
        let seconds = TREE_TIME.as_secs();
        return Err(refuse(&format!("中身の検査が上限({seconds} 秒)を超える")));
    }
    Ok(())
}

impl Ctx<'_> {
    /// 前の部分がリンクを動かした後は、リンクを通るパスを拒否する。
    pub fn steady(&self, d: usize, path: &[u32]) -> Outcome<()> {
        if !self.track.links_moved {
            return Ok(());
        }
        let mut at = vec![SEP];
        for part in path.split(|c| *c == SEP) {
            if part.is_empty() || eq(part, ".") {
                continue;
            }
            let here = join(&at, part);
            if !eq(part, "..") && (islink(&here)? || self.track.new_links.contains(&fold(&here))) {
                return Err(refused(
                    "",
                    "同じ行の前の部分が動かしたリンクで行き先が変わりうる: ",
                    path,
                ));
            }
            at = self.realpath(d, &here)?;
        }
        Ok(())
    }

    /// 前か、同じパイプラインの後ろの部分がリンクを変えうるときは、`/dev/null` のほかの書き込みを拒否する。
    pub fn settled(&self, path: &[u32], what: &str) -> Outcome<()> {
        let changes = self.track.git_tree || self.track.piped_links;
        if changes && !eq(path, "/dev/null") {
            let reason = "の場所を、同じ行の別の部分が変えうる: ";
            return Err(refused(what, reason, path));
        }
        Ok(())
    }

    /// 前の部分が、`loc` か、その祖先か子孫を変えうるか。
    pub fn may_change(&self, loc: &[u32], rebuilt_only: bool) -> bool {
        let loc = fold(loc);
        self.track.changed.iter().any(|(at, rebuilt)| {
            (*rebuilt || !rebuilt_only) && (inside(at, &loc) || inside(&loc, at))
        })
    }

    /// 前の部分が変えうる場所を控える。リンクを通すと先のファイルが変わるので、リンクと先の両方を入れる。`d` は、控える列を作るフレームの深さ。
    pub fn note_changed(&mut self, d: usize, paths: &[Cps], rebuilt: bool) -> Outcome<()> {
        for path in paths {
            let found = self.locate(d + 1, path)?;
            let both = [found.loc, found.full].map(|at| (fold(&at), rebuilt));
            self.track.changed.extend(both);
        }
        Ok(())
    }

    fn check_tree_time(&self) -> Outcome<()> {
        check_time(self.track.start)
    }

    /// フォルダの直下を、OS が返した順に並べる。
    fn entries(&mut self, directory: &[u32]) -> Outcome<Vec<Entry>> {
        let failed = |error| inspect_failure(&[], "中身を検査できない: ", error);
        self.track.start.get_or_insert_with(Instant::now);
        let mut out = Vec::new();
        for path in listing(directory).map_err(failed)? {
            let path = path.map_err(failed)?;
            self.track.items += 1;
            if self.track.items > TREE_ITEMS {
                return Err(refuse(&format!("中身の数が上限({TREE_ITEMS})を超える")));
            }
            self.check_tree_time()?;
            let meta = lstat(&path).map_err(failed)?;
            out.push(Entry {
                path,
                link: meta.file_type().is_symlink(),
                folder: meta.is_dir(),
            });
        }
        self.check_tree_time()?;
        Ok(out)
    }

    /// 中身を、リンクをたどらずに並べて検査する。溜めた拒否が 1 つでもあれば、そこで終える。
    fn check_tree(
        &mut self,
        d: usize,
        name: &str,
        source: &[u32],
        targets: &[Cps],
        links: &mut Vec<Cps>,
    ) -> Outcome<()> {
        let what = format!("{name} の中身の行き先");
        let mut stack = vec![(source.to_vec(), targets.to_vec())];
        while let Some((directory, bases)) = stack.pop() {
            for entry in self.entries(&directory)? {
                self.check_tree_time()?;
                let child = basename(&entry.path);
                let placed: Vec<Cps> = bases.iter().map(|base| join(base, child)).collect();
                for target in &placed {
                    self.check_write(d + 1, target, &what, WriteOptions::default())?;
                }
                if name == "mv" && !self.remove_allowed(&entry.path, entry.link, entry.folder, true)
                {
                    let rel = self.rel(&entry.path);
                    self.protected(text([
                        "mv の元の中身が保護パスの下で W の外: ".into(),
                        truncate(&rel, 200).into(),
                    ]));
                }
                if self.has_protected() {
                    return Ok(());
                }
                if entry.link {
                    links.extend_from_slice(&placed);
                }
                if entry.folder {
                    stack.push((entry.path, placed));
                }
            }
        }
        self.check_tree_time()
    }

    /// `cp`・`mv` の、実際に置く場所と元の検査。
    pub fn check_transfer(
        &mut self,
        d: usize,
        name: &str,
        recursive: bool,
        sources: &[Cps],
        dest: &[u32],
    ) -> Outcome<()> {
        let moving = name == "mv";
        let what = format!("{name} の行き先");
        let (mut links, mut records, mut moved) = (Vec::new(), Vec::new(), false);
        let dest_loc = self.locate(d + 1, dest)?.loc;
        let unknown = self.track.unknown || self.track.piped_change;
        for source in sources {
            let base = Some(basename(trim_slashes(source)))
                .filter(|base| !base.is_empty() && !one_of(base, &[".", ".."]));
            let found = self.locate(d + 1, source)?;
            let real = self.realpath(d, dest)?;
            let inner = base.map_or_else(|| real.clone(), |base| join(&real, base));
            let targets = if unknown || self.may_change(&dest_loc, false) {
                vec![inner, dest.to_vec()]
            } else if isdir(dest)? {
                vec![inner]
            } else {
                vec![dest.to_vec()]
            };
            for target in &targets {
                self.check_write(d + 1, target, &what, WriteOptions::default())?;
            }
            if moving || recursive {
                if found.link && source.last() == Some(&SEP) {
                    return Err(refused(name, " の元が、末尾の / でたどるリンク: ", source));
                }
                let meta = match lstat(&found.loc) {
                    Err(error) if error.type_name == "FileNotFoundError" => {
                        return Err(refused(name, " の元が判定のときに無い: ", source));
                    }
                    result => result?,
                };
                if meta.is_dir() {
                    if unknown || self.may_change(&found.loc, false) {
                        return Err(refused(
                            name,
                            " の元の中身を、同じ行の別の部分が変えうる: ",
                            source,
                        ));
                    }
                    if moving && inside(&self.cwd, &found.loc) {
                        return Err(refused(name, " の元が作業ディレクトリを含む: ", source));
                    }
                    self.check_tree(d + 1, name, &found.loc, &targets, &mut links)?;
                } else if self.may_change(&found.loc, true) {
                    return Err(refused(
                        name,
                        " の元を、同じ行の別の部分が作り直しうる: ",
                        source,
                    ));
                }
                if found.link {
                    links.extend_from_slice(&targets);
                    moved |= moving;
                }
                if moving {
                    records.push((fold(&found.loc), true));
                }
            }
            for target in &targets {
                let found = self.locate(d + 3, target)?;
                let both = [found.loc, found.full].map(|at| (fold(&at), moving || recursive));
                records.extend(both);
            }
            if self.has_protected() {
                return Ok(());
            }
        }
        self.track.changed.append(&mut records);
        // 置いたリンクは判定のときに無いので、同じ行のほかの部分や、2 つ目からの元が通ると、行き先を検査できない。
        if !links.is_empty() && (sources.len() > 1 || !self.track.may_place) {
            return Err(refused(
                name,
                " がリンクを置く。元を 1 つにして、同じ行のほかのコマンドと分ける: ",
                dest,
            ));
        }
        if !links.is_empty() || moved {
            self.track.links_moved = true;
            for target in &links {
                let loc = self.locate(d + 3, target)?.loc;
                self.track.new_links.insert(fold(&loc));
                self.check_tree_time()?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_time_limit_is_fifteen_seconds() {
        let before = |seconds| Instant::now().checked_sub(Duration::from_secs(seconds));
        assert_eq!(TREE_TIME, Duration::from_secs(15));
        // 単調時計が 10 秒より若い機械では引けないので、引けたことも確かめる。
        let early = before(10);
        assert!(check_time(None).is_ok() && early.is_some() && check_time(early).is_ok());
        let now = before(16);
        assert!(now.is_some() && check_time(now).is_err());
    }
}
