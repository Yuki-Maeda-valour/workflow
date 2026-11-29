"""R4H-1(#550)の比較の起動の補助。旧版と Rust の argv の先頭に同じ形で置く。

  python3 -I -B launch.py <指定の JSON のパス>

指定の JSON: {"argv": [...], "env": {名: 値}, "pid_file": パス, "umask": 数, "fsize": 数, "core": 数, "sigint": "ignore",
"stdin"/"stdout"/"stderr": 付け替え, "cwd": パス, "remove_cwd": 真偽, "sender": {...}, "create": [パス]}(文字列は UTF-8 と
surrogateescape で読む)。順序:

1. pid をファイルに書いて閉じる(`RLIMIT_FSIZE` を下げる前)。
2. 使う fd を開く(付け替え・送り手のパイプ)。
3. `umask`・`RLIMIT_FSIZE`・`RLIMIT_CORE`(信号で落ちる旧版の場面でコアを残さない)・信号の扱い・標準入出力の付け替え・
   今のフォルダ(作って移り、`remove_cwd` なら消す)。
   この補助の Python が変えた信号の扱い(`SIGPIPE`・`SIGXFSZ` の無視、`SIGINT` の `default_int_handler`)は既定へ戻す
   (`sigint` が `ignore` なら `SIGINT` だけ無視にする)。
4. 同じ pid のまま `os.execve`(環境は指定の `env` をそのまま渡す。`os.environ` は使わない)。

付け替え: `close`(閉じる)・`dir`(`/` を読み取りで開く)・`full`(`/dev/full`)・`pipe-closed`(読む側を閉じたパイプ)・
`nonblock-full`(待たずに書くパイプを 1 バイトずつ EAGAIN まで満たした書く側。読む側は exec で閉じない fd として残す)・
`null`(`/dev/null`)。

送り手(`sender`: {"delay_ms": 数, "result": パス, "keep_write_end": 真偽}): exec で閉じるパイプを作ってから分ける。送り手は、
受け継いだ書く側を最初に閉じ(`keep_write_end` は自己検査用の閉じ忘れ)、読む側だけを残して fd 0〜2 を `/dev/null` へ付け替え、
ほかの fd をすべて閉じる。読む側の EOF(exec で書く側が閉じた印)を最大 10 秒待ち、`delay_ms` だけ待ち、親(exec した子)が
まだ親かを `getppid()` で確かめてから、`SIGINT` を 1 回送る。結果(`sent`・`timeout`・`orphan`)を `result` に書き、
`os._exit` の決まった終了コードで終わる。

exec の失敗は終了コード `EXEC_FAILED`(旧版と Rust のどちらも返さない値)。
"""
import json
import os
import resource
import select
import signal
import sys
import time

EXEC_FAILED = 113
SENDER_WAIT = 10.0


def text(value):
    return os.fsencode(value) if isinstance(value, str) else value


def write_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def open_target(mode, fd_number):
    if mode == 'dir':
        return os.open('/', os.O_RDONLY)
    if mode == 'full':
        return os.open('/dev/full', os.O_WRONLY)
    if mode == 'null':
        return os.open('/dev/null', os.O_RDWR)
    if mode == 'pipe-closed':
        read_end, write_end = os.pipe()
        os.close(read_end)
        return write_end
    if mode == 'nonblock-full':
        read_end, write_end = os.pipe()
        os.set_blocking(write_end, False)
        while True:
            try:
                os.write(write_end, b'.')
            except BlockingIOError:
                break
        os.set_inheritable(read_end, True)
        return write_end
    raise ValueError('未知の付け替え: %r' % mode)


def sender_main(read_end, spec, parent, kept=None):
    """分けた送り手の本体。戻らない。"""
    result = spec['result']
    try:
        devnull = os.open('/dev/null', os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(devnull, fd)
        keep = {0, 1, 2, read_end} | ({kept} if kept is not None else set())
        for fd in range(3, 1024):
            if fd not in keep:
                try:
                    os.close(fd)
                except OSError:
                    pass
        deadline = time.monotonic() + SENDER_WAIT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                outcome = 'timeout'
                break
            ready, _, _ = select.select([read_end], [], [], left)
            if ready and os.read(read_end, 1) == b'':
                outcome = None
                break
        if outcome is None:
            time.sleep(spec['delay_ms'] / 1000.0)
            if os.getppid() != parent:
                outcome = 'orphan'
            else:
                try:
                    os.kill(parent, signal.SIGINT)
                except OSError:
                    pass
                outcome = 'sent'
        write_file(result, outcome.encode())
    finally:
        os._exit(0)


def main():
    with open(sys.argv[1], 'r', encoding='utf-8', errors='surrogateescape') as handle:
        spec = json.load(handle)
    # 1. pid(`create` は pid を名前に含むファイルを前もって作る。一時ファイルの名前が既にある場面)
    if spec.get('pid_file'):
        write_file(spec['pid_file'], str(os.getpid()).encode())
    for path in spec.get('create', ()):
        write_file(text(path.replace('{pid}', str(os.getpid()))), b'')
    # 2. fd
    redirects = {}
    for number, key in ((0, 'stdin'), (1, 'stdout'), (2, 'stderr')):
        mode = spec.get(key)
        if mode and mode != 'close':
            redirects[number] = open_target(mode, number)
    sender = spec.get('sender')
    if sender:
        read_end, write_end = os.pipe()  # どちらも exec で閉じる fd
        parent = os.getpid()
        child = os.fork()
        if child == 0:
            if not sender.get('keep_write_end'):
                os.close(write_end)
                sender_main(read_end, sender, parent)
            sender_main(read_end, sender, parent, kept=write_end)  # 自己検査用: 書く側を閉じ忘れた送り手
        os.close(read_end)
    # 3. umask・RLIMIT_FSIZE・信号・付け替え・今のフォルダ
    if spec.get('umask') is not None:
        os.umask(spec['umask'])
    if spec.get('fsize') is not None:
        resource.setrlimit(resource.RLIMIT_FSIZE, (spec['fsize'], resource.getrlimit(resource.RLIMIT_FSIZE)[1]))
    if spec.get('core') is not None:
        resource.setrlimit(resource.RLIMIT_CORE, (spec['core'], resource.getrlimit(resource.RLIMIT_CORE)[1]))
    for number in (signal.SIGPIPE, signal.SIGXFSZ):
        signal.signal(number, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN if spec.get('sigint') == 'ignore' else signal.SIG_DFL)
    for number, fd in redirects.items():
        os.dup2(fd, number)
        os.close(fd)
    for number, key in ((0, 'stdin'), (1, 'stdout'), (2, 'stderr')):
        if spec.get(key) == 'close':
            os.close(number)
    if spec.get('cwd'):
        cwd = text(spec['cwd'])
        os.makedirs(cwd, exist_ok=True)
        os.chdir(cwd)
        if spec.get('remove_cwd'):
            os.rmdir(cwd)
    # 4. exec
    argv = [text(a) for a in spec['argv']]
    env = {text(k): text(v) for k, v in spec['env'].items()}
    try:
        os.execve(argv[0], argv, env)
    except OSError:
        os._exit(EXEC_FAILED)


if __name__ == '__main__':
    main()
