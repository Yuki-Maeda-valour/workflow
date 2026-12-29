"""support_git.py と、テストの準備の git が、commit の後に手入れを起こさないことを確かめる(#600)。

準備の git は、直した準備を使うテストを 1 つずつ流して確かめる。テストのクラスは、このファイルの名前空間に置かない
(discover が二重に集めるため)。
"""
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

try:
    import support_git
except ModuleNotFoundError as error:
    if error.name != 'support_git':
        raise
    from scripts import support_git

SCRIPTS = Path(__file__).resolve().parent
PREPARATIONS = (
    ('test_loop_startup.py', 'StartupTests', 'test_special_and_oversized_pointers_stop'),
    ('test_loop_state.py', 'LoopStateTest', 'test_self_commit_and_only_matching_remote_tracking_ref_are_allowed'),
    ('test_loop_permission.py', 'LoopPermissionSymlinkTest', 'test_h27_stdin_hook_and_real_git_checkout'),
    ('test_loop_permission.py', 'LoopPermissionSymlinkTest',
     'test_h24_real_git_positive_control_and_hook_denial_do_not_create_patch'),
    ('test_loop_permission.py', 'LoopPermissionSymlinkTest', 'test_h35_deleted_pathspec_is_one_indexed_normal_file_only'),
    ('test_loop_permission_tree.py', 'TreePermissionTest', 'test_names_are_compared_without_case'),
    # push の受け側(-c の指定が届かない)も含む。
    ('test_integrate_guard.py', 'MergeTest', 'test_01_up_to_date'),
    ('test_publish_guard.py', 'PublishGuardTest',
     'test_real_git_markers_have_positive_and_safe_negative_controls'),
)


def load(file):
    spec = importlib.util.spec_from_file_location('support_git_' + file[:-len('.py')], SCRIPTS / file)
    module = importlib.util.module_from_spec(spec)
    # dotted の形で流しても、読み込む先の import support_* が通るようにする。
    with mock.patch.object(sys, 'path', [*sys.path, str(SCRIPTS)]):
        spec.loader.exec_module(module)
    return module


class PreparationTests(unittest.TestCase):
    def run_one(self, case):
        """1 件だけ流す。スキップと 0 件は合格にしない。"""
        output = io.StringIO()
        result = unittest.TextTestRunner(stream=output).run(unittest.TestSuite([case]))
        self.assertEqual((1, []), (result.testsRun, result.skipped), output.getvalue())
        self.assertTrue(result.wasSuccessful(), output.getvalue())

    def test_preparations_never_start_maintenance(self):
        for file, name, method in PREPARATIONS:
            with self.subTest(file=file, method=method):
                case = getattr(load(file), name)(method)
                support_git.assert_quiet(self, lambda: self.run_one(case))

    def test_loop_state_has_the_same_options(self):
        self.assertEqual(support_git.QUIET, load('test_loop_state.py').QUIET)


class RecordTests(unittest.TestCase):
    """記録と 3 つの確かめが、外れを見つけること。"""

    def commit(self, *options, count=1):
        with tempfile.TemporaryDirectory() as folder:
            support_git.git('init', '-q', cwd=folder)
            for _ in range(count):
                subprocess.run(['git', *options, '-c', 'maintenance.autoDetach=false', '-c', 'user.name=t',
                                '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'x'],
                               cwd=folder, check=True, stdin=subprocess.DEVNULL)

    def test_a_quiet_commit_passes_and_the_environment_is_restored(self):
        before = dict(os.environ)
        seen = support_git.observe(lambda: self.commit(*support_git.QUIET, count=2))
        self.assertEqual((2, 0), seen[:2])
        self.assertGreater(seen.control, 0)
        self.assertEqual(before, dict(os.environ))

    def test_a_commit_without_the_options_is_found(self):
        with self.assertRaisesRegex(AssertionError, '手入れを起動した'):
            support_git.assert_quiet(self, self.commit)

    def test_no_commit_is_not_a_pass(self):
        with self.assertRaisesRegex(AssertionError, '記録に無い'):
            support_git.assert_quiet(self, lambda: None)

    def test_an_environment_that_hides_a_missing_option_is_not_a_pass(self):
        hidden = {**os.environ, 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'maintenance.auto', 'GIT_CONFIG_VALUE_0': 'false'}
        with self.assertRaisesRegex(AssertionError, '対照'):
            support_git.assert_quiet(self, lambda: self.commit(*support_git.QUIET),
                                     lambda _: {**hidden, 'PATH': os.environ['PATH']})


if __name__ == '__main__':
    unittest.main()
