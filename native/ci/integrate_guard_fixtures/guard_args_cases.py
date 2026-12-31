"""群 A(引数)の、まとめて流す場面。`integrate-guard.py` の 6 コマンドと `secret-profiles.py` の、誤りの文・ヘルプ・解析の結果。"""

PROGRAMS = ('integrate-guard.py', 'secret-profiles.py')
RESOLUTION = ['--dir', '--branch', '--reviewed-sha', '--base-sha', '--merge-result', '--expect-merge-result-sha256', '--exclude-ere']
REQUIRED = {
    'merge': ['--dir', '--branch', '--reviewed-sha', '--base', '--repo', '--exclude-ere'],
    'stage-resolved': RESOLUTION, 'commit': RESOLUTION,
    'check': ['--dir', '--sha', '--reviewed-sha', '--base-sha', '--exclude-ere'],
    'worktree': ['--dir', '--branch', '--head', '--exclude-ere'],
    'exclude': ['--dir', '--reviewed-sha', '--base-sha', '--previous', '--expect-previous-sha256'],
}
OPTIONAL = {'worktree': ['--baseline', '--expect-baseline-sha256', '--allow-path']}
COMMANDS = tuple(REQUIRED)
COLUMNS = [None, '', '0', '1', '10', '11', '12', '20', '21', '24', '30', '40', '60', '79', '80', '81', '100', '120', '200', '1000', 'abc', '-5', ' 70 ', '٧٠']


def required(command, *without):
    return [value for flag in REQUIRED[command] if flag not in without for value in (flag, 'v' + flag.strip('-'))]


def option_cases(add, label, front, full, flag):
    """1 つの引数の、書き方の全部。`front` はコマンドの名前。"""
    value = 'v' + flag.strip('-')
    shapes = {'space': [flag, value], 'equals': [f'{flag}={value}'], 'empty': [flag, ''], 'equals-empty': [f'{flag}='], 'twice': [flag, value, flag, value + '2'], 'no-value': [flag],
              'then-option': [flag, '--dir', 'x'], 'negative': [flag, '-3'], 'dash': [flag, '-'], 'dash-dash': [flag, '--', 'x'], 'option-shaped': [flag, '-x y'],
              'short': [flag[:-1], value], 'short-equals': [f'{flag[:-1]}={value}'], 'not-utf8': [flag, '\udcff\udc80'], 'odd-text': [flag, '日本 "語"\\\n\x7f😀']}
    shapes.update({f'prefix{size}': [flag[:size], value] for size in range(3, len(flag), 3)})
    for shape, more in shapes.items():
        add(f'{label}{flag}-{shape}', [*front, *full, *more])


EXTRAS = [['extra'], ['--bogus'], ['--bogus=1'], ['-x'], ['--', 'extra'], ['--'], ['-h'], ['--help'], ['--help=1'], ['-5'], ['--dir2', 'x'], ['a', 'b'], ['--bogus', 'value', 'other'],
          ['--\udcff'], ['--é'], ['--b c'], ['-b c'], ['---dir', 'x'], ['-dir', 'x'], ['--=x'], ['-hx'], ['\n'], [''], ['--e', 'x'], ['--ex', 'x'], ['--exp', 'x'], ['--expect', 'x'],
          ['--b', 'x'], ['--base', 'x'], ['--bas', 'x'], ['--r', 'x'], ['--re', 'x'], ['--d', 'x'], ['--h', 'x'], ['--he', 'x'], ['--a', 'x'], ['--s', 'x'], ['--p', 'x'], ['--c', 'x']]


def cases():
    """(名前, プログラム, argv, COLUMNS, PYTHONOPTIMIZE の有無) の一覧。"""
    out = []

    def adder(program, prefix):
        def add(name, argv, columns=None):
            out.append((f'A-{prefix}{name}', program, argv, columns, False))
            if name.startswith('help-') and columns in (None, '40') or name.startswith('top-'):
                out.append((f'A-O2-{prefix}{name}', program, argv, columns, True))
        return add
    add = adder(PROGRAMS[0], '')
    for command in (None, *COMMANDS):
        front = [command] if command else []
        for index, columns in enumerate(COLUMNS):
            add(f'help-{command or "top"}-{index}', [*front, '-h'], columns)
        for index, columns in enumerate(('20', '60', '200')):
            add(f'usage-{command or "top"}-{index}', [*front, '--bogus'], columns)
    top = [[], [''], ['bogus'], ['--'], ['-x'], ['--he'], ['--hel=x'], ['-hx'], ['-hh'], ['--help=x'], ['--', 'check'], ['check', '--'], ['-h', 'bogus'], ['--bogus', 'check'],
           ['check\udcff'], ['é'], ['-5'], ['-1.5'], ['Check'], ['chec'], ['stage_resolved'], ['--dir', 'x', 'check'], ['-', 'check'], ['check', 'merge'], ["it's"], ['a b'], ['a"b\'c'],
           ['\n'], ['--help', 'check'], ['check', '--help', 'x']]
    for index, argv in enumerate(top):
        add(f'top-{index}', argv)
    for command in COMMANDS:
        full = required(command)
        add(f'{command}-required', [command, *full])
        add(f'{command}-nothing', [command])
        for flag in REQUIRED[command]:
            add(f'{command}-without{flag}', [command, *required(command, flag)])
        for flag in REQUIRED[command] + OPTIONAL.get(command, []):
            option_cases(add, command, [command], full, flag)
        for index, more in enumerate(EXTRAS):
            add(f'{command}-extra-{index}', [command, *full, *more])
            add(f'{command}-front-{index}', [command, *more, *full])
        add(f'{command}-interleaved', [command, 'pos', *full])
        add(f'{command}-many-ere', [command, *full, '--exclude-ere', 'b', '--exclude-ere=c', '--exclude', 'd'])
    for index, more in enumerate((['--allow-path', 'b', '--allow-path=c', '--allow', ''], ['--baseline', 'a', '--expect-baseline-sha256', 'b'], ['--baseline', 'a'], ['--expect-baseline', 'b'],
                                  ['--base', 'x', '--expect', 'y'])):
        add(f'worktree-optional-{index}', ['worktree', *required('worktree'), *more])
    add = adder(PROGRAMS[1], 'secret-')
    for index, columns in enumerate(COLUMNS):
        add(f'help-{index}', ['-h'], columns)
        add(f'usage-{index}', ['--bogus'], columns)
    full = ['--cwd', 'v']
    for index, argv in enumerate([[], [''], ['--'], ['-x'], ['--help'], ['--he'], ['-hh'], ['--help=x'], ['x'], ['--cwd'], ['--ref', 'x'], ['--cwd='], ['--cw', 'x'], ['--c=x'], ['--r', 'x'],
                                  ['--ref', 'a', '--ref=b', '--re', 'c', '--cwd', 'x'], ['--cwd', 'x', '--cwd', 'y'], ['--cwd', 'x', 'y', 'z']]):
        add(f'top-{index}', argv)
    for flag in ('--cwd', '--ref'):
        option_cases(add, 'option', [], full, flag)
    for index, more in enumerate(EXTRAS):
        add(f'extra-{index}', [*full, *more])
        add(f'front-{index}', [*more, *full])
    names = [item[0] for item in out]
    if len(set(names)) != len(names):
        raise AssertionError('群 A の名前が重なっている')
    return out
