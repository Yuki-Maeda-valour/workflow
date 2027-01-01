"""比較の段を続けて流す部品(stages.py)の検査。"""
import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stages  # noqa: E402


class StagesTests(unittest.TestCase):
    def go(self, steps, calls):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            values = [steps.run(name, call, default=-1) for name, call in calls]
        return values, out.getvalue(), err.getvalue()

    @staticmethod
    def broken(error):
        def call():
            raise error
        return call

    def test_every_stage_runs_and_any_failure_is_fatal(self):
        kinds = (AssertionError("a"), ValueError("v"), OSError("o"), RuntimeError("r"), subprocess.CalledProcessError(1, "c"),
                 subprocess.TimeoutExpired("t", 1), TypeError("型"))
        for error in kinds:
            with self.subTest(error=error):
                steps = stages.Stages("X")
                values, out, err = self.go(steps, [("一", lambda: 1), ("二", self.broken(error)), ("三", lambda: 3)])
                self.assertEqual(values, [1, -1, 3])
                self.assertIn("X: 段 三: 終わり", out)
                self.assertIn("X: 不合格(段 二", err)
                with self.assertRaisesRegex(AssertionError, "落ちた段 1 個: 二"):
                    steps.finish()

    def test_the_first_error_is_raised_again_without_an_error_type(self):
        first = subprocess.TimeoutExpired("t", 1)
        steps = stages.Stages("X", None)
        self.go(steps, [("一", self.broken(first)), ("二", self.broken(ValueError("v")))])
        with self.assertRaises(subprocess.TimeoutExpired) as caught, contextlib.redirect_stderr(io.StringIO()) as err:
            steps.finish()
        self.assertIs(caught.exception, first)
        self.assertIn("落ちた段 2 個: 一・二", err.getvalue())

    def test_no_failure_passes(self):
        steps = stages.Stages("X")
        self.go(steps, [("一", lambda: None)])
        steps.finish()

    def test_a_stop_is_not_kept(self):
        for error in (KeyboardInterrupt(), SystemExit(143)):
            with self.subTest(error=error), self.assertRaises(type(error)):
                self.go(stages.Stages("X"), [("一", self.broken(error)), ("二", lambda: self.fail("続けた"))])


if __name__ == "__main__":
    unittest.main()
