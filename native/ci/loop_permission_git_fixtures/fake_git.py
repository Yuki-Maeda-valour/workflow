"""偽の `git`。起動のされ方を 1 行の JSON で記録し、決められた答えを返す。比較器が、起動の行を足して置く。

環境変数(この 2 つは記録から除く):
- `FAKE_GIT_LOG`: 記録を足すファイル。
- `FAKE_GIT_PLAN`: `{"index": {...}, "tree": {...}, "config": {...}, "settings": {...}, "other": {...}}`。中身は `out`(16 進)・`big`(足す大きさ)・`exit`・
  `kill`(信号の番号)・`sleep`(秒)・`hold`(標準出力を持ったまま残る子の秒数)・`real`(待った後に代わりに動かす、本物の `git` のパス)。
"""
import json
import os
import signal
import sys
import time

plan = json.loads(os.environ.get('FAKE_GIT_PLAN') or '{}')
stream = lambda fd: [os.fstat(fd).st_rdev == os.stat('/dev/null').st_rdev, oct(os.fstat(fd).st_mode & 0o170000)]


def opened(fd):
    try:
        os.fstat(fd)
    except OSError:
        return False
    return True


row = {'argv': [os.fsencode(word).hex() for word in sys.orig_argv[-len(sys.argv) + 1:]] if len(sys.argv) > 1 else [],
       'env': [[name.hex(), value.hex()] for name, value in os.environb.items() if not name.startswith(b'FAKE_GIT_')],
       'cwd': os.getcwd(), 'stdin': stream(0), 'stdout': stream(1)[1], 'stderr': stream(2), 'extra': [fd for fd in range(3, 64) if opened(fd)]}
with open(os.environ['FAKE_GIT_LOG'], 'a', encoding='ascii') as log:
    log.write(json.dumps(row) + '\n')
answer = plan.get('index' if 'ls-files' in sys.argv else 'tree' if 'ls-tree' in sys.argv else 'settings' if '--list' in sys.argv else 'config' if 'config' in sys.argv else 'other', {})
if answer.get('hold') and os.fork() == 0:
    time.sleep(answer['hold'])
    os._exit(0)
time.sleep(answer.get('sleep', 0))
if answer.get('real'):
    os.execv(answer['real'], ['git', *sys.argv[1:]])
sys.stdout.buffer.write(bytes.fromhex(answer.get('out', '')))
for _ in range(answer.get('big', 0)):
    sys.stdout.buffer.write(b'\0' * 65536)
sys.stdout.buffer.flush()
if answer.get('kill'):
    os.kill(os.getpid(), getattr(signal, answer['kill']))
sys.exit(answer.get('exit', 0))
