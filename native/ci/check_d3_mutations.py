#!/usr/bin/env python3
"""D3(#626)の入口と登録を一時コピーで壊し、`check_d3.py` が落ちることを確かめる。CI では流さない。

- 変異は 7 種類(設計の「わざと壊した版」のうち、文書の分け方〈K14〉を除く)。K4 は 3 つ、K5 と旧版への切り替えは 2 つに分けたので、合わせて 11 個。
- 入口の変異は、`plugins/dev-workflow` の一時コピーの `launch.sh` を書き換えて `--plugin` で渡す。
  Rust の変異は、`native/` の一時コピーを書き換えて組み直す(`CARGO_TARGET_DIR` は変異どうしで分けず、本番とは分ける)。
- 壊していない版は、使う群を全部通る(終了値 3)。壊した版は、終了値 1 で、決めた場面の名前の付いた不合格の文が出る。
  組めない・別の理由で落ちる変異は、見つけたことにしない。

必要な環境: `check_d3.py` と同じ物と、Rust 1.99.1。`DEV_WORKFLOW_TEST_NATIVE_BINARY` に、壊していない製品を渡す。
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
CHECKER = Path(__file__).resolve().parent / 'check_d3.py'
sys.path.insert(0, str(CHECKER.parent))

import check_d3 as D3  # noqa: E402

LAUNCH = Path('bin/dev-workflow/launch.sh')
COMMANDS = Path('native/crates/cli/src/commands/mod.rs')
MAIN = Path('native/crates/cli/src/main.rs')
EXEC = 'exec bash "$dwl_legacy" "$@"'
SWITCH = 'shift; exec bash "$dwl_bundle/../../skills/do-task/scripts/$dwl_name.sh" "$@"'


def replaced(text, old, new, count=1):
    if text.count(old) != count:
        raise AssertionError(f'変異の目印が {count} か所でない: {old!r}: {text.count(old)}')
    return text.replace(old, new)


def physical(text):
    text = replaced(text, 'dwl_bundle=$(CDPATH=\'\' cd -P "$dwl_parent" 2>/dev/null && pwd -P)', 'dwl_bundle=$dwl_parent; (:)')
    return replaced(text, 'dwl_root=$(CDPATH=\'\' cd -P "$dwl_bundle/../.." 2>/dev/null && pwd -P)', 'dwl_root=$dwl_bundle/../..; (:)')


def closed_check(number):
    """閉じているかの検査を、いつも通る形にする。"""
    return lambda text: replaced(text, f'{{ [ ! /dev/fd/{number} -ef "$0" ] && (: 3>&{number}) &&\n'
                                         f'                    {{ [ -e /proc/self/fd ] || [ ! -e /dev/fd/{number} ] || (: 3>>/dev/fd/{number}); }}; }}', ':')


def own_file(text):
    """閉じた 2 に入口のファイル自身が開いている形の検査だけを外す(bash で起動したときだけ見逃す)。"""
    return replaced(text, '[ ! /dev/fd/2 -ef "$0" ] && ', '')


def no_exec(text):
    """`exec` を外して、旧版を入口の子にする。入口の bash は `exec` のときだけ `SHLVL` を 1 減らすので、同じ値にして渡す
    (違ったままだと、どの場面も `SHLVL` の違いで落ち、親の番号の比べが効くかが分からない)。"""
    return replaced(text, EXEC, EXEC.replace('exec ', 'SHLVL=$((SHLVL - 1)) ', 1) + '\n    exit $?')


def switch_closed(text):
    """閉じた標準出力を見つけたら、止めずに旧版の枝へ移る。"""
    return replaced(text, "dwl_fail stdio '標準出力が閉じています。開いた状態で起動してください。' 1", 'dwl_engine=legacy')


def switch_hash(text):
    """ハッシュが合わなければ、止めずに旧版を起動する。"""
    old = "dwl_fail hash-mismatch '実行ファイルの SHA256 が SHA256SUMS と一致しません。確認済みの配布物を入れ直してください。' 1"
    return replaced(text, old, 'dwl_name=$1; ' + SWITCH)


def names(text):
    if text.count('dwl_') < 50:
        raise AssertionError('入口の変数の名前の形が変わった')
    return text.replace('dwl_', '')


def no_adopt(module):
    pattern = re.compile(r'dev_workflow_platform::' + module + r'::adopt_inherited_pipe\(\s*'
                         r'dev_workflow_platform::environment_guard::inherited_sigpipe\(\),\s*\);')

    def change(text):
        text, count = pattern.subn('', text)
        if count != 1:
            raise AssertionError(f'変異の目印が 1 か所でない: {module}: {count}')
        return text
    return change


# 名前 → (書き換えるファイル, 書き換え方, 流す群, 不合格の文の形)
MUTATIONS = {
    'physical-path': (LAUNCH, physical, 'e1', r'e1 \S+ unset: '),
    'closed-stdout': (LAUNCH, closed_check(1), 'e3', r'e3 \S+ 閉じた \(1,\) rust: '),
    'closed-stderr': (LAUNCH, closed_check(2), 'e3', r'e3 \S+ 閉じた \(2,\) rust: 入口が決めた形で止まらない'),
    'closed-own-file': (LAUNCH, own_file, 'e3', r'e3 \S+ 閉じた \(2,\) rust: 入口が決めた形で止まらない'),
    'no-exec': (LAUNCH, no_exec, 'e1', r'e1 \S+ unset: 子 \d+ .*の起動した番号が親: 旧版 True / 入口 False'),
    'switch-on-closed': (LAUNCH, switch_closed, 'e3', r'e3 \S+ 閉じた \(1,\) rust: 入口が決めた形で止まらない'),
    'switch-on-hash': (LAUNCH, switch_hash, 'broken', r'broken \S+ hash-mismatch rust: 決めた形で止まらない: 0 '),
    'plain-names': (LAUNCH, names, 'e1', r"e1 names-guard unset: 子 \d+ の環境: 旧版だけ \[.*mine-"),
    'sigpipe-guard': (COMMANDS, no_adopt('implement_guard'), 'e4', r'e4 (take|compare) .*無視=\S+ rust: '),
    'sigpipe-snapshot': (COMMANDS, no_adopt(r'diff_snapshot::signals'), 'e4', r'e4 (snapshot|precheck|ere) .*無視=\S+ rust: '),
    'command-name': (MAIN, lambda text: replaced(text, '(command.run)(&args[1..], io)', '(command.run)(args, io)'), 'e2',
                     r'e2 take rust: 終了値: 旧版 0 / 入口 2'),
}


def check(plugin, product, groups):
    env = {**os.environ, D3.PRODUCT_VARIABLE: str(product)}
    only = [word for group in groups for word in ('--only', group)]
    return subprocess.run([sys.executable, '-B', str(CHECKER), '--plugin', str(plugin), *only], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=1200)


def build(checkout, target):
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target)}
    triple = {'Linux/x86_64': 'x86_64-unknown-linux-musl', 'Linux/aarch64': 'aarch64-unknown-linux-musl',
              'Darwin/x86_64': 'x86_64-apple-darwin', 'Darwin/arm64': 'aarch64-apple-darwin'}['/'.join((os.uname().sysname, os.uname().machine))]
    done = subprocess.run(['cargo', 'build', '-j4', '--release', '--locked', '--target', triple, '--bin', 'dev-workflow'],
                          cwd=checkout / 'native', env=env, capture_output=True, text=True, timeout=3600)
    if done.returncode:
        raise AssertionError('変異を組めない: ' + done.stderr[-3000:])
    return target / triple / 'release/dev-workflow'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--only', action='append', choices=list(MUTATIONS))
    parser.add_argument('--target', type=Path, help='組み直しの出力先(既定は一時フォルダ)')
    args = parser.parse_args(argv)
    product = D3.product_path()
    chosen = {name: MUTATIONS[name] for name in MUTATIONS if not args.only or name in args.only}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='d3-mutations-') as folder:
        folder = Path(folder)
        plugin = folder / 'plugin'
        shutil.copytree(ROOT / 'plugins/dev-workflow', plugin, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
        launch = (plugin / LAUNCH).read_text()
        checkout = folder / 'checkout'
        if any(row[0] != LAUNCH for row in chosen.values()):
            shutil.copytree(ROOT / 'native', checkout / 'native', ignore=shutil.ignore_patterns('target', '__pycache__'))
            for command in (['git', 'init', '-q'], ['git', 'add', 'native']):     # ビルドがソース入力の値を求めるのに使う
                subprocess.run(command, cwd=checkout, check=True)
        groups = sorted({row[2] for row in chosen.values()})
        base = check(plugin, product, groups)
        if base.returncode != 3:
            raise AssertionError(f'壊していない版が通らない({base.returncode}): {base.stderr[-3000:]}')
        print(f'壊していない版: 群 {" ".join(groups)} を通った', flush=True)
        for name, (path, change, group, pattern) in chosen.items():
            use = product
            source = plugin / path if path == LAUNCH else checkout / path
            before = launch if path == LAUNCH else source.read_text()
            source.write_text(change(before))
            try:
                if path != LAUNCH:
                    use = build(checkout, args.target or folder / 'target')
                done = check(plugin, use, [group])
            finally:
                source.write_text(before)
            # 群の違いは、場面ごとに 1 行目から並ぶ(`D3.settle`)。どれか 1 つに、決めた文があること。
            text = done.stderr.partition('D3: 不合格: ')[2]
            line = next((text[at.start():] for at in re.finditer(r'^', text, re.M) if re.match(pattern, text[at.start():], re.S)), '')
            if done.returncode != 1 or not line:
                raise AssertionError(f'{name}: 決めた場面で落ちない(終了値 {done.returncode}): {done.stderr[-2000:]}')
            print(f'{name}: 見つけた({" ".join(line.split())[:150]})', flush=True)
    print(f'結果: 合格 / 変異 {len(chosen)} 個・{time.monotonic() - started:.1f} 秒')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (AssertionError, ValueError, OSError, subprocess.SubprocessError) as error:
        print(f'結果: 不合格 / {error}', file=sys.stderr)
        sys.exit(1)
