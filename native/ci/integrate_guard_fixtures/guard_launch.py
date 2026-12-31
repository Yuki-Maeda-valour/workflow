"""R4M の比較の起動の補助。R4V の `launch.py` に、起動するプログラムの選び方だけを足す。

  python3 -I -B guard_launch.py <指定の JSON のパス>

`program` の欄があれば、機密指定の部品を直に起動する: 旧版は、引数の中の `integrate-guard.py` を隣の skill のそのファイルに
替える。Rust は、同じ実行ファイルを `argv[0]` = `program` で起動する。ほかの欄は `launch.py` のとおり。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'review_guard_fixtures'))

import launch  # noqa: E402

LEGACY = os.sep + 'integrate-guard.py'


def replaced(argv, program):
    """(起動するファイル, 引数の全部)。旧版の置き場は `skills/ship-task/scripts`、部品は `skills/do-task/scripts`。"""
    for index, value in enumerate(argv):
        if os.fsdecode(value).endswith(LEGACY):
            skills = os.path.dirname(os.path.dirname(os.path.dirname(os.fsdecode(value))))
            return argv[0], [*argv[:index], os.fsencode(os.path.join(skills, 'do-task/scripts', program)), *argv[index + 1:]]
    return argv[0], [os.fsencode(program), *argv[1:]]


def main():
    with open(sys.argv[1], 'r', encoding='utf-8', errors='surrogateescape') as handle:
        program = json.load(handle).get('program')
    if program is not None:
        execve = os.execve
        os.execve = lambda path, argv, env: execve(*replaced(argv, program), env)
    launch.main()


if __name__ == '__main__':
    main()
