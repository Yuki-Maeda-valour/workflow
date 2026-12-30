//! 旧版の呼出履歴の定型(起動と表示は R4U・R4N の部品を使い、段の表だけをここに持つ)。
//! - `File` 欄は固定名 `implementer-choice.py`(2026-11-11 17:58・21:35 の決定)。行番号とソースの行は旧版の値。
//! - 旧版の `main` は、ほとんどの例外を捕まえて 1 行と終了 20 にする。捕まえないのは、`PYTHONOPTIMIZE` が 2 以上の
//!   `AttributeError`・`KeyboardInterrupt`(比べるのは最初の行と最後の行だけ)・理由の 1 行を書けなかった `OSError`
//!   (標準エラーが壊れているので、呼出履歴も読めない)だけである。

/// 呼出履歴の 1 フレーム。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Frame {
    pub file: &'static str,
    pub line: u32,
    pub name: &'static str,
    pub source: &'static str,
}

const LEGACY: &str = "implementer-choice.py";

pub const MODULE: Frame = Frame {
    file: LEGACY,
    line: 820,
    name: "<module>",
    source: "sys.exit(main())",
};
const MAIN_PARSE: Frame = Frame {
    file: LEGACY,
    line: 804,
    name: "main",
    source: "a = build_parser().parse_args(argv)",
};
const BUILD_PARSER: Frame = Frame {
    file: LEGACY,
    line: 782,
    name: "build_parser",
    source: "parser = Parser(prog=\"implementer-choice.py\", description=__doc__.split(\"\\n\\n\")[0],",
};
pub const MAIN_FAILURE: Frame = Frame {
    file: LEGACY,
    line: 811,
    name: "main",
    source: "print(f\"ERROR [implementer-choice] {one_line(exc.message)}\", file=sys.stderr)",
};

/// 例外の行の種類と str。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Exception {
    pub type_name: &'static str,
    pub value: String,
}

impl Exception {
    /// OS エラー。種類はこの実行物の OS の番号で errno から選ぶ。
    pub fn os(errno: i32, strerror: &str, filename: Option<&[u8]>) -> Self {
        Self {
            type_name: super::oserror::exception_type(errno),
            value: super::oserror::os_error_text(errno, strerror, filename),
        }
    }

    /// SIGINT による中断。
    pub fn keyboard_interrupt() -> Self {
        Self {
            type_name: "KeyboardInterrupt",
            value: String::new(),
        }
    }
}

/// 1 段の呼出履歴。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Traceback {
    pub frames: Vec<Frame>,
    pub exception: Exception,
}

/// 捕まえない例外(前の例外から順に並べる。最後が投げた例外)。
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Raised(pub Vec<Traceback>);

impl Raised {
    pub fn new(frames: &[Frame], exception: Exception) -> Self {
        Self(vec![Traceback {
            frames: frames.to_vec(),
            exception,
        }])
    }

    /// `__doc__` が無いときの、`build_parser` の `AttributeError`。
    pub fn no_doc() -> Self {
        Self::new(
            &[MODULE, MAIN_PARSE, BUILD_PARSER],
            Exception {
                type_name: "AttributeError",
                value: "'NoneType' object has no attribute 'split'".to_owned(),
            },
        )
    }

    /// 最後の例外が KeyboardInterrupt か(終了で自分へ SIGINT を送るか)。
    pub fn is_interrupt(&self) -> bool {
        self.0
            .last()
            .is_some_and(|traceback| traceback.exception.type_name == "KeyboardInterrupt")
    }
}

/// 終了の書き出しの失敗に出る標準出力の repr。
pub const STDOUT_REPR: &str = "<_io.TextIOWrapper name='<stdout>' mode='w' encoding='utf-8'>";
