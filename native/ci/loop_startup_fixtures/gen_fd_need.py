#!/usr/bin/env python3
"""`fd-need.json` を作る(R4L の fd を多く使う事例の、要る fd の数の固定値)。

入れ子の木を持つ事例(刻み・刻みの境目・リンクの連鎖の深い木)ごとに、旧版を計装して(`loop_startup_probe.py`・`loop_startup_hooks.py`)、
開いた fd の最大の番号 + 1 を測る。基本の数(`check_loop_startup.FD_BASE` = 64)を超える事例だけを、事例の名前で書く。
比較器は、受け継いだ `RLIMIT_NOFILE` の soft の上限がこの数より小さい事例を「fd の上限による未実施」と数え(Linux では 0 件が必須)、
流すたびに、測った値が固定値と同じことも確かめる。

    python3.10 -B native/ci/loop_startup_fixtures/gen_fd_need.py --out native/ci/loop_startup_fixtures/fd-need.json   # 作り直す
    python3.10 -B native/ci/loop_startup_fixtures/gen_fd_need.py --check                                             # 今の JSON と同じことを確かめる

リポジトリ直下から、本家 CPython 3.10.11 で流す。root 以外で、`/tmp` に書ける機械。前景で流す。かかる時間: 約 10 秒(手元の測定。作り直しも `--check` も同じ)。
`d-boundary.json`(`gen_d_boundary.py`)を先に作り直してから流す(刻みの境目の事例の名前が、そこから決まる)。
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import check_loop_startup as check  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='')
    parser.add_argument('--check', action='store_true')
    options = parser.parse_args()
    if tuple(sys.version_info[:3]) != (3, 10, 11):
        print('失敗: 本家 CPython 3.10.11 で流してください', file=sys.stderr)
        return 1
    if not options.out and not options.check:
        print('失敗: --out か --check を指定してください', file=sys.stderr)
        return 1
    runner = check.Runner('/bin/true')
    try:
        target = Path(options.out) if options.out else Path(runner.work) / 'fd-need.json'
        cases = check.write_fd_need(runner, target)
    finally:
        runner.close()
    if options.check:
        current = json.loads(check.FD_NEED_FILE.read_text(encoding='utf-8'))['cases']
        if cases != current:
            for name in sorted(set(cases) | set(current)):
                if cases.get(name) != current.get(name):
                    print('違う: %s 測定 %s / 固定値 %s' % (name, cases.get(name), current.get(name)))
            return 1
        print('%d 件: 固定値と同じ' % len(cases))
        return 0
    print('%d 件を書いた' % len(cases))
    return 0


if __name__ == '__main__':
    sys.exit(main())
