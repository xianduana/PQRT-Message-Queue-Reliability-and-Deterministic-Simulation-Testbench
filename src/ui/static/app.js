"use strict";

const byId = (id) => document.getElementById(id);
const text = (id, value) => { byId(id).textContent = value ?? "—"; };
const actionButtons = [...document.querySelectorAll("[data-action]")];
const scenarioNames = {
  free: "自由操作", lease: "租约到期与旧代次拒绝", fault: "提交故障与重启恢复",
};
const processLabels = {
  idle: ["未启动", ""], starting: ["启动中", "info"], running: ["运行中", "good"],
  exited: ["已退出", "warn"], recovery: ["待恢复", "warn"],
};
const verdictLabels = {
  PENDING: ["待判定", ""], PASS: ["通过", "good"], FAIL: ["失败", "bad"],
  INCONCLUSIVE: ["无法判定", "warn"],
};
const actionNames = {
  start: "启动队列", submit: "提交任务", query: "查询任务", claim: "领取任务",
  advance: "推进时间", advance_deadline: "推进到截止时间", complete: "提交完成",
  restart: "正常重启", terminate: "终止队列", recover: "恢复并查询",
  recover_unarmed: "重新启动故障场景", retry: "按原参数重试", refresh_board: "刷新画板",
};
const lanes = ["READY", "LEASED", "DONE", "PENDING"];
let session;
let busy = false;
let connected = false;
let offlineTaskId = null;

function pill(element, label, tone = "") {
  element.textContent = label;
  element.dataset.tone = tone;
}

function notice(message = "") {
  const box = byId("notice");
  box.textContent = message;
  box.hidden = !message;
}

function element(tag, content, className) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (className) node.className = className;
  return node;
}

function showConfig() {
  byId("fault-option").hidden = byId("scenario").value !== "fault";
}

function syncInputs() {
  byId("scenario").value = session.scenario;
  byId("window").value = session.window || "after_sync_before_response";
  byId("task-id").value = session.taskId;
  byId("payload").value = session.observation?.task?.payload ?? "演示任务内容";
  byId("worker").value = "worker-01";
  byId("duration").value = "2";
  byId("delta").value = "1";
  byId("generation").value = session.observation?.task?.generation ?? "1";
  byId("result").value = session.observation?.task?.result ?? "处理完成";
  showConfig();
}

function loadSelectedTask() {
  const task = session.observation?.task;
  const switching = byId("task-id").value !== session.taskId;
  byId("task-id").value = session.taskId;
  if (!task && !switching) return;
  byId("payload").value = task?.payload ?? "演示任务内容";
  byId("generation").value = task?.generation ?? "1";
  byId("result").value = task?.result ?? "处理完成";
}

function focusedObservation() {
  if (offlineTaskId) return session.board?.find((item) => item.taskId === offlineTaskId);
  return session.observation;
}

function configChanged() {
  return byId("scenario").value !== session.scenario ||
    (session.scenario === "fault" && byId("window").value !== session.window);
}

function renderControls() {
  const fault = session?.scenario === "fault";
  const allowed = new Set(session?.allowed ?? []);
  const dirty = Boolean(session && configChanged());
  const locked = busy || !connected || dirty;
  for (const button of actionButtons) {
    const name = button.dataset.action;
    button.disabled = locked || !allowed.has(name);
    if (["terminate", "recover_unarmed", "recover", "retry"].includes(name)) {
      button.hidden = !fault || !allowed.has(name);
    } else if (name === "restart") {
      button.hidden = fault;
    }
  }
  byId("new-session").disabled = busy || !connected;
  byId("refresh").disabled = busy;
  byId("scenario").disabled = busy || !connected;
  byId("window").disabled = busy || !connected;
  byId("task-id").readOnly = session?.scenario !== "free";
  byId("payload").readOnly = fault && session?.faultStage !== "armed";
  const old = byId("old-token");
  old.hidden = !(session?.scenario === "lease" && session.leaseStep === 4 && allowed.has("complete"));
  old.disabled = locked;
  for (const card of byId("board").querySelectorAll(".task-node")) card.disabled = busy;
}

function guide() {
  if (configChanged()) return "点击「新建演示」，应用选中的场景和故障窗口。";
  if (session.processState === "idle") return "启动队列，开始本次演示。";
  if (session.scenario === "lease") {
    return session.scenarioVerdict === "FAIL" || session.scenarioVerdict === "INCONCLUSIVE"
      ? "查看场景检查，必要时新建演示重新操作。" : session.step;
  }
  if (session.scenario === "fault") {
    const message = {
      armed: "点击提交以触发本次故障。",
      waiting_termination: "已收到 CREATED。现在可以终止队列。",
      recovery: "点击「故障后重启并查询」，查看原日志的恢复结果。",
      recovered: "已查询恢复状态。可用原参数重试，观察返回结果。",
    }[session.faultStage];
    return session.windowLabel + " · " + message;
  }
  return session.processState === "running"
    ? "每次操作后均可在轨迹中检查队列响应。"
    : "队列当前不可用，重启后可用原日志重新查询。";
}

function renderObservation() {
  const observation = focusedObservation();
  const fresh = connected && observation?.fresh;
  const task = observation?.task;
  const current = fresh ? task?.state ?? "NOT_FOUND" : "";
  pill(byId("observation-tag"), fresh ? "查询结果" : observation ? "上次查询 · 当前待查询" : "待查询",
    fresh ? "info" : observation ? "warn" : "");
  for (const node of document.querySelectorAll("[data-state]")) {
    const active = node.dataset.state === current;
    node.classList.toggle("active", active);
    if (active) node.setAttribute("aria-current", "step");
    else node.removeAttribute("aria-current");
  }
  text("fact-task", observation?.taskId);
  for (const name of ["generation", "owner", "deadline", "payload", "result"]) {
    text("fact-" + name, task?.[name] === "" ? "（空）" : task?.[name]);
  }
  const generations = new Set(session.leases
    .filter((lease) => lease.id === (offlineTaskId ?? session.taskId))
    .map((lease) => lease.generation));
  byId("known-leases").replaceChildren(...Array.from(generations, (generation) => {
    const option = document.createElement("option");
    option.value = generation;
    return option;
  }));
}

function renderBoard() {
  const buckets = new Map(lanes.map((lane) => [lane, []]));
  for (const observation of session.board ?? []) {
    buckets.get(observation.task?.state ?? "PENDING").push(observation);
  }
  const focused = document.activeElement?.dataset.taskId;
  let restoreFocus;
  for (const [lane, tasks] of buckets) {
    const name = lane.toLowerCase();
    text("count-" + name, tasks.length);
    if (lane === "PENDING") byId("lane-pending").hidden = tasks.length === 0;
    else byId("empty-" + name).hidden = tasks.length > 0;
    const list = byId("cards-" + name);
    list.replaceChildren(...tasks.map((observation) => {
      const task = observation.task;
      const row = document.createElement("li");
      const button = element("button", "", "task-node");
      button.type = "button";
      button.dataset.taskId = observation.taskId;
      button.setAttribute("aria-pressed", String(observation.taskId === (offlineTaskId ?? session.taskId)));
      const summary = task?.state === "LEASED"
        ? task.owner + " · 截止 " + task.deadline
        : task?.state === "DONE" ? task.result || "结果为空" : task?.payload || "内容为空";
      button.append(element("strong", observation.taskId, "task-node-id"));
      if (task) {
        button.append(element("span", summary, "task-node-summary"));
        button.append(element("span", "代次 " + task.generation, "task-node-token"));
      }
      if (!connected || !observation.fresh) {
        button.append(element("span", task ? "上次查询" : "待核对", "task-node-stale"));
      }
      if (observation.taskId === focused) restoreFocus = button;
      row.append(button);
      return row;
    }));
  }
  restoreFocus?.focus({preventScroll: true});
  const stale = (session.board ?? []).filter((item) => !connected || !item.fresh).length;
  text("board-total", (session.board ?? []).length + " 个任务" + (stale ? " · " + stale + " 个待核对" : ""));
}

function selectCard(taskId) {
  if (busy) return;
  if (!connected) {
    offlineTaskId = taskId;
    render();
    return;
  }
  exchange("/api/session/actions", {
    sessionId: session.id, action: "select_task", params: {taskId},
  }, "查看任务", () => {
    loadSelectedTask();
    // 画板刷新 DOM 后将键盘焦点移回当前卡片。
    requestAnimationFrame(() => {
      const cards = byId("board").querySelectorAll(".task-node");
      [...cards].find((card) => card.dataset.taskId === taskId)?.focus({preventScroll: true});
    });
  });
}

function traceToBottom() {
  const trace = byId("trace");
  trace.scrollTop = trace.scrollHeight;
}

function renderEvidence() {
  const response = session.lastResult;
  if (response) {
    const label = response.code === "NO_RESPONSE" ? "NO_RESPONSE · 未收到响应" : response.code;
    const failures = ["OUTCOME_UNKNOWN", "NO_RESPONSE", "TIMEOUT", "PROTOCOL_ERROR", "START_ERROR", "UNEXPECTED_EXIT"];
    pill(byId("response-code"), label, failures.includes(response.code) ? "warn" : "info");
    text("response-detail", response.raw ?? response.detail ?? response.code);
  } else {
    pill(byId("response-code"), "待执行");
    text("response-detail", "启动队列后，响应原文和进程事件会记录在下方。");
  }

  const trace = byId("trace");
  const newest = session.trace.at(-1)?.seq ?? 0;
  const selected = offlineTaskId ?? session.taskId;
  const taskOnly = byId("trace-task-only").checked;
  const scope = taskOnly ? "task:" + selected : "all";
  const events = taskOnly ? session.trace.filter((event) => event.taskId === selected) : session.trace;
  if (trace.dataset.session !== session.id || Number(trace.dataset.latest) !== newest || trace.dataset.scope !== scope) {
    trace.replaceChildren(...events.map((event) => {
      const item = document.createElement("li");
      item.dataset.kind = event.kind;
      const line = element("div", "", "trace-line");
      line.append(element("span", String(event.seq).padStart(2, "0")), element("strong", event.title));
      item.append(line);
      if (event.detail) item.append(element("pre", event.detail));
      return item;
    }));
    trace.dataset.session = session.id;
    trace.dataset.latest = newest;
    trace.dataset.scope = scope;
    traceToBottom();
  }
  text("trace-count", (taskOnly ? events.length + " / " : "") + session.trace.length + " 条事件");
  byId("trace-empty").hidden = events.length > 0;
  text("trace-empty", taskOnly ? "当前任务暂无记录。" : "等待第一条操作。");
  byId("checks").replaceChildren(...session.checks.map((check) => {
    const item = document.createElement("li");
    const heading = element("div", "", "check-line");
    const badge = element("span", "", "pill");
    pill(badge, ...verdictLabels[check.verdict]);
    heading.append(element("strong", check.title), badge);
    item.append(heading, element("p", "期望 " + check.expected), element("p", "实际 " + check.actual));
    return item;
  }));
  byId("checks-empty").hidden = session.checks.length > 0;
}

function render() {
  const indicator = byId("connection");
  indicator.className = "connection " + (connected ? "online" : "offline");
  text("connection", connected ? "本地桥接已连接" : "本地桥接未连接");
  renderControls();
  if (!session) return;
  text("scenario-label", scenarioNames[session.scenario]);
  text("current-step", guide());
  pill(byId("process-tag"), ...(connected ? processLabels[session.processState] : ["进程状态待查询", "warn"]));
  text("exit-code", session.exitCode === null ? "" : "退出码 " + session.exitCode);
  text("clock", session.clock);
  pill(byId("verdict"), ...(session.scenario === "free" ? ["自由操作", ""] : verdictLabels[session.scenarioVerdict]));
  renderBoard();
  renderObservation();
  renderEvidence();
}

async function exchange(path, data, pending, update) {
  if (busy) return;
  busy = true;
  renderControls();
  notice(pending + "…");
  try {
    const options = data ? {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
    } : {};
    const response = await fetch(path, options);
    const body = await response.json();
    connected = true;
    offlineTaskId = null;
    const changed = body.session && body.session.id !== session?.id;
    if (body.session) session = body.session;
    if (changed) syncInputs();
    if (response.ok) update?.(body.result);
    notice(response.ok ? "" : body.error);
  } catch {
    connected = false;
    notice("无法连接本地桥接。恢复连接后请先刷新会话，确认上一步结果。");
  } finally {
    busy = false;
    render();
  }
}

function values() {
  return {
    taskId: byId("task-id").value, payload: byId("payload").value, worker: byId("worker").value,
    duration: byId("duration").value, delta: byId("delta").value,
    generation: byId("generation").value, result: byId("result").value,
  };
}

function perform(action, overrides = {}) {
  if (!session?.allowed.includes(action) || !connected || configChanged()) return;
  exchange("/api/session/actions", {
    sessionId: session.id, action, params: {...values(), ...overrides},
  }, actionNames[action], (result) => {
    if (result?.code === "CLAIMED") {
      const moved = byId("task-id").value !== result.task.id;
      byId("task-id").value = result.task.id;
      byId("payload").value = result.task.payload;
      byId("generation").value = result.task.generation;
      if (moved) byId("result").value = "处理完成";
    } else if (session.scenario === "lease" && session.leaseStep === 5) {
      byId("generation").value = session.leases.at(-1)?.generation ?? "2";
    }
  });
}

for (const button of actionButtons) {
  button.addEventListener("click", (event) => {
    if (event.detail <= 1) perform(button.dataset.action);
  });
}
byId("old-token").addEventListener("click", (event) => {
  const old = session?.leases.filter((lease) => lease.id === session.taskId).at(-2);
  if (old && event.detail <= 1) perform("complete", {generation: old.generation});
});
byId("scenario").addEventListener("change", () => { showConfig(); render(); });
byId("window").addEventListener("change", render);
byId("new-session").addEventListener("click", (event) => {
  if (!session || event.detail > 1) return;
  exchange("/api/session", {
    sessionId: session.id, scenario: byId("scenario").value, window: byId("window").value,
  }, "新建演示");
});
byId("refresh").addEventListener("click", () => exchange("/api/session", null, "刷新会话"));
byId("latest").addEventListener("click", traceToBottom);
byId("board").addEventListener("click", (event) => {
  const card = event.target.closest(".task-node");
  if (card) selectCard(card.dataset.taskId);
});
byId("trace-task-only").addEventListener("change", renderEvidence);
exchange("/api/session", null, "连接本地桥接");
