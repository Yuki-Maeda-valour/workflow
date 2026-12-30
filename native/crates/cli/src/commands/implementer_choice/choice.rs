//! `status` と `record`(旧版の `cmd_status`・`status_long`・`cmd_record`・`add_approval`)。
//!
//! `external`(外部の CLI へ任せてよい)を作る所は、[`judge`] の終わりの 1 か所だけである。組の 5 つ(リポジトリの鍵と
//! `repo_id`・ランナー・起動の 1 行・ランナーの設定・機密ファイルの集合)が全部一致した承認が残ったときだけ通る。
use super::super::environment_guard::pyvalue::{PyDict, PyInt};
use super::args::{Namespace, Value};
use super::files::sha256;
use super::part::clean_env;
use super::pyio::Py;
use super::pyjson::chars::PyStr;
use super::repo::Repo;
use super::store::{
    self, APPROVED_AT, Approval, Data, LAUNCH, MAX_APPROVALS, MAX_REPOS, MAX_STORE, PARSE_DEPTH,
    PARSE_DEPTH_LONG, PyValue, REPO_ID, RUNNER, RUNNER_CONFIG, SECRET_SET, Store, hex64,
    path_value, runner_name,
};
use super::{Context, Stop, joined, print_error};
use std::time::{SystemTime, UNIX_EPOCH};

/// `--launch` の上限(バイト)。
pub const MAX_LAUNCH: usize = 4096;
const TYPE_ERROR: Stop = Stop::Named("TypeError");

/// 文字列の値。空の list(`--x=--`)は、旧版では正規表現か `os.stat` の `TypeError` になる。
pub fn text(value: &Value) -> Result<&[u8], Stop> {
    match value {
        Value::Str(raw) => Ok(raw),
        Value::EmptyList => Err(TYPE_ERROR),
    }
}

/// `check_launch`。値の SHA-256 を返す。
fn check_launch(value: &Value) -> Result<String, Stop> {
    let raw = match value {
        Value::Str(raw) if !raw.is_empty() && !raw.contains(&b'\n') && !raw.contains(&b'\r') => raw,
        _ => return Err(Stop::usage("--launch は空でない 1 行が要る")),
    };
    if std::str::from_utf8(raw).is_err() {
        return Err(Stop::usage("--launch を UTF-8 で表せない"));
    }
    if raw.len() > MAX_LAUNCH {
        return Err(Stop::usage(format!(
            "--launch が {MAX_LAUNCH} バイトを超える"
        )));
    }
    Ok(sha256(raw))
}

/// `check_runner`。検査を通った名前(ASCII)を返す。
fn check_runner(value: &Value, option: &str) -> Result<String, Stop> {
    let raw = text(value)?;
    if !runner_name(raw) {
        return Err(Stop::usage(format!(
            "{option} のランナー名が違う(^[a-z][a-z0-9-]{{0,31}}$ で、internal でない)"
        )));
    }
    Ok(String::from_utf8_lossy(raw).into_owned())
}

/// `check_hex`。`extra` は、16 進の代わりに受ける語。
fn check_hex(value: &Value, option: &str, extra: Option<&str>) -> Result<String, Stop> {
    let raw = text(value)?;
    if !hex64(raw) && extra.map(str::as_bytes) != Some(raw) {
        let extra = extra.map_or(String::new(), |word| format!(" か {word}"));
        return Err(Stop::usage(format!(
            "{option} は 64 桁の小文字の 16 進{extra} が要る"
        )));
    }
    Ok(String::from_utf8_lossy(raw).into_owned())
}

/// `status` の判定。
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Decision {
    Verify,
    Internal,
    Ask,
    /// 組の全部が一致した承認と、その `approved_at`。[`judge`] だけが作る。
    External(String),
}

impl Decision {
    fn word(&self) -> &'static str {
        match self {
            Decision::Verify => "verify",
            Decision::Internal => "internal",
            Decision::Ask => "ask",
            Decision::External(_) => "external",
        }
    }
}

fn optional(value: Option<&str>) -> PyValue {
    value.map_or(PyValue::None, PyValue::from)
}

fn number(value: usize) -> PyValue {
    PyValue::Int(PyInt::from_i64(i64::try_from(value).unwrap_or(i64::MAX)))
}

/// 鍵の順を決めた 1 行の出力。
pub fn object(entries: impl IntoIterator<Item = (&'static str, PyValue)>) -> PyValue {
    let mut dict = PyDict::new();
    for (key, value) in entries {
        dict.insert_str(key, value);
    }
    PyValue::Dict(dict)
}

fn store_path(store: &Store) -> PyValue {
    store.path.as_deref().map_or(PyValue::None, path_value)
}

/// `unusable_note`(使えない理由を標準エラーへ書く。判定は続ける)。
fn unusable_note(py: &mut Py, store: &Store, problem: &[u8]) -> Result<(), Stop> {
    print_error(py, &store.unusable_text(problem)).map_err(Stop::Io)
}

/// `cmd_status`。
pub fn status(py: &mut Py, context: &Context, args: &Namespace) -> Result<PyValue, Stop> {
    let runner = args
        .get("--runner")
        .map(|value| check_runner(value, "--runner"))
        .transpose()?;
    let long = [
        args.get("--project"),
        args.get("--launch"),
        args.get("--secret-set-sha256"),
    ];
    if long.iter().any(Option::is_some) {
        let ([Some(project), Some(launch), Some(secret)], Some(runner)) = (long, &runner) else {
            return Err(Stop::usage(
                "--runner・--project・--launch・--secret-set-sha256 はそろえて渡す",
            ));
        };
        return status_long(py, context, runner, project, launch, secret);
    }
    let store = Store::read(context, None, PARSE_DEPTH)?;
    if let Some(problem) = &store.problem {
        unusable_note(py, &store, problem)?;
    }
    let (decision, reason) = match (&store.problem, store.choice()) {
        (Some(_), _) => (Decision::Verify, "store-unusable"),
        (None, None) => (Decision::Verify, "unset"),
        (None, Some("internal")) => (Decision::Internal, "saved-internal"),
        (None, Some(saved)) => match &runner {
            Some(runner) if saved != runner => (Decision::Verify, "runner-mismatch"),
            _ => (Decision::Verify, "saved-runner"),
        },
    };
    Ok(object([
        ("decision", decision.word().into()),
        ("reason", reason.into()),
        ("choice", optional(store.choice())),
        ("store", store_path(&store)),
        ("store_sha256", store.sha.as_str().into()),
        (
            "approval_count",
            store.count().map_or(PyValue::None, number),
        ),
    ]))
}

/// `status_long`。
fn status_long(
    py: &mut Py,
    context: &Context,
    runner: &str,
    project: &Value,
    launch: &Value,
    secret: &Value,
) -> Result<PyValue, Stop> {
    let launch_sha = check_launch(launch)?;
    let secret = check_hex(secret, "--secret-set-sha256", Some("unknown"))?;
    let env = clean_env(&context.environ);
    let repo = Repo::read(context, text(project)?, runner, &env)?;
    let store = Store::read(context, Some(&repo.top), PARSE_DEPTH_LONG)?;
    if let Some(problem) = &store.problem {
        unusable_note(py, &store, problem)?;
    }
    let current = Current {
        key: &repo.key,
        repo_id: &repo.repo_id,
        runner,
        launch: &launch_sha,
        secret: &secret,
        config: &repo.config,
    };
    let (decision, reason) = match (&store.problem, &store.data) {
        (Some(_), _) => (Decision::Ask, "store-unusable"),
        (None, None) => (Decision::Ask, "unset"),
        (None, Some(data)) => judge(data, &current),
    };
    let approved_at = match &decision {
        Decision::External(at) => Some(at.as_str()),
        _ => None,
    };
    Ok(object([
        ("decision", decision.word().into()),
        ("reason", reason.into()),
        ("choice", optional(store.choice())),
        ("store", store_path(&store)),
        ("store_sha256", store.sha.as_str().into()),
        ("approved_at", optional(approved_at)),
        (
            "tuple_sha256",
            optional(repo.tuple_sha256(&launch_sha, &secret).as_deref()),
        ),
    ]))
}

/// 今の組(承認と比べる値)。
pub struct Current<'a> {
    pub key: &'a [u32],
    pub repo_id: &'a str,
    pub runner: &'a str,
    pub launch: &'a str,
    /// 機密ファイルの集合の値か `unknown`。
    pub secret: &'a str,
    pub config: &'a str,
}

/// 保存した中身と今の組を照らす。承認を 1 つの条件ずつ絞り、残りが無くなった条件を理由にする。
pub fn judge(data: &Data, current: &Current<'_>) -> (Decision, &'static str) {
    if data.choice == "internal" {
        return (Decision::Internal, "saved-internal");
    }
    if data.choice != current.runner {
        return (Decision::Ask, "runner-mismatch");
    }
    let mut found: Vec<&Approval> = data
        .repos
        .iter()
        .filter(|(key, _)| key == current.key)
        .flat_map(|(_, items)| items)
        .collect();
    found.retain(|item| item.get(REPO_ID) == current.repo_id);
    found.retain(|item| item.get(RUNNER) == current.runner);
    if found.is_empty() {
        return (Decision::Ask, "new-project");
    }
    found.retain(|item| item.get(LAUNCH) == current.launch);
    if found.is_empty() {
        return (Decision::Ask, "launch-changed");
    }
    found.retain(|item| item.get(RUNNER_CONFIG) == current.config);
    if found.is_empty() {
        return (Decision::Ask, "runner-config-changed");
    }
    if current.secret == "unknown" {
        return (Decision::Ask, "secret-set-unknown");
    }
    found.retain(|item| item.get(SECRET_SET) == current.secret);
    // 組の全部が一致した承認が残ったときだけ、`external` にする。
    match found.iter().map(|item| item.get(APPROVED_AT)).max() {
        Some(at) => (Decision::External(at.to_owned()), "approved"),
        None => (Decision::Ask, "secret-set-changed"),
    }
}

/// `cmd_record`。
pub fn record(context: &Context, args: &Namespace) -> Result<PyValue, Stop> {
    let choice = match args.required("--choice") {
        Value::Str(raw) if raw == b"internal" => "internal".to_owned(),
        value => check_runner(value, "--choice")?,
    };
    let expect = check_hex(
        args.required("--expect-store-sha256"),
        "--expect-store-sha256",
        Some("absent"),
    )?;
    let four = [
        args.get("--project"),
        args.get("--launch"),
        args.get("--secret-set-sha256"),
        args.get("--expect-tuple-sha256"),
    ];
    let approval = match four {
        [None, None, None, None] => None,
        [
            Some(project),
            Some(launch),
            Some(secret),
            Some(expect_tuple),
        ] => {
            if choice == "internal" {
                return Err(Stop::usage(
                    "--choice internal には承認の 4 つの値を付けない",
                ));
            }
            let launch_sha = check_launch(launch)?;
            let secret = check_hex(secret, "--secret-set-sha256", None)?;
            let expect_tuple = check_hex(expect_tuple, "--expect-tuple-sha256", None)?;
            let env = clean_env(&context.environ);
            let repo = Repo::read(context, text(project)?, &choice, &env)?;
            Some((repo, launch_sha, secret, expect_tuple))
        }
        _ => {
            return Err(Stop::usage(
                "--project・--launch・--secret-set-sha256・--expect-tuple-sha256 はそろえて渡すか、どれも渡さない",
            ));
        }
    };
    let top = approval.as_ref().map(|(repo, ..)| repo.top.as_slice());
    let store = Store::read(context, top, PARSE_DEPTH)?;
    if let Some(problem) = &store.problem {
        return Err(Stop::Unusable(store.unusable_text(problem)));
    }
    // 保存ファイルの値(22)が先、組の値(21)が後。どちらも `save` の前なので、何も作らない。
    if store.sha != expect {
        return Err(store::changed());
    }
    if let Some((repo, launch_sha, secret, expect_tuple)) = &approval
        && repo.tuple_sha256(launch_sha, secret).as_ref() != Some(expect_tuple)
    {
        return Err(Stop::Failure {
            message:
                "人に見せた後に、外部 CLI のリポジトリの設定かリポジトリが変わった(判定をやり直す)"
                    .as_bytes()
                    .to_vec(),
            code: 21,
        });
    }
    let mut data = Data {
        choice: choice.clone(),
        repos: store
            .data
            .as_ref()
            .map_or(Vec::new(), |data| data.repos.clone()),
    };
    if let Some((repo, launch_sha, secret, _)) = &approval {
        let now = timestamp(context.hooks.now().unwrap_or_else(unix_now));
        let entry = Approval::new([
            &repo.repo_id,
            &repo.runner,
            launch_sha,
            secret,
            &repo.config,
            &now,
        ]);
        add_approval(&mut data.repos, &repo.key, entry);
    }
    let raw = store::serialize(&data)?;
    if raw.len() as i64 > MAX_STORE {
        return Err(Stop::failure(
            "書いた後の保存ファイルが 1 MiB を超えるので書かない",
        ));
    }
    store.save(context, &raw).map_err(|stop| match stop {
        Stop::Unusable(message) => Stop::Unusable(store.unusable_text(&message)),
        stop => stop,
    })?;
    Ok(object([
        ("choice", choice.as_str().into()),
        ("store", store_path(&store)),
        ("store_sha256", sha256(&raw).as_str().into()),
        ("approval_count", number(data.count())),
    ]))
}

/// `add_approval`。同じ組なら `approved_at` だけを更新する。上限を超えたら、今の承認と今の鍵のほかで最も古いものを消す。
pub fn add_approval(repos: &mut Vec<(PyStr, Vec<Approval>)>, key: &[u32], entry: Approval) {
    let at = match repos.iter().position(|(known, _)| known == key) {
        Some(at) => at,
        None => {
            repos.push((key.to_vec(), Vec::new()));
            repos.len() - 1
        }
    };
    let items = &mut repos[at].1;
    let same: Vec<usize> = (0..items.len())
        .filter(|&index| items[index].same_group(&entry))
        .collect();
    let mut keep = match same.first() {
        Some(&first) => {
            for &index in &same {
                items[index].set_approved_at(entry.get(APPROVED_AT));
            }
            first
        }
        None => {
            items.push(entry);
            items.len() - 1
        }
    };
    // 同じ時刻なら、並びの前にある方を古いとみなす。
    while items.len() > MAX_APPROVALS {
        let oldest = (0..items.len())
            .filter(|&index| index != keep)
            .min_by_key(|&index| (items[index].get(APPROVED_AT).to_owned(), index))
            .expect("上限を超えたので、ほかの承認がある");
        items.remove(oldest);
        if oldest < keep {
            keep -= 1;
        }
    }
    while repos.len() > MAX_REPOS {
        let newest = |items: &[Approval]| {
            items
                .iter()
                .map(|item| item.get(APPROVED_AT).to_owned())
                .max()
        };
        let oldest = (0..repos.len())
            .filter(|&index| repos[index].0 != key)
            .min_by_key(|&index| (newest(&repos[index].1), index))
            .expect("上限を超えたので、ほかの鍵がある");
        repos.remove(oldest);
    }
}

fn unix_now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()
        .and_then(|elapsed| i64::try_from(elapsed.as_secs()).ok())
        .unwrap_or(0)
}

/// `time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))`。
pub fn timestamp(seconds: i64) -> String {
    let (days, rest) = (seconds.div_euclid(86_400), seconds.rem_euclid(86_400));
    // 1970-01-01 からの日数を、3 月始まりの 400 年の周期で年月日へ直す。
    let shifted = days + 719_468;
    let era = shifted.div_euclid(146_097);
    let day_of_era = shifted.rem_euclid(146_097);
    let year_of_era =
        (day_of_era - day_of_era / 1_460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let shifted_month = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * shifted_month + 2) / 5 + 1;
    let month = if shifted_month < 10 {
        shifted_month + 3
    } else {
        shifted_month - 9
    };
    let year = year_of_era + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rest / 3_600,
        rest / 60 % 60,
        rest % 60
    )
}

/// 文の前置き付きの失敗(`secret_set.rs` が使う)。
pub fn failed_with_code(prefix: &str, code: i32) -> Stop {
    Stop::failure(joined(&[prefix.as_bytes(), format!("{code})").as_bytes()]))
}
