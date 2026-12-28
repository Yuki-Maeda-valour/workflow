"""止まったプロセスの群の記録(#589)。比較器が時間切れの群を止める直前に呼び、どこで止まったかを文にする。

- 合否は決めない。集められない項目は、その理由を書いて先へ進む(記録の失敗で、元の不合格を隠さない)。
- 道具ごとに期限を置く。全体は TOTAL 秒を超えない(止まったプロセスを調べて、比較器まで止まらないため)。
- 見るのは、渡した群(pgid)のプロセスと、その子孫だけ。
"""
import concurrent.futures
import os
import subprocess
import sys
import tempfile
import time

TOOL = 15           # 道具 1 回の期限(秒)
TOTAL = 40          # 全体の期限(秒)
LIMIT = 12000       # 1 項目の文字数の上限(超えた分は、落とした文字数を書く)
MOST = 12           # くわしく調べるプロセスの数の上限
SAMPLE = ['/usr/bin/sample']     # Mac の道具。どの関数の中で待っているかを出す
PS = ['ps', '-axww', '-o', 'pid=,ppid=,pgid=,stat=,etime=,wchan=,command=']


def run(argv, timeout=TOOL):
    """道具を期限つきで流し、出力の文を返す。失敗も文にする。期限が来たら、止められなくても戻る(sudo の子は root で
    動くので、kill が拒まれる)。出力はファイルで受ける(パイプだと、残った子を待つことになる)。"""
    with tempfile.TemporaryFile() as out:
        try:
            child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        except OSError as error:
            return f'({argv[0]}: {error.strerror})'
        try:
            code = child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                child.kill()
            except PermissionError:
                return f'({argv[0]}: {timeout} 秒で終わらない。止める権限も無い)'
            try:
                child.wait(timeout=1)       # カーネルの中で待つ子は、kill しても終わらないことがある
            except subprocess.TimeoutExpired:
                return f'({argv[0]}: {timeout} 秒で終わらない。止めても終わらない)'
            return f'({argv[0]}: {timeout} 秒で終わらない)'
        out.seek(0)
        text = out.read().decode('utf-8', 'backslashreplace').rstrip()
    return text if code == 0 else f'({argv[0]}: 終了 {code})\n{text}'


def cut(text, limit=LIMIT):
    return text if len(text) <= limit else f'{text[:limit]}\n(残り {len(text) - limit} 文字を省いた)'


def parse(listing):
    """ps の行を (pid, ppid, pgid, 行) にする。読めない行は飛ばす。"""
    rows = []
    for line in listing.splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and all(p.isdigit() for p in parts[:3]):
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), line.strip()))
    return rows


def members(rows, pgid):
    """群のプロセスと、その子孫(別の群へ移った子も含む)。"""
    found = {pid for pid, _, group, _ in rows if group == pgid}
    grown = True
    while grown:
        more = {pid for pid, parent, _, _ in rows if parent in found} - found
        found |= more
        grown = bool(more)
    return [row for row in rows if row[0] in found]


def read_proc(pid, name):
    try:
        with open(f'/proc/{pid}/{name}', encoding='utf-8', errors='backslashreplace') as handle:
            return handle.read().strip()
    except OSError as error:
        return f'(読めない: {error.strerror})'


def linux_detail(pid):
    lines = [f'{name}: {read_proc(pid, name)}' for name in ('wchan', 'syscall', 'stack')]
    try:
        for fd in sorted(os.listdir(f'/proc/{pid}/fd'), key=int):
            try:
                lines.append(f'fd {fd}: {os.readlink(f"/proc/{pid}/fd/{fd}")}')
            except OSError as error:
                lines.append(f'fd {fd}: (読めない: {error.strerror})')
    except OSError as error:
        lines.append(f'fd: (読めない: {error.strerror})')
    return '\n'.join(lines)


def sample(pid):
    """Mac の `sample`。利用者の権限で取れなければ、パスワードの要らない sudo(CI の機械)で 1 回だけ取り直す。"""
    # 出力先を渡さないと、/tmp に記録のファイルが残る。
    with tempfile.TemporaryDirectory() as folder:
        notes = []
        for number, prefix in enumerate(([], ['sudo', '-n'])):
            target = os.path.join(folder, str(number))
            notes.append(run([*prefix, *SAMPLE, str(pid), '1', '10', '-mayDie', '-file', target]))
            try:
                with open(target, encoding='utf-8', errors='backslashreplace') as handle:
                    text = handle.read().strip()
            except OSError as error:
                notes.append(f'(記録を読めない: {error.strerror})')
                continue
            if text:
                return text
    return '\n'.join(notes)


def tasks_for(pid):
    """1 つのプロセスについて集める項目(名前, 関数)。"""
    if sys.platform == 'darwin':
        return [('sample', lambda: sample(pid)),
                ('lsof', lambda: run(['/usr/sbin/lsof', '-nP', '-w', '-p', str(pid)]))]
    return [('proc', lambda: linux_detail(pid))]


def report(pgid):
    """群 pgid の記録の文。例外を投げない。"""
    try:
        return build(pgid)
    except Exception as error:  # noqa: BLE001  記録の失敗で、元の不合格を隠さない
        return f'(記録を作れない: {type(error).__name__}: {error})'


def build(pgid):
    started = time.monotonic()
    listing = run(PS)
    rows = members(parse(listing), pgid)
    out = [f'止まった群 {pgid} の記録(pid ppid pgid 状態 経過 待ち先 コマンド)']
    if rows:
        out += [row[3] for row in rows]
    else:           # 機械全体の一覧は出さない(関係のないプロセスの引数が混ざる)。ps が失敗したら、その文だけを足す
        out.append('(群のプロセスが見えない)')
        out += listing.splitlines()[:1] if listing.startswith('(') else []
    if len(rows) > MOST:
        out.append(f'(くわしく調べるのは、{len(rows)} 個のうち {MOST} 個)')
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    jobs = [(row[0], name, pool.submit(work)) for row in rows[:MOST] for name, work in tasks_for(row[0])]
    for pid, name, job in jobs:
        left = TOTAL - (time.monotonic() - started)
        try:
            text = job.result(timeout=max(left, 0))
        except concurrent.futures.TimeoutError:
            job.cancel()
            text = f'(全体の期限 {TOTAL} 秒に当たった)'
        except Exception as error:  # noqa: BLE001  1 項目の失敗で、一覧とほかの項目を捨てない
            text = f'(集められない: {type(error).__name__}: {error})'
        out += [f'-- {pid} {name}', cut(text)]
    pool.shutdown(wait=False, cancel_futures=True)
    out.append(f'(記録に {time.monotonic() - started:.1f} 秒)')
    return '\n'.join(out)
