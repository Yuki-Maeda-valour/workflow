"""R4L の比較器の strace の記録の読み取り(プロセスも OS も触らない純粋な関数)。

記録は `strace -f -y -s 4096 -o <file>` の形。対象の `execve` の後だけを数え、系呼出しを「そろえた単位」へ直す:
stat の仲間(`lstat`・`fstat`・`newfstatat`・`statx`)→ `stat`、`open`・`openat`・`openat2` → `open`、`read`・`readlink`・`flock`・`write`・`fsync`・`close`。
パスは、`-y` の注釈(`3</tmp/x>`)で fd をパスにし、fd の番号は伏せる。範囲は、`/`・`/tmp`・テスト用の根の下のパス(と、そこから得た fd)への
呼出しと、fd 1・2 への `write`。Python の起動と標準ライブラリの読み込みは、範囲に入らない。
"""
import re

LINE = re.compile(r'^(?:\[pid\s+)?(\d+)\]?\s+(\w+)\((.*)\)\s+=\s+(-?\d+|\?)(\S*(?:<[^>]*>)?)\s*(.*)$')
STAT = {'lstat', 'stat', 'fstat', 'newfstatat', 'statx', 'fstatat64', 'stat64', 'lstat64', 'fstat64'}
OPEN = {'open', 'openat', 'openat2'}
IGNORED_FLAGS = {'O_LARGEFILE'}


def parse_line(text):
    """1 行を (名前, 引数の文字列, 戻り値, 戻りの注釈, 残り) にする。読めない行は None。"""
    match = LINE.match(text.rstrip('\n'))
    if not match:
        return None
    _pid, name, args, ret, annotation, rest = match.groups()
    return name, args, ret, annotation, rest


def after_last_execve(lines):
    """最後の成功した `execve` の後の行(対象自身の起動の後)。無ければ全部。"""
    last = None
    for index, line in enumerate(lines):
        parsed = parse_line(line)
        if parsed and parsed[0] == 'execve' and parsed[2] == '0':
            last = index
    return lines[last + 1:] if last is not None else list(lines)


def split_args(args):
    """引数の文字列を、引用符と括弧を数えて `,` で分ける。"""
    parts, depth, current, quote = [], 0, [], False
    index = 0
    while index < len(args):
        char = args[index]
        if quote:
            current.append(char)
            if char == '\\':
                current.append(args[index + 1])
                index += 1
            elif char == '"':
                quote = False
        elif char == '"':
            quote = True
            current.append(char)
        elif char in '{[(<':
            depth += 1
            current.append(char)
        elif char in '}])>':
            depth -= 1
            current.append(char)
        elif char == ',' and depth == 0:
            parts.append(''.join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    if current:
        parts.append(''.join(current).strip())
    return parts


def fd_path(token):
    """`3</tmp/x>` から `/tmp/x`。`AT_FDCWD</tmp>` は作業場所。注釈が無ければ None。"""
    match = re.match(r'^(?:\d+|AT_FDCWD)<(.*)>$', token)
    return match.group(1) if match else None


def unquote(token):
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        return token[1:-1]
    return None


def in_scope(path, root):
    return path in ('/', '/tmp') or (path is not None and (path == root or path.startswith(root + '/')))


def errno_of(ret, rest):
    if ret.startswith('-'):
        match = re.match(r'(E[A-Z0-9]+)', rest)
        return match.group(1) if match else 'E?'
    return None


def units(lines, root, sized=True):
    """そろえた単位の並び。各要素は (単位, パス, 細目, 結果) のタプル。"""
    return [unit for unit, _index in unit_positions(lines, root, sized)]


def unit_positions(lines, root, sized=True):
    """`units` と同じ並びで、各単位の、記録(`lines`)の中の行の番号を付けたもの。要素は (単位, 行の番号)。"""
    out = []
    offset = len(lines) - len(after_last_execve(lines))
    for index, line in enumerate(after_last_execve(lines), offset):
        parsed = parse_line(line)
        if not parsed:
            continue
        name, args, ret, annotation, rest = parsed
        parts = split_args(args)
        error = errno_of(ret, rest)
        if name in ('fstat', 'fstat64'):
            # `fstat(N<パス>, …)` は、引数が fd(名前の文字列でない)なので、パスは `-y` の注釈から取る。範囲の外の fd は入れない。
            path = fd_path(parts[0])
            if path is not None and in_scope(path, root):
                out.append((('stat', path, None, error), index))
            continue
        if name in STAT or name in OPEN or name in ('readlink', 'readlinkat'):
            at = name in ('newfstatat', 'statx', 'openat', 'openat2', 'readlinkat', 'fstatat64')
            base = fd_path(parts[0]) if at else None
            literal = unquote(parts[1] if at else parts[0])
            if literal is None:
                continue
            if at and literal == '':
                path = base
            elif literal.startswith('/'):
                path = literal
            else:
                path = base.rstrip('/') + '/' + literal if base else literal
            if path is None or not in_scope(path, root):
                continue
            if name in OPEN:
                flags = sorted(f for f in re.findall(r'O_[A-Z_]+', ' '.join(parts[2:4])) if f not in IGNORED_FLAGS)
                out.append((('open', path, tuple(flags), error), index))
            elif name.startswith('readlink'):
                out.append((('readlink', path, None, error), index))
            else:
                out.append((('stat', path, None, error), index))
        elif name in ('read', 'flock', 'fsync', 'close', 'write'):
            path = fd_path(parts[0])
            if name == 'write' and parts[0].split('<')[0] in ('1', '2'):
                out.append((('write', 'stdout' if parts[0].startswith('1') else 'stderr', int(parts[-1]) if sized else None, int(ret) if sized and ret.lstrip('-').isdigit() else None), index))
                continue
            if path is None or not in_scope(path, root):
                continue
            if name == 'read':
                out.append((('read', path, int(parts[-1]), int(ret) if ret.isdigit() else error), index))
            elif name == 'flock':
                out.append((('flock', path, parts[1], error), index))
            elif name == 'write':
                out.append((('write', path, int(parts[-1]), int(ret) if ret.lstrip('-').isdigit() else None), index))
            else:
                out.append(((name, path, None, error), index))
    # Python の起動(`getpath` の `/` の `stat` など)は、範囲に入らない。旧スクリプトの最初の呼出し(`realpath` の `/tmp`・根の下・fd 1 と 2 への書き出し)から数える。
    for position, (unit, _index) in enumerate(out):
        if unit[0] == 'write' and unit[1] in ('stdout', 'stderr'):
            return out[position:]
        if unit[0] == 'stat' and unit[1] == '/tmp':
            return out[position:]
    return out


def injected_line(lines):
    """注入した行の番号(無ければ None)。失敗・戻り値の注入は `(INJECTED)` の印が付く。信号の注入は印が無く、
    `--- SIGxxx {…si_code=SI_KERNEL…} ---` の行の直前の系呼出しの行を返す。"""
    for index, line in enumerate(lines):
        if '(INJECTED)' in line:
            return index
        if re.search(r'--- SIG\w+ \{[^}]*si_code=SI_KERNEL', line) and index > 0:
            return index - 1
    return None


def pid_of(line):
    match = re.match(r'^(?:\[pid\s+)?(\d+)', line)
    return match.group(1) if match else None


def join_unfinished(lines):
    """ほかのスレッドの行が割り込んで 2 行に分かれた系呼出し(`<unfinished ...>` と `<... 名前 resumed>`)を、終わった所の 1 行にまとめる。
    終わらなかったもの(`exit` など)は、始まりの行のまま残す(`parse_line` は読まない)。"""
    out, waiting = [], {}
    for line in lines:
        pid = pid_of(line)
        start = re.match(r'^(.*?)\s*<unfinished \.\.\.>$', line)
        rest = re.match(r'^(?:\[pid\s+)?\d+\]?\s+<\.\.\. \w+ resumed>(.*)$', line)
        if start:
            waiting[pid] = len(out), start.group(1)
            out.append(line)
        elif rest and pid in waiting:
            position, head = waiting.pop(pid)
            out[position] = None
            tail = rest.group(1)
            out.append(head + (' ' if head.endswith(',') and not tail.startswith(' ') else '') + tail)
        else:
            out.append(line)
    return [line for line in out if line is not None]


def signal_masks(lines, start='[]'):
    """各行を終えた所の、その行のスレッドが止めている信号の集まり(strace の書き方。`[]`・`[INT]`・`~[RTMIN RT_1 RT_2]` など)の並び。
    最初のスレッドは `start` から始まり、`clone` で作られたスレッドは、作ったスレッドの集まりを受け継ぐ。`lines` は `join_unfinished` を通したもの。"""
    masks, now, parents = [], {}, {}
    for line in lines:
        parsed = parse_line(line)
        if parsed and parsed[0] in ('clone', 'clone3') and parsed[2].isdigit():
            parents[parsed[2]] = pid_of(line)
    for line in lines:
        pid = pid_of(line)
        if pid not in now:
            now[pid] = now.get(parents.get(pid), start)
        parsed = parse_line(line)
        if parsed and parsed[0] == 'rt_sigprocmask' and parsed[2] == '0':
            how, given = split_args(parsed[1])[:2]
            if given != 'NULL':
                now[pid] = changed_mask(now[pid], how, given)
        masks.append(now[pid])
    return masks


def changed_mask(mask, how, given):
    names = lambda text: set(text.strip('~[]').split())
    if how == 'SIG_SETMASK':
        return given
    if how == 'SIG_BLOCK' and given.startswith('~'):
        return given
    if mask.startswith('~') or given.startswith('~'):
        return mask  # ほとんど全部を止めた間の、細かい足し引き(スレッドを作る所)は、`SIGINT` に関わらない。
    return '[%s]' % ' '.join(sorted(names(mask) | names(given) if how == 'SIG_BLOCK' else names(mask) - names(given)))


def holds_sigint(mask):
    return ('INT' in mask.strip('~[]').split()) != mask.startswith('~')


def count_before(lines, index, name):
    """`index` 行目までに現れた同じ名前の系呼出しの数(`index` 行目を含む。注入の `when=` の初めの見積り)。
    strace の `when=` は、すべてのスレッドを通した、その名前の系呼出しの回数。"""
    total = 0
    for line in lines[:index + 1]:
        parsed = parse_line(line)
        if parsed and parsed[0] == name:
            total += 1
    return total
