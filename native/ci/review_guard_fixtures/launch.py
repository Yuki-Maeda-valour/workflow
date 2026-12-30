"""R4V の比較の起動の補助。旧版と Rust の argv の先頭に、同じ形で置く。

  python3 -I -B launch.py <指定の JSON のパス>

指定の JSON: {"argv": [...], "env": {名: 値}, "fsize": 数, "umask": 数, "sigint": "ignore", "sigchld": "ignore",
"stdin"/"stdout"/"stderr": 付け替え, "cwd": パス, "remove_cwd": 真偽,
"chmod": [[パス, 権限]](今のフォルダへ移った後に変える)}。文字列は UTF-8 と surrogateescape。
環境の値の `{pid}` は、この番号(exec の後も同じ)に置き換える。
付け替え: close・full(`/dev/full`)・pipe-closed(読む側を閉じたパイプ)・dir(`/`)・null。
この補助の Python が変えた信号の扱い(SIGPIPE・SIGXFSZ の無視、SIGINT)は、既定へ戻してから、指定の扱いにする。
exec の失敗は終了値 113。
"""
import json
import os
import resource
import signal
import sys

EXEC_FAILED = 113


def text(value):
    return os.fsencode(value)


def open_target(mode):
    if mode == 'full':
        return os.open('/dev/full', os.O_WRONLY)
    if mode == 'dir':
        return os.open('/', os.O_RDONLY)
    if mode == 'null':
        return os.open('/dev/null', os.O_RDWR)
    if mode == 'pipe-closed':
        read_end, write_end = os.pipe()
        os.close(read_end)
        return write_end
    raise ValueError('未知の付け替え: %r' % mode)


def main():
    with open(sys.argv[1], 'r', encoding='utf-8', errors='surrogateescape') as handle:
        spec = json.load(handle)
    env = {text(k): text(v.replace('{pid}', str(os.getpid()))) for k, v in spec['env'].items()}
    redirects = {}
    names = ((0, 'stdin'), (1, 'stdout'), (2, 'stderr'))
    for number, key in names:
        if spec.get(key) and spec[key] != 'close':
            redirects[number] = open_target(spec[key])
    if spec.get('umask') is not None:
        os.umask(spec['umask'])
    if spec.get('fsize') is not None:
        resource.setrlimit(resource.RLIMIT_FSIZE, (spec['fsize'], resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
    resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))
    for number in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(number, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN if spec.get('sigint') == 'ignore' else signal.SIG_DFL)
    signal.signal(signal.SIGCHLD, signal.SIG_IGN if spec.get('sigchld') == 'ignore' else signal.SIG_DFL)
    for number, fd in redirects.items():
        os.dup2(fd, number)
        os.close(fd)
    for number, key in names:
        if spec.get(key) == 'close':
            os.close(number)
    if spec.get('cwd'):
        os.chdir(text(spec['cwd']))
        if spec.get('remove_cwd'):
            os.rmdir(text(spec['cwd']))
    for path, mode in spec.get('chmod', ()):
        os.chmod(text(path), mode)
    argv = [text(a) for a in spec['argv']]
    try:
        os.execve(argv[0], argv, env)
    except OSError:
        os._exit(EXEC_FAILED)


if __name__ == '__main__':
    main()
