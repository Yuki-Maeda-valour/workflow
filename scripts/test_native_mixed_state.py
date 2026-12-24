"""D2(#542)の混在の検査: 配る Rust の実行ファイルが書いた環境の控えを、旧 guard が照合でき、逆も照合できる。

旧 guard のテスト(scripts/test_environment_guard.py)とは分ける。あちらの全メソッドは、S2E の比較器
(native/ci/check_s2e.py の TEST_MAPPING)が Rust の対応先と 1 件ずつ結び付けて数えるため。
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

SCRIPT = Path(__file__).resolve().parents[1] / 'plugins/dev-workflow/skills/ship-task/scripts/environment-guard.py'


@unittest.skipUnless(sys.platform.startswith('linux'), 'D2 の rust の経路(loop.sh)は Linux だけで動く')
class MixedEngineStateTests(unittest.TestCase):
    """D2(#542)の混在(同じ実行の中): Rust の environment-guard が書いた控えを、旧 guard(直接の形・3 つの SKILL.md と
    loop-permission.py と同じ固定の読み込み器・host-check.py)が照合でき、旧 guard が書いた控えを Rust が照合できる。
    リポジトリの配る実行ファイルを SHA256SUMS で照らしてからコピーして使う(手元で作った実行ファイルは使わない)。"""

    def setUp(self):
        import ast
        self.tmp = tempfile.TemporaryDirectory(prefix='mixed-engine-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(os.path.realpath(self.tmp.name))
        source = SCRIPT.parents[3]
        self.root = self.base / 'plugin'
        shutil.copytree(source, self.root, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
        relative = {'aarch64': 'linux-arm64', 'arm64': 'linux-arm64'}.get(os.uname().machine, 'linux-x86_64') + '/dev-workflow'
        bundle = source / 'bin/dev-workflow'
        sums = dict(reversed(line.split()) for line in (bundle / 'SHA256SUMS').read_text(encoding='ascii').splitlines())
        raw = (bundle / relative).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), sums[relative], '配る実行ファイルが SHA256SUMS と一致しない')
        self.product = self.base / 'product/dev-workflow'
        self.product.parent.mkdir()
        self.product.write_bytes(raw)
        self.product.chmod(0o755)
        loop = SCRIPT.with_name('loop.sh').read_text(encoding='utf-8')
        line = next(line for line in loop.splitlines() if line.startswith('ENVIRONMENT_LOADER = '))
        self.loader = ast.literal_eval(line.split(' = ', 1)[1])
        self.home = self.base / 'home'
        (self.home / '.claude').mkdir(parents=True)
        (self.home / '.claude/settings.json').write_text('{}\n', encoding='utf-8')
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / '.config'), GIT_CONFIG_NOSYSTEM='1')
        for name in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM', 'CLAUDE_CONFIG_DIR', 'ZDOTDIR', 'BASH_ENV', 'ENV',
                     'DEV_WORKFLOW_ENGINE'):
            self.env.pop(name, None)

    def launch(self, argv):
        return subprocess.run([str(part) for part in argv], cwd='/', env=self.env, capture_output=True, text=True, timeout=60)

    def rust(self, form, *args):
        return self.launch([self.product, form, *args])

    def legacy(self, *args):
        return self.launch([sys.executable, '-B', SCRIPT, *args])

    def through_loader(self, receipt, *args):
        return self.launch([sys.executable, '-I', '-B', '-c', self.loader, receipt['guard_sha256'], receipt['guard'], *args])

    def test_rust_state_is_checked_by_the_legacy_guard_and_legacy_state_by_rust(self):
        booted = self.rust('environment-guard', 'bootstrap', '--root', self.root, '--output', self.base / 'rust')
        self.assertEqual(booted.returncode, 0, booted.stderr)
        receipt = json.loads(booted.stdout)
        # U2: Rust の bootstrap が控える guard は、配布物の旧 environment-guard.py。
        self.assertEqual(receipt['guard_sha256'], hashlib.sha256(SCRIPT.read_bytes()).hexdigest())
        self.assertEqual(Path(receipt['guard']).read_bytes(), SCRIPT.read_bytes())
        state = ('--state', receipt['state'], '--expect-sha256', receipt['sha256'])
        for label, result in (('直接の形', self.legacy('verify', *state)),
                              ('固定の読み込み器', self.through_loader(receipt, 'verify', *state)),
                              ('host-check.py', self.launch([sys.executable, '-I', '-B', SCRIPT.with_name('host-check.py'),
                                                          'component-policy', *state]))):
            with self.subTest(reader=label):
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # 旧 guard が書いた控えを、Rust の 2 つの形が照合できる。
        booted = self.legacy('bootstrap', '--root', self.root, '--output', self.base / 'legacy')
        self.assertEqual(booted.returncode, 0, booted.stderr)
        legacy_receipt = json.loads(booted.stdout)
        legacy_state = ('--state', legacy_receipt['state'], '--expect-sha256', legacy_receipt['sha256'])
        for form in ('environment-guard', 'environment-guard-held'):
            with self.subTest(form=form):
                result = self.rust(form, 'verify', *legacy_state)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))
        # 照合が効いていること: Rust が書いた控えのコピーを変えると、旧 guard の 2 つの形が止まる。
        copied = Path(receipt['plugin']) / 'skills/ship-task/scripts/loop-state.py'
        copied.write_bytes(copied.read_bytes() + b'\n# changed\n')
        self.assertEqual(self.legacy('verify', *state).returncode, 20)
        self.assertEqual(self.through_loader(receipt, 'verify', *state).returncode, 20)


if __name__ == '__main__':
    unittest.main()
