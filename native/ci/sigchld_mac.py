"""SIGCHLD を無視した起動で、失敗する品質コマンド(終了 3)の run-checks を、旧版と Rust で 20 回ずつ流して測る。使い方: <repo> <実行ファイル> [回数]"""
import collections, json, os, shutil, sys, tempfile
from pathlib import Path
R, FX, N = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 20
sys.dont_write_bytecode = True
sys.path[:0] = [R + '/native/ci', R + '/native/ci/review_guard_fixtures', R + '/scripts']
import harness, repos
os.umask(0o022)
harness.tool_requirements()
base = os.path.realpath(tempfile.mkdtemp(prefix='r4v3-sigchld-'))
seen = {}
try:
    slot = harness.Slot(base, 0, harness.Tools(Path(base)), repos.templates()); w = slot.work
    for side in ('old', 'new'):
        for signal in ('default', 'ignore'):
            count = collections.Counter()
            for _ in range(N):
                slot.load('mini-sealed')
                plan = w.write('plan.json', json.dumps({'commands': [{'name': 'x', 'argv': ['sh', '-c', 'echo bad; exit 3']}]}))
                out = w.root / 'checks.json'
                step = harness.Step(w.later('run-checks', '--checks-file', str(plan), '--expect-checks-sha256', w.sha(plan), '--timeout', '30', '--out', str(out)), raw=True, calls=False, launch={'sigchld': signal})
                got = harness.run_side(side, step, w, FX)
                receipt = [(x['exit_code'], x.get('error')) for x in w.json(out)['results']] if out.exists() else None
                count[(got.code, str(receipt), len(os.listdir(slot.aux / 'tmp')), b'BAD' if got.err is None else got.err.split(b'\n')[0][:60])] += 1
            seen[side, signal] = count
            print(f'SIGCHLD の測定: {side} {signal} {N} 回: ' + ' / '.join(f'{key} × {number}' for key, number in count.items()), flush=True)
finally:
    shutil.rmtree(base)
one = {key: [item[:3] for item in value] for key, value in seen.items()}
same = one['old', 'ignore'] == one['new', 'ignore'] == one['old', 'default'] == one['new', 'default'] and all(len(value) == 1 for value in one.values())
print('SIGCHLD の測定: ' + ('全部一致' if same else '違いがある(管理担当へ質問する)'))
sys.exit(0 if same else 1)
