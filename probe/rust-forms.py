# D の測り: sigint-child-group2 と同じ場面で、Rust の検査入口の群へ SIGINT を 2 回送り、標準エラーだけを集める(比べない)。
# 使い方: rust-forms.py <実行物> <旧版の python> <出力 JSONL> <秒> <間隔(ミリ秒)の一覧> [rust|old]
import importlib.util, json, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
sys.dont_write_bytecode = True
signal.signal(signal.SIGINT, signal.default_int_handler); signal.signal(signal.SIGQUIT, signal.SIG_DFL)  # 背景で動かすと無視が渡るので戻す
binary, python, out, seconds, gaps = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]), [float(g) for g in sys.argv[5].split(',')]
side = sys.argv[6] if len(sys.argv) > 6 else 'rust'
spec = importlib.util.spec_from_file_location('r4nx', Path(__file__).resolve().parent.parent / 'native/ci/check_r4n.py')
m = importlib.util.module_from_spec(spec); sys.modules['r4nx'] = m; spec.loader.exec_module(m)
temp = Path(tempfile.mkdtemp(prefix='r4n-forms-'))
begin, index = time.monotonic(), 0
try:
    ctx = m.build_context(temp, binary, python)
    case = next(c for c in m.all_cases() if c.name == 'sigint-child-group2')
    env, marks = m.case_env(ctx, case), m.case_marks(ctx, case)
    argv = [m.resolve(ctx, arg, marks) for arg in case.argv]
    m.prepare_world(ctx, case)
    checked = m.safety(ctx, case, env, argv)
    mark = temp / 'marks' / 'mark'
    with open(out, 'a') as sink:
        while time.monotonic() - begin < seconds:
            gap = gaps[index % len(gaps)]; index += 1
            command, launcher_env, _ = m.launch_parts(ctx, case, side, env, argv, checked, ...)
            p = subprocess.Popen(command, cwd=str(temp), env=launcher_env, start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            deadline = time.monotonic() + 60
            while not mark.exists():
                if p.poll() is not None or time.monotonic() > deadline: raise SystemExit('待ちに入らない')
                time.sleep(0.002)
            time.sleep(m.SIGNAL_DELAY)
            m.support_proc.signal_group(p.pid, signal.SIGINT, reap=p.poll)
            due = time.perf_counter() + gap / 1000
            while time.perf_counter() < due: pass
            late = p.poll() is not None  # 2 回目の前に終わっていた回。送っても標準エラーは変わらないので送らない
            if not late:
                try: m.support_proc.signal_group(p.pid, signal.SIGINT, reap=p.poll)  # Mac は終わった群へ EPERM を返す
                except ProcessLookupError: late = True
            stdout, stderr = p.communicate(timeout=60)
            left = m.support_proc.cleanup(temp, records=sorted(ctx.fakes.procs.glob('*.json')))
            if left: raise SystemExit(f'残った: {left}')
            for path in ctx.fakes.procs.glob('*.json'): path.unlink()
            sink.write(json.dumps({'gap': gap, 'late': late, 'code': p.returncode, 'stdout': stdout.hex(),
                                   'stderr': stderr.replace(str(temp).encode(), b'@TEMP@').hex()}) + '\n')
finally:
    shutil.rmtree(temp, ignore_errors=True)
