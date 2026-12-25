"""R4H-3(#549)の比較で、旧版 host-check.py の部品を動かす側。比較器 `check_r4h3.py` だけが起動する。

  python3 -I -B r4h3_driver.py <旧版のパス>         # 標準入力の JSON の行を 1 行ずつ動かす
  python3 -I -B r4h3_driver.py <旧版のパス> stdin   # fd 0 を `read_bounded_stdin` で読んだ結果の 1 行だけを書く
  python3 -I -B r4h3_driver.py feed <形> <argv>…     # fd 0 を付け替えて argv を起動する(旧版と Rust の両方に使う)
  python3 -I -B r4h3_driver.py tests <旧テスト> <r4h_contract> <Mac の `/etc` の実パスか ''> <テストの名前>…
                                                     # 旧テストを動かし、3 コマンドの呼び出しを、同じ引数で Rust にも流す
  python3 -I -B r4h3_driver.py serve <旧版のパス> <environment-guard.py>
                                                     # 旧版を 1 回だけ読み込み、コマンドの起動ごとに、分けたプロセスで動かす
  python3 -I -B r4h3_driver.py mutants <旧版のパス>  # 旧版の 1 か所を変えた写しを、1 つずつ標準入力の行で動かす

入出力の形は、検査専用の入口 `r4h_contract` の部品の検査(`examples/r4h3/parts.rs`)と同じ。旧版だけに足す物は、失敗の
`lines`(例外と、その元の例外を投げた、旧版の行の番号)と、入れ子の場面の短い書き方(`{"deep": [名前, 形, 段]}`。`expand`)。

呼び出しの深さ(module 1・main 2・`invoke` は 3 から)は境目に効くので、この並びを変えない。行の `depth` は、旧版の部品を
呼ぶフレームの深さで、2 なら `main` が直接呼び、3 以上なら `invoke` を重ねて合わせる。
"""
import array
import functools
import hashlib
import json
import os
import re
import sys
import time
import types

PYTHON_LIMIT = 1000
# 引数と結果の変換だけに使う上限。旧版の部品は、いつも既定の 1000 で動かす。
CONVERT_LIMIT = 20000
HOOKS_FILE = 'hooks/deep.json'
SHAPES = ('list', 'dict', 'mixed', 'bottom')


def text(points):
    return ''.join(map(chr, points))


def points(value):
    return list(map(ord, value))


# ---------------------------------------------------------------- 値の渡し方

def value_in(value):
    if value is None or type(value) is bool:
        return value
    (kind, inner), = value.items()
    if kind == 'i':
        return int(inner)
    if kind == 'f':
        return float(inner)
    if kind == 's':
        return text(inner)
    if kind == 'b':
        return bytes.fromhex(inner)
    if kind == 'l':
        return [value_in(item) for item in inner]
    if kind == 'd':
        return {value_in(key): value_in(item) for key, item in inner}
    if kind == 'n':
        shape, count, inner = inner
        result = value_in(inner)
        for _ in range(count):
            result = {'list': lambda: [result], 'dict': lambda: {'a': result}}[shape]()
        return result
    raise ValueError(kind)


def value_out(value):
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        return {'i': str(value)}
    if type(value) is float:
        return {'f': repr(value)}
    if type(value) is str:
        return {'s': points(value)}
    if type(value) is bytes:
        return {'b': value.hex()}
    if type(value) is list:
        return {'l': [value_out(item) for item in value]}
    if type(value) is dict:
        return {'d': [[value_out(key), value_out(item)] for key, item in value.items()]}
    raise ValueError(type(value))


def typed(value):
    if value is None:
        return '{"t":"none"}'
    if type(value) is bool:
        return '{"t":"bool","v":%s}' % ('true' if value else 'false')
    if type(value) is int:
        return '{"t":"int","v":"%d"}' % value
    if type(value) is float:
        return '{"t":"float","v":"%r"}' % value
    if type(value) is str:
        return '{"t":"str","v":%s}' % json.dumps(value)
    if type(value) is list:
        return '{"t":"list","v":[%s]}' % ','.join(map(typed, value))
    if type(value) is dict:
        return '{"t":"dict","v":[%s]}' % ','.join('[%s,%s]' % (typed(key), typed(item)) for key, item in value.items())
    raise ValueError(type(value))


def typed_sha256(value):
    return hashlib.sha256(typed(value).encode()).hexdigest()


COMPONENT_TEXTS = ('key', 'kind', 'root', 'relative', 'path')
COMPONENT_VALUES = ('source', 'plugin', 'entry')


def component_in(value):
    item = {name: text(value[name]) for name in COMPONENT_TEXTS}
    item['raw'] = bytes.fromhex(value['raw'])
    item.update({name: value_in(value[name]) for name in COMPONENT_VALUES if name in value})
    if 'held_directories' in value:
        item['held_directories'] = tuple(map(text, value['held_directories']))
    return item


def component_out(item):
    out = {name: points(item[name]) for name in COMPONENT_TEXTS}
    out['raw'] = item['raw'].hex()
    out.update({name: value_out(item[name]) for name in COMPONENT_VALUES if item.get(name) is not None})
    out['held_directories'] = list(map(points, item.get('held_directories', ())))
    if type(item.get('entry')) in (list, dict):
        out['entry'] = typed_sha256(item['entry'])  # 深い項目は、入れ子のままでは渡せない
    if 'namespace_source' in item:
        out['namespace_source'] = item['namespace_source']
    return out


NAME_LISTS = ('lookup_names', 'invocation_names', 'model_invocation_names', 'public_names')
LOADED = ('primary', 'alias', 'kind', 'loader', 'plugin', 'content_sha256', 'public', 'model')


def namespace_in(value):
    optional = lambda item: text(item) if type(item) is list else item
    definitions = [{name: optional(item) for name, item in definition.items()} for definition in value['definitions']]
    return {'definitions': definitions,
            'loaded_commands': {item['primary']: {name: item[name] for name in LOADED} for item in definitions},
            'invocation_routes': {text(name): {'target': text(target), 'user': user, 'model': model}
                                  for name, target, user, model in value['routes']},
            **{name: list(map(text, value[name])) for name in NAME_LISTS}}


def definition_out(item):
    if set(item) != {*LOADED, 'path'}:
        raise ValueError(f'定義の項目が違う: {sorted(item)}')
    return {name: points(value) if type(value) is str and name not in ('loader', 'content_sha256') else value for name, value in item.items()}


def namespace_out(value):
    # `loaded_commands` は Rust に無い(どのコマンドの出力にも使わない)ので、`definitions` から作れることを確かめる。
    if list(value['loaded_commands'].items()) != [(item['primary'], {name: item[name] for name in LOADED}) for item in value['definitions']]:
        raise ValueError('loaded_commands が definitions と違う')
    return {'definitions': list(map(definition_out, value['definitions'])),
            'routes': [[points(name), points(route['target']), route['user'], route['model']]
                       for name, route in value['invocation_routes'].items()],
            **{name: list(map(points, value[name])) for name in NAME_LISTS}}


def fixed_in(value):
    return {'disableBundledSkills': True, 'syncClaudeAiSkills': False, 'syncClaudeAiPlugins': False,
            'skillOverrides': {text(name): 'off' for name in value}}


# ---------------------------------------------------------------- 入れ子の形

def nested_json(shape, count, inner):
    """`inner`(JSON の字面)を `count` 段の入れ子に包んだ字面。`bottom` は、列の底に対応表を 1 段置く。"""
    if shape == 'bottom':
        return '[' * (count - 1) + '{"a": ' + inner + '}' + ']' * (count - 1) if count else inner
    kinds = {'list': ('list',), 'dict': ('dict',), 'mixed': ('list', 'dict')}[shape]
    order = [kinds[index % len(kinds)] for index in range(count)]
    opening = ''.join('[' if kind == 'list' else '{"a": ' for kind in order)
    return opening + inner + ''.join(']' if kind == 'list' else '}' for kind in reversed(order))


def deep_component(relative, raw):
    return {'key': points('component:plugin:/r/' + relative), 'kind': points('plugin'), 'root': points('/r'), 'relative': points(relative),
            'path': points('/r/' + relative), 'raw': raw.encode().hex()}


# 深さの境目を調べる場面: 名前 → (部品, 段の数と形から引数を作る関数)。`depth` は、実際の経路で部品を呼ぶフレームの深さ。
def deep_manifest(inner, *extra):
    def build(shape, count):
        raw = '{"z": ' + nested_json(shape, count, inner) + '}'
        return {'components': [deep_component('.claude-plugin/plugin.json', raw), *extra], 'item': 0, 'depth': 4}
    return build


def deep_mcp(leaf):
    """`mcpServers` だけを持つ対応表の入れ子の底に `leaf` を置く。"""
    def build(_, count):
        raw = '{"mcpServers": ' * (count + 1) + leaf + '}' * (count + 1)
        return {'components': [deep_component('.claude-plugin/plugin.json', raw), deep_component('m.json', '{}')], 'depth': 4}
    return build


def mcp_chain(form):
    """別のファイルを指す参照の連なり。1 つの参照で 2 つのフレームを使う。"""
    def build(_, count):
        link = lambda index: form % ('./%d.json' % index)
        parts = [deep_component('.claude-plugin/plugin.json', '{"mcpServers": %s}' % link(0))]
        parts += [deep_component('%d.json' % index, link(index + 1)) for index in range(count)]
        return {'components': [*parts, deep_component('%d.json' % count, '{}')], 'depth': 4}
    return build


def deep_exemption(shape, count):
    parts = [deep_component('.claude-plugin/plugin.json', '{"name": "dev-workflow", "z": ' + nested_json(shape, count, '0') + '}'),
             dict(deep_component(HOOKS_FILE.replace('deep', 'hooks'), ''), raw=HOOKS_HEX, source=value_out('workflow'))]
    return {'components': parts, 'depth': 4}


def deep_market(where):
    def build(shape, count):
        inner = {'l': []}
        registry = '{"plugins": [{"z": 0}]}'
        if where == 'raw':
            registry = '{"plugins": [' + nested_json(shape, count, '0') + ']}'
        else:
            inner = {'n': ['dict' if shape == 'dict' else 'list', count, None]}
        if where == 'both':
            registry = '{"plugins": [{"z": ' + nested_json('dict' if shape == 'dict' else 'list', count, 'null') + '}]}'
        entry = {'d': [[value_out('z'), inner]]} if where != 'raw' else {'d': [[value_out('z'), value_out(0)]]}
        item = {'d': [[value_out('plugin'), value_out('p@m')], [value_out('entry'), entry]]}
        return {'raw': registry.encode().hex(), 'entry': {'l': [item]}, 'depth': 5}
    return build


def deep_plugin(*extra, depth=3, leaf='0', **values):
    """マニフェストの `z` が深い plugin と、`extra` の (相対パス, 中身) の部品。"""
    def build(shape, count):
        raw = '{"name": "p", "agents": "./a.md", "z": ' + nested_json(shape, count, leaf) + '}'
        return {'components': [deep_component('.claude-plugin/plugin.json', raw), deep_component('a.md', 'x'), *(deep_component(*item) for item in extra)], 'depth': depth, **values}
    return build


def deep_folder(shape, count):
    """skill のフォルダの中の、深いマニフェスト。"""
    parts = [deep_component('f/.claude-plugin/plugin.json', '{"name": "p", "z": ' + nested_json(shape, count, '0') + '}'), deep_component('f/SKILL.md', 'x')]
    return {'components': [dict(item, kind=points('personal-skill')) for item in parts], 'depth': 3}


def deep_entry(kind):
    """選んだ marketplace の項目が深い。照合(`json.dumps` と読み取り)と、足すマニフェストの `json.dumps` を通る。"""
    def build(_, count):
        entry = '{"name": "p", "source": "./r", "z": ' + nested_json(kind, count, '0') + '}'
        chosen = {'d': [[value_out('name'), value_out('p')], [value_out('source'), value_out('./r')], [value_out('z'), {'n': [kind, count, {'i': '0'}]}]]}
        market = dict(deep_component('m.json', '{"plugins": [' + entry + ']}'), kind=points('marketplace-manifest'), source=value_out('/'),
                      entry={'l': [{'d': [[value_out('plugin'), value_out('p@m')], [value_out('entry'), chosen]]}]})
        return {'components': [market, dict(deep_component('a.md', 'x'), plugin=value_out('p@m'))], 'depth': 3}
    return build


def deep_front(shape, count):
    return '---\nx: ' + nested_json(shape, count, '0') + '\nallowed-tools: Read(d/**)\n---\n'


def deep_content(shape, count):
    return {'raw': json.dumps({'commands': {'r': {'content': deep_front(shape, count)}}}).encode().hex(), 'depth': 3}


def deep_judge(content):
    """`grants` の後半での、深い frontmatter。"""
    def build(shape, count):
        parts = [deep_component('a.md', deep_front(shape, count))]
        if content:
            parts = [deep_component('.claude-plugin/plugin.json', json.dumps({'name': 'p', 'commands': {'r': {'content': deep_front(shape, count)}}}))]
        return {'components': parts, 'held': value_out({}), 'allow': [points('Read(d/**)')], 'classifier': False, 'depth': 3}
    return build


def deep_security(label, form, leaf='0'):
    return lambda shape, count: {'raw': (form % nested_json(shape, count, leaf)).encode().hex(), 'label': points(label), 'agent': False, 'depth': 3}


SPACE = {'definitions': [], 'routes': [], **{name: [] for name in NAME_LISTS}}
JUDGED = {'held': {'d': []}, 'allow': [], 'classifier': False}


def deep_init(shape, count):
    return {'raw': ('{"type": "init", "skills": ' + nested_json(shape, count, '0') + '}').encode().hex(), 'public': [], 'depth': 3}


def deep_supervisor(form):
    def build(shape, count):
        return {'raw': (form % nested_json(shape, count, '0')).encode().hex(), 'public': [], 'depth': 2}
    return build


HOOKS_HEX = ''
DEEP = {
    'json': ('strict_json', lambda shape, count: {'raw': nested_json(shape, count, '0').encode().hex(), 'label': points('plugin.json'), 'depth': 4}),
    'json-loose': ('strict_json', lambda shape, count: {'raw': (nested_json(shape, count, '0') + ' ,').encode().hex(), 'label': points('init'), 'depth': 3}),
    'json-duplicate': ('strict_json', lambda shape, count: {'raw': nested_json(shape, count, '{"b": 1, "b": 2}').encode().hex(), 'label': points('init'), 'depth': 3}),
    'manifest': ('manifest_security', deep_manifest('0')),
    'manifest-empty': ('manifest_security', deep_manifest('{}')),
    'manifest-hooks-null': ('manifest_security', deep_manifest('{"hooks": null}')),
    'manifest-hooks-empty': ('manifest_security', deep_manifest('{"hooks": []}')),
    'manifest-hooks-inline': ('manifest_security', deep_manifest('{"hooks": {"x": 1}}')),
    'manifest-hooks-mixed': ('manifest_security', deep_manifest('{"hooks": [1]}')),
    'manifest-hooks-file': ('manifest_security', deep_manifest('{"hooks": "./hooks/deep.json"}', deep_component(HOOKS_FILE, '{"hooks": {}}'))),
    'manifest-hooks-files': ('manifest_security', deep_manifest('{"Ho-oks": ["./hooks/deep.json"]}', deep_component(HOOKS_FILE, 'null'))),
    'manifest-hooks-full': ('manifest_security', deep_manifest('{"hooks": "hooks/deep.json"}', deep_component(HOOKS_FILE, '{"hooks": {"a": 1}}'))),
    'manifest-hooks-bad': ('manifest_security', deep_manifest('{"hooks": "hooks/deep.json"}', deep_component(HOOKS_FILE, '{,'))),
    'manifest-hooks-absent': ('manifest_security', deep_manifest('{"hooks": "./absent.json"}')),
    'manifest-hooks-outside': ('manifest_security', deep_manifest('{"hooks": "../x"}')),
    'manifest-hooks-blank': ('manifest_security', deep_manifest('{"hooks": [""]}')),
    'manifest-modules': ('manifest_security', deep_manifest('{"modules": 0}')),
    'manifest-modules-empty': ('manifest_security', deep_manifest('{"modules": ""}')),
    'mcp-null': ('strict_plugin_mcp', deep_mcp('null')),
    'mcp-empty': ('strict_plugin_mcp', deep_mcp('{}')),
    'mcp-number': ('strict_plugin_mcp', deep_mcp('1')),
    'mcp-text': ('strict_plugin_mcp', deep_mcp('"./m.json"')),
    'mcp-list': ('strict_plugin_mcp', deep_mcp('["./m.json"]')),
    'mcp-list-mixed': ('strict_plugin_mcp', deep_mcp('["./m.json", 1]')),
    'mcp-server': ('strict_plugin_mcp', deep_mcp('{"s": {"command": "x"}}')),
    'mcp-source': ('strict_plugin_mcp', deep_mcp('{"s": {"source": "./m.json"}}')),
    'mcp-outside': ('strict_plugin_mcp', deep_mcp('{"s": {"config": "m.json"}}')),
    'mcp-chain': ('strict_plugin_mcp', mcp_chain('"%s"')),
    'mcp-chain-list': ('strict_plugin_mcp', mcp_chain('["%s"]')),
    'mcp-chain-server': ('strict_plugin_mcp', mcp_chain('{"mcpServers": {"s": {"source": "%s"}}}')),
    'exemption': ('workflow_hook_exemptions', deep_exemption),
    'market-raw': ('marketplace_security', deep_market('raw')),
    'market-entry': ('marketplace_security', deep_market('entry')),
    'market-both': ('marketplace_security', deep_market('both')),
    'folder': ('component_manifests', deep_folder),
    'entry-list': ('component_manifests', deep_entry('list')),
    'entry-dict': ('component_manifests', deep_entry('dict')),
    'agents': ('plugin_agents', deep_plugin()),
    'agents-folder': ('plugin_agents', deep_folder),
    'preloads': ('agent_preloads', deep_plugin(namespace=SPACE)),
    'only-paths': ('plugin_agent_only_paths', deep_plugin()),
    'entry-only-paths': ('plugin_agent_only_paths', deep_entry('list')),
    'namespace': ('component_namespace', deep_plugin(('commands/c.md', 'x'))),
    'entry-namespace': ('component_namespace', deep_entry('list')),
    'command-names': ('plugin_command_names', deep_plugin(('commands/c.md', 'x'))),
    'checked': ('checked_component_security', deep_plugin()),
    'checked-hooks': ('checked_component_security', deep_plugin(leaf='{"hooks": 1}')),
    'judge': ('judge_components', deep_plugin(**JUDGED)),
    'judge-front': ('judge_components', deep_judge(False)),
    'judge-content': ('judge_components', deep_judge(True)),
    'grants-plugin': ('manifest_grants', lambda shape, count: {'raw': ('{"z": ' + nested_json(shape, count, '0') + '}').encode().hex(), 'depth': 3}),
    'grants-content': ('manifest_grants', deep_content),
    'security-hooks': ('component_security', deep_security('hooks.json', '{"hooks": {}, "z": %s}')),
    'security-plugin': ('component_security', deep_security('plugin.json', '{"z": %s}')),
    'security-plugin-empty': ('component_security', deep_security('plugin.json', '{"z": %s}', '{}')),
    'security-plugin-hooks': ('component_security', deep_security('plugin.json', '{"z": %s}', '{"hooks": 1}')),
    'security-plugin-mcp': ('component_security', deep_security('plugin.json', '{"z": %s}', '{"mcpServers": 1}')),
    'init': ('sanitize_init', deep_init),
    'supervisor': ('sanitize_supervisor', deep_supervisor('{"type": "result", "is_error": false, "z": %s}')),
    'supervisor-skills': ('sanitize_supervisor', deep_supervisor('[{"type": "init", "skills": %s}, {"type": "result", "is_error": true}]')),
}
# 境目を探す範囲。1 段で 2 つか 3 つのフレームを使う場面だけが、ほかと違う。
NEAR = (960, 1010)
RANGES = {**dict.fromkeys(('judge-front', 'judge-content', 'grants-content'), (486, 491)), **dict.fromkeys(('mcp-chain', 'mcp-chain-list'), (470, 510)), 'mcp-chain-server': (310, 350)}
# 段の数だけを変え、4 つの形を持たない場面。
ONE_SHAPE = tuple(name for name in DEEP if name.startswith(('mcp-', 'entry-')))


# ---------------------------------------------------------------- 旧版の呼び出し

def invoke(extra, function, *args):
    """`function` を、この関数より `extra` 段深いフレームから呼ぶ。"""
    if extra:
        return invoke(extra - 1, function, *args)
    return function(*args)


def scan_lower(module):
    """全部の文字番号と、語末のシグマの組。改行はシグマの前後の判定を切るので、組を改行でつないで、まとめて渡す。"""
    digest = hashlib.sha256()
    for start in range(0, 0x110000, 4096):
        block = ''.join(f'{char}\nA{char}\u03a3\nA\u03a3{char}\n{char}\u03a3_A\n' for char in map(chr, range(start, start + 4096)))
        # `encode('utf-32-le')` は、符号化のモジュールを読み込んで、後の行の深さの境目を変えるので使わない。
        digest.update(array.array('I', map(ord, module.normalized_yaml_key(block))).tobytes())
    return digest.hexdigest()


def scan_marker(module):
    """名前の目印の英字ごとに、代わりになる文字番号の列。目印の正規表現は、旧版の関数の定数から取る。"""
    pattern, = (item for item in module.component_fields.__code__.co_consts if type(item) is str and item.startswith('(?i)'))
    marker, seen, out = re.compile(pattern), set(), []
    for word in ('hooks', 'mcpservers', 'permissionmode', 'name', 'userinvocable'):
        for at, letter in enumerate(word):
            if letter not in seen:
                seen.add(letter)
                size = len(word) + 1
                block = ''.join(f'{word[:at]}{char}{word[at + 1:]}\n' for char in map(chr, range(0x20000)))
                out.append([ord(letter), [found.start() // size for found in marker.finditer(block)]])
    return out


def scan_fields(module):
    """文字番号ごとの、行の分け方・空白・鍵の前後の文字の読み方。"""
    def read(shape, char):
        try:
            return fields_out(module.component_fields(('---\n' + shape.replace('%', char) + '\n---\n').encode()))
        except module.Unclear as error:
            return str(error)
    return [[read(shape, chr(code)) for shape in ('z: a%hooks: x', '%name%:%a%', 'skills:\n -%a%\n%- b')] for code in (*range(0x3100), *range(0xfe00, 0x10000))]


def fields_out(fields):
    return {key: {'list': list(map(points, value))} if type(value) is list else points(value) for key, value in fields.items()}


def frontmatter_out(found):
    flags = {None: None, 'true': True, 'false': False}
    return [points(found['name']) if 'name' in found else None, flags[found.get('userinvocable')], flags[found.get('disablemodelinvocation')]]


def judge_components(module, held, components, allow):
    """旧版の `grants` の、控えを読んだ後の部分。控えを読む関数だけを、値を返す物に替えて、`grants` をそのまま動かす。"""
    replaced = {'load_state': lambda *_: held, 'verified_host_settings': lambda *_: {'user_settings': '/u'}, 'verified_components': lambda *_: components,
                'direct_allow_policy': lambda *_: (None, allow)}
    return types.FunctionType(module.grants.__code__, {**module.__dict__, **replaced}, argdefs=module.grants.__defaults__)


def constants(module):
    return {'hooks_json': module.WORKFLOW_HOOKS_JSON.hex(),
            'names': [module.MANIFEST_SUFFIX, module.WORKFLOW_PLUGIN_NAME, module.WORKFLOW_HOOKS_DIR, module.WORKFLOW_HOOKS_RELATIVE],
            'reserved': sorted(module.NATIVE_RESERVED), 'limits': [module.MAX_STATE, module.MAX_TEXT]}


def calls(module, op, args):
    """`op` の (呼ぶフレームの深さ, 関数, 引数, 結果の直し方)。"""
    plain = lambda value: value
    depth = args.get('depth', 3)
    if op in ('load_state', 'verified_host_settings', 'verified_components', 'verified_component_digest'):
        shape = {'load_state': typed_sha256, 'verified_host_settings': value_out,
                 'verified_components': lambda items: list(map(component_out, items)), 'verified_component_digest': points}[op]
        return depth, getattr(module, op), (value_in(args['state']), value_in(args['expected'])), shape
    if op == 'constants':
        return depth, constants, (module,), plain
    if op == 'scan_lower':
        return depth, scan_lower, (module,), plain
    if op == 'strict_json':
        return depth, module.strict_json, (bytes.fromhex(args['raw']), text(args['label'])), typed_sha256
    if op == 'normalized_yaml_key':
        return depth, module.normalized_yaml_key, (text(args['value']),), points
    if op == 'manifest_paths_ok':
        return depth, module.manifest_paths_ok, (value_in(args['value']),), plain
    if op == 'marketplace_security':
        return depth, module.marketplace_security, ({'raw': bytes.fromhex(args['raw']), 'entry': value_in(args['entry'])},), plain
    if op in ('held_reference', 'manifest_reference', 'manifest_security', 'strict_plugin_mcp', 'workflow_hook_exemptions'):
        components = list(map(component_in, args['components']))
        positions = lambda found: [next(index for index, item in enumerate(components) if item is part) for part in found]
        if op == 'held_reference':
            return depth, module.held_reference, (components, text(args['root']), value_in(args['source']), args['directory']), positions
        if op == 'manifest_reference':
            return depth, module.manifest_reference, (components[args['item']], components, value_in(args['reference'])), positions
        if op == 'manifest_security':
            return depth, module.manifest_security, (components[args['item']], components), plain
        if op == 'strict_plugin_mcp':
            return depth, module.strict_plugin_mcp, (components,), plain
        return depth, module.workflow_hook_exemptions, (components,), lambda found: sorted(map(points, found))
    if op in ('scan_marker', 'scan_fields'):
        return depth, globals()[op], (module,), plain
    if op in ('component_fields', 'component_frontmatter', 'component_frontmatter_security', 'component_security', 'manifest_grants'):
        raw, function = bytes.fromhex(args['raw']), getattr(module, op)
        if op == 'component_fields':
            return depth, function, (raw,), fields_out
        if op == 'component_frontmatter':
            return depth, function, (raw, 'x'), frontmatter_out
        if op == 'component_frontmatter_security':
            return depth, function, (raw, 'x', args['agent']), plain
        if op == 'component_security':
            return depth, function, (raw, text(args['label']), args['agent']), plain
        return depth, function, (raw,), lambda found: [[points(label), list(map(points, rules))] for label, rules in found]
    if op in ('component_manifests', 'plugin_agents'):
        return depth, getattr(module, op), (list(map(component_in, args['components'])),), lambda items: list(map(component_out, items))
    if op == 'agent_preloads':
        return depth, module.agent_preloads, (list(map(component_in, args['components'])), namespace_in(args['namespace'])), plain
    if op in ('plugin_agent_only_paths', 'plugin_command_names'):
        return depth, getattr(module, op), (list(map(component_in, args['components'])),), lambda found: sorted(map(points, found))
    if op == 'checked_component_security':
        return depth, module.checked_component_security, (list(map(component_in, args['components'])),), plain
    if op == 'component_namespace':
        return depth, module.component_namespace, (list(map(component_in, args['components'])),), namespace_out
    if op == 'judge_components':
        # `depth` は `grants` のフレームの深さなので、呼ぶ側は 1 段浅い。
        components, allow = list(map(component_in, args['components'])), list(map(text, args['allow']))
        return depth - 1, judge_components(module, value_in(args['held']), components, allow), ('/s', '', '/u', (), args['classifier']), plain
    if op == 'grants':
        return depth, module.grants, (value_in(args['state']), value_in(args['expected']), value_in(args['user_settings']), list(map(text, args['allowed_tools'])),
                                      args['classifier']), plain
    if op == 'component_policy':
        shape = lambda found: {'component': points(found['component_sha256']), 'policy': found['policy_sha256'], 'fixed': value_out(found['fixed']), 'namespace': namespace_out(found['namespace'])}
        return depth, module.component_policy, (value_in(args['state']), value_in(args['expected']), list(map(text, args['allowed_tools']))), shape
    if op == 'fixed_host_policy':
        return depth, module.fixed_host_policy, (namespace_in(args['namespace']),), value_out
    if op == 'policy_digest':
        return depth, module.policy_digest, (value_in(args['component']), namespace_in(args['namespace']), fixed_in(args['off']),
                                             value_in(args['direct_allow'])), plain
    if op == 'assert_fixed_policy':
        return depth, module.assert_fixed_policy, (value_in(args['settings']), fixed_in(args['off'])), plain
    if op == 'apply_user_skill_off':
        return depth, module.apply_user_skill_off, (namespace_in(args['namespace']), value_in(args['settings'])), namespace_out
    if op == 'component_policy_output':
        policy = {'component_sha256': value_in(args['component']), 'policy_sha256': text(args['policy']),
                  'namespace': namespace_in(args['namespace']), 'fixed': fixed_in(args['off'])}
        return depth, module.component_policy_output, (policy,), lambda value: json.dumps(value, ensure_ascii=True, sort_keys=True)
    if op in ('sanitize_init', 'sanitize_supervisor'):
        return depth, getattr(module, op), (bytes.fromhex(args['raw']), list(map(text, args['public']))), value_out
    raise ValueError(op)


def raised_lines(error):
    """例外と、その処理の前に起きていた例外を投げた、旧版の行の番号。"""
    lines = []
    while error is not None:
        trace, found = error.__traceback__, None
        while trace is not None:
            if trace.tb_frame.f_code.co_filename == 'host-check.py':
                found = trace.tb_lineno
            trace = trace.tb_next
        if found is not None:
            lines.append(found)
        error = error.__context__
    return lines


def failure(identity, error):
    return {'id': identity, 'error': [type(error).__name__, points(str(error))], 'lines': raised_lines(error)}


COMPILED = {}


def compile_once(source, filename, mode):
    """旧版の中の `compile` の代わり。同じバイト列のコピーは 1 回だけ翻訳する(翻訳の結果は、中身だけで決まる)。

    旧版は、控えの照合のたびにコピーの全体を翻訳し直す。1 回 10 ms ほどかかり、照合の時間の大半になる。違うのは、翻訳した物が
    覚えるファイルの名前だけで、結果には出ない。素の起動と同じ結果になることは、比較器が確かめる。
    """
    if source not in COMPILED:
        COMPILED[source] = compile(source, filename, mode)
    return COMPILED[source]


def load_legacy(path):
    """旧版を、コマンドを動かさずに読む。場面の作り方が使う旧版の値も、ここで控える。"""
    global HOOKS_HEX
    module = types.ModuleType('r4h3_legacy')
    with open(path, encoding='utf-8') as stream:
        exec(compile(stream.read(), 'host-check.py', 'exec'), module.__dict__)
    HOOKS_HEX = module.WORKFLOW_HOOKS_JSON.hex()
    module.compile = compile_once
    return module


def expand(row):
    """入れ子の場面の行(`{"deep": [名前, 形, 段]}`)を、部品の行にする。"""
    if 'deep' not in row['args']:
        return row
    name, shape, count = row['args']['deep']
    op, build = DEEP[name]
    return {'id': row['id'], 'op': op, 'args': build(shape, count)}


def feed(form, argv):
    """fd 0 を `form` の形に付け替えて、同じ pid のまま argv を起動する。

    `wait-empty`・`wait-part` は、書く側を開いたままの、待たずに読むパイプ(空・5 バイトだけ)。`write-only` は書き込み専用。
    `file:<大きさ>` は通常ファイル、`pipe:<大きさ>:<1 回の大きさ>` は、別の子が分けて書くパイプ。`path:<パス>` はそのファイル
    (フォルダも)、`close` は閉じる。
    """
    kind, *numbers = form.split(':', 1) if form.startswith('path:') else form.split(':')
    if kind == 'close':
        os.close(0)
        os.execve(argv[0], argv, os.environ)
    if kind == 'path':
        fd = os.open(numbers[0], os.O_RDONLY)
    elif kind == 'write-only':
        fd = os.open('/dev/null', os.O_WRONLY)
    elif kind == 'file':
        fd = os.memfd_create('feed') if hasattr(os, 'memfd_create') else unnamed_file()
        os.write(fd, b'x' * int(numbers[0]))
        os.lseek(fd, 0, os.SEEK_SET)
    else:
        fd, writer = os.pipe()
        if kind == 'pipe':
            size, step = map(int, numbers)
            if os.fork() == 0:
                os.close(fd)
                while size > 0:
                    size -= os.write(writer, b'x' * min(size, step))
                    time.sleep(0.001)
                os._exit(0)
            os.close(writer)
        else:
            os.write(writer, {'wait-empty': b'', 'wait-part': b'xxxxx'}[kind])
            os.set_blocking(fd, False)
            os.set_inheritable(writer, True)
    os.dup2(fd, 0)
    os.close(fd)
    os.execve(argv[0], argv, os.environ)


def unnamed_file():
    import tempfile
    with tempfile.TemporaryFile() as stream:
        return os.dup(stream.fileno())


def run_old_tests(tests, fixture, real_etc, names):
    """旧テストを動かし、テストが呼ぶ 3 コマンドを、同じ引数・同じ環境で Rust にも流す。テストごとの組を JSON の行で書く。

    旧版の結果は、旧テストが受け取った物そのまま(同じプロセスか、子プロセス)。`HC.component_policy` と
    `HC.verified_host_settings` を直接呼ぶテストは、同じ引数のコマンドを、呼び出しのすぐ後に両方の側で流す。
    """
    import subprocess
    import unittest
    sys.path.insert(0, os.path.dirname(tests))
    import test_host_check as book
    calls = []

    def marks(state):
        found = []
        for folder, folders, files in os.walk(os.path.dirname(os.path.dirname(state))):
            for path in (os.path.join(folder, name) for name in (*folders, *files)):
                info = os.lstat(path)
                found.append((path, info.st_mode, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
        return sorted(found)

    def compare(args, env, done):
        args = list(map(str, args))
        if args[0] not in ('grants', 'component-policy', 'init-sanitize'):
            return
        env = dict(os.environ if env is None else env)
        state = args[args.index('--state') + 1]
        before = marks(state)
        new = subprocess.run([fixture, *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        old = [done.returncode, done.stdout.encode('utf-8', 'strict').hex(), done.stderr.encode('utf-8', 'backslashreplace').hex()]
        calls.append([args[0], old, [new.returncode, new.stdout.hex(), new.stderr.hex()], marks(state) == before])

    def through(original):
        def called(*args, env=None):
            done = original(*args, env=env)
            compare(args, env, done)
            return done
        return called

    class Processes:
        """`subprocess` の代わり。旧版を直接起動する呼び出しも照らす。"""
        def __getattr__(self, name):
            return getattr(subprocess, name)

        def run(self, argv, **options):
            done = subprocess.run(argv, **options)
            if str(book.SCRIPT) in argv:
                compare(argv[argv.index(str(book.SCRIPT)) + 1:], options.get('env'), done)
            return done

    def direct(name, arguments):
        original = getattr(book.HC, name)

        def called(*args, **options):
            try:
                return original(*args, **options)
            finally:
                if sys._getframe(1).f_code.co_filename == tests:
                    book.call(*arguments(*args), env=None)
        setattr(book.HC, name, called)

    book.run, book.call = through(book.run), through(book.call)
    for cls in (book.GrantsTests, book.DirectAllowTests):
        cls.via = staticmethod(book.call)
    book.subprocess = Processes()
    book.HC.compile = book.HC_CLI.compile = compile_once
    direct('component_policy', lambda state, sha, allowed: ['component-policy', '--state', state, '--expect-sha256', sha, *(part for rule in allowed for part in ('--allowed-tools', rule))])
    direct('verified_host_settings', lambda state, sha: ['grants', '--state', state, '--expect-sha256', sha, '--user-settings', '/none'])
    if real_etc:
        # Mac の `/etc` はリンクなので、既定の監視先だけを実パスへ置き換える(S2E の `OLD_PATCHED` と同じ)。
        original = book.GUARD_CLI.default_specs

        def fix(value):
            if isinstance(value, str):
                return real_etc + value[4:] if value == '/etc' or value.startswith('/etc/') else value
            if isinstance(value, list):
                return [fix(item) for item in value]
            return {key: fix(item) for key, item in value.items()} if isinstance(value, dict) else value
        book.GUARD_CLI.default_specs = lambda: fix(original())
    if not book.IN_PROCESS:
        raise RuntimeError('旧テストが、控えを同じプロセスで作らない')
    for name in names:
        calls.clear()
        cls, method = name.split('.')
        result = unittest.TestResult()
        getattr(book, cls)(method).run(result)
        problem = [text for _, text in (*result.errors, *result.failures, *result.skipped)]
        print(json.dumps({'test': name, 'problem': problem, 'calls': calls}), flush=True)


def run_mutants(path):
    """旧版の 1 か所を変えた写しを、1 つずつ動かす。最初の行は写しの一覧、2 行目から後は、関数の名前・タブ・ふつうの行に Rust の結果 `new` を足した物。

    写しごとに、関係する行だけを順に動かし、Rust の結果と違う行が見つかった所で止める。見つかった行(無ければ null)を書く。
    最後の行に、変えない旧版で、見つかった行を動かすと Rust と違う物の列を書く(空でなければ、比べ方の側の誤り)。
    """
    with open(path, encoding='utf-8') as stream:
        source = stream.read()
    mutants = json.loads(sys.stdin.readline())
    # 行は、使うときにだけ読む(大きい行が多く、ほとんどの写しは早い行で見つかる)。
    rows = [line.split('\t', 1) for line in sys.stdin]
    read = functools.lru_cache(maxsize=None)(lambda index: json.loads(rows[index][1]))
    seen = set()
    same = lambda reply, row: {name: reply[name] for name in ('ok', 'error') if name in reply} == row['new']
    for start, old, new, wanted in mutants:
        at = source.index(old, start)
        module = types.ModuleType('r4h3_mutant')
        found = None
        exec(compile(source[:at] + new + source[at + len(old):], 'host-check.py', 'exec'), module.__dict__)
        module.compile = compile_once
        ready(module)
        for index, (op, _) in enumerate(rows):
            if op in wanted:
                row = read(index)
                try:
                    reply = answer(module, row)
                except KeyError:  # 変えた写しだけが返す値で、結果の直し方の表に無い
                    reply = {}
                if not same(reply, row):
                    found = row['id']
                    seen.add(index)
                    break
        sys.setrecursionlimit(PYTHON_LIMIT)
        print(json.dumps(found), flush=True)
    module = load_legacy(path)
    ready(module)
    print(json.dumps([read(index)['id'] for index in sorted(seen) if not same(answer(module, read(index)), read(index))]))


def serve(path, guard):
    """旧版を 1 回だけ読み込み、コマンドの 1 回の起動ごとに、分けたプロセスで `main` を動かす。

    標準入力の 1 行が 1 回の起動(引数・環境・標準入力のファイル・出力のファイル 2 つ)で、終了コードの行を返す。旧版の `main` の
    深さは、素の起動と同じ 2。標準入出力の文字の変換は、この処理を起動したときの地域設定のままなので、地域設定を変えない起動だけに使う。
    PyYAML と、控えのコピーの元の `guard` は、前もって読み込む(深さの境目を見る起動には使わない)。
    """
    module = types.ModuleType('host_check_legacy')
    module.__file__ = path
    with open(path, 'rb') as stream:
        exec(compile(stream.read(), path, 'exec'), module.__dict__)
    module.yaml_loader()
    module.compile = compile_once
    with open(guard, 'rb') as stream:
        compile_once(stream.read(), guard, 'exec')
    return module


def served_child(asked, path):
    """分けたプロセスの中の準備。"""
    for number, name, flags in ((0, 'stdin', os.O_RDONLY), (1, 'stdout', os.O_WRONLY), (2, 'stderr', os.O_WRONLY)):
        fd = os.open(asked[name], flags)
        os.dup2(fd, number)
        os.close(fd)
    sys.stdin = open(0, encoding='utf-8', closefd=False)
    sys.stdout = open(1, 'w', encoding='utf-8', closefd=False)
    sys.stderr = open(2, 'w', encoding='utf-8', errors='backslashreplace', closefd=False)
    os.environ.clear()
    os.environ.update(asked['env'])
    sys.argv = [path, *asked['args']]


def ready(module):
    """実際の経路では、比べる部品より前に、浅い所で済んでいること。"""
    # 浅い所の最初の名前で 1 回使った後なので、正規表現は作り済み。
    module.normalized_yaml_key('a-b')
    # PyYAML の読み込みも、浅い所で 1 回だけ起きる。
    module.frontmatter_grants(b'---\nallowed-tools: x\n---\n')


def answer(module, row):
    """1 行を動かした結果。呼ぶ時の上限は `CONVERT_LIMIT`。"""
    depth, function, args, shape = calls(module, row['op'], row['args'])
    sys.setrecursionlimit(PYTHON_LIMIT)
    try:
        if depth == 2:
            result = function(*args)
        else:
            result = invoke(depth - 3, function, *args)
    except Exception as error:
        sys.setrecursionlimit(CONVERT_LIMIT)
        return failure(row['id'], error)
    sys.setrecursionlimit(CONVERT_LIMIT)
    return {'id': row['id'], 'ok': shape(result)}


def main():
    if sys.argv[1] == 'feed':
        feed(sys.argv[2], sys.argv[3:])
    if sys.argv[1] == 'tests':
        run_old_tests(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:])
        return
    if sys.argv[1] == 'mutants':
        run_mutants(sys.argv[2])
        return
    module = load_legacy(sys.argv[1])
    if sys.argv[2:] == ['stdin']:
        try:
            raw = module.read_bounded_stdin()
            reply = {'id': 'stdin', 'ok': [len(raw), hashlib.sha256(raw).hexdigest()]}
        except Exception as error:
            reply = failure('stdin', error)
        print(json.dumps(reply))
        return
    ready(module)
    sys.setrecursionlimit(CONVERT_LIMIT)
    for line in sys.stdin:
        row = expand(json.loads(line))
        depth, function, args, shape = calls(module, row['op'], row['args'])
        result = None
        sys.setrecursionlimit(PYTHON_LIMIT)
        try:
            if depth == 2:
                result = function(*args)
            else:
                result = invoke(depth - 3, function, *args)
        except Exception as error:
            sys.setrecursionlimit(CONVERT_LIMIT)
            reply = failure(row['id'], error)
        else:
            sys.setrecursionlimit(CONVERT_LIMIT)
            reply = {'id': row['id'], 'ok': shape(result)}
        sys.stdout.write(json.dumps(reply, ensure_ascii=True, separators=(',', ':')) + '\n')


if __name__ == '__main__' and sys.argv[1] == 'serve':
    LEGACY = serve(sys.argv[2], sys.argv[3])
    while True:
        asked = sys.stdin.readline()
        if not asked:
            break
        asked = json.loads(asked)
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                served_child(asked, sys.argv[2])
                code = LEGACY.main()
            except SystemExit as stop:
                code = stop.code
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
                os._exit(code)
        print(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), flush=True)
elif __name__ == '__main__':
    main()
