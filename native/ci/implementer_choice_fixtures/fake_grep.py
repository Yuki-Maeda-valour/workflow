"""GNU grep が無い機械(CI の Mac)で使う、`grep -Eiz`・`-Eqz`・`-Eiqz` の代わり(R4K の比較器用)。

比較器が、1 行目に比較用の Python の絶対パスを足して `PATH` の記録係の先に置く。読める正規表現は、
`diff-snapshot.sh --print-exclude-ere` が glob から作る形だけ。本物と同じ答えを返すことは、Linux の同じ件で毎回確かめる。
"""
import re
import sys


def translate(ere):
    """glob から作った ERE を、NUL 区切りの 1 項目に当てる Python の正規表現へ直す。"""
    out, index = [], 0
    while index < len(ere):
        char = ere[index:index + 1]
        if char == b'\\':
            out.append(re.escape(ere[index + 1:index + 2]))
            index += 2
            continue
        if ere.startswith(b'[^/]', index):
            out.append(b'[^/]')
            index += 4
            continue
        out.append({b'^': rb'\A', b'$': rb'\Z', b'.': b'.', b'*': b'*', b'?': b'?', b'(': b'(?:', b')': b')',
                    b'|': b'|'}.get(char) or re.escape(char))
        index += 1
    return b''.join(out)


def matches(ere, data, ignore_case):
    """当たった項目の並び(入力の順)。"""
    pattern = re.compile(translate(ere), re.DOTALL | (re.IGNORECASE if ignore_case else 0))
    items = data.split(b'\0')
    if items and items[-1] == b'':
        items.pop()
    return [item for item in items if pattern.search(item)]


def main():
    import os
    flags, dashes, ere = (os.fsencode(item) for item in sys.argv[1:4])
    if flags not in (b'-Eiz', b'-Eqz', b'-Eiqz') or dashes != b'--' or len(sys.argv) != 4:
        return 2
    found = matches(ere, sys.stdin.buffer.read(), b'i' in flags)
    if b'q' not in flags:
        sys.stdout.buffer.write(b''.join(item + b'\0' for item in found))
        sys.stdout.buffer.flush()
    return 0 if found else 1


if __name__ == '__main__':
    sys.exit(main())
