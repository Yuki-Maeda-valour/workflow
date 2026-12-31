"""native.yml の「全部の形」と「選ぶ形」を、機械的に書き換える(#630)。

- 全部の形: check_workflow.py の決まりを当てる形。どのジョブにも、流すかどうかの `if` が無い。
- 選ぶ形: 実際に native.yml に置く形。Mac の比較に `if` が付き、最後に判定のジョブ native-result がある。

`remove_scope` は、`add_scope` が作る字面だけを外す。check_workflow.py は `add_scope(remove_scope(文書))` が元の文書と同じことを
確かめるので、別の字面は残って不合格になる。check_workflow.py は import しない(要る値は、文書の中から読む)。
"""

import json
import re


POLICY = "policy"
RESULT = "native-result"
MAC_TOOLS = "mac-tools"
DISTRIBUTION = "distribution"
MAC_SUFFIX = "-mac"
PLAN_ID = "scope"
PLAN_COMMAND = "python3 -B native/ci/mac_scope.py plan"
JUDGE_COMMAND = "python3 -B native/ci/mac_scope.py judge"
PLAN_STEP = {"name": "Mac で流す比較を決める", "id": PLAN_ID, "run": PLAN_COMMAND}
OUTPUTS = {name: f"${{{{ steps.{PLAN_ID}.outputs.{name} }}}}" for name in ("operations", "jobs", "base")}
ALWAYS = "${{ always() }}"
RESULT_MINUTES = 10
BUNDLE_CONDITION = "${{ !cancelled() }}"
OPERATION = re.compile(r"python3 -B native/ci/build\.py ([a-z0-9-]+)(?: |$)")
TOOLS_PATTERN = "mac-tools-"


def job_condition(name):
    return f"${{{{ contains(fromJSON(needs.{POLICY}.outputs.jobs), '{name}') }}}}"


def step_condition(operation):
    return f"${{{{ !cancelled() && contains(fromJSON(needs.{POLICY}.outputs.operations), '{operation}') }}}}"


def step_output(operation):
    return f"${{{{ steps.{operation}.outcome }}}}"


def copied(value):
    return json.loads(json.dumps(value))


def step_operation(step):
    match = OPERATION.match(str(step.get("run", ""))) if isinstance(step, dict) else None
    return match[1] if match else None


def job_steps(job):
    steps = job.get("steps") if isinstance(job, dict) else None
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def rows_of(job):
    try:
        rows = job["strategy"]["matrix"]["include"]
    except (KeyError, TypeError):
        return None
    return rows if isinstance(rows, list) and all(isinstance(row, dict) for row in rows) else None


def is_mac(row):
    return str(row.get("platform", "")).startswith("macos-")


def receives_tools(job):
    """Intel Mac の道具を受け取る手順を持つか。Mac の行が無いジョブの needs を、全部の形へ戻すときの目印。"""
    return any(str(step.get("uses", "")).startswith("actions/download-artifact@") and isinstance(step.get("with"), dict)
               and str(step["with"].get("pattern", "")).startswith(TOOLS_PATTERN) for step in job_steps(job))


def bundled(job):
    """1 台で順に流す、まとめたジョブの検査の手順(全部の形)。"""
    return [step for step in job_steps(job) if step.get("if") == BUNDLE_CONDITION and step_operation(step)]


def needs_list(job):
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def needs_value(needs):
    return needs[0] if len(needs) == 1 else needs


def result_job(names, checkout):
    """判定のジョブ。前のジョブが失敗しても、飛ばされても、止められても必ず動く。"""
    return {
        "needs": list(names),
        "if": ALWAYS,
        "runs-on": "ubuntu-24.04",
        "timeout-minutes": RESULT_MINUTES,
        "steps": [
            *checkout,
            {"name": "計画と、全部のジョブの結果を照らす", "env": {"RESULTS": "${{ toJSON(needs) }}"}, "run": JUDGE_COMMAND},
        ],
    }


def conditional(name, job):
    """全部の形のジョブに、流すかどうかの `if` を付けるか。混ざった比較のジョブは、分けた後の Mac の側だけに付く。"""
    rows = rows_of(job)
    return name in (MAC_TOOLS, DISTRIBUTION) or bool(bundled(job)) or bool(rows and all(is_mac(row) for row in rows))


def with_condition(name, job):
    needs = needs_list(job)
    result = {"needs": needs_value(needs if POLICY in needs else [POLICY, *needs]), "if": job_condition(name)}
    result.update({key: value for key, value in job.items() if key != "needs"})
    steps = bundled(job)
    if steps:
        operations = [step_operation(step) for step in steps]
        result["outputs"] = {operation: step_output(operation) for operation in operations}
        result["steps"] = [{"name": step.get("name"), "id": step_operation(step), "if": step_condition(step_operation(step)),
                            **{key: value for key, value in step.items() if key not in ("name", "if")}}
                           if any(step is item for item in steps) else step for step in job["steps"]]
    return result


def add_scope(document):
    """全部の形から、選ぶ形を作る。形の誤りは直さず、そのまま残す(check_workflow.py が止める)。

    判定のジョブが残っている文書は、全部の形ではないので受け付けない(決めた形なら remove_scope が外している)。"""
    document = copied(document)
    jobs = document.get("jobs") if isinstance(document, dict) else None
    if isinstance(jobs, dict) and RESULT in jobs:
        raise ValueError(f"{RESULT}: 判定のジョブが、決めた 1 つの形ではありません")
    if not isinstance(jobs, dict) or not isinstance(jobs.get(POLICY), dict):
        return document
    result = {}
    for name, job in jobs.items():
        if not isinstance(job, dict):
            result[name] = job
            continue
        rows = rows_of(job)
        # build・quality・build-probe は、Mac でも毎回流すので分けない。
        compared = [operation for operation in map(step_operation, job_steps(job)) if operation == name]
        if name == POLICY:
            steps = job.get("steps")
            result[name] = {**{key: value for key, value in job.items() if key != "steps"}, "outputs": dict(OUTPUTS),
                            "steps": [*(steps if isinstance(steps, list) else []), dict(PLAN_STEP)]}
        elif conditional(name, job):
            result[name] = with_condition(name, job)
        elif rows and compared and name not in ("build-probe", "quality") and not all(is_mac(row) for row in rows):
            linux = copied(job)
            linux["strategy"]["matrix"]["include"] = [row for row in rows if not is_mac(row)]
            if receives_tools(job):
                linux["needs"] = needs_value([item for item in needs_list(job) if item != MAC_TOOLS])
            result[name] = linux
            if any(is_mac(row) for row in rows):
                mac = copied(job)
                mac["strategy"]["matrix"]["include"] = [row for row in rows if is_mac(row)]
                result[name + MAC_SUFFIX] = with_condition(name + MAC_SUFFIX, mac)
        else:
            result[name] = job
    distribution = result.get(DISTRIBUTION)
    if isinstance(distribution, dict) and isinstance(distribution.get("needs"), list):
        needs = []
        for name in distribution["needs"]:
            needs.append(name)
            if isinstance(name, str) and name + MAC_SUFFIX in result and name not in needs[:-1]:
                needs.append(name + MAC_SUFFIX)
        distribution["needs"] = needs
    checkout = job_steps(jobs[POLICY])[:2]
    result[RESULT] = result_job(result, checkout)
    return {**document, "jobs": result}


def remove_scope(document):
    """選ぶ形から、全部の形へ戻す。add_scope が作る字面だけを外し、ほかは残す。"""
    document = copied(document)
    jobs = document.get("jobs") if isinstance(document, dict) else None
    if not isinstance(jobs, dict):
        return document
    policy = jobs.get(POLICY)
    if isinstance(policy, dict):
        if policy.get("outputs") == OUTPUTS:
            del policy["outputs"]
        if isinstance(policy.get("steps"), list) and policy["steps"] and policy["steps"][-1] == PLAN_STEP:
            policy["steps"].pop()
    # 判定のジョブは、決めた形の物だけを外す。needs の一覧が古いだけの物は、作り直せるように外す。
    judge = jobs.get(RESULT)
    if isinstance(judge, dict) and isinstance(judge.get("needs"), list) \
            and judge == result_job(judge["needs"], job_steps(judge)[:2]):
        del jobs[RESULT]
    for name, job in list(jobs.items()):
        if not isinstance(job, dict):
            continue
        if job.get("if") == job_condition(name):
            del job["if"]
            needs = needs_list(job)
            if needs[:1] == [POLICY] and len(needs) > 1:
                job["needs"] = needs_value(needs[1:])
            steps = [step for step in job_steps(job) if step_operation(step) and step.get("id") == step_operation(step)
                     and step.get("if") == step_condition(step_operation(step))]
            for step in steps:
                del step["id"]
                step["if"] = BUNDLE_CONDITION
            if steps and job.get("outputs") == {step_operation(step): step_output(step_operation(step)) for step in steps}:
                del job["outputs"]
    for name in [name for name in jobs if name.endswith(MAC_SUFFIX)]:
        origin = jobs.get(name.removesuffix(MAC_SUFFIX))
        job = jobs[name]
        ours, theirs = rows_of(origin), rows_of(job)
        if not ours or not theirs or not all(is_mac(row) for row in theirs) or any(is_mac(row) for row in ours):
            continue
        merged = copied(origin)
        merged["strategy"]["matrix"]["include"] = [*ours, *theirs]
        if receives_tools(origin):
            merged["needs"] = job.get("needs")
        # 分けた 2 つが、機種の行のほかで違えば、1 つのジョブには戻せない。
        expected = copied(job)
        expected["strategy"]["matrix"]["include"] = merged["strategy"]["matrix"]["include"]
        if json.dumps(expected, sort_keys=True) == json.dumps(merged, sort_keys=True):
            jobs[name.removesuffix(MAC_SUFFIX)] = merged
            del jobs[name]
    for name, job in jobs.items():
        rows = rows_of(job) if isinstance(job, dict) else None
        if rows and not any(is_mac(row) for row in rows) and receives_tools(job) and isinstance(job.get("needs"), str) \
                and job["needs"] != MAC_TOOLS:
            job["needs"] = [job["needs"], MAC_TOOLS]
    distribution = jobs.get(DISTRIBUTION)
    if isinstance(distribution, dict) and isinstance(distribution.get("needs"), list):
        distribution["needs"] = [name for name in distribution["needs"]
                                 if not (isinstance(name, str) and name.endswith(MAC_SUFFIX) and name not in jobs
                                         and name.removesuffix(MAC_SUFFIX) in jobs)]
    return document


def exact(document, full):
    """document が、全部の形 full から作った選ぶ形と同じか。full に選ぶための字面が残っていれば、形が崩れている。"""
    same = json.dumps(add_scope(full), sort_keys=True) == json.dumps(document, sort_keys=True)
    return same and f"needs.{POLICY}.outputs." not in json.dumps(full)
