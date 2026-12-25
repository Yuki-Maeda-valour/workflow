//! selector のコピー(`selector_copy_file` :983-989・`selector_copy_tree` :990-1001・`selector_git`
//! :1009-1020・`selector_prepare` :1031-1062)。`cp -L` は起動せず、Rust の中で同じ意味のコピーを作る
//! (リンクを辿って中身をコピーする。新しいファイルの mode は元の mode と umask 077 で決まり、時刻は
//! 写さない。在るファイルへは mode を変えずに中身を替える。途中で失敗したコピーは残る)。
//! 3 つのグロブ(`*`・`.[!.]*`・`..?*`)は、それぞれを C のバイト順で並べる。
use super::super::paths;
use super::super::shell::Flow;
use super::super::take::{Take, fault};
use super::bounded::Mode;
use std::ffi::OsStr;
use std::io::{Read, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::Path;

fn path(bytes: &[u8]) -> &Path {
    Path::new(OsStr::from_bytes(bytes))
}

/// フォルダの中の名前(`.` と `..` を除く。読めなければ空)。
fn names(dir: &[u8]) -> Vec<Vec<u8>> {
    let Ok(entries) = std::fs::read_dir(path(dir)) else {
        return Vec::new();
    };
    let mut out: Vec<Vec<u8>> = entries
        .filter_map(Result::ok)
        .map(|e| e.file_name().as_bytes().to_vec())
        .collect();
    out.sort();
    out
}

/// bash のグロブ `<dir>/*`・`<dir>/.[!.]*`・`<dir>/..?*` の並び(合わなければ字面のまま 1 つ)。
pub fn glob_three(dir: &[u8]) -> Vec<Vec<u8>> {
    let listing = names(dir);
    let join = |name: &[u8]| [dir, b"/", name].concat();
    let mut out = Vec::new();
    let plain: Vec<Vec<u8>> = listing
        .iter()
        .filter(|n| n.first() != Some(&b'.'))
        .map(|n| join(n))
        .collect();
    if plain.is_empty() {
        out.push(join(b"*"));
    } else {
        out.extend(plain);
    }
    let dot: Vec<Vec<u8>> = listing
        .iter()
        .filter(|n| n.len() >= 2 && n.first() == Some(&b'.') && n.get(1) != Some(&b'.'))
        .map(|n| join(n))
        .collect();
    if dot.is_empty() {
        out.push(join(b".[!.]*"));
    } else {
        out.extend(dot);
    }
    let dotdot: Vec<Vec<u8>> = listing
        .iter()
        .filter(|n| n.len() >= 3 && n.starts_with(b".."))
        .map(|n| join(n))
        .collect();
    if dotdot.is_empty() {
        out.push(join(b"..?*"));
    } else {
        out.extend(dotdot);
    }
    out
}

/// `<gd>/sharedindex.*` の並び(合わなければ字面のまま 1 つ)。
fn glob_shared_index(gd: &[u8]) -> Vec<Vec<u8>> {
    let found: Vec<Vec<u8>> = names(gd)
        .into_iter()
        .filter(|n| n.starts_with(b"sharedindex."))
        .map(|n| [gd, b"/", n.as_slice()].concat())
        .collect();
    if found.is_empty() {
        vec![[gd, b"/sharedindex.*"].concat()]
    } else {
        found
    }
}

/// `cp -L -- <src> <dst>` と同じ意味のコピー(成否)。
pub fn copy_follow(src: &[u8], dst: &[u8]) -> bool {
    let Ok(meta) = std::fs::metadata(path(src)) else {
        return false;
    };
    let target = if paths::is_dir(dst) {
        let base = src.rsplit(|b| *b == b'/').next().unwrap_or(src);
        [dst, b"/", base].concat()
    } else {
        dst.to_vec()
    };
    let Ok(mut input) = std::fs::File::open(path(src)) else {
        return false;
    };
    let Ok(mut output) = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(meta.mode() & 0o777)
        .open(path(&target))
    else {
        return false;
    };
    let mut buffer = vec![0u8; 131072];
    loop {
        match input.read(&mut buffer) {
            Ok(0) => break,
            Ok(n) => {
                if output
                    .write_all(buffer.get(..n).unwrap_or_default())
                    .is_err()
                {
                    return false;
                }
            }
            Err(error) if error.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => return false,
        }
    }
    true
}

impl Take<'_> {
    /// `selector_copy_file`(成否)。
    pub fn selector_copy_file(&mut self, src: &[u8], dst: &[u8]) -> Flow<bool> {
        // local src="$1" dst="$2" n
        self.vars.enter();
        self.vars.local_set("src", src);
        self.vars.local_set("dst", dst);
        self.vars.local(&["n"]);
        let result = self.selector_copy_file_body(src, dst);
        self.vars.leave();
        result
    }

    fn selector_copy_file_body(&mut self, src: &[u8], dst: &[u8]) -> Flow<bool> {
        if !(paths::is_file(src) && paths::readable(src)) {
            return Ok(false);
        }
        let size = super::budget::target_size(src);
        self.shell.tool_point("stat-target-size")?;
        let Some(size) = size else {
            return Ok(false);
        };
        self.set_num("n", size);
        let charged = self.config.budget.charge_copy(size);
        self.set_num("SELECT_COPY_BYTES", self.config.budget.select_copy);
        if !charged {
            return Ok(false);
        }
        self.parent_fork(988);
        let ok = match fault(self.shell, "fail:selector-copy") {
            Some(_) => false,
            None => copy_follow(src, dst),
        };
        // 旧版の `cp -L` の地点(Rust は起動しない)。
        self.shell.tool_point("cp-L")?;
        Ok(ok)
    }

    /// `selector_copy_tree`(成否)。
    pub fn selector_copy_tree(&mut self, src: &[u8], dst: &[u8], depth: u64) -> Flow<bool> {
        // local src="$1" dst="$2" depth="$3" p name
        self.vars.enter();
        self.vars.local_set("src", src);
        self.vars.local_set("dst", dst);
        self.vars.local_set("depth", depth.to_string());
        self.vars.local(&["p", "name"]);
        let result = self.selector_copy_tree_body(src, dst, depth);
        self.vars.leave();
        result
    }

    fn selector_copy_tree_body(&mut self, src: &[u8], dst: &[u8], depth: u64) -> Flow<bool> {
        if depth > 40 {
            return Ok(false);
        }
        if !(paths::is_dir(src) && paths::readable(src) && paths::executable(src)) {
            return Ok(false);
        }
        if !self.mkdir_p(994, &[dst.to_vec()], "selector-tree", false)? {
            return Ok(false);
        }
        for p in glob_three(src) {
            self.set("p", &p);
            if !paths::exists(&p) {
                if paths::is_link(&p) {
                    return Ok(false);
                }
                continue;
            }
            let name = p.rsplit(|b| *b == b'/').next().unwrap_or(&p).to_vec();
            self.set("name", &name);
            let target = [dst, b"/", name.as_slice()].concat();
            let ok = if paths::is_dir(&p) {
                self.selector_copy_tree(&p, &target, depth + 1)?
            } else {
                self.selector_copy_file(&p, &target)?
            };
            if !ok {
                return Ok(false);
            }
        }
        Ok(true)
    }

    /// `selector_git <out> <meta> …`(戻り値は旧版の `return` の値)。
    pub fn selector_git(&mut self, out: &[u8], meta: u64, rest: Vec<Vec<u8>>) -> Flow<i32> {
        // local out="$1" meta="$2" rc=0 size remaining
        self.vars.enter();
        self.vars.local_set("out", out);
        self.vars.local_set("meta", meta.to_string());
        self.vars.local_set("rc", "0");
        self.vars.local(&["size", "remaining"]);
        let result = self.selector_git_body(out, meta, rest);
        self.vars.leave();
        result
    }

    fn selector_git_body(&mut self, out: &[u8], meta: u64, rest: Vec<Vec<u8>>) -> Flow<i32> {
        let generated = self.config.select.generated;
        let ok = self.config.budget.reserve_generated(generated, 0, meta);
        self.sync_budget();
        if !ok {
            return Ok(125);
        }
        let remaining =
            super::budget::CONFIG_LIMIT as i128 - self.config.budget.select_output as i128;
        self.set("remaining", remaining.to_string());
        if remaining < 0 {
            return Ok(125);
        }
        let remaining = remaining as u64;
        self.g.git_used = true;
        self.set("GIT_USED", "1");
        let mut rc = self.bounded_stdout(out, remaining, Mode::Selector, rest)?;
        if rc != 0 {
            self.set("rc", rc.to_string());
        }
        let size = match self.g.bounded_size {
            Some(size) => size,
            None => match self.stat_size(out, "selector-size")? {
                Some(size) => size,
                None => return Ok(125),
            },
        };
        self.set_num("size", size);
        if size > remaining {
            return Ok(125);
        }
        self.config.budget.select_output += size;
        self.set_num("SELECT_OUTPUT_BYTES", self.config.budget.select_output);
        if rc == 0 {
            rc = 0;
        }
        Ok(rc)
    }

    /// `selector_prepare` :1031-1062。
    pub fn selector_prepare(&mut self, id: usize) -> Flow<bool> {
        // local id="$1" gd common p content hashfmt refs size LC_ALL=C
        self.vars.enter();
        self.vars.local_set("id", id.to_string());
        self.vars
            .local(&["gd", "common", "p", "content", "hashfmt", "refs", "size"]);
        self.vars.local_set("LC_ALL", "C");
        let result = self.selector_prepare_body(id);
        self.vars.leave();
        result
    }

    fn selector_prepare_body(&mut self, id: usize) -> Flow<bool> {
        let ctx = self.config.ctx.list.get(id).cloned().unwrap_or_default();
        let (gd, common) = (ctx.gd.clone(), ctx.common.clone());
        self.set("gd", &gd);
        self.set("common", &common);
        self.config.select.current = id;
        self.config.select.seq += 1;
        let work = self.shell.work.clone().unwrap_or_default();
        let private = [
            work.as_slice(),
            format!("/selector-{}.git", self.config.select.seq).as_bytes(),
        ]
        .concat();
        self.config.select.private.clone_from(&private);
        self.set_num("SELECT_CURRENT", id as u64);
        self.set_num("SELECT_SEQ", self.config.select.seq);
        self.set("SELECT_PRIVATE", &private);
        self.config.select.objects = [common.as_slice(), b"/objects"].concat();
        self.config.select.alternates.clear();
        if id == 0 {
            let imported = super::super::childenv::imported(&self.context.startup.raw);
            let get =
                |name: &str| super::super::childenv::lookup(&imported, name).map(<[u8]>::to_vec);
            if let Some(objects) = get("GIT_OBJECT_DIRECTORY").filter(|v| !v.is_empty()) {
                self.config.select.objects = if objects.first() == Some(&b'/') {
                    objects
                } else {
                    [self.g.top.as_slice(), b"/", objects.as_slice()].concat()
                };
            }
            self.config.select.alternates =
                get("GIT_ALTERNATE_OBJECT_DIRECTORIES").unwrap_or_default();
        }
        let (objects, alternates) = (
            self.config.select.objects.clone(),
            self.config.select.alternates.clone(),
        );
        self.set("SELECT_OBJECTS", &objects);
        self.set("SELECT_ALTERNATES", &alternates);
        let dirs = vec![
            [private.as_slice(), b"/objects"].concat(),
            [private.as_slice(), b"/refs"].concat(),
            [work.as_slice(), b"/selector-home"].concat(),
        ];
        if !self.mkdir_p(1042, &dirs, "selector", false)? {
            return Ok(false);
        }
        self.set("hashfmt", &ctx.format);
        self.set("refs", &ctx.refs);
        let mut content: Vec<u8> = Vec::new();
        if ctx.format == b"sha256" || ctx.refs == b"reftable" {
            content.extend_from_slice(b"[core]\nrepositoryformatversion = 1\n[extensions]\n");
            if ctx.format == b"sha256" {
                content.extend_from_slice(b"objectformat = sha256\n");
            }
            if ctx.refs == b"reftable" {
                content.extend_from_slice(b"refstorage = reftable\n");
            }
        }
        self.set("content", &content);
        if !self.write_generated_config(&[private.as_slice(), b"/config"].concat(), &content)? {
            return Ok(false);
        }
        self.config.select.generated = content.len() as u64;
        self.set_num("SELECT_GENERATED", self.config.select.generated);
        if !self.selector_copy_file(
            &[gd.as_slice(), b"/HEAD"].concat(),
            &[private.as_slice(), b"/HEAD"].concat(),
        )? {
            return Ok(false);
        }
        let index = [gd.as_slice(), b"/index"].concat();
        if (paths::exists(&index) || paths::is_link(&index))
            && !self.selector_copy_file(&index, &[private.as_slice(), b"/index"].concat())?
        {
            return Ok(false);
        }
        for p in glob_shared_index(&gd) {
            self.set("p", &p);
            if !paths::exists(&p) {
                if paths::is_link(&p) {
                    return Ok(false);
                }
                continue;
            }
            let base = p.rsplit(|b| *b == b'/').next().unwrap_or(&p).to_vec();
            if !self
                .selector_copy_file(&p, &[private.as_slice(), b"/", base.as_slice()].concat())?
            {
                return Ok(false);
            }
        }
        let common_refs = [common.as_slice(), b"/refs"].concat();
        if paths::is_dir(&common_refs)
            && !self.selector_copy_tree(
                &common_refs,
                &[private.as_slice(), b"/refs"].concat(),
                0,
            )?
        {
            return Ok(false);
        }
        let gd_refs = [gd.as_slice(), b"/refs"].concat();
        if gd != common
            && paths::is_dir(&gd_refs)
            && !self.selector_copy_tree(&gd_refs, &[private.as_slice(), b"/refs"].concat(), 0)?
        {
            return Ok(false);
        }
        let packed = [common.as_slice(), b"/packed-refs"].concat();
        if (paths::exists(&packed) || paths::is_link(&packed))
            && !self.selector_copy_file(&packed, &[private.as_slice(), b"/packed-refs"].concat())?
        {
            return Ok(false);
        }
        if ctx.refs == b"reftable"
            && !self.selector_copy_tree(
                &[common.as_slice(), b"/reftable"].concat(),
                &[private.as_slice(), b"/reftable"].concat(),
                0,
            )?
        {
            return Ok(false);
        }
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn globs_keep_the_pattern_when_nothing_matches() {
        let dir = std::env::temp_dir().join(format!("s3ib-glob-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap_or_default();
        let base = dir.as_os_str().as_bytes().to_vec();
        let found = glob_three(&base);
        assert_eq!(found.len(), 3);
        assert!(found[0].ends_with(b"/*"));
        let _ = std::fs::remove_dir(&dir);
    }
}
