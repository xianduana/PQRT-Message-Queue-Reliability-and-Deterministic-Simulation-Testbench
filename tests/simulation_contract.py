"""通过实际 CLI 驱动同刻调度、崩溃窗口和客户端超时。"""

import subprocess
import sys
import unittest

EXE = sys.argv.pop(1)
SUBMIT = "SEND 0 0 SUBMIT QQ== eA=="
QUERY = "SEND 0 0 QUERY QQ=="


def simulate(*commands, errors=0):
    """使用简单的空格分隔测试输入，转换为正式协议并检查输出边界。"""
    script = "\n".join(command.replace(" ", "\t") for command in commands) + "\n"
    process = subprocess.run([EXE, "simulate"], input=script.encode("utf-8-sig"),
                             timeout=5, check=True, capture_output=True)
    lines = process.stdout.decode("ascii").splitlines()
    if lines.count("END") != len(commands) or sum(line.startswith("ERROR") for line in lines) != errors:
        raise AssertionError(lines)
    return [line.split("\t") for line in lines if line != "END"]


def events(rows, kind):
    return [row for row in rows if row[0] == "EVENT" and row[4] == kind]


class SimulationContract(unittest.TestCase):
    def test_partial_tail(self):
        rows = simulate("STORE_FAULT 2 PARTIAL_CRASH", SUBMIT, "RUN", "STORAGE",
                        "SEND 0 0 SUBMIT Qg== eQ==", "RUN", "STORAGE", "RESTART 0",
                        "RUN", "STORAGE", QUERY, "RUN", "SEND 0 0 QUERY Qg==", "RUN", "FAULTS")
        before, crashed, repaired = [list(map(int, row[1:])) for row in rows if row[0] == "STORAGE"]
        self.assertGreater(crashed[0], before[0])
        self.assertEqual(repaired, before[:3] + [crashed[0] - before[0]])
        self.assertEqual([r[8] for r in events(rows, "RECEIVE")], ["CREATED", "FOUND", "NOT_FOUND"])
        self.assertIn(["FAULTS", "SATISFIED"], rows)

    def test_unsynced_tail_and_sync_failure(self):
        for cause in ["CRASH", "SYNC_ERROR"]:
            for retained in ["KEEP", "DROP"]:
                with self.subTest(cause=cause, retained=retained):
                    commands = [f"STORE_FAULT 1 {cause}_{retained}", SUBMIT, "RUN", "STATUS",
                                "RESTART 0", "RUN", "STORAGE", QUERY, "RUN", SUBMIT, "RUN",
                                "SEND 0 0 CLAIM Vw== 10", "RUN", "FAULTS"]
                    rows = simulate(*commands)
                    self.assertEqual(rows, simulate(*commands))
                    self.assertIn(["FAULTS", "SATISFIED"], rows)
                    self.assertEqual(next(r[4] for r in rows if r[0] == "STATUS"), "DOWN")
                    self.assertFalse([r for r in events(rows, "APPLY") if r[5] == "1"])
                    self.assertEqual(next(r[3] for r in rows if r[0] == "STORAGE"), "0")
                    expected = ["OUTCOME_UNKNOWN"] if cause == "SYNC_ERROR" else []
                    expected += ["FOUND", "DUPLICATE"] if retained == "KEEP" else ["NOT_FOUND", "CREATED"]
                    self.assertEqual([r[8] for r in events(rows, "RECEIVE")], expected + ["CLAIMED"])
                    self.assertEqual(events(rows, "SYNC")[-1][7], "2")

    def test_corruption_blocks_serving(self):
        rows = simulate(SUBMIT, "RUN", "STORAGE", "SEND 0 0 SUBMIT Qg== eQ==", "RUN",
                        "CRASH 0", "RUN", "CORRUPT 2", "RESTART 0", "RUN", "STATUS", QUERY, "RUN")
        offset = next(r[1] for r in rows if r[0] == "STORAGE")
        self.assertEqual(events(rows, "RECOVER")[0][8], "RECOVERY_ERROR: checksum mismatch at offset " + offset)
        self.assertEqual(next(r[4] for r in rows if r[0] == "STATUS"), "RECOVERY_ERROR")
        self.assertEqual(len(events(rows, "DECIDE")), 2)

    def test_storage_rule_validation(self):
        rows = simulate("CORRUPT 1", "STORE_FAULT 1 CRASH_KEEP", "STORE_FAULT 1 CRASH_DROP",
                        QUERY, "RUN", "STORE_FAULT 1 CRASH_DROP", "FAULTS", errors=3)
        self.assertIn(["STORE_RULE", "1", "CRASH_KEEP", "PENDING"], rows)
        self.assertIn(["FAULTS", "INCONCLUSIVE"], rows)

    def test_request_vs_response_loss(self):
        for side, retry, count in [("REQUEST", "CREATED", "0"), ("RESPONSE", "DUPLICATE", "1")]:
            with self.subTest(side=side):
                commands = [
                    f"FAULT loss {side} 1 1 DROP 0 REQUIRED", "RESPONSE_DELAY 1",
                    "SEND 1 5 SUBMIT QQ== cGF5bG9hZA==", "CRASH 3", "RESTART 4",
                    "UNTIL 5", "STATUS", "RESPONSE_DELAY 0",
                    "SEND 6 5 SUBMIT QQ== cGF5bG9hZA==", "UNTIL 6",
                    "SEND 7 5 CLAIM Vw== 10", "UNTIL 7",
                    "SEND 8 5 COMPLETE QQ== 1 ZG9uZQ==", "UNTIL 8",
                    "SEND 8 5 QUERY QQ==", "RUN", "FAULTS",
                ]
                rows = simulate(*commands)
                self.assertEqual(rows, simulate(*commands))
                self.assertIn(["FAULTS", "SATISFIED"], rows)
                hit = next(row for row in rows if row[0] == "FAULT")
                self.assertEqual(hit[3], "1" if side == "REQUEST" else "2")
                self.assertEqual([row[2] for row in events(rows, "TIMEOUT")], ["5"])
                self.assertEqual(events(rows, "RECOVER")[0][7], count)
                delivered = [row for row in events(rows, "RECEIVE") if row[8] != "DROPPED"]
                self.assertEqual([row[8] for row in delivered], [retry, "CLAIMED", "COMPLETED", "FOUND"])
                self.assertEqual(delivered[0][7], "1")
                self.assertEqual(delivered[-1][9:], ["DONE", "QQ==", "cGF5bG9hZA==", "1", "-", "-", "ZG9uZQ=="])

    def test_copy_then_delay_second_delivery(self):
        rows = simulate("FAULT copy REQUEST 1 1 COPY 0 REQUIRED",
                        "FAULT wait REQUEST 1 2 DELAY 3 REQUIRED", SUBMIT, "RUN", "FAULTS")
        self.assertIn(["FAULTS", "SATISFIED"], rows)
        self.assertEqual(events(rows, "DELIVER_RESUME")[0][2], "3")
        self.assertEqual(len(events(rows, "SYNC")), 1)
        self.assertEqual(events(rows, "RECEIVE")[-1][8:10], ["LATE", "DUPLICATE"])

    def test_delayed_response_crosses_restart(self):
        rows = simulate("FAULT delay RESPONSE 1 1 DELAY 5 REQUIRED",
                        "SEND 0 2 SUBMIT QQ== eA==", "CRASH 3", "RESTART 4", "RUN")
        self.assertEqual(events(rows, "TIMEOUT")[0][2], "2")
        self.assertEqual(events(rows, "RECEIVE_RESUME")[0][8:10], ["LATE", "CREATED"])

    def test_fault_priority_and_unmatched_rule(self):
        rows = simulate("FAULT first REQUEST 1 1 DROP 0 REQUIRED",
                        "FAULT second REQUEST 1 1 COPY 0 OPTIONAL",
                        "FAULT missing RESPONSE 1 1 DROP 0 REQUIRED",
                        "SEND 0 1 QUERY QQ==", "RUN", "FAULTS")
        self.assertIn(["RULE", "second", "SHADOWED"], rows)
        self.assertIn(["RULE", "missing", "PENDING"], rows)
        self.assertIn(["FAULTS", "INCONCLUSIVE"], rows)
        self.assertFalse(events(rows, "DECIDE"))

    def test_response_copy_and_invalid_rules(self):
        rows = simulate("FAULT bad REQUEST 1 1 DELAY 0 REQUIRED",
                        "FAULT copy RESPONSE 1 1 COPY 1 REQUIRED",
                        "FAULT copy RESPONSE 1 1 DROP 0 REQUIRED",
                        "SEND 0 2 QUERY QQ==", "RUN", "FAULTS", errors=2)
        self.assertFalse(events(rows, "TIMEOUT"))
        self.assertEqual([row[8:] for row in events(rows, "RECEIVE")],
                         [["NOT_FOUND"], ["LATE", "NOT_FOUND"]])
        self.assertIn(["FAULTS", "SATISFIED"], rows)

    def test_competing_workers(self):
        setup = [SUBMIT, "RUN", "SEND 1 0 CLAIM VzE= 10", "SEND 1 0 CLAIM VzI= 10", "STATUS"]
        candidates = [row for row in simulate(*setup) if row[0] == "NEXT"]
        self.assertEqual(len(candidates), 2)
        for candidate, worker in zip(candidates, ["VzE=", "VzI="]):
            commands = [*setup, "STEP " + candidate[1], "RUN"]
            rows = simulate(*commands)
            for _ in range(2):
                self.assertEqual(rows, simulate(*commands))
            responses = events(rows, "RECEIVE")
            self.assertEqual(responses[1][8:], ["CLAIMED", "QQ==", "eA==", "1", "11", worker])
            self.assertEqual(responses[2][8:], ["NO_READY_TASK"])
            self.assertEqual(len(events(rows, "SYNC")), 2)

    def test_crash_boundary(self):
        for stop, state in [("SYNC", "NOT_FOUND"), ("APPLY", "FOUND")]:
            setup = [SUBMIT, "RUN " + stop, "CRASH 0", "STATUS"]
            crash = next(row[1] for row in simulate(*setup) if row[0] == "NEXT" and row[3] == "CRASH")
            rows = simulate(*setup, "STEP " + crash, "RESTART 0", "RUN", QUERY, "RUN")
            self.assertEqual(events(rows, stop)[0][8], "INVALIDATED")
            self.assertEqual(events(rows, "RECOVER")[0][6], "2")
            result = events(rows, "RECEIVE")[0]
            self.assertEqual(result[8], state)
            if state == "FOUND":
                self.assertEqual(result[9:13], ["READY", "QQ==", "eA==", "0"])

    def test_delivery_and_timeout(self):
        rows = simulate("SEND 2 1 SUBMIT QQ== eA==", "UNTIL 1", "STATUS", "RUN")
        self.assertEqual(events(rows, "TIMEOUT")[0][2], "1")
        self.assertEqual(events(rows, "RECEIVE")[0][8:10], ["LATE", "CREATED"])
        rows = simulate("SEND 0 1 SUBMIT QQ== eA==", "RUN")
        self.assertFalse(events(rows, "TIMEOUT"))

    def test_illegal_selection_preserves_cursor(self):
        rows = simulate("CRASH 2", "RESTART 3", "STEP 2", "STATUS", "UNTIL 2", "UNTIL 1",
                        "STATUS", errors=2)
        states = [row[1:5] for row in rows if row[0] == "STATUS"]
        self.assertEqual(states, [["0", "0", "1", "SERVING"], ["1", "2", "1", "DOWN"]])


if __name__ == "__main__":
    unittest.main()
