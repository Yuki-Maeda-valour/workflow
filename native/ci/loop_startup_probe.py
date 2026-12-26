"""R4L の比較器の計装(到達の確かめだけに使う。比べる対象ではない)。

旧 `loop-startup.py` の構文木を書き換えたコピーを動かし、次を記録する。

- 各 `raise Stop(...)` が、どの枝(囲む `if` の `or` の各項・`any`/`all` の各キー・`for` の各名前・`except` の各型)で起きたか。
  枝の名前は、比較器の `stop_branches`(旧スクリプトの構文木から機械的に抜き出す表)と同じ字面にする
  (`_condition_options` をこのファイルに置き、比較器も同じ関数を使う)。
- `Observation.tick` を呼んだ場所の呼出しの連鎖(`<関数>:<行>` を `<` でつなぐ)。刻みの 513 回目がどの関数に当たったかを、
  旧版の実測として固定値と突き合わせるため。`unlimited` のときは刻みの上限を外し、全部の刻みの並びを記録する(固定値を作る保守用)。

書き換えは、行番号を変えない(文を足すだけで、旧スクリプトの行はそのまま)。旧版の出力と同じ結果になるが、比べる対象の旧版は
計装していない旧スクリプトそのもの。
"""
import ast
import sys


def const_tuple_keys(call):
    """`any`/`all`(<式> for … in (定数, …)) の定数と関数名の組。それ以外は None。"""
    if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in ('any', 'all') and call.args \
            and isinstance(call.args[0], ast.GeneratorExp):
        iterable = call.args[0].generators[0].iter
        if isinstance(iterable, ast.Tuple) and all(isinstance(e, ast.Constant) for e in iterable.elts):
            return [(call.func.id, e.value) for e in iterable.elts]
    return None


def condition_terms(test):
    """`if` の条件の項: `or` の各項(`and` の中の `or` も)。"""
    if isinstance(test, ast.BoolOp):
        if isinstance(test.op, ast.Or):
            return list(test.values)
        inner = [v for v in test.values if isinstance(v, ast.BoolOp) and isinstance(v.op, ast.Or)]
        return list(inner[0].values) if inner else [test]
    return [test]


def term_label(term, text):
    return ' '.join((ast.get_source_segment(text, term) or '?').split())[:70]


def condition_options(test, text):
    """`if` の条件の枝: 各項。項が `any`/`all` で定数の並びを回るなら、その各キー(`any:<キー>`・`all:<キー>`)。"""
    options = []
    for term in condition_terms(test):
        keys = None
        for node in ast.walk(term):
            keys = const_tuple_keys(node)
            if keys:
                break
        if keys:
            options += ['%s:%s' % key for key in keys]
        else:
            options.append(term_label(term, text))
    return options


def branch_sources(raise_node, parents, text):
    """`raise` を囲む枝の出どころ(最も内側から)。戻りは [(種類, 選択肢の一覧, ノード)]。種類は 'if'・'for'・'except'。"""
    sources = []
    child, current, innermost = raise_node, parents.get(raise_node), False
    while current is not None and not isinstance(current, ast.FunctionDef):
        if isinstance(current, ast.If) and child in current.body and not innermost:
            innermost = True
            sources.append(('if', condition_options(current.test, text), current))
        elif isinstance(current, ast.For) and isinstance(current.iter, ast.Tuple) and all(isinstance(e, ast.Constant) for e in current.iter.elts):
            sources.append(('for', ['for:%s' % e.value for e in current.iter.elts], current))
        elif isinstance(current, ast.ExceptHandler) and current.type is not None:
            types = current.type.elts if isinstance(current.type, ast.Tuple) else [current.type]
            sources.append(('except', ['except:%s' % getattr(t, 'id', '?') for t in types], current))
        child, current = current, parents.get(current)
    return sources


class Probe:
    """計装したコピーが呼ぶ記録の入れ物。"""

    def __init__(self, filename):
        self.filename = filename
        self.ticks = []
        self.stops = []
        self.events = {}

    def _chain(self, frame):
        names = []
        while frame is not None:
            if frame.f_code.co_filename == self.filename and frame.f_code.co_name not in ('main', '<module>'):
                names.append('%s:%d' % (frame.f_code.co_name, frame.f_lineno))
            frame = frame.f_back
        return names

    def tick(self):
        # 0: この関数、1: `tick`、2: `tick` を呼んだ関数
        self.ticks.append('<'.join(self._chain(sys._getframe(2))))

    def begin(self, line):
        self.events[line] = []
        return False

    def term(self, line, label, value):
        if value:
            self.events.setdefault(line, []).append(label)
        return value

    def key(self, line, function, key, value):
        # `any` は真になった各キー、`all` は真になった各キー(全部が真のときだけ `raise` に届く)を記録する。
        if value:
            self.events.setdefault(line, []).append('%s:%s' % (function, key))
        return value

    def stop(self, line, parts):
        labels = ['']
        for part in parts:
            if part[0] == 'if':
                options = list(dict.fromkeys(self.events.get(part[1], [])))
            elif part[0] == 'for':
                options = ['for:%s' % part[1]]
            else:
                # 実際の型に当たる宣言の型のうち、いちばん具体的な型(ほかの当たる型の子)を枝にする(`UnicodeError` は `ValueError` の子)。
                matching = [declared for declared in part[2] if isinstance(part[1], declared[1])]
                options = []
                if matching:
                    best = max(matching, key=lambda declared: len(declared[1].__mro__))
                    options = ['except:%s' % best[0]]
            labels = [(a + ' & ' + b if a else b) for a in labels for b in (options or ['?'])]
        chain = self._chain(sys._getframe(1))
        self.stops.append({'line': line, 'labels': ['LS:%d %s' % (line, label or 'one') for label in labels],
                           'chain': list(chain)})


def _call(method, *args):
    return ast.Call(func=ast.Attribute(value=ast.Name(id='__probe__', ctx=ast.Load()), attr=method, ctx=ast.Load()),
                    args=list(args), keywords=[])


def instrument(source, filename, unlimited=False):
    """旧スクリプトの文字列から、計装したコードと記録の入れ物を作る。"""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    probe = Probe(filename)
    inserts = []
    wrapped = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == 'tick':
            node.body.insert(0, ast.Expr(value=_call('tick')))
        if unlimited and isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], 'id', '') == 'MAX_COMPONENTS':
            node.value = ast.Constant(value=10 ** 9)
        if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and getattr(node.exc.func, 'id', '') == 'Stop'):
            continue
        parts = []
        for kind, options, owner in branch_sources(node, parents, source):
            if len(options) <= 1:
                continue
            if kind == 'if':
                if id(owner) not in wrapped:
                    wrapped.add(id(owner))
                    _wrap_condition(owner, source)
                parts.append(ast.Tuple(elts=[ast.Constant(value='if'), ast.Constant(value=owner.lineno)], ctx=ast.Load()))
            elif kind == 'for':
                parts.append(ast.Tuple(elts=[ast.Constant(value='for'), ast.Name(id=owner.target.id, ctx=ast.Load())], ctx=ast.Load()))
            else:
                types = owner.type.elts if isinstance(owner.type, ast.Tuple) else [owner.type]
                declared = ast.Tuple(elts=[ast.Tuple(elts=[ast.Constant(value=getattr(t, 'id', '?')), t], ctx=ast.Load()) for t in types], ctx=ast.Load())
                parts.append(ast.Tuple(elts=[ast.Constant(value='except'), _call_exc(), declared], ctx=ast.Load()))
        inserts.append((node, ast.Expr(value=_call('stop', ast.Constant(value=node.lineno), ast.List(elts=parts, ctx=ast.Load())))))
    for raise_node, statement in inserts:
        parent = parents[raise_node]
        for field in ('body', 'orelse', 'finalbody'):
            body = getattr(parent, field, None)
            if isinstance(body, list) and raise_node in body:
                ast.copy_location(statement, raise_node)
                ast.fix_missing_locations(statement)
                body.insert(body.index(raise_node), statement)
                break
    ast.fix_missing_locations(tree)
    return compile(tree, filename, 'exec'), probe


def _call_exc():
    """例外の処理の中で、いま処理している例外(`sys.exc_info()[1]`)。"""
    return ast.Subscript(value=ast.Call(func=ast.Attribute(value=ast.Name(id='__probe_sys__', ctx=ast.Load()), attr='exc_info', ctx=ast.Load()), args=[], keywords=[]),
                         slice=ast.Constant(value=1), ctx=ast.Load())


def _wrap_condition(if_node, text):
    """`if` の条件を計装する: 評価の始めに記録を空にし、各項(と `any`/`all` の各キー)が真になったことを記録する。"""
    terms = condition_terms(if_node.test)
    line = if_node.lineno
    replacements = {}
    for term in terms:
        call = None
        for node in ast.walk(term):
            if const_tuple_keys(node):
                call = node
                break
        if call is not None:
            generator = call.args[0]
            target = generator.generators[0].target
            generator.elt = _call('key', ast.Constant(value=line), ast.Constant(value=call.func.id), ast.Name(id=target.id, ctx=ast.Load()), generator.elt)
        else:
            replacements[id(term)] = _call('term', ast.Constant(value=line), ast.Constant(value=term_label(term, text)), term)
    test = if_node.test
    if isinstance(test, ast.BoolOp):
        owner = test
        if isinstance(test.op, ast.And):
            inner = [v for v in test.values if isinstance(v, ast.BoolOp) and isinstance(v.op, ast.Or)]
            owner = inner[0] if inner else None
        if owner is not None:
            owner.values = [replacements.get(id(v), v) for v in owner.values]
        elif id(test) in replacements:
            test = replacements[id(test)]
    elif id(test) in replacements:
        test = replacements[id(test)]
    if_node.test = ast.BoolOp(op=ast.Or(), values=[_call('begin', ast.Constant(value=line)), test])
    ast.copy_location(if_node.test, if_node)
