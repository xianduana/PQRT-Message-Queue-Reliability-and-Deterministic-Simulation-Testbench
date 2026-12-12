"use strict";

function buildPipelineFrames(run, stepIndex) {
  const result = run.results[stepIndex];
  if (!result) return [];
  const node = run.steps[stepIndex];
  const previous = run.results[stepIndex - 1];
  const board = new Map((previous?.board ?? []).map((item) => [item.taskId, item]));
  const tracked = new Set([...board.keys(), ...result.board.map((item) => item.taskId)]);
  let processState = previous?.processState ?? "idle";
  let clock = previous?.clock ?? null;
  let exitCode = previous?.actual.exitCode ?? null;

  const frames = [];
  function add(title, detail = "", focus = result.focus, tone = "") {
    frames.push({
      stepIndex, title, detail, focus, tone, processState, clock, exitCode, board: [...board.values()],
    });
  }
  function markUnconfirmed() {
    for (const [id, item] of board) board.set(id, {...item, fresh: false});
  }
  add("操作开始前");
  for (const event of result.trace) {
    if (event.kind === "state") continue; // 查询帧已包含这次变化。
    if (event.kind === "request" && event.title === "QUERY" && node.action !== "query") continue;
    if (event.kind === "request" && event.title === "SUBMIT" && !board.get(event.taskId)?.task) {
      board.set(event.taskId, {taskId: event.taskId, task: null, fresh: false});
    }
    if (event.kind === "process" && event.title === "启动队列") {
      processState = "starting";
      clock = exitCode = null;
      markUnconfirmed();
    }
    if (event.kind === "exit") {
      processState = "exited";
      exitCode = event.exitCode ?? result.actual.exitCode;
      markUnconfirmed();
    }
    if (event.kind === "error" || event.title.endsWith(" · OUTCOME_UNKNOWN")) {
      processState = event.title === "启动失败" ? "exited" : "recovery";
      markUnconfirmed();
    }
    if (event.title === "ADVANCE · TIME_ADVANCED") {
      clock = result.actual.now;
      markUnconfirmed();
    }
    if (event.observation) {
      if (processState === "starting") {
        processState = "running";
        clock = "0";
      }
      if (tracked.has(event.taskId)) board.set(event.taskId, event.observation);
    }
    const phase = {request: "发送请求", response: "收到响应", query: "查询确认"}[event.kind];
    const state = event.observation?.task?.state;
    const detail = state ? event.taskId + " → " + state : event.detail;
    const tone = ["error", "exit"].includes(event.kind) ? "warn" : "";
    add(phase ? phase + " · " + event.title : event.title, detail, event.taskId, tone);
  }
  processState = result.processState;
  clock = result.clock;
  exitCode = result.actual.exitCode;
  board.clear();
  for (const item of result.board) board.set(item.taskId, item);
  add("本步判定 · " + {"PASS": "通过", "FAIL": "失败", "INCONCLUSIVE": "无法判定"}[result.verdict],
    result.reason || result.actual.code, result.focus, result.verdict === "PASS" ? "good" : "warn");
  frames.at(-1).final = true;
  return frames;
}

class PipelineReplay {
  constructor(onChange) {
    this.onChange = onChange;
    this.frames = [];
    this.index = 0;
    this.playing = false;
  }

  get current() { return this.frames[this.index]; }
  get atEnd() { return this.index >= this.frames.length - 1; }

  load(frames, index = 0) {
    this.pause(false);
    this.frames = frames;
    this.go(index, false);
  }

  go(index, animate = true) {
    this.index = Math.max(0, Math.min(index, this.frames.length - 1));
    this.onChange(animate);
  }

  pause(notify = true) {
    if (!this.playing) return;
    clearTimeout(this.timer);
    this.playing = false;
    this.done();
    if (notify) this.onChange();
  }

  play(interval) {
    if (this.playing || this.atEnd) return Promise.resolve();
    this.playing = true;
    this.onChange();
    return new Promise((resolve) => {
      this.done = resolve;
      const tick = () => {
        if (!this.atEnd) this.go(this.index + 1);
        if (this.atEnd) this.pause();
        else this.timer = setTimeout(tick, interval());
      };
      this.timer = setTimeout(tick, interval());
    });
  }
}

function pipelineTokenPositions(board) {
  return new Map([...board.querySelectorAll(".pipe-task-node")].map((token) =>
    [token.dataset.taskId, token.getBoundingClientRect()]));
}

function animatePipelineTokens(board, before) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  for (const token of board.querySelectorAll(".pipe-task-node")) {
    const origin = before.get(token.dataset.taskId);
    if (!origin) {
      token.animate([{opacity: 0.25, transform: "scale(.85)"}, {opacity: 1, transform: "none"}], {duration: 230});
      continue;
    }
    const target = token.getBoundingClientRect();
    const dx = origin.left - target.left;
    const dy = origin.top - target.top;
    if (Math.abs(dx) + Math.abs(dy) < 2) continue;
    token.animate([
      {transform: "translate(" + dx + "px," + dy + "px)", zIndex: 2},
      {transform: "none", zIndex: 2},
    ], {duration: 340, easing: "cubic-bezier(.25,.7,.3,1)"});
  }
}
