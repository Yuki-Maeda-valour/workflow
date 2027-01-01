//! 旧版の引数の表(1017〜1042 行)と、旧版が引数の値を使うときの読み方。解析の本体は `commands/environment_guard/subcommand_args.rs`。
use super::Cps;
use crate::commands::environment_guard::error::PyException;
use crate::commands::environment_guard::pyops::as_text;
use crate::commands::environment_guard::pystr::cps;
use crate::commands::environment_guard::pyvalue::{PyDict, PyValue};
use crate::commands::environment_guard::subcommand_args::{
    ArgEnv, ArgValue, Command, Default, Exit, NsValue, Opt, Parsed, Table, parse_args,
};

/// 旧版の docstring(`description=__doc__`)。
const DESCRIPTION: &str =
    "Merge the base branch into a reviewed work branch and verify what came in.

The caller keeps the reviewed commit D and the base commit B outside the work
tree.  This helper merges B into D without trusting the work tree, and compares
the work-versus-base diff of the reviewed state with the one after the merge.
When the integration changes what was reviewed, or when it conflicts, it stops
with `needs-review` so that a person or a reviewer decides.  URLs and Git
stderr are never copied to diagnostics.

Exit codes: 0 ok, 1 refused or failed, 2 usage, 3 needs-review (merge `merge`
only; the merge is left in progress), 4 secret-overlap.
";

/// 旧版の 6 コマンド(登録の順)。
pub const COMMANDS: [&str; 6] = [
    "merge",
    "stage-resolved",
    "commit",
    "check",
    "worktree",
    "exclude",
];

fn options(name: &str) -> Vec<Opt> {
    let required: &[&'static str] = match name {
        "merge" => &["--dir", "--branch", "--reviewed-sha", "--base", "--repo"],
        "check" => &["--dir", "--sha", "--reviewed-sha", "--base-sha"],
        "worktree" => &["--dir", "--branch", "--head"],
        "exclude" => &[
            "--dir",
            "--reviewed-sha",
            "--base-sha",
            "--previous",
            "--expect-previous-sha256",
        ],
        _ => &[
            "--dir",
            "--branch",
            "--reviewed-sha",
            "--base-sha",
            "--merge-result",
            "--expect-merge-result-sha256",
        ],
    };
    let mut list: Vec<Opt> = required
        .iter()
        .map(|flag| Opt::store(flag).required())
        .collect();
    if name == "merge" {
        list.push(Opt::store("--config-digest"));
    }
    if name == "worktree" {
        list.push(Opt::store("--baseline"));
        list.push(Opt::store("--expect-baseline-sha256"));
    }
    if name != "exclude" {
        list.push(Opt::append("--exclude-ere").required());
    }
    if name == "worktree" {
        list.push(Opt::append("--allow-path").default(Default::EmptyList));
    }
    list
}

/// `build_parser()`。`docstrings` は、旧版の docstring が残る起動か(`PYTHONOPTIMIZE` が 2 以上なら消える)。
fn table(docstrings: bool) -> Table {
    Table {
        prog: "integrate-guard.py",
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

/// 解析した引数。名前は旧版の `args.<名前>`。値は文字列か、`--x=--` の空の一覧。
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

    /// `parser.error("--baseline と …")`(1052 行)。片方だけでなければ `None`。
    pub(crate) fn half_baseline(&self, env: &ArgEnv) -> Option<Exit> {
        let given = self.given("baseline") == self.given("expect_baseline_sha256");
        if self.command() != "worktree" || given {
            return None;
        }
        // 引数なしの誤りは、最上位の使い方の行と誤りの行を出す。使い方の行だけを使う。
        let mut exit = parse_args(&table(true), &[], env).expect_err("コマンドは必須");
        let line =
            "integrate-guard.py: error: --baseline と --expect-baseline-sha256 は一緒に渡す\n";
        exit.outputs.last_mut().expect("誤りの行").1 = cps(line);
        Some(exit)
    }

    pub fn command(&self) -> &'static str {
        self.0.command
    }

    /// `vars(args)`(`handler` を除く)。
    pub fn to_dict(&self) -> PyDict {
        self.0.to_dict()
    }

    /// `args.<name> is not None`。
    pub fn given(&self, name: &str) -> bool {
        !matches!(self.0.get(name), None | Some(NsValue::None))
    }

    /// `args.<name>`(`append` でない引数)。
    pub fn value(&self, name: &str) -> PyValue {
        match self.0.get(name) {
            Some(NsValue::One(value)) => value_of(value),
            _ => PyValue::None,
        }
    }

    /// `append` の引数の値。
    pub fn values(&self, name: &str) -> Vec<PyValue> {
        match self.0.get(name) {
            Some(NsValue::Many(items)) => items.iter().map(value_of).collect(),
            _ => Vec::new(),
        }
    }

    /// 旧 `re` の `fullmatch` に渡す値。文字列でなければ `TypeError`(`main` は捕まえない)。
    pub fn pattern_text(&self, name: &str) -> Result<Cps, PyException> {
        as_text(&self.value(name))
            .map(<[u32]>::to_vec)
            .ok_or_else(|| PyException::type_error("expected string or bytes-like object"))
    }

    /// 旧 `os.path` の関数に渡す値。文字列でなければ `TypeError`。
    pub fn path_text(&self, name: &str) -> Result<Cps, PyException> {
        as_text(&self.value(name))
            .map(<[u32]>::to_vec)
            .ok_or_else(|| {
                PyException::type_error("expected str, bytes or os.PathLike object, not list")
            })
    }
}

#[cfg(test)]
mod tests {
    use super::super::testing::ARG_ENV;
    use super::*;
    use crate::commands::environment_guard::pystr::to_string;

    fn parse(args: &[&str]) -> Result<Args, String> {
        let args: Vec<Cps> = args.iter().map(|arg| cps(arg)).collect();
        Args::parse(&args, &ARG_ENV, true).map_err(|exit| shown(&exit))
    }

    fn shown(exit: &Exit) -> String {
        exit.outputs
            .iter()
            .map(|(_, text)| to_string(text))
            .collect()
    }

    /// 必須の引数を全部付けた行と、要る名前の並び。
    const LINES: [(&str, &str); 6] = [
        (
            "merge",
            "--dir, --branch, --reviewed-sha, --base, --repo, --exclude-ere",
        ),
        (
            "stage-resolved",
            "--dir, --branch, --reviewed-sha, --base-sha, --merge-result, --expect-merge-result-sha256, --exclude-ere",
        ),
        (
            "commit",
            "--dir, --branch, --reviewed-sha, --base-sha, --merge-result, --expect-merge-result-sha256, --exclude-ere",
        ),
        (
            "check",
            "--dir, --sha, --reviewed-sha, --base-sha, --exclude-ere",
        ),
        ("worktree", "--dir, --branch, --head, --exclude-ere"),
        (
            "exclude",
            "--dir, --reviewed-sha, --base-sha, --previous, --expect-previous-sha256",
        ),
    ];

    #[test]
    fn every_command_requires_the_legacy_options() {
        assert_eq!(LINES.map(|(name, _)| name), COMMANDS);
        for (name, required) in LINES {
            let error = parse(&[name]).unwrap_err();
            let tail = format!("the following arguments are required: {required}\n");
            assert!(error.ends_with(&tail), "{error}");
            let mut line = vec![name];
            for flag in required.split(", ") {
                line.extend([flag, "v"]);
            }
            let args = parse(&line).unwrap();
            assert_eq!(args.command(), name);
            for flag in required.split(", ").filter(|flag| *flag != "--exclude-ere") {
                let dest = flag[2..].replace('-', "_");
                let value = args.path_text(&dest).unwrap();
                assert_eq!(value, cps("v"), "{name} {flag}");
            }
        }
    }

    #[test]
    fn repeated_and_empty_values_keep_their_order() {
        let line = ["worktree", "--dir=d", "--branch", "b", "--head", "h"];
        let tail = ["--exclude-ere", "b", "--exclude-ere=", "--exclude-ere=--"];
        let args = parse(&[&line[..], &tail].concat()).unwrap();
        let values = args.values("exclude_ere");
        let texts: Vec<_> = values.iter().map(as_text).collect();
        assert_eq!(texts, [Some(&cps("b")[..]), Some(&[]), None]);
        assert!(args.values("allow_path").is_empty());
        assert!(!args.given("baseline"));
        assert!(args.half_baseline(&ARG_ENV).is_none());
        let half = parse(&[&line[..], &tail, &["--baseline", ""]].concat()).unwrap();
        let exit = half.half_baseline(&ARG_ENV).unwrap();
        assert_eq!(exit.code, 2);
        assert_eq!(
            shown(&exit),
            "usage: integrate-guard.py [-h]\n                          {merge,stage-resolved,commit,check,worktree,exclude}\n                          ...\nintegrate-guard.py: error: --baseline と --expect-baseline-sha256 は一緒に渡す\n"
        );
    }

    #[test]
    fn the_description_disappears_without_docstrings() {
        assert!(table(true).description.is_some());
        assert!(table(false).description.is_none());
    }
}
