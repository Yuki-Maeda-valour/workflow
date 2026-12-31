"""比較(旧版との比べ)が使うファイルを、ソースの字面からたどる(#630)。

`mac_scope.py` の部品。`build.py` と比較器は import せず、構文木と字面だけを読む。読めない使い方は、黙って飛ばさず `problems` に積む。
"""

import ast
import collections
import fnmatch
import functools
import json
from pathlib import Path, PurePosixPath
import re
import subprocess

from source_input_hash import SAFE_GIT_PREFIX, git


BUILD = "native/ci/build.py"
CHECK_WORKFLOW = "native/ci/check_workflow.py"
NATIVE = ".github/workflows/native.yml"
CLI = "native/crates/cli/"
LIBRARIES = {"dev_workflow_platform": "platform", "dev_workflow_core": "core", "workflow_yaml_parser": "yaml-parser"}
# 全部の比較の実行物の名前を並べた定数。ここをたどると、どの比較も全部の部品を使うことになる。
NAME_LISTS = {"CI_BINARIES", "EXAMPLES", "BUILD_FILES", "UNIVERSAL_FILES"}
# 比較でない操作(毎回流すか、組み立て)。
ALWAYS = {"quality", "build-probe", "test"}
SHARED = {"prepare", "combine", "build-only", "package"}
# トップの定義の中で使っても、ほかの物を変えない呼び出し。
HARMLESS_CALLS = {"re.compile", "Path", "set", "frozenset", "tuple", "list", "dict", "sorted"}
UNIVERSAL = "-universal"
# 比較の場面のフォルダの中のファイル。
FIXTURE_FOLDER = re.compile(r"native/(?:fixtures|ci/\w+_fixtures)/")
PRODUCT = "dev-workflow"
# 名前だけでは、どのファイルか決められないもの。パスの形で書いてあるときだけ数える。
COMMON_NAMES = {"lib.rs", "mod.rs", "main.rs", "README.md", "AGENTS.md", "CHANGELOG.md", "SKILL.md", "Cargo.toml", "Cargo.lock"}


def comparison_of(operation):
    return operation.removesuffix(UNIVERSAL)


class Tree:
    """1 つの版の追跡ファイル。`files` はパスの集合、`text` は中身。"""

    def __init__(self, files, read):
        self.files = frozenset(files)
        self._read = read
        self._texts = {}
        self._inside = {}
        self.folders = frozenset(str(parent) for name in self.files for parent in PurePosixPath(name).parents)
        self.by_name = collections.defaultdict(set)
        for name in self.files:
            if name.startswith(("native/", "scripts/")):
                self.by_name[name.rsplit("/", 1)[-1]].add(name)

    @classmethod
    def from_worktree(cls, root):
        root = Path(root)
        names = [name for name in git(root, "ls-files", "-z").decode("utf-8", "surrogateescape").split("\0") if name]
        # まだ commit していない削除は、無いものとして読む。
        return cls([name for name in names if (root / name).is_file() or (root / name).is_symlink()],
                   lambda name: (root / name).read_bytes())

    @classmethod
    def from_commit(cls, root, commit):
        blobs = {}
        for record in git(root, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
            if record:
                header, _, name = record.partition(b"\t")
                mode, kind, blob = header.decode("ascii").split()
                if kind == "blob" and mode != "120000":
                    blobs[name.decode("utf-8", "surrogateescape")] = blob
        wanted = sorted(name for name in blobs if name.startswith(("native/", "scripts/", ".github/")))
        output = subprocess.run([*SAFE_GIT_PREFIX, "cat-file", "--batch"], cwd=root, check=True, timeout=120,
                                input="".join(blobs[name] + "\n" for name in wanted).encode("ascii"),
                                stdout=subprocess.PIPE).stdout
        bodies = {}
        start = 0
        for name in wanted:
            end = output.index(b"\n", start)
            header = output[start:end].split()
            if len(header) != 3 or header[1] != b"blob":
                raise ValueError(f"{commit} の {name} を読めません")
            size = int(header[2])
            bodies[name] = output[end + 1:end + 1 + size]
            start = end + size + 2
        return cls(blobs, bodies.__getitem__)

    def text(self, name):
        if name not in self._texts:
            self._texts[name] = self._read(name).decode("utf-8", "replace")
        return self._texts[name]

    def inside(self, folder):
        """フォルダの中のファイルの全部。"""
        if folder not in self._inside:
            self._inside[folder] = frozenset(name for name in self.files if name.startswith(folder + "/"))
        return self._inside[folder]

    @functools.cached_property
    def loaded(self):
        """build.py と check_workflow.py が、読み込んだ時に動かすリポジトリの部品(部品が読み込む部品も)。"""
        found = set()
        waiting = [BUILD, CHECK_WORKFLOW]
        while waiting:
            for node in ast.walk(ast.parse(self.text(waiting.pop()))):
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                for module in [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]:
                    names = {folder + module.split(".")[0] + ".py" for folder in ("native/ci/", "scripts/")} & self.files - found
                    found |= names
                    waiting += names
        return found - {BUILD, CHECK_WORKFLOW}

    @functools.cached_property
    def build(self):
        return module_of(self.text(BUILD))

    @functools.cached_property
    def check_workflow(self):
        return module_of(self.text(CHECK_WORKFLOW))


class Module:
    """Python のファイル 1 つの、トップの名前と、名前から届く範囲。"""

    def __init__(self, text):
        self.names = collections.defaultdict(list)
        self.other = []
        self._used = {}
        for node in ast.parse(text).body:
            names = defined_names(node)
            for name in names:
                self.names[name].append(node)
            if not names and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                self.other.append(node)

    @functools.cached_property
    def dumps(self):
        return {name: [ast.dump(node) for node in nodes] for name, nodes in self.names.items()}

    @functools.cached_property
    def known(self):
        """定義する名前・読み込む名前・使う名前の全部。同じ名前の import を足すと、今ある処理が変わりうる。"""
        nodes = [item for top in [*self.other, *(node for listed in self.names.values() for node in listed)] for item in ast.walk(top)]
        return (self.names.keys() | {node.id for node in nodes if isinstance(node, ast.Name)}
                | {alias.asname or alias.name.split(".")[0] for node in nodes if isinstance(node, (ast.Import, ast.ImportFrom))
                   for alias in node.names})

    def used_by(self, name):
        """name が直接使う、トップの名前。"""
        if name not in self._used:
            self._used[name] = [used for top in self.names[name] for used in global_names(top) if used in self.names]
        return self._used[name]

    def reach(self, starts, stop=()):
        """starts から、トップの名前をたどって届く名前の集合。"""
        seen = set()
        waiting = [name for name in starts if name in self.names]
        while waiting:
            name = waiting.pop()
            if name in seen or name in stop:
                continue
            seen.add(name)
            waiting += self.used_by(name)
        return seen

    @functools.cached_property
    def main(self):
        """`main` を (操作 → 分岐の文, 残りの文の字面) に分ける。分岐は `args.command == "…"` だけを数える。"""
        nodes = self.names.get("main", [])
        if len(nodes) != 1 or not isinstance(nodes[0], ast.FunctionDef):
            raise ValueError("build.py の main を読めません")
        branches = {}
        # 引数と飾りも、分岐の外の文と同じに比べる。
        rest = [" ".join(["def main", *(ast.unparse(item) for item in (nodes[0].args, *nodes[0].decorator_list))])]

        def visit(body):
            for node in body:
                if isinstance(node, ast.If):
                    while True:
                        operation = command_test(node.test)
                        if operation is not None and operation not in branches:
                            branches[operation] = node.body
                        else:
                            rest.append("if " + ast.unparse(node.test))
                            visit(node.body)
                        if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
                            node = node.orelse[0]
                            continue
                        visit(node.orelse)
                        break
                elif isinstance(node, ast.Try):
                    rest.append("try")
                    visit(node.body)
                    rest.extend(ast.unparse(handler) for handler in node.handlers)
                    visit([*node.orelse, *node.finalbody])
                else:
                    rest.append(without_choices(node))

        visit(nodes[0].body)
        return branches, rest

    def entries(self):
        """操作 → 入口の名前。名前から作らず、`main` の分岐の呼び出しから読む。"""
        return {operation: {node.id for top in body for node in ast.walk(top)
                            if isinstance(node, ast.Name) and node.id in self.names}
                for operation, body in self.main[0].items()}


@functools.lru_cache(maxsize=8)
def module_of(text):
    return Module(text)


def defined_names(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [item.id for target in targets for item in ast.walk(target) if isinstance(item, ast.Name)]
    return []


def inert(node):
    """トップの定義が、読み込んだ時に名前を 1 つ決めるだけか。ほかの物を変えうる文(属性や添字への代入・式の中の代入・知らない呼び出し・飾り)なら偽。"""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        # 本体は、読み込んだ時には動かない。
        parts = [node.args, *([node.returns] if node.returns else [])]
        plain = not node.decorator_list
    elif isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        parts = [node]
        plain = all(isinstance(item, (ast.Name, ast.Tuple, ast.List, ast.expr_context)) for target in targets for item in ast.walk(target))
    else:
        return False
    return plain and not any(isinstance(item, ast.NamedExpr) or isinstance(item, ast.Call) and ast.unparse(item.func) not in HARMLESS_CALLS
                             for part in parts for item in ast.walk(part))


def global_names(node):
    """この文が使うトップの名前。関数の引数と、関数の中で代入した名前は、同じ名前のトップの物と数えない。"""
    local = set()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        shared = {name for item in ast.walk(node) if isinstance(item, ast.Global) for name in item.names}
        local = {item.arg for item in ast.walk(node) if isinstance(item, ast.arg)}
        local |= {item.id for item in ast.walk(node) if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store)}
        local -= shared
    return {item.id for item in ast.walk(node) if isinstance(item, ast.Name) and item.id not in local}


def command_test(test):
    """`args.command == "名前"` の名前。ほかの形なら None。"""
    if (isinstance(test, ast.Compare) and ast.unparse(test.left) == "args.command" and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq) and isinstance(test.comparators[0], ast.Constant)
            and isinstance(test.comparators[0].value, str)):
        return test.comparators[0].value
    return None


def without_choices(node):
    """操作の引数の選択肢だけを消した字面。操作を足した PR を、main の変更と数えないため。"""
    if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "parser.add_argument" and node.value.args
            and isinstance(node.value.args[0], ast.Constant) and node.value.args[0].value == "command"):
        call = node.value
        return ast.unparse(ast.Call(func=call.func, args=call.args,
                                    keywords=[item for item in call.keywords if item.arg != "choices"]))
    return ast.unparse(node)


# ---- Rust ----

RUST_TOKEN = re.compile(r"""
    (?P<skip>(?:\s+|//[^\n]*|\d\w*|[^\w\s"'/\#\[\](){};,*!=:]|/(?![/*])|:(?!:)|(?<!:):(?=[^:]))+)
  | (?P<block>/\*)
  | (?P<raw>(?:b|c)?r(?P<hash>\#*)"(?P<rawbody>.*?)"(?P=hash))
  | (?P<string>(?:b|c)?"(?P<body>(?:[^"\\]|\\.)*)")
  | (?P<char>b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[^}]*\}|.)|[^\\'])')
  | (?P<life>'\w+)
  | (?P<word>[^\W\d]\w*)
  | (?P<colons>::)
  | (?P<punct>.)
""", re.VERBOSE | re.DOTALL)
BLOCK_EDGE = re.compile(r"/\*|\*/")
CLOSERS = {"(": ")", "[": "]", "{": "}"}


def rust_tokens(text):
    """(種類, 字面) の列。注釈と空白は落とす。文字列は ("string", 中身)。"""
    tokens = []
    position = 0
    while position < len(text):
        match = RUST_TOKEN.match(text, position)
        position = match.end()
        kind = match.lastgroup
        if kind == "skip":
            continue
        if kind == "word":
            tokens.append(("word", match[0]))
        elif match["block"]:
            depth = 1
            while depth:
                edge = BLOCK_EDGE.search(text, position)
                if edge is None:
                    raise ValueError("閉じていない注釈があります")
                depth += 1 if edge[0] == "/*" else -1
                position = edge.end()
        elif match["raw"]:
            tokens.append(("string", match["rawbody"]))
        elif match["string"]:
            tokens.append(("string", re.sub(r"\\\n\s*", "", match["body"])))
        elif match["char"] or match["life"]:
            tokens.append(("other", match[0]))
        else:
            tokens.append(("punct", match[0]))
    return tokens


def closing(tokens, start):
    """start にある括弧の、閉じる所の番号。"""
    stack = []
    for index in range(start, len(tokens)):
        kind, value = tokens[index]
        if kind != "punct":
            continue
        if value in CLOSERS:
            stack.append(CLOSERS[value])
        elif stack and value == stack[-1]:
            stack.pop()
            if not stack:
                return index
    raise ValueError("閉じていない括弧があります")


def path_heads(tokens, index):
    """`::` の次(index)から始まるパスの、先頭の名前の一覧。`{a, b::c}` のまとめ書きを開く。"""
    if index >= len(tokens):
        return []
    kind, value = tokens[index]
    if kind == "word":
        return [(value, index)]
    if value == "{":
        heads = []
        end = closing(tokens, index)
        position = index + 1
        while position < end:
            heads += path_heads(tokens, position)
            while position < end and tokens[position] != ("punct", ","):
                position = closing(tokens, position) + 1 if tokens[position] in (("punct", "{"),) else position + 1
            position += 1
        return heads
    if value == "*":
        return [("*", index)]
    return []


class RustFile:
    """Rust のファイル 1 つの、`mod`・埋め込み・ほかの crate の名前・文字列。

    `test` が偽のときは、`#[cfg(test)]` の付いた `mod` の中を読まない(組み込まれないため)。"""

    def __init__(self, tokens, test):
        self.modules = []   # (名前, path の指定, 外側の埋め込みの mod の道)
        self.includes = []  # (文字列の一覧, 1 つの字面か)
        self.paths = []     # (crate の名前 か "super", super の数, 埋め込みの mod の深さ, 次の名前)
        self.strings = []
        self.exports = {}   # `pub use <mod>::{…}` の、名前 → mod
        self.macros = []    # `#[macro_export]` の付いたマクロ
        blocks = []         # 開いている `{` ごとに、埋め込みの mod の名前(ほかの物なら None)
        attributes = []
        index = 0
        while index < len(tokens):
            kind, value = tokens[index]
            following = tokens[index + 1] if index + 1 < len(tokens) else ("", "")
            if value == "#" and kind == "punct" and following == ("punct", "["):
                end = closing(tokens, index + 1)
                attributes.append(tokens[index + 2:end])
                index = end + 1
                continue
            if (kind, value) == ("word", "mod") and following[0] == "word" and index + 2 < len(tokens) \
                    and tokens[index + 2][1] in (";", "{"):
                excluded = not test and any(only_in_tests(item) for item in attributes)
                given = [item[2][1] for item in attributes if len(item) == 3 and item[0][1] == "path" and item[2][0] == "string"]
                if any(item[0][1] == "cfg_attr" and ("word", "path") in item for item in attributes):
                    raise ValueError(f"mod {following[1]} の cfg_attr の path は読めません")
                attributes = []
                if tokens[index + 2][1] == ";":
                    if not excluded:
                        self.modules.append((following[1], given[0] if given else None, [name for name in blocks if name]))
                    index += 3
                elif excluded:
                    index = closing(tokens, index + 2) + 1
                else:
                    blocks.append(given[0] if given else following[1])
                    index += 3
                continue
            if kind == "string":
                self.strings.append(value)
            elif kind == "word" and value in ("include", "include_str", "include_bytes") and following == ("punct", "!"):
                end = closing(tokens, index + 2)
                inner = tokens[index + 3:end]
                strings = [text for sort, text in inner if sort == "string"]
                self.includes.append((strings, len(strings) == 1 and all(token[1] in (",",) for token in inner if token[0] != "string")))
                index = end + 1
                continue
            elif (kind, value) == ("word", "macro_rules") and following == ("punct", "!"):
                if any(item and item[0][1] == "macro_export" for item in attributes):
                    self.macros.append(tokens[index + 2][1])
            elif kind == "word" and (value in LIBRARIES or value in ("crate", "super")):
                depth = 0
                position = index
                while value == "super" and tokens[position:position + 3] == [("word", "super"), ("punct", "::"), ("word", "super")]:
                    depth += 1
                    position += 2
                if tokens[position + 1:position + 2] == [("punct", "::")]:
                    level = sum(name is not None for name in blocks)
                    self.paths += [(value, depth + 1, level, name) for name, _ in path_heads(tokens, position + 2)]
                elif value in LIBRARIES:
                    self.paths.append((value, 0, 0, None))
                index = position + 1
                continue
            elif (kind, value) == ("word", "use") and index and tokens[index - 1] == ("word", "pub") and following[0] == "word" \
                    and tokens[index + 2] == ("punct", "::"):
                self.exports.update({name: following[1] for name, _ in path_heads(tokens, index + 3)})
            if kind == "punct":
                if value == "{":
                    blocks.append(None)
                elif value == "}" and blocks:
                    blocks.pop()
                if value in ("{", "}", ";"):
                    attributes = []
            index += 1


def only_in_tests(attribute):
    """`cfg(test)` か `cfg(all(test, …))`。`any` と `not` は、組み込まれることがあるので当てない。"""
    words = [value for _, value in attribute]
    return words[:3] == ["cfg", "(", "test"] and words[3:4] == [")"] or \
        words[:5] == ["cfg", "(", "all", "(", "test"]


def normal(path):
    parts = []
    for part in PurePosixPath(path).parts:
        if part == "..":
            if not parts:
                return ""
            parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)


class Dependencies:
    """1 つの版の、比較 → 使うファイル。"""

    def __init__(self, tree):
        self.tree = tree
        self.problems = []
        self._rust = {}
        self._python = {}
        self._macros = None
        self.borrowed = {}   # (使うファイル, build か check_workflow) → 使う名前
        # 入口(比較 → 比較器・検査専用の入口・テスト)と、使うファイル(比較 → {ファイル})
        self.roots, self.used_names = self._comparisons()
        self.uses = {name: self._follow(name, roots) for name, roots in self.roots.items()}

    def users(self):
        """ファイル → 使う比較。"""
        users = collections.defaultdict(set)
        for name, files in self.uses.items():
            for item in files:
                users[item].add(name)
        return users

    def borrowed_by(self, module):
        """比較 → その比較が流れるときに使う、build.py か check_workflow.py の名前。"""
        result = collections.defaultdict(set)
        for (name, used), names in self.borrowed.items():
            for comparison, files in self.uses.items():
                if used == module and name in files:
                    result[comparison] |= names
        if module == "check_workflow":
            build = self.tree.build
            for comparison, reached in self.used_names.items():
                result[comparison] |= {node.attr for name in reached for top in build.names[name] for node in ast.walk(top)
                                       if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                                       and node.value.id == module}
        return {comparison: names for comparison, names in result.items() if names}

    def problem(self, text):
        if text not in self.problems:
            self.problems.append(text)

    # ---- build.py から、比較の入口を読む ----

    def _comparisons(self):
        operations = mac_operations(json.loads(self.tree.text(NATIVE)))
        build = self.tree.build
        entries = build.entries()
        roots = {}
        names = {}
        for operation in sorted(operations):
            comparison = comparison_of(operation)
            starts = entries.get(operation, set())
            if not starts:
                self.problem(f"build.py の main の分岐から、操作 {operation} の入口の関数を読めません")
                continue
            reached = build.reach(starts, NAME_LISTS | {"main"})
            roots.setdefault(comparison, set()).update(self._entry_files(build, reached))
            names.setdefault(comparison, set()).update(reached)
        for comparison, files in roots.items():
            if not files:
                self.problem(f"{comparison}: build.py から、比較器・検査専用の入口・テストの名前を読めません")
        return roots, names

    def _entry_files(self, build, reached):
        found = set()
        for name in reached:
            for top in build.names[name]:
                docstrings = documentation(top)
                for node in ast.walk(top):
                    if isinstance(node, ast.Name) and f"native/ci/{node.id}.py" in self.tree.files and node.id != "check_workflow":
                        found.add(f"native/ci/{node.id}.py")
                    if not isinstance(node, ast.Constant) or not isinstance(node.value, str) or id(node) in docstrings:
                        continue
                    value = node.value
                    if value == PRODUCT:
                        found.add(CLI + "src/main.rs")
                    for path in (f"{CLI}examples/{value}.rs", f"native/ci/{value}", value):
                        if path in self.tree.files:
                            found.add(path)
                    if "*" in value and value.endswith(".py"):
                        found |= self._pattern(value, "native/ci/")
                # `--test <名前>` の名前だけを、結合テストの入口と数える。
                for node in ast.walk(top):
                    if isinstance(node, (ast.List, ast.Tuple)):
                        values = [item.value if isinstance(item, ast.Constant) else None for item in node.elts]
                        for flag, value in zip(values, values[1:]):
                            if flag == "--test":
                                path = f"{CLI}tests/{value}.rs"
                                if value is None or path not in self.tree.files:
                                    self.problem(f"build.py の {name}: --test の名前を読めません")
                                else:
                                    found.add(path)
        return found

    def _pattern(self, pattern, *folders, elsewhere=False):
        names = {name for folder in folders for name in self.tree.files if name.startswith(folder) and "/" not in name[len(folder):]
                 and fnmatch.fnmatchcase(name[len(folder):], pattern)}
        # elsewhere: ほかのフォルダ(plugins/ など)のファイルだけに当たるなら、数えない。どこにも当たらなければ、読めない使い方とする。
        if not names and not (elsewhere and any(fnmatch.fnmatchcase(name.rsplit("/", 1)[-1], pattern) for name in self.tree.files)):
            self.problem(f"{pattern}: 当たるファイルがありません")
        return names

    # ---- たどる ----

    def _follow(self, comparison, roots):
        seen = set()
        waiting = []
        for root in sorted(roots):
            test = root.startswith(CLI + "tests/")
            waiting.append((root, "rust", True, test) if root.endswith(".rs") else (root, "file", False, False))
        # 使うファイルは、(ファイル, 入口の mod か, テストとして組むか) ごとに 1 回だけ読む。
        done = set()
        while waiting:
            item = waiting.pop()
            if item in done:
                continue
            done.add(item)
            name, kind, home, test = item
            seen.add(name)
            try:
                if kind == "rust":
                    waiting += self._rust_edges(name, home, test)
                elif name.endswith(".py"):
                    waiting += [(other, "file", False, False) for other in self._python_edges(name)]
            except (ValueError, SyntaxError, IndexError) as error:
                self.problem(f"{name}: 読めません: {error}")
        return seen

    def _rust_file(self, name, test):
        if (name, test) not in self._rust:
            self._rust[name, test] = rust_file(self.tree.text(name), test)
        return self._rust[name, test]

    def _rust_edges(self, name, home, test):
        tree = self.tree
        source = self._rust_file(name, test)
        path = PurePosixPath(name)
        edges = []
        library = re.match(r"native/crates/(platform|core)/src/", name)
        if name.startswith("native/crates/yaml-parser/"):
            return [(item, "file", False, False) for item in tree.inside("native/crates/yaml-parser")]
        # crate の根(lib.rs)の mod は、名前で使われた物だけをたどる。
        if not name.endswith("/src/lib.rs"):
            for module, given, outer in source.modules:
                base = path.parent if home else path.with_suffix("")
                choices = ([base.joinpath(*outer, given) if outer else path.parent / given] if given is not None else
                           [base.joinpath(*outer, module + ".rs"), base.joinpath(*outer, module, "mod.rs")])
                hits = [choice for choice in map(normal, choices) if choice in tree.files]
                if len(hits) != 1:
                    self.problem(f"{name}: mod {module} のファイルを 1 つに決められません")
                    continue
                edges.append((hits[0], "rust", given is not None or hits[0].endswith("/mod.rs"), test))
        for strings, plain in source.includes:
            target = normal(path.parent / strings[0]) if plain else ""
            if target in tree.files:
                edges.append((target, "file", False, False))
                continue
            folders = [normal("native/crates/x/" + text.lstrip("/")) for text in strings if text.endswith("/")]
            folders = [folder for folder in folders if folder in tree.folders]
            if plain or not folders:
                self.problem(f"{name}: 埋め込むファイルを読めません: {strings}")
            edges += [(item, "file", False, False) for folder in folders for item in tree.inside(folder)]
        for crate, ups, level, wanted in source.paths:
            if crate in ("crate", "super"):
                if library is None:
                    continue  # cli の中は、mod をたどれば全部が入る。
                if crate == "super" and ups != module_depth(name, library[1]) + level:
                    continue
                target = library[1]
            else:
                target = LIBRARIES[crate]
            edges += self._library(name, target, wanted)
        for text in source.strings:
            if "CARGO_BIN_EXE_" in text:
                edges.append((CLI + "src/main.rs", "rust", True, False))
            edges += [(item, "file", False, False) for item in re.findall(r"(?:native/ci|scripts)/[\w./-]+", text)
                      if item in tree.files and item not in (BUILD, CHECK_WORKFLOW)]
        return edges

    def _library(self, name, crate, wanted):
        """crate の根から見た名前 wanted を持つファイル。"""
        if crate == "yaml-parser":
            return [("native/crates/yaml-parser/src/lib.rs", "rust", True, False)]
        root = f"native/crates/{crate}/src/lib.rs"
        library = self._rust_file(root, False)
        edges = [(root, "file", False, False)]
        modules = {module: given for module, given, outer in library.modules if not outer}
        module = wanted if wanted in modules else library.exports.get(wanted)
        if module in modules:
            for choice in (f"native/crates/{crate}/src/{module}.rs", f"native/crates/{crate}/src/{module}/mod.rs"):
                if choice in self.tree.files:
                    return [*edges, (choice, "rust", choice.endswith("/mod.rs"), False)]
        elif wanted in self._macro_files():
            return [*edges, (self._macro_files()[wanted], "rust", False, False)]
        elif wanted == "self":
            return edges
        self.problem(f"{name}: {crate} の {wanted} が、どのファイルの物か分かりません")
        return edges

    def _macro_files(self):
        if self._macros is None:
            self._macros = {}
            for item in sorted(self.tree.files):
                if item.startswith(("native/crates/platform/src/", "native/crates/core/src/")) and item.endswith(".rs"):
                    for macro in self._rust_file(item, False).macros:
                        self._macros[macro] = item
        return self._macros

    def _python_edges(self, name):
        if name in self._python:
            return self._python[name]
        tree = self.tree
        found = set()
        facts = python_facts(tree.text(name))
        for module, by_name in facts.imports:
            if module in ("build", "check_workflow"):
                if by_name or module in facts.unreadable:
                    self.problem(f"{name}: {module} の名前は、{module}.<名前> の形で使ってください")
                self.borrowed[name, module] = facts.attributes[module]
                continue
            for folder in (str(PurePosixPath(name).parent) + "/", "native/ci/", "scripts/"):
                if folder + module + ".py" in tree.files:
                    found.add(folder + module + ".py")
                    break
        strings = facts.strings
        folders = {str(PurePosixPath(name).parent)} if "_fixtures" in name else set()
        # 「native/fixtures」と「r4e」のように、フォルダの名前を分けて書いているか。
        split = any(value.strip("/").endswith("fixtures") for value in strings)
        for value in strings:
            folders |= self._folders(value, split)
        for value in strings:
            for token in re.findall(r"[\w.*/-]+", value):
                token = token.strip("/.")
                if "." in token:
                    found |= self._named(token, folders)
        for folder in folders:
            found |= tree.inside(folder)
        found -= {name, BUILD, CHECK_WORKFLOW}
        self._python[name] = found
        return found

    def _folders(self, value, split):
        """場面のフォルダの名前。"""
        value = value.strip("/")
        if not value or "\n" in value or " " in value or value.startswith("."):
            return set()
        choices = {value} if value.startswith(("native/ci/", "native/fixtures/")) else set()
        if "/" not in value or value.split("/")[0].endswith("_fixtures"):
            choices.add("native/ci/" + value)
        if value.startswith("fixtures/"):
            choices.add("native/" + value)
        elif split:
            choices.add("native/fixtures/" + value)
        return {choice for choice in choices if choice in self.tree.folders and choice not in ("native/ci/scripts",)}

    def _named(self, token, folders):
        base = token.rsplit("/", 1)[-1]
        if "*" in token:
            # 「*.py」だけの字面は、並べて書いたフォルダのほうで数える。
            return self._pattern(base, "native/ci/", "scripts/", elsewhere=True) if base.endswith(".py") and base != "*.py" else set()
        # Rust のファイルは同じ名前が多いので、フォルダと並べて書いてあるときだけ数える。
        if "/" not in token and (base in COMMON_NAMES or base.endswith(".rs")):
            return set()
        hits = {item for item in self.tree.by_name.get(base, ()) if item == token or item.endswith("/" + token)}
        if token.startswith("native/") or token.startswith("scripts/"):
            hits &= {token}
        near = {item for item in hits if any(item.startswith(folder + "/") for folder in folders)}
        # 名前を書いたフォルダに当たる物があれば、名前の出てこないほかの場面のフォルダの、同じ名前の物は数えない。
        # 場面のフォルダは、名前を書いた(または、その名前を書いた部品を読み込んだ)ファイルが、中身の全部を使うと数えるので、漏れない。
        return near | {item for item in hits if not FIXTURE_FOLDER.match(item)} if near else hits


class PythonFacts:
    """Python のファイル 1 つの、読み込む物・文字列・build と check_workflow の使い方。"""

    def __init__(self, text):
        self.imports = []   # (モジュール, from で名前を読み込むか)
        self.attributes = {"build": set(), "check_workflow": set()}
        self.unreadable = set()   # <モジュール>.<名前> ではない形で使うモジュール
        strings = {}
        skipped = set()   # 説明の文と、属性の左側。ast.walk は、親を子より先に渡す。
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Import):
                self.imports += [(alias.name.split(".")[0], False) for alias in node.names]
                self.unreadable |= {alias.name for alias in node.names if alias.asname and alias.name in self.attributes}
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.imports.append((node.module.split(".")[0], True))
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                skipped.add(id(node.value))
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in self.attributes:
                self.attributes[node.value.id].add(node.attr)
                skipped.add(id(node.value))
            elif isinstance(node, ast.Name) and node.id in self.attributes and id(node) not in skipped:
                self.unreadable.add(node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
                strings[node.value] = None
        self.strings = list(strings)


# main と PR の 2 つの版のほとんどのファイルは同じなので、中身が同じなら 1 回だけ読む。
@functools.lru_cache(maxsize=None)
def python_facts(text):
    return PythonFacts(text)


@functools.lru_cache(maxsize=None)
def rust_file(text, test):
    return RustFile(tokens_of(text), test)


@functools.lru_cache(maxsize=None)
def tokens_of(text):
    return rust_tokens(text)


def documentation(top):
    """説明の文(式の文として置いた文字列)の番地。"""
    return {id(node.value) for node in ast.walk(top) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}


def module_depth(name, crate):
    parts = PurePosixPath(name).relative_to(f"native/crates/{crate}/src").with_suffix("").parts
    return len(parts) - (parts[-1] in ("mod", "lib"))


def mac_operations(document):
    """native.yml の Mac の行が流す操作のうち、比較の物。"""
    import mac_coverage
    skipped = ALWAYS | SHARED | {"mac-tools", "build"}
    return {operation for platform, operation, _ in mac_coverage.operations(document)
            if platform.startswith("macos-") and operation not in skipped}
