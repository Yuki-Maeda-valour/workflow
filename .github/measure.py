"""Mac の旧版と Rust の値を測る(期待の有無によらず、全部の件を流して値を出す)。measure.py <diff_snapshot_contract>"""
import dataclasses, os, platform, sys, tempfile, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), 'native/ci')); sys.dont_write_bytecode = True
import check_diff_snapshot as C
from diff_snapshot_fixtures import launch_cwd as L, output_faults as O
binary, bad = sys.argv[1], 0
C.closed_env.close_process()
with tempfile.TemporaryDirectory(prefix='s3d593-measure-') as t:
    t = Path(t).resolve()
    for name, scene in L.SCENES.items():
        got = {}
        for side, command in (('旧版', ['bash', str(C.LEGACY)]), ('Rust', [binary])):
            root = t / name; root.mkdir(exist_ok=True)
            try:
                r, files, modes = L._one(name, root, command, legacy=C.LEGACY)
                f = lambda b: b.replace(os.fsencode(root), b'<r>').replace(os.fsencode(str(C.LEGACY)), b'<script>')
                got[side] = (r.returncode, f(r.stdout), f(r.stderr), sorted(k for k in files if k.endswith((b'.md', b'.patch'))))
            except Exception as e:
                got[side] = (type(e).__name__, str(e)[:300], b'', [])
        a, b = got['旧版'], got['Rust']
        print(f"{'同じ' if a == b else '違う'} {name}: Linux={scene['code']} 旧版={a[0]} Rust={b[0]} ファイル={a[3]}", flush=True)
        if a != b or a[0] != scene['code']:
            for side, v in got.items(): print('   ', side, 'out', v[1][-200:], 'err', v[2][-700:], v[3])
        root = t / (name + '-c'); root.mkdir()
        try: L.compare_case(name, root, binary, C.LEGACY, a[0]); print('    比較器: 一致')
        except Exception as e: bad += 1; print('    比較器: 不一致', type(e).__name__, str(e)[:900])
    O.UNMEASURED_ON_MAC = ()
    for case in O.cases():
        if case['mode'] not in ('mkdir', 'removed-precheck', 'removed-print-no-pwd'): continue
        if case['failure'] == 'full' and not Path('/dev/full').is_char_device(): print('作れない', case['id']); continue
        root = t / case['id']; root.mkdir()
        try: O.compare_case(case, C.Fixture(root), binary, C.LEGACY); print('一致', case['id'], case['code'])
        except Exception as e: bad += 1; print('不一致', case['id'], str(e)[:900])
    # 標準エラーを閉じたときに、旧版がどの行で止まるか(Mac)。Rust の値も並べる
    import subprocess
    for closed in (0, 1):
        for removed in (0, 1):
            for pwd in (1, 0):
                root = t / f'z{closed}{removed}{pwd}'; root.mkdir(); fx = C.Fixture(root); cwd = root / 'gone'; row = []
                for side, cmd in (('旧版', ['bash', str(C.LEGACY)]), ('旧版-x', ['bash', '-x', str(C.LEGACY)]), ('Rust', [binary])):
                    env = dict(fx.env); env.pop('PWD', None); cwd.mkdir(exist_ok=True)
                    if pwd: env['PWD'] = str(cwd)
                    tr = os.open(root / 'trace', os.O_WRONLY | os.O_CREAT | os.O_TRUNC); os.dup2(tr, 19)
                    if side == '旧版-x': env['BASH_XTRACEFD'] = '19'
                    def pre():
                        if closed: os.close(2)
                        if removed: os.rmdir(cwd)
                    p = subprocess.run([*cmd, '--cwd', str(fx.repo), '--precheck'], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, preexec_fn=pre, pass_fds=(19,) if side == '旧版-x' else ())
                    row.append((side, p.returncode, p.stdout[-200:], p.stderr[-300:] if not removed or closed else len(p.stderr)))
                    if side == '旧版-x' and p.returncode and closed: print('   追跡', (root / 'trace').read_bytes()[-1500:].decode('utf8', 'replace').replace(chr(10), chr(10) + '      '))
                    os.close(tr)
                print('閉じた' if closed else '開いた', '消えた' if removed else '在る', 'PWDあり' if pwd else 'PWDなし', row, flush=True)
print('測定の終わり', platform.platform(), '不一致', bad, flush=True)
