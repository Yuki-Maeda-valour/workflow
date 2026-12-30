# 診断: C-child-state を 4 回流し、品質コマンドの生の出力の、両版で違う行だけを出す。旧 Python の深さの動きも測る
import os,sys,shutil,tempfile,pathlib,platform,resource,subprocess
root,fixture=sys.argv[1:3]
sys.path.insert(0,os.path.join(root,'native/ci')); sys.dont_write_bytecode=True
os.umask(0o022)
import check_review_guard as C
H=C.harness
print('python',sys.version.split()[0],platform.platform(),'nofile',resource.getrlimit(resource.RLIMIT_NOFILE),flush=True)
R=C.r4v3_cases
text=R.STATE[2]; assert text.endswith('; exit 1')
R.STATE[2]='{ '+text[:-8]+'; } > "$TMPDIR/../state.raw"; cat "$TMPDIR/../state.raw"; exit 1'
kept={}; seen=[]; real=H.run_side
def run_side(side,step,work,fx):
    try:
        r=real(side,step,work,fx); kept[side]=r.tree.get(b'checks.json.0.stdout',(0,0,b''))[2]; return r
    finally:
        p=work.slot.aux/"state.raw"
        if not p.exists() and not seen: print("無い", sorted(x.name for x in work.slot.aux.iterdir()), [(x.name,x.read_bytes()[:1500]) for x in work.root.rglob("checks.json.0*")])
        seen.append((side,p.read_bytes() if p.exists() else None))
H.run_side=run_side
C.requirements(); H.tool_requirements()
units=C.load_units(); case=[c for _,c in units if c.name=='C-child-state']; assert len(case)==1
fixture=C.fixture_path(fixture)
import time
for turn in range(4):
    seen.clear()
    done,failures,left=C.run_all(case,fixture,1,time.monotonic()+300,stats=[],progress=C.Progress(case))
    print('回',turn+1,'終',len(done),'不一致',len(failures),'印',[(s,None if r is None else len(r)) for s,r in seen])
    if len(seen)==2 and None not in (seen[0][1],seen[1][1]):
        a,b=(r.splitlines() for _,r in seen)
        for l in a:
            if l not in b: print('  旧だけ',l)
        for l in b:
            if l not in a: print('  Rustだけ',l)
        if a!=b and sorted(a)==sorted(b): print('  並びだけ違う')
        k,m=(kept[s].splitlines() for s in ('old','new'))
        for l in k:
            if l not in m: print('  残した出力 旧だけ',l)
        for l in m:
            if l not in k: print('  残した出力 Rustだけ',l)
        if turn==0: print('  旧の行の名前',[l.split(b'=')[0] for l in a])
    sys.stdout.flush()
def chain(top,n):
    os.mkdir(top); fd=os.open(top,os.O_RDONLY)
    for _ in range(n):
        os.mkdir('d',dir_fd=fd); new=os.open('d',os.O_RDONLY,dir_fd=fd); os.close(fd); fd=new
    os.close(fd)
base=tempfile.mkdtemp()
def outcome(f):
    try: f(); return 'ok'
    except BaseException as e: return f'{type(e).__name__} errno={getattr(e,"errno",None)}'
for n in (200,900,960,1100):
    t=f'{base}/r{n}'; chain(t,n); print('rmtree',n,outcome(lambda: shutil.rmtree(t)))
for n in (100,960,1100):
    t=f'{base}/m{n}'; os.mkdir(t); print('mkdir',n,outcome(lambda: pathlib.Path(t,'/'.join('d'*n)).mkdir(parents=True,exist_ok=True)),os.path.exists(t+'/d'))
subprocess.run(['rm','-rf',base])
