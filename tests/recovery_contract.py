"""用独立构造的旧格式日志验证真实进程恢复、尾部修复和错误退出。"""

from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import zlib


def frame(event):
    """按小端长度与 CRC32 编码事件，避免测试与被测日志编码器共享实现。"""
    return struct.pack("<II", len(event), zlib.crc32(event)) + event


def verify(path, content, expected, *, corrupt=False):
    """启动真实进程两次，核对响应、退出状态和恢复后的逐字节内容。"""
    path.write_bytes(content)
    for _ in range(2):
        process = subprocess.run(
            [sys.argv[1], "queue", "--log", str(path)], input="QUERY\tQQ==\nQUERY\tQg==\n",
            capture_output=True, text=True, timeout=10,
        )
        if corrupt:
            if process.returncode != 70 or "RECOVERY_ERROR" not in process.stderr or process.stdout:
                raise AssertionError(process)
        else:
            first = "FOUND\tREADY\tQQ==\teA==\t0\t-\t-\t-" if expected else "NOT_FOUND"
            if process.returncode or process.stdout.splitlines() != [first, "NOT_FOUND"]:
                raise AssertionError(process)
        if path.read_bytes() != expected:
            raise AssertionError("unexpected bytes after recovery")


with TemporaryDirectory() as directory:
    log = Path(directory) / "queue.log"
    first = frame(b"S\tQQ==\teA==")
    second = frame(b"S\tQg==\teQ==")
    verify(log, b"", b"")
    verify(log, first, first)
    for cut in (3, len(second) // 2, len(second) - 1):
        verify(log, first + second[:cut], first)
    damaged = first + second[:-1] + bytes([second[-1] ^ 1])
    verify(log, damaged, damaged, corrupt=True)
