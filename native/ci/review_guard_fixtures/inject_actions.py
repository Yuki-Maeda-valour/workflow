"""R4V(#590・#591・#592)の比較で、決まった地点に起こす変化(動作)の実行。

旧版の包み(`wrap.py`)と比較器(`harness.py`)が同じ関数を使う。検査専用の入口 `examples/review_guard_contract.rs` は、同じ
取り決めを Rust で実装する(`review_guard/inject.rs`)。

- 動作は辞書 1 つ。`action` の名前と欄は `perform` のとおり。パスは UTF-8 + surrogateescape。
- `fingerprint` は、動作の前と後の値の書き方。旧版と Rust の記録を文字のまま比べる。
"""
import hashlib
import os
import shutil
import signal
import stat

# パスを持たない動作。値は `-`。`errno`・`clock` は地点の側(包み)が行う。
NO_PATH = ('errno', 'clock', 'sigint', 'sigterm')


def fingerprint(path):
    try:
        info = os.lstat(path)
    except OSError:
        return 'absent'
    mode = '%04o' % stat.S_IMODE(info.st_mode)
    if stat.S_ISREG(info.st_mode):
        try:
            with open(path, 'rb') as handle:
                digest = hashlib.sha256()
                for block in iter(lambda: handle.read(1 << 20), b''):
                    digest.update(block)
        except OSError:
            return 'file:%s:unreadable' % mode
        return 'file:%s:%s' % (mode, digest.hexdigest())
    if stat.S_ISLNK(info.st_mode):
        return 'symlink:' + os.fsencode(os.readlink(path)).hex()
    if stat.S_ISDIR(info.st_mode):
        try:
            return 'dir:%s:%d' % (mode, len(os.listdir(path)))
        except OSError:
            return 'dir:%s:unreadable' % mode
    if stat.S_ISFIFO(info.st_mode):
        return 'fifo:' + mode
    return 'other'


def value(action):
    if action['action'] in NO_PATH:
        return '-'
    text = fingerprint(action['path'])
    if action['action'] == 'rename':
        text += '|' + fingerprint(action['to'])
    return text


def perform(action):
    kind = action['action']
    path = action.get('path')
    if kind == 'write':
        with open(path, 'wb') as handle:
            handle.write(bytes.fromhex(action['data_hex']))
    elif kind == 'append':
        with open(path, 'ab') as handle:
            handle.write(bytes.fromhex(action['data_hex']))
    elif kind == 'remove':
        os.remove(path)
    elif kind == 'rmtree':
        shutil.rmtree(path)
    elif kind == 'rename':
        os.rename(path, action['to'])
    elif kind == 'chmod':
        os.chmod(path, action['mode'])
    elif kind == 'symlink':
        os.symlink(action['to'], path)
    elif kind == 'mkdir':
        os.mkdir(path)
    elif kind == 'mkfifo':
        os.mkfifo(path)
    elif kind == 'utime':
        os.utime(path, ns=(action['mtime_ns'], action['mtime_ns']))
    elif kind == 'sigint':
        os.kill(os.getpid(), signal.SIGINT)
    elif kind == 'sigterm':
        os.kill(os.getpid(), signal.SIGTERM)
    else:
        raise ValueError('未知の動作: ' + kind)
