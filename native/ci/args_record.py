"""偽のランナーへ渡る引数の記録(使い捨て。合否を決めない)。引数: <bash> <Rust の実行物> <作業フォルダ>
件ごとに、旧版と Rust の終了値と、起動ごとの引数の sha256 だけを出す。"""
import base64, hashlib, json, os, subprocess, sys
from pathlib import Path
bash, fixture, work = sys.argv[1], sys.argv[2], Path(sys.argv[3]).resolve()
script = Path('plugins/dev-workflow/skills/do-task/scripts/review-agent.sh').resolve()
FLAG = b'--ro'
# 字の途中のバイト・空白に見えるバイト・逆斜線を、フラグの前後に置いた並び
PIECES = [b'\xe3', b'\xe3\x81', b'\xc3\xa0', b'\xc2\x85', b'\xc2\xa0', b'\xe3\x80\x80', b'\xe3\\', b'\xe3\x81\\', b'\xa0', b'\x85', b'\xff', b'\xe3\x81\x82\\', b'\xf0\x9f\x98', b'\xe2\x80']
CASES = []
for p in PIECES:
    CASES += [b'x ' + p + b' --ro {prompt}', b'x --ro ' + p + b' {prompt}', b'x a' + p + b' --ro b' + p + b' {prompt}',
              b'x ' + p + b'--ro --ro {prompt}', b'x --ro' + p + b' --ro {prompt}', b'x ' + p + b'\t--ro {prompt} ' + p]
LOCALES = [{'LANG': 'en_US.UTF-8'}, {'LANG': 'ja_JP.UTF-8'}, {'LC_ALL': 'en_US.UTF-8'}, {'LC_CTYPE': 'UTF-8'}, {}]
RUNNER = '''#!%s
import hashlib, os, sys
with open(os.environ['REC'], 'a') as out:
    out.write(hashlib.sha256(b'\\0'.join(os.fsencode(a) for a in sys.argv[1:])).hexdigest()[:16] + ':' + str(len(sys.argv) - 1) + ' ')
print('{"verdict":"APPROVED","issues":[]}')
''' % sys.executable
work.mkdir(parents=True); (work/'bin').mkdir(); (work/'prompt.md').write_text('hello\n')
tool = work/'bin/x'; tool.write_text(RUNNER); tool.chmod(0o755)
import concurrent.futures
def one(job):
    number, command, place, names = job; row = {}
    for side in ('old', 'new'):
        box = work/f'r{number}-{place}-{side}'; box.mkdir(); (box/'home').mkdir()
        env = {'PATH': f'{work}/bin:{os.path.dirname(bash)}:/usr/bin:/bin:/usr/sbin:/sbin:{os.path.dirname(sys.executable)}', 'HOME': str(box/'home'), 'REC': str(box/'rec'), **names}
        head = [bash, str(script)] if side == 'old' else [fixture]
        done = subprocess.run([*map(os.fsencode, head), b'--runner', b'x', b'--command', command, b'--readonly-flag', FLAG, b'--prompt-file', os.fsencode(work/'prompt.md'), b'--cwd', os.fsencode(box), b'--log-file', os.fsencode(box/'log.md')],
                              env=env, cwd=box, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        row[side] = (done.returncode, (box/'rec').read_text().split() if (box/'rec').exists() else [])
        if done.returncode: row[side + '_stderr'] = done.stderr.decode(errors='backslashreplace').replace(str(box), '@BOX')[-400:]
    return number, place, row
jobs = [(number, command, place, names) for number, command in enumerate(CASES) for place, names in enumerate(LOCALES)]
with concurrent.futures.ThreadPoolExecutor(3) as pool:
    for number, place, row in pool.map(one, jobs):
        print(number, place, json.dumps(row), flush=True)
