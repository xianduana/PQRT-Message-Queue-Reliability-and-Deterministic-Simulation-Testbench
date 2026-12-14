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
