"""許可の判定が読んだ語・書き込み先と、この機械の bash が実際に使った語・作ったファイルを比べる。

Linux と Mac の CI で流す(dist-check.yml)。許可にならない形は実行しない。
"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "plugins/dev-workflow/skills/ship-task/scripts/loop-permission.py"
SPEC = importlib.util.spec_from_file_location("loop_permission_shell", SCRIPT)
PERMISSION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PERMISSION)
SHELLS = sorted({os.path.realpath(p) for p in (shutil.which("bash"), "/bin/bash") if p and os.path.exists(p)})
LOCALES = ("C", "C.UTF-8", "en_US.UTF-8")
# 制御文字・Latin-1 の文字・UTF-8 の後ろのバイトが 0x80〜0xbf を一巡する文字・空白と数字の仲間
CHARS = [chr(n) for n in range(1, 32) if n not in (9, 10, 13)] + [chr(n) for n in range(127, 256)] + \
        [chr(0x3040 + n) for n in range(64)] + list("\u1680\u2003\u2028\u202f\u205f\u3000\ufeff\u200b\u0663\uff11漢…")
FORMS = ("zz a{c}b", "zz {c}", "zz a >{c}o", "zz a >o{c}x", "zz a >&1{c}x", "zz a >&{c}", "{c}>o zz a", "zz a {c}>o", "zz a {c}<f", "zz a=1{c}b")
FIXED = ("zz a b 3<f", "zz a 3>o", "3>o zz a", "zz a 2>&1", "zz a 2>/dev/null", "zz a&>o", "zz a 3 <f", "zz a >|o", "zz a>>o<f",
         "zz a 2147483647>o", "zz a 2147483648>o", "zz a 2147483648<f", "LC_ALL=C zz a", "X+=1 zz a", "3<f zz a", "zz a\\ b 'c  d'")
STUB = '#!/bin/sh\nfor w in zz "$@"; do printf "%s\\0" "$w"; done >"$LOG"\n'


class ShellReadingTest(unittest.TestCase):
    def run_one(self, shell, locale, top, command):
        """1 つの例を流す。許可にならなければ None、読み方が同じなら True。"""
        wt = top / "wt"
        shutil.rmtree(wt, ignore_errors=True)
        wt.mkdir()
        (wt / "f").write_text("")
        env = {"worktree": str(wt), "plugin_root": str(top / "plugin"), "permlog": str(top / "permlog"),
               "allow": [{"kind": "all", "words": []}]}
        if PERMISSION.decide({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(wt)}, env)[0] != "allow":
            return None
        cmds, _ = PERMISSION.parse(PERMISSION.tokenize(command))
        words = [w.text for w in cmds[0]["words"]]
        files = {"f"} | {t.text for _, _, t in cmds[0]["redirs"] if t is not None and t.text != "/dev/null"}
        log = top / "log"
        log.write_bytes(b"")
        run = subprocess.run([shell, "--noprofile", "--norc", "-c", command], cwd=wt, stdin=subprocess.DEVNULL, capture_output=True,
                             env={"PATH": f"{top}/bin:/usr/bin:/bin", "LOG": str(log), "LC_ALL": locale}, timeout=30)
        got = os.fsdecode(log.read_bytes()).split("\0")[:-1]
        expected = words if words[0] == "zz" else []
        # 番号を開けないなどで shell が失敗した回は、何も起動しない
        same = got == expected or (not got and run.returncode != 0)
        return same and {p.name for p in wt.iterdir()} <= files

    def run_all(self, shell, locale):
        bad = ran = 0
        first = None
        with tempfile.TemporaryDirectory() as name:
            top = Path(name).resolve()
            (top / "bin").mkdir()
            (top / "plugin").mkdir()
            (top / "bin/zz").write_text(STUB)
            (top / "bin/zz").chmod(0o755)
            for number, command in enumerate([f.format(c=c) for f in FORMS for c in CHARS] + list(FIXED)):
                try:
                    same = self.run_one(shell, locale, top, command)
                except Exception as error:
                    # 例外の文には例の中身が入る(時間切れなど)。CI の記録には、番号と例外の種類だけを出す
                    raise AssertionError(f"例の番号 {number} で {type(error).__name__}") from None
                ran += same is not None
                if same is False:
                    bad += 1
                    first = number if first is None else first
        return ran, bad, first

    def test_words_and_targets_match_the_shell(self):
        self.assertTrue(SHELLS)
        pairs = [(shell, locale) for shell in SHELLS for locale in LOCALES]
        with ThreadPoolExecutor(3) as pool:
            for (shell, locale), result in zip(pairs, pool.map(lambda pair: self.run_all(*pair), pairs)):
                with self.subTest(shell=shell, locale=locale):
                    ran, bad, first = result
                    self.assertGreater(ran, 100)
                    self.assertEqual(0, bad, f"読み方が違う例がある(最初の番号 {first})")


if __name__ == "__main__":
    unittest.main()
