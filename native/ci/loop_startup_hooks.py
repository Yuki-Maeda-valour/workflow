#!/usr/bin/env python3
"""旧 `loop-startup.py` を、検査専用の差し込みつきで動かす(R4L の比較器用)。

    python3.10 loop_startup_hooks.py <loop-startup.py> <差し込みの JSON のパス> <旧スクリプトの引数>...

旧スクリプトを `__main__` として動かす(`sys.argv[0]` は旧スクリプトのパス。`runpy.run_path` と同じ `compile`・`exec` だが、
`runpy` 自身の読み込み(`os.stat` など)を数えないよう、包みを起動する直前に有効にする)。`time.monotonic` と `os`・`fcntl` の関数を包み、
Rust の example の `DEV_WORKFLOW_R4L_TEST_HOOKS` と同じ形の JSON(`native/crates/cli/src/commands/loop_startup/faults.rs` の冒頭)を同じ意味で受ける。
`clock`・`clock_log_hex`・`rules`(`op`・`suffix_hex`・`nth`・`phase`・`effects`)。数える呼出しは、旧スクリプトが呼んだものだけ。
到達の確かめだけに、`probe_log_hex`(記録を書くファイル)と `probe_unlimited`(刻みの上限を外す)も受ける(Rust は受けない。`loop_startup_probe.py`)。
`clock_log_hex` のファイルには、終了のときに `<時計を読んだ回数> <効果を行った規則の数>` の 1 行を書く(Rust の example と同じ)。
"""
import fcntl
import json
import os
import stat as stat_module
import sys
import time

# 計装(`loop_startup_probe.py`)を読み込むとき、作業ツリーに `__pycache__` を書かない(旧版の起動は、作業ツリーの外の読み込みだけにする)。
sys.dont_write_bytecode = True


def unhex(text):
    return bytes.fromhex(text)


def install(spec):
    rules = spec.get('rules', [])
    seen = [0] * len(rules)
    state = {'clock': 0, 'reads': 0, 'fired': 0, 'maxfd': 0}
    clock = spec.get('clock')

    def fire(op, path, phase):
        if not state.get('armed'):
            return None
        failure = None
        partial = None
        for index, rule in enumerate(rules):
            if rule['op'] != op or rule['phase'] != phase:
                continue
            if 'suffix_hex' in rule and not (path is not None and os.fsencode(path).endswith(unhex(rule['suffix_hex']))):
                continue
            seen[index] += 1
            if seen[index] != rule['nth']:
                continue
            state['fired'] += 1
            for effect in rule['effects']:
                kind = effect['kind']
                if kind == 'rename':
                    os.rename(unhex(effect['from_hex']), unhex(effect['to_hex']))
                elif kind == 'remove':
                    target = unhex(effect['path_hex'])
                    if os.path.isdir(target) and not os.path.islink(target):
                        import shutil
                        shutil.rmtree(target)
                    else:
                        os.unlink(target)
                elif kind == 'mkfifo':
                    os.mkfifo(unhex(effect['path_hex']), 0o600)
                elif kind == 'mkdir':
                    os.mkdir(unhex(effect['path_hex']))
                elif kind == 'write_file':
                    with open(unhex(effect['path_hex']), 'wb') as handle:
                        handle.write(unhex(effect['data_hex']))
                elif kind == 'symlink':
                    os.symlink(unhex(effect['target_hex']), unhex(effect['path_hex']))
                elif kind == 'fail':
                    failure = OSError(effect['errno'], os.strerror(effect['errno']))
                elif kind == 'interrupt':
                    failure = KeyboardInterrupt()
                elif kind == 'partial':
                    partial = effect['bytes']
        if failure is not None:
            raise failure
        return partial

    def wrap(module, name, op, path_index=None):
        original = getattr(module, name)

        def call(*args, **kwargs):
            path = args[path_index] if path_index is not None and len(args) > path_index else None
            fire(op, path, 'before')
            result = original(*args, **kwargs)
            if op == 'open' and isinstance(result, int):
                state['maxfd'] = max(state['maxfd'], result)
            fire(op, path, 'after')
            return result
        setattr(module, name, call)

    wrap(os, 'open', 'open', 0)
    wrap(os, 'fstat', 'fstat')
    wrap(os, 'read', 'read')
    wrap(os, 'fsync', 'fsync')
    wrap(os, 'close', 'close')
    wrap(os, 'readlink', 'readlink', 0)
    wrap(os, 'getcwd', 'getcwd')
    # `os.stat(..., follow_symlinks=False)` と `os.lstat`。
    original_stat, original_lstat = os.stat, os.lstat

    def stat_call(*args, **kwargs):
        fire('stat', args[0], 'before')
        result = original_stat(*args, **kwargs)
        fire('stat', args[0], 'after')
        return result

    def lstat_call(*args, **kwargs):
        fire('stat', args[0], 'before')
        result = original_lstat(*args, **kwargs)
        fire('stat', args[0], 'after')
        return result
    os.stat, os.lstat = stat_call, lstat_call
    original_write = os.write

    def write_call(fd, data):
        partial = fire('write', None, 'before')
        result = original_write(fd, data[:partial] if partial is not None else data)
        fire('write', None, 'after')
        return result
    os.write = write_call
    original_flock = fcntl.flock

    def flock_call(fd, operation):
        op = 'unlock' if operation == fcntl.LOCK_UN else 'lock'
        fire(op, None, 'before')
        result = original_flock(fd, operation)
        fire(op, None, 'after')
        return result
    fcntl.flock = flock_call
    original_monotonic = time.monotonic

    def monotonic_call():
        if state.get('armed'):
            state['reads'] += 1
        fire('monotonic', None, 'before')
        if clock and state.get('armed'):
            value = clock[min(state['clock'], len(clock) - 1)]
            state['clock'] += 1
        else:
            value = original_monotonic()
        fire('monotonic', None, 'after')
        return value
    time.monotonic = monotonic_call
    return state


def main():
    script, hooks = sys.argv[1], sys.argv[2]
    spec = json.load(open(hooks, encoding='utf-8'))
    state = install(spec)
    sys.argv = [script] + sys.argv[3:]
    code = 0
    probe = None
    try:
        with open(script, 'rb') as handle:
            data = handle.read()
        scope = {'__name__': '__main__', '__file__': script, '__builtins__': __builtins__}
        if 'probe_log_hex' in spec:
            # 到達の確かめだけに使う計装(`loop_startup_probe.py`)。比べる対象の旧版は、計装しない。
            import loop_startup_probe
            code_object, probe = loop_startup_probe.instrument(data.decode('utf-8'), script, unlimited=bool(spec.get('probe_unlimited')))
            scope['__probe__'] = probe
            scope['__probe_sys__'] = sys
        else:
            code_object = compile(data, script, 'exec')
        state['armed'] = True
        exec(code_object, scope)
    except SystemExit as exit_:
        code = exit_.code
    finally:
        if 'clock_log_hex' in spec:
            with open(unhex(spec['clock_log_hex']), 'w') as handle:
                handle.write('%d %d\n' % (state['reads'], state['fired']))
        if probe is not None:
            with open(unhex(spec['probe_log_hex']), 'w') as handle:
                json.dump({'ticks': probe.ticks, 'stops': probe.stops, 'maxfd': state['maxfd']}, handle)
    raise SystemExit(code)


if __name__ == '__main__':
    main()
