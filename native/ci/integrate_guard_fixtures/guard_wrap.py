"""R4M の比較で、旧版 `integrate-guard.py` と `secret-profiles.py` に差し込みを当てて起動する包み。

  python3 -B guard_wrap.py <旧版のスクリプト> <引数…>

- 環境変数の取り決めは、検査専用の入口 `examples/integrate_guard_contract.rs` と同じ(`R4M_CONTRACT_*`)。どれも無ければ、旧版の
  動きを変えない。動作の実行は R4V の `inject_actions.py` を使う。R4V の包みは、読み込むと `review-guard.py` を動かすので使えない。
- 地点の名前は「旧版の関数名:中の呼出し」。対象は、その呼出しに渡した名前か、fd を開いたときの名前。
- `integrate-guard.py` が起動する `secret-profiles.py` も、この包みで動かす。`origin-repo.py` は素のまま動かす(地点が無い)。
- `R4M_WRAP_TRACE` があれば、`main` へ届いた例外の型と行(旧版のファイルの中で最も深い行)を JSON で書く。比較器が、狙いの行に
  届いたことを確かめるために使う。Rust は読まない。
"""
import builtins
import errno
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'review_guard_fixtures'))

import inject_actions  # noqa: E402

LEGACY = sys.argv[1]
sys.argv = [LEGACY] + sys.argv[2:]
ENV = os.environ
SECRET = os.path.basename(LEGACY) == 'secret-profiles.py'


def fail(message):
    try:
        os.write(2, ('r4m_inject: ' + message + '\n').encode('utf-8', 'backslashreplace'))
    finally:
        os._exit(97)


def number_of(name):
    text = ENV.get('R4M_CONTRACT_' + name)
    if text is None:
        return None
    return float(text) if '.' in text else int(text)


POINTS = []
if ENV.get('R4M_CONTRACT_INJECT'):
    try:
        with open(ENV['R4M_CONTRACT_INJECT'], encoding='utf-8') as _handle:
            POINTS = json.load(_handle)
    except (OSError, ValueError):
        fail('R4M_CONTRACT_INJECT を読めない')
LOG, OPENED = ENV.get('R4M_CONTRACT_LOG'), ENV.get('R4M_CONTRACT_OPENED')
COUNTS = [0] * len(POINTS)


def append(path, record):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, json.dumps(record, sort_keys=True).encode() + b'\n')
    finally:
        os.close(fd)


def at(site, phase, subject=None):
    """地点を通る。戻り値は、その呼出しを失敗させる errno の番号(無ければ None)。"""
    failure = None
    for index, point in enumerate(POINTS):
        if point['site'] != site or point['phase'] != phase or point.get('subject') not in (None, subject):
            continue
        COUNTS[index] += 1
        if COUNTS[index] != point['n']:
            continue
        values, signals = [], []
        for action in point['actions']:
            before = inject_actions.value(action)
            try:
                if action['action'] == 'errno':
                    failure = getattr(errno, action['name'])
                elif action['action'] in ('sigint', 'sigterm'):
                    signals.append(action)
                else:
                    inject_actions.perform(action)
            except (OSError, ValueError) as error:
                fail('%s %s の動作に失敗した: %s' % (phase, site, error))
            values.append([before, inject_actions.value(action)])
        if LOG:
            append(LOG, {'id': point['id'], 'site': site, 'phase': phase, 'n': point['n'], 'subject': subject, 'values': values})
        for action in signals:
            inject_actions.perform(action)
    return failure


def through(site, subject, function, args, kwargs):
    if OPENED and site in ('read_entry:open', 'read_entry:readlink'):
        append(OPENED, {'site': site, 'subject': subject})
    number = at(site, 'before', subject)
    if number is not None:
        raise OSError(number, os.strerror(number))
    result = function(*args, **kwargs)
    at(site, 'after', subject)
    return result


# (旧版の関数名, `os` の名前) → fd を受ける呼出しの、開いたときの名前(名前を渡す呼出しは、渡した名前を使う)。
OS_SITES = {
    ('open_parent', 'open'): None, ('read_entry', 'stat'): None, ('read_entry', 'readlink'): None, ('read_entry', 'open'): None,
    ('read_entry', 'fstat'): lambda names: names['parts'][-1], ('read_entry', 'read'): lambda names: names['parts'][-1],
    ('read_json_file', 'open'): None, ('read_json_file', 'stat'): None,
    ('read_json_file', 'fstat'): lambda names: names['name'], ('read_json_file', 'read'): lambda names: names['name'],
    ('name_collisions', 'lstat'): None,
    ('current_profile', 'open'): None, ('current_profile_fd', 'open'): None, ('current_profile_fd', 'lstat'): None,
    ('current_profile_fd', 'fstat'): lambda names: 'project-profile.yml', ('current_profile_fd', 'read'): lambda names: 'project-profile.yml',
}


class OsProxy:
    def __getattr__(self, name):
        real = getattr(os, name)
        if name not in OS_NAMES:
            return real

        def call(*args, **kwargs):
            frame = sys._getframe(1)
            key = (frame.f_code.co_name, name)
            if key not in OS_SITES:
                return real(*args, **kwargs)
            subject = OS_SITES[key](frame.f_locals) if OS_SITES[key] else str(args[0])
            return through(':'.join(key), subject, real, args, kwargs)
        return call


OS_NAMES = {name for _, name in OS_SITES}


def git_command(argv):
    """git のサブコマンドの名前(前に付く、値のある `-C`・`-c` と、`--` で始まる物を飛ばす)。"""
    at = 1
    while argv[at].startswith('-'):
        at += 2 if argv[at] in ('-C', '-c') else 1
    return argv[at]


def own_child(argv, kwargs):
    """自分の子(旧版では bash と Python のスクリプト)の、対象の名前と、差し替えた後の引数と、上限の名前。"""
    script, rest = (argv[1], argv[2:]) if argv[0] == 'bash' else (argv[2], argv[3:])
    subject = os.path.basename(script)
    stub = 'SECRET' if subject == 'secret-profiles.py' else 'ORIGIN' if subject == 'origin-repo.py' else 'PRECHECK' if '--precheck' in rest else 'ERE'
    if ENV.get(f'R4M_CONTRACT_{stub}_STUB'):
        argv = [ENV[f'R4M_CONTRACT_{stub}_STUB'], *rest]
    elif stub == 'SECRET':
        argv = [sys.executable, '-B', os.path.abspath(__file__), script, *rest]
        kwargs['env'] = {key: value for key, value in kwargs['env'].items() if key != 'R4M_WRAP_TRACE'}
    return subject, argv, 'PRECHECK' if stub == 'PRECHECK' else 'TOOL'


NET = ('fetch', 'merge', 'commit')  # 通信の上限を使う git(取り込みの中断も `merge`)


class SubprocessProxy:
    def __getattr__(self, name):
        return getattr(subprocess, name)

    def run(self, command, *args, **kwargs):
        function = sys._getframe(1).f_code.co_name
        if function == 'git':
            site, subject, limit = 'secret_git:run', git_command(command), 'SECRET_GIT'
        elif function == 'excluded_paths':
            site, subject, limit = 'excluded_paths:run', 'grep', 'GREP'
        elif function == 'git_env':  # git に渡す組を作る子は、代わりも差し込みも当てず、数えない(Rust も同じ)
            return subprocess.run(command, *args, **kwargs)
        elif command[0] == 'git':
            site, subject = 'run', git_command(command)
            limit = 'NET' if subject in NET else 'GIT'
        else:
            subject, command, limit = own_child(command, kwargs)
            site = 'run'
        value = number_of(limit + '_TIMEOUT')
        if value is not None:
            kwargs['timeout'] = value
        return through(site, subject, subprocess.run, (command, *args), kwargs)


class Stdout:
    def __getattr__(self, name):
        return getattr(sys.stdout, name)

    def write(self, text):
        return through('emit', None, sys.stdout.write, (text,), {})


class SysProxy:
    stdout = Stdout()

    def __getattr__(self, name):
        return getattr(sys, name)


TRACED = [False]


def trace(error):
    path = ENV.get('R4M_WRAP_TRACE')
    if not path:
        return
    line, function = None, None
    step = None if error is None else error.__traceback__
    while step is not None:
        if step.tb_frame.f_code.co_filename == LEGACY:
            line, function = step.tb_lineno, step.tb_frame.f_code.co_name
        step = step.tb_next
    try:
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump({'type': None if error is None else type(error).__name__, 'line': line, 'function': function}, handle)
    except OSError:
        pass


def print_(*args, **kwargs):
    if kwargs.get('file') is sys.stderr and sys.exc_info()[1] is not None and sys._getframe(1).f_code.co_name == 'main':
        TRACED[0] = True
        trace(sys.exc_info()[1])
    return through('print', None, builtins.print, args, kwargs)


with open(LEGACY, 'rb') as _handle:
    _source = _handle.read()
NAMESPACE = {'__name__': 'integrate_guard_legacy', '__file__': LEGACY, '__doc__': None, '__builtins__': builtins}
exec(compile(_source, LEGACY, 'exec'), NAMESPACE)
NAMESPACE.update(os=OsProxy(), subprocess=SubprocessProxy(), print=print_)
if not SECRET:
    NAMESPACE['sys'] = SysProxy()
    for _name in ('FILE_LIMIT', 'JSON_LIMIT'):
        if number_of(_name) is not None:
            NAMESPACE[_name] = number_of(_name)


def parsed(parser):
    values = vars(parser.parse_args())
    values.pop('handler', None)
    print(json.dumps(values, ensure_ascii=True, sort_keys=True))
    return 0


def main():
    if ENV.get('R4M_CONTRACT_ARGS') == '1':
        # `secret-profiles.py` は、`main` の中で解析器を作る。解析が終わった所で、結果を出して終わる。
        if not SECRET:
            return parsed(NAMESPACE['build_parser']())
        import argparse
        parse = argparse.ArgumentParser.parse_args

        def stop(self, *args):
            print(json.dumps(vars(parse(self, *args)), ensure_ascii=True, sort_keys=True))
            sys.exit(0)
        argparse.ArgumentParser.parse_args = stop
    try:
        code = NAMESPACE['main']()
        at('main:return', 'before')
    except BaseException as error:
        trace(error)
        raise
    if not TRACED[0]:
        trace(None)
    return code


sys.exit(main())
