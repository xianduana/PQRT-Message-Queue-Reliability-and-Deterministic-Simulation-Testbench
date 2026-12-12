"""在独立的 PQRT 会话里串行执行可编辑的步骤和断言。"""

from copy import deepcopy
import os
import signal

from queue_process import encoded_text, uint64
from session import FAULTS, UNCERTAIN_CODES, Session


MAX_STEPS = 32
TEXT_LIMIT = 1024
HOOKS = {key: label for key, label in FAULTS.items() if key != "after_response"}
ACTIONS = {
    "start": ("启动队列", ["STARTED"]),
    "submit": ("提交任务", ["CREATED", "DUPLICATE", "CONFLICT", "NO_RESPONSE"]),
    "claim": ("领取任务", ["CLAIMED", "NO_READY_TASK", "NO_RESPONSE"]),
    "complete": ("完成任务", ["COMPLETED", "DUPLICATE", "STALE_LEASE", "CONFLICT", "NOT_FOUND", "NO_RESPONSE"]),
    "advance": ("推进逻辑时间", ["TIME_ADVANCED"]),
    "query": ("查询任务", ["FOUND", "NOT_FOUND", "FOUND_OR_NOT_FOUND"]),
    "terminate": ("强制结束队列", ["TERMINATED"]),
    "restart": ("使用原日志重启", ["STARTED"]),
}


def step(action, code=None, expect=None, **params):
    return {
        "action": action, "params": params,
        "expect": {"code": code or ACTIONS[action][1][0], **(expect or {})},
    }


def submit(task_id, code="CREATED"):
    expect = {"taskId": task_id} if code in {"CREATED", "DUPLICATE"} else {}
    return step("submit", code, expect, taskId=task_id, payload="payload")


def claim(worker="worker-a", duration="10", **expect):
    return step("claim", expect=expect, worker=worker, duration=duration)


def complete(task_id, generation="1", result="done", code="COMPLETED"):
    return step("complete", code, taskId=task_id, generation=generation, result=result)


def query(task_id, state, code="FOUND", **expect):
    return step("query", code, {"state": state, **expect} if state else {}, taskId=task_id)


def presets():
    """将 CLI 的九个场景展开成可编辑的步骤，保留各自的恢复判据。"""
    def preset(key, title, *steps):
        return {"id": key, "title": title, "steps": steps}

    cases = [
        preset("functional_contract", "提交与完成幂等",
               step("start"), submit("task-a"), submit("task-a", "DUPLICATE"),
               claim(taskId="task-a", generation="1"), complete("task-a"),
               complete("task-a", code="DUPLICATE"), query("task-a", "DONE", result="done")),
        preset("lease_expiry_and_fencing", "租约到期与旧代次拒绝",
               step("start"), submit("task-b"), claim(duration="2", taskId="task-b", generation="1"),
               step("advance", expect={"now": "2"}, delta="2"),
               complete("task-b", result="old", code="STALE_LEASE"),
               claim("worker-b", "5", taskId="task-b", generation="2"),
               complete("task-b", result="old", code="STALE_LEASE"),
               complete("task-b", "2", "new"), query("task-b", "DONE", result="new")),
        preset("restart_invalidates_lease", "重启使未完成租约失效",
               step("start"), submit("task-c"), claim(taskId="task-c", generation="1"), step("restart"),
               query("task-c", "READY", generation="1"), claim("worker-b", taskId="task-c", generation="2")),
    ]
    for hook, label in HOOKS.items():
        task_id = "fault-task"
        if hook in {"before_append", "mid_append"}:
            recovery = query(task_id, None, "NOT_FOUND")
        else:
            code = "FOUND_OR_NOT_FOUND" if hook == "after_append_before_sync" else "FOUND"
            recovery = query(task_id, "READY", code, payload="payload", generation="0")
        cases.append(preset(f"crash_{hook}", f"提交崩溃 · {label}",
                            step("start", hook=hook, crashOn="SUBMIT"), submit(task_id, "NO_RESPONSE"),
                            step("restart"), recovery))
    cases.extend([
        preset("crash_after_response", "提交崩溃 · 成功响应后",
               step("start"), submit("response-task"), step("terminate"), step("restart"),
               query("response-task", "READY", payload="payload", generation="0")),
        preset("complete_recovered_after_sync", "完成崩溃 · 同步后恢复结果",
               step("start", hook="after_sync_before_response", crashOn="COMPLETE"),
               submit("complete-task"), claim(taskId="complete-task", generation="1"),
               complete("complete-task", code="NO_RESPONSE"), step("restart"),
               query("complete-task", "DONE", result="done", generation="1")),
    ])
    return cases


def catalog():
    return {"presets": presets(), "actions": ACTIONS, "hooks": HOOKS, "maxSteps": MAX_STEPS}


def validate_plan(title, steps):
    """在创建会话前校验所有节点，规范化整数并过滤无关字段。"""
    encoded_text(title, "路线名称", 160, required=True)
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise ValueError(f"路线需要 1 到 {MAX_STEPS} 个节点")
    plan = []
    for index, node in enumerate(steps):
        try:
            clean = validate_step(node)
            if (clean["action"] == "start") != (index == 0):
                raise ValueError("第一步须为启动队列，后续可使用重启")
        except ValueError as error:
            raise ValueError(f"第 {index + 1} 步：{error}") from error
        plan.append(clean)
    return title, plan


def validate_step(node):
    if not isinstance(node, dict):
        raise ValueError("节点必须是对象")
    action, params, expect = node.get("action"), node.get("params"), node.get("expect")
    if not isinstance(action, str) or action not in ACTIONS:
        raise ValueError("未知操作")
    if not isinstance(params, dict) or not isinstance(expect, dict):
        raise ValueError("节点需要操作参数和预期响应")
    code = expect.get("code")
    if code not in ACTIONS[action][1]:
        raise ValueError("这个操作不支持该预期响应")

    clean, checks = {}, {"code": code}
    if action in {"start", "restart"} and params.get("hook"):
        hook, target = params.get("hook"), params.get("crashOn")
        if not isinstance(hook, str) or hook not in HOOKS or target not in ("SUBMIT", "CLAIM", "COMPLETE"):
            raise ValueError("请选择故障窗口及触发操作")
        clean.update(hook=hook, crashOn=target)
    for name, actions in {"taskId": ("submit", "complete", "query"), "worker": ("claim",)}.items():
        if action in actions:
            encoded_text(params.get(name), name, 128, required=True)
            clean[name] = params[name]
    for name, operation in (("payload", "submit"), ("result", "complete")):
        if action == operation:
            encoded_text(params.get(name), name, TEXT_LIMIT)
            clean[name] = params[name]
    for name, operation in (("duration", "claim"), ("delta", "advance"), ("generation", "complete")):
        if action == operation:
            value = params.get(name)
            clean[name] = value if name == "generation" and value == "latest" else uint64(
                value, name, positive=name == "duration")

    if code in ("FOUND", "FOUND_OR_NOT_FOUND"):
        if "state" in expect:
            if expect["state"] not in ("READY", "LEASED", "DONE"):
                raise ValueError("预期状态无效")
            checks["state"] = expect["state"]
        for name in ("payload", "result"):
            if name in expect:
                encoded_text(expect[name], name, TEXT_LIMIT)
                checks[name] = expect[name]
    expects_task_id = code == "CLAIMED" or (action == "submit" and code in ("CREATED", "DUPLICATE"))
    if expects_task_id and "taskId" in expect:
        encoded_text(expect["taskId"], "预期任务 ID", 128, required=True)
        checks["taskId"] = expect["taskId"]
    if code in ("CLAIMED", "FOUND", "FOUND_OR_NOT_FOUND") and "generation" in expect:
        checks["generation"] = uint64(expect["generation"], "预期代次")
    if code == "TIME_ADVANCED" and "now" in expect:
        checks["now"] = uint64(expect["now"], "预期逻辑时间")
    return step(action, code, checks, **clean)


class PipelineSession(Session):
    """复用手动会话的命令、查询和进程事件，为流水线增加启停动作。"""

    def _query(self, task_id):
        """把实际查询快照附到对应事件，便于回放节点内部的状态变化。"""
        start = len(self.trace)
        result = super()._query(task_id)
        if result["code"] in {"FOUND", "NOT_FOUND"}:
            event = next(event for event in self.trace[start:] if event["kind"] == "query")
            event["observation"] = deepcopy(self.observations[task_id])
        return result

    def execute(self, action, params):
        self._observe_exit()
        if action in {"start", "restart"}:
            if action == "restart":
                self._event("process", "使用原日志重启并查询")
                self.close()
            response = self._start(hook=params.get("hook"), crash_on=params.get("crashOn", "SUBMIT"))
            if self.process_state == "running":
                return {"code": "STARTED", "source": "bridge", "raw": response["raw"]}
            return response
        if self.process_state != "running":
            raise ValueError("队列未运行。下一条指令前需要添加重启节点。")
        if action == "terminate":
            self._event("process", "流水线请求强制终止")
            exit_code = self.close(kill=True)
            expected = 1 if os.name == "nt" else -signal.SIGKILL
            return {"code": "TERMINATED" if exit_code == expected else "UNEXPECTED_EXIT", "source": "bridge"}
        if action == "complete" and params.get("generation") == "latest":
            lease = next((lease for lease in reversed(self.leases) if lease["id"] == params["taskId"]), None)
            if lease is None:
                raise ValueError("当前运行尚未领取此任务，无法引用最近代次。")
            params = {**params, "generation": lease["generation"]}
        return self._business(action, params)


def compare(expect, response, session):
    """根据实际协议字段与进程证据给出判定，并保留逐项差异。"""
    code = response["code"]
    task = response.get("task", {})
    actual = {"code": code, "exitCode": session.exit_code}
    if "now" in response:
        actual["now"] = response["now"]
    if "id" in task:
        actual["taskId"] = task["id"]
    elif "taskId" in response:
        actual["taskId"] = response["taskId"]
    actual.update({name: task[name] for name in ("state", "generation", "payload", "result") if name in task})
    matched_exit = code == "NO_RESPONSE" and expect["code"] == code and session.exit_code == 86
    if (code in UNCERTAIN_CODES and not matched_exit) or code in {"START_ERROR", "UNEXPECTED_EXIT"}:
        return "INCONCLUSIVE", actual, "缺少可靠的响应或预期的进程退出证据"
    if code == "PRECONDITION":
        return "FAIL", actual, response["detail"]
    if code not in {"TERMINATED", "NO_RESPONSE"} and session.process_state != "running":
        return "INCONCLUSIVE", actual, "队列进程不可用，无法确认本步骤的完整结果"
    if expect["code"] == "FOUND_OR_NOT_FOUND":
        if code == "NOT_FOUND":
            return "PASS", actual, ""
        expected = {**expect, "code": "FOUND"}
    else:
        expected = expect
    differences = [name for name, value in expected.items() if actual.get(name) != value]
    return ("FAIL", actual, "字段不一致：" + "、".join(differences)) if differences else ("PASS", actual, "")


class PipelineRun:
    def __init__(self, session_args, title, steps):
        executable, artifacts, timeout = session_args
        self.session = PipelineSession(executable, artifacts / "pipeline", timeout)
        self.title, self.steps = title, steps
        self.results = []
        self.status = "PENDING"
        self.tracked_tasks = {}

    def stop(self):
        if self.status in {"PENDING", "RUNNING"}:
            self.status = "STOPPED"
        self.session.close()

    def execute_next(self, index):
        if self.status not in {"PENDING", "RUNNING"} or index != len(self.results):
            raise ValueError("此步骤已执行或运行已结束，请刷新流水线")
        session = self.session
        node = self.steps[index]
        action, params = node["action"], node["params"]
        if "taskId" in params:
            self.tracked_tasks[params["taskId"]] = None
        trace_start = len(session.trace)
        previous_board = self.results[-1]["board"] if self.results else []
        try:
            response = session.execute(action, params)
        except ValueError as error:
            response = {"code": "PRECONDITION", "source": "bridge", "detail": str(error)}
        session._observe_exit()
        if response["code"] == "CLAIMED":
            self.tracked_tasks[response["task"]["id"]] = None
        board = deepcopy([session.observations[task_id] for task_id in self.tracked_tasks
                          if task_id in session.observations])
        previous = {item["taskId"]: item for item in previous_board}
        changed = [item["taskId"] for item in board if item != previous.get(item["taskId"])]
        verdict, actual, reason = compare(node["expect"], response, session)
        self.results.append({
            "verdict": verdict, "actual": actual, "reason": reason, "response": response,
            "board": board, "changed": changed,
            "focus": params.get("taskId", session.task_id), "clock": session.clock,
            "processState": session.process_state, "trace": session.trace[trace_start:],
        })
        self.status = verdict
        if verdict == "PASS" and len(self.results) < len(self.steps):
            self.status = "RUNNING"
        else:
            session.close()

    def snapshot(self):
        return {
            "id": self.session.id, "title": self.title, "steps": self.steps,
            "results": self.results, "status": self.status,
        }
