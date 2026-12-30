"""#614 の使い捨ての確かめ。直しを戻した形(読めない行を文に出す所だけ残す)と、同時の数 1 を作る。"""
import sys
from pathlib import Path
here = Path(__file__).resolve().parent
form = sys.argv.pop(1)


def swap(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new))


def change():
    if form.startswith('reverted'):
        audit = here / 'diff_snapshot_fixtures/read_audit.py'
        swap(audit, r"""r'chdir\((' + STRING + r')\s*\)'""", r"""r'chdir\((' + STRING + r')\)'""")
        swap(audit, r"""(?:<([^>]+)>)?\s*\)', operation)""", r"""(?:<([^>]+)>)?\)', operation)""")
        swap(audit, r"""r')\s*\)',operation)""", r"""r')\)',operation)""")
    if form == 'reverted-serial':
        parts = here / 'diff_snapshot_fixtures/parts.py'
        swap(parts, 'return min(MAX_JOBS, cpus), cpus', 'return 1, cpus')
    print(form, flush=True)


# ビルド元の照らし合わせが済んだ後、型検査の記録(ソースの確認用の値を持つ)を作る前に形を切り替える。
sys.path.insert(0, str(here))
sys.dont_write_bytecode = True
import build  # noqa: E402
import s3d_ci  # noqa: E402
original = s3d_ci.typed_report


def typed_report(*args, **options):
    change()
    return original(*args, **options)


s3d_ci.typed_report = typed_report
raise SystemExit(build.main())
