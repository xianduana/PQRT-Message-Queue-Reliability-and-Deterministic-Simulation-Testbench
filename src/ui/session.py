"""维护演示会话、可执行动作、查询快照和预设判定。"""

import os
from pathlib import Path
import signal
from uuid import uuid4

from queue_process import QueueError, QueueProcess, encoded_text, uint64


FAULTS = {
    "before_append": "写入前",
    "mid_append": "写到一半",
    "after_append_before_sync": "写完但未同步",
    "after_sync_before_response": "同步后、响应前",
    "after_response": "收到成功响应后",
}
SCENARIOS = {"free", "lease", "fault"}
LEASE_STEPS = [
    ("submit", "提交任务 · 预期 Ready / 代次 0"),
    ("claim", "首次领取 · 预期 Leased / 代次 1"),
    ("advance_deadline", "推进到截止时间 · 预期 Ready / 代次 1"),
    ("claim", "重新领取 · 预期 Leased / 代次 2"),
    ("complete", "用旧代次完成 · 预期 STALE_LEASE"),
    ("complete", "用新代次完成 · 预期 Done"),
]
FREE_OPERATIONS = {"submit", "claim", "advance", "advance_deadline", "complete", "query", "restart", "refresh_board"}
UNCERTAIN_CODES = {"OUTCOME_UNKNOWN", "NO_RESPONSE", "TIMEOUT", "PROTOCOL_ERROR"}


class Session:
    def __init__(self, executable: Path, artifacts: Path, timeout: float, scenario="free", window=None):
        if not isinstance(scenario, str) or scenario not in SCENARIOS:
            raise ValueError("请选择有效的演示场景")
        if scenario == "fault" and (not isinstance(window, str) or window not in FAULTS):
            raise ValueError("请选择有效的故障窗口")
        self.id = uuid4().hex
        self.executable = executable
        self.log = artifacts / self.id / "queue.log"
        self.timeout = timeout
        self.scenario = scenario
        self.window = window if scenario == "fault" else None
        self.process = None
        self.process_state = "idle"
        self.exit_code = None
        self.clock = None
        self.task_id = {"free": "task-01", "lease": "lease-demo", "fault": "fault-demo"}[scenario]
        self.observations = {}
        self.leases = []
        self.trace = []
        self.checks = []
        self.last_result = None
        self.lease_step = 0
        self.lease_failed = False
        self.fault_stage = "armed"
        self.fault_attempt = None
        self.fault_triggered = False
        self.fault_recovered = False

    @property
    def observation(self):
        return self.observations.get(self.task_id)

    def _event(self, kind, title, detail="", task_id=None):
        event = {"seq": len(self.trace) + 1, "kind": kind, "title": title, "detail": detail}
        if task_id is not None:
            event["taskId"] = task_id
        self.trace.append(event)
        return event

    def _check(self, title, expected, actual, passed):
        verdict = "INCONCLUSIVE" if passed is None else "PASS" if passed else "FAIL"
        self.checks.append({"title": title, "expected": expected, "actual": actual, "verdict": verdict})
        self._event("check", f"{title} · {verdict}", f"期望 {expected}\n实际 {actual}", self.task_id)

    def _invalidate_observations(self):
        for observation in self.observations.values():
            observation["fresh"] = False

    def _board(self):
        return [item for item in self.observations.values() if item["task"] or item.get("pending")]

    def _record_exit(self, code, detail):
        if self.exit_code != code or self.process_state != "exited":
            self._event("exit", f"队列进程退出 · {code}", detail)["exitCode"] = code
        self.process_state = "exited"
        self.exit_code = code
        self._invalidate_observations()

    def _observe_exit(self):
        if self.process and (code := self.process.poll()) is not None:
            if self.process_state != "exited":
                self.process.wait_for_exit()
                self._record_exit(code, self.process.diagnostics())

    def close(self, *, kill=False):
        """回收当前会话的子进程，保留该会话的日志和轨迹。"""
        if self.process is None:
            return None
        code = self.process.close(kill=kill or self.process_state == "recovery")
        self._record_exit(code, self.process.diagnostics())
        self.process = None
        return code

    def _command(self, op, fields, detail, *, task_id=None):
        event = self._event("request", op, detail, task_id)
        try:
            result = self.process.request(op, fields)
        except QueueError as error:
            self._invalidate_observations()
            code = {
                "no_response": "NO_RESPONSE", "timeout": "TIMEOUT", "protocol": "PROTOCOL_ERROR",
            }[error.kind]
            result = {"code": code, "source": "bridge", "raw": error.raw, "detail": str(error)}
            if error.kind != "no_response":
                self.process_state = "recovery"
            self._event("error", f"{op} · {code}", str(error), task_id)
            self._observe_exit()
            if self.process_state != "exited":
                self.process_state = "recovery"
            return result
        result["source"] = "queue"
        if result["code"] == "CLAIMED":
            task_id = result["task"]["id"]
            event["taskId"] = task_id
        kind = "query" if op == "QUERY" else "response"
        self._event(kind, f"{op} · {result['code']}", result["raw"], task_id)
        if result["code"] == "OUTCOME_UNKNOWN":
            self._invalidate_observations()
            self.process_state = "recovery"
            self.process.wait_for_exit()
            self._observe_exit()
        return result

    def _query(self, task_id):
        """按 ID 查询并更新对应卡片。焦点由调用方单独更新。"""
        token = encoded_text(task_id, "任务 ID", 128, required=True)
        previous = self.observations.get(task_id)
        result = self._command("QUERY", [token], f"任务 {task_id}", task_id=task_id)
        if result["code"] in {"FOUND", "NOT_FOUND"}:
            task = result.get("task")
            self.observations[task_id] = {"taskId": task_id, "task": task, "fresh": True, "raw": result["raw"]}
            state = task["state"] if task else "NOT_FOUND"
            old = previous["task"] if previous else None
            old_state = old["state"] if old else "NOT_FOUND"
            if state != old_state:
                self._event("state", f"{old_state} → {state}", f"任务 {task_id}", task_id)
        elif previous:
            previous["fresh"] = False
        return result

    def _refresh_other_tasks(self):
        """推进时间、重新启动后按已知 ID 串行更新其余任务。"""
        for observation in self._board():
            if self.process_state != "running":
                break
            if observation["taskId"] != self.task_id:
                self._query(observation["taskId"])

    def _refresh_board(self):
        self._invalidate_observations()
        focus = self._query(self.task_id)
        self._refresh_other_tasks()
        return focus

    def _start(self, *, hook=None, crash_on="SUBMIT"):
        self.process_state = "starting"
        self.exit_code = None
        self.clock = None
        self._invalidate_observations()
        detail = f"{crash_on} · {FAULTS[hook]}" if hook else "正常启动"
        self._event("process", "启动队列", detail)
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            self.process = QueueProcess(self.executable, self.log, hook, self.timeout, crash_on)
        except (OSError, QueueError) as error:
            self.process_state = "exited"
            self._event("error", "启动失败", str(error))
            return {"code": "START_ERROR", "source": "bridge", "detail": str(error)}
        result = self._query(self.task_id)
        if result["code"] in {"FOUND", "NOT_FOUND"}:
            self.process_state = "running"
            # PQRT 的新进程从逻辑时间 0 开始。
            self.clock = "0"
            self._refresh_other_tasks()
        elif self.process_state == "starting":
            self.process_state = "recovery"
        return result

    def _state(self):
        if not self.observation or not self.observation["fresh"]:
            return "UNOBSERVED"
        task = self.observation["task"]
        return task["state"] if task else "NOT_FOUND"

    def _task(self):
        if self.observation and self.observation["fresh"]:
            return self.observation["task"] or {}
        return {}

    def allowed(self):
        """返回按钮可执行动作，HTTP 入口也遵守相同限制。"""
        if self.process_state == "idle":
            return {"start"}
        if self.scenario == "fault":
            if self.fault_stage == "armed":
                return {"submit", "query"} if self.process_state == "running" else {"recover_unarmed"}
            if self.fault_stage == "waiting_termination" and self.process_state == "running":
                return {"terminate"}
            if self.fault_stage != "recovered" or self.process_state != "running":
                return {"recover"}
            return {"query", "retry"}
        if self.process_state != "running":
            return {"restart"}
        if self.scenario == "lease":
            if self.lease_failed or self.lease_step == len(LEASE_STEPS):
                return {"query", "restart"}
            return {"query", LEASE_STEPS[self.lease_step][0]}
        actions = set(FREE_OPERATIONS)
        if self._state() != "LEASED":
            actions.remove("advance_deadline")
        return actions

    def _submit(self, task_id, payload):
        task_token = encoded_text(task_id, "任务 ID", 128, required=True)
        data = encoded_text(payload, "任务内容", 64 * 1024)
        self.task_id = task_id
        previous = self.observations.setdefault(task_id, {"taskId": task_id, "task": None, "raw": None, "fresh": False})
        if previous["task"] is None:
            previous["pending"] = True
            previous["fresh"] = False
        response = self._command("SUBMIT", [task_token, data], f"任务 {task_id}\n{payload}", task_id=task_id)
        return response

    def _business(self, action, params):
        task_id = params.get("taskId", self.task_id)
        if action in {"submit", "complete", "query"}:
            encoded_text(task_id, "任务 ID", 128, required=True)
        if self.scenario != "free" and action in {"submit", "complete", "query"} and task_id != self.task_id:
            raise ValueError("预设场景使用固定任务 ID")
        if action == "query":
            self.task_id = task_id
            return self._query(task_id)
        if action == "submit":
            response = self._submit(task_id, params.get("payload"))
        elif action == "claim":
            worker = params.get("worker")
            token = encoded_text(worker, "工作者 ID", 128, required=True)
            duration = uint64(params.get("duration"), "租期", positive=True)
            response = self._command("CLAIM", [token, duration], f"工作者 {worker} · 租期 {duration}")
            if response["code"] == "CLAIMED":
                lease = response["task"]
                self.task_id = lease["id"]
                self.leases.append(lease)
                self.observations.setdefault(self.task_id, {
                    "taskId": self.task_id, "task": None, "raw": None, "fresh": False, "pending": True,
                })
        elif action in {"advance", "advance_deadline"}:
            if action == "advance_deadline":
                if self._state() != "LEASED" or self.clock is None:
                    raise ValueError("请先领取任务并查询有效租约")
                delta = str(int(self._task()["deadline"]) - int(self.clock))
            else:
                delta = uint64(params.get("delta"), "推进量")
            response = self._command("ADVANCE", [delta], f"推进 {delta} 个逻辑时间单位")
            if response["code"] == "TIME_ADVANCED":
                self.clock = response["now"]
                self._refresh_board()
                return response
        else:
            token = encoded_text(task_id, "任务 ID", 128, required=True)
            generation = uint64(params.get("generation"), "代次")
            value = params.get("result")
            data = encoded_text(value, "完成结果", 64 * 1024)
            self.task_id = task_id
            response = self._command("COMPLETE", [token, generation, data], f"任务 {task_id} · 代次 {generation}\n{value}", task_id=task_id)
        if response["code"] not in UNCERTAIN_CODES and self.process_state == "running":
            self._query(self.task_id)
        return response

    def _lease_check(self, response, params):
        _, title = LEASE_STEPS[self.lease_step]
        task = self._task()
        state = self._state()
        code = response["code"]
        expected_by_step = [
            ("CREATED", "READY", "0"), ("CLAIMED", "LEASED", "1"),
            ("TIME_ADVANCED", "READY", "1"), ("CLAIMED", "LEASED", "2"),
            ("STALE_LEASE", "LEASED", "2"), ("COMPLETED", "DONE", "2"),
        ]
        expected_code, expected_state, generation = expected_by_step[self.lease_step]
        expected = f"{expected_code} · {expected_state} · 代次 {generation}"
        actual = f"{code} · {state} · 代次 {task.get('generation', '—')}"
        passed = code == expected_code and state == expected_state and task.get("generation") == generation
        if self.lease_step == 0:
            passed = passed and task.get("payload") == params.get("payload")
        if self.lease_step in {1, 2}:
            expected += " · 截止时刻 2" if self.lease_step == 1 else " · 逻辑时间 2"
            evidence = task.get("deadline") if self.lease_step == 1 else self.clock
            actual += f" · 时刻 {evidence or '—'}"
            passed = passed and evidence == "2"
        if self.lease_step in {4, 5}:
            token = "1" if self.lease_step == 4 else "2"
            expected += f" · 使用代次 {token}"
            actual += f" · 使用代次 {params.get('generation', '—')}"
            passed = passed and int(params["generation"]) == int(token)
        if self.lease_step == 5:
            passed = passed and task.get("result") == params.get("result")
        if code in UNCERTAIN_CODES or state == "UNOBSERVED":
            passed = None
        self._check(title, expected, actual, passed)
        if passed is True:
            self.lease_step += 1
        else:
            self.lease_failed = True

    def _fault_submit(self, params):
        task_id = params.get("taskId", self.task_id)
        if task_id != self.task_id:
            raise ValueError("故障预设使用固定任务 ID")
        payload = params.get("payload")
        response = self._submit(task_id, payload)
        self.fault_attempt = (task_id, payload)
        self._observe_exit()
        code = response["code"]
        self.fault_stage = "recovery"
        if self.window == "after_response" and code == "CREATED" and self.process_state == "running":
            self.fault_stage = "waiting_termination"
        elif self.window != "after_response":
            matched = code == "NO_RESPONSE" and self.exit_code == 86
            self.fault_triggered = matched
            actual = f"{code} · 退出码 {self.exit_code if self.exit_code is not None else '—'}"
            passed = matched if code not in UNCERTAIN_CODES or matched else None
            self._check("故障窗口", "未收到响应 · 退出码 86", actual, passed)
        else:
            passed = False if code not in UNCERTAIN_CODES and code != "CREATED" else None
            self._check("响应后故障", "收到 CREATED 后由界面发起终止", code, passed)
        if self.fault_stage == "recovery":
            self._invalidate_observations()
        return response

    def _terminate(self):
        self._event("process", "用户请求终止队列", "已收到 CREATED")
        running = self.process and self.process.poll() is None
        code = self.close(kill=True)
        expected_exit = 1 if os.name == "nt" else -signal.SIGKILL
        self.fault_triggered = running and code == expected_exit
        self.fault_stage = "recovery"
        verdict = True if self.fault_triggered else None
        self._check("响应后故障", "先收到 CREATED，再由操作者终止", f"收到 CREATED · 退出码 {code}", verdict)
        return {"code": "TERMINATED" if verdict else "UNEXPECTED_EXIT", "source": "bridge"}

    def _recover(self):
        self._event("process", "使用原日志重启并查询")
        self.close()
        response = self._start()
        if not self.fault_attempt or self.fault_recovered:
            return response
        task_id, payload = self.fault_attempt
        state = self._state()
        task = self._task()
        ready_matches = (
            state == "READY" and task.get("id") == task_id and
            task.get("payload") == payload and task.get("generation") == "0"
        )
        if self.window in {"before_append", "mid_append"}:
            expected, passed = "NOT_FOUND", state == "NOT_FOUND"
        elif self.window == "after_append_before_sync":
            expected, passed = "NOT_FOUND 或 READY（原内容、代次 0）", state == "NOT_FOUND" or ready_matches
        else:
            expected, passed = "READY（原内容、代次 0）", ready_matches
        if state == "UNOBSERVED" or not self.fault_triggered:
            passed = None
        self._check("重启后查询", expected, response.get("raw") or response["code"], passed)
        if self.process_state == "running":
            self.fault_recovered = True
            self.fault_stage = "recovered"
        return response

    def act(self, action, params):
        self._observe_exit()
        if action == "select_task":
            task_id = params.get("taskId")
            if not any(item["taskId"] == task_id for item in self._board()):
                raise ValueError("画板中没有该任务，请刷新会话")
            self.task_id = task_id
            return {"code": "TASK_SELECTED", "source": "bridge"}
        if action not in self.allowed():
            raise ValueError("当前步骤不可执行，请查看已启用的操作")
        if action == "start":
            result = self._start(hook=self.window if self.window != "after_response" else None)
        elif action == "refresh_board":
            result = self._refresh_board()
        elif action in {"restart", "recover", "recover_unarmed"}:
            if action == "recover_unarmed":
                self.close()
                result = self._start(hook=self.window if self.window != "after_response" else None)
            else:
                result = self._recover()
        elif action == "terminate":
            result = self._terminate()
        elif self.scenario == "fault" and action == "submit":
            result = self._fault_submit(params)
        elif action == "retry":
            task_id, payload = self.fault_attempt
            state = self._state()
            expected = "DUPLICATE" if state == "READY" else "CREATED"
            result = self._business("submit", {"taskId": task_id, "payload": payload})
            passed = None if result["code"] in UNCERTAIN_CODES else result["code"] == expected
            self._check("按原参数重试", expected, result.get("raw") or result["code"], passed)
        else:
            result = self._business(action, params)
            if self.scenario == "lease" and action != "query":
                self._lease_check(result, params)
        self.last_result = result
        return result

    def _verdict(self):
        if any(check["verdict"] == "FAIL" for check in self.checks):
            return "FAIL"
        if any(check["verdict"] == "INCONCLUSIVE" for check in self.checks):
            return "INCONCLUSIVE"
        if self.lease_step == len(LEASE_STEPS) or self.fault_recovered:
            return "PASS"
        return "PENDING"

    def snapshot(self):
        """返回浏览器展示所需的权威快照及轨迹。"""
        self._observe_exit()
        step = LEASE_STEPS[self.lease_step][1] if self.lease_step < len(LEASE_STEPS) else "租约场景已完成"
        return {
            "id": self.id, "scenario": self.scenario, "window": self.window,
            "windowLabel": FAULTS.get(self.window), "faultStage": self.fault_stage,
            "faultTriggered": self.fault_triggered, "processState": self.process_state,
            "exitCode": self.exit_code, "clock": self.clock, "taskId": self.task_id,
            "observation": self.observation, "board": self._board(), "leases": self.leases, "trace": self.trace,
            "checks": self.checks, "allowed": sorted(self.allowed()), "lastResult": self.last_result,
            "scenarioVerdict": self._verdict(), "leaseStep": self.lease_step, "step": step,
        }
