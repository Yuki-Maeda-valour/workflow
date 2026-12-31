"""実fdの故障を旧新版へ渡し、旧スクリプト自身の所在地欄だけを対応づける。"""
import dataclasses
import hashlib
import os
from pathlib import Path
import platform
import signal
import subprocess
import time

from . import closed_env
from .compare import note_versions, Result, rust_argv, same_result, tail, unchanged
from .diagnostics import bash_locations

SOURCE_SHA256='aa6c5b71368ddd7b9a12d4af62d6ead8518a6560fe05b7b23f03a512e84f04fe'


def cases():
    result=[]
    for failure in ('closed','pipe','full'):
        for state in ('default','ignored'):
            for invocation in ('absolute','relative'):
                result.append(dict(id=f'output-print-{failure}-{state}-{invocation}',mode='print',
                                   failure=failure,signal_state=state,invocation=invocation,
                                   code=-13 if failure=='pipe' and state=='default' else 20))
    for failure in ('closed','pipe'):
        for state in ('default','ignored'):
            result.append(dict(id=f'output-stderr-{failure}-{state}',mode='error',failure=failure,
                               signal_state=state,invocation='absolute',code=-13 if failure=='pipe' and state=='default' else 1))
    result.append(dict(id='output-both-closed',mode='both',failure='closed',signal_state='ignored',invocation='absolute',code=1))
    # 起動元の作業場所が消えていて、bashが自分の文を書けない場合(#593)。
    for name in ('removed-precheck','removed-print-no-pwd'):
        for failure in ('closed','full'):
            result.append(dict(id=f'output-{name}-{failure}',mode=name,failure=failure,
                               signal_state='default',invocation='absolute',code=0))
    # 出力先の親を作れない場合の、mkdirの理由の文(#593)。
    for name,out in (('last-file','m/f/out.md'),('last-dangling','m/dang/out.md'),
                     ('under-dangling','m/dang/x/out.md'),('under-file','m/f/x/out.md'),
                     ('last-loop','m/loop/out.md'),('under-loop','m/loop/x/out.md'),
                     ('last-shut','m/shut/out.md'),('under-shut','m/shut/x/out.md'),
                     ('last-through-file','m/lff/out.md')):
        result.append(dict(id=f'output-mkdir-{name}',mode='mkdir',failure='none',signal_state='default',
                           invocation='absolute',code=20,out=out))
    return result


# MacがLinuxと終了値の違う件(2026-12-29のIntel Macの実測。両版とも1)。Macの`git init`は`core.ignorecase`を
# 設定に書くので、`--precheck`がそのNOTEを閉じた標準エラーへ書けずに1で終わる(作業場所が消えたこととは関係ない)。
MAC_CODES={'output-removed-precheck-closed':1}
# Macの期待が未定の件(今は無い)。あれば、Macでは失敗にする(黙って合格にしない)。
UNMEASURED_ON_MAC=frozenset()


def execute(command,args,*,cwd,env,failure,mode,signal_state,case=None):
    opened=[];target=1 if mode in ('print','both') else 2
    streams={1:subprocess.PIPE,2:subprocess.PIPE}
    if failure=='pipe':
        reader,writer=os.pipe();os.close(reader);opened.append(writer);streams[target]=writer
    elif failure=='full':
        fd=os.open('/dev/full',os.O_WRONLY);opened.append(fd);streams[target]=fd
    def prepare():
        signal.signal(signal.SIGPIPE,signal.SIG_IGN if signal_state=='ignored' else signal.SIG_DFL)
        if failure=='closed':os.close(target)
        if mode=='both':os.close(2)
        if mode.startswith('removed-'):os.rmdir(cwd)
    start=time.time()
    try:
        closed_env.guard(env, cwd)
        process=subprocess.Popen([*command,*args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                                 stdout=streams[1],stderr=streams[2],preexec_fn=prepare,start_new_session=True)
    finally:
        for fd in opened:os.close(fd)
    try:stdout,stderr=process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGKILL);process.communicate();raise AssertionError('出力故障の子が回収されません')
    note_versions([*command,*args],cwd,stderr,case)
    return Result(process.returncode,stdout or b'',stderr or b'',started=start,ended=time.time(),case=case or '')


def relative_invocation(legacy,root):
    """相対パスでの旧版の呼出名。子のcwdは実体のパスなので、symlinkを通る置き場(Macの/var→/private/var)でも
    `..`が合うよう、両方を実体にしてから相対にする。"""
    return os.path.relpath(os.path.realpath(legacy),os.path.realpath(root))


def compare_case(case,fixture,binary,legacy):
    if hashlib.sha256(legacy.read_bytes()).hexdigest()!=SOURCE_SHA256:
        raise AssertionError('出力故障の旧ソース確認値が違います')
    invocation=str(legacy) if case['invocation']=='absolute' else relative_invocation(legacy,fixture.root)
    printing=['--print-exclude-ere','--exclude-glob','.env']
    env=dict(fixture.env);cwd=fixture.root;target=None;shut=None
    if case['mode'] in ('print','both'):args=printing
    elif case['mode']=='error':args=['--unknown-s3d']
    elif case['mode']=='removed-precheck':args=['--cwd',str(fixture.repo),'--precheck']
    elif case['mode']=='removed-print-no-pwd':args=printing
    else:
        below=fixture.root/'m';below.mkdir();(below/'f').write_bytes(b'file\n');(below/'dang').symlink_to(fixture.root/'nowhere')
        (below/'loop').symlink_to('loop');(below/'lff').symlink_to('f/zz')
        # 入れないフォルダの中を指すsymlink。権限は、流した後に必ず戻す。
        shut=fixture.root/'closed';(shut/'d').mkdir(parents=True);(below/'shut').symlink_to(shut/'d')
        target=fixture.root/case['out']
        args=['--cwd',str(fixture.repo),'--base','HEAD','--exclude-glob','.env','--out',str(target)]
    if case['mode'].startswith('removed-'):
        cwd=fixture.root/'gone'
        if case['mode']=='removed-precheck':env['PWD']=str(cwd)
        else:env.pop('PWD',None)
    try:
        if shut is not None:shut.chmod(0)
        values=[]
        for side,command in (('旧版',['bash',invocation]),('Rust',rust_argv(binary))):
            before=fixture.input_state()
            if cwd!=fixture.root:cwd.mkdir()
            value=execute(command,args,cwd=cwd,env=env,failure=case['failure'],mode=case['mode'],signal_state=case['signal_state'],case=case['id'])
            unchanged(before,fixture.input_state())
            if value.returncode!=case['code']:raise AssertionError(f'出力故障の固定終了値が違います: {side} 期待={case["code"]} 実際={value.returncode} stderr末尾={tail(value.stderr)}')
            values.append(value)
    finally:
        if shut is not None:shut.chmod(0o755)
    old,new=values
    if case['mode']=='print' and case['code']==20:
        detail=b'printf: write error: '+{'closed':b'Bad file descriptor','pipe':b'Broken pipe','full':b'No space left on device'}[case['failure']]
        mapped=bash_locations(old.stderr,invocation=invocation,rows=[{'position':0,'line':567,'detail':detail}],case=old.case)
        old=dataclasses.replace(old,stderr=mapped)
    same_result(old,new)
    if target is not None and (target.exists() or (fixture.root/'nowhere').exists() or list((shut/'d').iterdir())):raise AssertionError('作れない出力先に物ができました')
    if fixture.out.exists() or fixture.patch.exists():raise AssertionError('出力故障で成果物を公開しました')
    return {'id':case['id'],'status':'compared','code':new.returncode}


def entry_ids():
    """製品の形で流さない、標準出力か標準エラーを閉じた起動(check_d3.pyが入口を経て比べる)。"""
    return [case['id'] for case in cases() if case['failure']=='closed']


def run_cases(binary,*,fixture_type,legacy,system=None,skip=()):
    import tempfile
    done=[]
    system=system or platform.system()
    with tempfile.TemporaryDirectory(prefix='s3d-output-faults-') as temporary:
        for case in cases():
            if case['id'] in skip:continue
            if case['failure']=='full' and not Path('/dev/full').is_char_device():
                done.append({'id':case['id'],'status':'input-unavailable','reason':'no-dev-full'});continue
            if system=='Darwin' and case['id'] in UNMEASURED_ON_MAC:
                raise AssertionError(f'{case["id"]}: Macの期待が未定です(output_faults.pyのUNMEASURED_ON_MAC)')
            if system=='Darwin':case=dict(case,code=MAC_CODES.get(case['id'],case['code']))
            root=Path(temporary)/case['id'];root.mkdir()
            try:done.append(compare_case(case,fixture_type(root),binary,legacy))
            except Exception as error:raise AssertionError(f'{case["id"]}: {error}') from error
    return done
