"""群 A(引数)の、旧版の側の期待を 1 回の起動でまとめて作る。

  python3 -B args_batch.py <review-guard.py>   標準入力: [{"argv": [...], "columns": 文字 か null}, …] の JSON
  標準出力: [{"exit": 数, "out": 文字, "err": 文字}, …] の JSON

比較器を動かす本家 CPython 3.10.11 で、そのつど旧版の `parser().parse_args()` を呼ぶ(固定の控えは持たない)。成功した件は、解析の
結果を `R4V_CONTRACT_ARGS=1` の口と同じ形で `out` に入れる。素の起動と同じになることは、`all_cases` の `A-real-*` が確かめる。
"""
import contextlib
import io
import json
import os
import sys


def main():
    legacy = sys.argv[1]
    sys.argv = [legacy]
    cases = json.load(sys.stdin)
    namespace = {'__name__': 'review_guard_legacy', '__file__': legacy, '__doc__': None}
    with open(legacy, 'rb') as handle:
        exec(compile(handle.read(), legacy, 'exec'), namespace)
    results = []
    for case in cases:
        if case['columns'] is None:
            os.environ.pop('COLUMNS', None)
        else:
            os.environ['COLUMNS'] = case['columns']
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                print(json.dumps(vars(namespace['parser']().parse_args(case['argv'])), ensure_ascii=True, sort_keys=True))
            except SystemExit as stop:
                code = stop.code or 0
        results.append({'exit': code, 'out': out.getvalue(), 'err': err.getvalue()})
    json.dump(results, sys.stdout, ensure_ascii=True)


if __name__ == '__main__':
    main()
