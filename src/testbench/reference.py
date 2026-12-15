"""从串行步骤和同刻竞争批次生成协议输入与预期证据。无被测程序依赖。"""
import base64
from network import Network
from dataclasses import dataclass, replace

LIMIT = 2**64 - 1
FAULTS = {"PARTIAL_CRASH", "CRASH_KEEP", "CRASH_DROP", "SYNC_ERROR_KEEP", "SYNC_ERROR_DROP"}


def encode(value):
    """把场景中的 UTF-8 文本编码成队列协议字段。"""
    return base64.b64encode(value.encode()).decode()


@dataclass(frozen=True)
class Task:
    payload: str
    generation: int = 0
    owner: str = ""
    deadline: int = 0
    result: str | None = None

    def state(self, now):
        """按本代租约时间推导可见状态，截止点即到期。"""
        if self.result is not None:
            return "DONE"
        return "LEASED" if now < self.deadline else "READY"


def decide(tasks, now, op, key, args):
    """仅用模型任务表和输入计算响应、候选任务与日志字段。"""
    task = tasks.get(key)
    if op == "SUBMIT":
        payload, = args
        if task:
            return (["DUPLICATE", encode(key)] if task.payload == payload else ["CONFLICT"]), None, []
        return ["CREATED", encode(key)], Task(payload), ["S", encode(key), encode(payload)]
    if op == "CLAIM":
        worker, duration = args
        if not key:
            return ["NO_READY_TASK"], None, []
        new = replace(task, owner=worker, generation=task.generation + 1, deadline=now + duration)
        gen, end = str(new.generation), str(new.deadline)
        return (["CLAIMED", encode(key), encode(task.payload), gen, end, encode(worker)],
                new, ["C", encode(key), encode(worker), gen, end])
    if not task:
        return ["NOT_FOUND"], None, []
    state = task.state(now)
    if op == "QUERY":
        lease = [encode(task.owner), str(task.deadline)] if state == "LEASED" else ["-", "-"]
        return (["FOUND", state, encode(key), encode(task.payload), str(task.generation),
                 *lease, encode(task.result) if state == "DONE" else "-"], None, [])
    generation, result = args
    if generation != task.generation or state == "READY":
        return ["STALE_LEASE"], None, []
    if state == "DONE":
        return ["DUPLICATE" if task.result == result else "CONFLICT"], None, []
    return ["COMPLETED"], replace(task, result=result), ["F", encode(key), str(generation), encode(result)]


def require(condition):
    """不支持的输入不生成猜测性预期。"""
    if not condition:
        raise ValueError("invalid or unsupported scenario")


def compile_case(case, boundaries=None):
    """从空日志逐步预测完整轨迹，同时生成可独立运行的命令序列。"""
    require(type(case) is list and case)
    commands, evidence, tasks, sizes, rules = [], [], {}, [], []
    commands.append("OBSERVE")
    touched = set()
    epoch, start, time, attempt, cursor = 1, 0, 0, 0, 0
    confirmed = synced = tail = truncated = 0
    serving = True
    missing = []
    key = ""

    registered = 0
    net_rules = []
    visible = {}

    def reserve():
        """分配注册号，取消的定时器仍占用编号。"""
        nonlocal registered
        registered += 1
        return registered

    def emit(kind, *result, event_id=None, when=None, source=None):
        """保留任务原文供差异定位，事件行使用原始协议。"""
        nonlocal cursor, visible
        cursor += 1
        origin = source if source is not None else (attempt if key is not None else 0)
        fields = [cursor, time if when is None else when, event_id or reserve(), kind, origin, epoch, confirmed]
        evidence.append((key, ["EVENT", *map(str, fields), *(result or [""])]))

        # 可恢复的任务表与进程当前可查询的状态分离。失效回调不能发布候选。
        if kind == "CRASH" or (kind == "APPEND" and result == ("DOWN",)) or (
                kind == "SYNC" and result == ("OUTCOME_UNKNOWN",)):
            visible = {}
        elif (kind == "RECOVER" and result == ("SERVING",)) or (kind == "APPLY" and not result):
            visible = tasks.copy()
        local = fields[1] - start
        rows = [encode("\t".join(decide(visible, local, "QUERY", name, [])[0]))
                for name in sorted(visible)]
        evidence.append((key, ["FRAME", str(cursor), str(local), str(len(rows)), *rows]))

    def validate(op, key_arg, args):
        """校验单条业务输入并返回协议参数，批次与普通请求共用。"""
        require(serving and op in {"SUBMIT", "CLAIM", "QUERY", "COMPLETE"})
        require(type(key_arg) is str and 0 < len(key_arg.encode()) <= 128)
        require(len(args) == {"SUBMIT": 1, "CLAIM": 1, "QUERY": 0, "COMPLETE": 2}[op])
        if op in ("CLAIM", "COMPLETE"):
            require(type(args[0]) is int and 0 <= args[0] <= LIMIT)
            if op == "CLAIM":
                require(0 < args[0] <= LIMIT - (time - start))
        if op in ("SUBMIT", "COMPLETE"):
            require(type(args[-1]) is str and len(args[-1].encode()) <= 65536)
        return [encode(x) if isinstance(x, str) else str(x) for x in [key_arg, *args]]

    def predict(op, key_arg, args):
        """按处理顺序选择当前可领取任务，保留查询目标用于终态核对。"""
        nonlocal key
        key = key_arg
        if op == "CLAIM":
            key = min((k for k, t in tasks.items() if t.state(time - start) == "READY"), default="")
            args = [key_arg, *args]
        if key:
            touched.add(key)
        return decide(tasks, time - start, op, key, args)

    def batch(items, order):
        """先注册全部请求，按指定顺序交付和串行处理，再独立选择响应接收顺序。"""
        nonlocal key, attempt, confirmed, synced, time, start, epoch, truncated
        require(type(items) is list and len(items) >= 2)
        require(type(order) is dict and set(order) <= {"deliver", "receive", "crash_after_sync"})
        indexes = list(range(1, len(items) + 1))
        crash = order.get("crash_after_sync")
        if "crash_after_sync" in order:
            require(type(crash) is int and crash in indexes)
        delivery = order.get("deliver", indexes)
        reception = order.get("receive", delivery)
        for permutation in (delivery, reception):
            require(type(permutation) is list and all(type(i) is int for i in permutation)
                    and sorted(permutation) == indexes)
        base = attempt
        deliveries, responses = {}, {}

        def step(i, kind, *result, event_id=None):
            """只按模型预测的注册号下发 STEP，不读取实际候选来修正预期。"""
            number = event_id or reserve()
            commands.append(f"STEP\t{number}")
            emit(kind, *result, event_id=number, source=base + i)

        requests, networks, timers = {}, {}, {}
        pending = []
        delayed = {}
        interrupted = False

        def hit(i):
            """命中按实际交付顺序记录，汇总仍按规则注册顺序排列。"""
            rule = networks[i].rule(base + i)
            evidence.append((key, ["FAULT", rule[0], str(cursor + 1), str(time), *rule[1:]]))

        def timeout(i):
            """丢包后仅客户端定时器继续等待，不能回滚已经同步的变更。"""
            pending.append((time + networks[i].timeout, timers[i], i, key, "TIMEOUT", ["TIMED_OUT"]))

        # 计时从批次发送时刻开始，避免把上一批到本批的空闲时间计入超时。
        commands.append(f"UNTIL\t{time}")
        for i, item in enumerate(items, 1):
            require(type(item) is list and len(item) >= 2)
            op, arg, *args = item
            options = args.pop() if args and isinstance(args[-1], dict) else {}
            options = options.copy()
            delay = options.pop("deliver_after", 0)
            require(type(delay) is int and 0 <= delay <= LIMIT - time)
            if delay:
                require(crash and i != crash and set(options) == {"timeout"} and options["timeout"])
                delayed[i] = delay
            require("fault" not in options and "first" not in options)
            net = networks[i] = Network.parse(options, time)
            requests[i] = (op, arg, args)
            wire = validate(op, arg, args)
            if net.action:
                rule = net.rule(base + i)
                commands.append("\t".join(["FAULT", *rule, "REQUIRED"]))
                net_rules.append(["RULE", rule[0], "HIT"])
            commands.append("\t".join(["SEND", str(time + delay), str(net.timeout), op, *wire]))
            deliveries[i] = reserve()
            if net.timeout:
                timers[i] = reserve()
        attempt += len(items)
        for i in delivery:
            op, arg, _ = requests[i]
            key = None if op == "CLAIM" else arg
            if i in delayed:
                if key:
                    touched.add(key)
                pending.append((time + delayed[i], deliveries[i], i, key, "DELIVER", ["DROPPED"]))
                timeout(i)
            elif networks[i].action == "DROP_REQUEST":
                if key:
                    touched.add(key)
                hit(i)
                step(i, "DELIVER", "DROPPED", event_id=deliveries[i])
                timeout(i)
            else:
                step(i, "DELIVER", event_id=deliveries[i])
        for i in delivery:
            if i in delayed or networks[i].action == "DROP_REQUEST":
                continue
            op, arg, args = requests[i]
            if interrupted:
                # 已交付至旧收件箱的请求不再参与决策，只有外部定时器仍有效。
                require(i in timers and not networks[i].action)
                key = None if op == "CLAIM" else arg
                if key:
                    touched.add(key)
                timeout(i)
                continue
            response, candidate, record = predict(op, arg, args)
            step(i, "DECIDE")
            if record:
                step(i, "APPEND")
                sizes.append(8 + len("\t".join(record)))
                synced += sum(sizes[confirmed:])
                confirmed = len(sizes)
                step(i, "SYNC")
                tasks[key] = candidate
                if i == crash:
                    require(i in timers and not networks[i].action)
                    interrupted = True
                    timeout(i)
                    old_apply = reserve()
                    # 同刻显式选择崩溃、重启、恢复，最后释放旧代次 APPLY。
                    for control in ("CRASH", "RESTART", "RECOVER"):
                        if control != "RECOVER":
                            commands.append(f"{control}\t{time}")
                        number = reserve()
                        commands.append(f"STEP\t{number}")
                        if control == "RESTART":
                            epoch += 1
                            start = time
                        elif control == "RECOVER":
                            truncated = 0
                            for task_id, task in tasks.items():
                                tasks[task_id] = replace(task, deadline=0, owner="")
                        result = {"CRASH": "DOWN", "RESTART": "", "RECOVER": "SERVING"}[control]
                        emit(control, result, event_id=number, source=0)
                    step(i, "APPLY", "INVALIDATED", event_id=old_apply)
                    continue
                step(i, "APPLY")
            step(i, "SEND", *response)
            # SEND 先注册客户端接收，再启动收件箱中下一条请求。
            responses[i] = (reserve(), key, response)
        require(crash is None or interrupted)
        for i in reception:
            if i not in responses:
                continue
            number, key, response = responses[i]
            net = networks[i]
            if net.action:
                hit(i)
            if net.action == "DROP_RESPONSE":
                step(i, "RECEIVE", "DROPPED", event_id=number)
                timeout(i)
            elif net.action == "DELAY_RESPONSE":
                step(i, "RECEIVE", "DELAYED", event_id=number)
                if net.timeout and net.timeout <= net.delay:
                    timeout(i)
                    response = ["LATE", *response]
                pending.append((time + net.delay, reserve(), i, key, "RECEIVE_RESUME", response))
            else:
                step(i, "RECEIVE", *response, event_id=number)
                if net.action == "COPY_RESPONSE":
                    pending.append((time + net.delay, reserve(), i, key, "RECEIVE", ["LATE", *response]))
        # 初次投递全部完成后，按虚拟时刻和注册号处理跨客户端的尾部事件。
        for time, number, i, key, kind, result in sorted(pending):
            step(i, kind, *result, event_id=number)
        commands.append("RUN")

    def request(op, key_arg, args, options):
        """预测一次串行请求，只有同步成功或指定保留时才纳入可恢复前缀。"""
        nonlocal key, attempt, confirmed, synced, tail, serving, time
        window = options.pop("window", None)
        fault = options.get("fault", "")
        net = Network.parse(options, time)
        require("fault" not in options or fault in FAULTS)
        require(not (fault and net.action == "DROP_REQUEST"))
        wire = validate(op, key_arg, args)
        attempt += 1
        if fault:
            require(fault in FAULTS)
            commands.append(f"STORE_FAULT\t{attempt}\t{fault}")
        if window is not None:
            require(type(window) is list and len(window) == 3 and all(type(t) is int for t in window))
            require(not fault and net.action in ("DROP_REQUEST", "DROP_RESPONSE"))
            require(time < window[0] < window[1] < window[2] < time + net.timeout)
            commands.append(f"RESPONSE_DELAY\t{window[0] - time}")
        if net.timeout:
            commands.append(f"UNTIL\t{time}")
        if net.action:
            rule = net.rule(attempt)
            commands.append("\t".join(["FAULT", *rule, "REQUIRED"]))
        commands.append("\t".join(["SEND", str(time), str(net.timeout), op, *wire]))

        def hit():
            """规则命中行紧邻对应投递事件，关联该事件的游标。"""
            evidence.append((key, ["FAULT", rule[0], str(cursor + 1), str(time), *rule[1:]]))
            net_rules.append(["RULE", rule[0], "HIT"])

        def pause(timer, resumed):
            """暂停在超时前，显式改选同刻交付。"""
            commands.extend(["RUN\tTIMEOUT", f"STEP\t{resumed}"])
            evidence.append((key, ["PAUSED", str(timer)]))

        def finish(response):
            """传输层处理结果后排空残余事件，再允许下一步输入。"""
            nonlocal time, start, epoch, truncated
            if window is not None:
                # 请求已发出。故障窗口内完成重启，客户端定时器跨代保留。
                deadline = time + net.timeout
                if response is not None:
                    time = window[0]
                    hit()
                    emit("RECEIVE", "DROPPED")
                emit("CRASH", "DOWN", when=window[1], event_id=crash_id, source=0)
                epoch += 1
                start = window[2]
                truncated = 0
                emit("RESTART", when=start, event_id=restart_id, source=0)
                for name, old in tasks.items():
                    tasks[name] = replace(old, owner="", deadline=0)
                emit("RECOVER", "SERVING", when=start, source=0)
                time = deadline
                emit("TIMEOUT", "TIMED_OUT", event_id=timer)
                commands.extend(["RUN", "RESPONSE_DELAY\t0"])
                return
            if net.action and net.action != "DROP_REQUEST":
                if response is None:
                    net_rules.append(["RULE", rule[0], "PENDING"])
                    missing.append(rule[0])
                else:
                    hit()
            time = net.finish(response, time, timer, reserve, emit, pause)
            commands.append("RUN")

        delivery = reserve()
        timer = reserve() if net.timeout else 0
        if window is not None:
            commands.extend([f"CRASH\t{window[1]}", f"RESTART\t{window[2]}"])
            crash_id, restart_id = reserve(), reserve()
        key = key_arg
        if net.action == "DROP_REQUEST":
            if op != "CLAIM":
                touched.add(key)
            else:
                key = ""
            hit()
            emit("DELIVER", "DROPPED", event_id=delivery)
            finish(None)
            return
        response, candidate, record = predict(op, key_arg, args)
        emit("DELIVER", event_id=delivery)
        emit("DECIDE")
        if fault:
            rules.append(["STORE_RULE", str(attempt), fault, "HIT" if record else "PENDING"])
            if not record:
                missing.append(f"STORE_FAULT {attempt} {fault}")
        if record:
            size = 8 + len("\t".join(record))
            if not fault or fault.endswith("_KEEP"):
                tasks[key] = candidate
                sizes.append(size)
            if fault:
                serving = False
                if fault == "PARTIAL_CRASH":
                    tail = size // 2
                if fault.startswith("SYNC_ERROR"):
                    emit("APPEND")
                    emit("SYNC", "OUTCOME_UNKNOWN")
                    finish(["OUTCOME_UNKNOWN"])
                else:
                    emit("APPEND", "DOWN")
                    finish(None)
                return
            emit("APPEND")
            synced += sum(sizes[confirmed:])
            confirmed = len(sizes)
            emit("SYNC")
            emit("APPLY")
        emit("SEND", *response)
        finish(response)

    recovery_error = False
    checks = []
    for step in case:
        require(type(step) is list and len(step) >= 2)
        at, op, *args = step
        require(type(at) is int and time <= at <= LIMIT)
        time, key = at, None
        if op == "BATCH":
            require(1 <= len(args) <= 2)
            batch(args[0], args[1] if len(args) == 2 else {})
        elif op == "CRASH":
            require(serving and not args)
            commands.extend([f"CRASH\t{time}", "RUN"])
            serving = False
            emit("CRASH", "DOWN")
        elif op == "RESTART":
            require(not serving and not recovery_error and len(args) <= 1)
            if args:
                # 停机时翻转指定完整帧的正文，独立累加之前所有帧的长度。
                record = args[0]
                require(type(record) is int and 1 <= record <= len(sizes))
                commands.append(f"CORRUPT\t{record}")
                evidence.append((None, ["CORRUPTED", str(record)]))
                recovery_error = True
            commands.extend([f"RESTART\t{time}", "RUN"])
            epoch += 1
            start, serving = time, True
            emit("RESTART")
            if recovery_error:
                serving = False
                offset = sum(sizes[:record-1])
                emit("RECOVER", f"RECOVERY_ERROR: checksum mismatch at offset {offset}")
            else:
                truncated, tail = tail, 0
                tasks = {k: replace(t, deadline=0, owner="") for k, t in tasks.items()}
                emit("RECOVER", "SERVING")
        else:
            options = args.pop().copy() if args and isinstance(args[-1], dict) else {}
            require(args)
            expected = options.pop("expect", None)
            request(op, args[0], args[1:], options)
            if expected is not None:
                require(type(expected) is str and expected.isascii() and expected.isidentifier())
                checks.append((key, ["EXPECT", str(attempt), expected]))
        if boundaries is not None:
            boundaries.append(cursor)
    if serving:
        for task_id in sorted(touched):
            request("QUERY", task_id, [], {})
    elif not recovery_error:
        missing.append("recovery query pending")
    if not attempt:
        missing.append("no business request")
    commands.extend(["STORAGE", "FAULTS"])
    length = sum(sizes) + tail
    evidence.append((None, ["STORAGE", *map(str, [length, length, synced, truncated])]))
    evidence.extend((None, rule) for rule in rules)
    evidence.extend((None, rule) for rule in net_rules)
    evidence.append((None, ["FAULTS", "INCONCLUSIVE" if any(r[-1] == "PENDING" for r in rules + net_rules) else "SATISFIED"]))
    return commands, evidence + checks, missing
