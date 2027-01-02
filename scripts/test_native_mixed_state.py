"""D2(#542)の混在の検査: 配る Rust の実行ファイルが書いた環境の控えを、旧 guard が照合でき、逆も照合できる。

GuardMixedTests は、#626 の混在: 作業の途中で implement-guard・diff-snapshot の旧版と Rust を切り替えても、記録と確認の値が使える。

旧 guard のテスト(scripts/test_environment_guard.py)とは分ける。あちらの全メソッドは、S2E の比較器
(native/ci/check_s2e.py の TEST_MAPPING)が Rust の対応先と 1 件ずつ結び付けて数えるため。
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import support_git

sys.dont_write_bytecode = True

DO_TASK = Path(__file__).resolve().parents[1] / 'plugins/dev-workflow/skills/do-task/scripts'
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


def distributed_binary():
    """この機械の、配る Linux の実行ファイル(SHA256SUMS で照らした物)。"""
    bundle = SCRIPT.parents[3] / 'bin/dev-workflow'
    relative = {'aarch64': 'linux-arm64', 'arm64': 'linux-arm64'}.get(os.uname().machine, 'linux-x86_64') + '/dev-workflow'
    sums = dict(reversed(line.split()) for line in (bundle / 'SHA256SUMS').read_text(encoding='ascii').splitlines())
    if hashlib.sha256((bundle / relative).read_bytes()).hexdigest() != sums[relative]:
        raise AssertionError('配る実行ファイルが SHA256SUMS と一致しない')
    return bundle / relative


@unittest.skipUnless(sys.platform.startswith('linux'), '旧版の 2 本は bash 4.0 以上と GNU の道具が要る')
class GuardMixedTests(unittest.TestCase):
    """#626: take の記録・事前検査の承認の値・機密指定の和集合の確認の値を、旧版と Rust のどちらが作っても、もう片方が使える。"""

    ENGINES = ('legacy', 'rust')

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='mixed-guard-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(os.path.realpath(temporary.name))
        # 記録の置き場は /tmp の下に作れないので、ホームの下に一時フォルダを作る。
        states = Path.home() / '.local/state/dev-workflow'
        states.mkdir(parents=True, exist_ok=True)
        state = tempfile.TemporaryDirectory(prefix='selftest-mixed-', dir=states)
        self.addCleanup(state.cleanup)
        self.state = Path(os.path.realpath(state.name))
        self.product = distributed_binary()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith('GIT_') and key != 'DEV_WORKFLOW_ENGINE'}
        self.env.update(HOME=str(self.base), XDG_STATE_HOME=str(self.state), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM='1', LC_ALL='C')
        self.repo = self.base / '作業 場所'
        self.repo.mkdir()
        self.task = self.repo / 'docs/t.md'
        self.task.parent.mkdir()
        self.body = '# t\n\n- [ ] 作業\n\n## 追加修正記録\n'
        self.task.write_text(self.body, encoding='utf-8')
        (self.repo / 'a.txt').write_text('one\n', encoding='utf-8')
        (self.repo / '.claude').mkdir()
        self.profile('private/*')
        self.git('init', '-q', '-b', 'main')
        self.git('add', '-A')
        self.git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'seed')

    def git(self, *args):
        return subprocess.run(['git', *support_git.QUIET, *args], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True, timeout=60).stdout.strip()

    def profile(self, *patterns):
        (self.repo / '.claude/project-profile.yml').write_text(
            'secret_paths:\n' + ''.join(f'  - {pattern}\n' for pattern in patterns), encoding='utf-8')

    def run_engine(self, engine, name, *args, code=0):
        head = ['bash', str(DO_TASK / f'{name}.sh')] if engine == 'legacy' else [str(self.product), name]
        result = subprocess.run([*head, *map(str, args)], cwd='/', env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(code, result.returncode, (engine, name, args, result.stdout, result.stderr))
        return result

    def pending(self):
        """旧版の pending-implementation.py が見つけた、保護の記録の名前。終了値 10 が「候補がある」。"""
        result = subprocess.run([sys.executable, '-B', str(DO_TASK / 'pending-implementation.py'), 'scan', '--cwd', str(self.repo)],
                                cwd='/', env=self.env, capture_output=True, text=True, timeout=60)
        found = json.loads(result.stdout)
        self.assertEqual((10 if found['candidates'] else 0, True), (result.returncode, found['complete']), result.stdout)
        return found['candidates']

    def test_each_engine_uses_the_record_of_the_other(self):
        for writer, reader in (('legacy', 'rust'), ('rust', 'legacy')):
            with self.subTest(writer=writer, reader=reader):
                taken = self.run_engine(writer, 'implement-guard', 'take', '--cwd', self.repo, '--task-md', 'docs/t.md')
                fields = dict(line.split('=', 1) for line in taken.stdout.splitlines())
                self.assertEqual('yes', fields['OWNER_MARK'])
                record = ('--cwd', self.repo, '--state', fields['STATE_DIR'], '--manifest-sha256', fields['MANIFEST_SHA256'],
                          '--snapshot-sha256', fields['SNAPSHOT_SHA256'])

                def same(command, *args, code=0):
                    """作った側と、もう片方の、終了値・標準出力・標準エラーが同じ。"""
                    results = [self.run_engine(engine, 'implement-guard', command, *record, *args, code=code)
                               for engine in (writer, reader)]
                    self.assertEqual(*((item.stdout, item.stderr) for item in results))
                    return results[1].stdout

                # 所属の印: 旧版の探索が、どちらの記録も同じ形の候補として読む。
                candidates = self.pending()
                self.assertEqual(1, len(candidates), candidates)
                self.assertIn(os.fsencode(os.path.basename(fields['STATE_DIR'])).hex(), json.dumps(candidates))
                self.assertEqual('CONFIG=same\nGIT_SKIPPED=no\n', same('config-check'))
                self.assertIn('RESULT=normal\n', same('compare', '--run-rc', '0'))
                self.assertIn('TASKMD=same\n', same('taskmd-diff'))
                self.task.write_text(self.body.replace('[ ]', '[x]') + '足した行\n', encoding='utf-8')
                self.assertIn('RESULT=takeover\n', same('compare', '--run-rc', '1', code=31))
                same('taskmd-diff', code=34)
                restored = self.run_engine(reader, 'implement-guard', 'restore-taskmd', *record)
                self.assertIn('RESTORED=yes\n', restored.stdout)
                self.assertEqual(self.body, self.task.read_text(encoding='utf-8'))
                # 値が違えば、どちらも使わない。
                wrong = [*record[:-1], '0' * 64]
                for engine in self.ENGINES:
                    self.run_engine(engine, 'implement-guard', 'taskmd-diff', *wrong, code=33)
                self.run_engine(reader, 'implement-guard', 'cleanup', '--state', fields['STATE_DIR'])
                self.assertEqual([], self.pending())
                self.assertEqual([], list((self.state / 'dev-workflow').iterdir()))

    def test_accept_digest_and_profile_union_digest_are_shared(self):
        # 機密指定の和集合の確認の値: 呼び出し側が作った 1 つの値を、どちらの差分の写しも受ける。違う値では止まる。
        old = self.git('rev-parse', 'HEAD')
        self.profile('later/*')
        union = subprocess.run([sys.executable, '-B', str(DO_TASK / 'secret-profiles.py'), '--cwd', str(self.repo), '--ref', old],
                               env=self.env, check=True, capture_output=True, timeout=60).stdout
        self.assertIn(b'private/*\0', union)
        self.assertIn(b'later/*\0', union)
        for path in ('private/k', 'later/k'):
            (self.repo / path).parent.mkdir()
            (self.repo / path).write_text('秘密の値\n', encoding='utf-8')
        self.assert_same_snapshot('--secret-profile-ref', old, '--secret-profile-union-sha256', hashlib.sha256(union).hexdigest())
        for engine in self.ENGINES:
            stopped = self.run_engine(engine, 'diff-snapshot', '--cwd', self.repo, '--base', 'HEAD', '--out', self.base / 'no.md',
                                      '--exclude-glob', '.env', '--secret-profile-ref', old,
                                      '--secret-profile-union-sha256', '0' * 64, code=20)
            self.assertIn('secret profile の和集合が開始時から変わった', stopped.stderr)
        # 承認の値: 片方の事前検査が出した値を、もう片方の事前検査と差分の写しが受ける。
        (self.repo / '.gitattributes').write_text('*.txt filter=x\n', encoding='utf-8')
        self.git('config', 'filter.x.clean', 'cat')
        digests = set()
        for engine in self.ENGINES:
            refused = self.run_engine(engine, 'diff-snapshot', '--cwd', self.repo, '--precheck', code=22)
            digests.update(re.findall(r'(?m)^承認ダイジェスト: ([0-9a-f]{64})$', refused.stderr))
        self.assertEqual(1, len(digests), digests)
        digest = digests.pop()
        outputs = [self.run_engine(engine, 'diff-snapshot', '--cwd', self.repo, '--precheck', '--accept', digest)
                   for engine in self.ENGINES]
        self.assertEqual(*((item.stdout, item.stderr) for item in outputs))
        self.assertIn('GIT_CONFIG_COUNT=', outputs[1].stdout)
        self.assert_same_snapshot('--accept', digest)
        self.git('config', 'filter.x.clean', 'cat -u')           # 承認した一覧が変われば、同じ値では通らない
        for engine in self.ENGINES:
            self.run_engine(engine, 'diff-snapshot', '--cwd', self.repo, '--precheck', '--accept', digest, code=22)

    def assert_same_snapshot(self, *options):
        """両版の差分の写しが、生成日時の行を除いて同じ。機密の中身は入らない。"""
        texts = []
        for engine in self.ENGINES:
            output = self.base / f'{engine}.md'
            self.run_engine(engine, 'diff-snapshot', '--cwd', self.repo, '--base', 'HEAD', '--out', output,
                            '--exclude-glob', '.env', '--exclude-glob', 'private/*', '--exclude-glob', 'later/*', *options)
            text, dated = re.subn(r'(?m)^- 生成日時: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d$', '', output.read_text(encoding='utf-8'))
            self.assertEqual(1, dated)
            self.assertNotIn('秘密の値', text)
            texts.append(text)
        self.assertEqual(*texts)

    def test_rust_snapshot_is_accepted_by_review_guard_with_the_legacy_precheck(self):
        # review-guard.py は、どの設定でも旧版の事前検査を呼ぶ。同じ作業の中で、Rust の差分の写しをレビュー入力に使える。
        guard = SCRIPT.with_name('review-guard.py')
        state, start, review = self.base / 'state', self.base / 'start', self.base / 'review.md'
        exclude = r'(^|/)[.]env($|[.])'

        def call(*args, code=0):
            result = subprocess.run([sys.executable, '-B', str(guard), *map(str, args), '--cwd', str(self.repo),
                                     '--exclude-ere', exclude], cwd='/', env=dict(self.env, DEV_WORKFLOW_ENGINE='rust'),
                                    capture_output=True, text=True, timeout=120)
            self.assertEqual(code, result.returncode, result.stdout + result.stderr)
            return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)

        begun = call('start', '--state', start, '--task-md', self.task)
        (self.repo / 'a.txt').write_text('two\n', encoding='utf-8')
        taken = call('take', '--state', state, '--task-md', self.task, '--start-state', start,
                     '--expect-start-sha256', begun['START_SHA256'])
        self.run_engine('rust', 'diff-snapshot', '--cwd', self.repo, '--base', 'HEAD', '--out', review, '--exclude', exclude)
        self.assertIn('+two\n', review.read_text(encoding='utf-8'))
        sealed = call('seal', '--state', state, '--expect-state-sha256', taken['STATE_SHA256'], '--review-input', review)
        call('verify', '--state', state, '--expect-state-sha256', sealed['STATE_SHA256'], '--review-input', review)
        review.write_text('変えた\n', encoding='utf-8')
        call('verify', '--state', state, '--expect-state-sha256', sealed['STATE_SHA256'], '--review-input', review, code=1)


if __name__ == '__main__':
    unittest.main()
