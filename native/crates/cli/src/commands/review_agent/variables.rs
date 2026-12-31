//! スクリプトの変数と、bash が子へ渡す環境を作り直した行。
//!
//! bash は、受け継いだ名前の変数が変わった後の、最初のコマンド置換か子の起動で、子へ渡す環境を作り直す。`LINENO` を受け継いだ
//! とき、子には、その行が見える。共用の部品(`log_place`・`runner`)は、旧版の置換や起動の行を知らせないので、
//! そこで代入する名前から、作り直す行を決める。
use super::childenv::ScriptValues;
use super::sites;

/// 引数のほかの、スクリプトの変数(`PHYS_PWD`・`LOG_DIR` など。その時点の値)。
#[derive(Clone, Debug, Default)]
pub struct Variables {
    values: ScriptValues,
    /// 受け継いだ名前。
    inherited: Vec<Vec<u8>>,
    /// 環境を最後に作り直した行。
    line: u32,
    /// 次の `$(pwd -P)` の行(ログの置き場)。
    place_line: u32,
    /// 走らせた子が、時間を計る道具(道 1)か、ランナーそのもの(道 2)か。起動の前は無し。
    running: Option<Road>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Road {
    Tool,
    Direct,
}

impl Variables {
    pub fn new(inherited: Vec<Vec<u8>>) -> Self {
        Self {
            inherited,
            place_line: sites::PIN_BASE_PWD.line,
            ..Self::default()
        }
    }

    pub fn set(&mut self, name: &'static str, value: &[u8]) {
        match name {
            "PIN_LABEL" => self.place_line = sites::PIN_BASE_PWD.line,
            "pd_seg" => self.place_line = sites::PIN_SEG_PWD.line,
            // `open_log`(655 行)。`set -o noclobber` と、開いた後の `LOG_FILE`。
            "ol_path" => {
                self.place_line = sites::PWD_BACK.line;
                self.touch("LOG_FILE");
                self.touch("SHELLOPTS");
            }
            // `run_timeout`(475 行)。
            "rt_secs" => self.running = None,
            "rt_pid" => {
                self.touch("SHELLOPTS");
                self.rebuild(sites::RUN_DIRECT.line);
                self.touch("SHELLOPTS");
                self.running = Some(Road::Direct);
            }
            "CHILD_PID" if !value.is_empty() && self.running.is_none() => {
                self.rebuild(sites::RUN_TOOL.line);
                self.running = Some(Road::Tool);
            }
            // 道 1 は、失敗したときだけ代入する(489 行)。
            "rt_rc" if value == b"0" && self.running == Some(Road::Tool) => return,
            _ => {}
        }
        self.values.set(name, value);
        match name {
            // `mkdir -- "$pd_seg"` を起動したときだけ。
            "pd_child" if self.changed() && is_missing(value) => {
                self.rebuild(sites::PIN_MKDIR.line)
            }
            // `kill_tree` の 1 つ目の `pkill`。
            "kt_pid" => self.rebuild(sites::KILL_CHILDREN_LINE),
            _ => {}
        }
    }

    /// 値を持たない名前への代入。
    pub fn touch(&mut self, name: &'static str) {
        if !self.values.touched.contains(&name) {
            self.values.touched.push(name);
        }
    }

    /// 旧版が、ここで配列にした名前。
    pub fn make_array(&mut self, name: &'static str) {
        self.values.make_array(name);
    }

    pub fn get(&self, name: &str) -> Option<&[u8]> {
        self.values.get(name)
    }

    pub fn script_values(&self) -> &ScriptValues {
        &self.values
    }

    /// 受け継いだ名前か。
    pub fn is_inherited(&self, name: &str) -> bool {
        self.inherited
            .iter()
            .any(|n| n.as_slice() == name.as_bytes())
    }

    /// 受け継いだ名前の変数が、環境を作り直した後に変わったか。
    pub fn changed(&self) -> bool {
        self.values
            .touched
            .iter()
            .any(|name| self.is_inherited(name))
    }

    /// コマンド置換か、前面の子の起動の行。変わっていれば作り直す。
    pub fn rebuild(&mut self, line: u32) {
        if self.changed() {
            self.line = line;
        }
        self.values.touched.clear();
    }

    /// 変わっていなくても作り直す行。
    pub fn renew(&mut self, line: u32) {
        self.line = line;
        self.values.touched.clear();
    }

    /// 環境を最後に作り直した行。
    pub fn line(&self) -> u32 {
        self.line
    }

    /// 次の `$(pwd -P)` の行。
    pub fn place_line(&self) -> u32 {
        self.place_line
    }
}

/// 在るとも、無いとも言えない(権限が無い)ときも、旧版は `mkdir` を起動する。
fn is_missing(path: &[u8]) -> bool {
    use std::os::unix::ffi::OsStrExt;
    std::fs::symlink_metadata(std::ffi::OsStr::from_bytes(path)).is_err()
}
