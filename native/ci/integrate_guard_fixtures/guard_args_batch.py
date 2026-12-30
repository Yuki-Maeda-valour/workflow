"""群 A(引数)の、旧版の側の期待を 1 回の起動でまとめて作る。

  python3 -B guard_args_batch.py <integrate-guard.py>   標準入力: [{"program": 名前, "argv": [...], "columns": 文字 か null}, …] の JSON
  標準出力: [{"exit": 数, "out": 文字, "err": 文字}, …] の JSON

`program` は `integrate-guard.py` か `secret-profiles.py`。成功した件は、解析の結果を `R4M_CONTRACT_ARGS=1` の口と同じ形で `out` に
入れる。素の起動と同じになることは、群 A の `A-real-*` が確かめる。
"""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import sys


class Parsed(Exception):
    pass


def show(values):
    values = {key: value for key, value in vars(values).items() if key != 'handler'}
    print(json.dumps(values, ensure_ascii=True, sort_keys=True))


def load(path):
    namespace = {'__name__': 'integrate_guard_legacy', '__file__': str(path), '__doc__': None}
    exec(compile(path.read_bytes(), str(path), 'exec'), namespace)
    return namespace


def main():
    legacy = Path(sys.argv[1])
    secret = legacy.parents[2] / 'do-task/scripts/secret-profiles.py'
    cases = json.load(sys.stdin)
    guard, profiles = load(legacy), load(secret)
    parse = argparse.ArgumentParser.parse_args

    def stop(self, *args):
        show(parse(self, *args))
        raise Parsed
    results = []
    for case in cases:
        os.environ.pop('COLUMNS', None)
        if case['columns'] is not None:
            os.environ['COLUMNS'] = case['columns']
        own = case['program'] == secret.name
        sys.argv = [str(secret if own else legacy), *case['argv']]
        argparse.ArgumentParser.parse_args = stop if own else parse
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                if own:
                    profiles['main']()
                else:
                    show(guard['build_parser']().parse_args())
            except Parsed:
                pass
            except SystemExit as error:
                code = error.code or 0
        results.append({'exit': code, 'out': out.getvalue(), 'err': err.getvalue()})
    json.dump(results, sys.stdout, ensure_ascii=True)


if __name__ == '__main__':
    main()
