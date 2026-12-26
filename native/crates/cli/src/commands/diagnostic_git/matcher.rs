//! 式の変換と検査(R4D-4)。旧版 `diagnostic-paths.py` の `glob_ere`(:24-38)と、`Matcher` の式の検査と `grep` の
//! 起動(:43-72)と同じ順で処理する。名前の照合(`excluded`・`scope`・`selected`)は R4D-5 #487 の範囲である。
use super::args::Stop;
use super::budget::{Failure, Kind};
use super::paths::encode_utf8;
use super::plan::Plan;
use super::reader::ReaderError;
use super::request::at;
use super::runtime::{Request, Runtime, is_within, join};
use super::state::{Error, State};
use dev_workflow_platform::{diagnostic, diagnostic_process};
use std::collections::BTreeSet;
use std::os::fd::AsFd;

const EXPRESSION: Failure = Failure::new("expression", 2);
const ALL_EXCLUDED: Failure = Failure::new("all-paths-excluded", 2);
const CONTEXT_BINDING: Failure = Failure::new("context-binding", 22);
const WRITE_FAILED: Failure = Failure::new("write-failed", 20);
const RUNTIME_UNAVAILABLE: Failure = Failure::new("runtime-unavailable", 20);

/// 1 回に書く最大のバイト数。
const CHUNK: usize = 65536;
/// 式を当てる、決まった 5 つの名前。全部に当たる式は、何も見せない計画になるので拒む。
const SAMPLES: [&[u8]; 5] = [b"x", b"a/b/c.ts", b".claude/x", b"src/app.ts", b"README.md"];

/// glob を、GNU `grep -E` の正規表現にする。bytes で 1 文字ずつ直す。
pub fn glob_ere(glob: &[u8]) -> Vec<u8> {
    let raw = glob.strip_suffix(b"/").unwrap_or(glob);
    let (anchor, mut rest) = match raw.strip_prefix(b"/") {
        Some(rest) => (b"^".as_slice(), rest),
        None => (b"(^|/)".as_slice(), raw),
    };
    let mut out = anchor.to_vec();
    while let Some(&byte) = rest.first() {
        let (piece, used): (&[u8], usize) = if rest.starts_with(b"**/") {
            (b"(.*/)?", 3)
        } else if rest.starts_with(b"**") {
            (b".*", 2)
        } else if byte == b'*' {
            (b"[^/]*", 1)
        } else if byte == b'?' {
            (b"[^/]", 1)
        } else {
            if br"\.^$+()[]{}|".contains(&byte) {
                out.push(b'\\');
            }
            (&rest[..1], 1)
        };
        out.extend_from_slice(piece);
        rest = &rest[used..];
    }
    out.extend_from_slice(b"($|/)");
    out
}

/// 1 つの方針の、名前の照合に使う値。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Compiled {
    /// 方針の作業ツリーから、選んだ context の作業ツリーまでの相対パス(同じなら空)。
    pub relative: Vec<u8>,
    /// 方針の根(作業ツリーからの相対パス。作業ツリーそのものなら空)。
    pub prefix: Vec<u8>,
    /// 方針の式を全部つないだもの。
    pub expression: Vec<u8>,
}

/// 式の検査を通った計画。[`super::plan::publish`] は、これだけを受け取る。
#[derive(Debug)]
pub struct Matcher {
    plan: Plan,
    compiled: Vec<Compiled>,
    /// 最後に作った `pattern-<番号>` の番号。
    sequence: u64,
}

impl Matcher {
    /// 選んだ context と先祖の方針の式を、1 つずつと、つないだものとで確かめる(旧版の `Matcher.__init__`)。
    pub fn new(runtime: &mut Runtime, state: &State, plan: Plan) -> Result<Self, Stop> {
        let chosen = plan.context_id();
        let ancestors = state.ancestors(chosen).ok_or(CONTEXT_BINDING)?;
        let selected = &state.contexts()[chosen].wt;
        let mut matcher = Self {
            plan,
            compiled: Vec::new(),
            sequence: 0,
        };
        for index in 0..matcher.plan.policies().len() {
            let policy = &matcher.plan.policies()[index];
            let context = super::plan::context_of(policy);
            if !ancestors.contains(&context) {
                continue;
            }
            let prefix = super::json::unb64(at(policy, "root_prefix_b64"))?;
            let mut expressions = Vec::new();
            for glob in super::plan::texts(policy, "globs") {
                expressions.push(glob_ere(&encode_utf8(glob)?));
            }
            for expression in super::plan::texts(policy, "eres") {
                expressions.push(encode_utf8(expression)?);
            }
            for expression in &expressions {
                if expression.is_empty() || expression.contains(&0) {
                    return Err(EXPRESSION.into());
                }
                matcher.refuse_all(runtime, expression)?;
            }
            let combined = expressions.join(&b'|');
            if !combined.is_empty() {
                matcher.refuse_all(runtime, &combined)?;
            }
            let relative =
                relative(selected, &state.contexts()[context].wt).ok_or(CONTEXT_BINDING)?;
            matcher.compiled.push(Compiled {
                relative,
                prefix,
                expression: combined,
            });
        }
        Ok(matcher)
    }

    /// 検査を通った計画(読むだけ)。
    pub fn plan(&self) -> &Plan {
        &self.plan
    }

    /// 方針ごとの、名前の照合に使う値(計画の中の順)。
    pub fn compiled(&self) -> &[Compiled] {
        &self.compiled
    }

    fn refuse_all(&mut self, runtime: &mut Runtime, expression: &[u8]) -> Result<(), Stop> {
        let samples: Vec<Vec<u8>> = SAMPLES.iter().map(|name| name.to_vec()).collect();
        let found = self.matches(runtime, expression, &samples)?;
        if found == samples.into_iter().collect() {
            return Err(ALL_EXCLUDED.into());
        }
        Ok(())
    }

    /// 式に当たる名前(旧版の `match`)。名前が 1 つも無ければ、`grep` を起動しない。
    pub fn matches(
        &mut self,
        runtime: &mut Runtime,
        expression: &[u8],
        names: &[Vec<u8>],
    ) -> Result<BTreeSet<Vec<u8>>, Stop> {
        if names.is_empty() {
            return Ok(BTreeSet::new());
        }
        let (Some(temp), Some(grep)) = (runtime.temp.clone(), runtime.grep.clone()) else {
            return Err(RUNTIME_UNAVAILABLE.into());
        };
        self.sequence += 1;
        let file = join(&temp, format!("pattern-{}", self.sequence).as_bytes());
        write_pattern(runtime, &file, expression)?;
        let argv = [grep, b"-E".to_vec(), b"-z".to_vec(), b"-f".to_vec(), file];
        let input: Vec<u8> = names
            .iter()
            .flat_map(|name| name.iter().copied().chain([0]))
            .collect();
        let env = [
            (b"LC_ALL".to_vec(), b"C".to_vec()),
            (b"PATH".to_vec(), b"/bin:/usr/bin".to_vec()),
        ];
        let (code, out) = runtime.process(&Request {
            input: &input,
            env: Some(&env),
            output_kind: Kind::ManagementOutput,
            ..Request::new(&argv)
        })?;
        if code != 0 && code != 1 {
            return Err(EXPRESSION.into());
        }
        let mut found: Vec<&[u8]> = out.split(|&byte| byte == 0).collect();
        // 最後の NUL の後は、名前でない。
        found.pop();
        Ok(found.into_iter().map(<[u8]>::to_vec).collect())
    }
}

/// 式と改行を、一時フォルダの新しいファイルに書く。1 回書くごとに予算を確かめる。
fn write_pattern(runtime: &mut Runtime, file: &[u8], expression: &[u8]) -> Result<(), Stop> {
    let raw = [expression, b"\n"].concat();
    let target = diagnostic_process::create_new(file).map_err(Error::Os)?;
    let result = (|| {
        let mut rest = raw.as_slice();
        while !rest.is_empty() {
            runtime.budget.check()?;
            let block = &rest[..rest.len().min(CHUNK)];
            let count = loop {
                match diagnostic_process::write(target.as_fd(), block) {
                    Err(diagnostic_process::EINTR) => continue,
                    other => break other.map_err(Error::Os)?,
                }
            };
            if count == 0 {
                return Err(WRITE_FAILED.into());
            }
            rest = &rest[count..];
        }
        Ok(())
    })();
    // finally: 閉じる失敗が、元の失敗に代わる。
    diagnostic::close(target).map_err(ReaderError::from)?;
    result
}

/// `selected` が `ancestor` と同じか、その中なら、`ancestor` からの相対パス(同じなら空)。
fn relative(selected: &[u8], ancestor: &[u8]) -> Option<Vec<u8>> {
    let steps = |path: &[u8]| -> Vec<Vec<u8>> {
        path.split(|&byte| byte == b'/')
            .filter(|step| !step.is_empty() && *step != b".")
            .map(<[u8]>::to_vec)
            .collect()
    };
    let base = steps(ancestor);
    // 旧版は `commonpath` の結果を `ancestor` の字面と比べる。だから、空の段か `.` の段を含む `ancestor` は通らない。
    if [b"/".as_slice(), &base.join(&b'/')].concat() != ancestor || !is_within(selected, ancestor) {
        return None;
    }
    Some(steps(selected).split_off(base.len()).join(&b'/'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn globs_become_expressions_one_character_at_a_time() {
        for (glob, expected) in [
            (".env", r"(^|/)\.env($|/)"),
            (".env.*", r"(^|/)\.env\.[^/]*($|/)"),
            ("/a", r"^a($|/)"),
            ("a/", r"(^|/)a($|/)"),
            ("/a/", r"^a($|/)"),
            ("a//", r"(^|/)a/($|/)"),
            ("**/a", r"(^|/)(.*/)?a($|/)"),
            ("a/**", r"(^|/)a/.*($|/)"),
            ("***/a", r"(^|/).*[^/]*/a($|/)"),
            ("****", r"(^|/).*.*($|/)"),
            ("a?c", r"(^|/)a[^/]c($|/)"),
            (r"\.^$+()[]{}|", r"(^|/)\\\.\^\$\+\(\)\[\]\{\}\|($|/)"),
            ("日本 x", "(^|/)日本 x($|/)"),
            ("", r"(^|/)($|/)"),
            ("/", r"(^|/)($|/)"),
        ] {
            let found = String::from_utf8(glob_ere(glob.as_bytes())).unwrap();
            assert_eq!(found, expected, "{glob:?}");
        }
    }

    #[test]
    fn the_selected_tree_must_be_inside_the_ancestor() {
        for (selected, ancestor, expected) in [
            (&b"/a/b"[..], &b"/a/b"[..], Some(&b""[..])),
            (b"/a/b/c/d", b"/a/b", Some(b"c/d")),
            (b"/a/bc", b"/a/b", None),
            (b"/a", b"/a/b", None),
            (b"/a/b/c", b"/a//b", None),
            (b"/a", b"/", Some(b"a")),
        ] {
            assert_eq!(relative(selected, ancestor).as_deref(), expected);
        }
    }
}
