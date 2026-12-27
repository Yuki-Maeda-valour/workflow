#!/usr/bin/env python3
"""旧 `implementer-choice.py` を、検査専用の差し込みつきで動かす起動器(R4K の比較器用)。

    python3.10 -B legacy_hooks.py <implementer-choice.py> <差し込みの JSON> <旧スクリプトの引数>...

- JSON の形と意味は、Rust の検査入口が環境変数 `DEV_WORKFLOW_R4K_TEST_HOOKS` で読む物と同じ(`now`・`euid_offset`・
  `realpath`・`record`・`child_hooks`・`stop`・`fail`)。`child_hooks` は、旧版では何もしない。
- 旧スクリプトは書き換えない。最後の `if __name__ == "__main__":` の手前まで流し、関数と `os`・`time`・`subprocess` の
  呼び出しを包んでから、最後の文を流す。環境変数は足さない。
- 点は、最初に通った 1 回だけ当てる。
"""
import ast
import json
import os
import sys
import time
import types

KEYS = {'now', 'euid_offset', 'realpath', 'record', 'child_hooks', 'stop', 'fail'}
STOPS = {'store-opened', 'store-read', 'config-entry', 'save-start', 'mkdir', 'store-recheck', 'tmp-created', 'write',
         'write-half', 'fsync-file', 'after-fsync', 'rename', 'after-rename', 'fsync-dir'}
FAILS = {'mkdir', 'write', 'fsync-file', 'rename', 'fsync-dir'}


def check(spec):
    good = isinstance(spec, dict) and not set(spec) - KEYS and spec.get('realpath', 'abspath') == 'abspath'
    good = good and spec.get('stop', {'at': 'mkdir'})['at'] in STOPS and spec.get('fail', {'at': 'mkdir'})['at'] in FAILS
    if not good:
        sys.stderr.write('差し込みの形が違う\n')
        os._exit(97)
    return spec


class Points:
    def __init__(self, spec):
        self.stop, self.fail, self.used = spec.get('stop'), spec.get('fail'), set()

    def __call__(self, name):
        if name in self.used:
            return
        self.used.add(name)
        if self.stop and self.stop['at'] == name:
            part = self.stop['ready'] + '.part'
            with open(part, 'w') as handle:
                handle.write(str(os.getpid()))
            os.replace(part, self.stop['ready'])
            deadline = time.monotonic() + 60
            while not os.path.lexists(self.stop['go']):
                if time.monotonic() > deadline:
                    os._exit(97)
                time.sleep(0.002)
        if self.fail and self.fail['at'] == name:
            raise OSError(self.fail['errno'], os.strerror(self.fail['errno']))


def install(scope, spec):
    point = Points(spec)
    state = {'store': None, 'reads': 0, 'tmp': None, 'saving': False}
    real = {name: getattr(os, name) for name in ('open', 'read', 'write', 'fstat', 'stat', 'fsync', 'mkdir', 'rename', 'close')}

    def open_(path, flags, *args, **kwargs):
        fd = real['open'](path, flags, *args, **kwargs)
        if kwargs.get('dir_fd') is not None:
            if path == scope.STORE_NAME:
                state.update(store=fd, reads=0)
            elif flags & os.O_EXCL:
                state['tmp'] = fd
                try:
                    point('tmp-created')
                except BaseException:
                    real['close'](fd)
                    raise
        return fd

    def read(fd, size):
        if fd == state['store'] and state['reads'] == 0:
            state['reads'] = 1
            point('store-opened')
        return real['read'](fd, size)

    def fstat(fd):
        if fd == state['store'] and state['reads']:
            point('store-read')
        return real['fstat'](fd)

    def close(fd):
        if fd == state['store']:
            state['store'] = None
        return real['close'](fd)

    def stat(path, **kwargs):
        value = real['stat'](path, **kwargs)
        if isinstance(path, bytes) and kwargs.get('dir_fd') is not None:
            point('config-entry')
        return value

    def write(fd, data):
        point('write')
        if (spec.get('stop') or {}).get('at') == 'write-half' and 'write-half' not in point.used:
            done = real['write'](fd, data[:len(data) // 2])
            point('write-half')
            return done
        return real['write'](fd, data)

    def fsync(fd):
        if fd == state['tmp']:
            point('fsync-file')
            real['fsync'](fd)
            state['tmp'] = None
            point('after-fsync')
        else:
            point('fsync-dir')
            real['fsync'](fd)

    def mkdir(path, *args, **kwargs):
        if kwargs.get('dir_fd') is not None:
            point('mkdir')
        return real['mkdir'](path, *args, **kwargs)

    def rename(*args, **kwargs):
        point('rename')
        real['rename'](*args, **kwargs)
        point('after-rename')

    for name, function in (('open', open_), ('read', read), ('fstat', fstat), ('close', close), ('stat', stat),
                           ('write', write), ('fsync', fsync), ('mkdir', mkdir), ('rename', rename)):
        setattr(os, name, function)

    save, read_at = scope.save, scope.read_at

    def save_(*args):
        state['saving'] = True
        point('save-start')
        return save(*args)

    def read_at_(*args):
        if state['saving']:
            point('store-recheck')
        return read_at(*args)
    scope.save, scope.read_at = save_, read_at_

    if 'now' in spec:
        gmtime = time.gmtime
        time.gmtime = lambda *args: gmtime(*args) if args else gmtime(spec['now'])
    if 'euid_offset' in spec:
        geteuid = os.geteuid
        os.geteuid = lambda: geteuid() + spec['euid_offset']
    if 'realpath' in spec:
        os.path.realpath = lambda path, *args, **kwargs: os.path.abspath(path)
    if 'record' in spec:
        popen = scope.subprocess.Popen

        def started(argv, **kwargs):
            label = {sys.executable: 'secret-profiles.py', 'bash': 'diff-snapshot.sh'}.get(argv[0])
            if label is not None:
                line = {'label': label, 'argv_hex': [os.fsencode(item).hex() for item in argv],
                        'env_hex': {os.fsencode(key).hex(): os.fsencode(value).hex() for key, value in kwargs['env'].items()},
                        'new_session': kwargs.get('start_new_session', False)}
                with open(spec['record'], 'a') as handle:
                    handle.write(json.dumps(line) + '\n')
            return popen(argv, **kwargs)
        scope.subprocess.Popen = started


def main():
    script, hooks = sys.argv[1], sys.argv[2]
    with open(hooks, encoding='utf-8') as handle:
        spec = check(json.load(handle))
    with open(script, 'rb') as handle:
        tree = ast.parse(handle.read(), script)
    last = tree.body.pop()
    if not isinstance(last, ast.If):
        os._exit(97)
    sys.argv = [script] + sys.argv[3:]
    sys.path[0] = os.path.dirname(script)
    scope = types.ModuleType('__main__')
    scope.__file__ = script
    sys.modules['__main__'] = scope
    exec(compile(tree, script, 'exec'), scope.__dict__)
    install(scope, spec)
    exec(compile(ast.Module([last], []), script, 'exec'), scope.__dict__)


if __name__ == '__main__':
    main()
