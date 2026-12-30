# 診断 3: (1) run-checks へ時点を決めない SIGINT を送ったときの、終了 2 の文を両版で数える (2) 事前検査の途中の SIGINT の後、子が動いていた時間を測る
# 使い方: race2_mac.py <root> <fixture> <SIGINT の回数> <事前検査の回数>
import sys,os,re,time,collections,dataclasses,threading
root,fx,N,K=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); sys.path.insert(0,root+'/native/ci'); os.umask(0o022)
import check_review_guard as C
H=C.harness; cases={c.name:c for _,c in C.load_units()}; lock=threading.Lock(); M=C.UNITS['r4v3']
seen=collections.defaultdict(collections.Counter); times=collections.defaultdict(list); names={}
real=H.run_side
def side(which,step,work,f):
    r=real(which,step,work,f)
    with lock:
        if getattr(step,'interrupt',None) is not None:
            text=re.sub(r'; .*','',r.err.decode(errors='replace').strip(),flags=re.S) if r.code==2 else '-'
            seen['SIGINT',which][(r.code,text,tuple(re.sub('[A-Za-z0-9_]{8,10}$','<*>',n) for n in r.after['left']),b'checks.json' in r.tree)]+=1
        elif id(step) in names:
            place=work.slot.aux/'stub'; found=tuple(sorted(n for n in os.listdir(place) if n not in ('bash','time')))
            seen[names[id(step)],which][(r.code,found)]+=1
            if (place/'time').exists(): times[names[id(step)],which].append((place/'time').read_text().split('\n')[-2])
    return r
H.run_side=side
own=H.run_case
def run_case(case,slot,fixture,expected,record=None,stats=None):
    r=own(case,slot,fixture,expected,record,stats)
    if case.races: H.run_races(case,slot.work,fixture)
    return r
H.run_case=run_case
if hasattr(C,'run_case'): C.run_case=run_case
todo=[dataclasses.replace(cases['I-race-sigint-run-checks'],name=f'race#{i}',races=N//4,kinds=lambda *a:'x') for i in range(4)] if N else []
base=cases['I-sigint-precheck-wait']; look=lambda w:0
import shlex
py=lambda code: f'exec {shlex.quote(M.PY if isinstance(M.PY,str) else sys.executable)} -I -c {shlex.quote(code)} "$0"\n'
head='import os,sys,time,signal; d=os.path.dirname(sys.argv[1])+"/"; '
forms={'今の形':base.steps[0].stub,
 '直した形 0.05 秒':py(head+'os.kill(os.getppid(),signal.SIGINT); time.sleep(.05); open(d+"soon","w").close(); time.sleep(3); open(d+"late","w").close()'),
 '時間の測定':py(head+'f=open(d+"time","a",buffering=1); os.kill(os.getppid(),signal.SIGINT); t=time.monotonic()\nwhile time.monotonic()-t<3: f.write("%.3f\\n"%(time.monotonic()-t)); time.sleep(.005)')}
for n,stub in forms.items():
    for i in range(K):
        s=M.run_checks(check='signal',traceback='precheck',calls=False,receipt=False,look=look,stub=stub); names[id(s)]=n; todo.append(dataclasses.replace(base,name=f'{n}#{i}',steps=[s]))
done,bad,_=C.run_all(todo,C.fixture_path(fx),4,time.monotonic()+1500,record={},stats=[],progress=C.Progress(todo))
print('流した',len(todo),'終',len(done),'不一致',len(bad)); [print(' ',b[0],str(b[1])[:300]) for b in bad[:6]]
for k in sorted(seen):
    for e,v in sorted(seen[k].items(),key=str): print(*k,e,'×',v)
for k,v in sorted(times.items()): v=sorted(map(float,v)); print('子が動いていた秒',*k,'最小',v[0],'中央',v[len(v)//2],'最大',v[-1],'回数',len(v))
