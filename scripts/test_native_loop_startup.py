"""R4L 比較器の自己検査のうち、本家 3.10.11・strace・プロセスの起動が要らない部分を、全回帰テストへつなぐ(#547)。

native/ci/test_loop_startup.py の `PureTests`(Stop の文の抜き出しと表・固定名への置き換え・そろえた単位への変換と `when=` の算出・
未実施の数え方・事例 0 件と欠けた事例で失敗すること)を流す。コピーによる自己検査(`CopyTests`)は、全回帰テストの容器が Ubuntu 22.04 の
Python 3.10.12 で strace も無いので、ここでは流さない(`native/ci/test_loop_startup.py` の手順と CI の `r4l` で流す)。R4G の `scripts/test_native_r4g.py` と同じ形。
"""
import importlib.util
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / 'native'
sys.path.insert(0, str(NATIVE / 'ci'))


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_COMPARATOR = _load(NATIVE / 'ci/test_loop_startup.py', 'native_loop_startup_comparator_tests')


class LoopStartupComparatorSelfTest(_COMPARATOR.PureTests):
    """比較器の自己検査(native/ci/test_loop_startup.py の PureTests と同じメソッド)。"""


def _code(text):
    """行コメント(前の空白を除いて // で始まる行。/// と //! を含む)を除いた本文。"""
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('//'))


class StartupRegistrationTests(unittest.TestCase):
    """起動前の登録は R4L の検査入口に 1 か所だけ。S2E と diff-snapshot の既存の検査とぶつからないことも確かめる。"""
    EXAMPLE = NATIVE / 'crates/cli/examples/loop_startup_contract.rs'
    PLATFORM = NATIVE / 'crates/platform/src/loop_startup.rs'
    MARKERS = ('.init_array', '__mod_init_func', 'link_section')

    def test_the_example_registers_exactly_once_and_does_not_use_the_s2e_macro(self):
        code = _code(self.EXAMPLE.read_text(encoding='utf-8'))
        for marker in ('.init_array', '__mod_init_func'):
            self.assertEqual(1, code.count(marker), marker)
        self.assertEqual(2, code.count('link_section'))  # Linux と Mac の 2 つの属性の行
        self.assertEqual(1, code.count('loop_startup::record_startup_sigpipe'))
        self.assertEqual(1, code.count('static RECORD_STARTUP_SIGPIPE'))
        self.assertNotIn('s2e_record_startup_state', code)
        self.assertNotIn('capture_inherited_sigpipe', code)

    def test_the_example_allows_unsafe_code_only_for_the_registration_static(self):
        text = self.EXAMPLE.read_text(encoding='utf-8')
        # 1 行目は `#![deny(unsafe_code)]`(example 全体は unsafe を許さない)。
        self.assertEqual('#![deny(unsafe_code)]', text.splitlines()[0])
        lines = [line.strip() for line in _code(text).splitlines() if line.strip()]
        # `#[allow(unsafe_code)]` は、コメントを除いて 1 回だけで、直後が `#[used]`、その後(属性の行をはさんで)の最初の項目が登録の `static`。
        self.assertEqual(1, lines.count('#[allow(unsafe_code)]'))
        at = lines.index('#[allow(unsafe_code)]')
        self.assertEqual('#[used]', lines[at + 1])
        rest = lines[at + 2:]
        attributes = 0
        while rest[attributes].startswith('#['):
            attributes += 1
        self.assertEqual(2, attributes)  # Linux と Mac の `cfg_attr`
        self.assertTrue(rest[attributes].startswith('static RECORD_STARTUP_SIGPIPE'), rest[attributes])
        # `unsafe` のブロック・関数・実装・トレイトは、example に無い(属性の中の `unsafe(link_section = …)` だけ)。
        code = _code(text)
        for form in ('unsafe {', 'unsafe fn', 'unsafe impl', 'unsafe trait', 'unsafe extern'):
            self.assertNotIn(form, code)
        self.assertEqual(2, code.count('unsafe('))  # 2 つの `cfg_attr` の中だけ
        # `unsafe_code` は、コメントを除いた本文にちょうど 2 回(1 行目の `deny` と登録の直前の `allow`)。`#[allow(dead_code, clippy::duplicate_mod, unsafe_code)]` のように、
        # 別の属性へ混ぜて `unsafe` を許す形で、1 行目の `allow` の確かめを抜けられないようにする。
        self.assertEqual(2, code.count('unsafe_code'))
        self.assertEqual(1, code.count('#![deny(unsafe_code)]'))
        self.assertEqual(1, code.count('#[allow(unsafe_code)]'))

    def test_the_loop_startup_module_has_no_unsafe_blocks_functions_or_impls(self):
        # 本体のモジュール(`native/crates/cli/src/commands/loop_startup/` の下のすべての `.rs`)は、コメントを除いた本文に `unsafe` のブロック・関数・実装を持たない
        # (`unsafe` は platform の中だけ)。`sources.rs` の文字列(旧版と標準ライブラリのソースの行)には、これらの形が出ない。
        files = sorted((NATIVE / 'crates/cli/src/commands/loop_startup').rglob('*.rs'))
        self.assertTrue(files)
        for path in files:
            code = _code(path.read_text(encoding='utf-8'))
            for form in ('unsafe {', 'unsafe fn', 'unsafe impl', 'unsafe trait', 'unsafe extern', 'unsafe_code'):
                self.assertNotIn(form, code, f'{path.relative_to(ROOT)}: {form}')

    def test_only_the_example_names_the_hooks_variable(self):
        # 検査専用の差し込みの環境変数(`DEV_WORKFLOW_R4L_TEST_HOOKS`)は、example だけが読む。本体のモジュール(`loop_startup/` の全部の `.rs`)にも、
        # platform にも、ほかの単位にも、コメントを除いた本文にその字面が無い(`std::env::var` と同じファイルにあるときだけ落ちる形にしない)。
        owners = []
        for path in sorted((NATIVE / 'crates').rglob('*.rs')):
            if 'R4L_TEST_HOOKS' in _code(path.read_text(encoding='utf-8')):
                owners.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(['native/crates/cli/examples/loop_startup_contract.rs'], owners)
        for path in sorted((NATIVE / 'crates/cli/src/commands/loop_startup').rglob('*.rs')):
            self.assertNotIn('R4L_TEST_HOOKS', _code(path.read_text(encoding='utf-8')), path.name)

    def test_the_platform_and_the_command_sources_do_not_register_or_reference_it(self):
        platform = _code(self.PLATFORM.read_text(encoding='utf-8'))
        for marker in self.MARKERS:
            self.assertNotIn(marker, platform)
        self.assertNotIn('capture_inherited_sigpipe', platform)
        owners = []
        for path in sorted((NATIVE / 'crates').rglob('*.rs')):
            relative = path.relative_to(ROOT).as_posix()
            if 'record_startup_sigpipe' in _code(path.read_text(encoding='utf-8')):
                owners.append(relative)
        self.assertEqual(['native/crates/cli/examples/loop_startup_contract.rs',
                          'native/crates/platform/src/loop_startup.rs'], owners)

    def test_the_existing_s2e_and_loader_initializer_checks_pass(self):
        """S2E の配置の検査と、diff-snapshot の起動前の印の検査(LoaderInitializer)が、R4L を足しても通る。"""
        suites = []
        s2e = _load(ROOT / 'scripts/test_native_s2e.py', 'native_s2e_for_r4l_check')
        suites.append(unittest.defaultTestLoader.loadTestsFromModule(s2e))
        snapshot = _load(NATIVE / 'ci/test_diff_snapshot.py', 'diff_snapshot_for_r4l_check')
        suites.append(unittest.defaultTestLoader.loadTestsFromTestCase(snapshot.LoaderInitializer))
        result = unittest.TestResult()
        unittest.TestSuite(suites).run(result)
        self.assertGreater(result.testsRun, 0)
        problems = [f'{test}: {trace}' for test, trace in result.failures + result.errors]
        self.assertEqual([], problems)


if __name__ == '__main__':
    unittest.main()
