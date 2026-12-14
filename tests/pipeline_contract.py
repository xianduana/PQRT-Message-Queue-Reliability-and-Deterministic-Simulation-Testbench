"""在真实队列进程上逐条运行 UI 预设并输出独立的路线判定。"""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/ui"))
from pipeline import PipelineRun, presets, validate_plan


def run_case(case, directory):
    """用页面同一份模板与断言执行全部步骤，保留首次失败证据。"""
    title, steps = validate_plan(case["title"], list(case["steps"]))
    run = PipelineRun((Path(sys.argv[1]).resolve(), directory, 5), title, steps)
    try:
        for index in range(len(steps)):
            run.execute_next(index)
            if run.status != "RUNNING":
                break
        return {"case": case["id"], **run.snapshot()}
    finally:
        run.stop()


with TemporaryDirectory() as temp:
    reports = [run_case(case, Path(temp)) for case in presets()]
    Path("pipeline-results.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
    for report in reports:
        print(report["status"], report["case"])
    if len(reports) < 9 or any(report["status"] != "PASS" for report in reports):
        raise SystemExit(1)
