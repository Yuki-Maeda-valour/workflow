"""R4V の比較で、旧版 review-guard.py に差し込みを当てて起動する包み。

  python3 -B wrap.py <review-guard.py> <引数…>

- 環境変数の取り決めは、検査専用の入口 `examples/review_guard_contract.rs`(`review_guard/inject.rs`)と同じ。
  `R4V_CONTRACT_AT`・`_LOG`・`_MAX_FILE_BYTES`・`_MAX_READ_SECONDS`・`_PRECHECK_TIMEOUT`・`_CHILD_TIMEOUT`・`_NO_PASSWD`・`_ARGS`。
  どれも無ければ、旧版の動きを変えない。`R4V_CONTRACT_PRECHECK_STUB` は比較器が `PATH` の偽の `bash` で作るので、ここでは読まない。
- 旧版のファイルを読み、`__name__` を変えて実行する(`main` を自動で呼ばない)。旧版の名前空間の `os`・`time`・`subprocess`・
  `print` と、旧版の関数を、地点を数える物に置き換える。標準ライブラリの中の呼出しは数えない。
- 地点の名前は「旧版の関数名」か「旧版の関数名:中の呼出し」。
- `R4V_WRAP_TRACE` があれば、終わる時に、`main` へ届いた例外の型と行(旧版のファイルの中で最も深い行)と、最後の 2 回の
  `observation` で違った欄の名前を JSON で書く。比較器が、狙いの経路に入ったことを確かめるために使う。Rust は読まない。
- R4V-2・R4V-3 は、`r4v2_wrap.py`・`r4v3_wrap.py` の `install(context)` に、自分の地点を足す。
"""
import builtins
import errno
import json
import os
import subprocess
import sys
import time

import inject_actions

LEGACY = sys.argv[1]
sys.argv = [LEGACY] + sys.argv[2:]
ENV = os.environ
FAILED = 97


def fail(message):
    try:
        os.write(2, ('r4v_inject: ' + message + '\n').encode('utf-8', 'backslashreplace'))
    finally:
        os._exit(FAILED)


POINTS = []
if ENV.get('R4V_CONTRACT_AT'):
    try:
        POINTS = json.loads(ENV['R4V_CONTRACT_AT'])
    except ValueError:
        fail('R4V_CONTRACT_AT が JSON でない')
LOG = ENV.get('R4V_CONTRACT_LOG')
COUNTS = [0] * len(POINTS)
CLOCK = [0.0]


def at(site, phase, subject=None):
    """地点を通る。戻り値は、その呼出しを失敗させる errno の番号(無ければ None)。"""
    failure = None
    for index, point in enumerate(POINTS):
        if point['site'] != site or point['phase'] != phase:
            continue
        if point.get('subject') is not None and point['subject'] != subject:
            continue
        COUNTS[index] += 1
        if COUNTS[index] != point['n']:
            continue
        before, after, signals = [], [], []
        for action in point['actions']:
            before.append(inject_actions.value(action))
            try:
                if action['action'] == 'errno':
                    failure = getattr(errno, action['name'])
                elif action['action'] == 'clock':
                    CLOCK[0] += action['add']
                elif action['action'] in ('sigint', 'sigterm'):
                    signals.append(action)
                else:
                    inject_actions.perform(action)
            except (OSError, ValueError) as error:
                fail('%s %s の動作に失敗した: %s' % (phase, site, error))
            after.append(inject_actions.value(action))
        if LOG:
            line = json.dumps({'id': point['id'], 'site': site, 'phase': phase, 'n': point['n'], 'subject': subject,
                               'values': [list(pair) for pair in zip(before, after)]}, sort_keys=True)
            fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode() + b'\n')
            finally:
                os.close(fd)
        for action in signals:
            inject_actions.perform(action)
    return failure


def through(site, subject, function, args, kwargs):
    number = at(site, 'before', subject)
    if number is not None:
        raise OSError(number, os.strerror(number))
    result = function(*args, **kwargs)
    at(site, 'after', subject)
    return result


def absolute(path):
    return os.path.join(os.getcwd(), str(path)) if not os.path.isabs(str(path)) else str(path)


# (旧版の関数名, `os` の名前) → 地点の対象のパスを取る局所変数。
OS_SITES = {
    ('read_regular', 'stat'): 'path', ('read_regular', 'open'): 'path', ('read_regular', 'fstat'): 'path',
    ('read_regular', 'read'): 'path', ('create_bytes', 'open'): 'path', ('create_bytes', 'fsync'): 'path',
    ('write_manifest', 'mkdir'): 'state', ('write_manifest', 'open'): 'state', ('write_manifest', 'fsync'): 'state',
    ('write_manifest', 'replace'): 'state', ('write_manifest', 'unlink'): 'state', ('start', 'mkdir'): 'state',
    ('walk', 'scandir'): 'current', ('task_files', 'scandir'): 'parent', ('open_directory', 'open'): 'absolute',
    ('same_directory', 'fstat'): 'path',
}


class Output:
    """`os.fdopen` の戻り値。`write` の前から `flush` の後までを 1 つの地点にする。"""

    def __init__(self, handle, site, subject):
        self.handle, self.site, self.subject = handle, site, subject

    def __enter__(self):
        self.handle.__enter__()
        return self

    def __exit__(self, *info):
        return self.handle.__exit__(*info)

    def fileno(self):
        return self.handle.fileno()

    def write(self, raw):
        number = at(self.site, 'before', self.subject)
        if number is not None:
            raise OSError(number, os.strerror(number))
        return self.handle.write(raw)

    def flush(self):
        self.handle.flush()
        at(self.site, 'after', self.subject)


class OsProxy:
    def __getattr__(self, name):
        real = getattr(os, name)
        if not callable(real) or name not in OS_NAMES:
            return real

        def call(*args, **kwargs):
            frame = sys._getframe(1)
            function = frame.f_code.co_name
            local = OS_SITES.get((function, name))
            if local is None:
                return real(*args, **kwargs)
            return through(function + ':' + name, absolute(frame.f_locals[local]), real, args, kwargs)
        return call

    def fdopen(self, *args, **kwargs):
        frame = sys._getframe(1)
        function = frame.f_code.co_name
        handle = os.fdopen(*args, **kwargs)
        local = {'create_bytes': 'path', 'write_manifest': 'state'}.get(function)
        return handle if local is None else Output(handle, function + ':write', absolute(frame.f_locals[local]))


OS_NAMES = {name for _, name in OS_SITES}


def number_of(name):
    text = ENV.get(name)
    if text is None:
        return None
    return float(text) if '.' in text else int(text)


CHILD_TIMEOUT = number_of('R4V_CONTRACT_CHILD_TIMEOUT')
PRECHECK_TIMEOUT = number_of('R4V_CONTRACT_PRECHECK_TIMEOUT')


class SubprocessProxy:
    def __getattr__(self, name):
        return getattr(subprocess, name)

    def run(self, command, *args, **kwargs):
        function = sys._getframe(1).f_code.co_name
        limit = {'git': CHILD_TIMEOUT, 'excluded_paths': CHILD_TIMEOUT, 'precheck': PRECHECK_TIMEOUT}.get(function)
        if limit is not None:
            kwargs['timeout'] = limit
        site = {'git': 'git', 'excluded_paths': 'grep'}.get(function)
        if site is None:
            return subprocess.run(command, *args, **kwargs)
        return through(site, None, subprocess.run, (command, *args), kwargs)


class TimeProxy:
    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        extra = CLOCK[0] if sys._getframe(1).f_code.co_name == 'read_regular' else 0.0
        return time.monotonic() + extra


# 関数の地点: 名前 → 対象のパス(引数の番目)。None は対象なし。
FUNCTIONS = {
    'current': None, 'walk': None, 'git_index': None, 'tree': None, 'task_files': None, 'external_ignore': None, 'precheck': None,
    'body_digest': None, 'safe_lstat': 0, 'safe_readlink': 0, 'open_directory': 0, 'same_directory': 0, 'read_regular': 0,
    'create_bytes': 0, 'write_manifest': 0, 'safe_output': 0,
}
OBSERVED = []


def wrap_function(name, function, position):
    def wrapper(*args, **kwargs):
        subject = None if position is None else absolute(args[position])
        return through(name, subject, function, args, kwargs)
    wrapper.__name__ = name
    return wrapper


def trace(error):
    path = ENV.get('R4V_WRAP_TRACE')
    if not path:
        return
    line, function = None, None
    if error is not None:
        step = error.__traceback__
        while step is not None:
            if step.tb_frame.f_code.co_filename == LEGACY:
                line, function = step.tb_lineno, step.tb_frame.f_code.co_name
            step = step.tb_next
    fields = []
    if len(OBSERVED) >= 2:
        a, b = OBSERVED[-2:]
        fields = sorted(key for key in a if a[key] != b.get(key))
    record = {'type': None if error is None else type(error).__name__, 'line': line, 'function': function, 'fields': fields}
    try:
        with open(path, 'w', encoding='utf-8') as handle:
            json.dump(record, handle)
    except OSError:
        pass


TRACED = [False]


def print_(*args, **kwargs):
    if kwargs.get('file') is sys.stderr and sys.exc_info()[1] is not None and sys._getframe(1).f_code.co_name == 'main':
        TRACED[0] = True
        trace(sys.exc_info()[1])
    return through('print', None, builtins.print, args, kwargs)


with open(LEGACY, 'rb') as _handle:
    _source = _handle.read()
NAMESPACE = {'__name__': 'review_guard_legacy', '__file__': LEGACY, '__doc__': None, '__builtins__': builtins}
exec(compile(_source, LEGACY, 'exec'), NAMESPACE)
NAMESPACE['os'] = OsProxy()
NAMESPACE['time'] = TimeProxy()
NAMESPACE['subprocess'] = SubprocessProxy()
NAMESPACE['print'] = print_
for _name, _position in FUNCTIONS.items():
    NAMESPACE[_name] = wrap_function(_name, NAMESPACE[_name], _position)
_observation = NAMESPACE['observation']


def observation(data):
    result = _observation(data)
    OBSERVED.append(json.loads(json.dumps(result)))
    return result


NAMESPACE['observation'] = observation
if number_of('R4V_CONTRACT_MAX_FILE_BYTES') is not None:
    NAMESPACE['MAX_FILE_BYTES'] = number_of('R4V_CONTRACT_MAX_FILE_BYTES')
if number_of('R4V_CONTRACT_MAX_READ_SECONDS') is not None:
    NAMESPACE['MAX_READ_SECONDS'] = number_of('R4V_CONTRACT_MAX_READ_SECONDS')
if ENV.get('R4V_CONTRACT_NO_PASSWD') == '1':
    import pwd

    def getpwuid(uid):
        raise KeyError('getpwuid(): uid not found: %d' % uid)
    pwd.getpwuid = getpwuid

import r4v2_wrap  # noqa: E402
import r4v3_wrap  # noqa: E402

for _module in (r4v2_wrap, r4v3_wrap):
    _module.install({'namespace': NAMESPACE, 'at': at, 'through': through, 'env': ENV, 'os_sites': OS_SITES, 'functions': FUNCTIONS})


def main():
    if ENV.get('R4V_CONTRACT_ARGS') == '1':
        print(json.dumps(vars(NAMESPACE['parser']().parse_args()), ensure_ascii=True, sort_keys=True))
        return 0
    try:
        code = NAMESPACE['main']()
        at('main:return', 'before')
    except SystemExit:
        raise
    except BaseException as error:
        trace(error)
        raise
    if not TRACED[0]:
        trace(None)
    return code


sys.exit(main())
