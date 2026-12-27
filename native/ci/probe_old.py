"""確かめ専用(#569): 受け取り側に、別の古い版の bash がつながっている状態を作る。"""
import os, subprocess
from pathlib import Path
keg = Path('/usr/local/Cellar/bash/5.0.0'); (keg / 'bin').mkdir(parents=True)
(keg / 'bin/bash').write_text('#!/bin/sh\nexec /bin/bash "$@"\n'); (keg / 'bin/bash').chmod(0o755)
subprocess.run('brew link --overwrite bash; /usr/local/bin/bash --version; ls -l /usr/local/bin/bash /usr/local/var/homebrew/linked/bash /usr/local/opt/bash', shell=True)
