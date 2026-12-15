"use strict";
const $ = id => document.getElementById(id);
const esc = x => String(x ?? "—").replace(/[&<>"']/g, c => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;"
} [c]));
const decode = s => !s || s === "-" ? (s === "" ? "空串" : "—") : new TextDecoder().decode(Uint8Array.from(atob(s), x => x.charCodeAt(0)));
const labels = {
  SUBMIT: "提交",
  CLAIM: "领取",
  COMPLETE: "完成",
  QUERY: "查询",
  BATCH: "并行竞争",
  CRASH: "崩溃",
  RESTART: "重启",
  DELIVER: "请求交付",
  DECIDE: "业务决策",
  APPEND: "追加日志",
  SYNC: "同步确认",
  APPLY: "应用变更",
  SEND: "生成响应",
  RECEIVE: "响应投递",
  TIMEOUT: "等待超时",
  RECOVER: "恢复日志",
  RECEIVE_RESUME: "延迟续投",
  DELIVER_RESUME: "请求续投"
};
const phases = ["DELIVER", "DECIDE", "APPEND", "SYNC", "APPLY", "SEND", "RECEIVE", "TIMEOUT", "CRASH", "RESTART", "RECOVER", "RECEIVE_RESUME"];
const lanes = ["客户端", "传输层", "Broker", "存储层"],
  colors = ["#146b9f", "#7051bb", "#285acf", "#087962"];
const pair = (k, v) => '<div class="pair"><span>' + esc(k) + '</span><b>' + esc(v) + '</b></div>';
const option = (v, s = v) => '<option value="' + esc(v) + '">' + esc(s) + '</option>';
const link = (n, s) => '<button data-jump="' + n + '">' + esc(s) + '</button>';
let run = null,
  presets = {},
  draft = [],
  pos = 0,
  busy = false,
  auto = false,
  timer, playing = false,
  client = false,
  task = null,
  edit = [],
  title = "",
  editing = false;
const active = () => run && !run.report;
const selected = () => run?.events[pos - 1];
const speed = () => 620 / parseFloat($("speed").value);
const error = msg => {
  $("message").hidden = !msg;
  $("message").textContent = msg
};
$("point").innerHTML = phases.map(x => option(x, labels[x] + " 后")).join("");
$("point").value = "SYNC";

// 接口只提交运行标识和执行游标，历史浏览位置不作为控制凭据。
async function api(body) {
  const res = await fetch("/api/sim", body ? {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(body)
  } : {});
  const data = await res.json();
  if (!res.ok) throw Error(data.error || "请求失败");
  return data;
}

function pause() {
  auto = false;
  playing = false;
  clearTimeout(timer)
}
// 刷新时先恢复服务端运行，没有运行时才载入本地草稿。
function loadDraft() {
  const saved = localStorage.getItem("pqrt-sim-draft");
  if (saved) {
    try {
      draft = JSON.parse(saved);
      title = "自定义草稿";
      return
    } catch {}
  }
  title = Object.keys(presets)[0];
  draft = structuredClone(presets[title]);
}
async function sync() {
  if (busy) return;
  pause();
  busy = true;
  try {
    const data = await api();
    presets = data.presets;
    run = data.run;
    if (run) {
      draft = run.case;
      title = Object.keys(presets).find(k => JSON.stringify(presets[k]) === JSON.stringify(draft)) || "自定义草稿"
    } else loadDraft();
    pos = run?.cursor || 0;
    task = null;
    editing = false;
    error("");
    $("connection").textContent = "● 本地已连接";
  } catch (e) {
    error(e.message);
    $("connection").textContent = "连接失败"
  } finally {
    busy = false;
    render()
  }
}
// 连续执行按真实事件逐次推进，暂停只停止下一次请求。
async function act(op, extra = {}) {
  if (busy) return;
  clearTimeout(timer);
  playing = false;
  busy = true;
  error("");
  controls();
  try {
    const data = await api({
      id: run?.id ?? null,
      cursor: run?.cursor ?? 0,
      op,
      point: $("point").value,
      time: $("time").value,
      ...extra
    });
    run = data.run;
    draft = run.case;
    editing = false;
    pos = run.cursor;
    task = null;
    if (run.report) {
      auto = false;
      if (run.report.cursor) pos = run.report.cursor
    }
  } catch (e) {
    auto = false;
    error(e.message);
    return false
  } finally {
    busy = false;
    render()
  }
  if (auto && active()) timer = setTimeout(() => act("step"), speed());
  return true;
}
// 回看历史时锁定执行按钮，保留播放和返回最新。
function controls() {
  const live = active() && pos === run.cursor;
  for (const id of ["step", "route", "finish", "until", "break"]) $(id).disabled = !live || busy || auto;
  $("play").disabled = !live || busy && !auto;
  $("play").textContent = auto ? "Ⅱ 暂停" : "▶ 继续";
  $("stop").disabled = !active() || busy;
  $("create").disabled = !!active() || busy || !draft.length;
  $("create").textContent = run?.report ? "重新运行" : "创建运行";
  for (const id of ["edit", "preset", "import"]) $(id).disabled = !!active() || busy;
  $("export").disabled = !run?.exportable || editing || busy;
  $("edit").textContent = run?.report && !editing ? "复制编辑" : "编辑路线";
  for (const id of ["slider", "back", "forward", "replay", "latest", "prevFault"]) $(id).disabled = !run?.cursor || busy || auto || editing;
  $("replay").textContent = playing ? "暂停" : "播放";
  $("back").disabled ||= pos <= 1;
  $("forward").disabled ||= pos >= run?.cursor;
  $("state").textContent = editing || !run ? "编辑中" : pos < run.cursor ? "历史回放" : run.report ? "已结束" : auto ? "运行中" : "已暂停";
}

function jump(n) {
  if (!run || busy || editing) return;
  pause();
  pos = Math.max(1, Math.min(n, run.cursor));
  task = null;
  render()
}

function tick() {
  if (!playing) return;
  if (pos < run.cursor) pos++;
  if (pos >= run.cursor) playing = false;
  task = null;
  render();
  if (playing) timer = setTimeout(tick, speed())
}
$("refresh").onclick = sync;
$("create").onclick = () => {
  pause();
  act("create", {
    case: draft
  })
};
for (const op of ["step", "route", "break", "until", "finish", "stop"]) $(op).onclick = () => {
  pause();
  act(op === "finish" ? "run" : op)
};
$("play").onclick = () => {
  if (auto) {
    pause();
    controls()
  } else {
    auto = true;
    act("step")
  }
};
$("slider").oninput = e => jump(+e.target.value);
$("replay").onclick = () => {
  if (playing) {
    pause();
    controls();
    return
  }
  if (pos >= run.cursor) pos = 0;
  playing = true;
  tick()
};
$("back").onclick = () => jump(pos - 1);
$("forward").onclick = () => jump(pos + 1);
$("latest").onclick = () => jump(run.cursor);
$("prevFault").onclick = () => {
  const hits = run.events.filter(abnormal);
  const hit = hits.find(e => e.cursor > pos) || hits[0];
  if (hit) jump(hit.cursor);
  else error("当前记录还没有故障或超时事件")
};
$("tasks").onclick = () => {
  client = false;
  render()
};
$("clients").onclick = () => {
  client = true;
  task = null;
  render()
};
document.addEventListener("click", e => {
  const btn = e.target.closest("[data-jump]");
  if (btn) jump(+btn.dataset.jump)
});
$("preset").onchange = e => {
  pause();
  title = e.target.value;
  draft = title === "自定义草稿" ? JSON.parse(localStorage.getItem("pqrt-sim-draft")) : structuredClone(presets[title]);
  editing = true;
  pos = 0;
  task = null;
  error("");
  render();
};
// 导入由服务端再次校验摘要和命令。下载只读已封存的包。
$("export").onclick = async () => {
  try {
    const r = await fetch("/api/sim/export");
    const data = await r.json(),
      obj = data.bundle;
    if (!obj || data.id !== run.id) throw Error("运行已更新，请刷新");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(obj)], {
      type: "application/json"
    }));
    a.download = "pqrt-" + run.id.slice(0, 8) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  } catch (e) {
    error(e.message)
  }
};
$("import").onclick = () => $("file").click();
$("file").onchange = async e => {
  try {
    const f = e.target.files[0];
    if (!f) return;
    if (f.size > 16777216) throw Error("复现包超过 16 MiB");
    const bundle = JSON.parse(await f.text());
    if (bundle?.schema !== "pqrt.replay/1" || bundle.model !== "1.0.17") throw Error("复现包版本不兼容");
    if (await act("create", {bundle})) {
      title = "导入复现包";
      await act("run")
    }
  } catch (err) {
    error(err.message)
  } finally {
    e.target.value = ""
  }
};

function abnormal(e) {
  return e.snapshot?.state === "RECOVERY_ERROR" || e.fault || ["CRASH", "TIMEOUT"].includes(e.kind) || ["INVALIDATED", "DROPPED", "LATE", "OUTCOME_UNKNOWN", "STALE_LEASE", "DOWN"].includes(e.outcome[0])
}

function lane(e) {
  return e.fault || e.kind === "DELIVER" || ["DROPPED", "DELAYED"].includes(e.outcome[0]) ? 1 : ["APPEND", "SYNC", "RECOVER"].includes(e.kind) ? 3 : ["RECEIVE", "RECEIVE_RESUME", "TIMEOUT"].includes(e.kind) ? 0 : 2
}
// 每列是一个已执行事件；同一时刻仍保留独立游标。
function timeline(r, e) {
  const host = $("timeline"),
    prev = host.scrollLeft;
  let html = '<div class="lanes">' + ["虚拟时间", ...lanes].map(x => '<div class="axis">' + x + '</div>').join("");
  const list = r?.events.length ? r.events : phases.slice(0, 7).map((kind, i) => ({
    kind,
    cursor: i + 1,
    outcome: [],
    preview: true
  }));
  for (const item of list) {
    const row = lane(item),
      chosen = item === e,
      cl = chosen ? "selected" : e && item.attempt !== "0" && e.attempt === item.attempt ? "related" : "";
    html += '<div class="' + cl + '">' + (item.preview ? "预览" : '#' + item.cursor + ' · t=' + esc(item.time)) + '</div>';
    for (let j = 0; j < 4; j++) {
      const caption = item.snapshot?.state === "RECOVERY_ERROR" ? "CRC ERROR" : item.fault?.action || item.outcome[0] || item.kind;
      html += '<div class="rail ' + cl + '">' + (j === row ? '<button class="event ' + (chosen ? "active" : "") + '" ' + (item.preview ? "disabled" : 'data-jump="' + item.cursor + '"') + '>' + esc(labels[item.kind] || item.kind) + '<span>' + esc(caption) + '</span></button>' : "") + '</div>';
    }
  }
  host.innerHTML = html + "</div>";
  host.querySelectorAll(".event").forEach((b, i) => b.style.setProperty("--c", abnormal(list[i]) ? "#b7422a" : colors[lane(list[i])]));
  // 只连接同一次尝试的相邻证据，避免把并行客户端误画为同一条因果链。
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg"),
    last = new Map();
  svg.setAttribute("width", list.length * 108);
  svg.setAttribute("height", 212);
  list.forEach((item, i) => {
    const id = item.attempt || "preview",
      x = i * 108 + 54,
      y = lane(item) * 53 + 26;
    if (id === "0") return;
    if (last.has(id)) {
      const [left, top] = last.get(id), path = document.createElementNS(svg.namespaceURI, "path");
      path.setAttribute("d", "M" + left + " " + top + " C" + (left + 70) + " " + top + " " + (x - 70) + " " + y + " " + x + " " + y);
      path.setAttribute("stroke", id === e?.attempt ? "#6085c5" : "#b4c4d7");
      svg.append(path);
    }
    last.set(id, [x, y]);
  });
  host.firstChild.append(svg);
  host.scrollLeft = prev;
  const here = host.querySelector(".event.active");
  if (here) {
    const x = here.getBoundingClientRect().left - host.getBoundingClientRect().left;
    if (x < 85 || x > host.clientWidth - 110) host.scrollLeft += x - host.clientWidth * .55
  }
}
// 业务步骤覆盖多个事件，回看时只跳到该步已执行的最后一帧。
function routeView(r) {
  let start = 0;
  $("steps").innerHTML = draft.map(([time, op, ...args], i) => {
    const end = r?.ends[i],
      begin = start + 1;
    start = end;
    const info = op === "BATCH" ? args[0].length + " 个请求" : args[0] ?? "";
    const fault = op === "BATCH" ? args[0].map(x => x.at(-1)?.network).filter(Boolean).join(" ") : args.at(-1)?.network || args.at(-1)?.fault;
    return '<button class="node ' + (end <= pos ? "done " : "") + (pos >= begin && pos <= end ? "active" : "") + '" ' + (r && r.cursor >= begin ? 'data-jump="' + Math.min(end, r.cursor) + '"' : "") + '><i>' + (end <= pos ? "✓" : i + 1) + '</i><span>' + labels[op] + ' ' + esc(info) + '<small>t = ' + esc(time) + '　' + op + '</small>' + (fault ? '<em>' + esc(fault) + '</em>' : "") + '</span></button>'
  }).join("");
  $("notes").textContent = r ? "运行 " + r.id.slice(0, 8) + " · 路线结束后自动查询各任务。" : "左侧为路线草稿。创建运行后单步查看真实事件，或运行到断点。";
}
// 只读取当前帧。用任务标识关联前后位置，租约及客户端等待状态分别展示。
function board(e) {
  const snap = e?.snapshot,
    tasks = snap?.tasks || [],
    b = $("board"),
    old = new Map([...b.querySelectorAll("[data-task]")].map(el => [el.dataset.task, el.getBoundingClientRect()]));
  $("tasks").classList.toggle("active", !client);
  $("clients").classList.toggle("active", client);
  b.classList.toggle("client", client);
  $("broker").textContent = snap ? snap.state + " · " + snap.waiting + " 等待" : "等待运行";
  if (client) {
    b.innerHTML = Object.entries(snap?.clients || {}).map(([id, c]) => '<button class="token" data-client="' + id + '">尝试 ' + id + ' · ' + esc(c.response?.[0] || ({
      WAITING: "等待中",
      TIMED_OUT: "已超时"
    } [c.state])) + '</button>').join("") || '<div class="empty">尚无客户端请求</div>';
    b.querySelectorAll("button").forEach(el => el.onclick = () => jump(run.events.slice(0, pos).reverse().find(x => x.attempt === el.dataset.client)?.cursor || pos));
  } else if (["DOWN", "RECOVERING", "RECOVERY_ERROR"].includes(snap?.state)) b.innerHTML = '<div class="empty">Broker 暂不可用 · 任务表尚未恢复</div>';
  else {
    b.innerHTML = ["READY", "LEASED", "DONE"].map((state, i) => {
      const items = tasks.filter(x => x.state === state);
      return '<div class="zone"><b>' + ["待领取", "已领取", "已完成"][i] + " · " + items.length + '</b>' + items.map(t => '<button data-task="' + esc(t.id_b64) + '" class="token ' + (task === t.id_b64 ? "active" : "") + '">' + esc(decode(t.id_b64)) + (i === 1 ? " / " + esc(decode(t.owner_b64)) : "") + '</button>').join("") + '</div>'
    }).join("");
    b.querySelectorAll(".token").forEach(el => {
      const before = old.get(el.dataset.task),
        after = el.getBoundingClientRect();
      if (before && !matchMedia("(prefers-reduced-motion: reduce)").matches) el.animate([{
        transform: "translate(" + (before.left - after.left) + "px," + (before.top - after.top) + "px)"
      }, {
        transform: "none"
      }], {
        duration: 300
      });
      el.onclick = () => {
        task = task === el.dataset.task ? null : el.dataset.task;
        render()
      }
    })
  }
  $("bytes").innerHTML = ["visible", "retained", "synced", "truncated"].map((k, i) => '<span>' + ["可见", "崩溃保留", "已同步", "截断"][i] + ' <b>' + esc(snap?.storage[k] ?? 0) + ' B</b></span>').join("");
}

// 从事件关联父回调、同一次尝试及断言证据。
function inspect(r, e) {
  const t = e?.snapshot.tasks.find(x => x.id_b64 === task);
  $("eventid").textContent = e ? "ID " + e.id : "";
  const parent = r?.events.find(x => x.id === e?.parent);
  let info = '<div class="empty">选择一个事件或任务查看证据</div>';
  if (e) {
    const related = r.events.filter(x => e.attempt !== "0" && x.attempt === e.attempt);
    info = '<h3>' + esc(labels[e.kind] || e.kind) + '</h3>' + pair("类型", e.kind) + pair("尝试", e.attempt) + pair("已同步记录", e.confirmed) + pair("结果", e.outcome.join(" ") || "—");
    if (e.fault) info += '<p class="warn">' + esc(e.fault.direction + " · " + e.fault.action + " · " + e.fault.name) + '</p>';
    if (e.snapshot.state === "RECOVERY_ERROR") info += '<p class="fail">完整帧校验失败 · 已拒绝服务</p>';
    if (parent) info += link(parent.cursor, "↑ 父事件 #" + parent.cursor + " " + parent.kind);
    if (related.length) info += '<p>同一尝试</p>' + related.map(x => link(x.cursor, "#" + x.cursor + " " + (x.outcome[0] || labels[x.kind]))).join("");
  }
  if (t) {
    // 完成响应没有任务 ID，按对应的请求定位。领取操作使用返回的任务 ID。
    const requests = draft.flatMap(([,op,...args]) => op === "BATCH" ? args[0] :
      ["CRASH","RESTART"].includes(op) ? [] : [[op,...args]]);
    const related = r.events.filter(x => {
      if (x.kind !== "SEND") return false;
      const [op,id] = requests[Number(x.attempt)-1] || [];
      if (op && op !== "CLAIM") return id === decode(t.id_b64);
      return x.outcome[0] === "FOUND" ? x.outcome[2] === t.id_b64 :
        x.outcome[0] === "CLAIMED" && x.outcome[1] === t.id_b64;
    });
    info = '<h3>任务 ' + esc(decode(t.id_b64)) + '</h3>' + pair("状态", t.state) + pair("代次", t.generation) + pair("持有者", decode(t.owner_b64)) + pair("租约截止", t.deadline) + pair("内容", decode(t.payload_b64)) + pair("结果", decode(t.result_b64)) + '<p>关联尝试</p>' + related.map(x => link(x.cursor, "#" + x.cursor + " " + x.outcome[0])).join("");
  }
  $("details").innerHTML = info;
  const result = r?.report,
    align = r?.alignment;
  $("verdict").innerHTML = result ? '<span class="' + (result.verdict === "PASS" ? "pass" : result.verdict === "FAIL" ? "fail" : "warn") + '">' + result.verdict + '</span> ' + r.cursor + ' 个事件' +
    (result.cursor ? '<p>' + link(result.cursor, "定位首差异 #" + result.cursor) + '</p>' + pair("断言", result.assertion) + pair("字段", result.field) + pair("期望", result.expected) + pair("实际", result.actual) : "") +
    (result.reasons || []).map(x => '<p>' + esc(x) + '</p>').join("") + (align ? '<p class="' + (align.match ? "pass" : "fail") + '">' + (align.match ? "重执行一致" : "重执行不一致 · " + esc(align.section)) + '</p>' + (align.cursor ? link(align.cursor, "差异 #" + align.cursor) : "") : "") +
    r.rules.map(x => pair(x.target, x.status)).join("") : '<small>执行结束后，独立模型核对业务响应、任务快照与同步记录。</small>';
}
// 统一切换实时边界、历史游标和待编辑路线。
function render() {
  const r = editing ? null : run,
    e = r?.events[pos - 1];
  $("preset").innerHTML = [...new Set([...Object.keys(presets), ...(localStorage.getItem("pqrt-sim-draft") ? ["自定义草稿"] : []), title])].map(x => option(x)).join("");
  $("preset").value = title;
  $("metrics").innerHTML = '全局 <b>t=' + esc(e?.time ?? 0) + '</b> Broker <b>#' + esc(e?.epoch ?? 1) + '</b> 租约 <b>t=' + esc(e?.snapshot.lease_time ?? 0) + '</b>';
  $("cursor").textContent = r ? "#" + pos + " / " + r.cursor : "流程预览";
  $("progress").textContent = r ? "已执行 " + r.cursor + " / " + r.total : "尚未创建";
  $("slider").min = r?.cursor ? 1 : 0;
  $("slider").max = r?.cursor || 0;
  $("slider").value = pos;
  routeView(r);
  timeline(r, e);
  board(e);
  inspect(r, e);
  controls();
  const area = $("candidates"),
    now = r && pos === r.cursor;
  area.innerHTML = now && r.next ? '<span class="badge">下一事件 t=' + r.next[0] + ' · ' + esc(r.next[2]) + ' #' + r.next[1] + '</span>' : "";
  if (now && r.choices.length) area.innerHTML += r.choices.map((x, i) => '<button data-first="' + (i + 1) + '">先交付 ' + esc(x) + '</button>').join("");
  else area.innerHTML += (e?.snapshot.candidates || []).map(c => '<small>#' + c.id + ' ' + esc(c.kind) + ' @' + c.time + '</small>').join("");
  if (!area.innerHTML) area.innerHTML = '<small>' + (r?.report ? "已结束" : "执行后显示下一时间片候选，同刻竞争可选择先交付者。") + '</small>';
  area.querySelectorAll("button").forEach(el => {
    el.disabled = busy || auto;
    el.onclick = () => act("step", {
      first: +el.dataset.first
    })
  });
}
// 结构化编辑器将每个业务节点（含批内子请求）映射回共享场景格式。
const defaults = {
  SUBMIT: ["A", "payload"],
  CLAIM: ["W1", 10],
  QUERY: ["A"],
  COMPLETE: ["A", 1, "done"],
  CRASH: [],
  RESTART: [],
  BATCH: [
    [
      ["CLAIM", "W1", 10],
      ["CLAIM", "W2", 10]
    ], {}
  ]
};
const fieldNames = {
  SUBMIT: ["任务 ID", "内容"],
  CLAIM: ["Worker", "租期"],
  QUERY: ["任务 ID"],
  COMPLETE: ["任务 ID", "代次", "结果"]
};

function field(host, name, value, save, options) {
  const label = document.createElement("label"),
    control = document.createElement(options ? "select" : "input");
  label.textContent = name;
  label.append(control);
  host.append(label);
  if (options) control.innerHTML = options.map(x => option(x, labels[x] || x || "无")).join("");
  else if (typeof value === "number") {
    control.type = "number";
    control.min = 0;
    control.required = true
  }
  control.value = value;
  control.oninput = () => save(typeof value === "number" ? control.valueAsNumber : control.value);
  if (options) control.onchange = drawForm;
}

function btn(host, s, cb) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = s;
  b.onclick = () => {
    cb();
    drawForm()
  };
  host.append(b)
}

function row(host, list, i, sub = false) {
  const item = list[i],
    a = sub ? 0 : 1,
    op = item[a],
    div = document.createElement("div");
  div.className = "row";
  host.append(div);
  div.innerHTML = '<span class="num">' + (i + 1) + '</span>';
  if (!sub) field(div, "时刻", item[0], v => item[0] = v);
  field(div, "操作", op, v => item.splice(a, item.length, v, ...structuredClone(defaults[v])), Object.keys(sub ? fieldNames : defaults));
  if (op === "BATCH") {
    const items = item[2],
      order = item[3] ??= {};
    for (const k of ["deliver", "receive"]) field(div, k === "deliver" ? "交付顺序" : "接收顺序", (order[k] || []).join(","), v => {
      if (v) order[k] = v.split(/[,，]/).map(Number);
      else delete order[k]
    });
    field(div, "同步后崩溃序号", order.crash_after_sync || 0, v => {
      if (v) order.crash_after_sync = v;
      else delete order.crash_after_sync
    });
    btn(div, "＋ 请求", () => items.push(["QUERY", "A"]));
  } else if (op === "RESTART") {
    field(div, "损坏帧序号（0 关闭）", item[2] || 0, v => {
      item.length = 2;
      if (v) item.push(v)
    });
  } else if (fieldNames[op]) {
    const keys = fieldNames[op],
      end = a + 1 + keys.length;
    keys.forEach((key, j) => field(div, key, item[a + 1 + j], v => item[a + 1 + j] = v));
    const cfg = item[end] ??= {};

    function set(k, v) {
      if (v) cfg[k] = v;
      else delete cfg[k]
    }
    field(div, "传输故障", cfg.network || "", v => {
      set("network", v);
      delete cfg.window;
      delete cfg.first;
      delete cfg.delay;
      if (v.startsWith("DROP")) cfg.timeout ||= 3;
      if (v === "DELAY_RESPONSE") cfg.delay = 1
    }, ["", "DROP_REQUEST", "DROP_RESPONSE", "DELAY_RESPONSE", "COPY_RESPONSE"]);
    field(div, "超时", cfg.timeout || 0, v => set("timeout", v));
    if (["DELAY_RESPONSE", "COPY_RESPONSE"].includes(cfg.network)) field(div, "延迟", cfg.delay || 0, v => set("delay", v));
    if (sub) field(div, "在途延迟", cfg.deliver_after || 0, v => set("deliver_after", v));
    else {
      if (cfg.network === "DELAY_RESPONSE") field(div, "同刻优先", cfg.first || "", v => set("first", v), ["", "TIMEOUT", "RECEIVE"]);
      if (cfg.network?.startsWith("DROP")) field(div, "投递,崩溃,重启", (cfg.window || []).join(","), v => set("window", v ? v.split(/[,，]/).map(Number) : null));
      field(div, "存储故障", cfg.fault || "", v => set("fault", v), ["", "PARTIAL_CRASH", "CRASH_KEEP", "CRASH_DROP", "SYNC_ERROR_KEEP", "SYNC_ERROR_DROP"]);
      field(div, "预期响应（可选）", cfg.expect || "", v => set("expect", v.trim().toUpperCase()));
    }
  }
  if (i) btn(div, "↑", () => list.splice(i - 1, 0, ...list.splice(i, 1)));
  btn(div, "删除", () => list.splice(i, 1));
  if (op === "BATCH") {
    const group = document.createElement("div");
    group.className = "sub";
    div.append(group);
    item[2].forEach((_, j) => row(group, item[2], j, true))
  }
}

function drawForm() {
  $("rows").replaceChildren();
  edit.forEach((_, i) => row($("rows"), edit, i))
}
$("edit").onclick = () => {
  pause();
  edit = structuredClone(draft);
  drawForm();
  $("invalid").textContent = "";
  $("editor").showModal()
};
$("cancel").onclick = () => $("editor").close();

function appendStep(op) {
  edit.push([(edit.at(-1)?.[0] ?? -1) + 1, op, ...structuredClone(defaults[op])]);
  drawForm();
  $("rows").scrollTop = $("rows").scrollHeight
}
$("add").onclick = () => appendStep("SUBMIT");
$("batch").onclick = () => appendStep("BATCH");
$("draft").onsubmit = async e => {
  e.preventDefault();
  if (!edit.length) {
    $("invalid").textContent = "至少添加一个步骤";
    return
  }
  const candidate = structuredClone(edit);
  try {
    await api({op:"validate", case:candidate});
  } catch (err) {
    $("invalid").textContent = err.message;
    return;
  }
  draft = candidate;
  editing = true;
  pos = 0;
  task = null;
  title = "自定义草稿";
  localStorage.setItem("pqrt-sim-draft", JSON.stringify(draft));
  $("editor").close();
  render()
};
window.addEventListener("resize", () => {
  if (run && !editing) timeline(run, selected())
});
sync();
