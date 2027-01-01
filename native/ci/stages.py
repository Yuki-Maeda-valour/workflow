"""比較の段(比較器や群)を順に流す。1 つが落ちても残りを流し、段ごとの結果を残して、最後にまとめて不合格にする。

1 回の CI で、原因をできるだけ多く見つけるため。落ちた段が 1 つでもあれば、`finish` が必ず例外にする(落ちた段を合格に数えない)。
"""
import subprocess
import sys
import time
import traceback


class Stages:
    def __init__(self, label, error=AssertionError):
        """`error` は、落ちた段があるときに `finish` が上げる例外の型。None なら、最初に落ちた段の例外をそのまま上げる。"""
        self.label, self.error, self.failed, self.first = label, error, [], None

    def run(self, name, action, default=None):
        """段を流して、その戻り値を返す。落ちたら理由を出して `default` を返す(止める合図の例外は、そのまま上げる)。"""
        started = time.perf_counter()
        try:
            value = action()
        except Exception as error:  # noqa: BLE001 - 残りの段を流してから、finish が必ず不合格にする。
            self.failed.append(name)
            self.first = self.first or error
            if not isinstance(error, (AssertionError, ValueError, subprocess.SubprocessError, *([self.error] if self.error else []))):
                traceback.print_exc()
            sys.stdout.flush()
            print(f'{self.label}: 不合格(段 {name}・{time.perf_counter() - started:.1f} 秒): {type(error).__name__}: {error}',
                  file=sys.stderr, flush=True)
            return default
        print(f'{self.label}: 段 {name}: 終わり({time.perf_counter() - started:.1f} 秒)', flush=True)
        return value

    def finish(self):
        """落ちた段があれば例外にする。件数の照らしや「合格」の行より前に呼ぶ。"""
        if not self.failed:
            return
        text = f'落ちた段 {len(self.failed)} 個: {"・".join(self.failed)}(理由は「{self.label}: 不合格(段 …」の行を見る)'
        if self.error is not None:
            raise self.error(text)
        print(f'{self.label}: {text}', file=sys.stderr, flush=True)
        raise self.first
