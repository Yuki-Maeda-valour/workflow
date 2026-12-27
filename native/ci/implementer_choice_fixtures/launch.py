#!/usr/bin/env python3
"""R4K の比較器の起動の補助: 標準入出力・umask・上限・信号の扱いを整えてから、対象へ `os.execve` で替わる。

    python3.10 -I -B launch.py <指定の JSON>

指定: `argv`・`env`(どちらも 16 進)と、省ける `redirect`(fd → `null`・`closed`・`full`・`broken`・`directory`)・
`umask`・`fsize`・`ignore`(無視にする信号の名前)。環境はデータで受け取るので、この補助の起動には影響しない。
"""
import json
import os
import resource
import signal
import sys


def main():
    with open(sys.argv[1], encoding='utf-8') as handle:
        spec = json.load(handle)
    for name in ('SIGPIPE', 'SIGXFSZ', 'SIGINT'):
        signal.signal(getattr(signal, name), signal.SIG_DFL)
    for name in spec.get('ignore', ()):
        signal.signal(getattr(signal, name), signal.SIG_IGN)
    if 'umask' in spec:
        os.umask(spec['umask'])
    for text, target in sorted(spec.get('redirect', {}).items()):
        fd = int(text)
        if target == 'closed':
            os.close(fd)
            continue
        if target == 'broken':
            read_end, new = os.pipe()
            os.close(read_end)
        elif target == 'directory':
            new = os.open('/', os.O_RDONLY)
        else:
            new = os.open({'null': os.devnull, 'full': '/dev/full'}[target], os.O_RDWR)
        os.dup2(new, fd)
        if new != fd:
            os.close(new)
    if 'fsize' in spec:
        resource.setrlimit(resource.RLIMIT_FSIZE, (spec['fsize'], spec['fsize']))
    argv = [bytes.fromhex(item) for item in spec['argv']]
    os.execve(argv[0], argv, {bytes.fromhex(key): bytes.fromhex(value) for key, value in spec['env'].items()})


if __name__ == '__main__':
    main()
