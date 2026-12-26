"""確かめ専用(#569): pack の失敗時と restore の後の事実を出す。"""
import os, platform, subprocess, sys
from pathlib import Path
import mac_tools as m
if platform.system() != 'Darwin': sys.exit(0)
def sh(c): print('$ ' + c, flush=True); subprocess.run(c, shell=True)
kegs = {}
for name in sorted(p.name for p in (m.PREFIX / 'opt').iterdir() if p.is_symlink()):
    t = os.readlink(m.PREFIX / 'opt' / name).split('/')
    if len(t) == 4: kegs[name] = t[3]
want = 'bash ca-certificates coreutils findutils gettext gmp grep json-c libunistring ncurses openssl@4 pcre2 readline'.split()
for n in want:
    v = kegs.get(n)
    if v is None: print('ABSENT', n); continue
    keg = m.PREFIX / 'Cellar' / n / v
    links = [p for p in keg.rglob('*') if p.is_symlink()]
    odd = [(str(p), os.readlink(p)) for p in links if os.readlink(p).startswith('/') or not os.path.realpath(p).startswith(str(keg) + '/')]
    modes = {}
    for p in keg.rglob('*'): k = oct(p.lstat().st_mode); modes[k] = modes.get(k, 0) + 1
    print('KEG', n, v, 'links', len(links), 'odd', odd, 'modes', modes, 'versions', sorted(os.listdir(keg.parent)), flush=True)
sh('ls -l $RUNNER_TEMP/native-ci $RUNNER_TEMP/native-ci/mac-tools')
sh('/usr/local/opt/coreutils/libexec/gnubin/sha256sum /etc/hosts; shasum -a 256 /etc/hosts; ls -l /usr/local/bin/bash /usr/local/bin/ggrep /usr/local/bin/gls /usr/local/bin/gfind; which -a git; git --version; which git-lfs')
sh('brew list --versions ' + ' '.join(want) + '; brew doctor 2>&1 | head -40')
