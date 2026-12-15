"""仿真工作台。每个活动运行持有独立的 C++ 进程，读取到 END 才接受下一条命令。"""
import json
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from threading import Timer
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/testbench"))
import artifacts
from oracle import compare
from reference import compile_case


def presets():
    """读取共享场景；两个丢包对照仅改变故障方向和重试断言。"""
    def loss(side, result):
        return [[1, "SUBMIT", "A", "payload", {"network": "DROP_" + side, "timeout": 4, "window": [2, 3, 4]}],
                [6, "SUBMIT", "A", "payload", {"expect": result}],
                [7, "CLAIM", "W1", 10], [8, "COMPLETE", "A", 1, "done"]]

    def example(name):
        return json.loads((ROOT / "examples" / (name + ".json")).read_text(encoding="utf-8"))

    return {
        "SIM-02 · 响应丢失": loss("RESPONSE", "DUPLICATE"),
        "SIM-01 · 请求丢失": loss("REQUEST", "CREATED"),
        "SIM-03 · 双客户端争抢": example("competition"),
        "SIM-04 · 超时与交付": example("network"),
        "SIM-05 · 未同步尾帧": [[0, "SUBMIT", "A", "x", {"fault": "CRASH_KEEP"}],
                             [1, "RESTART"], [2, "SUBMIT", "A", "x"]],
        "SIM-06 · 跨代在途消息": example("inflight"),
        "SIM-07 · 同步失败": [[0, "SUBMIT", "A", "x", {"fault": "SYNC_ERROR_DROP"}],
                           [1, "RESTART"], [2, "QUERY", "A"]],
        "SIM-08 · 错误预期": loss("RESPONSE", "CREATED"),
        "SIM-09 · 旧租约拒绝": example("oracle"),
        "组合 · 竞争与故障": example("cross-layer"),
        "SIM-05B · 丢弃未同步尾帧": [[0, "SUBMIT", "A", "x", {"fault": "CRASH_DROP"}],
                                    [1, "RESTART"], [2, "QUERY", "A"]],
        "SIM-07B · 完整坏帧": [[0, "SUBMIT", "A", "x"], [1, "SUBMIT", "B", "y"],
                                [2, "CRASH"], [3, "RESTART", 2]],
        "SIM-08B · 规则未命中": [[0, "QUERY", "A", {"fault": "CRASH_KEEP"}]]
    }


def compile_ui(case):
    """先限制全量快照的规模，再编译命令、预期及业务步骤结束游标。"""
    if not isinstance(case, list) or not case or len(case) > 32 or len(json.dumps(case)) > 6000:
        raise ValueError("路线需包含 1 至 32 步，编码后不超过 6000 字符")
    ends = []
    try:
        def check_numbers(value):
            """网页计划只接受可被浏览器精确表示的整数。"""
            if isinstance(value, int) and abs(value) > 2**53 - 1:
                raise ValueError("整数超出网页安全范围")
            if isinstance(value, (dict, list)):
                for child in value.values() if isinstance(value, dict) else value:
                    check_numbers(child)
        check_numbers(case)
        plan = compile_case(case, ends)
    except (TypeError, IndexError, KeyError, ValueError, OverflowError) as exc:
        raise ValueError("请检查第 %d 步的时刻、参数、故障及排列（%s）" % (len(ends)+1, exc)) from exc
    events = [r for _, r in plan[1] if r[0] == "EVENT"]
    if len(events) > 360:
        raise ValueError("单次运行最多 360 个事件，请缩短路线")
    return plan, ends, events


class Simulation:
    def __init__(self, exe, data):
        """在创建进程前完成版本、摘要、输入和调度检查。"""
        self.id = uuid4().hex
        self.original = data.get("bundle")
        if self.original is not None and not isinstance(self.original, dict):
            raise ValueError("无效复现包")
        self.case = artifacts.unpack(self.original) if self.original is not None else data.get("case")
        self.plan, self.ends, self.events = compile_ui(self.case)
        if self.original and self.original.get("commands") != self.plan[0]:
            raise ValueError("复现包与当前调度不兼容")
        self.index = self.cursor = 0
        self.lines = []
        self.report = self.bundle = self.alignment = None
        self.proc = subprocess.Popen([str(exe), "simulate"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def close(self):
        """不再接受新命令，释放本次启动的进程和管道。"""
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()

    def exchange(self, cmd):
        """读取一条协议响应，拒绝不完整证据和队列错误。"""
        self.proc.stdin.write((cmd + "\n").encode())
        self.proc.stdin.flush()
        rows = []
        while True:
            raw = self.proc.stdout.readline()
            if not raw:
                raise ValueError("仿真进程已退出，请重新创建运行")
            line = raw.decode("ascii").rstrip("\r\n")
            if line == "END":
                return rows
            if line.startswith("ERROR"):
                raise ValueError(line)
            rows.append(line)

    def choices(self):
        """只允许批次尚未交付时改选第一位，重编译后须保留已执行前缀。"""
        if self.report or self.original or self.cursor not in [0, *self.ends[:-1]]:
            return []
        index = [0, *self.ends[:-1]].index(self.cursor)
        step = self.case[index]
        if step[1] != "BATCH" or (len(step) > 3 and "crash_after_sync" in step[3]):
            return []
        return [f"{i} · {item[0]} {item[1]}" for i, item in enumerate(step[2], 1)]

    def select(self, first):
        """将同刻调度选择固化进复现输入。"""
        if type(first) is not int or not 1 <= first <= len(self.choices()):
            raise ValueError("当前步骤无法改选")
        case = deepcopy(self.case)
        step = case[[0, *self.ends[:-1]].index(self.cursor)]
        if len(step) == 3:
            step.append({})
        order = list(step[3].get("deliver", range(1, len(step[2])+1)))
        order.remove(first)
        step[3]["deliver"] = [first, *order]
        plan, ends, events = compile_ui(case)
        if plan[0][:self.index] != self.plan[0][:self.index] or events[:self.cursor] != self.events[:self.cursor]:
            raise ValueError("不能改写历史")
        self.case, self.plan, self.ends, self.events = case, plan, ends, events

    def advance(self):
        """将 RUN 拆成实际 STEP。只在原命令结束时补 END，保留离线判定边界。"""
        commands = self.plan[0]
        start = self.cursor
        while self.index < len(commands):
            cmd = commands[self.index]
            if cmd.startswith("RUN"):
                ready = self.exchange("STATUS")[1:]
                if ready and cmd != "RUN\t" + ready[0].split("\t")[3]:
                    if self.cursor > start:
                        return
                    rows = self.exchange("STEP")
                    self.lines.extend(rows)
                    self.cursor += 1
                    continue
            if self.cursor > start and self.cursor < len(self.events):
                return
            rows = self.exchange(cmd)
            self.lines.extend([*rows, "END"])
            self.index += 1
            self.cursor += sum(line.startswith("EVENT\t") for line in rows)
        self.finish()

    def finish(self, reason=None):
        """封存已采集证据。手动结束保留历史，不能冒充完整复现包。"""
        self.close()
        if reason:
            self.report = {"verdict": "INCONCLUSIVE", "reasons": [reason]}
            return
        trace = "\n".join(self.lines)
        self.report = compare(self.plan, trace)
        history = artifacts.timeline(trace)
        self.bundle = artifacts.package(self.case, self.plan[0], history, self.report)
        if self.original:
            self.alignment = artifacts.alignment(self.original, history, self.report)

    def control(self, data):
        """按事件、步骤、断点或虚拟时刻推进。进程卡死时回收并标记证据不足。"""
        if self.report:
            raise ValueError("运行已结束")
        op = data.get("op")
        if op == "stop":
            self.finish("用户结束")
            return
        if op not in {"step", "route", "until", "break", "run"}:
            raise ValueError("未知控制指令")
        if data.get("first"):
            self.select(data["first"])
        limit = next((end for end in self.ends if end > self.cursor), len(self.events))
        target = int(data.get("time") or 0)
        if op == "until" and (target < 0 or (self.cursor and target < int(self.events[self.cursor-1][2]))):
            raise ValueError("不能逆向推进，请使用历史回放")
        guard = Timer(15, self.proc.kill)
        guard.start()
        try:
            while not self.report:
                event = self.events[self.cursor]
                if op == "until" and int(event[2]) > target:
                    break
                self.advance()
                if op == "step" or (op == "route" and self.cursor >= limit) or (
                        op == "break" and event[4] == data.get("point")):
                    break
        except (OSError, ValueError, IndexError) as exc:
            self.finish(str(exc))
        finally:
            guard.cancel()

    def snapshot(self):
        """返回最近一次隔离运行的全量视图，刷新按游标替换，不重复追加。"""
        history = artifacts.timeline("\n".join(self.lines))
        return dict(id=self.id, cursor=self.cursor, case=self.case, ends=self.ends,
                    total=len(self.events), events=history["events"], rules=history["rules"],
                    report=self.report, alignment=self.alignment, choices=self.choices(),
                    next=None if self.report else self.events[self.cursor][2:6],
                    exportable=self.bundle is not None)
