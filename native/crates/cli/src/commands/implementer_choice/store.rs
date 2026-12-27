//! 保存ファイル(旧版の `Store`・`check_store_dir`・`parse_store`・`check_approval`・`serialize`・`save`)。
//!
//! - 置き場と保存ファイルの検査は、1 つも落とさず、旧版と同じ順で行う(持ち主・権限・種類・大きさ・symlink・
//!   `/tmp` と `$TMPDIR` とリポジトリの中の禁止・JSON の形)。
//! - 値は、読めた時点で `sha` に入れる。持ち主・権限・JSON が違っても、`sha` は生の中身の値のまま残る。
//! - 承認は、読んだ鍵の順のまま持ち、そのまま書き直す。新しい承認だけが、決まった順になる。
pub(crate) use super::super::environment_guard::pyvalue::PyValue;

use super::super::environment_guard::pyjson::{DumpOptions, Hooks as JsonHooks, PyCtx};
use super::super::environment_guard::pyjson::{decode_utf8, dumps, loads_str};
use super::super::environment_guard::pyvalue::{PyDict, PyInt};
use super::files::{self, sha256};
use super::hooks::{Hooks, Point, guarded};
use super::pyjson::chars::PyStr;
use super::text::lit;
use super::{Context, Stop, joined};
use dev_workflow_core::loop_state::CodepointString;
use dev_workflow_platform::diagnostic::geteuid;
use dev_workflow_platform::environment_guard::{self as os, Stat};
use std::os::fd::AsFd;

const SCHEMA: i64 = 1;
const STORE_DIR: &[u8] = b"dev-workflow";
const STORE_NAME: &[u8] = b"implementer-choice.json";
/// 保存ファイルの大きさの上限(読むときと、書いた後)。
pub const MAX_STORE: i64 = 1024 * 1024;
pub const MAX_APPROVALS: usize = 8;
pub const MAX_REPOS: usize = 64;

pub const REPO_ID: &str = "repo_id";
pub const RUNNER: &str = "runner";
pub const LAUNCH: &str = "launch_sha256";
pub const SECRET_SET: &str = "secret_set_sha256";
pub const RUNNER_CONFIG: &str = "runner_config_sha256";
pub const APPROVED_AT: &str = "approved_at";
/// 承認の鍵(新しい承認の並び)。
pub const APPROVAL_KEYS: [&str; 6] = [
    REPO_ID,
    RUNNER,
    LAUNCH,
    SECRET_SET,
    RUNNER_CONFIG,
    APPROVED_AT,
];

/// 1 つの承認。鍵と値を、並びのまま持つ(鍵は 6 つちょうど、値は検査を通った ASCII)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Approval(Vec<(&'static str, String)>);

impl Approval {
    /// 決まった順の 6 つの値から作る。
    pub fn new(values: [&str; 6]) -> Self {
        Self(
            APPROVAL_KEYS
                .into_iter()
                .zip(values)
                .map(|(key, value)| (key, value.to_owned()))
                .collect(),
        )
    }

    pub fn get(&self, key: &str) -> &str {
        self.0
            .iter()
            .find(|(name, _)| *name == key)
            .map_or("", |(_, value)| value)
    }

    pub fn set_approved_at(&mut self, now: &str) {
        for (key, value) in &mut self.0 {
            if *key == APPROVED_AT {
                *value = now.to_owned();
            }
        }
    }

    /// `approved_at` のほかの 5 つが同じか(`GROUP_KEYS`)。
    pub fn same_group(&self, other: &Self) -> bool {
        APPROVAL_KEYS
            .iter()
            .filter(|key| **key != APPROVED_AT)
            .all(|key| self.get(key) == other.get(key))
    }
}

/// 保存ファイルの中身。リポジトリの鍵は、Python の文字列(対のないサロゲートがありうる)のまま持つ。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Data {
    pub choice: String,
    pub repos: Vec<(PyStr, Vec<Approval>)>,
}

impl Data {
    pub fn count(&self) -> usize {
        self.repos.iter().map(|(_, items)| items.len()).sum()
    }
}

/// 置き場を確かめて保存ファイルを読んだ結果。何も作らない。
pub struct Store {
    pub path: Option<Vec<u8>>,
    /// 値。読む前に止まれば `unreadable`、無ければ `absent`。
    pub sha: String,
    pub data: Option<Data>,
    /// 使えない理由。
    pub problem: Option<Vec<u8>>,
    /// 置き場の段の並びと、そのうち終わりの足りない段の数。
    parts: Vec<Vec<u8>>,
    missing: usize,
}

impl Store {
    /// `Store(top)`。`top` はリポジトリの最上位(その中の置き場を断る)。`depth` は `parse_store` へ渡す。
    pub fn read(context: &Context, top: Option<&[u8]>, depth: usize) -> Result<Self, Stop> {
        let mut store = Self {
            path: None,
            sha: "unreadable".to_owned(),
            data: None,
            problem: None,
            parts: Vec::new(),
            missing: 0,
        };
        match store.inspect(context, top, depth) {
            Ok(()) => {}
            Err(Stop::Unusable(message)) => store.problem = Some(message),
            Err(Stop::Os(errno)) => {
                store.problem = Some(super::part::with_reason("置き場を安全に開けない", errno));
            }
            Err(stop) => return Err(stop),
        }
        Ok(store)
    }

    pub fn choice(&self) -> Option<&str> {
        self.data.as_ref().map(|data| data.choice.as_str())
    }

    /// 承認の数。使えなければ None。
    pub fn count(&self) -> Option<usize> {
        if self.problem.is_some() {
            return None;
        }
        Some(self.data.as_ref().map_or(0, Data::count))
    }

    /// 使えない理由と保存ファイルのパスの文。
    pub fn unusable_text(&self, problem: &[u8]) -> Vec<u8> {
        joined(&[
            "保存ファイルを使わない: ".as_bytes(),
            problem,
            "(保存ファイル: ".as_bytes(),
            self.path.as_deref().unwrap_or("置き場なし".as_bytes()),
            ")".as_bytes(),
        ])
    }

    fn inspect(&mut self, context: &Context, top: Option<&[u8]>, depth: usize) -> Result<(), Stop> {
        let real = self.locate(context, top)?;
        self.parts = files::split_abs(&real)?;
        let mut fd = files::open_root()?;
        for (index, name) in self.parts.iter().enumerate() {
            fd = match files::open_dir(fd.as_fd(), name) {
                Ok(child) => child,
                Err(Stop::Os(files::ENOENT)) => {
                    self.missing = self.parts.len() - index;
                    self.sha = "absent".to_owned();
                    return Ok(());
                }
                Err(stop) => return Err(stop),
            };
        }
        let euid = effective_uid(context.hooks);
        check_store_dir(&files::call(|| os::fstat(fd.as_fd()))?, euid)?;
        let (info, raw) = match files::read_at(context.hooks, fd.as_fd(), STORE_NAME, MAX_STORE) {
            Ok(found) => found,
            Err(Stop::Os(files::ENOENT)) => {
                self.sha = "absent".to_owned();
                return Ok(());
            }
            Err(stop) => return Err(stop),
        };
        self.sha = sha256(&raw);
        if i64::from(info.uid) != euid {
            return Err(Stop::unusable("保存ファイルの持ち主が実行者でない"));
        }
        if info.mode & 0o077 != 0 {
            return Err(Stop::unusable(
                "保存ファイルをほかの人が読み書きできる(0600 でない)",
            ));
        }
        self.data = Some(parse_store(&raw, context.int_max_str_digits, depth)?);
        Ok(())
    }

    /// 置き場のパスを決め、書き込み範囲になりうる所を断る。
    fn locate(&mut self, context: &Context, top: Option<&[u8]>) -> Result<Vec<u8>, Stop> {
        let absolute = |name: &[u8]| {
            context
                .environ
                .get(name)
                .filter(|value| value.starts_with(b"/"))
        };
        let base = match (absolute(b"XDG_CONFIG_HOME"), absolute(b"HOME")) {
            (Some(xdg), _) => xdg.to_vec(),
            (None, Some(home)) => files::join(home, b".config"),
            (None, None) => {
                return Err(Stop::unusable(
                    "HOME も XDG_CONFIG_HOME も絶対パスでないので、置き場が無い",
                ));
            }
        };
        let real = files::realpath(context.hooks, &files::join(&base, STORE_DIR))?;
        self.path = Some(files::join(&real, STORE_NAME));
        let mut forbidden = vec![files::realpath(context.hooks, b"/tmp")?];
        if let Some(tmpdir) = absolute(b"TMPDIR") {
            forbidden.push(files::realpath(context.hooks, tmpdir)?);
        }
        forbidden.extend(top.map(<[u8]>::to_vec));
        for item in &forbidden {
            if files::under(&real, item) {
                return Err(Stop::Unusable(joined(&[
                    "置き場が外部の CLI の書き込み範囲になりうる所(".as_bytes(),
                    item,
                    ")の下にある: ".as_bytes(),
                    &real,
                ])));
            }
        }
        Ok(real)
    }

    /// `save`。足りないフォルダを 0700 で作り、書く直前に保存ファイルの値をもう一度照らしてから置き換える。
    pub fn save(&self, context: &Context, raw: &[u8]) -> Result<(), Stop> {
        let hooks = context.hooks;
        hooks.at(Point::SaveStart);
        super::checkpoint()?;
        let keep = self.parts.len() - self.missing;
        let mut fd = files::open_root()?;
        for (index, name) in self.parts.iter().enumerate() {
            let made = index >= keep && make_dir(hooks, &fd, name)?;
            fd = files::open_dir(fd.as_fd(), name)?;
            if made {
                files::call(|| os::fchmod(fd.as_fd(), 0o700))?;
            }
        }
        check_store_dir(
            &files::call(|| os::fstat(fd.as_fd()))?,
            effective_uid(hooks),
        )?;
        hooks.at(Point::StoreRecheck);
        super::checkpoint()?;
        let current = match files::read_at(hooks, fd.as_fd(), STORE_NAME, MAX_STORE) {
            Ok((_, now)) => sha256(&now),
            Err(Stop::Os(files::ENOENT)) => "absent".to_owned(),
            Err(stop) => return Err(stop),
        };
        if current != self.sha {
            return Err(changed());
        }
        files::write_new_file(hooks, fd.as_fd(), STORE_NAME, raw)
    }
}

/// 足りないフォルダを 0700 で作る。先に作られていれば偽。
fn make_dir(hooks: &dyn Hooks, parent: &std::os::fd::OwnedFd, name: &[u8]) -> Result<bool, Stop> {
    let made = guarded(hooks, Point::Mkdir, || {
        files::call(|| os::mkdir_at(parent.as_fd(), name, 0o700))
    });
    match made {
        Ok(()) => Ok(true),
        Err(Stop::Os(files::EEXIST)) => Ok(false),
        Err(stop) => Err(stop),
    }
}

/// 覚えた値と違うときの終了 22。
pub fn changed() -> Stop {
    Stop::Failure {
        message: "保存ファイルが、覚えた値のあとに書き換わった(読み直して書かない)"
            .as_bytes()
            .to_vec(),
        code: 22,
    }
}

fn effective_uid(hooks: &dyn Hooks) -> i64 {
    i64::from(geteuid()) + hooks.euid_offset()
}

fn check_store_dir(info: &Stat, euid: i64) -> Result<(), Stop> {
    if info.mode & files::S_IFMT != files::S_IFDIR {
        return Err(Stop::unusable("置き場がディレクトリでない"));
    }
    if i64::from(info.uid) != euid {
        return Err(Stop::unusable("置き場の持ち主が実行者でない"));
    }
    if info.mode & 0o022 != 0 {
        return Err(Stop::unusable("置き場をグループかほかの人が書ける"));
    }
    Ok(())
}

/// 短い形の `status` と `record` で、`json.loads` が使える再帰の深さから引く段の数(旧版の実測の境目)。
pub const PARSE_DEPTH: usize = 7;
/// 長い形の `status`(`status_long` の 1 段が増える)。
pub const PARSE_DEPTH_LONG: usize = 8;
/// object の入れ子の段と上の段の数の和が、この値に届けば `RecursionError`(`pairs` の中の集合の内包表記の 1 段も使う)。
const OBJECT_LIMIT: usize = 995;

/// 最も深い object の入れ子の段(最上位が 1。object が無ければ 0)。
fn object_depth(value: &PyValue) -> usize {
    let mut deepest = 0;
    let mut rest = vec![(value, 1)];
    while let Some((value, depth)) = rest.pop() {
        if let Some(dict) = value.as_dict() {
            deepest = deepest.max(depth);
            rest.extend(dict.iter().map(|(_, item)| (item, depth + 1)));
        } else if let PyValue::List(items) = value {
            rest.extend(items.iter().map(|item| (item, depth + 1)));
        }
    }
    deepest
}

/// `parse_store`。`depth` は `PARSE_DEPTH` か `PARSE_DEPTH_LONG`。
pub fn parse_store(raw: &[u8], max_str_digits: usize, depth: usize) -> Result<Data, Stop> {
    let broken = || Stop::unusable("保存ファイルが JSON として読めない");
    let text = decode_utf8(raw, false).map_err(|_| broken())?;
    let context = PyCtx {
        depth,
        max_str_digits,
    };
    let strict = JsonHooks::Strict {
        duplicate: "鍵が重なる",
        constant: "定数",
    };
    let value = loads_str(&text, strict, context).map_err(|_| broken())?;
    if object_depth(&value) + depth >= OBJECT_LIMIT {
        return Err(broken());
    }
    let top = exact_keys(&value, &["schema", "choice", "repos"])
        .ok_or_else(|| Stop::unusable("保存ファイルの鍵が違う"))?;
    // `type(x) is int` なので、真偽と小数は受けない。
    if !matches!(top.get_str("schema"), Some(PyValue::Int(schema)) if *schema == PyInt::from_i64(SCHEMA))
    {
        return Err(Stop::unusable("保存ファイルの schema が違う"));
    }
    let choice = top
        .get_str("choice")
        .and_then(ascii)
        .filter(|choice| choice == "internal" || runner_name(choice.as_bytes()))
        .ok_or_else(|| Stop::unusable("保存ファイルの choice が違う"))?;
    let repos = top
        .get_str("repos")
        .and_then(PyValue::as_dict)
        .filter(|repos| repos.len() <= MAX_REPOS)
        .ok_or_else(|| Stop::unusable("保存ファイルの repos が違う"))?;
    let mut data = Data {
        choice,
        repos: Vec::with_capacity(repos.len()),
    };
    for (key, items) in repos.iter() {
        let key = key.as_str().map_or(&[][..], CodepointString::as_codepoints);
        if key.first() != Some(&u32::from(b'/')) || key.contains(&0) {
            return Err(Stop::unusable("保存ファイルのリポジトリの鍵が違う"));
        }
        let items = items
            .as_list()
            .filter(|items| (1..=MAX_APPROVALS).contains(&items.len()))
            .ok_or_else(|| Stop::unusable("保存ファイルの承認の数が違う"))?;
        let items = items.iter().map(check_approval).collect::<Result<_, _>>()?;
        data.repos.push((key.to_vec(), items));
    }
    Ok(data)
}

/// 鍵の集合がちょうど `keys` の dict。
fn exact_keys<'a>(value: &'a PyValue, keys: &[&str]) -> Option<&'a PyDict> {
    value
        .as_dict()
        .filter(|dict| dict.len() == keys.len() && keys.iter().all(|key| dict.contains_str(key)))
}

/// ASCII の文字列なら、その値(検査の正規表現は、どれも ASCII だけを受ける)。
fn ascii(value: &PyValue) -> Option<String> {
    value
        .as_str()?
        .as_codepoints()
        .iter()
        .map(|&code| char::from_u32(code).filter(char::is_ascii))
        .collect()
}

fn check_approval(item: &PyValue) -> Result<Approval, Stop> {
    let dict = exact_keys(item, &APPROVAL_KEYS)
        .ok_or_else(|| Stop::unusable("保存ファイルの承認の鍵が違う"))?;
    if !dict.values().all(PyValue::is_str) {
        return Err(Stop::unusable("保存ファイルの承認の値が文字列でない"));
    }
    // ASCII でない値は、どの検査も通らない(空の文字列に落として、その検査で止める)。
    let value = |key: &str| dict.get_str(key).and_then(ascii).unwrap_or_default();
    let repo_id = value(REPO_ID);
    let repo_id_ok =
        (1..=20).contains(&repo_id.len()) && repo_id.bytes().all(|byte| byte.is_ascii_digit());
    if !repo_id_ok || !runner_name(value(RUNNER).as_bytes()) {
        return Err(Stop::unusable(
            "保存ファイルの承認の repo_id か runner が違う",
        ));
    }
    for key in [LAUNCH, SECRET_SET, RUNNER_CONFIG] {
        if !hex64(value(key).as_bytes()) {
            return Err(Stop::unusable(format!("保存ファイルの承認の {key} が違う")));
        }
    }
    let approved_at = value(APPROVED_AT);
    let Some(fields) = stamp_fields(approved_at.as_bytes()) else {
        return Err(Stop::unusable("保存ファイルの承認の approved_at が違う"));
    };
    if !is_datetime(fields) {
        return Err(Stop::unusable(
            "保存ファイルの承認の approved_at が日時でない",
        ));
    }
    // 読んだ鍵の順のまま持つ。
    let entries = dict
        .keys()
        .filter_map(|key| {
            let key = ascii(key)?;
            APPROVAL_KEYS.into_iter().find(|known| *known == key)
        })
        .map(|key| (key, value(key)))
        .collect();
    Ok(Approval(entries))
}

/// `[a-z][a-z0-9-]{0,31}` で、`internal` でない。
pub fn runner_name(value: &[u8]) -> bool {
    value.first().is_some_and(u8::is_ascii_lowercase)
        && value.len() <= 32
        && value
            .iter()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'-')
        && value != b"internal"
}

/// 64 桁の小文字の 16 進。
pub fn hex64(value: &[u8]) -> bool {
    value.len() == 64
        && value
            .iter()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(byte))
}

/// `YYYY-MM-DDTHH:MM:SSZ` の形なら、6 つの数。
pub fn stamp_fields(value: &[u8]) -> Option<[u32; 6]> {
    const FORM: &[u8; 20] = b"0000-00-00T00:00:00Z";
    let same_form = value.len() == FORM.len()
        && value.iter().zip(FORM).all(|(byte, form)| match form {
            b'0' => byte.is_ascii_digit(),
            _ => byte == form,
        });
    if !same_form {
        return None;
    }
    let number = |from: usize, to: usize| {
        value[from..to]
            .iter()
            .fold(0, |total, byte| total * 10 + u32::from(byte - b'0'))
    };
    Some([
        number(0, 4),
        number(5, 7),
        number(8, 10),
        number(11, 13),
        number(14, 16),
        number(17, 19),
    ])
}

/// `datetime.strptime` が受ける日時か(0 年・無い日・60 秒は受けない)。
pub fn is_datetime([year, month, day, hour, minute, second]: [u32; 6]) -> bool {
    let leap = year.is_multiple_of(4) && (!year.is_multiple_of(100) || year.is_multiple_of(400));
    let days = match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => 0,
    };
    year >= 1 && (1..=days).contains(&day) && hour < 24 && minute < 60 && second < 60
}

/// `json.dumps(value, ensure_ascii=True)`。
pub fn json_text(value: &PyValue) -> Result<String, Stop> {
    let context = PyCtx::new(1);
    let text =
        dumps(value, DumpOptions::RECEIPT, context).map_err(|_| Stop::Named("ValueError"))?;
    Ok(super::text::to_string(&text))
}

/// Python の文字列の値。
pub fn string(text: &[u32]) -> PyValue {
    PyValue::Str(
        CodepointString::try_from_codepoints(text.to_vec()).expect("Python の文字番号の範囲にある"),
    )
}

/// 生のバイト列(パス)を surrogateescape で読んだ値。
pub fn path_value(raw: &[u8]) -> PyValue {
    string(&super::text::decode_os(raw))
}

/// `serialize`(`json.dumps(data, ensure_ascii=True, indent=2)` と終わりの改行)。
pub fn serialize(data: &Data) -> Result<Vec<u8>, Stop> {
    let quoted = |text: &[u32]| json_text(&string(text));
    let mut out = format!(
        "{{\n  \"schema\": {SCHEMA},\n  \"choice\": {},\n  \"repos\": {{",
        quoted(&lit(&data.choice))?
    );
    for (index, (key, items)) in data.repos.iter().enumerate() {
        out.push_str(if index == 0 { "\n" } else { ",\n" });
        out.push_str(&format!("    {}: [", quoted(key)?));
        for (index, item) in items.iter().enumerate() {
            out.push_str(if index == 0 { "\n" } else { ",\n" });
            out.push_str("      {");
            for (index, (key, value)) in item.0.iter().enumerate() {
                out.push_str(if index == 0 { "\n" } else { ",\n" });
                out.push_str(&format!("        \"{key}\": {}", quoted(&lit(value))?));
            }
            out.push_str("\n      }");
        }
        out.push_str("\n    ]");
    }
    out.push_str(if data.repos.is_empty() {
        "}\n}\n"
    } else {
        "\n  }\n}\n"
    });
    Ok(out.into_bytes())
}
