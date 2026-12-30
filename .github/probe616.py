"""確かめ専用(#616)。R4C の自己検査と群 E25 だけを流し、どの場面も旧版と Rust の値を 1 行ずつ出す。probe616.py <adopt> <diff_snapshot>"""
import importlib.util, platform, shutil, subprocess, sys, unittest
from pathlib import Path
sys.path.insert(0, 'native/ci'); sys.dont_write_bytecode = True
s = importlib.util.spec_from_file_location('cac616', 'native/ci/check_adopt_candidate.py'); m = importlib.util.module_from_spec(s); sys.modules['cac616'] = m; s.loader.exec_module(m)
m.FIXTURE, m.DS_FIXTURE, m.OLD_PYTHON = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.executable)
print('機械', platform.platform(), platform.machine(), sys.version.split()[0], subprocess.getoutput('git --version'), subprocess.getoutput('bash --version | head -1'), flush=True)
bad = 0
s = importlib.util.spec_from_file_location('r4c_comparator_tests', 'native/ci/test_adopt_candidate.py'); t = importlib.util.module_from_spec(s); sys.modules[s.name] = t; s.loader.exec_module(t)
r = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromModule(t)); bad += not r.wasSuccessful() or bool(r.skipped)
print('自己検査', r.testsRun, '合格' if not bad else '不合格', flush=True)
print('旧Python', m.verify_old_python(m.OLD_PYTHON), 'errno', m.verify_errno_baseline(m.OLD_PYTHON), flush=True)
real = m.run_unreadable
def logged(argv, kind, cwd, style, change, **kw):
    out = real(argv, kind, cwd, style, change, **kw)
    print('値', '旧版' if 'python' in argv[0].lower() else 'Rust', kind, cwd, style, change and (change[0], oct(change[1])), out[0], out[1][:120].decode(errors='replace'), repr(out[2].decode(errors='replace'))[:400], flush=True)
    if out[0] == 1: print('全文', out[2].decode(errors='replace'), '全文の終わり', flush=True)
    return out
m.run_unreadable = logged
r = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.loadTestsFromNames(['test_e25_unreadable_places'], m.Contract)); m.print_tally()
e25 = r.wasSuccessful(); bad += not e25
print('E25', '合格' if e25 else '不合格', flush=True)
# 認めた差の 2 件も、比較器の個別期待で合格していること。
tally = m.TALLY; ok = tally['approved_old_match'] == tally['approved_native_match'] == 2 and len(m.APPROVED_DIFFERENCE_RUN) == 2 and not m.NOT_RUN; bad += not ok
print('認めた差の 2 件', '合格' if ok else '不合格', m.NOT_RUN, flush=True)
print('測定の終わり 不合格', int(bad), flush=True)
sys.exit(bool(bad))
