"""连接真实 PQRT 子进程，解析逐行队列协议。"""

import base64
import binascii
from collections import deque
from pathlib import Path
from queue import Empty, Queue
import subprocess
from threading import Lock, Thread
from time import monotonic


class QueueError(Exception):
    """kind 区分启动失败、超时、无响应和协议异常。"""

    def __init__(self, kind, message, raw=None):
        super().__init__(message)
        self.kind = kind
        self.raw = raw


def encoded_text(value, label, limit, *, required=False):
    """校验 UTF-8 字节长度，返回适合制表符协议的 Base64 字段。"""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文本")
    try:
        raw = value.encode("utf-8")
    except UnicodeError as error:
        raise ValueError(f"{label}包含无效字符") from error
    if required and not raw:
        raise ValueError(f"{label}不能为空")
    if len(raw) > limit:
        raise ValueError(f"{label}最多 {limit} 字节")
    return base64.b64encode(raw).decode("ascii")


def uint64(value, label, *, positive=False):
    """输入十进制文本，输出规范化文本，保留完整 64 位值。"""
    if not isinstance(value, str) or not 1 <= len(value) <= 20:
        raise ValueError(f"{label}必须是十进制整数")
    if not value.isascii() or not value.isdecimal():
        raise ValueError(f"{label}必须是十进制整数")
    number = int(value)
    if not int(positive) <= number <= 2**64 - 1:
        raise ValueError(f"{label}超出有效范围")
    return str(number)


def text_field(field):
    """解码队列回传的文本字段。"""
    return base64.b64decode(field, validate=True).decode("utf-8")


def parse_response(raw, operation):
    """输入队列的一行响应及操作名，返回类别、原文和结构化字段。"""
    fields = raw.split("\t")
    code = fields[0]
    result = {"code": code, "raw": raw}
    allowed = {
        "SUBMIT": {"CREATED", "DUPLICATE", "CONFLICT"},
        "CLAIM": {"CLAIMED", "NO_READY_TASK"},
        "COMPLETE": {"COMPLETED", "DUPLICATE", "STALE_LEASE", "CONFLICT", "NOT_FOUND"},
        "ADVANCE": {"TIME_ADVANCED"},
        "QUERY": {"FOUND", "NOT_FOUND"},
    }
    try:
        if code not in allowed[operation] | {"INVALID_ARGUMENT", "OUTCOME_UNKNOWN"}:
            raise ValueError("unexpected response category")
        if code == "CREATED" or (code == "DUPLICATE" and operation == "SUBMIT"):
            _, task_id = fields
            result["taskId"] = text_field(task_id)
        elif code == "CLAIMED":
            _, task_id, payload, generation, deadline, owner = fields
            result["task"] = {
                "id": text_field(task_id), "payload": text_field(payload),
                "generation": uint64(generation, "代次", positive=True),
                "deadline": uint64(deadline, "截止时间", positive=True),
                "owner": text_field(owner),
            }
        elif code == "FOUND":
            _, state, task_id, payload, generation, owner, deadline, value = fields
            if state not in {"READY", "LEASED", "DONE"}:
                raise ValueError("unknown task state")
            result["task"] = {
                "state": state, "id": text_field(task_id), "payload": text_field(payload),
                "generation": uint64(generation, "代次"),
                "owner": text_field(owner) if state == "LEASED" else None,
                "deadline": uint64(deadline, "截止时间", positive=True) if state == "LEASED" else None,
                "result": text_field(value) if state == "DONE" else None,
            }
        elif code == "TIME_ADVANCED":
            _, now = fields
            result["now"] = uint64(now, "逻辑时间")
        elif len(fields) != 1:
            raise ValueError("unexpected response fields")
    except (ValueError, UnicodeError, binascii.Error) as error:
        raise QueueError("protocol", "队列响应不符合协议", raw) from error
    return result


class QueueProcess:
    """一次只接收一条指令。结束时先读完管道，再确认是否收到响应。"""

    def __init__(self, executable: Path, log: Path, hook: str | None, timeout: float, crash_on="SUBMIT"):
        args = [str(executable), "queue", "--log", str(log)]
        if hook:
            args.extend(["--crash-at", hook, "--crash-on", crash_on])
        try:
            self.process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            raise QueueError("start", f"无法启动 PQRT：{error}") from error
        self.timeout = timeout
        self.responses = Queue()
        self.errors = deque(maxlen=12)
        self.error_lock = Lock()
        self.readers = [
            Thread(target=self._read_stdout, daemon=True),
            Thread(target=self._read_stderr, daemon=True),
        ]
        for reader in self.readers:
            reader.start()

    def _read_stdout(self):
        """读取完整响应行，并用 None 标记流已关闭。"""
        try:
            for line in self.process.stdout:
                self.responses.put(line)
        finally:
            self.responses.put(None)

    def _read_stderr(self):
        """收集有限数量的诊断行，避免 stderr 管道阻塞子进程。"""
        for line in self.process.stderr:
            with self.error_lock:
                self.errors.append(line.decode("utf-8", errors="replace").rstrip("\r\n"))

    def diagnostics(self):
        with self.error_lock:
            return "\n".join(self.errors)

    def poll(self):
        return self.process.poll()

    def request(self, operation, fields):
        """发送一条命令并等待完整响应。超时后交由会话层回收进程。"""
        deadline = monotonic() + self.timeout
        data = ("\t".join((operation, *fields)) + "\n").encode("ascii")
        # 写入也须有截止时间。失去响应的进程可能停止读取 stdin。
        write_errors = []

        def send():
            try:
                self.process.stdin.write(data)
                self.process.stdin.flush()
            except (OSError, ValueError) as error:
                write_errors.append(error)

        writer = Thread(target=send, daemon=True)
        writer.start()
        writer.join(self.timeout)
        self.writer = writer
        if writer.is_alive():
            raise QueueError("timeout", "向队列发送命令超时")
        try:
            line = self.responses.get(timeout=max(0, deadline - monotonic()))
        except Empty as error:
            raise QueueError("timeout", "等待队列响应超时") from error
        if line is None:
            self.wait_for_exit()
            detail = self.diagnostics()
            message = "队列进程已关闭输出"
            if write_errors:
                message = "队列进程在接收命令时关闭了管道"
            raise QueueError("no_response", detail or message)
        if not line.endswith(b"\n"):
            raise QueueError("protocol", "队列输出在一行中途结束", line.decode("ascii", "replace"))
        try:
            raw = line.rstrip(b"\r\n").decode("ascii")
        except UnicodeError as error:
            raise QueueError("protocol", "队列返回了无效协议字节") from error
        return parse_response(raw, operation)

    def wait_for_exit(self):
        """短暂等待输出已关闭的进程退出，随后读取剩余诊断。"""
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            return None
        for reader in self.readers:
            reader.join(timeout=1)
        return self.process.returncode

    def close(self, *, kill=False):
        """停止并回收当前子进程，返回实际退出码。"""
        if self.poll() is None:
            writer = getattr(self, "writer", None)
            if kill or (writer and writer.is_alive()):
                self.process.kill()
            else:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        for reader in self.readers:
            reader.join(timeout=1)
        writer = getattr(self, "writer", None)
        if writer:
            writer.join(timeout=1)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            stream.close()
        return self.process.returncode
