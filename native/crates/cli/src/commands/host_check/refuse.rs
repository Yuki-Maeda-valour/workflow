//! 旧版の `Unclear`(`Stop` の子。`host-check.py`:435)と、ほかの例外を区別する型。
//!
//! 旧版の `grants`(:2126-2135)と `workflow_hook_exemptions`(:1753)は、`Unclear` だけを捕まえる。`main` は
//! `Unclear` を `Stop` と同じに扱うので、そこまで上げる側は [`Refuse::into_exception`] で区別を落とす。
use super::frontmatter::Refusal;
use crate::commands::environment_guard::error::PyException;
use dev_workflow_core::loop_state::CodepointString;

/// 旧版の部品が止まった理由。
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Refuse {
    /// `raise Unclear(文)`。
    Unclear(CodepointString),
    /// ほかの例外(`Stop`・`RecursionError`・`KeyError` など)。
    Other(PyException),
}

impl Refuse {
    /// `Unclear(文)`。
    pub fn unclear(message: &str) -> Self {
        Self::Unclear(CodepointString::from(message))
    }

    /// `Unclear` を `Stop` にして、`main` が扱う例外へ戻す(理由の文は変えない)。戻す変換はこの 1 つだけにする。
    pub fn into_exception(self) -> PyException {
        match self {
            Self::Unclear(message) => PyException::with_cps("Stop", message),
            Self::Other(error) => error,
        }
    }

    /// 旧版の `type(exc).__name__`。
    pub fn type_name(&self) -> &str {
        match self {
            Self::Unclear(_) => "Unclear",
            Self::Other(error) => &error.type_name,
        }
    }

    /// 旧版の `str(exc)`。
    pub fn message(&self) -> &CodepointString {
        match self {
            Self::Unclear(message) => message,
            Self::Other(error) => &error.message,
        }
    }
}

impl From<PyException> for Refuse {
    fn from(error: PyException) -> Self {
        Self::Other(error)
    }
}

/// R4H-2 の部品の理由。`Unclear` の区別を残すために、`PyException` への変換(`Unclear` も `Stop` にする)を使わない。
impl From<Refusal> for Refuse {
    fn from(refusal: Refusal) -> Self {
        match refusal {
            Refusal::Unclear(_) | Refusal::UnclearKind(..) => Self::unclear(&refusal.message()),
            Refusal::Stop(_) => Self::Other(refusal.into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::runtime::caught_by_main;
    use super::*;

    #[test]
    fn unclear_is_kept_apart_until_it_becomes_a_stop() {
        let refuse = Refuse::unclear("理由");
        assert_eq!(refuse.type_name(), "Unclear");
        let error = refuse.into_exception();
        assert!(error.is_stop() && caught_by_main(&error));
        assert_eq!(error.message, CodepointString::from("理由"));
        // `Stop` は `Unclear` にならない。
        let refuse = Refuse::from(PyException::stop("理由"));
        assert_eq!(refuse.type_name(), "Stop");
        // R4H-2 の部品の理由も、区別を残す。
        for (refusal, name, message) in [
            (Refusal::Unclear("a"), "Unclear", "a"),
            (Refusal::UnclearKind("cli", "b"), "Unclear", "kind=cli: b"),
            (Refusal::Stop("c"), "Stop", "c"),
        ] {
            let refuse = Refuse::from(refusal);
            assert_eq!(refuse.type_name(), name);
            assert_eq!(*refuse.message(), CodepointString::from(message));
        }
        let deep = PyException::recursion("");
        assert_eq!(Refuse::from(deep.clone()).into_exception(), deep);
    }
}
