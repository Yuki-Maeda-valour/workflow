# 確かめ専用: 準備を 1 回だけして、比較器の run_case を時間まで繰り返す(判定は比較器のまま。不合格でも続ける)
# 使い方: loop.py <実行物> <旧版の python> <秒> <出力> <ケース>...
import importlib.util, json, os, shutil, signal, sys, tempfile, time, traceback
from pathlib import Path
sys.dont_write_bytecode = True
signal.signal(signal.SIGINT, signal.default_int_handler); signal.signal(signal.SIGQUIT, signal.SIG_DFL)  # 背景で動かすと無視が渡るので戻す
binary, python, seconds, out, names = sys.argv[1], sys.argv[2], float(sys.argv[3]), sys.argv[4], sys.argv[5:]
p = Path(__file__).resolve().parent.parent / 'native/ci/check_r4n.py'
spec = importlib.util.spec_from_file_location('check_r4n_probe', p)
m = importlib.util.module_from_spec(spec); sys.modules['check_r4n_probe'] = m; spec.loader.exec_module(m)
temp = Path(tempfile.mkdtemp(prefix=m.TEMP_PREFIX)); bad = 0
try:
    ctx = m.build_context(temp, binary, python); m.check_shim(ctx); m.check_fakes(ctx)
    cases = {c.name: c for c in m.all_cases() if c.name in names}; assert len(cases) == len(names)
    end, i = time.monotonic() + seconds, 0
    with open(out, 'w') as f:
        while time.monotonic() < end:
            case = cases[names[i % len(names)]]; i += 1; s = time.monotonic(); at = len(ctx.notes); why = None
            try: m.run_case(ctx, case)
            except m.Failure as e: why = str(e)
            except Exception: why = traceback.format_exc()
            bad += why is not None
            if i == bad == 4: seconds = end = 0  # 始めの 4 組が全部不合格なら、測り方の誤りとみて止める
            notes = [n for n in ctx.notes[at:] if '測り直し' in n]
            f.write(json.dumps({'case': case.name, 'sec': round(time.monotonic() - s, 1), 'bad': why, 'notes': notes}, ensure_ascii=False) + '\n'); f.flush()
finally:
    shutil.rmtree(temp, ignore_errors=True)
print(f'{out}: {i} 組・不合格 {bad} 組')
