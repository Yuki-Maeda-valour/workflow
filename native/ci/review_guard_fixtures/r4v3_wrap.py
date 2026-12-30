"""R4V-3(#592)の、旧版への差し込みの地点。共通の入口 `wrap.py` が読む。R4V-3 の担当が、ここにだけ足す。

- 地点は `run_checks:mkdtemp`・`:copy`(対象は写す元の絶対パス)・`:git`・`:command`・`:signals`・`:rmtree` と、`check_current`・
  `kept_part`・`output_json`。`run_checks:copy` は、写す 1 件ごとの最初の `mkdir` の前と、最後の呼出しの後。
- `R4V_CONTRACT_TEMP_NAMES`: `mkdtemp` の名前の 8 文字の並び(JSON)。置き場を試すファイルの名前は別の列なので変わらない。
- `R4V_CONTRACT_CHECK_PROCESS_FOLDER` は旧版の側だけが読む。旧版が `check-process.py` を読む場所を、このフォルダに替える。
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def install(context):
    names, at, through, env = context['namespace'], context['at'], context['through'], context['env']
    legacy, main = names['__file__'], sys.modules['__main__']
    if env.get('R4V_CONTRACT_TEMP_NAMES') is not None:
        def fixed():
            yield from json.loads(env['R4V_CONTRACT_TEMP_NAMES'])
            main.fail('R4V_CONTRACT_TEMP_NAMES の名前を使い切った')
        tempfile._name_sequence = fixed()

    def before(site, subject=None):
        number = at(site, 'before', subject)
        if number is not None:
            raise OSError(number, os.strerror(number))

    def called_by_the_loop():
        frame = sys._getframe(2)
        return frame if frame.f_code.co_name == 'run_checks' and frame.f_code.co_filename == legacy else None

    def subject_of(frame):
        return str(frame.f_locals['root'] / frame.f_locals['item']['path'])

    class CopyPath(type(Path())):
        """検証用のコピーの中のパス。写す 1 件の、最初と最後の呼出しを地点にする。"""

        def mkdir(self, mode=0o777, parents=False, exist_ok=False):
            frame = called_by_the_loop()
            if frame and parents:
                before('run_checks:copy', subject_of(frame))
            super().mkdir(mode, parents, exist_ok)
            if frame and not parents:
                at('run_checks:copy', 'after', subject_of(frame))

        def symlink_to(self, target, target_is_directory=False):
            frame = called_by_the_loop()
            super().symlink_to(target, target_is_directory)
            if frame:
                at('run_checks:copy', 'after', subject_of(frame))

        def chmod(self, mode, **more):
            frame = called_by_the_loop()
            super().chmod(mode, **more)
            if frame:
                at('run_checks:copy', 'after', subject_of(frame))

    CopyPath.__name__ = type(Path()).__name__  # 誤りの文に、旧版の型の名前で出るように

    class CleanName(str):
        """1 回目の `mkdtemp` の戻り値の印。"""

    class PathProxy:
        def __call__(self, *parts):
            return CopyPath(*parts) if parts and isinstance(parts[0], CleanName) else Path(*parts)

        def __getattr__(self, name):
            return getattr(Path, name)

    class TempfileProxy:
        def __getattr__(self, name):
            return getattr(tempfile, name)

        def mkdtemp(self, *args, **kwargs):
            made = through('run_checks:mkdtemp', None, tempfile.mkdtemp, args, kwargs)
            return CleanName(made) if kwargs.get('prefix') == 'review-guard-clean-' else made

    class ShutilProxy:
        def __getattr__(self, name):
            return getattr(shutil, name)

        def rmtree(self, *args, **kwargs):
            return through('run_checks:rmtree', None, shutil.rmtree, args, kwargs)
    usual = names['subprocess']

    class SubprocessProxy:
        """`run_checks` の中の `run` だけを地点にする。ほかの関数には、共通の包みの物をそのまま渡す(呼び出し元の段を変えない)。"""

        def __getattr__(self, name):
            return getattr(usual, name)

        @property
        def run(self):
            if sys._getframe(1).f_code.co_name != 'run_checks':
                return usual.run
            return lambda *args, **kwargs: through('run_checks:git', None, subprocess.run, args, kwargs)
    names.update(Path=PathProxy(), tempfile=TempfileProxy(), shutil=ShutilProxy(), subprocess=SubprocessProxy())

    def site(name):
        function = names[name]

        def wrapper(*args, **kwargs):
            return through(name, None, function, args, kwargs)
        wrapper.__name__ = name
        return wrapper
    for name in ('check_current', 'kept_part', 'output_json'):
        names[name] = site(name)
    load = names['check_process_module']

    def check_process_module():
        folder = env.get('R4V_CONTRACT_CHECK_PROCESS_FOLDER')
        names['__file__'] = legacy if folder is None else os.path.join(folder, os.path.basename(legacy))
        try:
            helper = load()
        finally:
            names['__file__'] = legacy
        run_command = helper.run_command

        class StopSignals(helper.StopSignals):
            def __exit__(self, *info):
                at('run_checks:signals', 'before')
                super().__exit__(*info)
                at('run_checks:signals', 'after')
        helper.StopSignals = StopSignals
        helper.run_command = lambda *args, **kwargs: through('run_checks:command', None, run_command, args, kwargs)
        return helper
    names['check_process_module'] = check_process_module
