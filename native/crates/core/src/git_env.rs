//! git に渡す環境の組を作る(旧版 `diff-snapshot.sh --git-env` の移植)。
//!
//! git の起動は `Reader` に任せる。ここは、読む順・組の並び・番号・読み直しの確かめだけを持つ。
//! 失敗したら組を返さない。呼び出し側は、組が無いまま対象の git を起動しない。
use dev_workflow_platform::publish_guard::{ChildCommand, PythonEnviron, RunError, run};
use std::collections::{BTreeMap, BTreeSet};
use std::time::Duration;

/// 作り直しと読み取りの全体の上限(秒)。`Reader` の側が守る。
pub const SECONDS: u64 = 10;
/// たどる中のリポジトリの数の上限。
pub const MAX_REPOS: usize = 2000;
/// 読む git の固定の引数(`-C <場所>` の前)。
pub const PREFIX: &[&str] = &[
    "--no-pager",
    "--no-replace-objects",
    "-c",
    "core.quotePath=false",
    "-c",
    "core.fsmonitor=",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.ignoreCase=false",
    "-c",
    "core.splitIndex=false",
];
/// git の `githooks` の文書にある名前(`git p4` だけが使う 4 つを除く)。
pub const EVENTS: &[&str] = &[
    "applypatch-msg",
    "pre-applypatch",
    "post-applypatch",
    "pre-commit",
    "pre-merge-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-rebase",
    "post-checkout",
    "post-merge",
    "pre-push",
    "pre-receive",
    "update",
    "proc-receive",
    "post-receive",
    "post-update",
    "reference-transaction",
    "push-to-checkout",
    "pre-auto-gc",
    "post-rewrite",
    "sendemail-validate",
    "fsmonitor-watchman",
    "post-index-change",
];
const LFS_CLEAN: &[u8] = b"git-lfs clean -- %f";
const LFS_SMUDGE: &[u8] = b"git-lfs smudge -- %f";
const LFS_PROCESS: &[u8] = b"git-lfs filter-process";
/// `git lfs install --skip-smudge` が書く値。
const LFS_SKIP_SMUDGE: &[u8] = b"git-lfs smudge --skip -- %f";
const LFS_SKIP_PROCESS: &[u8] = b"git-lfs filter-process --skip";

/// 環境の 1 項目(名前・値)。
pub type Pair = (Vec<u8>, Vec<u8>);

/// 読む git の答え。`None` は、終了値が 0 でないか、起動できないか、時間切れ。
pub type Answer = Option<Vec<u8>>;

/// 無効にした物の種類(知らせの文に使う)。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Hook,
    Filter,
}

/// git の起動と知らせの受け手。`E` は、途中で止める理由(信号など)。
pub trait Reader<E> {
    /// `git <PREFIX> -C <dir> <args>` を、いつもの環境に `extra` を足して流す。stderr は捨てる。
    fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Result<Answer, E>;
    /// パスが在るか(リンクを辿る)。
    fn exists(&mut self, path: &[u8]) -> bool;
    /// 全体の上限を過ぎたか。
    fn expired(&mut self) -> bool;
    /// 無効にした名前(制御文字は、受け手が置き換えて出す)。
    fn note(&mut self, kind: Kind, name: &[u8]) -> Result<(), E>;
}

/// 起動時の環境のうち、許す接続の種類を決める 2 つ。
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Net<'a> {
    /// `GIT_ALLOW_PROTOCOL`。
    pub allowed: Option<&'a [u8]>,
    /// `GIT_PROTOCOL_FROM_USER`。
    pub from_user: Option<&'a [u8]>,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Options<'a> {
    /// 親の filter も無効にする。
    pub filters: bool,
    /// 登録済みで中身のある中のリポジトリの hook と filter も、同じ組に入れる。
    pub submodules: bool,
    /// 起動時の環境の `GIT_CONFIG_COUNT`(続きの番号から足す)。
    pub start: usize,
    /// `branch.<名>.mergeOptions` を無効にする名前(空なら無し)。
    pub merge_branch: &'a [u8],
    /// `https`・`ssh` のうち、元の制限が断っていない物を許す。無ければ `none`。
    pub net: Option<Net<'a>>,
}

/// 組を作れない理由。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Fail<E> {
    /// `ERROR [internal] <文>` で終わる失敗。
    Stop(&'static str),
    /// `Reader` が返した理由。
    Reader(E),
}

/// `GIT_CONFIG_COUNT` の値を読む(4 桁までの数字だけ。空と未設定は 0)。
pub fn start_number(value: Option<&[u8]>) -> Option<usize> {
    match value {
        None | Some(b"") => Some(0),
        Some(v) if v.len() <= 4 && v.iter().all(u8::is_ascii_digit) => {
            std::str::from_utf8(v).ok()?.parse().ok()
        }
        Some(_) => None,
    }
}

/// 知らせに出す名前(制御文字と U+0080〜U+009F を `?` にする)。
pub fn display(name: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(name.len());
    let mut rest = name;
    while let Some((&first, tail)) = rest.split_first() {
        rest = tail;
        if first == 0xc2 && matches!(tail.first(), Some(0x80..=0x9f)) {
            rest = &tail[1..];
            out.push(b'?');
        } else {
            out.push(if first < 0x20 || first == 0x7f {
                b'?'
            } else {
                first
            });
        }
    }
    out
}

#[derive(Default)]
struct Names {
    seen: BTreeSet<Vec<u8>>,
    hooks: Vec<Vec<u8>>,
    filters: Vec<Vec<u8>>,
    lfs_off: bool,
    allow: BTreeMap<Vec<u8>, Vec<u8>>,
}

impl Names {
    fn size(&self) -> (usize, usize, bool) {
        (self.hooks.len(), self.filters.len(), self.lfs_off)
    }

    /// `protocol.allow` と `protocol.<種類>.allow`(後の行が勝つ)。
    fn protocols(&mut self, rows: &[Row<'_>]) {
        for row in rows {
            if [
                &b"protocol.allow"[..],
                b"protocol.https.allow",
                b"protocol.ssh.allow",
            ]
            .contains(&row.key)
            {
                let value = row.value.unwrap_or_default().to_ascii_lowercase();
                self.allow.insert(row.key.to_vec(), value);
            }
        }
    }

    /// 許す接続の種類。元の制限は緩めない。
    fn allowed<E>(&self, net: Net<'_>) -> Result<Vec<u8>, Fail<E>> {
        let mut out: Vec<&[u8]> = Vec::new();
        for kind in [&b"https"[..], b"ssh"] {
            let own = [b"protocol.", kind, b".allow"].concat();
            let pass = match net.allowed {
                Some(list) => list.split(|b| *b == b':').any(|part| part == kind),
                None => match self
                    .allow
                    .get(&own)
                    .or_else(|| self.allow.get(&b"protocol.allow"[..]))
                    .map(Vec::as_slice)
                {
                    None | Some(b"always") => true,
                    Some(b"user") => net.from_user.is_none_or(|value| {
                        [&b"1"[..], b"true", b"yes", b"on"]
                            .contains(&value.to_ascii_lowercase().as_slice())
                    }),
                    Some(b"never") => false,
                    Some(_) => return Err(Fail::Stop("protocol の設定が不正(--git-env)")),
                },
            };
            if pass {
                out.push(kind);
            }
        }
        Ok(if out.is_empty() {
            b"none".to_vec()
        } else {
            out.join(&b':')
        })
    }

    fn hook(&mut self, name: &[u8]) -> bool {
        self.seen.insert([b"hook.", name].concat())
    }

    fn scan(&mut self, rows: &[Row<'_>], filters: bool) {
        let (mut clean, mut smudge, mut process): (&[u8], &[u8], &[u8]) = (b"", b"", b"");
        let (mut has, mut extension) = (false, false);
        for row in rows {
            let Some(first) = row.key.iter().position(|b| *b == b'.') else {
                continue;
            };
            let kind = &row.key[..first];
            let rest = &row.key[first + 1..];
            let Some(last) = rest.iter().rposition(|b| *b == b'.') else {
                continue;
            };
            let (name, var) = (&rest[..last], &rest[last + 1..]);
            let value = row.value.unwrap_or_default();
            match kind {
                b"hook" => {
                    if self.hook(name) {
                        self.hooks.push(name.to_vec());
                    }
                }
                b"lfs" => extension |= name.starts_with(b"extension."),
                b"filter" if name == b"lfs" => {
                    has = true;
                    match var {
                        b"clean" => clean = value,
                        b"smudge" => smudge = value,
                        b"process" => process = value,
                        _ => {}
                    }
                }
                // 利用者全体・機械全体だけにある filter は残す(事前検査と同じ線)。
                b"filter"
                    if filters
                        && matches!(row.scope, b"local" | b"worktree" | b"command")
                        && self.seen.insert([b"filter.", name].concat()) =>
                {
                    self.filters.push(name.to_vec());
                }
                _ => {}
            }
        }
        // 未設定か空なら、起動する物が無い。
        if filters && has {
            self.lfs_off |= extension
                || ![b"", LFS_CLEAN].contains(&clean)
                || ![b"", LFS_SMUDGE, LFS_SKIP_SMUDGE].contains(&smudge)
                || ![b"", LFS_PROCESS, LFS_SKIP_PROCESS].contains(&process);
        }
    }
}

struct Row<'a> {
    scope: &'a [u8],
    key: &'a [u8],
    /// `=` の無い設定は `None`。
    value: Option<&'a [u8]>,
}

/// `git config --null --show-scope --list` の出力を分ける。途中で切れていれば `None`。
fn rows(data: &[u8]) -> Option<Vec<Row<'_>>> {
    let mut parts: Vec<&[u8]> = data.split(|b| *b == 0).collect();
    if !parts.pop()?.is_empty() || !parts.len().is_multiple_of(2) {
        return None;
    }
    let mut out = Vec::new();
    for pair in parts.chunks(2) {
        let [scope, record] = pair else {
            return None;
        };
        let end = record.iter().position(|b| *b == b'\n');
        out.push(Row {
            scope,
            key: &record[..end.unwrap_or(record.len())],
            value: end.map(|n| &record[n + 1..]),
        });
    }
    Some(out)
}

const CUT: &str = "git の設定の一覧が途中で切れた(--git-env)";

struct Builder<'a, E> {
    reader: &'a mut dyn Reader<E>,
    names: Names,
    dirs: Vec<Vec<u8>>,
}

impl<E> Builder<'_, E> {
    fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Result<Answer, Fail<E>> {
        self.reader.git(dir, extra, args).map_err(Fail::Reader)
    }

    fn config(&mut self, dir: &[u8], extra: &[Pair]) -> Result<Vec<u8>, Fail<E>> {
        self.git(
            dir,
            extra,
            &[
                b"config",
                b"--null",
                b"--show-scope",
                b"--includes",
                b"--list",
            ],
        )?
        .ok_or(Fail::Stop("git の設定を読めない(--git-env)"))
    }

    /// `rev-parse` の 1 行の答え(末尾の改行を 1 個だけ落とす)。
    fn path(&mut self, dir: &[u8], what: &[u8]) -> Result<Option<Vec<u8>>, Fail<E>> {
        let answer = self.git(dir, &[], &[b"rev-parse", what])?;
        Ok(answer
            .map(|mut value| {
                if value.last() == Some(&b'\n') {
                    value.pop();
                }
                value
            })
            .filter(|value| !value.is_empty()))
    }

    fn submodules(&mut self, dir: &[u8]) -> Result<(), Fail<E>> {
        // git と同じ起点から下る(作業ツリーのルートは、設定で場所が変わる)。
        let base = self
            .path(dir, b"--show-toplevel")?
            .ok_or(Fail::Stop("中のリポジトリを読めない(--git-env)"))?;
        let list = self
            .git(
                dir,
                &[],
                &[b"ls-files", b"-s", b"-z", b"--full-name", b"--", b":/"],
            )?
            .ok_or(Fail::Stop("中のリポジトリの一覧を読めない(--git-env)"))?;
        for record in list.split(|b| *b == 0) {
            if !record.starts_with(b"160000 ") {
                continue;
            }
            let Some(tab) = record.iter().position(|b| *b == b'\t') else {
                continue;
            };
            let child = [base.as_slice(), b"/", &record[tab + 1..]].concat();
            let marker = [child.as_slice(), b"/.git"].concat();
            // git が「中身のあるサブモジュール」と見なすかと同じ見方。
            if !self.reader.exists(&marker) {
                continue;
            }
            if self
                .git(dir, &[], &[b"rev-parse", b"--resolve-git-dir", &marker])?
                .is_none()
            {
                if self.reader.expired() {
                    return Err(Fail::Stop("時間の上限を超えた(--git-env)"));
                }
                continue;
            }
            if self.names.seen.insert([b"dir.", child.as_slice()].concat()) {
                self.dirs.push(child);
                if self.dirs.len() > MAX_REPOS {
                    return Err(Fail::Stop("中のリポジトリが多すぎる(--git-env)"));
                }
            }
        }
        Ok(())
    }

    fn verify(
        &mut self,
        dir: &[u8],
        filters: bool,
        added: &[Pair],
        extra: &[Pair],
    ) -> Result<(), Fail<E>> {
        let data = self.config(dir, extra)?;
        let list = rows(&data).ok_or(Fail::Stop(CUT))?;
        let before = self.names.size();
        self.names.scan(&list, filters);
        if self.names.size() != before {
            return Err(Fail::Stop("git の設定が読んでいる間に変わった(--git-env)"));
        }
        let mut effective: BTreeMap<&[u8], &[u8]> = BTreeMap::new();
        for row in &list {
            effective.insert(row.key, row.value.unwrap_or(b"true"));
        }
        for (key, value) in added {
            // 一覧の鍵は、最後の変数名が小文字になる。
            let mut low = key.clone();
            if let Some(dot) = low.iter().rposition(|b| *b == b'.') {
                low[dot + 1..].make_ascii_lowercase();
            }
            if effective.get(low.as_slice()).copied().unwrap_or_default() != value.as_slice() {
                return Err(Fail::Stop("無効化した設定が効いていない(--git-env)"));
            }
        }
        Ok(())
    }
}

/// 組を作る。並びは `GIT_CONFIG_COUNT`・`GIT_CONFIG_KEY_n`・`GIT_CONFIG_VALUE_n`…・`GIT_ALLOW_PROTOCOL`。
pub fn build<E>(
    reader: &mut dyn Reader<E>,
    cwd: &[u8],
    options: Options<'_>,
) -> Result<Vec<Pair>, Fail<E>> {
    let mut b = Builder {
        reader,
        names: Names::default(),
        dirs: Vec::new(),
    };
    b.path(cwd, b"--show-toplevel")?
        .ok_or(Fail::Stop("作業ツリーのルートを読めない(--git-env)"))?;
    // 対象の git と同じ場所から読む(ルートへ移ると、別の設定を読む構成がある)。
    b.dirs.push(cwd.to_vec());
    let mut at = 0;
    while let Some(dir) = b.dirs.get(at).cloned() {
        let data = b.config(&dir, &[])?;
        let list = rows(&data).ok_or(Fail::Stop(CUT))?;
        b.names.scan(&list, at > 0 || options.filters);
        if at == 0 {
            b.names.protocols(&list);
        }
        if options.submodules {
            b.submodules(&dir)?;
        }
        at += 1;
    }
    let mut added: Vec<Pair> = Vec::new();
    let mut add = |parts: [&[u8]; 3], value: &[u8]| added.push((parts.concat(), value.to_vec()));
    for name in &b.names.hooks {
        add([b"hook.", name, b".enabled"], b"false");
        b.reader.note(Kind::Hook, name).map_err(Fail::Reader)?;
    }
    for event in EVENTS {
        if b.names.hook(event.as_bytes()) {
            add([b"hook.", event.as_bytes(), b".enabled"], b"false");
        }
    }
    add([b"core.alternateRefsCommand", b"", b""], b"");
    add([b"log.showSignature", b"", b""], b"false");
    if !options.merge_branch.is_empty() {
        add([b"branch.", options.merge_branch, b".mergeOptions"], b"");
    }
    let lfs = b.names.lfs_off.then(|| b"lfs".to_vec());
    for name in b.names.filters.iter().chain(&lfs) {
        for var in [&b".clean"[..], b".smudge", b".process"] {
            add([b"filter.", name, var], b"");
        }
        add([b"filter.", name, b".required"], b"false");
        b.reader.note(Kind::Filter, name).map_err(Fail::Reader)?;
    }
    let mut pairs = vec![(
        b"GIT_CONFIG_COUNT".to_vec(),
        (options.start + added.len()).to_string().into_bytes(),
    )];
    for (i, (key, value)) in added.iter().enumerate() {
        let n = options.start + i;
        pairs.push((format!("GIT_CONFIG_KEY_{n}").into_bytes(), key.clone()));
        pairs.push((format!("GIT_CONFIG_VALUE_{n}").into_bytes(), value.clone()));
    }
    for (i, dir) in b.dirs.clone().iter().enumerate() {
        b.verify(dir, i > 0 || options.filters, &added, &pairs)?;
    }
    let kinds = match options.net {
        Some(net) => b.names.allowed(net)?,
        None => b"none".to_vec(),
    };
    pairs.push((b"GIT_ALLOW_PROTOCOL".to_vec(), kinds));
    Ok(pairs)
}

/// 旧 Python の部品の `git_env` の読み取り: `--git-env` の出力を組に分ける。形が 1 つでも違えば `None`。
pub fn parse(data: &[u8], start: usize, net: bool) -> Option<Vec<Pair>> {
    let text = data.strip_suffix(b"\0")?;
    let pairs: Vec<Pair> = text
        .split(|b| *b == 0)
        .map(|item| {
            let end = item.iter().position(|b| *b == b'=')?;
            Some((item[..end].to_vec(), item[end + 1..].to_vec()))
        })
        .collect::<Option<_>>()?;
    let [count, middle @ .., protocol] = pairs.as_slice() else {
        return None;
    };
    let number = middle.len() / 2;
    let kinds: &[&[u8]] = if net {
        &[b"none", b"https", b"ssh", b"https:ssh"]
    } else {
        &[b"none"]
    };
    let shaped = number > 0
        && middle.len().is_multiple_of(2)
        && count.0 == b"GIT_CONFIG_COUNT"
        && count.1 == (start + number).to_string().into_bytes()
        && protocol.0 == b"GIT_ALLOW_PROTOCOL"
        && kinds.contains(&protocol.1.as_slice())
        && middle.chunks(2).enumerate().all(|(i, pair)| {
            pair[0].0 == format!("GIT_CONFIG_KEY_{}", start + i).into_bytes()
                && pair[1].0 == format!("GIT_CONFIG_VALUE_{}", start + i).into_bytes()
                && known(&pair[0].1, &pair[1].1)
        });
    shaped.then_some(pairs)
}

/// 組を作る子の期限(旧 Python の部品の 15 秒)。
const CHILD_SECONDS: u64 = 15;

/// 子から組を受け取れなかった理由。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    Interrupted,
    /// 旧 Python の `ValueError("git に渡す環境を作れない")`。
    Refused,
}

/// 旧 Python の部品の `git_env`: 自分の実行ファイル `executable` を `diff-snapshot.sh --git-env` の子にして、組を受け取る。
pub fn from_child(
    executable: &[u8],
    dir: &[u8],
    env: &PythonEnviron,
    flags: &[&[u8]],
    interrupted: &mut dyn FnMut() -> bool,
) -> Result<Vec<Pair>, Refusal> {
    let mut args = [&b"diff-snapshot.sh"[..], b"--git-env", b"--cwd", dir]
        .map(<[u8]>::to_vec)
        .to_vec();
    args.extend(flags.iter().map(|flag| flag.to_vec()));
    let command = ChildCommand {
        args: &args,
        env,
        executable: Some(executable),
        input: None,
    };
    let limit = Some(Duration::from_secs(CHILD_SECONDS));
    let done = run(&command, limit, interrupted).map_err(|error| match error {
        RunError::Interrupted => Refusal::Interrupted,
        _ => Refusal::Refused,
    })?;
    let start = start_number(env.get(b"GIT_CONFIG_COUNT")).ok_or(Refusal::Refused)?;
    let net = flags.contains(&&b"--net"[..]);
    (done.returncode == 0)
        .then(|| parse(&done.stdout, start, net))
        .flatten()
        .ok_or(Refusal::Refused)
}

/// 作った組の控え(旧 Python の部品の `GIT_ENVS`)。鍵は、場所・足した引数・`GIT_` で始まる環境。
#[derive(Clone, Debug, Default)]
pub struct Held(Vec<Made>);

#[derive(Clone, Debug)]
struct Made {
    dir: Vec<u8>,
    flags: Vec<Vec<u8>>,
    git: Vec<Pair>,
    pairs: Vec<Pair>,
}

fn git_names(env: &PythonEnviron) -> Vec<Pair> {
    let mut names: Vec<Pair> = env
        .iter()
        .filter(|(name, _)| name.starts_with(b"GIT_"))
        .map(|(name, value)| (name.to_vec(), value.to_vec()))
        .collect();
    names.sort();
    names
}

impl Held {
    /// 控えた組。
    pub fn get(&self, dir: &[u8], env: &PythonEnviron, flags: &[&[u8]]) -> Option<&[Pair]> {
        let git = git_names(env);
        self.0
            .iter()
            .find(|made| made.dir == dir && made.flags == flags && made.git == git)
            .map(|made| &made.pairs[..])
    }

    pub fn keep(&mut self, dir: &[u8], env: &PythonEnviron, flags: &[&[u8]], pairs: Vec<Pair>) {
        self.0.push(Made {
            dir: dir.to_vec(),
            flags: flags.iter().map(|flag| flag.to_vec()).collect(),
            git: git_names(env),
            pairs,
        });
    }

    /// 控えを捨てる。次に使うときに作り直す。
    pub fn forget(&mut self) {
        self.0.clear();
    }

    /// 旧 `git_env_unchanged`: 作った順に作り直して、どれも控えた組と同じか。`make` は 1 つを作り直す。
    pub fn unchanged<E>(
        &self,
        mut make: impl FnMut(&[u8], &[&[u8]]) -> Result<Option<Vec<Pair>>, E>,
    ) -> Result<bool, E> {
        for made in &self.0 {
            let flags: Vec<&[u8]> = made.flags.iter().map(Vec::as_slice).collect();
            if make(&made.dir, &flags)?.as_deref() != Some(&made.pairs[..]) {
                return Ok(false);
            }
        }
        Ok(true)
    }
}

/// 足してよい設定の名前と値か。
fn known(key: &[u8], value: &[u8]) -> bool {
    let named = |head: &[u8], tail: &[u8]| {
        key.len() >= head.len() + tail.len() && key.starts_with(head) && key.ends_with(tail)
    };
    match value {
        b"false" => {
            key == b"log.showSignature"
                || named(b"hook.", b".enabled")
                || named(b"filter.", b".required")
        }
        b"" => {
            key == b"core.alternateRefsCommand"
                || named(b"branch.", b".mergeOptions")
                || [&b".clean"[..], b".smudge", b".process"]
                    .iter()
                    .any(|tail| named(b"filter.", tail))
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 場所ごとの設定(範囲・鍵・値)と、1 回目より後に足す設定を持つ、まねの git。
    #[derive(Default)]
    struct Fake {
        config: BTreeMap<Vec<u8>, Vec<u8>>,
        later: Option<(usize, Vec<u8>)>,
        /// 渡した組を効かせない。
        deaf: bool,
        cut: bool,
        index: BTreeMap<Vec<u8>, Vec<u8>>,
        reads: usize,
        notes: Vec<(Kind, Vec<u8>)>,
    }
    fn row(scope: &str, key: &str, value: Option<&str>) -> Vec<u8> {
        let mut out = format!("{scope}\0{key}").into_bytes();
        if let Some(value) = value {
            out.push(b'\n');
            out.extend_from_slice(value.as_bytes());
        }
        out.push(0);
        out
    }
    impl Reader<()> for Fake {
        fn git(&mut self, dir: &[u8], extra: &[Pair], args: &[&[u8]]) -> Result<Answer, ()> {
            Ok(match args {
                [b"rev-parse", b"--show-toplevel"] => Some([dir, b"\n"].concat()),
                [b"rev-parse", b"--resolve-git-dir", _] => Some(Vec::new()),
                [b"ls-files", ..] => Some(self.index.get(dir).cloned().unwrap_or_default()),
                [b"config", ..] => {
                    self.reads += 1;
                    let Some(mut out) = self.config.get(dir).cloned() else {
                        return Ok(None);
                    };
                    if let Some((after, more)) = &self.later
                        && self.reads > *after
                    {
                        out.extend_from_slice(more);
                    }
                    if !self.deaf {
                        for pair in extra[extra.len().min(1)..].chunks(2) {
                            let mut key = pair[0].1.clone();
                            let dot = key.iter().rposition(|b| *b == b'.').unwrap();
                            key[dot..].make_ascii_lowercase();
                            out.extend_from_slice(b"command\0");
                            out.extend_from_slice(&key);
                            out.push(b'\n');
                            out.extend_from_slice(&pair[1].1);
                            out.push(0);
                        }
                    }
                    if self.cut {
                        out.pop();
                    }
                    Some(out)
                }
                _ => panic!("知らない引数"),
            })
        }
        fn exists(&mut self, _: &[u8]) -> bool {
            true
        }
        fn expired(&mut self) -> bool {
            false
        }
        fn note(&mut self, kind: Kind, name: &[u8]) -> Result<(), ()> {
            self.notes.push((kind, name.to_vec()));
            Ok(())
        }
    }
    fn fake(rows: &[Vec<u8>]) -> Fake {
        Fake {
            config: [(b"/r".to_vec(), rows.concat())].into(),
            ..Fake::default()
        }
    }
    fn keys(pairs: &[Pair]) -> Vec<String> {
        pairs[1..pairs.len() - 1]
            .chunks(2)
            .map(|p| String::from_utf8_lossy(&[&p[0].1[..], b"=", &p[1].1].concat()).into_owned())
            .collect()
    }
    fn options(filters: bool, submodules: bool) -> Options<'static> {
        Options {
            filters,
            submodules,
            ..Options::default()
        }
    }

    #[test]
    fn the_merge_branch_is_disabled_after_the_fixed_pairs() {
        let o = Options {
            merge_branch: b"task/x.y",
            ..Options::default()
        };
        let list = keys(&build(&mut fake(&[]), b"/r", o).unwrap());
        assert_eq!(list[26..], ["branch.task/x.y.mergeOptions="]);
    }

    #[test]
    fn the_connection_kinds_never_widen_the_original_limit() {
        let kinds =
            |rows: &[Vec<u8>], allowed: Option<&'static str>, user: Option<&'static str>| {
                let o = Options {
                    net: Some(Net {
                        allowed: allowed.map(str::as_bytes),
                        from_user: user.map(str::as_bytes),
                    }),
                    ..Options::default()
                };
                build(&mut fake(rows), b"/r", o)
                    .map(|p| String::from_utf8(p.last().unwrap().1.clone()).unwrap())
            };
        let set = |key: &str, value: &str| row("local", key, Some(value));
        for (rows, allowed, user, want) in [
            (vec![], None, None, "https:ssh"),
            (vec![], Some(""), None, "none"),
            (vec![], Some("file:ssh"), None, "ssh"),
            (vec![], Some("xhttps"), None, "none"),
            (
                vec![set("protocol.allow", "never")],
                Some("https"),
                None,
                "https",
            ),
            (vec![set("protocol.allow", "Never")], None, None, "none"),
            (
                vec![
                    set("protocol.allow", "never"),
                    set("protocol.https.allow", "always"),
                ],
                None,
                None,
                "https",
            ),
            (
                vec![
                    set("protocol.ssh.allow", "always"),
                    set("protocol.ssh.allow", "never"),
                ],
                None,
                None,
                "https",
            ),
            (vec![set("protocol.allow", "user")], None, None, "https:ssh"),
            (
                vec![set("protocol.allow", "user")],
                None,
                Some("On"),
                "https:ssh",
            ),
            (vec![set("protocol.allow", "user")], None, Some("0"), "none"),
        ] {
            assert_eq!(kinds(&rows, allowed, user).unwrap(), want, "{rows:?}");
        }
        for bad in [
            set("protocol.allow", "x"),
            row("local", "protocol.ssh.allow", None),
        ] {
            assert_eq!(
                kinds(&[bad], None, None),
                Err(Fail::Stop("protocol の設定が不正(--git-env)"))
            );
        }
    }

    #[test]
    fn plain_repository_gets_the_fixed_pairs_in_order() {
        let pairs = build(
            &mut fake(&[row("local", "core.bare", Some("false"))]),
            b"/r",
            options(true, false),
        )
        .unwrap();
        assert_eq!(pairs[0], (b"GIT_CONFIG_COUNT".to_vec(), b"26".to_vec()));
        assert_eq!(
            pairs.last().unwrap(),
            &(b"GIT_ALLOW_PROTOCOL".to_vec(), b"none".to_vec())
        );
        let keys = keys(&pairs);
        assert_eq!(keys[0], "hook.applypatch-msg.enabled=false");
        assert_eq!(
            keys[24..],
            ["core.alternateRefsCommand=", "log.showSignature=false"]
        );
    }

    #[test]
    fn names_are_kept_as_bytes_and_numbers_continue() {
        let mut git = fake(&[
            row("global", "hook.a=b.command", Some("x")),
            row("local", "hook.a=b.event", Some("pre-commit")),
            row("local", "hook.pre-push.command", None),
            row("local", "hook.short", Some("x")),
        ]);
        let mut o = options(false, false);
        o.start = 3;
        let pairs = build(&mut git, b"/r", o).unwrap();
        assert_eq!(pairs[0].1, b"30");
        assert_eq!(
            pairs[1],
            (b"GIT_CONFIG_KEY_3".to_vec(), b"hook.a=b.enabled".to_vec())
        );
        assert_eq!(keys(&pairs)[1], "hook.pre-push.enabled=false");
        assert_eq!(
            keys(&pairs)
                .iter()
                .filter(|k| k.contains("pre-push"))
                .count(),
            1
        );
        assert_eq!(git.notes.len(), 2);
    }

    #[test]
    fn filters_follow_the_scope_and_the_standard_lfs() {
        let standard = [
            row("global", "filter.lfs.clean", Some("git-lfs clean -- %f")),
            row("global", "filter.lfs.smudge", Some("git-lfs smudge -- %f")),
            row(
                "global",
                "filter.lfs.process",
                Some("git-lfs filter-process"),
            ),
        ];
        let filters = |more: &[Vec<u8>], on| -> Vec<String> {
            let mut list = standard.to_vec();
            list.extend_from_slice(more);
            keys(&build(&mut fake(&list), b"/r", options(on, false)).unwrap())[26..].to_vec()
        };
        assert!(filters(&[], true).is_empty());
        assert!(filters(&[row("global", "filter.g.clean", Some("x"))], true).is_empty());
        let one = [row("worktree", "filter.w.x.clean", Some("x"))];
        assert_eq!(
            filters(&one, true),
            [
                "filter.w.x.clean=",
                "filter.w.x.smudge=",
                "filter.w.x.process=",
                "filter.w.x.required=false"
            ]
        );
        assert!(filters(&one, false).is_empty());
        for more in [
            row("local", "filter.lfs.clean", Some("other")),
            row("local", "filter.lfs.smudge", Some("other")),
            row("local", "filter.lfs.process", Some("other")),
            row("global", "lfs.extension.a.clean", Some("x")),
        ] {
            assert_eq!(filters(&[more], true)[0], "filter.lfs.clean=");
        }
        // 未設定か空の値と、取り出しを省く標準の字面は、標準と同じに扱う。
        for (name, value) in [
            ("filter.lfs.clean", Some("")),
            ("filter.lfs.smudge", None),
            ("filter.lfs.process", Some("")),
            ("filter.lfs.smudge", Some("git-lfs smudge --skip -- %f")),
            ("filter.lfs.process", Some("git-lfs filter-process --skip")),
        ] {
            assert!(filters(&[row("local", name, value)], true).is_empty());
        }
    }

    #[test]
    fn inner_repositories_are_followed_once() {
        let mut git = fake(&[]);
        let link = |path: &str| format!("160000 0 0\t{path}\0").into_bytes();
        git.index.insert(
            b"/r".to_vec(),
            [link("a"), b"100644 0 0\tf\0".to_vec(), link("a")].concat(),
        );
        git.index.insert(b"/r/a".to_vec(), link("b"));
        git.config.insert(b"/r/a".to_vec(), Vec::new());
        git.config.insert(
            b"/r/a/b".to_vec(),
            [
                row("local", "filter.deep.clean", Some("x")),
                row("local", "hook.deep.command", Some("x")),
            ]
            .concat(),
        );
        let list = keys(&build(&mut git, b"/r", options(false, true)).unwrap());
        assert_eq!(list[0], "hook.deep.enabled=false");
        assert_eq!(list[27], "filter.deep.clean=");
        assert_eq!(git.reads, 6);
    }

    #[test]
    fn unreadable_cut_or_changed_settings_give_no_pairs() {
        let stop = |mut git: Fake| build(&mut git, b"/r", options(true, false)).unwrap_err();
        assert_eq!(
            stop(Fake::default()),
            Fail::Stop("git の設定を読めない(--git-env)")
        );
        let mut cut = fake(&[row("local", "a.b.c", Some("x"))]);
        cut.cut = true;
        assert_eq!(stop(cut), Fail::Stop(CUT));
        for more in [
            row("local", "hook.late.command", Some("x")),
            row("local", "filter.late.clean", Some("x")),
            row("local", "filter.lfs.clean", Some("x")),
        ] {
            let mut late = fake(&[]);
            late.later = Some((1, more));
            assert_eq!(
                stop(late),
                Fail::Stop("git の設定が読んでいる間に変わった(--git-env)")
            );
        }
        let mut deaf = fake(&[]);
        deaf.deaf = true;
        assert_eq!(
            stop(deaf),
            Fail::Stop("無効化した設定が効いていない(--git-env)")
        );
    }

    #[test]
    fn the_reader_accepts_only_the_exact_shape() {
        let mut git = fake(&[
            row("local", "hook.a=b.command", Some("x")),
            row("local", "filter.f.g.clean", Some("x")),
        ]);
        let mut o = options(true, false);
        o.start = 2;
        o.merge_branch = b"m";
        let pairs = build(&mut git, b"/r", o).unwrap();
        let text = |pairs: &[Pair]| -> Vec<u8> {
            pairs
                .iter()
                .flat_map(|(k, v)| [k.as_slice(), b"=", v, b"\0"].concat())
                .collect()
        };
        let good = text(&pairs);
        assert_eq!(parse(&good, 2, false).as_ref(), Some(&pairs));
        assert_eq!(parse(&good, 3, false), None);
        assert_eq!(parse(&good[..good.len() - 1], 2, false), None);
        assert_eq!(parse(b"", 0, false), None);
        assert_eq!(
            parse(b"GIT_CONFIG_COUNT=0\0GIT_ALLOW_PROTOCOL=none\0", 0, false),
            None
        );
        let last = pairs.len() - 1;
        for (at, name, value) in [
            (0, "GIT_CONFIG_COUNT", "0"),
            (1, "GIT_CONFIG_KEY_3", "hook.a.enabled"),
            (1, "GIT_CONFIG_KEY_2", "core.hooksPath"),
            (2, "GIT_CONFIG_VALUE_2", "true"),
            (last, "GIT_ALLOW_PROTOCOL", "file"),
            (last, "GIT_ALLOW_PROTOCOL", "https"),
        ] {
            let mut bad = pairs.clone();
            bad[at] = (name.into(), value.into());
            assert_eq!(parse(&text(&bad), 2, false), None, "{name}={value}");
            assert_eq!(parse(&text(&bad), 2, true).is_some(), value == "https");
        }
        let mut odd = pairs.clone();
        odd.remove(2);
        assert_eq!(parse(&text(&odd), 2, false), None);
        assert!(!known(b"filter.clean", b"") && !known(b"hook.enabled", b"false"));
        assert!(known(b"hook..enabled", b"false"));
    }

    #[test]
    fn start_numbers() {
        for (value, want) in [
            (None, Some(0)),
            (Some(&b""[..]), Some(0)),
            (Some(b"0012"), Some(12)),
            (Some(b"12345"), None),
            (Some(b"-1"), None),
            (Some(b" 1"), None),
        ] {
            assert_eq!(start_number(value), want);
        }
    }
}
