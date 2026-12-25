#!/usr/bin/env python3
"""R4L の比較器の起動の入口。`run_command` が、本家 3.10.11 を `-I` と最小の環境で起動する。

    python3.10 -I -B loop_startup_launch.py <指定の JSON のパス> [--stage2]

指定(JSON)は、事例の環境(`env`)・引数(`argv`)・作業場所(`cwd`)・標準入出力の向き先・上限・信号・`strace` の引数を持つ。
事例の環境は、データで受け取り、`os.execve` で対象へそのまま渡す(入口自身の起動が、事例の環境変数の影響を受けないように)。
`strace` の事例は、準備をしてから `strace` へ exec する(1 段)。`ulimit -f` と `SIGINT` の止めを使う事例だけ 2 段にする: 1 段目が `strace` へ exec し、
`strace` が 2 段目(`--stage2`)を起動し、2 段目が準備をして対象へ exec する(`strace` の記録のファイルが `ulimit -f` に当たらないように。
`strace` は、自分の保留の信号を、起動する子へ渡さないため)。

準備: 標準入出力の向き先・`RLIMIT_FSIZE`・umask・止めている信号の集まり(空にする)・`SIGPIPE` と `SIGXFSZ`(既定へ戻す)・`SIGINT`
(事例が無視を求めるときだけ無視)・`SIGPIPE`(事例が無視を求めるときだけ無視)。Python の入口が立てた無視を、対象へ受け継がせないため。
事例が求めるときだけ、`SIGINT` を止め(`sigint_blocked`)、止めた後に自分のプロセスへ `SIGINT` を 1 回送る(`sigint_pending`)。止めも保留も `exec` で受け継がれる。
事例が求めるときだけ、アドレスの乱数化を止める(`no_randomize`。Linux だけ)。止めは `exec` で `strace` と対象へ受け継がれる。止められなければ、対象を起動せずに失敗する。
このファイルは、ほかのプロセスへ信号を送る処理・生死の確かめ・疑似端末を読む処理を持たない。疑似端末は、窓の大きさを決めて従側を fd 1 にし、
主側を閉じずに対象へ受け継がせる(誰も読まない)。
"""
import fcntl
import json
import os
import resource
import signal
import struct
import sys
import termios


def target(kind, fd, directory_fds):
    """標準入出力の 1 本を `kind` の向き先にする。"""
    if kind in (None, 'pipe', 'null'):
        if kind == 'null':
            os.dup2(os.open(os.devnull, os.O_RDWR), fd)
        return
    if kind == 'full':
        os.dup2(os.open('/dev/full', os.O_WRONLY), fd)
    elif kind == 'closedpipe':
        read_end, write_end = os.pipe()
        os.close(read_end)
        os.dup2(write_end, fd)
    elif kind.startswith('file:'):
        os.dup2(os.open(kind[5:], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), fd)
    elif kind.startswith('fifo:'):
        # 待たずに書くパイプ(比較器が作って詰めた名前つきのパイプ)。`O_NONBLOCK` は、対象へ受け継がれる。
        os.dup2(os.open(kind[5:], os.O_WRONLY | os.O_NONBLOCK), fd)
    elif kind.startswith('dir:'):
        os.dup2(os.open(kind[4:], os.O_RDONLY), fd)
    elif kind.startswith('pty:'):
        columns = int(kind[4:])
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 24, columns, 0, 0))
        os.set_inheritable(master, True)
        os.dup2(slave, fd)
    else:
        raise SystemExit('未知の向き先: ' + kind)


ADDR_NO_RANDOMIZE = 0x0040000
PERSONALITY_QUERY = 0xffffffff


def stop_randomizing(personality=None):
    """`personality(ADDR_NO_RANDOMIZE)` を立て、読み返して確かめる。"""
    if personality is None:
        import ctypes
        personality = ctypes.CDLL(None).personality
        personality.argtypes, personality.restype = [ctypes.c_ulong], ctypes.c_int
    now = personality(PERSONALITY_QUERY)
    if now != -1:
        personality(now | ADDR_NO_RANDOMIZE)
        now = personality(PERSONALITY_QUERY)
    if now == -1 or not now & ADDR_NO_RANDOMIZE:
        raise SystemExit('アドレスの乱数化を止められない(personality が使えない。docker では --security-opt seccomp=unconfined が要る)')


def main():
    spec = json.load(open(sys.argv[1], encoding='utf-8'))
    two_stage = bool(spec.get('strace')) and (spec.get('fsize') is not None or bool(spec.get('sigint_blocked')))
    if two_stage and '--stage2' not in sys.argv:
        argv = spec['strace'] + [sys.executable, '-I', '-B', os.path.abspath(__file__), sys.argv[1], '--stage2']
        os.execv(argv[0], argv)
    if spec.get('no_randomize'):
        stop_randomizing()
    if spec.get('cwd'):
        os.chdir(spec['cwd'])
    for name, fd in (('stdin', 0), ('stdout', 1), ('stderr', 2)):
        target(spec.get(name), fd, None)
    if spec.get('fsize') is not None:
        resource.setrlimit(resource.RLIMIT_FSIZE, (spec['fsize'], spec['fsize']))
    if spec.get('umask') is not None:
        os.umask(spec['umask'])
    signal.pthread_sigmask(signal.SIG_SETMASK, [])
    for number in (signal.SIGPIPE, signal.SIGXFSZ, signal.SIGINT):
        signal.signal(number, signal.SIG_DFL)
    if spec.get('sigint_ignore'):
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    if spec.get('sigpipe_ignore'):
        # `loop.sh` の親が `SIGPIPE` を無視にして起動した場合(無視は `exec` で受け継がれる)。
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    if spec.get('sigint_blocked'):
        signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGINT])
        if spec.get('sigint_pending'):
            # 送る先は自分だけ。止めてあるので、この入口は終わらず、保留のまま対象へ渡る。
            os.kill(os.getpid(), signal.SIGINT)
    env = {key: value for key, value in spec['env'].items()}
    if spec.get('strace') and not two_stage:
        # 1 段: 準備の後、`strace` へ exec し、`strace` が対象を起動する。`strace` の注入の `when=` は、スレッドごとに数える
        # (新しいスレッドは 0 から数える)。準備のための Python を `strace` の下に置くと、その Python の系呼出しが、小さい `when=` に先に当たる。
        os.execve(spec['strace'][0], spec['strace'] + spec['argv'], env)
    os.execve(spec['argv'][0], spec['argv'], env)


if __name__ == '__main__':
    main()
