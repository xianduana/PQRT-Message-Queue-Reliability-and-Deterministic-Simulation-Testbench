"use strict";

(() => {
  const storageKey = "pqrt.pipeline.draft.v1";
  const stateLabels = {
    READY: "待领取", LEASED: "已领取", DONE: "已完成", NOT_FOUND: "确认不存在", PENDING: "等待确认",
  };
  const fieldLabels = {
    taskId: "任务 ID", payload: "任务内容", result: "完成结果", code: "响应", generation: "代次",
    state: "任务状态", now: "逻辑时间", exitCode: "退出码", worker: "工作者", duration: "租期", delta: "推进量",
  };
  const statuses = {
    ...verdictLabels, PENDING: ["未执行", ""], RUNNING: ["运行已开始", "info"], STOPPED: ["已结束", "warn"],
  };
  const defaults = {
    submit: {taskId: "task-a", payload: "payload"}, claim: {worker: "worker-a", duration: "10"},
    advance: {delta: "2"}, complete: {taskId: "task-a", generation: "latest", result: "done"},
    query: {taskId: "task-a"},
  };
  const flowAreas = {
    PENDING: ["入口", "等待队列确认"],
    READY: ["待领取队列", "Ready"], LEASED: ["工作区", "Leased"], DONE: ["完成区", "Done"],
    NOT_FOUND: ["未查到的任务", "Not found"],
  };
  let catalog, draft, run;
  let mode = "draft";
  let selected = 0;
  let taskId;
  let executing = false;
  let auto = false;
  let follow = true;
  let synchronized = false;
  const replay = new PipelineReplay((animate) => {
    const frame = replay.current;
    if (frame && frame.stepIndex !== selected) {
      selected = frame.stepIndex;
      taskId = null;
      renderFlow();
      renderInspector();
      keepNodeInView(selected);
    }
    if (animate !== undefined) renderBoard(animate);
    renderPlayer();
  });

  const activeRun = () => ["PENDING", "RUNNING"].includes(run?.status);
  const canEdit = () => mode === "draft" && !activeRun() && !executing;
  const nodes = () => mode === "run" ? run.steps : draft.steps;
  const newNode = (action) => ({
    action, params: {...defaults[action]}, expect: {code: catalog.actions[action][1][0]},
  });
  const framesFor = (index) => mode === "run" ? buildPipelineFrames(run, index) : [];
  const frameDelay = (base) => base / Number(byId("pipe-speed").value);

  function keepNodeInView(index) {
    const flow = byId("pipe-flow");
    const block = flow.children[index]?.getBoundingClientRect();
    if (!block) return;
    const canvas = flow.parentElement;
    const bounds = canvas.getBoundingClientRect();
    if (block.right > bounds.right) canvas.scrollLeft += block.right - bounds.right + 16;
    if (block.left < bounds.left) canvas.scrollLeft -= bounds.left - block.left + 16;
  }

  function showStepEnd() {
    const frames = framesFor(selected);
    replay.load(frames, frames.length - 1);
  }

  function message(value = "") {
    text("pipe-message", value);
    byId("pipe-message").hidden = !value;
  }

  function loadDraft() {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey));
      if (typeof saved?.title === "string" && Array.isArray(saved.steps) && saved.steps.length &&
          saved.steps.length <= catalog.maxSteps &&
          saved.steps.every((node) => Object.hasOwn(catalog.actions, node?.action) && node.params && node.expect)) return saved;
    } catch {
      // 本机禁用浏览器存储时，仍可使用当前页面草稿。
    }
    return {title: "自定义测试路线", steps: [newNode("start")]};
  }

  function saveDraft() {
    try {
      localStorage.setItem(storageKey, JSON.stringify(draft));
    } catch {
      message("浏览器无法保存草稿，本次编辑仍可在当前页面使用。");
    }
  }

  function changeMode(next) {
    mode = next;
    selected = next === "run" ? Math.max(0, run.results.length - 1) : 0;
    taskId = null;
    follow = true;
    showStepEnd();
    render();
  }

  function concise(node) {
    const params = node.params;
    if (params.hook) return params.crashOn + " · " + catalog.hooks[params.hook];
    if (params.taskId) return params.taskId + (params.generation ? " · " + params.generation : "");
    if (params.worker) return params.worker + " · 租期 " + params.duration;
    if (params.delta) return "+" + params.delta + " 时间单位";
    return node.action === "restart" ? "重新读取日志" : node.action === "start" ? "新日志" : "进程退出";
  }

  function renderFlow() {
    const strip = byId("pipe-flow");
    const focused = strip.contains(document.activeElement) && document.activeElement.dataset.index;
    const slots = nodes().map((node, index) => {
      const slot = document.createElement("li");
      const result = mode === "run" ? run.results[index] : null;
      const block = element("button", "", "pipe-node");
      block.type = "button";
      block.dataset.index = index;
      block.dataset.kind = node.action;
      block.setAttribute("aria-pressed", String(selected === index));
      const header = element("span", "", "pipe-node-header");
      const badge = element("span", "", "pill");
      if (result) pill(badge, ...statuses[result.verdict]);
      else if (mode === "run") pill(badge, index === run.results.length && executing && activeRun() ? "执行中" : "未执行");
      else pill(badge, node.params.hook || node.action === "terminate" ? "故障" : "步骤", node.params.hook || node.action === "terminate" ? "warn" : "");
      header.append(element("span", String(index + 1).padStart(2, "0"), "pipe-number"), badge);
      const responseCode = result?.actual.code ?? node.expect.code;
      const outcome = element("code", responseCode);
      if (["NO_RESPONSE", "TERMINATED", "STALE_LEASE", "CONFLICT"].includes(responseCode)) {
        outcome.dataset.tone = "warn";
      }
      block.append(header, element("strong", catalog.actions[node.action][0]),
        element("span", concise(node), "pipe-node-summary"), outcome);
      block.addEventListener("click", () => {
        selected = index;
        taskId = null;
        follow = false;
        showStepEnd();
        render();
      });
      slot.append(block);
      return slot;
    });
    strip.replaceChildren(...slots);
    if (focused !== false && focused !== undefined) strip.querySelector('[data-index="' + focused + '"]')?.focus({preventScroll: true});
  }

  function setField(target, key, value, optional = false) {
    if (optional && value === "") delete target[key];
    else target[key] = value;
    saveDraft();
    renderFlow();
  }

  function field(root, title, options, value, change, {multiline = false, optional = false, placeholder = ""} = {}) {
    const control = document.createElement(options ? "select" : multiline ? "textarea" : "input");
    if (options) {
      for (const [key, label] of options) control.add(new Option(label, key));
    } else {
      control.autocomplete = "off";
      control.placeholder = placeholder;
      if (multiline) control.rows = 2;
    }
    control.value = value ?? "";
    control.required = !optional;
    control.addEventListener(options ? "change" : "input", () => change(control.value));
    const label = element("label", title);
    label.append(control);
    root.append(label);
  }

  function editor(root, node) {
    const {action, params, expect} = node;
    if (selected > 0) {
      field(root, "操作", Object.entries(catalog.actions).filter(([key]) => key !== "start")
        .map(([key, [label]]) => [key, label]), action, (value) => {
        draft.steps[selected] = newNode(value);
        saveDraft();
        render();
        root.querySelector("select")?.focus();
      });
    }
    if (action === "start" || action === "restart") {
      field(root, "故障窗口", [["", "正常启动"], ...Object.entries(catalog.hooks)], params.hook, (value) => {
        setField(params, "hook", value, true);
        if (value) setField(params, "crashOn", params.crashOn ?? "SUBMIT");
        renderInspector();
        root.querySelectorAll("select")[selected === 0 ? 0 : 1]?.focus();
      }, {optional: true});
      if (params.hook) field(root, "触发操作", ["SUBMIT", "CLAIM", "COMPLETE"].map((name) => [name, name]),
        params.crashOn, (value) => setField(params, "crashOn", value));
    }
    for (const [name, value] of Object.entries(params)) {
      if (name === "hook" || name === "crashOn") continue;
      field(root, fieldLabels[name], null, value, (input) => setField(params, name, input), {
        multiline: ["payload", "result"].includes(name), placeholder: name === "generation" ? "latest 或数字" : "",
      });
    }
    field(root, "预期响应", catalog.actions[action][1].map((code) => [
      code, code === "FOUND_OR_NOT_FOUND" ? "FOUND 或 NOT_FOUND" : code,
    ]), expect.code, (value) => {
      node.expect = {code: value};
      saveDraft();
      render();
      [...root.querySelectorAll("select")].find((input) => input.parentElement.firstChild.textContent === "预期响应")?.focus();
    });
    const found = ["FOUND", "FOUND_OR_NOT_FOUND"].includes(expect.code);
    if (found) field(root, "预期任务状态", [["", "不限"], ...Object.entries(stateLabels).slice(0, 3)],
      expect.state, (value) => setField(expect, "state", value, true), {optional: true});
    const fields = found ? ["generation", "payload", "result"] : expect.code === "CLAIMED" ?
      ["taskId", "generation"] : expect.code === "TIME_ADVANCED" ? ["now"] : [];
    if (action === "submit" && ["CREATED", "DUPLICATE"].includes(expect.code)) fields.push("taskId");
    for (const name of fields) {
      const label = "预期" + fieldLabels[name] + "（可选）";
      if (["payload", "result"].includes(name)) {
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = Object.hasOwn(expect, name);
        const toggle = element("label", "校验" + fieldLabels[name], "pipe-check");
        toggle.prepend(checkbox);
        root.append(toggle);
        checkbox.addEventListener("change", () => {
          setField(expect, name, "", !checkbox.checked);
          renderInspector();
          const refreshed = [...root.querySelectorAll(".pipe-check")].find((item) => item.textContent === toggle.textContent);
          refreshed?.querySelector("input").focus();
        });
        if (!checkbox.checked) continue;
      }
      field(root, label, null, expect[name], (value) => setField(expect, name, value, !["payload", "result"].includes(name)),
        {optional: true, multiline: ["payload", "result"].includes(name)});
    }
    if (expect.code === "NO_RESPONSE") root.append(element("p", "同时检查钩子退出码 86。", "empty"));
  }

  function evidenceGroup(title, value) {
    const group = document.createElement("section");
    group.append(element("h3", title), element("pre", value));
    return group;
  }

  function fieldsAsText(values) {
    return Object.entries(values).filter(([, value]) => value !== null)
      .map(([key, value]) => (fieldLabels[key] ?? key) + "  " + (value === "" ? "（空）" : value)).join("\n");
  }

  function renderInspector() {
    const node = nodes()[selected];
    text("pipe-node-title", (selected + 1) + " · " + catalog.actions[node.action][0]);
    byId("pipe-node-actions").hidden = !canEdit();
    byId("pipe-add").disabled = draft.steps.length >= catalog.maxSteps;
    byId("pipe-up").disabled = selected < 2;
    byId("pipe-down").disabled = selected === 0 || selected >= draft.steps.length - 1;
    byId("pipe-delete").disabled = selected === 0;
    const root = byId("pipe-fields");
    root.replaceChildren();
    if (canEdit()) {
      editor(root, node);
      return;
    }
    const result = mode === "run" ? run.results[selected] : null;
    if (Object.keys(node.params).length) root.append(evidenceGroup("操作参数", fieldsAsText(node.params)));
    root.append(evidenceGroup("预期结果", fieldsAsText(node.expect)));
    if (!result) {
      root.append(element("p", "这一步尚未执行。", "empty"));
      return;
    }
    const badge = element("span", "", "pill");
    pill(badge, ...statuses[result.verdict]);
    root.append(badge, evidenceGroup("实际结果", fieldsAsText(result.actual)));
    if (result.reason) root.append(element("p", result.reason, "pipe-reason"));
    if (result.response.raw || result.response.detail) {
      root.append(evidenceGroup("响应原文", result.response.raw ?? result.response.detail));
    }
    const trace = document.createElement("details");
    trace.append(element("summary", "本步轨迹 · " + result.trace.length + " 条"));
    for (const event of result.trace) {
      trace.append(evidenceGroup(event.title, event.detail));
    }
    root.append(trace);
  }

  function taskButton(item, focused, changed) {
    const button = element("button", "", "task-node pipe-task-node");
    button.type = "button";
    button.dataset.taskId = item.taskId;
    button.setAttribute("aria-pressed", String(item.taskId === focused));
    const marker = element("span", "", "pipe-token-shape");
    marker.setAttribute("aria-hidden", "true");
    const label = element("span", "", "pipe-token-label");
    label.append(element("strong", item.taskId, "task-node-id"));
    if (item.task) label.append(element("small", "代次 " + item.task.generation));
    if (!item.fresh) label.append(element("small", item.task ? "上次查询" : "待查询", "pipe-token-stale"));
    if (changed.includes(item.taskId)) label.append(element("small", "本步更新", "pipe-updated"));
    button.dataset.fresh = String(item.fresh);
    button.append(marker, label);
    button.addEventListener("click", () => {
      taskId = item.taskId;
      follow = false;
      renderBoard();
      [...byId("pipe-board").querySelectorAll("button")].find((card) => card.dataset.taskId === taskId)?.focus({preventScroll: true});
    });
    return button;
  }

  function renderBoard(animate = false) {
    const result = mode === "run" ? run.results[selected] : null;
    const frame = replay.current?.stepIndex === selected ? replay.current : null;
    const board = byId("pipe-board");
    const detail = byId("pipe-task");
    const empty = byId("pipe-board-empty");
    const positions = animate ? pipelineTokenPositions(board) : null;
    board.replaceChildren();
    detail.replaceChildren();
    board.hidden = !result;
    detail.hidden = true;
    empty.hidden = Boolean(result);
    text("pipe-board-empty", "执行路线后，可播放节点内部的任务变化。");
    if (!result) return;
    const snapshot = frame ?? result;
    const exitCode = frame ? frame.exitCode : result.actual.exitCode;
    const process = result.actual.code === "NO_RESPONSE" && snapshot.processState === "exited" ? "异常退出" :
      processLabels[snapshot.processState][0];
    text("pipe-board-meta", process + (exitCode === null ? "" : " · 退出码 " + exitCode) +
      (snapshot.clock === null ? "" : " · 时间 " + snapshot.clock));
    const laneFor = (item) => item.task?.state ?? (item.fresh ? "NOT_FOUND" : "PENDING");
    const focused = taskId ?? snapshot.focus;
    const changed = !frame || frame.final ? result.changed : [];
    for (const [lane, [name, subtitle]] of Object.entries(flowAreas)) {
      const items = snapshot.board.filter((item) => laneFor(item) === lane);
      if (lane === "NOT_FOUND" && !items.length) continue;
      const section = element("section", "", "pipe-area");
      section.dataset.lane = lane;
      const heading = document.createElement("h3");
      heading.append(element("span", name), element("span", items.length, "lane-count"));
      section.append(heading, element("p", subtitle, "pipe-area-subtitle"));
      if (items.length) {
        const list = document.createElement("ul");
        for (const item of items) {
          const entry = document.createElement("li");
          entry.append(taskButton(item, focused, changed));
          list.append(entry);
        }
        section.append(list);
      } else section.append(element("p", "空", "pipe-area-empty"));
      board.append(section);
    }
    if (positions) animatePipelineTokens(board, positions);
    const selectedTask = snapshot.board.find((item) => item.taskId === focused);
    if (selectedTask) {
      detail.hidden = false;
      detail.append(evidenceGroup(selectedTask.taskId + " · " + stateLabels[laneFor(selectedTask)],
        selectedTask.task ? fieldsAsText({
          generation: selectedTask.task.generation, 持有者: selectedTask.task.owner, 截止时间: selectedTask.task.deadline,
          payload: selectedTask.task.payload, result: selectedTask.task.result,
        }) : selectedTask.fresh ? "QUERY 返回 NOT_FOUND" : "尚无有效查询结果"));
    }
  }

  function renderPlayer() {
    const hasRun = mode === "run" && Boolean(run?.results.length);
    byId("pipe-player").hidden = !hasRun;
    if (!hasRun) return;
    const frame = replay.current;
    byId("pipe-replay-step").disabled = executing || !run.results[selected];
    byId("pipe-replay-all").disabled = executing;
    byId("pipe-replay-toggle").disabled = executing || !frame;
    text("pipe-replay-toggle", replay.playing ? "暂停播放" : "播放");
    byId("pipe-back-frame").disabled = executing || !frame || replay.index === 0;
    byId("pipe-next-frame").disabled = executing || !frame || replay.atEnd;
    const slider = byId("pipe-scrubber");
    slider.disabled = executing || !frame;
    slider.max = Math.max(replay.frames.length, 1);
    slider.value = replay.index + 1;
    text("pipe-frame-title", frame?.title ?? "所选步骤尚未执行");
    text("pipe-frame-count", frame ? (replay.index + 1) + " / " + replay.frames.length + " 帧" : "");
    text("pipe-frame-detail", frame?.detail ?? "");
    byId("pipe-frame-title").dataset.tone = frame?.tone ?? "";
  }

  function replayFrames(all) {
    const frames = all ? run.results.flatMap((_, index) => framesFor(index)) : framesFor(selected);
    follow = false;
    taskId = null;
    replay.load(frames);
    replay.play(() => frameDelay(570));
  }

  function render() {
    if (!catalog) return;
    const showingRun = mode === "run";
    const running = activeRun();
    byId("pipe-config").hidden = showingRun;
    byId("pipe-name").value = draft.title;
    for (const id of ["pipe-name", "pipe-blank", "pipe-preset"]) byId(id).disabled = !canEdit();
    byId("pipe-load").disabled = !canEdit() || !byId("pipe-preset").value;
    byId("pipe-edit").hidden = !showingRun || running;
    byId("pipe-edit").disabled = executing;
    byId("pipe-history").hidden = showingRun || !run;
    byId("pipe-history").disabled = executing;
    byId("pipe-stop").hidden = !running || !showingRun;
    byId("pipe-stop").disabled = executing || !synchronized;
    byId("pipe-refresh").disabled = executing;
    byId("pipe-follow").hidden = !showingRun || selected === run.results.length - 1 || !run.results.length;
    byId("pipe-next").disabled = executing || !synchronized || (showingRun && !running);
    byId("pipe-run").disabled = !synchronized || (executing && !auto);
    text("pipe-run", auto ? "完成当前步后暂停" : showingRun ?
      (running ? "继续运行" : "重新运行") : "运行整条路线");
    text("pipe-title", showingRun ? run.title : "测试路线");
    pill(byId("pipe-run-tag"), ...(showingRun ? statuses[run.status] : ["草稿", ""]));
    text("pipe-progress", showingRun ? "已执行 " + run.results.length + " / " + run.steps.length :
      draft.steps.length + " 个节点 · 草稿保存在当前浏览器");
    renderFlow();
    renderInspector();
    renderBoard();
    renderPlayer();
  }

  async function exchangeRun(path, payload) {
    const options = payload ? {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({runId: run?.id ?? null, ...payload}),
    } : {};
    try {
      const response = await fetch(path, options);
      const body = await response.json();
      if (body.catalog && !catalog) {
        catalog = body.catalog;
        draft = loadDraft();
        for (const preset of catalog.presets) byId("pipe-preset").add(new Option(preset.title, preset.id));
      }
      const previous = run?.id;
      if (Object.hasOwn(body, "run")) run = body.run;
      if (mode === "run" && (!run || previous !== run.id)) changeMode(run ? "run" : "draft");
      if (!response.ok) {
        message(body.error);
        synchronized = Object.hasOwn(body, "run");
        if (activeRun()) changeMode("run");
        return false;
      }
      synchronized = true;
      return true;
    } catch {
      synchronized = false;
      message("无法确认操作结果。请先刷新运行，再继续执行。");
      return false;
    }
  }

  async function refreshRun() {
    if (executing) return;
    executing = true;
    message();
    render();
    const ok = await exchangeRun("/api/pipeline");
    executing = false;
    if (ok) changeMode(run ? "run" : "draft");
    else render();
  }

  async function execute(all) {
    if (all && auto) {
      auto = false;
      render();
      return;
    }
    if (executing || !synchronized) return;
    replay.pause();
    executing = true;
    auto = all;
    follow = true;
    message();
    render();
    try {
      if (mode === "draft" || !activeRun()) {
        const plan = mode === "draft" ? draft : {title: run.title, steps: run.steps};
        if (!await exchangeRun("/api/pipeline", plan)) return;
        changeMode("run");
      }
      while (activeRun()) {
        const index = run.results.length;
        if (follow) {
          selected = index;
          taskId = null;
          replay.load([]);
        }
        render();
        if (!await exchangeRun("/api/pipeline/steps", {index})) return;
        if (follow && run.results[index]) {
          replay.load(framesFor(index));
          keepNodeInView(index);
          render();
          await replay.play(() => frameDelay(240));
        } else render();
        if (!auto || !activeRun()) break;
      }
    } finally {
      executing = false;
      auto = false;
      render();
    }
  }

  function showMode(pipeline) {
    byId("manual-panel").hidden = pipeline;
    byId("pipeline-panel").hidden = !pipeline;
    byId("refresh").hidden = pipeline;
    byId("open-manual").setAttribute("aria-pressed", String(!pipeline));
    byId("open-pipeline").setAttribute("aria-pressed", String(pipeline));
    if (pipeline && !catalog) refreshRun();
    if (!pipeline && !executing) replay.pause();
  }

  function updateDraft(next, index = 0) {
    draft = next;
    selected = index;
    saveDraft();
    render();
  }

  for (const [id, offset] of [["pipe-up", -1], ["pipe-down", 1]]) {
    byId(id).addEventListener("click", () => {
      const steps = draft.steps;
      const target = selected + offset;
      [steps[selected], steps[target]] = [steps[target], steps[selected]];
      updateDraft(draft, target);
    });
  }
  byId("pipe-name").addEventListener("input", (event) => { draft.title = event.target.value; saveDraft(); });
  byId("pipe-preset").addEventListener("change", render);
  byId("pipe-load").addEventListener("click", () => {
    const preset = catalog.presets.find((item) => item.id === byId("pipe-preset").value);
    if (preset) updateDraft({title: preset.title, steps: structuredClone(preset.steps)});
  });
  byId("pipe-blank").addEventListener("click", () => {
    byId("pipe-preset").value = "";
    updateDraft({title: "自定义测试路线", steps: [newNode("start")]});
  });
  byId("pipe-add").addEventListener("click", () => {
    draft.steps.splice(selected + 1, 0, newNode("submit"));
    updateDraft(draft, selected + 1);
    byId("pipe-flow").children[selected]?.scrollIntoView({block: "nearest", inline: "nearest"});
  });
  byId("pipe-delete").addEventListener("click", () => {
    draft.steps.splice(selected, 1);
    updateDraft(draft, Math.min(selected, draft.steps.length - 1));
  });
  byId("pipe-follow").addEventListener("click", () => changeMode("run"));
  byId("pipe-replay-step").addEventListener("click", () => replayFrames(false));
  byId("pipe-replay-all").addEventListener("click", () => replayFrames(true));
  byId("pipe-replay-toggle").addEventListener("click", () => {
    if (replay.playing) {
      replay.pause();
      return;
    }
    if (replay.atEnd) replay.go(0, false);
    replay.play(() => frameDelay(570));
  });
  for (const [id, delta] of [["pipe-back-frame", -1], ["pipe-next-frame", 1]]) {
    byId(id).addEventListener("click", () => {
      replay.pause();
      replay.go(replay.index + delta);
    });
  }
  byId("pipe-scrubber").addEventListener("input", (event) => {
    replay.pause();
    replay.go(Number(event.target.value) - 1, false);
  });
  byId("pipe-edit").addEventListener("click", () => changeMode("draft"));
  byId("pipe-history").addEventListener("click", () => changeMode("run"));
  byId("pipe-refresh").addEventListener("click", refreshRun);
  byId("pipe-next").addEventListener("click", (event) => { if (event.detail <= 1) execute(false); });
  byId("pipe-run").addEventListener("click", (event) => { if (event.detail <= 1) execute(true); });
  byId("pipe-stop").addEventListener("click", async () => {
    executing = true;
    message();
    render();
    await exchangeRun("/api/pipeline/stop", {});
    executing = false;
    render();
  });
  byId("open-manual").addEventListener("click", () => showMode(false));
  byId("open-pipeline").addEventListener("click", () => showMode(true));
})();
