import collections, glob, json, re, sys
rows = [json.loads(l) for f in sorted(glob.glob(sys.argv[1])) for l in open(f)]
by = collections.defaultdict(list)
for r in rows: by[r['case']].append(r)
for c, rs in by.items():
    n = collections.Counter()
    for r in rs:
        text = '\n'.join(r['notes'] + [r['bad'] or ''])
        for old, new in re.findall(r'測り直した回数 旧版 (\d+) 回\(上限 \d+ 回\)・Rust (\d+) 回', text)[:1]: n['旧版'] += int(old); n['Rust'] += int(new); n['入った組'] += (int(old) + int(new)) > 0
    print(f"{c}: {len(rs)} 組・不合格 {sum(r['bad'] is not None for r in rs)} 組・測り直し 旧版 {n['旧版']} 回 Rust {n['Rust']} 回(入った組 {n['入った組']})・1 組 {min(r['sec'] for r in rs)}〜{max(r['sec'] for r in rs)} 秒")
print('== 測り直しの候補の全文'); seen = collections.Counter(re.sub(r' \d+ 回目', '', l) for r in rows for l in r['notes'] + (r['bad'] or '').split('\n') if '測り直しの候補' in l)
for l, k in seen.most_common(): print(k, '回', l[:4000])
print('== 不合格の文')
for r in rows:
    if r['bad']: print('---', r['case'], r['bad'][:5000])
