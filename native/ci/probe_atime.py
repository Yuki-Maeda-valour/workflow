"""確かめ専用: 誰も読まないファイルの atime が、置き場ごとに変わるかを見る。"""
import os, sys, tempfile, time
from pathlib import Path
home = os.path.realpath(Path.home())
roots = {'plain': Path(tempfile.mkdtemp(prefix='r4d5x-plain-', dir=home)), 'never': Path(tempfile.mkdtemp(prefix='r4d5x-never-', dir=home)),
         'noext': Path(tempfile.mkdtemp(prefix='r4d5x-dir.noindex-', dir=home)), 'suffix': Path(tempfile.mkdtemp(prefix='r4d5x-', suffix='.noindex', dir=home))}
(roots['never'] / '.metadata_never_index').write_bytes(b'')
watched, end, number = {}, time.time() + float(sys.argv[1]), 0
seen = {name: [0, 0, []] for name in roots}
while time.time() < end:
    for name, root in roots.items():
        folder = root / str(number); folder.mkdir()
        for index in range(5):
            path = folder / ('probe-SECRETMARK-%s-%d.txt' % (name, index)); path.write_bytes(b'secret %d\n' % number)
            if index % 2: path.read_bytes()
            os.utime(path, ns=(10 ** 9, os.stat(path).st_mtime_ns)); watched[path] = (name, time.time())
            seen[name][0] += 1
    number += 1; time.sleep(1)
    for path, (name, armed) in list(watched.items()):
        value = os.stat(path).st_atime_ns
        if value != 10 ** 9:
            seen[name][1] += 1; seen[name][2].append((path.name, round(value / 1e9 - armed, 3))); del watched[path]
for name, (made, changed, rows) in seen.items(): print(name, '作った', made, '変わった', changed, rows[:8])
