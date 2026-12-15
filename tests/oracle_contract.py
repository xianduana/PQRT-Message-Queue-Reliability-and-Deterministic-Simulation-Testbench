"""端到端检查参考模型、真实仿真输出和离线反例。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXE = sys.argv.pop(1)
CASE = json.loads((ROOT / "examples/oracle.json").read_text())


def run(case, trace=None, code=0):
    """隔离运行判定器，验证退出码与报告一致并返回原始轨迹。"""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        source = path / "scene.json"
        source.write_text(json.dumps(case))
        mode = ["--exe", EXE]
        if trace is not None:
            (path / "input.tsv").write_bytes(trace)
            mode = ["--trace", path / "input.tsv"]
        out = path / "output"
        proc = subprocess.run([sys.executable, "-B", ROOT / "src/testbench/oracle.py",
                               source, "--out", out, *mode], capture_output=True, timeout=20)
        if proc.returncode != code:
            raise AssertionError((proc.stdout, proc.stderr))
        report = json.loads((out / "report.json").read_bytes())
        if report["verdict"] != ["PASS", "FAIL", "INCONCLUSIVE"][code]:
            raise AssertionError(report)
        return report, (out / "trace.tsv").read_bytes() if (out / "trace.tsv").exists() else b""


class OracleContract(unittest.TestCase):
    def test_first_difference(self):
        report, trace = run(CASE)
        self.assertEqual(report["events"], 43)
        self.assertEqual(run(CASE, trace)[0], report)
        bad = trace.replace(b"ZG9uZQ==", b"YmFk")
        result, _ = run(CASE, bad, 1)
        self.assertEqual(result, dict(verdict="FAIL", cursor=42, task="A", assertion="EVENT-15",
                                      field="result", expected="ZG9uZQ==", actual="YmFk"))
        self.assertEqual(result, run(CASE, bad[:-10], 1)[0])
        gap = b"".join(line for line in bad.splitlines(True) if not line.startswith(b"EVENT\t3\t"))
        self.assertEqual(result, run(CASE, gap, 1)[0])

    def test_inflight_restart(self):
        """同刻跨代恢复后，旧 APPLY 失效，已发送响应仍可迟到，旧请求被丢弃。"""
        case = json.loads((ROOT / "examples/inflight.json").read_text())
        report, trace = run(case)
        self.assertEqual(report["events"], 63)
        self.assertEqual(run(case, trace)[0], report)
        self.assertIn(b"APPLY\t3\t2\t3\tINVALIDATED", trace)
        self.assertIn(b"DELIVER\t5\t2\t3\tDROPPED", trace)
        self.assertIn(b"RECEIVE_RESUME\t2\t2\t3\tLATE\tCLAIMED", trace)
        self.assertEqual(trace.count(b"\tSYNC\t"), 5)
        self.assertEqual(trace.count(b"\tNOT_FOUND"), 4)
        line = next(row for row in trace.splitlines() if row.startswith(b"FRAME\t22\t"))
        diff, _ = run(case, trace.replace(line, line.rsplit(b"\t", 1)[0]), 1)
        self.assertEqual((diff["cursor"], diff["field"]), (22, "task_count"))
        run([[0, "BATCH", [["QUERY", "A", {"timeout": 1}], ["QUERY", "B"]],
              {"crash_after_sync": 1}]], code=2)
        run([[0, "BATCH", [["SUBMIT", "A", "x"], ["QUERY", "B"]],
              {"crash_after_sync": 1}]], code=2)

    def test_replay_artifacts(self):
        """验证包导入、父事件、历史快照、内容校验与重执行首差异。"""
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def execute(source, name, expected):
                """新建隔离运行，检查退出码并返回产物目录。"""
                out = root / name
                proc = subprocess.run([sys.executable, "-B", ROOT / "src/testbench/oracle.py",
                                       source, "--exe", EXE, "--out", out], capture_output=True, timeout=20)
                self.assertEqual(proc.returncode, expected, proc.stdout)
                return out

            first = execute(ROOT / "examples/inflight.json", "first", 0)
            bundle = json.loads((first / "replay.json").read_bytes())
            events = bundle["timeline"]["events"]
            self.assertEqual(events[21]["parent"], events[17]["id"])
            for field in ("tasks", "storage", "clients"):
                self.assertEqual(events[20]["snapshot"][field], events[21]["snapshot"][field])
            self.assertIn("25", [c["id"] for c in events[20]["snapshot"]["candidates"]])
            self.assertNotIn("25", [c["id"] for c in events[21]["snapshot"]["candidates"]])
            self.assertEqual([t["id_b64"] for t in events[20]["snapshot"]["tasks"]], ["QQ==", "Qg=="])
            self.assertEqual(events[27]["snapshot"]["clients"]["2"]["state"], "TIMED_OUT")
            second = execute(first / "replay.json", "second", 0)
            self.assertEqual(json.loads((second / "alignment.json").read_bytes()), {"match": True})
            self.assertEqual((first / "trace.tsv").read_bytes(), (second / "trace.tsv").read_bytes())
            modified = root / "modified.json"
            events[21]["snapshot"]["state"] = "DOWN"
            modified.write_text(json.dumps(bundle))
            bad = execute(modified, "bad", 2)
            self.assertFalse((bad / "trace.tsv").exists())
            del bundle["sha256"]
            encoded = json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            bundle["sha256"] = hashlib.sha256(encoded).hexdigest()
            modified.write_text(json.dumps(bundle))
            changed = execute(modified, "changed", 1)
            self.assertEqual(json.loads((changed / "alignment.json").read_bytes())["cursor"], 22)
            bundle["schema"] = "unknown"
            modified.write_text(json.dumps(bundle))
            self.assertFalse((execute(modified, "unsupported", 2) / "trace.tsv").exists())

    def test_cross_layer_recovery(self):
        """领取已落盘但响应丢失。两次重启分别验证租约失效与结果唯一。"""
        case = json.loads((ROOT / "examples/cross-layer.json").read_text())
        report, trace = run(case)
        self.assertEqual(report["events"], 55)
        self.assertEqual(run(case)[1], trace)
        self.assertEqual(run(case, trace)[0], report)
        rows = [line.split("\t") for line in trace.decode().splitlines() if line.startswith("EVENT")]
        self.assertEqual([r[5] for r in rows if r[4] == "SYNC"], ["1", "2", "6", "8"])
        self.assertEqual([r[5:] for r in rows if r[4] == "TIMEOUT"], [["2", "1", "2", "TIMED_OUT"]])
        received = {r[5]: r[8:] for r in rows if r[4] == "RECEIVE"}
        self.assertEqual(received["2"], ["DROPPED"])
        self.assertEqual(received["3"], ["NO_READY_TASK"])
        self.assertEqual(received["4"], ["FOUND", "LEASED", "QQ==", "eA==", "1", "VzE=", "11", "-"])
        self.assertEqual(received["5"], ["FOUND", "READY", "QQ==", "eA==", "1", "-", "-", "-"])
        self.assertEqual(received["6"], ["CLAIMED", "QQ==", "eA==", "2", "11", "VzI="])
        self.assertEqual(received["7"], ["STALE_LEASE"])
        self.assertEqual(received["8"], ["COMPLETED"])
        self.assertEqual(received["9"], ["FOUND", "DONE", "QQ==", "eA==", "2", "-", "-", "ZG9uZQ=="])
        for old, new, cursor in [(b"DROPPED", b"CLAIMED", 17), (b"STALE_LEASE", b"COMPLETED", 41),
                                 (b"ZG9uZQ==", b"b2xk", 54)]:
            diff, _ = run(case, trace.replace(old, new), 1)
            self.assertEqual(diff["cursor"], cursor)

    def test_batch_transport_order(self):
        """逆序投递、延迟和复制并存，定时器按时刻而非接收列表顺序执行。"""
        case = [[0, "SUBMIT", "A", "x"],
                [5, "BATCH", [
                    ["CLAIM", "W1", 10, {"network": "DROP_REQUEST", "timeout": 4}],
                    ["CLAIM", "W2", 10, {"network": "DELAY_RESPONSE", "timeout": 2, "delay": 2}],
                    ["QUERY", "A", {"network": "COPY_RESPONSE", "delay": 1, "timeout": 3}],
                    ["QUERY", "A", {"network": "DROP_RESPONSE", "timeout": 1}]
                ], {"deliver": [2, 1, 4, 3], "receive": [3, 4, 1, 2]}]]
        _, trace = run(case)
        rows = [line.split("\t") for line in trace.decode().splitlines() if line.startswith("EVENT")]
        self.assertEqual([(r[2], r[5]) for r in rows if r[4] == "TIMEOUT"],
                         [("6", "5"), ("7", "3"), ("9", "2")])
        self.assertEqual([(r[2], r[5], r[9]) for r in rows if r[8] == "LATE"],
                         [("6", "4", "FOUND"), ("7", "3", "CLAIMED")])
        self.assertEqual(rows[-1][13], "VzI=")
        self.assertEqual(sum(r[4] == "SYNC" for r in rows), 2)

    def test_batch_transport_boundaries(self):
        """早到取消定时器，批内非法选项和跨批时间倒退必须拒绝。"""
        case = [[2, "BATCH", [
            ["QUERY", "A", {"network": "DELAY_RESPONSE", "delay": 2, "timeout": 3}],
            ["QUERY", "B", {"network": "COPY_RESPONSE"}]]]]
        _, trace = run(case)
        self.assertNotIn(b"TIMED_OUT", trace)
        run(case + [[3, "QUERY", "A"]], code=2)
        for invalid in ({"fault": "CRASH_KEEP"}, {"network": "DROP_REQUEST"},
                        {"network": "DELAY_RESPONSE", "delay": 1, "timeout": 1, "first": "RECEIVE"}):
            run([[0, "BATCH", [["QUERY", "A", invalid], ["QUERY", "B"]]]], code=2)

    def test_competing_workers(self):
        """交换请求和响应的顺序，验证唯一领取、持有者及离线复现。"""
        case = json.loads((ROOT / "examples/competition.json").read_text())
        for delivery in ([1, 2], [2, 1]):
            for reception in ([1, 2], [2, 1]):
                with self.subTest(delivery=delivery, reception=reception):
                    case[1][3] = {"deliver": delivery, "receive": reception}
                    report, trace = run(case)
                    self.assertEqual(report["events"], 22)
                    self.assertEqual(run(case)[1], trace)
                    self.assertEqual(run(case, trace)[0], report)
                    events = [r.split("\t") for r in trace.decode().splitlines() if r.startswith("EVENT")]
                    group = [r for r in events if r[5] in ("2", "3")]
                    received = [r for r in group if r[4] == "RECEIVE"]
                    self.assertEqual([int(r[5])-1 for r in received], reception)
                    self.assertEqual([int(r[5])-1 for r in group if r[4] == "DELIVER"], delivery)
                    self.assertEqual(sum(r[4] == "SYNC" for r in group), 1)
                    winner = "VzE=" if delivery[0] == 1 else "VzI="
                    by_id = {int(r[5])-1: r[8:] for r in received}
                    self.assertEqual(by_id[delivery[0]], ["CLAIMED", "QQ==", "eA==", "1", "11", winner])
                    self.assertEqual(by_id[delivery[1]], ["NO_READY_TASK"])
                    self.assertEqual(events[-1][7:], ["2", "FOUND", "LEASED", "QQ==", "eA==",
                                                      "1", winner, "11", "-"])

    def test_competition_counterexample(self):
        """分别伪造领取人、第二次成功和额外同步，断言首差异位置。"""
        case = json.loads((ROOT / "examples/competition.json").read_text())
        _, trace = run(case)
        for before, after, cursor, field in [
                (b"VzI=", b"VzE=", 14, "owner"),
                (b"NO_READY_TASK", b"CLAIMED", 16, "response"),
                (b"SYNC\t3\t1\t2", b"SYNC\t3\t1\t3", 12, "confirmed_count")]:
            diff, _ = run(case, trace.replace(before, after), 1)
            self.assertEqual((diff["cursor"], diff["field"]), (cursor, field))

    def test_batches_and_fencing(self):
        """三人争两项，截止点重领与旧代次完成竞争。"""
        case = [[0, "BATCH", [["SUBMIT", "B", "y"], ["SUBMIT", "A", "x"]]],
                [1, "BATCH", [["CLAIM", "W1", 2], ["CLAIM", "W2", 2], ["CLAIM", "W3", 2]],
                 {"deliver": [3, 1, 2], "receive": [2, 1, 3]}],
                [3, "BATCH", [["COMPLETE", "A", 1, "bad"], ["CLAIM", "W4", 8],
                              ["COMPLETE", "A", 2, "ok"], ["QUERY", "A"]],
                 {"deliver": [2, 1, 3, 4], "receive": [4, 1, 2, 3]}],
                [4, "CRASH"], [5, "RESTART"]]
        _, trace = run(case)
        self.assertIn(b"CLAIMED\tQQ==\teA==\t1\t3\tVzM=", trace)
        self.assertIn(b"CLAIMED\tQg==\teQ==\t1\t3\tVzE=", trace)
        self.assertIn(b"RECEIVE\t6\t1\t6\tSTALE_LEASE", trace)
        self.assertIn(b"FOUND\tDONE\tQQ==\teA==\t2\t-\t-\tb2s=", trace)
        self.assertIn(b"FOUND\tREADY\tQg==\teQ==\t1", trace)

    def test_invalid_batch(self):
        """重复、缺失、越界或混入布尔值的序号均拒绝执行。"""
        for order in ({"deliver": [1, 1]}, {"receive": [2]}, {"deliver": [0, 1]},
                      {"receive": [True, 2]}, {"first": 2}):
            run([[0, "BATCH", [["CLAIM", "a", 1], ["CLAIM", "b", 1]], order]], code=2)

    def test_transport_tie(self):
        case = json.loads((ROOT / "examples/network.json").read_text())
        report, trace = run(case)
        self.assertEqual(report["events"], 27)
        self.assertEqual(run(case)[1], trace)
        self.assertEqual(run(case, trace)[0], report)
        self.assertIn(b"TIMEOUT\t3\t1\t1\tTIMED_OUT", trace)
        self.assertIn(b"RECEIVE_RESUME\t3\t1\t1\tLATE\tFOUND", trace)
        self.assertIn(b"RECEIVE_RESUME\t4\t1\t1\tFOUND", trace)
        self.assertNotIn(b"TIMEOUT\t4\t", trace)
        bad = trace.replace(b"LATE\tFOUND", b"OK\tFOUND")
        diff, _ = run(case, bad, 1)
        self.assertEqual((diff["cursor"], diff["field"]), (18, "response"))
        diff, _ = run(case, trace.replace(b"DELAY\t2", b"DELAY\t9"), 1)
        self.assertEqual((diff["cursor"], diff["field"]), (16, "delay"))

    def test_loss_and_retry(self):
        for side, expected in [("REQUEST", b"CREATED"), ("RESPONSE", b"DUPLICATE")]:
            _, trace = run([[1, "SUBMIT", "A", "x", {"network": "DROP_" + side, "timeout": 3}],
                            [4, "CRASH"], [5, "RESTART"], [6, "SUBMIT", "A", "x"]])
            self.assertIn(b"RECEIVE\t2\t2\t1\t" + expected, trace)
            self.assertEqual(trace.count(b"\tSYNC\t"), 1)

    def test_delay_copy_and_storage(self):
        for delay in (1, 3):
            for action in ("DELAY_RESPONSE", "COPY_RESPONSE"):
                _, trace = run([[2, "QUERY", "A", {"network": action, "delay": delay, "timeout": 2}]])
                self.assertEqual(b"TIMED_OUT" in trace, delay == 3 and action == "DELAY_RESPONSE")
        run([[0, "SUBMIT", "A", "x", {"fault": "SYNC_ERROR_KEEP", "network": "DROP_RESPONSE",
                                       "timeout": 2}], [2, "RESTART"]])
        run([[0, "SUBMIT", "A", "x", {"fault": "CRASH_KEEP", "network": "DROP_RESPONSE",
                                       "timeout": 2}], [2, "RESTART"]], code=2)
        for invalid in ({"network": "DROP_RESPONSE"}, {"timeout": 1, "first": "RECEIVE"},
                        {"delay": -1}, {"timeout": True}, {"network": "COPY_REQUEST"}):
            run([[0, "QUERY", "A", invalid]], code=2)

    def test_storage(self):
        for fault in ("PARTIAL_CRASH", "CRASH_KEEP", "CRASH_DROP", "SYNC_ERROR_KEEP", "SYNC_ERROR_DROP"):
            with self.subTest(fault=fault):
                run([[0, "SUBMIT", "A", "a"], [1, "SUBMIT", "B", "b", {"fault": fault}],
                     [2, "RESTART"], [3, "SUBMIT", "B", "b"], [4, "CLAIM", "w", 10]])

    def test_conflicts_and_order(self):
        run([[0, "SUBMIT", "乙", ""], [0, "SUBMIT", "A", "x"], [1, "SUBMIT", "A", "z"],
             [1, "CLAIM", "w", 5], [1, "QUERY", "A"], [2, "COMPLETE", "A", 1, ""],
             [2, "COMPLETE", "A", 1, ""], [2, "COMPLETE", "A", 1, "other"]])

    def test_insufficient(self):
        run([[0, "QUERY", "A", {"fault": "CRASH_KEEP"}]], code=2)
        run([[0, "UNKNOWN", "A"]], code=2)
        run(CASE, b"", 2)
        _, trace = run(CASE)
        run(CASE, trace.replace(b"106\t106\t106", b"106\t106\t105"), 1)


if __name__ == "__main__":
    unittest.main()
