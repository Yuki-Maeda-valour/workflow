"""#614 の使い捨ての確かめ。直しを戻した形(読めない行を文に出す所だけ残す)と、同時の数 1 を作る。"""
import sys
from pathlib import Path
here = Path(__file__).resolve().parent
form = sys.argv[1]


def swap(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new))


if form.startswith('reverted'):
    audit = here / 'diff_snapshot_fixtures/read_audit.py'
    swap(audit, r"""r'chdir\((' + STRING + r')\s*\)'""", r"""r'chdir\((' + STRING + r')\)'""")
    swap(audit, r"""(?:<([^>]+)>)?\s*\)', operation)""", r"""(?:<([^>]+)>)?\)', operation)""")
    swap(audit, r"""r')\s*\)',operation)""", r"""r')\)',operation)""")
if form == 'reverted-serial':
    parts = here / 'diff_snapshot_fixtures/parts.py'
    swap(parts, 'return min(MAX_JOBS, cpus), cpus', 'return 1, cpus')
print(form)
