"""R4H-2(#548)の比較で、旧版 host-check.py の部品を動かす側。比較器 `check_r4h2.py` だけが起動する。

  python3 -I -B r4h2_driver.py <旧版のパス> on       # PyYAML 6.0.3 を読める環境
  python3 -I -B -S r4h2_driver.py <旧版のパス> off   # site-packages を読まないので、`import yaml` が本当に失敗する環境

標準入力の JSON の行を 1 行ずつ読み、結果を 1 行ずつ書く。入出力の形は、検査専用の入口 `r4h_contract` の部品の検査と同じ。
旧版だけに足す物は、拒否の `line`(`raise` の行の番号。補助の `stop()` は呼び出しの行の番号)と、次の 2 つの `op`。

- `depth_probe`: `cross_check_yaml` のフレームの深さを、`RecursionError` が出るまでの段の数から測る。
- `nesting_limit`: 入れ子の形と深さの組で、旧版が最後に通す段の数を測る。

呼び出しの深さ(module 1・main 2・invoke 3・旧版の関数 4)は境目に効くので、この並びを変えない。
"""
import json
import sys
import types

PYYAML_VERSION = '6.0.3'
# 入れ子の形と、測るときに最初に試す段(外れたら 1 から探し直す)。
SHAPES = {'flow_list': 490, 'flow_map': 489, 'block_list': 489, 'block_map': 289, 'merge': 488, 'value': 489}
BLOCK_MAP_FILL = 200
NESTING_CEILING = 1200
UNREADABLE = 'エスケープのある frontmatter を YAML として読めない'


def nested(shape, n):
    """`shape` を `n` 段入れ子にした frontmatter。鍵の字面は無く、エスケープがある(1 回目も読み直しも照らし合わせを通る)。"""
    if shape == 'flow_list':
        body = 'z: ' + '[' * n + '0' + ']' * n
    elif shape == 'flow_map':
        body = 'z: ' + '{a: ' * n + '0' + '}' * n
    elif shape == 'block_list':
        body = 'z:\n ' + '- ' * n + '0'
    elif shape == 'block_map':
        # 字下げだけで 490 段にすると範囲の上限(65,536 文字)を超えるので、残りの段は 1 行の列で埋める。
        body = 'z:\n' + ''.join(' ' * i + 'a:\n' for i in range(1, n + 1)) + ' ' * (n + 1) + '- ' * BLOCK_MAP_FILL + '0'
    elif shape == 'merge':
        body = 'z: ' + '{<<: ' * n + '{a: 0}' + '}' * n
    elif shape == 'value':
        body = 'z: ' + '!!str {=: ' * n + 'x' + '}' * n
    else:
        raise ValueError(shape)
    return ('---\nq: a\\b\n' + body + '\n---\n').encode()


def text(points):
    return ''.join(map(chr, points))


def points(value):
    return list(map(ord, value))


def optional(rules):
    return None if rules is None else [points(rule) for rule in rules]


def value_in(value):
    if value is None or type(value) is bool:
        return value
    (kind, inner), = value.items()
    if kind == 'i':
        return int(inner)
    if kind == 's':
        return text(inner)
    if kind == 'l':
        return [value_in(item) for item in inner]
    if kind == 'd':
        return {value_in(key): value_in(item) for key, item in inner}
    raise ValueError(kind)


def value_out(value):
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        return {'i': str(value)}
    if type(value) is str:
        return {'s': points(value)}
    if type(value) is list:
        return {'l': [value_out(item) for item in value]}
    if type(value) is dict:
        return {'d': [[value_out(key), value_out(item)] for key, item in value.items()]}
    raise ValueError(type(value))


def rule_out(rule):
    return [rule[0], *map(points, rule[1:])]


def invoke(extra, function, *args):
    """`function` を、この関数より `extra` 段深いフレームから呼ぶ。"""
    if extra:
        return invoke(extra - 1, function, *args)
    return function(*args)


def calls(module, op, args):
    """`op` の (足す段の数, 関数, 引数, 結果の直し方)。"""
    plain = lambda value: value
    texts = lambda name: [text(item) for item in args[name]]
    if op == 'frontmatter_grants':
        # 旧版の関数は invoke の 1 つ下(4)、cross_check_yaml はその下(5)。
        return args['depth'] - 5, module.frontmatter_grants, (bytes.fromhex(args['raw']),), optional
    if op == 'cross_check_yaml':
        found = args['found']
        return args['depth'] - 4, module.cross_check_yaml, (text(args['region']), found if found is None else texts('found')), plain
    if op == 'key_guard_count':
        return 0, lambda value: len(module.KEY_GUARD.findall(value)), (text(args['text']),), plain
    if op == 'has_key_text':
        return 0, lambda value: module.KEY_GUARD.search(value) is not None, (text(args['text']),), plain
    if op in ('split_rules', 'host_split', 'split_both'):
        return 0, getattr(module, op), (text(args['value']),), optional
    if op in ('scalar', 'repair_like_host', 'normalize_region', 'frontmatter_region'):
        (value,) = args.values()
        return 0, getattr(module, op), (text(value),), lambda value: None if value is None else points(value)
    if op in ('flow_items', 'parse_frontmatter_lines'):
        return 0, getattr(module, op), (text(args['text']),), optional
    if op == 'validate_direct_allow_rules':
        return 0, module.validate_direct_allow_rules, (value_in(args['rules']), text(args['kind'])), optional
    if op == 'permission_allow':
        return 0, module.permission_allow, (value_in(args['settings']), text(args['kind'])), optional
    if op == 'direct_allow_policy':
        return 0, module.direct_allow_policy, (value_in(args['settings']), texts('allowed_tools')), \
            lambda value: [value_out(value[0]), optional(value[1])]
    if op == 'known_tool':
        return 0, module.known_tool, (text(args['tool']),), plain
    if op == 'parse_rule':
        return 0, module.parse_rule, (text(args['rule']),), rule_out
    if op == 'word_prefix':
        return 0, module.word_prefix, (text(args['text']), text(args['prefix'])), plain
    if op == 'effective_allow':
        return 0, module.effective_allow, (texts('allow'), args['classifier']), \
            lambda value: [[rule_out(rule) for rule in value[0]], sorted(map(points, value[1]))]
    if op == 'covered':
        return 0, module.covered, (text(args['rule']), texts('allow'), args['classifier']), plain
    if op == 'judge_rules':
        return 0, module.judge_rules, (texts('rules'), texts('allow'), args['classifier']), optional
    if op == 'scan':
        return 0, scan, (module, args['name']), plain
    if op == 'depth_probe':
        return args['depth'] - 5, depth_probe, (module, bytes.fromhex(args['raw'])), plain
    if op == 'nesting_limit':
        return args['depth'] - 5, nesting_limit, (module, args['shape']), plain
    raise ValueError(op)


def scan(module, name):
    """旧版の正規表現と判定を、全部の文字番号に当てる。"""
    every = range(0x110000)
    if name == 'space':
        return [c for c in every if chr(c).isspace()]
    if name == 'leading_blank':
        return [c for c in every if module.leading_blank(chr(c))]
    if name == 'name_start':
        return [c for c in every if module.RULE.fullmatch(chr(c))]
    if name == 'name_part':
        return [c for c in every if module.RULE.fullmatch('a' + chr(c))]
    if name == 'bash_word':
        return [c for c in every if module.BASH_WORD.fullmatch(chr(c))]
    # 鍵の字面は、1 文字だけを替えた字面を空白で区切って 1 つの文にし、当たった所から文字番号へ戻す。
    key = 'allowedtools'
    if name == 'key_guard':
        width = len(key) + 2
        hit = {match.start() // width for match in module.KEY_GUARD.finditer(''.join(chr(c) + key + ' ' for c in every))}
        return [c for c in every if c not in hit]
    index = int(name[len('key_letter_'):])
    width = len(key) + 1
    before, after = key[:index], key[index + 1:] + ' '
    return [match.start() // width for match in module.KEY_GUARD.finditer(''.join(before + chr(c) + after for c in every))]


def depth_probe(module, raw):
    """この関数は旧版の `frontmatter_grants` の代わりの段に置く。`cross_check_yaml` を同じ深さで呼ぶ。"""
    measured = []

    def descend():
        try:
            return 1 + descend()
        except RecursionError:
            return 1

    def load(_):
        measured.append(sys.getrecursionlimit() - 1 - descend())
        return None
    original = module.yaml_loader
    module.yaml_loader = lambda: load
    try:
        module.cross_check_yaml(raw.decode(), None)
    finally:
        module.yaml_loader = original
    return measured


def nesting_limit(module, shape):
    """この関数は `frontmatter_grants` の代わりの段に置き、`cross_check_yaml` を同じ深さで直接呼ぶ。

    通った最大の段と、止まった最小の段が隣り合うまで探す。別の理由(大きさの上限など)で止まったら、測れないので失敗にする。"""
    low, high = 0, NESTING_CEILING
    n, step = SHAPES[shape], 1
    while high - low > 1:
        region = module.frontmatter_region(nested(shape, n).decode())
        try:
            module.cross_check_yaml(region, None)
            low = n
        except module.Unclear as error:
            if str(error) != UNREADABLE:
                raise RuntimeError('段の境目を測れない: ' + str(error)) from error
            high = n
        if high == NESTING_CEILING:
            n, step = min(high - 1, low + step), step * 2
        elif low == 0:
            n, step = max(1, high - step), step * 2
        else:
            n = (low + high) // 2
    if not 0 < low < NESTING_CEILING - 1:
        raise RuntimeError('段の境目が見つからない')
    return low


def raise_line(error):
    """例外を投げた行の番号。補助の `stop()` は呼び出しの行。"""
    trace, before = error.__traceback__, None
    while trace.tb_next is not None:
        trace, before = trace.tb_next, trace
    return before.tb_lineno if trace.tb_frame.f_code.co_name == 'stop' else trace.tb_lineno


def main():
    source, mode = sys.argv[1:]
    try:
        import yaml
    except ImportError:
        if mode != 'off':
            raise SystemExit('PyYAML を読めない')
    else:
        if mode != 'on' or yaml.__version__ != PYYAML_VERSION:
            raise SystemExit('PyYAML の有無か版が違う')
    module = types.ModuleType('r4h2_legacy')
    with open(source, encoding='utf-8') as stream:
        exec(compile(stream.read(), 'host-check.py', 'exec'), module.__dict__)
    for line in sys.stdin:
        row = json.loads(line)
        extra, function, args, shape = calls(module, row['op'], row['args'])
        try:
            reply = {'id': row['id'], 'ok': shape(invoke(extra, function, *args))}
        except Exception as error:
            reply = {'id': row['id'], 'error': [type(error).__name__, str(error)], 'line': raise_line(error)}
        sys.stdout.write(json.dumps(reply, ensure_ascii=True, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
