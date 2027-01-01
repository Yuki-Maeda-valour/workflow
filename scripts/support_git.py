"""テストの共通の補助: テストの側の git の実行(#388)。

テストではない(名前を test_ で始めないので、discover は拾わない)。
discover の形(`python3 -m unittest discover -s scripts -p <ファイル>`)と run-tests.py では、
scripts/ が読み込みの起点になるので `import support_git` で読み込める。
dotted の形(`python3 -m unittest scripts.<名前>`)で流すファイルは、次のように読み込む
(test_check_process.py・test_review_guard.py の書き方):

    try:
        import support_git
    except ModuleNotFoundError as error:
        if error.name != 'support_git':
            raise
        from scripts import support_git

標準ライブラリだけを使い、ほかの共通の補助を読み込まない。
native/ci/ の比較器と自己検査も、このファイルを読み込む(#600)。
"""
import collections
import contextlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
from unittest import mock


# git が裏で動かす保守の処理(git maintenance・git gc の自動の実行)を止める。
# commit などの後に裏で詰め直しが続くと、試験の一時領域へ書き続け、混んだ機械でファイルを取り合って落ちる(#292)。
# autoDetach=false は、保守がそれでも始まったときに、裏で続けずに終えてから戻すため。
# 製品が中で流す git は変えない。リポジトリの設定ファイルにも書かない(-c で渡すだけ)。
# 例外は、テストが作る push の受け側のリポジトリだけ。-c が届かないので、receive.autogc=false を設定に書く(#600)。
QUIET = ('-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-c', 'maintenance.autoDetach=false')


class GitError(subprocess.CalledProcessError):
    """終了コードが 0 でない git。失敗の文に標準エラーを含める。"""

    def __str__(self):
        error = self.stderr
        if isinstance(error, bytes):
            error = error.decode('utf-8', 'replace')
        return super().__str__() + '\n標準エラー: ' + (error or '').rstrip()


def git(*args, cwd=None, env=None, check=True, text=True, binary='git', options=(), timeout=None,
        input=None, stdin=subprocess.DEVNULL):
    """[binary, *QUIET, *options, *args] を流し、標準出力と標準エラーを受け取った結果を返す。

    input を渡したときは stdin を使わない。check なら、終了コードが 0 でないときに GitError を出す。
    """
    feed = {'input': input} if input is not None else {'stdin': stdin}
    done = subprocess.run([binary, *QUIET, *options, *args], cwd=cwd, env=env, text=text,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **feed)
    if check and done.returncode:
        raise GitError(done.returncode, done.args, done.stdout, done.stderr)
    return done


# git の設定に書ける hook のイベント(git p4 の 4 つを除く)。
HOOK_EVENTS = ('applypatch-msg', 'pre-applypatch', 'post-applypatch', 'pre-commit', 'pre-merge-commit',
               'prepare-commit-msg', 'commit-msg', 'post-commit', 'pre-rebase', 'post-checkout', 'post-merge', 'pre-push',
               'pre-receive', 'update', 'proc-receive', 'post-receive', 'post-update', 'reference-transaction',
               'push-to-checkout', 'pre-auto-gc', 'post-rewrite', 'sendemail-validate', 'fsmonitor-watchman',
               'post-index-change')


class ConfiguredProgram:
    """印を付けるプログラムを git の設定に 1 つ書き、印が付いたかを見る。

    設定の hook は git 2.54 から動く。古い git では、設定していても動かないので、armed() の対照で分かる。
    """

    def __init__(self, folder):
        self.mark = Path(folder) / 'configured-program-ran'
        self.program = Path(folder) / 'configured-program'
        self.program.write_text(f"#!/bin/sh\necho x >>{shlex.quote(str(self.mark))}\ncat\n")
        self.program.chmod(0o755)

    def configure(self, repo, env=None):
        """名前に `=` と `.` を含む hook を、全部のイベントに付ける。"""
        for key, value in [('command', self.program), *[('event', name) for name in HOOK_EVENTS]]:
            git('config', '--add', f'hook.a=b.c.{key}', str(value), cwd=repo, env=env)
        git('config', 'core.alternateRefsCommand', str(self.program), cwd=repo, env=env)

    def armed(self, folder, env=None):
        """対照: 環境をそろえない git では印が付くことを、別の場所で確かめる。付かない版なら False。"""
        repo = Path(folder) / 'configured-program-control'
        repo.mkdir()
        git('init', '-q', cwd=repo, env=env)
        self.configure(repo, env)
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'c',
            cwd=repo, env=env)
        ran = self.ran()
        self.reset()
        return ran

    def ran(self):
        return self.mark.exists()

    def reset(self):
        self.mark.unlink(missing_ok=True)


class RecordedEnvironment:
    """git の起動ごとに、副コマンドと、渡された接続の種類と、足した設定の数を記録する包み。"""

    def __init__(self, folder, real):
        folder = Path(folder) / 'recorded-environment'
        folder.mkdir()
        self.log = folder / 'log'
        self.path = f'{folder}{os.pathsep}{os.environ["PATH"]}'
        (folder / 'git').write_text(
            '#!/bin/sh\nskip=; name=; scope=\nfor a in "$@"; do\n'
            '  if [ -n "$skip" ]; then skip=; continue; fi\n'
            '  case "$a" in -C|-c) skip=1 ;; --show-scope) scope=1 ;; -*) ;; *) name=${name:-$a} ;; esac\ndone\n'
            # 組を作る補助の読み取り(2 回目は組を渡して確かめる)は数えない
            f'[ -n "$scope" ] || printf \'%s %s %s\\n\' "$name" "${{GIT_ALLOW_PROTOCOL-unset}}" "${{GIT_CONFIG_COUNT-unset}}" >>{shlex.quote(str(self.log))}\n'
            f'exec {shlex.quote(os.path.abspath(real))} "$@"\n')
        (folder / 'git').chmod(0o755)

    def seen(self):
        return [line.split() for line in self.log.read_text().splitlines()]


Seen = collections.namedtuple('Seen', 'commits maintenance control')


@contextlib.contextmanager
def recorded_git():
    """git の起動を記録する包みを PATH の先頭に置く。記録のファイルのパスを返す。

    包みが付けるのは GIT_TRACE だけ。設定の変数は、包みでなくこのプロセスの環境に付ける
    (製品の loop-state.py は自分の環境を見て system の設定を読むかを決めるので、git とだけ違うと止まる)。
    利用者の設定の maintenance.auto=false が、指定の外れを隠さないようにするため、設定は読ませない。
    """
    real = shutil.which('git')
    if real is None:
        raise RuntimeError('git が無い')
    with tempfile.TemporaryDirectory(prefix='recorded-git-') as folder:
        trace = Path(folder) / 'trace'
        trace.touch()
        wrapper = Path(folder) / 'bin/git'
        wrapper.parent.mkdir()
        wrapper.write_text('#!/bin/sh\nGIT_TRACE=%s exec %s "$@"\n' % (shlex.quote(str(trace)), shlex.quote(os.path.abspath(real))))
        wrapper.chmod(0o755)
        path = str(wrapper.parent) + os.pathsep + os.environ['PATH']
        with mock.patch.dict(os.environ, {'PATH': path, 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}):
            yield trace


def _count(trace):
    """記録の中の、commit の数と、手入れの起動の行の数。"""
    lines = trace.read_text(encoding='utf-8', errors='replace').splitlines()
    return (sum('built-in: git commit' in line for line in lines),
            sum('maintenance run' in line or 'gc --auto' in line for line in lines))


def observe(prepare, control_env=None):
    """準備 prepare() の git を記録し、Seen(commit の数, 手入れの起動の数, 対照の手入れの起動の数)を返す。

    対照は、同じ包みと同じ環境で流す、手入れを止める指定の無い commit。0 なら、記録か環境が、指定の外れを見つけられない。
    準備が環境を組み直すときは、control_env(prepare() の戻り値) で、対照に渡す環境を返す。
    """
    with recorded_git() as trace, tempfile.TemporaryDirectory(prefix='recorded-git-control-') as folder:
        result = prepare()
        commits, maintenance = _count(trace)
        env = control_env(result) if control_env else None
        trace.write_bytes(b'')
        # 裏で続けると、一時フォルダの削除と競り合う。autoDetach=false だけは付ける。
        options = ('-c', 'maintenance.autoDetach=false', '-c', 'user.name=control', '-c', 'user.email=control@example.invalid')
        for args in (('init', '-q'), ('commit', '-q', '--allow-empty', '-m', 'control')):
            subprocess.run(['git', *options, *args], cwd=folder, env=env, check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return Seen(commits, maintenance, _count(trace)[1])


def assert_quiet(test, prepare, control_env=None):
    """準備が commit をし、手入れを 1 回も起動せず、対照は起動することを確かめる。"""
    seen = observe(prepare, control_env)
    test.assertGreater(seen.commits, 0, '準備の commit が記録に無い')
    test.assertEqual(seen.maintenance, 0, '準備の git が手入れを起動した(support_git.QUIET か、push の受け側の receive.autogc=false が外れた)')
    test.assertGreater(seen.control, 0, '対照の commit が手入れを起動しない(この確かめは指定の外れを見つけられない)')
