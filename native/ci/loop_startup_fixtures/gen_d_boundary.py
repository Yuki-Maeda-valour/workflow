#!/usr/bin/env python3
"""`d-boundary.json` を作る(R4L の事例 D「刻みの境目」の固定値)。

旧 `loop-startup.py` の刻み(512 回まで通り、513 回目で止まる)が、旧版のどの関数・どの行で 512 回目・513 回目に当たるかを、
旧版を計装して(`loop_startup_probe.py`。刻みの上限を外して、全部の刻みの呼出しの連鎖を記録する)測る。木の形(`--repo` の要素の数 t・
`--state-base` の要素の数 k・`.git` の形など)を変えながら測り、刻みの場所ごとに、512 回目・513 回目が同じ場所に当たる事例、513 回目だけが
その場所に当たる事例、512 回目だけがその場所に当たる事例を、小さい木から選ぶ。比較器(`check_loop_startup.py`)は、比べるたびに同じ測定を
やり直して、この固定値と同じことを確かめる。

    python3.10 -B native/ci/loop_startup_fixtures/gen_d_boundary.py --out native/ci/loop_startup_fixtures/d-boundary.json   # 全部を測って作り直す
    python3.10 -B native/ci/loop_startup_fixtures/gen_d_boundary.py --check                                              # 今の JSON の数件を測り直し、同じことを確かめる

リポジトリ直下から、本家 CPython 3.10.11 で流す。root 以外で、`/tmp` に書ける機械。前景で流す。
かかる時間: 全部を測るのは、約 2,600 回の測定(1 回 約 0.5 秒。手元の測定で 3 並列・混んだ機械で約 25 分)。`--check` は約 10 秒。

bind の 2 つ目の観察の directory(LS:59)と書く前の check(LS:282)は、`bindmid` の事例で届く。刻みは `Observation` ごとに数え直し、
LS:282 の check の終わりでは、directory の k 刻みと check の k 刻みで約 2k になる(`--state-base` の要素の数 k)。普通の木では、resolve の刻み(およそ `4k + 35`)が
512 以内で通る k は約 119 以下なので、2 つ目の観察は 513 回目に届かない。届かせるには、resolve の間は `--state-base` の最初の要素を置かず
(`directory(missing=True)` が最初の欠けた段で止まるので、resolve の刻みは少ない)、resolve の後の `bind` の 2 つ目の `Observation` を作る時計の読みの直後に、検査専用の
差し込みの `rename` でその要素を置く。すると 2 つ目の観察の directory は k 段をすべて刻む: LS:59 の 512 回目・513 回目は k = 512・513、LS:282 は 257 ≤ k ≤ 511 の
512 回目・513 回目(k = 256 では 512 回目が check の最後で、513 回目が write)。`bind` の write(LS:287)と書いた後の check(LS:296)は、`partial` で最初の N 回の write を
1 バイトずつに刻んで届かせる。

事例の種類(`boundary_template`): plain・gitfile・commondir・bound・bindf・marks・gitmarks・notgit・bind・bindmid(比較器の同名の関数)。
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CI = HERE.parent
sys.path.insert(0, str(CI))
sys.path.insert(0, str(HERE))
import check_loop_startup as check  # noqa: E402

GEN = check.GEN
OUT = HERE / 'd-boundary.json'
ENV = {'LC_ALL': 'C.UTF-8', 'PATH': '/usr/bin:/bin'}


def run_legacy(root, argv):
    proc = subprocess.run([sys.executable, '-B', str(check.LEGACY)] + argv, capture_output=True, env=ENV, cwd=root)
    return proc.returncode, proc.stdout.decode(), proc.stderr


def probe_once(root, argv, hooks, work):
    """旧版を計装して(刻みの上限なし)1 回動かし、記録(`ticks` ほか)を返す。"""
    hooks = dict(hooks)
    log = os.path.join(work, 'probe.json')
    hooks['probe_log_hex'] = log.encode().hex()
    hooks['probe_unlimited'] = True
    hooks_path = os.path.join(work, 'hooks.json')
    with open(hooks_path, 'w') as handle:
        json.dump(hooks, handle)
    proc = subprocess.run([sys.executable, '-B', str(check.HOOKS), str(check.LEGACY), hooks_path] + argv, capture_output=True, env=ENV, cwd=root)
    with open(log) as handle:
        return proc.returncode, json.load(handle)


def measure(item):
    """(種類, t, k, partial) の木を作り、旧版を計装して(刻みの上限なし)刻みの並びを測る。戻りは辞書(失敗は `error`)。
    `bind`・`bindmid` は 2 つ目の観察の分(連鎖に `resolve:` を含まない刻み)だけを並びにする。`bindmid` は、まず差し込みなしで resolve の刻みの数を数え、
    その数から差し替えの規則を作る。"""
    kind, t, k, partial = item
    root = os.path.realpath(tempfile.mkdtemp(prefix='r4l-cmp-', dir='/tmp'))
    work = tempfile.mkdtemp(prefix='gen-d-boundary-')
    try:
        case = check.boundary_template(kind, t, k, partial)
        ops, _ = check.state_ops(root, case['ops'])
        GEN.build(root, ops, lambda argv: run_legacy(root, argv))
        argv = GEN.argv_of(root, case['argv'], lambda argv: run_legacy(root, argv))
        hooks = dict(case.get('hooks') or {})
        if case.get('hooks_after_resolve'):
            _code, counted = probe_once(root, argv, {}, work)
            hooks = case['hooks_after_resolve'](root, sum(1 for site in counted['ticks'] if 'resolve:' in site))
        code, recorded = probe_once(root, argv, hooks, work)
        ticks = recorded['ticks']
        if kind in ('bind', 'bindmid'):
            ticks = [site for site in ticks if 'resolve:' not in site]
        return {'kind': kind, 't': t, 'k': k, 'partial': partial, 'total': len(ticks), 'code': code,
                's511': ticks[511] if len(ticks) > 511 else None, 's512': ticks[512] if len(ticks) > 512 else None}
    except BaseException as error:  # 深すぎる木などで、最初の resolve が上限で止まる組は、使えない(捨てる)
        return {'kind': kind, 't': t, 'k': k, 'partial': partial, 'error': str(error)[:100]}
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


def scan_items():
    """測る木の一覧。刻みの 512 回目前後が、刻みの各所に当たるように、木の深さを振る(手元の測定で決めた範囲)。"""
    items = []
    for t in range(4, 181):
        items += [('plain', t, k, None) for k in (4, 40, 100)]
    for t in range(4, 141):
        for k in (4, 40):
            items += [(kind, t, k, None) for kind in ('gitfile', 'commondir', 'bound')]
    for t in range(4, 181):
        for k in (4, 40):
            items += [(kind, t, k, None) for kind in ('marks', 'gitmarks')]
    items += [('notgit', t, 4, None) for t in range(4, 41)]
    # 保存した記録(読み)・深い `--state-base`・深い `.git`・深い `commondir` は、512 回目が先頭の各所に当たる所を、細かく振る。
    items += [('plain', 4, k, None) for k in (511, 512, 513, 514)]
    items += [('bindf', 4, k, None) for k in range(506, 514)]
    items += [('plain', t, 4, None) for t in range(500, 516)]
    items += [('gitfile', t, 4, None) for t in range(496, 516)]
    items += [('commondir', t, 4, None) for t in range(226, 266)]
    # `--bind` の 2 つ目の観察: 最初の N 回の `write` を 1 バイトずつにして、刻みの総数を細かく決める(t = 20 で、書く内容がおよそ 540 バイト)。
    items += [('bind', 20, 4, n) for n in range(496, 512)]
    # `bindmid`: 2 つ目の観察の directory(k = 512・513 付近)と書く前の check(k = 257〜511 付近)。
    items += [('bindmid', 4, k, None) for k in list(range(160, 185)) + list(range(240, 272)) + list(range(505, 521))]
    return items


def select(rows):
    """刻みの場所ごとに、小さい木を選ぶ(同じ木が複数の場所の役を兼ねる)。bind は、2 つ目の観察の総数 512(通る)・513(書いた後の check で止まる)・
    512 回目が write で 513 回目が check・512 回目も 513 回目も write、の 4 つ。"""
    rows = [row for row in rows if 'error' not in row and row['kind'] not in ('bind', 'bindmid')]
    sites = {site for row in rows for site in (row['s511'], row['s512']) if site}
    chosen = {}
    for site in sorted(sites):
        for pick in (lambda r: r['s511'] == site and r['s512'] == site,
                     lambda r: r['s512'] == site and r['s511'] != site,
                     lambda r: r['s511'] == site and r['s512'] != site):
            candidates = [r for r in rows if pick(r)]
            if candidates:
                best = min(candidates, key=lambda r: (r['t'] + r['k'], r['kind']))
                chosen[(best['kind'], best['t'], best['k'], best['partial'])] = best
    return list(chosen.values())


def select_bind(rows):
    rows = [row for row in rows if 'error' not in row and row['kind'] == 'bind']
    wanted = (lambda r: r['total'] == 512, lambda r: r['total'] == 513,
              lambda r: r['s511'] == 'bind:287' and r['s512'] == 'check:108<bind:296',
              lambda r: r['s511'] == 'bind:287' and r['s512'] == 'bind:287')
    chosen = []
    for pick in wanted:
        candidates = [r for r in rows if pick(r)]
        if candidates:
            chosen.append(min(candidates, key=lambda r: r['partial']))
    return chosen


def select_bindmid(rows):
    """`bindmid` は、2 つ目の観察の directory(LS:59)と書く前の check(LS:282)の場所ごとに、512 回目・513 回目が両方・513 回目だけ・512 回目だけが当たる事例を選ぶ。"""
    rows = [row for row in rows if 'error' not in row and row['kind'] == 'bindmid']
    chosen = {}
    for site in ('directory:59<bind:278', 'check:108<bind:282'):
        for pick in (lambda r: r['s511'] == site and r['s512'] == site,
                     lambda r: r['s512'] == site and r['s511'] != site,
                     lambda r: r['s511'] == site and r['s512'] != site):
            candidates = [r for r in rows if pick(r)]
            if candidates:
                best = min(candidates, key=lambda r: r['k'])
                chosen[best['k']] = best
    return list(chosen.values())


def to_case(row):
    case = {'kind': row['kind'], 't': row['t'], 'k': row['k']}
    if row['partial'] is not None:
        case['partial'] = row['partial']
    case.update(total=row['total'], s511=row['s511'], s512=row['s512'], code=row['code'],
                label='512回目=%s 513回目=%s' % (row['s511'], row['s512']))
    return case


def build(rows):
    cases = [to_case(row) for row in select(rows) + select_bind(rows) + select_bindmid(rows)]
    cases.sort(key=lambda c: (c['kind'], c['t'], c['k'], c.get('partial') or 0))
    return {'cases': cases}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='')
    parser.add_argument('--check', action='store_true', help='今の d-boundary.json の数件(種類ごとに 1 件)を測り直し、固定値と同じことを確かめる')
    parser.add_argument('--jobs', type=int, default=3)
    options = parser.parse_args()
    if tuple(sys.version_info[:3]) != (3, 10, 11):
        print('失敗: 本家 CPython 3.10.11 で流してください', file=sys.stderr)
        return 1
    if options.check:
        current = json.loads(OUT.read_text(encoding='utf-8'))['cases']
        seen, picked = set(), []
        for case in current:
            if case['kind'] not in seen:
                seen.add(case['kind'])
                picked.append(case)
        bad = 0
        for case in picked:
            row = measure((case['kind'], case['t'], case['k'], case.get('partial')))
            fresh = to_case(row) if 'error' not in row else row
            if fresh != case:
                bad += 1
                print('違う: 固定値 %s / 測定 %s' % (case, fresh))
        print('%d 件を測り直した: %s' % (len(picked), '違いがある' if bad else 'すべて同じ'))
        return 1 if bad else 0
    if not options.out:
        print('失敗: --out か --check を指定してください', file=sys.stderr)
        return 1
    items = scan_items()
    with multiprocessing.Pool(options.jobs) as pool:
        rows = pool.map(measure, items, chunksize=8)
    document = build(rows)
    Path(options.out).write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding='utf-8')
    print('%d 件の測定から %d 件を選んだ' % (len(items), len(document['cases'])))
    return 0


if __name__ == '__main__':
    sys.exit(main())
