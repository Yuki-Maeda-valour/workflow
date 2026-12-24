"""R4H-1(#550)の比較で、旧版 host-check.py に差し込みを当てて起動する包み。

  python3 -I -B wrap.py <host-check.py> <引数…>

- 差し込みの取り決めは、検査専用の入口 `examples/r4h_contract.rs` と同じ環境変数で受け取る(`R4H_CONTRACT_NOW`・
  `R4H_CONTRACT_MONOTONIC`・`R4H_CONTRACT_MAX_SECONDS`・`R4H_CONTRACT_AT`)。どれも無ければ何もしない。
- 旧版のファイルを読み、`__name__` を `host_check_legacy` にして実行してから(`main` を自動で呼ばない)、`MAX_SECONDS` を
  置き換え、この包みの最上位から `raise SystemExit(main())` を呼ぶ。`main` の深さは素の起動と同じ 2。`sys.argv[0]` は
  旧版のパス(`prog` は `host-check.py`)。
- 地点は、旧版(と `posixpath`・`genericpath`)から呼ばれた呼出しだけを数える(`argparse` の `gettext` が呼ぶ
  `os.stat` などは数えない)。後の地点は、呼出しが成功したときだけ通る。
- `R4H_WRAP_MODULES` があれば、終わる時(と、信号を送る直前)に、読み込んだモジュールの名前とファイルを JSON で書く。
- 包むと呼出しの深さが増えるので、入れ子の上限と realpath の段数の場面では使わない。
"""
import builtins
import json
import os
import signal
import sys
import time

LEGACY = sys.argv[1]
sys.argv = [LEGACY] + sys.argv[2:]
ENV = os.environ
FAILED = 97


def fail(message):
    try:
        os.write(2, ('r4h_wrap: ' + message + '\n').encode('utf-8', 'backslashreplace'))
    finally:
        os._exit(FAILED)


def dump_modules():
    path = ENV.get('R4H_WRAP_MODULES')
    if not path:
        return
    items = []
    for name, module in sorted(sys.modules.items()):
        items.append([name, getattr(module, '__file__', None)])
    # 書きかけを読ませないよう、置き換えで書く。RLIMIT_FSIZE を下げた場面では書けないので、書きかけを消して諦める
    # (比較器は、その回の一覧の確かめをしない)。umask を 0777 にした場面でも読めるよう、権限を付け直す。
    part = path + '.part'
    try:
        with open(part, 'w', encoding='utf-8') as handle:
            json.dump(items, handle)
        os.chmod(part, 0o600)
        os.replace(part, path)
    except OSError:
        try:
            os.remove(part)
        except OSError:
            pass


NOW = ENV.get('R4H_CONTRACT_NOW')
MONOTONIC = ENV.get('R4H_CONTRACT_MONOTONIC')
MAX_SECONDS = ENV.get('R4H_CONTRACT_MAX_SECONDS')
POINTS = []
if ENV.get('R4H_CONTRACT_AT'):
    try:
        POINTS = json.loads(ENV['R4H_CONTRACT_AT'])
    except ValueError:
        fail('R4H_CONTRACT_AT が JSON でない')
SEEN = {}

original_strftime = time.strftime
original_monotonic = time.monotonic
if NOW is not None:
    _now = int(NOW)

    def strftime(fmt, *rest):
        if rest:
            return original_strftime(fmt, *rest)
        # 旧版の `time.strftime(fmt)` は、C の `localtime_r` の結果をそのまま書式に渡す。組を渡すと、略称(`tm_zone`)を
        # UTF-8 へ戻す変換が入り、ASCII でない略称で `UnicodeEncodeError` になる(素の旧版には無い)。書式の `%z` は
        # 略称を使わないので、略称を `None` にして渡す(時差の `tm_gmtoff` はそのまま)。
        value = time.localtime(_now)
        return original_strftime(fmt, time.struct_time(tuple(value)[:9] + (None, value.tm_gmtoff)))
    time.strftime = strftime
if MONOTONIC is not None:
    _values = [float(v) for v in MONOTONIC.split(',')]

    def monotonic():
        if len(_values) > 1:
            return _values.pop(0)
        return _values[0]
    time.monotonic = monotonic


def perform(point):
    action = point['action']
    if action in ('sigint', 'sigterm'):
        dump_modules()
        os.kill(os.getpid(), signal.SIGINT if action == 'sigint' else signal.SIGTERM)
        return
    path = point.get('path')
    if action == 'append':
        with open(path, 'ab') as handle:
            handle.write(bytes.fromhex(point['data_hex']))
    elif action == 'write':
        with open(path, 'wb') as handle:
            handle.write(bytes.fromhex(point['data_hex']))
    elif action == 'truncate':
        os.truncate(path, point['len'])
    elif action == 'remove':
        os.remove(path)
    elif action == 'rename':
        os.rename(path, point['to'])
    elif action == 'chmod':
        os.chmod(path, point['mode'])
    elif action == 'touch':
        os.utime(path, ns=(point['mtime_ns'], point['mtime_ns']))
    elif action == 'symlink':
        os.symlink(point['to'], path)
    elif action == 'mkdir':
        os.mkdir(path)
    else:
        fail('未知の動作: ' + action)


def at(site, phase):
    key = (site, phase)
    count = SEEN.get(key, 0) + 1
    SEEN[key] = count
    for point in POINTS:
        if point['site'] == site and point['phase'] == phase and point['n'] == count:
            try:
                perform(point)
            except OSError as error:
                fail('%s-%s の %d 回目の動作に失敗した: %s' % (phase, site, count, error))


import posixpath  # noqa: E402
import genericpath  # noqa: E402

OWN = {LEGACY}
PATHS = {posixpath.__file__, genericpath.__file__}


def counted(names, files):
    def decorate(function, site):
        def wrapper(*args, **kwargs):
            caller = sys._getframe(1).f_code.co_filename
            if caller not in files:
                return function(*args, **kwargs)
            at(site, 'before')
            result = function(*args, **kwargs)
            at(site, 'after')
            return result
        return wrapper
    return decorate


if POINTS:
    for name in ('open', 'read', 'write', 'stat', 'fstat', 'fsync', 'rename', 'mkdir'):
        setattr(os, name, counted(None, OWN)(getattr(os, name), name))
    for name in ('lstat', 'readlink', 'getcwd'):
        setattr(os, name, counted(None, OWN | PATHS)(getattr(os, name), name))
    original_print = builtins.print

    def print_(*args, **kwargs):
        if sys._getframe(1).f_code.co_filename not in OWN:
            return original_print(*args, **kwargs)
        at('print', 'before')
        original_print(*args, **kwargs)
        at('print', 'after')
    builtins.print = print_

import argparse  # noqa: E402

if POINTS:
    _parse_args = argparse.ArgumentParser.parse_args
    _error = argparse.ArgumentParser.error
    _print_help = argparse.ArgumentParser.print_help

    def parse_args(self, *args, **kwargs):
        at('parse', 'before')
        result = _parse_args(self, *args, **kwargs)
        at('parse', 'after')
        return result

    def error(self, message):
        at('usage', 'before')
        return _error(self, message)

    def print_help(self, file=None):
        at('help', 'before')
        return _print_help(self, file)
    argparse.ArgumentParser.parse_args = parse_args
    argparse.ArgumentParser.error = error
    argparse.ArgumentParser.print_help = print_help

import atexit  # noqa: E402

atexit.register(dump_modules)
with open(LEGACY, 'rb') as _handle:
    _source = _handle.read()
_namespace = {'__name__': 'host_check_legacy', '__file__': LEGACY, '__builtins__': builtins}
exec(compile(_source, LEGACY, 'exec'), _namespace)
if MAX_SECONDS is not None:
    _namespace['MAX_SECONDS'] = float(MAX_SECONDS)
main = _namespace['main']
raise SystemExit(main())
