import collections, glob, json, sys
rows = [json.loads(l) for f in sorted(glob.glob(sys.argv[1])) for l in open(f)]
seen = collections.defaultdict(list)
for r in rows: seen[bytes.fromhex(r['stderr']), r['code'], r['stdout']].append(r['gap'])
print('全回数', len(rows), '形', len(seen), '2 回目の前に終わっていた回', sum(r['late'] for r in rows))
normals = [t for (t, c, o) in seen if t.startswith(b'Traceback (most recent call last):\n') and t.endswith(b'\nKeyboardInterrupt\n') and b'Exception ignored' not in t]
def form(t):
    if t.endswith(b'\n') and any(len(t) - 1 < len(n) and t != n and n.startswith(t[:-1]) for n in normals): return 'A(一部分+改行)'
    if t in normals: return 'ふつう'
    if any(t != n and n.startswith(t) for n in normals): return '改行の無い一部分' if t else '空'
    return 'そのほか'
total = collections.Counter()
for (t, c, o), g in seen.items(): total[form(t)] += len(g)
print('内訳', dict(total))
for (t, c, o), g in sorted(seen.items(), key=lambda x: -len(x[1])):
    print(f'--- {len(g)} 回・{form(t)}・{len(t)} バイト・終了値 {c}・標準出力 {bytes.fromhex(o)!r}・間隔 {min(g)}〜{max(g)} ミリ秒\n{t!r}')
