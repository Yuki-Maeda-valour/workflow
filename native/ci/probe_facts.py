import json, os, subprocess, sys, time, tarfile, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import mac_tools as m
out = Path(os.environ['RUNNER_TEMP']) / 'native-ci' / 'mac-tools'; 
def sh(c): print('$ ' + c, flush=True); subprocess.run(c, shell=True)
if sys.argv[1] == 'pack':
    out.mkdir(parents=True)
    sh('brew --version; brew --prefix; brew list --versions | sort > /tmp/before; ls -l /usr/local/opt | sort > /tmp/opt0; ls -l /usr/local/bin | sort > /tmp/bin0; which -a git git-lfs bash; git --version; otool -L $(which git)')
    t = time.time(); m.run(['brew', 'install', *m.FORMULAE]); print('INSTALL', time.time() - t, flush=True)
    sh('brew list --versions | sort > /tmp/after; diff /tmp/before /tmp/after; ls -l /usr/local/opt | sort | diff /tmp/opt0 -; ls -l /usr/local/bin | sort | diff /tmp/bin0 - | head -30; git --version; ls -ld /usr/local /usr/local/Cellar /usr/local/opt; id')
    kegs = m.closure(); print('KEGS', kegs)
    for n, v in kegs.items():
        count, libs = m.linked_libraries(m.PREFIX / 'Cellar' / n / v)
        print('LIBS', n, v, count, sorted(x for x in libs if not x.startswith(('/usr/lib/', '/System/'))))
    links = [p for n, v in kegs.items() for p in (m.PREFIX / 'Cellar' / n / v).rglob('*') if p.is_symlink()]
    odd = [(str(p), os.readlink(p)) for p in links if not os.path.normpath(p.parent / os.readlink(p)).startswith(tuple(f'/usr/local/Cellar/{n}/{v}/' for n, v in kegs.items()))]
    print('LINKS', len(links), 'ODD', odd)
    modes = {}
    for n, v in kegs.items():
        for p in (m.PREFIX / 'Cellar' / n / v).rglob('*'):
            s = p.lstat(); k = oct(s.st_mode); modes[k] = modes.get(k, 0) + 1
            if p.is_file() and not p.is_symlink() and s.st_nlink > 1: modes['hard'] = modes.get('hard', 0) + 1
    print('MODES', modes)
    t = time.time()
    with tarfile.open(out / m.ARCHIVE, 'w', format=tarfile.PAX_FORMAT) as a:
        for n, v in kegs.items(): a.add(m.PREFIX / 'Cellar' / n / v, arcname=f'{n}/{v}')
    print('TAR', time.time() - t, (out / m.ARCHIVE).stat().st_size)
    m.write_json(out / m.RECORD, {**m.identity(), 'kegs': kegs, 'versions': m.tool_versions(), 'sha256': m.sha256(out / m.ARCHIVE)})
    sh(f'cat {out / m.RECORD}')
else:
    sh(f'ls -l {out}')
    if not out.exists(): print('NOTHING'); sys.exit(0)
    t = time.time(); r = m.read_json(out / m.RECORD)
    assert m.sha256(out / m.ARCHIVE) == r['sha256'] and all(r[k] == v for k, v in m.identity().items())
    print('BEFORE', {n: (os.readlink(f'/usr/local/opt/{n}') if os.path.islink(f'/usr/local/opt/{n}') else None) for n in r['kegs']})
    stage = out.parent / 'stage'; stage.mkdir()
    with tarfile.open(out / m.ARCHIVE) as a: a.extractall(stage)
    for n, v in r['kegs'].items():
        keg = m.PREFIX / 'Cellar' / n / v
        if keg.exists(): (out.parent / 'old').mkdir(exist_ok=True); os.rename(keg, out.parent / 'old' / f'{n}-{v}')
        keg.parent.mkdir(exist_ok=True); os.rename(stage / n / v, keg)
        o = m.PREFIX / 'opt' / n
        if o.is_symlink(): o.unlink()
        o.symlink_to(f'../Cellar/{n}/{v}')
    print('PLACED', time.time() - t, flush=True)
    m.run(['brew', 'link', '--overwrite', *m.FORMULAE])
    print('RESTORE', time.time() - t, flush=True)
    now = m.tool_versions(); print(now); assert now == r['versions']
    sh('git --version; ls -l /usr/local/bin/bash /usr/local/bin/ggrep /usr/local/bin/gls; brew list --versions bash grep coreutils findutils libunistring openssl@4; /usr/local/opt/coreutils/libexec/gnubin/sha256sum /etc/hosts; shasum -a 256 /etc/hosts; brew --prefix bash; brew doctor 2>&1 | head -40')
