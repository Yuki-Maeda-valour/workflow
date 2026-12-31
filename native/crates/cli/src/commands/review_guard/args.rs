//! 旧版の引数の表(1379〜1428 行)と、旧版が引数の値を使うときの読み方。解析の本体は `commands/environment_guard/subcommand_args.rs`。
use super::Cps;
use super::paths::path_of;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pypath::PyPath;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::subcommand_args::{
    ArgEnv, ArgValue, Command, Default, Exit, NsValue, Opt, Parsed, Table, parse_args,
};
use dev_workflow_core::loop_state::CodepointString;

/// 旧版の docstring(`description=__doc__`)。
const DESCRIPTION: &str = "レビュー・検証結果・最終 task・commit の集合を照合する保護器。

start → take → snapshot 生成 → seal → run-checks / review → attest → finalize → verify。
実装、文書、未承認保留を別 phase とし、外部本文の正本には caller の fresh な控えを使う。
state と直接結果の sha256 は検証担当がセッションに保持する。同一 UID の完全隔離ではない。
詳細な呼出契約は do-task/references/review-protocol.md。
";

/// 旧版の 8 コマンド(登録の順)。
pub const COMMANDS: [&str; 8] = [
    "start",
    "take",
    "seal",
    "verify",
    "run-checks",
    "attest",
    "finalize",
    "pr-evidence",
];

fn options(name: &str) -> Vec<Opt> {
    let mut o = vec![
        Opt::store("--cwd").required(),
        Opt::store("--state").required(),
        Opt::append("--exclude-ere").required(),
        Opt::store("--accept"),
        Opt::store("--task-body"),
        Opt::store("--expect-task-body-sha256"),
        Opt::store("--task-id"),
        Opt::store("--task-dir"),
        Opt::store("--task-root"),
    ];
    if matches!(name, "start" | "take") {
        o.push(Opt::store("--task-md"));
        o.push(Opt::append("--quality-path").default(Default::EmptyList));
    } else {
        o.push(Opt::store("--expect-state-sha256").required());
    }
    if name == "take" {
        o.push(Opt::store("--start-state").required());
        o.push(Opt::store("--expect-start-sha256").required());
        o.push(
            Opt::store("--phase")
                .choices(&["implementation", "doc", "hold"])
                .default(Default::Str("implementation")),
        );
        o.push(Opt::append("--reviewer").default(Default::EmptyList));
    }
    if name == "seal" {
        o.push(Opt::append("--review-input").required());
    }
    if matches!(
        name,
        "verify" | "run-checks" | "attest" | "finalize" | "pr-evidence"
    ) {
        let mode = if name == "pr-evidence" {
            "commit"
        } else {
            "pre-stage"
        };
        o.extend([
            Opt::append("--review-input"),
            Opt::store("--task-transition").choices(&["complete", "pending"]),
            Opt::store("--expected-task"),
            Opt::store("--expect-task-sha256"),
            Opt::store("--evidence"),
            Opt::store("--expect-evidence-sha256"),
            Opt::store("--mode")
                .choices(&["pre-stage", "stage", "commit"])
                .default(Default::Str(mode)),
        ]);
    }
    if name == "run-checks" {
        o.extend([
            Opt::store("--checks-file").required(),
            Opt::store("--expect-checks-sha256").required(),
            Opt::store("--timeout").int().default(Default::Int(600)),
        ]);
    }
    if name == "attest" {
        o.extend([
            Opt::store("--checks"),
            Opt::store("--expect-checks-sha256"),
            Opt::append("--review-result").default(Default::EmptyList),
            Opt::append("--expect-review-sha256").default(Default::EmptyList),
            Opt::store("--hold-reason"),
            Opt::store("--hold-next"),
        ]);
    }
    if name == "finalize" {
        o.push(
            Opt::store("--transition")
                .choices(&["complete", "pending"])
                .required(),
        );
    }
    if matches!(name, "run-checks" | "attest" | "finalize") {
        o.push(Opt::store("--out").required());
    }
    o
}

/// `parser()`。`docstrings` は、旧版の docstring が残る起動か(`PYTHONOPTIMIZE` が 2 以上なら消える)。
pub(crate) fn table(docstrings: bool) -> Table {
    Table {
        prog: "review-guard.py",
        description: docstrings.then_some(DESCRIPTION),
        commands: COMMANDS
            .iter()
            .map(|name| Command {
                name,
                options: options(name),
                remainder: None,
            })
            .collect(),
    }
}

/// 解析した引数。名前は旧版の `args.<名前>`。
#[derive(Clone, Debug)]
pub struct Args(Parsed);

fn value_of(value: &ArgValue) -> PyValue {
    match value {
        ArgValue::Str(value) => PyValue::Str(value.clone()),
        ArgValue::Int(value) => PyValue::Int(value.clone()),
        ArgValue::EmptyList => PyValue::List(Vec::new()),
    }
}

impl Args {
    pub(crate) fn parse(args: &[Cps], env: &ArgEnv, docstrings: bool) -> Result<Self, Exit> {
        parse_args(&table(docstrings), args, env).map(Self)
    }

    pub fn command(&self) -> &'static str {
        self.0.command
    }

    /// `vars(args)`。
    pub fn to_dict(&self) -> PyDict {
        self.0.to_dict()
    }

    /// `getattr(args, name, None)`(`append` でない引数)。
    pub fn value(&self, name: &str) -> PyValue {
        match self.0.get(name) {
            Some(NsValue::One(value)) => value_of(value),
            _ => PyValue::None,
        }
    }

    /// `append` の引数の値。指定なしは空。
    pub fn values(&self, name: &str) -> Vec<PyValue> {
        match self.0.get(name) {
            Some(NsValue::Many(items)) => items.iter().map(value_of).collect(),
            _ => Vec::new(),
        }
    }

    /// `if args.name:`。空文字と指定なしは偽。
    pub fn given(&self, name: &str) -> bool {
        self.value(name).truthy()
    }

    /// `Path(args.name)`。
    pub fn path(&self, name: &str) -> Result<PyPath, PyException> {
        path_of(&self.value(name))
    }

    /// `main` の `args.reviewer = ["reviewer"]`(1441〜1442 行)。
    pub(super) fn default_reviewer(&mut self) {
        if self.command() == "take" && self.values("reviewer").is_empty() {
            let value = ArgValue::Str(CodepointString::from("reviewer"));
            self.0.set("reviewer", NsValue::Many(vec![value]));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commands::environment_guard::pystr::{cps, to_string};

    fn parse(args: &[&str]) -> Result<Args, String> {
        let args: Vec<Cps> = args.iter().map(|arg| cps(arg)).collect();
        let env = ArgEnv {
            columns: None,
            terminal_columns: 80,
            max_str_digits: 4300,
        };
        Args::parse(&args, &env, true).map_err(|exit| {
            exit.outputs
                .iter()
                .map(|(_, text)| to_string(text))
                .collect()
        })
    }

    #[test]
    fn the_table_has_the_legacy_defaults_and_required_options() {
        let common = ["--cwd", "c", "--state", "s", "--exclude-ere", "x"];
        let take = [
            &["take"][..],
            &common,
            &["--start-state", "a", "--expect-start-sha256", "b"],
        ]
        .concat();
        let mut take = parse(&take).unwrap();
        assert_eq!(to_text(&take.value("phase")), "implementation");
        assert!(take.values("reviewer").is_empty() && !take.given("task_md"));
        take.default_reviewer();
        assert_eq!(to_text(&take.values("reviewer")[0]), "reviewer");
        for (name, mode) in [("verify", "pre-stage"), ("pr-evidence", "commit")] {
            let args = [&[name][..], &common, &["--expect-state-sha256", "h"]].concat();
            let args = parse(&args).unwrap();
            assert_eq!(to_text(&args.value("mode")), mode);
            assert!(args.0.get("task_md").is_none());
        }
        let error = parse(&["run-checks"]).unwrap_err();
        assert!(error.ends_with("required: --cwd, --state, --exclude-ere, --expect-state-sha256, --checks-file, --expect-checks-sha256, --out\n"), "{error}");
        assert_eq!(table(false).description, None);
        assert_eq!(
            table(true)
                .commands
                .iter()
                .map(|c| c.name)
                .collect::<Vec<_>>(),
            COMMANDS
        );
    }

    fn to_text(value: &PyValue) -> String {
        to_string(value.as_str().unwrap().as_codepoints())
    }
}
