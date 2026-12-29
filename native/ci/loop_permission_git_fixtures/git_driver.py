"""R4P-2(#602)の比較で、旧版 loop-permission.py を動かす側。比較器 `check_loop_permission_git.py` だけが起動する。

  python3 -I -B git_driver.py batch <旧版のパス> <時刻(UNIX 秒)>

入出力の形は R4P-1 の `driver.py` の `batch` と同じで、処理もそのまま使う。違いは、`git`・`gh`・環境の照合の地点で止めないこと
だけ。旧版が起動する子(`git` と origin の確かめ)も本当に動く。旧版の関数は差し替えない。
"""
import json
from pathlib import Path
import sys
import time
import types

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'loop_permission_fixtures'))
import driver  # noqa: E402


class Watch(driver.Watch):
    """通った `raise` の行だけを控える。"""

    def __init__(self, source, filename):
        self.filename = filename
        self.stop = False
        self.stops = {}
        self.raises = driver.raise_lines(source)
        self.reset()

    def call(self, frame, event, argument):
        found = super().call(frame, event, argument)
        # 値を投げ直す `raise` は、呼出しを伴わないので行で見る。
        code = frame.f_code
        return self.line if found is None and code.co_filename == self.filename and code.co_name in REPEATED else found


# 値を投げ直す `raise` を持つ関数。
REPEATED = ('git_output_dir_safe', 'check_git_place')


def clock(now):
    """記録の時刻だけを固定する。経過の時間は本物の時計で測る。"""
    return types.SimpleNamespace(strftime=lambda form: time.strftime(form, time.localtime(now)), monotonic=time.monotonic)


def main():
    _, mode, path, now = sys.argv
    if mode != 'batch':
        raise SystemExit('使い方が違う')
    source, module = driver.load(path, 'r4p_git_legacy')
    module.time = clock(int(now))
    watch = Watch(source, str(path))
    out = sys.stdout
    for line in sys.stdin:
        out.write(json.dumps(driver.run_case(module, watch, json.loads(line)), ensure_ascii=True, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
