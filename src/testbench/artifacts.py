"""将事件证据转换成可展示的快照及版本化复现包。"""
import base64
import hashlib
import json

SCHEMA = "pqrt.replay/1"
MODEL = "1.0.17"


def digest(value):
    """规范化键顺序和空白，摘要不依赖操作系统路径或墙钟。"""
    body = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def write(out, name, data):
    """以 UTF-8 JSON 写入独立运行目录。"""
    (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def task_view(encoded):
    """解开快照外层编码，业务字节仍使用协议 Base64。"""
    fields = base64.b64decode(encoded, validate=True).decode("ascii").split("\t")
    if len(fields) != 8 or fields[0] != "FOUND":
        raise ValueError("invalid task snapshot")
    return dict(zip(("state", "id_b64", "payload_b64", "generation", "owner_b64",
                     "deadline", "result_b64"), fields[1:]))


def timeline(trace):
    """按实际游标合并事件、父事件、任务快照和故障。缺失快照不得补成空队列。"""
    events, faults, rules = [], {}, []
    storage = None
    clients = {}
    for line in trace.splitlines():
        row = line.split("\t")
        if row[0] == "SENT":
            clients[row[1]] = {"state": "WAITING"}
        elif row[0] == "FAULT":
            _, name, cursor, _, side, attempt, occurrence, action, delay = row
            faults[cursor] = dict(name=name, direction=side, attempt=attempt, occurrence=occurrence,
                                  action=action, delay=delay)
        elif row[0] == "EVENT":
            _, cursor, at, number, kind, attempt, epoch, confirmed, *outcome = row
            # 仅首次实际到达的响应或定时器能结束等待。迟到消息只进入事件轨迹。
            if kind == "TIMEOUT":
                clients[attempt] = {"state": "TIMED_OUT"}
            elif kind in {"RECEIVE", "RECEIVE_RESUME"} and outcome and outcome[0] not in {
                    "LATE", "DROPPED", "DELAYED", "TIME_OVERFLOW"}:
                clients[attempt] = {"state": "RECEIVED", "response": outcome}
            events.append(dict(cursor=int(cursor), time=at, id=number, kind=kind, attempt=attempt,
                               epoch=epoch, confirmed=confirmed, outcome=outcome, fault=faults.get(cursor)))
        elif row[0] == "FRAME":
            _, cursor, parent, state, lease_time, waiting, offsets, candidates, *tasks = row
            visible, retained, synced, truncated = offsets.split(",")
            boundaries = dict(visible=visible, retained=retained, synced=synced, truncated=truncated)
            upcoming = []
            for candidate in candidates.split(";"):
                if candidate:
                    number, due, kind, attempt = candidate.split(",")
                    upcoming.append(dict(id=number, time=due, kind=kind, attempt=attempt))
            if not events or events[-1]["cursor"] != int(cursor) or "snapshot" in events[-1]:
                raise ValueError("orphan or duplicate snapshot")
            events[-1]["parent"] = parent
            events[-1]["snapshot"] = dict(state=state, lease_time=lease_time, waiting=waiting,
                                          clients=clients.copy(), storage=boundaries, candidates=upcoming,
                                          tasks=[task_view(task) for task in tasks])
        elif row[0] == "STORAGE":
            storage = dict(zip(("visible", "retained", "synced", "truncated"), row[1:]))
        elif row[0] in ("RULE", "STORE_RULE"):
            rules.append(dict(layer=row[0], target=row[1], status=row[-1],
                              action=row[2] if row[0] == "STORE_RULE" else None))
    if any("snapshot" not in event for event in events):
        raise ValueError("missing snapshot")
    return dict(schema="pqrt.timeline/1", events=events, storage=storage, rules=rules)


def package(case, commands, history, report):
    """绑定输入、调度、实际快照和判定。包内命令仅用来校验。"""
    body = dict(schema=SCHEMA, model=MODEL, initial_log_b64="", case=case,
                commands=commands, timeline=history, report=report)
    return dict(body, sha256=digest(body))


def unpack(data):
    """仅接受已知模型的空日志场景，拒绝不完整或摘要不符的包。"""
    body = {k: v for k, v in data.items() if k != "sha256"}
    if data.get("schema") != SCHEMA or data.get("model") != MODEL or data.get("initial_log_b64") != "":
        raise ValueError("unsupported replay version or initial log")
    if digest(body) != data.get("sha256"):
        raise ValueError("replay checksum mismatch")
    history = data.get("timeline")
    if not (isinstance(history, dict) and history.get("schema") == "pqrt.timeline/1"
            and isinstance(history.get("events"), list) and isinstance(data.get("case"), list)
            and isinstance(data.get("report"), dict)):
        raise ValueError("invalid replay structure")
    return data["case"]


def alignment(original, history, report):
    """比较实际执行证据与原始证据，独立保留业务判定。"""
    old = original["timeline"]
    left, right = old["events"], history["events"]
    for i, (a, b) in enumerate(zip(left, right), 1):
        if a != b:
            return {"match": False, "cursor": i, "section": "events"}
    if len(left) != len(right):
        return {"match": False, "cursor": min(len(left), len(right)) + 1, "section": "length"}
    for name in ("storage", "rules"):
        if old.get(name) != history[name]:
            return {"match": False, "section": name}
    if original["report"] != report:
        return {"match": False, "section": "report"}
    return {"match": True}
