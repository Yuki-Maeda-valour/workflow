#!/bin/sh
# 決めた答えを返す git(#615)。`git` という名前のリンクから起動する。答えは、リンクの隣の `answers/<引数>`(`/` は `_`)。無ければ失敗する。
# 呼び出しは、答えの無い物も含めて `asked` に 1 行ずつ残す。先頭の 8 語(-C と、その場所と、安全用のオプション)は落とす。
shift 8
here=${0%/*}
printf '%s\n' "$*" >>"$here/asked"
exec cat "$here/answers/$(printf %s "$*" | tr / _)"
