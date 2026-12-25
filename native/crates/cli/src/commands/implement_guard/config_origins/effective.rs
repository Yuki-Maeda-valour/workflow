//! 実効の出典の照合(`verify_effective_origins` :1842-1876)。全候補を控えた後に、実効の出典と
//! 安全用のオプションの `-c` の鍵を照らす。
use super::super::shell::Flow;
use super::super::take::{GIT_PRE, Take};

impl Take<'_> {
    /// `verify_effective_origins`(真は `return 0`)。
    pub fn verify_effective_origins(&mut self) -> Flow<bool> {
        // local origin key item pending=0 p expected actual pair_count=0
        // local command_keys=() seen_commands=()
        self.vars.enter();
        self.vars.local(&["origin", "key", "item"]);
        self.vars.local_set("pending", "0");
        self.vars.local(&["p", "expected", "actual"]);
        self.vars.local_set("pair_count", "0");
        self.vars.local_array(&["command_keys", "seen_commands"]);
        let result = self.verify_effective_origins_body();
        self.vars.leave();
        result
    }

    fn verify_effective_origins_body(&mut self) -> Flow<bool> {
        let mut command_keys: Vec<Vec<u8>> = Vec::new();
        let mut pending = false;
        for item in GIT_PRE {
            self.set("item", item);
            if pending {
                let key = match item.iter().position(|b| *b == b'=') {
                    Some(eq) => item.get(..eq).unwrap_or_default(),
                    None => item,
                };
                self.set("key", key);
                command_keys.push(key.to_ascii_lowercase());
                pending = false;
                self.set("pending", "0");
            } else if *item == b"-c" {
                pending = true;
                self.set("pending", "1");
            }
        }
        let work = self.shell.work.clone().unwrap_or_default();
        let out = [work.as_slice(), b"/effective-origins.z"].concat();
        let rc = self.bounded_effective(&out)?;
        if rc != 0 {
            return Ok(false);
        }
        let data = std::fs::read(std::path::Path::new(
            <std::ffi::OsStr as std::os::unix::ffi::OsStrExt>::from_bytes(&out),
        ))
        .unwrap_or_default();
        let mut offset = 0usize;
        let mut next = |data: &[u8]| -> (Vec<u8>, bool) {
            match data
                .get(offset..)
                .and_then(|rest| rest.iter().position(|b| *b == 0).map(|end| (end, rest)))
            {
                Some((end, rest)) => {
                    let value = rest.get(..end).unwrap_or_default().to_vec();
                    offset += end + 1;
                    (value, true)
                }
                None => {
                    let value = data.get(offset..).unwrap_or_default().to_vec();
                    offset = data.len();
                    (value, false)
                }
            }
        };
        let mut seen_commands: Vec<Vec<u8>> = Vec::new();
        let mut pair_count = 0u64;
        loop {
            let (origin, complete) = next(&data);
            self.vars.mark();
            self.set("origin", &origin);
            if !complete {
                if !origin.is_empty() {
                    return Ok(false);
                }
                break;
            }
            let (key, complete) = next(&data);
            self.vars.mark();
            self.set("key", &key);
            if !complete {
                return Ok(false);
            }
            if origin.is_empty() || key.is_empty() {
                return Ok(false);
            }
            pair_count += 1;
            self.set_num("pair_count", pair_count);
            if let Some(rest) = origin.strip_prefix(b"file:") {
                if rest.is_empty() {
                    return Ok(false);
                }
                let p = if rest.first() == Some(&b'/') {
                    rest.to_vec()
                } else {
                    [self.g.top.as_slice(), b"/", rest].concat()
                };
                self.set("p", &p);
                if !self.config.seen.contains(&p) && !self.config.origin_seen.contains(&p) {
                    self.g.config_origin_err = b"unknown-file".to_vec();
                    self.g.config_unknown_origin.clone_from(&p);
                    self.set("CONFIG_ORIGIN_ERR", "unknown-file");
                    self.set("CONFIG_UNKNOWN_ORIGIN", &p);
                    return Ok(false);
                }
            } else if origin == b"command line:" {
                seen_commands.push(key.to_ascii_lowercase());
            } else {
                let kind = match origin.iter().position(|b| *b == b':') {
                    Some(colon) => origin.get(..colon).unwrap_or_default().to_vec(),
                    None => origin.clone(),
                };
                self.g.config_origin_err = b"unknown-kind".to_vec();
                self.g.config_unknown_origin.clone_from(&kind);
                self.set("CONFIG_ORIGIN_ERR", "unknown-kind");
                self.set("CONFIG_UNKNOWN_ORIGIN", &kind);
                return Ok(false);
            }
        }
        if pair_count == 0 {
            return Ok(false);
        }
        if seen_commands.len() != command_keys.len() {
            return Ok(false);
        }
        Ok(seen_commands == command_keys)
    }
}
