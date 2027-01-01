"""R4P(#601・#602)の比較で、旧版 loop-permission.py を動かす側。比較器 `check_loop_permission.py` と
`check_loop_permission_git.py` だけが起動する。

  python3 -I -B driver.py batch <旧版のパス> <時刻(UNIX 秒)>
  python3 -I -B driver.py tests <旧版のパス> <旧版のテストのパス> <検査専用の入口> <作業フォルダ> <時刻> [--as-darwin]

`batch`: 標準入力の 1 行 1 件の JSON を読み、1 つのプロセスの中で旧版の `main` を件ごとに呼ぶ。入出力の形は、検査専用の入口
`loop_permission_contract` の繰り返しの形と同じ。旧版の関数は差し替えず、標準入力・標準出力・標準エラー・環境変数・時刻だけを
差し替える。旧版が起動する子(`git` と origin の確かめ)は本当に動く。経過の時間は本物の時計で測る。
旧版だけに足す欄: `crash`(捕まえなかった例外の型か `null`)と `lines`(通った `raise` の行)。
応答の前に、書かれた記録を読んでから消す(`keep` が真の件は、読まずに残す)。

`tests`: 旧版のテストを流し、`decide` の呼出しごとに、同じファイルの状態で検査専用の入口も 1 件だけ呼ぶ。テストが旧版の中の
部品だけを差し替えている間の呼出しは、同じ条件にできないので比べずに数だけを数える(`excluded`)。
"""
import ast
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import types

# 値を投げ直す `raise` を持つ関数。呼出しを伴わないので、行で見る。
REPEATED = ('check_cmds', 'environment_command', 'main', 'git_output_dir_safe', 'check_git_place')
VARIABLES = {
    'worktree': 'DEV_WORKFLOW_LOOP_WORKTREE', 'plugin_root': 'DEV_WORKFLOW_LOOP_PLUGIN_ROOT',
    'DEV_WORKFLOW_LOOP_PUSH_REPO': 'DEV_WORKFLOW_LOOP_PUSH_REPO', 'DEV_WORKFLOW_LOOP_PUSH_REF': 'DEV_WORKFLOW_LOOP_PUSH_REF',
    'environment_state': 'DEV_WORKFLOW_ENV_STATE', 'environment_sha256': 'DEV_WORKFLOW_ENV_SHA256',
    'environment_guard': 'DEV_WORKFLOW_ENV_GUARD', 'environment_guard_sha256': 'DEV_WORKFLOW_ENV_GUARD_SHA256',
}


def raise_lines(source):
    """`raise` の文の行の番号と、文の始めの行。"""
    out = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Raise):
            for line in range(node.lineno, node.end_lineno + 1):
                out[line] = node.lineno
    return out


class Watch:
    """関数の呼出しと行を見て、通った `raise` の行を控える。"""

    def __init__(self, source, filename):
        self.filename = filename
        self.raises = raise_lines(source)
        self.reset()

    def reset(self):
        self.lines = set()

    def call(self, frame, event, _):
        code = frame.f_code
        if code.co_filename != self.filename:
            return None
        if code.co_name == 'other' or code.co_name == '__init__':
            line = self.raises.get(frame.f_back.f_lineno)
            if line is not None and frame.f_back.f_code.co_filename == self.filename:
                self.lines.add(line)
            return None
        return self.line if code.co_name in REPEATED else None

    def line(self, frame, event, _):
        if event == 'line' and frame.f_lineno in self.raises:
            self.lines.add(self.raises[frame.f_lineno])
        return self.line


def load(path, name):
    source = Path(path).read_text(encoding='utf-8')
    module = types.ModuleType(name)
    module.__file__ = str(path)
    exec(compile(source, str(path), 'exec'), module.__dict__)
    return source, module


def clock(now):
    """旧版の `time` の代わり。記録の時刻だけを固定する。書式の処理と経過の時間は、本物の関数へ渡す。"""
    return types.SimpleNamespace(strftime=lambda form: time.strftime(form, time.localtime(now)), monotonic=time.monotonic)


def stream():
    return io.TextIOWrapper(io.BytesIO(), encoding='utf-8', errors='surrogateescape', newline='\n', write_through=True)


def taken(path):
    """書かれた記録を読んでから消す。無ければ `None`。"""
    try:
        with open(path, 'rb') as handle:
            raw = handle.read()
        os.unlink(path)
    except OSError:
        return None
    return raw.hex()


def run_case(module, watch, row):
    os.environb.clear()
    for name, value in row['env'].items():
        os.environb[os.fsencode(name)] = bytes.fromhex(value)
    watch.reset()
    saved = sys.stdin, sys.stdout, sys.stderr, sys.argv
    out, err = stream(), stream()
    sys.stdin = types.SimpleNamespace(buffer=io.BytesIO(bytes.fromhex(row['stdin'])))
    sys.stdout, sys.stderr, sys.argv = out, err, ['loop-permission.py']
    crash = None
    sys.settrace(watch.call)
    try:
        code = module.main()
    except Exception as error:
        code, crash = 1, type(error).__name__
    finally:
        sys.settrace(None)
        sys.stdin, sys.stdout, sys.stderr, sys.argv = saved
    log = bytes.fromhex(row['env'].get('DEV_WORKFLOW_LOOP_PERMLOG', ''))
    record = taken(log) if log and not row.get('keep') else None
    return {'id': row['id'], 'exit': code, 'stdout': out.buffer.getvalue().hex(), 'stderr': err.buffer.getvalue().hex(), 'record': record,
            'crash': crash, 'lines': sorted(watch.lines)}


def batch(path, now):
    source, module = load(path, 'r4p_legacy')
    module.time = clock(now)
    watch = Watch(source, str(path))
    out = sys.stdout
    for line in sys.stdin:
        out.write(json.dumps(run_case(module, watch, json.loads(line)), ensure_ascii=True, separators=(',', ':')) + '\n')


# 1,200 段のフォルダは Mac のパスの上限を超える。
DARWIN_SKIP = ('test_h26_recursive_remove_denies_uninspectable_descendants_without_recursion_limit',)
# Mac では、旧版のテストが自分で飛ばす(inotify か /proc を使う)。実機と模擬の数がそろうように、どちらでも先に外す。
DARWIN_SELF_SKIP = ('test_guard_fifo_and_oversize_are_denied_without_open', 'test_places_that_differ_by_process_are_denied')


def replaceable(module):
    """旧版のテストが差し替える部品のうち、子の起動のほか。1 つでも違えば、差し替えている間の呼出し。"""
    return module.TREE_ITEMS, module.time, os.scandir, os.lstat, os.readlink


def old_tests(legacy, tests, fixture, work, now, as_darwin):
    import unittest
    # 旧版のテストは、同じフォルダの補助(`support_git`)を読む。
    sys.path.insert(0, str(Path(tests).parent))
    source, module = load(tests, 'r4p_old_tests')
    permission = module.PERMISSION
    if Path(permission.__file__).resolve() != Path(legacy).resolve():
        raise SystemExit('旧版のテストが、別の場所の旧版を読んでいる')
    original = permission.decide
    kept, started = replaceable(permission), subprocess.run
    rows, excluded, current = [], [], ['']

    def decide(inp, env):
        # 子の起動だけを差し替えた呼出しは、差し替えた子を 1 つも起動しなかったなら、同じ条件になる。
        fake = None if subprocess.run is started else subprocess.run
        real_git = fake and getattr(fake.side_effect, 'only_origin', False)   # `git` は本物のまま
        calls = lambda: sum(not real_git or call.args[0][0] != 'git' for call in fake.call_args_list) if fake else 0
        before = calls()
        result = original(inp, env)
        if replaceable(permission) != kept or calls() != before:
            excluded.append(current[0])
            return result
        log = os.path.join(work, f'a-{len(rows)}.log')
        # 判定が起動する `git` は、テストが足した環境変数も読む。
        values = {name: value for name, value in os.environ.items() if not name.startswith(('DEV_WORKFLOW_', 'LOOP_PERMISSION_'))}
        values |= {name: env[key] for key, name in VARIABLES.items() if env.get(key)}
        values |= {'DEV_WORKFLOW_LOOP_ALLOW': json.dumps(env['allow']), 'DEV_WORKFLOW_LOOP_PERMLOG': log, 'TZ': 'UTC'}
        row = {'id': f'A-{len(rows)}', 'env': {name: os.fsencode(value).hex() for name, value in values.items()}, 'stdin': json.dumps(inp).encode().hex()}
        native = None
        if fixture:
            with subprocess.Popen([fixture], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=work, env={
                    'TZ': 'UTC', 'LOOP_PERMISSION_CONTRACT_BATCH': '1', 'LOOP_PERMISSION_CONTRACT_NOW': str(now)}) as child:
                out, err = child.communicate(json.dumps(row).encode() + b'\n', timeout=60)
            native = {'exit': child.returncode, 'stdout': out.decode('ascii', 'replace'), 'stderr': err.decode('utf-8', 'replace'), 'record': taken(log)}
        rows.append({'id': row['id'], 'test': current[0], 'input': inp, 'legacy': [result[0], result[1], result[2], result[3][:500]], 'native': native})
        return result
    permission.decide = decide
    skip = DARWIN_SKIP + DARWIN_SELF_SKIP if as_darwin or sys.platform == 'darwin' else ()

    class Result(unittest.TestResult):
        def startTest(self, test):
            current[0] = test.id().rpartition('.')[2]
            super().startTest(test)
    suite = unittest.TestSuite(test for group in unittest.defaultTestLoader.loadTestsFromModule(module) for test in group if test.id().rpartition('.')[2] not in skip)
    result = Result()
    suite.run(result)
    json.dump({'rows': rows, 'excluded': excluded, 'tests': result.testsRun, 'skipped': len(result.skipped),
               'failures': [f'{test.id()}: {text[-600:]}' for test, text in result.failures + result.errors]}, sys.stdout)


def main():
    if sys.argv[1] == 'batch':
        batch(sys.argv[2], int(sys.argv[3]))
    elif sys.argv[1] == 'tests':
        old_tests(*sys.argv[2:6], int(sys.argv[6]), '--as-darwin' in sys.argv[7:])
    else:
        raise SystemExit('使い方が違う')


if __name__ == '__main__':
    main()
