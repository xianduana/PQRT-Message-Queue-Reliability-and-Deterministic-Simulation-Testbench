"""单次尝试的传输预期。只依赖场景时间和模型生成的响应。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Network:
    timeout: int
    action: str
    delay: int
    first: str

    @classmethod
    def parse(cls, options, at):
        """校验延迟、超时及同刻选择，拒绝无效或不能结束的等待。"""
        timeout = options.get("timeout", 0)
        action = options.get("network", "")
        delay = options.get("delay", 0)
        first = options.get("first", "TIMEOUT")
        valid = (set(options) <= {"timeout", "network", "delay", "first", "fault"}
                 and type(delay) is int and type(timeout) is int
                 and min(delay, timeout) >= 0 and at + max(delay, timeout) < 2**64
                 and ((action in ("", "DROP_REQUEST", "DROP_RESPONSE") and delay == 0)
                      or (action == "DELAY_RESPONSE" and delay > 0)
                      or action == "COPY_RESPONSE")
                 and (not action.startswith("DROP") or timeout > 0)
                 and first in ("TIMEOUT", "RECEIVE")
                 and ("first" not in options or (action == "DELAY_RESPONSE" and delay == timeout)))
        if not valid:
            raise ValueError("invalid timeout, transport action or tie selection")
        return cls(timeout, action, delay, first)

    def rule(self, attempt):
        """按尝试生成唯一的首投必需规则及预期命中字段。"""
        action, direction = self.action.split("_")
        return [f"net-{attempt}", direction, str(attempt), "1", action, str(self.delay)]

    def finish(self, response, at, timer, reserve, emit, pause):
        """计算首次等待终态与迟到证据，返回本次排空后的虚拟时刻。"""
        deadline = at + self.timeout
        if self.action.startswith("DROP") or response is None:
            if response is not None:
                emit("RECEIVE", "DROPPED")
            if timer:
                emit("TIMEOUT", "TIMED_OUT", event_id=timer, when=deadline)
                return deadline
            return at
        arrival = at + self.delay
        if self.action == "DELAY_RESPONSE":
            emit("RECEIVE", "DELAYED")
            resumed = reserve()
            if timer and (deadline < arrival or (deadline == arrival and self.first == "TIMEOUT")):
                emit("TIMEOUT", "TIMED_OUT", event_id=timer, when=deadline)
                emit("RECEIVE_RESUME", "LATE", *response, event_id=resumed, when=arrival)
            else:
                if timer and deadline == arrival:
                    pause(timer, resumed)
                emit("RECEIVE_RESUME", *response, event_id=resumed, when=arrival)
        else:
            emit("RECEIVE", *response)
            if self.action == "COPY_RESPONSE":
                emit("RECEIVE", "LATE", *response, when=arrival)
        return arrival
