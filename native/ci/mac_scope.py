#!/usr/bin/env python3
"""配布しない PR では、変えた部品の比較だけを Mac で流す(#630)。

- plan: 変えたファイルと表 mac_scope.json から、Mac で流す比較を決める。迷う場合は、いつも全部にする。
- judge: 計画と、全部のジョブの結果を照らす。
- check: 表と、コードから読んだ依存を照らす(--write で、流さない比較の一覧 not_run を書き直す)。
- restore: native.yml を、選ぶ仕組みの無い形へ戻す。

決まりは native/ci/README.md の「配布しない PR で流す Mac の比較」にある。
"""

import argparse
import ast
import collections
import functools
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from make_dist import no_duplicates, read_json, write_json
from source_input_hash import ROOT, SAFE_GIT_PREFIX, git


NATIVE = ".github/workflows/native.yml"
TABLE = "native/ci/mac_scope.json"
MECHANISM = "native/ci/mac_scope"
DISTRIBUTED = ("plugins/", ".claude-plugin/")
DISTRIBUTED_FILES = ("setup.sh",)
BUILD = "native/ci/build.py"
CHECK_WORKFLOW = "native/ci/check_workflow.py"
LIBRARIES = ("native/crates/platform/src/lib.rs", "native/crates/core/src/lib.rs")
# 表に行を置かず、中身の差で決めるファイル。
COMPARED_BY_CONTENT = (NATIVE, BUILD, CHECK_WORKFLOW, *LIBRARIES)
# 比較でない操作の入口。ここだけから届く違いは、Mac でも毎回流れるので数えない。
ALWAYS_RUN = ("quality", "build-probe", "test")
# 足すだけなら数えない、名前の一覧の定数。
NAME_LISTS = ("BUILD_FILES", "CI_BINARIES", "EXAMPLES")
FETCH_TRIES = 3
# 1 回の上限(秒)。3 回とも詰まっても 2 分で終わり、policy の上限(10 分)の中で「全部」を出せる。
FETCH_SECONDS = 40


# ---- 差 ----

def changed_files(root, base, head):
    """(パス, base にあるか, head にあるか) の一覧。名前の変更は、消した物と足した物に分けて数える。"""
    fields = git(root, "diff", "--raw", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", base, head).split(b"\0")
    result = []
    for header, name in zip(fields[::2], fields[1::2]):
        before, after = header.decode("ascii").lstrip(":").split()[:2]
        result.append((name.decode("utf-8", "surrogateescape"), before != "000000", after != "000000"))
    return result


def forced_reasons(names):
    """差だけで全部に決まる理由: 選ぶ仕組みと、配布する物。ほかの処理が壊れていても効くように、これだけで動く小さい関数にする。"""
    reasons = []
    for name in names:
        if name.startswith(MECHANISM) and name != TABLE:
            reasons.append(f"選ぶ仕組みを変えた: {name}")
        elif name.startswith(DISTRIBUTED) or name in DISTRIBUTED_FILES:
            reasons.append(f"配布する物を変えた: {name}")
    return reasons


# ---- 表 ----

def table_problems(table, comparisons=None):
    """表の形の誤り。"""
    if not isinstance(table, dict) or set(table) != {"rows", "exceptions"} or not isinstance(table["rows"], dict) \
            or not isinstance(table["exceptions"], dict):
        return ["表は rows と exceptions の 2 つの object に限ります"]
    problems = []
    for prefix, row in table["rows"].items():
        if not prefix or prefix.startswith("/"):
            problems.append(f"{prefix!r}: 行の頭は、リポジトリの直下からのパスにしてください")
        if row == "all":
            continue
        if not isinstance(row, dict) or not {"run"} <= set(row) <= {"run", "not_run"} \
                or any(not isinstance(value, list) or any(not isinstance(name, str) for name in value) or len(set(value)) != len(value)
                       for value in row.values()):
            problems.append(f'{prefix}: 行は "all" か、run と not_run の名前の一覧にしてください')
            continue
        if set(row["run"]) & set(row.get("not_run", ())):
            problems.append(f"{prefix}: 同じ比較が run と not_run の両方にあります")
        unknown = sorted({name for value in row.values() for name in value} - set(comparisons)) if comparisons is not None else []
        if unknown:
            problems.append(f"{prefix}: 知らない比較の名前です: {'・'.join(unknown)}")
        if not row["run"] and prefix.endswith("/") and prefix != "docs/":
            problems.append(f"{prefix}: 流す比較が空の行は、ファイルの完全な名前にしてください(フォルダは docs/ だけ)")
    problems += [f"exceptions の {name}: 理由を書いてください" for name, reason in table["exceptions"].items()
                 if not isinstance(reason, str) or not reason.strip()]
    return problems


def row_for(rows, name):
    """いちばん長く一致した行の頭。流す比較が空の行は、名前が完全に同じときだけ当てる(docs/ を除く)。"""
    best = None
    for prefix, row in rows.items():
        empty = row != "all" and not row["run"] and prefix != "docs/"
        if (name == prefix if empty else name.startswith(prefix)) and (best is None or len(prefix) > len(best)):
            best = prefix
    return best


def outside_table(name):
    return (name.startswith(DISTRIBUTED) or name in DISTRIBUTED_FILES or name.startswith(MECHANISM)
            or name in COMPARED_BY_CONTENT)


def by_table(files, before, after):
    """表の行で決める。(比較 → 理由のファイル, 全部にする理由)。

    前からあるファイルには両方の表を当てる。PR が表を書き換えて、自分の比較を減らせないようにするため。"""
    chosen = collections.defaultdict(set)
    full = []
    for name, old, new in files:
        if outside_table(name):
            continue
        for table in ([before] if old else []) + ([after] if new else []):
            prefix = row_for(table["rows"], name)
            if prefix is None:
                full.append(f"表に行が無い: {name}")
            elif table["rows"][prefix] == "all":
                full.append(f"全部の行に当たる: {name}")
            else:
                for comparison in table["rows"][prefix]["run"]:
                    chosen[comparison].add(name)
    if before["exceptions"] != after["exceptions"] or set(before) != set(after):
        full.append(f"表の、行のほかの欄を変えた: {TABLE}")
    for prefix in before["rows"].keys() | after["rows"].keys():
        rows = [table["rows"].get(prefix) for table in (before, after)]
        runs = [row if row in (None, "all") else sorted(row["run"]) for row in rows]
        if runs[0] == runs[1]:
            continue
        if "all" in runs:
            full.append(f"表の全部の行を変えた: {prefix}")
        for run in runs:
            for comparison in run if isinstance(run, list) else []:
                chosen[comparison].add(f"{TABLE} の行 {prefix}")
    return chosen, full


# ---- 中身の差で決めるファイル ----

def tool_comparisons(document):
    """Intel Mac の道具を受け取る比較。"""
    import mac_scope_form as form
    from mac_scope_deps import comparison_of, mac_operations
    known = mac_operations(document)
    return {comparison_of(operation) for job in document["jobs"].values() if form.receives_tools(job)
            for operation in map(form.step_operation, form.job_steps(job)) if operation in known}


def way_of_running(document):
    """Mac の操作 → 流し方(機械・コマンド・準備の手順・上限)の一覧。まとめ方が違っても、流し方が同じなら同じになる。"""
    import mac_scope_form as form
    from mac_scope_deps import mac_operations
    known = mac_operations(document)
    found = collections.defaultdict(list)
    for job in document["jobs"].values():
        steps = form.job_steps(job)
        preparation = [step for step in steps if form.step_operation(step) not in known]
        rows = form.rows_of(job)
        for row in rows if rows is not None else [{"runner": job.get("runs-on")}]:
            if not str(row.get("runner", "")).startswith("macos"):
                continue
            for step in steps:
                operation = form.step_operation(step)
                if operation in known:
                    found[operation].append(json.dumps([row, step, preparation, step.get("timeout-minutes", job.get("timeout-minutes"))],
                                                       sort_keys=True))
    return {operation: sorted(ways) for operation, ways in found.items()}


def by_workflow(before, after):
    """native.yml の差。どちらも全部の形に戻してから比べる。"""
    import mac_scope_form as form
    from mac_scope_deps import comparison_of
    before, after = form.remove_scope(before), form.remove_scope(after)
    full = [f"native.yml のトップの設定を変えた: {key}" for key in sorted(before.keys() | after.keys())
            if key != "jobs" and before.get(key) != after.get(key)]

    def shared(document, name):
        job = document["jobs"].get(name)
        return {key: value for key, value in job.items() if not (name == form.DISTRIBUTION and key == "needs")} \
            if isinstance(job, dict) else None

    full += [f"native.yml の土台のジョブを変えた: {name}" for name in (form.POLICY, "build", "combine", form.DISTRIBUTION)
             if shared(before, name) != shared(after, name)]
    chosen = set()
    if before["jobs"].get(form.MAC_TOOLS) != after["jobs"].get(form.MAC_TOOLS):
        chosen |= tool_comparisons(before) | tool_comparisons(after)
    old, new = way_of_running(before), way_of_running(after)
    chosen |= {comparison_of(operation) for operation in old.keys() | new.keys() if old.get(operation) != new.get(operation)}
    return chosen, full


def only_added(before, after):
    """名前の一覧の定数が、名前を足しただけか。"""
    def strings(nodes):
        return collections.Counter(ast.dump(item) for node in nodes for item in ast.walk(node) if isinstance(item, ast.Constant))
    return bool(before) and bool(after) and not strings(before) - strings(after)


def missing_lines(before, after):
    """before にあって after に無い(順番の入れ替えも含む)文。足しただけなら空。"""
    import difflib
    return [before[index] for tag, start, end, _, _ in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
            if tag in ("delete", "replace") for index in range(start, end)]


def harmless_addition(node, before, after, lists):
    """トップへ足しても、今ある処理が変わらない文か。名前の一覧への `+=` と、今ある名前を隠さない import だけ。"""
    if isinstance(node, ast.AugAssign):
        return (isinstance(node.target, ast.Name) and node.target.id in lists and isinstance(node.op, ast.Add)
                and isinstance(node.value, ast.Tuple) and all(isinstance(item, ast.Constant) for item in node.value.elts))
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        bound = {alias.asname or alias.name.split(".")[0] for alias in node.names}
        return not bound & (before.known | after.names.keys() | {"*"})
    return False


def top_differences(name, before, after, lists=()):
    """読み込んだ時にほかの物を変えうるトップの文の違い。どの比較の物でも、全部を流す理由にする。"""
    from mac_scope_deps import inert
    old, new = ([ast.dump(node) for node in module.other] for module in (before, after))
    lost, more = missing_lines(old, new), set(missing_lines(new, old))
    added = [node for node, text in zip(after.other, new) if text in more
             and not harmless_addition(node, before, after, lists)]
    # 名前の定義の形でも、属性や添字への代入・知らない呼び出し・飾りがあれば、同じに扱う。
    for one, other in ((before, after), (after, before)):
        for defined, nodes in one.names.items():
            added += [node for node, text in zip(nodes, one.dumps[defined]) if text not in other.dumps.get(defined, ()) and not inert(node)]
    return ([f"{name} のトップの文が消えたか変わった({len(lost)} 個)"] if lost else []) + list(dict.fromkeys(
        f"{name} のトップの、ほかの物を変えうる文の違い: {ast.unparse(node).splitlines()[0][:80]}" for node in added))


def by_build(before, after, operations, tools, borrowed):
    """build.py の差。operations は、どちらかの版の native.yml が Mac か Linux で流す操作。

    どこにも割り当てられない違いが 1 つでもあれば、全部にする。"""
    from mac_scope_deps import comparison_of
    chosen = collections.defaultdict(set)
    full = top_differences("build.py", before, after, NAME_LISTS)
    changed = {name for name in before.dumps.keys() | after.dumps.keys()
               if name != "main" and before.dumps.get(name) != after.dumps.get(name)}
    changed -= {name for name in NAME_LISTS if name in changed and only_added(before.names.get(name), after.names.get(name))}
    entries = [module.entries() for module in (before, after)]
    branches = [{operation: [ast.dump(node) for node in body] for operation, body in module.main[0].items()}
                for module in (before, after)]
    assigned = set()

    def reach(starts):
        return before.reach(starts, {"main"}) | after.reach(starts, {"main"})

    for operation in sorted(branches[0].keys() | branches[1].keys()):
        if operation not in operations and operation not in operations["always"]:
            continue  # native.yml が流さない分岐(build・reproduce)。
        reached = reach(entries[0].get(operation, set()) | entries[1].get(operation, set()))
        found = reached & changed
        if branches[0].get(operation) != branches[1].get(operation):
            found = found | {f"main の分岐 {operation}"}
        comparison = comparison_of(operation)
        assigned |= reached
        if operation in operations["always"] or not found:
            continue
        reasons = {f"build.py の {name}" for name in found}
        if operation == "mac-tools":
            for name in tools:
                chosen[name] |= reasons
        elif operation in operations["mac"]:
            chosen[comparison] |= reasons
        elif comparison in operations["comparisons"]:
            chosen[comparison] |= reasons
        else:
            full += sorted(reasons)
    for comparison, names in borrowed.items():
        reached = reach(names)
        assigned |= reached
        chosen[comparison] |= {f"build.py の {name}" for name in reached & changed}
    full += [f"build.py の、どの操作の物か分からない違い: {name}" for name in sorted(changed - assigned)]
    full += [f"build.py の main から消えたか変わった文: {text.splitlines()[0][:80]}"
             for text in missing_lines(before.main[1], after.main[1])]
    return {name: reasons for name, reasons in chosen.items() if reasons}, full


def by_check_workflow(before, after, borrowed):
    """check_workflow.py の差。名前の定義は、比較が流れるときに使う名前から届く違いだけを数える(ほかは policy が毎回確かめる)。"""
    changed = {name for name in before.dumps.keys() | after.dumps.keys() if before.dumps.get(name) != after.dumps.get(name)}
    chosen = {}
    for comparison, names in borrowed.items():
        found = (before.reach(names) | after.reach(names)) & changed
        if found:
            chosen[comparison] = {f"check_workflow.py の {name}" for name in found}
    return chosen, top_differences("check_workflow.py", before, after)


def library_text(text):
    """lib.rs を、(mod の宣言の集合, 残りの字面) に分ける。注釈は数えない。"""
    from mac_scope_deps import rust_tokens
    joined = " ".join(json.dumps(value, ensure_ascii=False) if kind == "string" else value for kind, value in rust_tokens(text))
    pattern = re.compile(r"((?:# \[ cfg \( [^\]]*\) \] )?(?:pub (?:\( [^)]*\) )?)?mod \w+ ;) ?")
    return set(pattern.findall(joined)), pattern.sub("", joined)


def library_changed(before, after):
    (old, old_rest), (new, new_rest) = library_text(before), library_text(after)
    return not (old <= new and old_rest == new_rest)


# ---- 決める ----

class Plan:
    """流す物。comparisons は 比較 → 理由。full が空でなければ全部。"""

    def __init__(self, base="", full=(), comparisons=None):
        self.base = base
        self.full = list(dict.fromkeys(full))
        self.comparisons = {name: sorted(reasons) for name, reasons in (comparisons or {}).items()}
        self.unmatched_uses = []   # (ファイル, 使うのに流さない比較)


@functools.lru_cache(maxsize=4)
def tree_at(root, commit):
    from mac_scope_deps import Tree
    return Tree.from_commit(root, commit)


@functools.lru_cache(maxsize=4)
def dependencies_at(root, commit):
    from mac_scope_deps import Dependencies
    return Dependencies(tree_at(root, commit))


def dependencies(root, *commits):
    """2 つの版の、比較 → 使うファイル。数秒かかるので、要るときだけ読む。"""
    return [dependencies_at(root, commit) for commit in commits]


def decide(root, base, head, table=None):
    """base と head の差から決める。table は、手元で古い PR に当てるときの表。"""
    from mac_scope_deps import comparison_of, mac_operations
    files = changed_files(root, base, head)
    names = [name for name, _, _ in files]
    before, after = tree_at(root, base), tree_at(root, head)
    if table is None and TABLE not in before.files:
        return Plan(base, ["main に表が無い"])
    full = forced_reasons(names) if table is None else [reason for reason in forced_reasons(names) if "選ぶ仕組み" not in reason]
    if full:
        return Plan(base, full)
    tables = [json.loads(tree.text(TABLE), object_pairs_hook=no_duplicates) if table is None else table for tree in (before, after)]
    for item in tables:
        if table_problems(item):
            return Plan(base, [f"表の形が正しくない: {table_problems(item)[0]}"])
    chosen, full = by_table(files, *tables)

    documents = [json.loads(tree.text(NATIVE), object_pairs_hook=no_duplicates) for tree in (before, after)]
    mac = [mac_operations(document) for document in documents]
    comparisons = {comparison_of(operation) for operations in mac for operation in operations}
    if NATIVE in names:
        found, reasons = by_workflow(*documents)
        full += reasons
        for name in found:
            chosen[name].add(NATIVE)
    if BUILD in names:
        operations = Operations(documents, mac, comparisons)
        found, reasons = by_build(before.build, after.build, operations, tool_comparisons(documents[0]) | tool_comparisons(documents[1]),
                                  merged(item.borrowed_by("build") for item in dependencies(root, base, head)))
        full += reasons
        for name, why in found.items():
            chosen[name] |= why
    if CHECK_WORKFLOW in names:
        found, reasons = by_check_workflow(before.check_workflow, after.check_workflow,
                                           merged(item.borrowed_by("check_workflow") for item in dependencies(root, base, head)))
        full += reasons
        for name, why in found.items():
            chosen[name] |= why
    full += [f"{name} の mod の宣言のほかを変えた" for name in LIBRARIES
             if name in names and (name not in before.files or name not in after.files
                                   or library_changed(before.text(name), after.text(name)))]
    chosen = {name: why for name, why in chosen.items() if why}
    current = {comparison_of(operation) for operation in mac[1]}
    if table is None:
        full += [f"native.yml に無い比較: {name}" for name in sorted(chosen.keys() - current)]
    else:
        # 古い PR に今の表を当てるときは、当時まだ無かった比較を外す。
        chosen = {name: why for name, why in chosen.items() if name in current}
    if not full and chosen.keys() == current:
        full.append("全部の比較を選んだ")
    plan = Plan(base, full, chosen)
    if not full:
        users = merged(item.users() for item in dependencies(root, base, head))
        plan.unmatched_uses = [(name, sorted((users.get(name, set()) & current) - chosen.keys())) for name in names
                               if not outside_table(name) and (users.get(name, set()) & current) - chosen.keys()]
    return plan


class Operations:
    """どちらかの版の native.yml が流す操作の名前。"""

    def __init__(self, documents, mac, comparisons):
        import mac_coverage
        import mac_scope_form as form
        self.all = {operation for document in documents for job in document["jobs"].values()
                    for operation in map(form.step_operation, form.job_steps(job)) if operation}
        # 古い native.yml の操作 build は、今は build-only・quality・build-probe に分かれている。毎回流れる物と同じに見る。
        split = self.all & set(mac_coverage.SPLIT)
        self.named = {"mac": set().union(*mac), "comparisons": comparisons, "always": {*ALWAYS_RUN, *split}}
        self.all -= split

    def __contains__(self, operation):
        return operation in self.all

    def __getitem__(self, name):
        return self.named[name]


def merged(items):
    result = collections.defaultdict(set)
    for item in items:
        for key, values in item.items():
            result[key] |= set(values)
    return result


def event_reason(environment):
    """1 と 2: 出来事だけで全部に決まる理由。無ければ None。"""
    if environment.get("GITHUB_EVENT_NAME") != "pull_request":
        return f"pull_request でない({environment.get('GITHUB_EVENT_NAME') or '不明'})"
    event = read_json(environment["GITHUB_EVENT_PATH"])["pull_request"]
    if event["base"]["ref"] != "main":
        return "取り込み先が main でない"
    if ((event["head"].get("repo") or {}).get("full_name")) != environment.get("GITHUB_REPOSITORY"):
        return "別のリポジトリからの PR"
    return None


def fetch_main(root, repository, run=subprocess.run):
    """今の main の先頭。出来事の記録の base.sha は古いことがあるので使わない。取れなければ None。"""
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository or "") is None:
        return None
    command = [*SAFE_GIT_PREFIX, "-c", "credential.helper=", "fetch", "--no-tags", "--depth=1", f"https://github.com/{repository}",
               "refs/heads/main"]
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    for _ in range(FETCH_TRIES):
        try:
            if run(command, cwd=root, stdin=subprocess.DEVNULL, timeout=FETCH_SECONDS, env=environment, check=False).returncode == 0:
                return git(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}").decode("ascii").strip()
        except subprocess.TimeoutExpired:
            pass
    return None


def decide_in_actions(root, environment):
    reason = event_reason(environment)
    if reason is not None:
        return Plan("", [reason])
    base = fetch_main(root, environment.get("GITHUB_REPOSITORY"))
    if base is None:
        return Plan("", ["今の main を取れない"])
    return decide(root, base, git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip())


# ---- 計画から、操作とジョブ ----

def scoped_jobs(document):
    """`if` を付けたジョブ → そのジョブが流す Mac の操作。"""
    import mac_scope_form as form
    from mac_scope_deps import mac_operations
    known = mac_operations(document)
    return {name: [operation for operation in map(form.step_operation, form.job_steps(job)) if operation in known]
            for name, job in document["jobs"].items() if job.get("if") == form.job_condition(name)}


def jobs_for(document, operations):
    """流す操作から、動かすジョブを計算する。配布物の組み立ては、全部のときだけ動かす。"""
    import mac_scope_form as form
    from mac_scope_deps import mac_operations
    conditional = scoped_jobs(document)
    chosen = {name for name, own in conditional.items() if set(own) & set(operations)}
    if set(operations) == mac_operations(document):
        chosen |= {form.DISTRIBUTION} & conditional.keys()
    if any(form.MAC_TOOLS in form.needs_list(document["jobs"][name]) for name in chosen):
        chosen |= {form.MAC_TOOLS} & conditional.keys()
    return [name for name in conditional if name in chosen]


def outputs_for(plan, document):
    from mac_scope_deps import comparison_of, mac_operations
    known = sorted(mac_operations(document))
    operations = known if plan.full else [operation for operation in known if comparison_of(operation) in plan.comparisons]
    missing = plan.comparisons.keys() - {comparison_of(operation) for operation in known}
    if missing and not plan.full:
        raise ValueError(f"native.yml に無い比較です: {'・'.join(sorted(missing))}")
    return {"operations": operations, "jobs": jobs_for(document, operations), "base": plan.base}


# ---- 要約 ----

def shown(text):
    """ファイル名を、要約の Markdown に無害な形で出す。"""
    text = "".join(character if character.isprintable() else "?" for character in str(text))
    return re.sub(r"([\\`*_{}\[\]()<>#|~!&@])", lambda match: f"&#{ord(match[1])};", text)


def limited(items, number=20):
    items = [shown(item) for item in items]
    return "、".join(items[:number]) + (f"、ほか {len(items) - number} 件" if len(items) > number else "")


def plan_summary(plan, outputs, document, head):
    from mac_scope_deps import comparison_of, mac_operations
    known = {comparison_of(operation) for operation in mac_operations(document)}
    lines = ["## Mac で流す比較", "", f"- 結果: **{'全部' if plan.full else '一部'}**",
             f"- 比べた main の SHA: `{plan.base or 'なし'}`", f"- PR の SHA: `{head}`"]
    if plan.full:
        lines += ["- 全部にした理由:", *(f"  - {shown(reason)}" for reason in plan.full[:20])]
        if len(plan.full) > 20:
            lines.append(f"  - ほか {len(plan.full) - 20} 件")
        return "\n".join(lines) + "\n"
    lines += ["", "| 流す比較 | 理由 |", "|---|---|"]
    lines += [f"| {shown(name)} | {limited(why, 8)} |" for name, why in sorted(plan.comparisons.items())]
    lines += ["", f"- 流さない比較: {limited(sorted(known - plan.comparisons.keys()), 100) or 'なし'}",
              "- 変えたファイルを使うのに、Mac で流さない比較(見落としうる所):"]
    lines += [f"  - {shown(name)}: {limited(missing, 100)}" for name, missing in plan.unmatched_uses[:100]] or ["  - なし"]
    if len(plan.unmatched_uses) > 100:
        lines.append(f"  - ほか {len(plan.unmatched_uses) - 100} 件")
    return "\n".join(lines) + "\n"


def append(path, text):
    if path:
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(text)


def run_plan(root, args, environment):
    in_actions = bool(environment.get("GITHUB_ACTIONS"))
    if in_actions and (args.base or args.head or args.table):
        raise ValueError("--base・--head・--table は、GitHub Actions では使えません")
    if bool(args.base) != bool(args.head) or (args.table and not args.base):
        raise ValueError("--base と --head は、2 つとも渡してください(--table も、その 2 つと使います)")
    document = read_json(Path(root) / NATIVE)
    head = args.head or git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    try:
        if args.base:
            revisions = [git(root, "rev-parse", "--verify", f"{item}^{{commit}}").decode("ascii").strip() for item in (args.base, args.head)]
            head = revisions[1]
            plan = decide(root, *revisions, table=read_json(args.table) if args.table else None)
            if args.table is None:
                document = json.loads(git(root, "show", f"{head}:{NATIVE}"), object_pairs_hook=no_duplicates)
        else:
            plan = decide_in_actions(root, environment)
    except Exception as error:  # どんな失敗でも、流す物を減らさない。
        plan = Plan("", [f"計画の途中で失敗した: {type(error).__name__}: {str(error)[:300]}"])
    outputs = outputs_for(plan, document)
    summary = plan_summary(plan, outputs, document, head)
    append(environment.get("GITHUB_OUTPUT"), "".join(
        f"{name}={json.dumps(value, ensure_ascii=True) if name != 'base' else value}\n" for name, value in outputs.items()))
    append(environment.get("GITHUB_STEP_SUMMARY"), summary)
    print(summary)
    print("operations:", json.dumps(outputs["operations"]))
    print("jobs:", json.dumps(outputs["jobs"]))
    return 0


# ---- 判定 ----

def judge(document, needs, event):
    """計画と結果を照らす。(問題の一覧, 表の行) を返す。"""
    import mac_scope_form as form
    from mac_scope_deps import mac_operations
    problems = []
    rows = []
    policy = needs.get(form.POLICY) if isinstance(needs, dict) else None
    outputs = policy.get("outputs") if isinstance(policy, dict) else None
    known = mac_operations(document)
    conditional = scoped_jobs(document)
    try:
        operations, jobs = (json.loads(outputs[name]) for name in ("operations", "jobs"))
        if any(not isinstance(value, list) or any(not isinstance(item, str) for item in value) or len(set(value)) != len(value)
               for value in (operations, jobs)):
            raise ValueError("名前の一覧ではありません")
        if set(operations) - known or set(jobs) - conditional.keys():
            raise ValueError(f"知らない名前があります: {sorted(set(operations) - known | set(jobs) - conditional.keys())}")
        if not isinstance(outputs["base"], str):
            raise ValueError("比べた main の SHA がありません")
    except (KeyError, TypeError, ValueError) as error:
        return [f"policy の計画を読めません: {type(error).__name__}: {error}"], rows
    if set(jobs) != set(jobs_for(document, operations)):
        problems.append("計画のジョブの一覧が、操作から計算した一覧と違います")
    if event != "pull_request" and set(operations) != known:
        problems.append(f"pull_request でない({event or '不明'})のに、計画が全部ではありません")
    expected = set(document["jobs"]) - {form.RESULT}
    if set(needs) != expected:
        problems.append(f"照らすジョブの一覧が native.yml と違います: {sorted(set(needs) ^ expected)}")
    # 操作の数え落としで、流すはずのジョブを「選ばなかった」と読まないため。
    problems += [f"{name}: `if` のあるジョブに、比較の操作が 1 つもありません" for name, own in conditional.items()
                 if not own and name not in (form.MAC_TOOLS, form.DISTRIBUTION)]
    for name in document["jobs"]:
        if name == form.RESULT:
            continue
        item = needs.get(name)
        result = item.get("result") if isinstance(item, dict) else None
        planned = name not in conditional or name in jobs
        if planned and result == "success":
            good, word = True, "流した"
        elif planned:
            good, word = False, {"failure": "失敗した", "cancelled": "止められた", "skipped": "前の失敗で飛ばされた"}.get(result, "計画と違う")
        else:
            good, word = (True, "選ばなかった") if result == "skipped" else (False, "計画と違う")
        rows.append((name, "", str(result), word, good))
        if not good:
            problems.append(f"{name}: {word}(結果 {result})")
        # まとめたジョブは、ジョブが success でも、中の手順が飛んでいることがある。
        own = conditional.get(name, [])
        if "outputs" not in document["jobs"][name] or name == form.POLICY or not isinstance(item, dict):
            continue
        outcomes = item.get("outputs")
        outcomes = outcomes if isinstance(outcomes, dict) else {}
        if not planned:
            if outcomes:
                problems.append(f"{name}: 流さないジョブに、中の検査の結果があります")
            continue
        if set(outcomes) != set(own):
            problems.append(f"{name}: 中の検査の結果の一覧が native.yml と違います: {sorted(set(outcomes) ^ set(own))}")
        for operation in own:
            outcome = outcomes.get(operation)
            wanted = "success" if operation in operations else "skipped"
            good = outcome == wanted
            word = ("流した" if wanted == "success" else "選ばなかった") if good else (
                {"failure": "失敗した", "cancelled": "止められた", "skipped": "前の失敗で飛ばされた"}.get(outcome, "計画と違う")
                if wanted == "success" else "計画と違う")
            rows.append((name, operation, str(outcome), word, good))
            if not good:
                problems.append(f"{name} の {operation}: {word}(結果 {outcome})")
    return problems, rows


def run_judge(root, environment):
    try:
        needs = json.loads(environment["RESULTS"], object_pairs_hook=no_duplicates)
        problems, rows = judge(read_json(Path(root) / NATIVE), needs, environment.get("GITHUB_EVENT_NAME"))
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as error:
        problems, rows = [f"結果を読めません: {type(error).__name__}: {error}"], []
    lines = ["## Native の判定", "", f"- 結果: **{'不合格' if problems else '合格'}**", *(f"  - {shown(problem)}" for problem in problems),
             "", "| ジョブ | 中の検査 | 結果 | 判定 |", "|---|---|---|---|",
             *(f"| {shown(name)} | {shown(operation)} | {shown(result)} | {'' if good else '**不合格** '}{word} |"
               for name, operation, result, word, good in rows)]
    append(environment.get("GITHUB_STEP_SUMMARY"), "\n".join(lines) + "\n")
    for name, operation, result, word, good in rows:
        print(f"{'合格' if good else '不合格'}: {name}{' の ' + operation if operation else ''}: {word}({result})")
    for problem in problems:
        print("ERROR: " + problem, file=sys.stderr)
    print("判定: " + ("不合格" if problems else "合格"))
    return 1 if problems else 0


# ---- 表とコードの照らし ----

def entry_files(roots):
    """比較の入口: 比較器と自己検査・検査専用の入口・結合テスト。"""
    return {name for name in roots if re.fullmatch(r"native/ci/(check|test)_\w+\.py|native/crates/cli/(examples|tests)/\w+\.rs", name)}


def rendered(table):
    """表の書き方。1 行に 1 つの行を置く。"""
    def block(items):
        return ",\n".join(f"    {json.dumps(key, ensure_ascii=False)}: {json.dumps(value, ensure_ascii=False)}" for key, value in items)
    return ('{\n  "rows": {\n' + block(table["rows"].items()) + '\n  },\n  "exceptions": {\n' + block(table["exceptions"].items())
            + "\n  }\n}\n")


def check_table(tree, table, dependencies):
    """表と、コードから読んだ依存を照らす。(問題の一覧, 行 → あるべき not_run) を返す。"""
    comparisons = set(dependencies.uses)
    problems = [*dependencies.problems, *table_problems(table, comparisons)]
    if table_problems(table):
        return problems, {}
    rows = table["rows"]
    files = sorted(name for name in tree.files if not outside_table(name))
    owners = {name: row_for(rows, name) for name in files}
    problems += [f"{name}: 表に当たる行がありません" for name, prefix in owners.items() if prefix is None]
    problems += [f"{prefix}: どの追跡ファイルにも当たらない行です" for prefix in rows.keys() - set(owners.values())]
    listed = {name for row in rows.values() if row != "all" for name in row["run"]}
    problems += [f"{name}: どの行の run にもありません" for name in sorted(comparisons - listed)]
    exceptions = table["exceptions"]
    problems += [f"exceptions の {name}: 追跡ファイルにありません" for name in exceptions if name not in tree.files]
    users = dependencies.users()
    for comparison, roots in sorted(dependencies.roots.items()):
        for name in sorted(entry_files(roots)):
            prefix = owners.get(name)
            if prefix is not None and rows[prefix] != "all" and comparison not in rows[prefix]["run"]:
                problems.append(f"{prefix}: 比較 {comparison} の入口 {name} の行なのに、run に {comparison} がありません")
    problems += [f"{name}: build.py か check_workflow.py が読み込むので、行を空にできません" for name in sorted(tree.loaded)
                 if owners.get(name) is not None and rows[owners[name]] != "all" and not rows[owners[name]]["run"]]
    used = collections.defaultdict(set)
    for name, prefix in owners.items():
        if prefix is None or rows[prefix] == "all" or name in exceptions:
            continue
        using = users.get(name, set())
        used[prefix] |= using
        if using and not rows[prefix]["run"]:
            problems.append(f"{name}: 比較が使うファイルなのに、流す比較が空です: {'・'.join(sorted(using))}")
        elif using and not using & set(rows[prefix]["run"]):
            problems.append(f"{name}: このファイルを使う比較({'・'.join(sorted(using))})が、行 {prefix} の run に 1 つもありません。"
                            "もっと長い頭の行を作り、使う比較から代表を選んでください")
    wanted = {}
    for prefix, row in rows.items():
        if row == "all":
            continue
        unused = sorted(set(row["run"]) - used[prefix])
        if unused:
            problems.append(f"{prefix}: run の {'・'.join(unused)} は、この行のどのファイルも使っていません")
        wanted[prefix] = sorted(used[prefix] - set(row["run"]))
        if sorted(row.get("not_run", [])) != wanted[prefix]:
            missing = sorted(set(wanted[prefix]) - set(row.get("not_run", [])))
            extra = sorted(set(row.get("not_run", [])) - set(wanted[prefix]))
            problems.append(f"{prefix}: not_run が、コードから読んだ一覧と違います(足りない: {'・'.join(missing) or 'なし'} / "
                            f"余分: {'・'.join(extra) or 'なし'})。流す比較に足すかを決めてから、mac_scope.py check --write で直せます")
    return problems, wanted


def run_check(root, write):
    from mac_scope_deps import Dependencies, Tree
    path = Path(root) / TABLE
    table = read_json(path)
    tree = Tree.from_worktree(root)
    dependencies = Dependencies(tree)
    problems, wanted = check_table(tree, table, dependencies)
    if write and wanted:
        for prefix, names in wanted.items():
            table["rows"][prefix] = {"run": table["rows"][prefix]["run"], **({"not_run": names} if names else {})}
        path.write_text(rendered(table), encoding="utf-8")
        problems, _ = check_table(tree, table, dependencies)
    for problem in problems:
        print("ERROR: " + problem, file=sys.stderr)
    if not problems:
        print(f"Mac の比較の表: 合格(比較 {len(dependencies.uses)} 個・行 {len(table['rows'])} 個)")
    return 1 if problems else 0


def run_restore(root):
    import mac_scope_form as form
    path = Path(root) / NATIVE
    document = read_json(path)
    full = form.remove_scope(document)
    if not form.exact(document, full):
        raise ValueError("native.yml が決めた形ではないので、戻せません。先に check_workflow.py --write-bundles で直してください")
    write_json(path, full)
    print("native.yml を、選ぶ仕組みの無い形へ戻しました")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT)
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("--base", help="手元の確かめ用: 比べる元の commit")
    plan.add_argument("--head", help="手元の確かめ用: 比べる先の commit")
    plan.add_argument("--table", type=Path, help="手元の確かめ用: この表を、両方の版の表として使う")
    commands.add_parser("judge")
    commands.add_parser("check").add_argument("--write", action="store_true", help="not_run の一覧を書き直す")
    commands.add_parser("restore")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            return run_plan(args.root, args, os.environ)
        if args.command == "judge":
            return run_judge(args.root, os.environ)
        if args.command == "check":
            return run_check(args.root, args.write)
        return run_restore(args.root)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        print(f"ERROR: {type(error).__name__}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
