"""bounded.sh を並べて流し、進まなくなったら、どう見えるかを控えてから、FIFO を開いて閉じ直して起こす。
引数: <implement-guard.sh> <秒> <並べる数> <bash>"""
import glob, os, pathlib, subprocess, sys, tempfile, threading, time
src, seconds, width, bash = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
here = pathlib.Path(__file__).parent; LABEL = os.environ.get('LABEL', ''); hangs = 0; lock = threading.Lock(); first = threading.Lock()
def one(k):
    global hangs
    d = pathlib.Path(tempfile.mkdtemp(prefix=f'b{k}-')).resolve()
    p = subprocess.Popen([bash, str(here / 'bounded.sh'), src, str(d), str(seconds)], start_new_session=True)
    last, since = None, time.monotonic()
    while p.poll() is None:
        time.sleep(.5)
        try: now = (d / 'round').read_text()
        except OSError: continue
        if now != last: last, since = now, time.monotonic(); continue
        if time.monotonic() - since < 20: continue
        with lock: hangs += 1
        group = subprocess.run(['ps', '-axo', 'pid,ppid,pgid,stat,etime,command'], capture_output=True, text=True).stdout.splitlines()
        rows = [r for r in group if len(r.split()) > 3 and r.split()[2] == str(p.pid)]
        print(f'{LABEL} HANG {k} 番 {last.strip()} 回目: 20 秒進まない\n' + '\n'.join(r[:200] for r in rows), flush=True)
        if first.acquire(blocking=False):       # はじめの 1 回だけ、さらに 100 秒待って、自分では終わらないことを見る
            for r in rows:
                if 'ps -axo' not in r:   # dd がいなければ、bash のどこで待つかを見る
                    out = subprocess.run(['sample', r.split()[0], '1', '-mayDie'], capture_output=True, text=True).stdout
                    print('\n'.join(out[out.find('Call graph'):].splitlines()[:24]), flush=True)
            time.sleep(100)
            same = (d / 'round').read_text() == last
            print(f'{LABEL} さらに 100 秒後: {"まだ同じ回で止まっている" if same else "進んだ"}', flush=True)
        for f in glob.glob(str(d / 'config-stream-*')):
            if f.endswith('-over'): continue
            try: os.close(os.open(f, os.O_WRONLY | os.O_NONBLOCK))
            except OSError as e: print('起こせない', e)
        since = time.monotonic()
ts = [threading.Thread(target=one, args=(k,)) for k in range(width)]
[t.start() for t in ts]; [t.join() for t in ts]; print(f'{LABEL} BOUNDED 停止 合計 {hangs} 回')
