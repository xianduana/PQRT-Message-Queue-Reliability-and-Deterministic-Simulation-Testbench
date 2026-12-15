"""用真实本机 HTTP 服务验收仿真控制、竞争改选与证据导入。"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/ui"))
from server import DemoServer

EXE = Path(sys.argv.pop(1)).resolve()


class Workbench(unittest.TestCase):
    def setUp(self):
        """使用随机本机端口和临时目录，不访问已运行的工作台。"""
        self.temp = TemporaryDirectory()
        self.server = DemoServer(("127.0.0.1", 0), EXE, Path(self.temp.name), 5)
        self.url = f"http://127.0.0.1:{self.server.server_port}/api/sim"
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.presets = self.call()["presets"]

    def tearDown(self):
        """释放本测试创建的进程和目录。"""
        self.server.shutdown()
        self.server.server_close()
        if self.server.sim:
            self.server.sim.close()
        self.server.session.close()
        self.temp.cleanup()

    def call(self, op=None, run=None, status=200, **kwargs):
        """使用响应中的运行标识与执行游标，允许显式重放过期请求。"""
        data = None
        if op:
            data = json.dumps(dict(op=op, id=run and run["id"], cursor=run["cursor"] if run else 0,
                                   **kwargs)).encode()
        request = Request(self.url, data=data, headers={"Content-Type": "application/json"})
        try:
            result = urlopen(request, timeout=15)
        except HTTPError as error:
            result = error
        with result:
            self.assertEqual(result.code, status)
            body = json.load(result)
            return body["run"] if op and status == 200 else body

    def test_catalog(self):
        """全目录逐条执行，区分业务失败、预期的拒绝恢复和缺失命中。"""
        run = None
        for name, case in self.presets.items():
            with self.subTest(name=name):
                run = self.call("create", run, case=case)
                run = self.call("run", run)
                expected = "INCONCLUSIVE" if name.startswith("SIM-08B") else (
                    "FAIL" if name.startswith("SIM-08 ") else "PASS")
                self.assertEqual(run["report"]["verdict"], expected)
                self.assertEqual([e["cursor"] for e in run["events"]], list(range(1, run["total"]+1)))
                if name.startswith("SIM-07B"):
                    self.assertEqual(run["events"][-1]["snapshot"]["state"], "RECOVERY_ERROR")
                if expected == "FAIL":
                    self.assertEqual(run["report"]["actual"], "DUPLICATE")

    def test_cursor(self):
        """同步断点、重复游标、同一快照上的客户端与任务状态、刷新和手动停止。"""
        start = self.call("create", case=self.presets["SIM-02 · 响应丢失"])
        paused = self.call("break", start, point="SYNC")
        self.assertEqual(paused["cursor"], 4)
        self.assertEqual(paused["events"][-1]["snapshot"]["tasks"], [])
        applied = self.call("step", paused)
        self.assertEqual(applied["cursor"], 5)
        self.call("step", paused, status=409)
        dropped = self.call("until", applied, time="2")
        self.assertEqual(self.call()["run"], dropped)
        event = dropped["events"][-1]
        self.assertEqual((event["time"], event["outcome"]), ("2", ["DROPPED"]))
        self.assertEqual(event["snapshot"]["clients"]["1"]["state"], "WAITING")
        self.assertEqual(event["snapshot"]["tasks"][0]["state"], "READY")
        stopped = self.call("stop", dropped)
        self.assertFalse(stopped["exportable"])
        self.call("create", stopped, case=[[0, "BAD"]], status=400)
        self.assertEqual(self.call()["run"], stopped)

    def test_choice_and_replay(self):
        """改选第一交付者，校验重执行一致且旧标签页不能继续。"""
        for first, owner in ((1, "VzE="), (2, "VzI=")):
            current = self.call()["run"]
            run = self.call("create", current, case=self.presets["SIM-03 · 双客户端争抢"])
            ready = self.call("route", run)
            self.assertEqual(len(ready["choices"]), 2)
            done = self.call("run", self.call("step", ready, first=first))
            self.assertEqual(done["events"][-1]["snapshot"]["tasks"][0]["owner_b64"], owner)
            with urlopen(self.url + "/export", timeout=5) as response:
                bundle = json.load(response)["bundle"]
            self.call("create", done, bundle=dict(bundle, sha256="bad"), status=400)
            fresh = self.call("create", done, bundle=bundle)
            self.assertNotEqual(done["id"], fresh["id"])
            self.call("step", run, status=409)
            self.assertEqual(self.call("run", fresh)["alignment"], {"match": True})


if __name__ == "__main__":
    unittest.main()
