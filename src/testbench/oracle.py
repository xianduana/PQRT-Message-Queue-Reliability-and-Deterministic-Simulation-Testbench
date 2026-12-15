"""运行串行或同刻竞争场景或离线核对已有仿真轨迹。"""
import argparse
import json
from pathlib import Path
import subprocess

from reference import compile_case
import artifacts


def compare(plan, trace):
    """按游标和固定字段顺序核对，首个明确差异优先于必需规则未命中。"""
    commands, expected, pending = plan
    # 业务预期仅作为附加断言，不能替换独立模型的预期。
    checks = {r[1]: r[2] for _, r in expected if r[0] == "EXPECT"}
    expected = [(key, r) for key, r in expected if r[0] != "EXPECT"]
    rows = [line.split("\t") for line in trace.splitlines()]
    # 父事件、服务状态和等待数保留在报告中，模型独立比较租约时间与可见任务。
    actual = [r[:2] + [r[4], str(len(r) - 8), *r[8:]] if r[0] == "FRAME" and len(r) >= 8 else r
              for r in rows if r[0] not in {"END", "SENT"}]
    reasons = list(pending)
    if rows.count(["END"]) != len(commands):
        reasons.append("incomplete command boundaries")
    count = sum(c.startswith("SEND\t") for c in commands)
    if [r for r in rows if r[0] == "SENT"] != [["SENT", str(i + 1)] for i in range(count)]:
        reasons.append("missing or inconsistent attempt ids")
    cursor = 0
    # 按事件游标或规则尝试号对齐。缺行后继续检查仍可定位的证据。
    def identity(row):
        """提取稳定行标识，汇总行每类只出现一次。"""
        return tuple(row[:2] if row[0] in {"EVENT", "FRAME", "STORE_RULE", "FAULT", "RULE", "PAUSED"} else row[:1])

    observed_ids = [identity(row) for row in actual]
    if observed_ids != [identity(row) for _, row in expected]:
        reasons.append("missing, unexpected or reordered evidence")
    lookup = dict(zip(observed_ids, actual))
    for key, wanted in expected:
        got = lookup.get(identity(wanted))
        if not got:
            reasons.append("missing " + " ".join(identity(wanted)))
            continue
        if wanted[0] == "FRAME":
            cursor = int(wanted[1])
            names = ["type", "cursor", "lease_time", "task_count"] + ["task_snapshot"] * (len(wanted) - 4)
        elif wanted[0] == "EVENT":
            cursor = int(wanted[1])
            names = ["type", "cursor", "time", "event_id", "phase", "attempt", "epoch",
                     "confirmed_count", "response"]
            offset = 8
            if wanted[8] == "LATE":
                names.append("late_response")
                offset += 1
            if wanted[offset] == "FOUND":
                names += ["state", "task_id", "payload", "generation", "owner", "deadline", "result"]
            elif wanted[offset] == "CLAIMED":
                names += ["task_id", "payload", "generation", "deadline", "owner"]
            else:
                names += ["task_id"]
        else:
            if wanted[0] == "FAULT":
                cursor = int(wanted[2])
            names = {"CORRUPTED": ["type", "record"], "FAULT": ["type", "name", "cursor", "time", "direction", "attempt",
                               "occurrence", "action", "delay"],
                     "RULE": ["type", "name", "hit"],
                     "PAUSED": ["type", "timer"],
                     "STORAGE": ["type", "visible", "retained", "synced", "truncated"],
                     "STORE_RULE": ["type", "attempt", "action", "hit"],
                     "FAULTS": ["type", "coverage"]}[wanted[0]]
        for n, (value, observed) in enumerate(zip(wanted, got)):
            if value != observed:
                return {"verdict": "FAIL", "cursor": cursor, "task": key,
                        "assertion": f"{wanted[0]}-{n:02}", "field": names[n],
                        "expected": value, "actual": observed}
        if (wanted[0] == "EVENT" and len(got) > 8 and got[5] in checks
                and got[4] in {"RECEIVE", "RECEIVE_RESUME", "TIMEOUT"}
                and got[8] not in {"DROPPED", "DELAYED", "LATE"}):
            target = checks.pop(got[5])
            if got[8] != target:
                return dict(verdict="FAIL", cursor=cursor, task=key, assertion="CLIENT-01",
                            field="response", expected=target, actual=got[8])
        if len(wanted) != len(got):
            reasons.append(f"incomplete or incompatible fields at {cursor}")
    reasons.extend("missing outcome " + i for i in checks)
    if len(actual) != len(expected):
        reasons.append("trace length mismatch")
    return {"verdict": "INCONCLUSIVE" if reasons else "PASS", "events": cursor, "reasons": reasons}


def main():
    """按输入生成复现命令、原始轨迹与 JSON 报告，离线模式不调用 Broker。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("case", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--exe", type=Path)
    source.add_argument("--trace", type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    try:
        data = json.loads(args.case.read_text(encoding="utf-8-sig"))
        original = data if isinstance(data, dict) else None
        if original is not None and not args.exe:
            raise ValueError("replay requires --exe")
        case = artifacts.unpack(original) if original is not None else data
        artifacts.write(args.out, "case.json", case)
        plan = compile_case(case)
        if original is not None and original.get("commands") != plan[0]:
            raise ValueError("incompatible replay schedule")
        script = ("\n".join(plan[0]) + "\n").encode()
        (args.out / "commands.tsv").write_bytes(script)
        if args.trace:
            raw = args.trace.read_bytes()
        else:
            raw = subprocess.run([str(args.exe.resolve()), "simulate"], input=script,
                                 capture_output=True, timeout=15, check=True).stdout
        (args.out / "trace.tsv").write_bytes(raw)
        trace = raw.decode("ascii")
        report = compare(plan, trace)
        try:
            history = artifacts.timeline(trace)
        except (ValueError, IndexError) as exc:
            if report["verdict"] != "FAIL":
                report = dict(verdict="INCONCLUSIVE", category="invalid_trace", reason=str(exc))
        else:
            artifacts.write(args.out, "timeline.json", history)
            bundle = artifacts.package(case, plan[0], history, report)
            artifacts.write(args.out, "replay.json", bundle)
            if original is not None:
                check = artifacts.alignment(original, history, report)
                artifacts.write(args.out, "alignment.json", check)
                report = dict(report, replay=check)
                if not check["match"] and report["verdict"] == "PASS":
                    report.update(verdict="FAIL", category="replay_mismatch")
    except (OSError, subprocess.SubprocessError) as exc:
        report = {"verdict": "INCONCLUSIVE", "category": "infrastructure", "reason": str(exc)}
    except (ValueError, TypeError) as exc:
        report = {"verdict": "INCONCLUSIVE", "category": "invalid_input", "reason": str(exc)}
    body = json.dumps(report, ensure_ascii=False, indent=2)
    (args.out / "report.json").write_text(body + "\n", encoding="utf-8")
    print(body)
    return {"PASS": 0, "FAIL": 1, "INCONCLUSIVE": 2}[report["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
