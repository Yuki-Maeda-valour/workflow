"""群 A(引数)の場面。8 コマンドの、誤りの文・ヘルプ・終了値・解析の結果(欄の名前・型・値)。"""

COMMANDS = ('start', 'take', 'seal', 'verify', 'run-checks', 'attest', 'finalize', 'pr-evidence')
COMMON = ['--cwd', '--state', '--exclude-ere', '--accept', '--task-body', '--expect-task-body-sha256', '--task-id', '--task-dir', '--task-root']
LATER = ['--review-input', '--task-transition', '--expected-task', '--expect-task-sha256', '--evidence', '--expect-evidence-sha256', '--mode']
OPTIONS = {
    'start': COMMON + ['--task-md', '--quality-path'],
    'take': COMMON + ['--task-md', '--quality-path', '--start-state', '--expect-start-sha256', '--phase', '--reviewer'],
    'seal': COMMON + ['--expect-state-sha256', '--review-input'],
    'verify': COMMON + ['--expect-state-sha256'] + LATER,
    'run-checks': COMMON + ['--expect-state-sha256'] + LATER + ['--checks-file', '--expect-checks-sha256', '--timeout', '--out'],
    'attest': COMMON + ['--expect-state-sha256'] + LATER + ['--checks', '--expect-checks-sha256', '--review-result', '--expect-review-sha256',
                                                            '--hold-reason', '--hold-next', '--out'],
    'finalize': COMMON + ['--expect-state-sha256'] + LATER + ['--transition', '--out'],
    'pr-evidence': COMMON + ['--expect-state-sha256'] + LATER,
}
REQUIRED = {
    'start': [], 'take': ['--start-state', '--expect-start-sha256'], 'seal': ['--expect-state-sha256', '--review-input'],
    'verify': ['--expect-state-sha256'], 'run-checks': ['--expect-state-sha256', '--checks-file', '--expect-checks-sha256', '--out'],
    'attest': ['--expect-state-sha256', '--out'], 'finalize': ['--expect-state-sha256', '--transition', '--out'], 'pr-evidence': ['--expect-state-sha256'],
}
CHOICES = {'--phase': ('implementation', 'doc', 'hold'), '--task-transition': ('complete', 'pending'), '--transition': ('complete', 'pending'),
           '--mode': ('pre-stage', 'stage', 'commit')}
TIMEOUTS = ['0', '1', '600', '-5', '+7', ' 8 ', '1_000', '_1', '1__0', '007', '0x10', '1.5', '1e3', '', ' ', 'abc', '٣', '１２', '-0', '\t9\n', '10L',
            '99999999999999999999999999', '9' * 400, '9' * 4300, '9' * 4301, '²', '1\u00a0', 'nan', 'inf', '--5']
COLUMNS = [None, '', '0', '1', '10', '11', '12', '20', '21', '24', '30', '40', '60', '79', '80', '81', '100', '120', '200', '1000', 'abc', '-5', ' 70 ', '٧٠']


def value_of(flag):
    if flag in CHOICES:
        return CHOICES[flag][0]
    return '5' if flag == '--timeout' else 'v' + flag.strip('-')


def required(command, *without):
    args = []
    for flag in ['--cwd', '--state', '--exclude-ere'] + REQUIRED[command]:
        if flag not in without:
            args += [flag, value_of(flag)]
    return args


def cases():
    """(名前, argv, COLUMNS) の一覧。"""
    out = []

    def add(name, argv, columns=None):
        out.append(('A-' + name, argv, columns))

    for command in (None, *COMMANDS):
        for index, columns in enumerate(COLUMNS):
            add(f'help-{command or "top"}-{index}', ([command] if command else []) + ['-h'], columns)
        for index, columns in enumerate(('20', '60', '200')):
            add(f'usage-{command or "top"}-{index}', ([command] if command else []) + ['--bogus'], columns)
    top = [[], [''], ['bogus'], ['--'], ['-x'], ['--he'], ['--hel=x'], ['-hx'], ['-hh'], ['--help=x'], ['--', 'verify'], ['verify', '--'], ['-h', 'bogus'],
           ['--bogus', 'verify'], ['verify\udcff'], ['é'], ['-5'], ['-1.5'], ['Verify'], ['verif'], ['run_checks'], ['--cwd', 'x', 'start'], ['-', 'start'],
           ['start', 'take'], ["it's"], ['a b'], ['a"b\'c'], ['\n'], ['--help', 'start'], ['start', '--help', 'x']]
    for index, argv in enumerate(top):
        add(f'top-{index}', argv)
    for command in COMMANDS:
        full = required(command)
        add(f'{command}-required', [command] + full)
        add(f'{command}-nothing', [command])
        for flag in ['--cwd', '--state', '--exclude-ere'] + REQUIRED[command]:
            add(f'{command}-without{flag}', [command] + required(command, flag))
        for flag in OPTIONS[command]:
            value = value_of(flag)
            label = f'{command}{flag}'
            add(f'{label}-space', [command] + full + [flag, value])
            add(f'{label}-equals', [command] + full + [f'{flag}={value}'])
            add(f'{label}-empty', [command] + full + [flag, ''])
            add(f'{label}-equals-empty', [command] + full + [f'{flag}='])
            add(f'{label}-twice', [command] + full + [flag, value, flag, value + ('' if flag in CHOICES or flag == '--timeout' else '2')])
            add(f'{label}-no-value', [command] + full + [flag])
            add(f'{label}-then-option', [command] + full + [flag, '--cwd', 'x'])
            add(f'{label}-negative', [command] + full + [flag, '-3'])
            add(f'{label}-dash', [command] + full + [flag, '-'])
            add(f'{label}-dash-dash', [command] + full + [flag, '--', 'x'])
            add(f'{label}-option-shaped', [command] + full + [flag, '-x y'])
            add(f'{label}-short', [command] + full + [flag[:-1], value])
            add(f'{label}-short-equals', [command] + full + [f'{flag[:-1]}={value}'])
            for size in range(3, len(flag), 3):
                add(f'{label}-prefix{size}', [command] + full + [flag[:size], value])
            if flag in CHOICES:
                for choice in CHOICES[flag]:
                    add(f'{label}-choice-{choice}', [command] + full + [flag, choice])
                for index, bad in enumerate(('bogus', 'Complete', "it's", 'comp', '\udcff', 'a\nb', '日本', '\x7f\u200b')):
                    add(f'{label}-bad-{index}', [command] + full + [flag, bad])
        extras = [['extra'], ['--bogus'], ['--bogus=1'], ['-x'], ['--', 'extra'], ['--'], ['-h'], ['--help'], ['--help=1'], ['-5'], ['--cwd2', 'x'], ['a', 'b'],
                  ['--bogus', 'value', 'other'], ['--\udcff'], ['--é'], ['--b c'], ['-b c'], ['---cwd', 'x'], ['-cwd', 'x'], ['--=x'], ['-hx'], ['\n'], [''],
                  ['--e', 'x'], ['--t', 'x'], ['--task', 'x'], ['--expect', 'x'], ['--re', 'x'], ['--c', 'x'], ['--s', 'x'], ['--ex', 'x'], ['--task-', 'x']]
        for index, more in enumerate(extras):
            add(f'{command}-extra-{index}', [command] + full + more)
            add(f'{command}-front-{index}', [command] + more + full)
        add(f'{command}-interleaved', [command, 'pos'] + full)
        add(f'{command}-many-ere', [command] + full + ['--exclude-ere', 'b', '--exclude-ere=c', '--exclude', 'd'])
        add(f'{command}-values', [command] + full + ['--accept', '日本 "語"\\\n\udcff\x7f', '--task-id', '😀'])
    for index, value in enumerate(TIMEOUTS):
        add(f'timeout-{index}', ['run-checks'] + required('run-checks') + ['--timeout', value])
        add(f'timeout-equals-{index}', ['run-checks'] + required('run-checks') + [f'--timeout={value}'])
    for index, value in enumerate(('b', '\udcff')):
        add(f'reviewer-{index}', ['take'] + required('take') + ['--reviewer', 'a', '--reviewer', value, '--quality-path', 'q', '--quality-path', ''])
    names = [name for name, _, _ in out]
    if len(set(names)) != len(names):
        raise AssertionError('群 A の名前が重なっている')
    return out
