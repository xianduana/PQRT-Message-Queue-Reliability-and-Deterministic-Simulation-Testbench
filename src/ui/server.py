"""本地 PQRT 演示台入口：提供静态页面和串行会话 API。"""

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
from threading import Lock

from pipeline import PipelineRun, catalog, validate_plan
from session import Session


ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).with_name("static")
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/pipeline.js": ("pipeline.js", "text/javascript; charset=utf-8"),
    "/pipeline-replay.js": ("pipeline-replay.js", "text/javascript; charset=utf-8"),
}
PIPELINE_ROUTES = {"/api/pipeline", "/api/pipeline/steps", "/api/pipeline/stop"}


class DemoServer(ThreadingHTTPServer):
    def __init__(self, address, executable, artifacts, timeout):
        self.lock = Lock()
        self.session_args = (executable, artifacts, timeout)
        self.session = Session(*self.session_args)
        self.pipeline = None
        super().__init__(address, DemoHandler)


class DemoHandler(BaseHTTPRequestHandler):
    def _send(self, status, body, content_type):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # HTTP 客户端关闭时，已完成的队列操作仍保留在会话里。
            pass

    def _json(self, status, value):
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _local_request(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host in {f"127.0.0.1:{port}", f"localhost:{port}"} and (
            origin is None or origin == f"http://{host}"
        ):
            return True
        self._json(HTTPStatus.FORBIDDEN, {"error": "请从演示台本机地址访问"})
        return False

    def do_GET(self):
        if not self._local_request():
            return
        if self.path == "/api/session":
            with self.server.lock:
                snapshot = self.server.session.snapshot()
                self._json(HTTPStatus.OK, {"session": snapshot})
        elif self.path == "/api/pipeline":
            with self.server.lock:
                self._json(HTTPStatus.OK, {"catalog": catalog(), "run": self._pipeline_snapshot()})
        elif self.path in FILES:
            name, content_type = FILES[self.path]
            self._send(HTTPStatus.OK, (STATIC / name).read_bytes(), content_type)
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "页面不存在"})

    def _read_body(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请发送 application/json 请求")
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 6:
            raise ValueError("请求长度无效")
        if not 0 < int(length) <= 512 * 1024:
            raise ValueError("请求内容过大或为空")
        self.connection.settimeout(30)
        data = json.loads(self.rfile.read(int(length)))
        if not isinstance(data, dict):
            raise ValueError("请求必须是 JSON 对象")
        return data

    def do_POST(self):
        if not self._local_request():
            return
        if self.path not in {"/api/session", "/api/session/actions"} | PIPELINE_ROUTES:
            self._json(HTTPStatus.NOT_FOUND, {"error": "接口不存在"})
            return
        try:
            data = self._read_body()
        except (ValueError, TimeoutError, RecursionError) as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": f"请求无效：{error}"})
            return
        if not self.server.lock.acquire(blocking=False):
            self._json(HTTPStatus.CONFLICT, {"error": "有操作正在执行，请等待当前步骤结束"})
            return
        try:
            if self.path in PIPELINE_ROUTES:
                self._pipeline_post(data)
                return
            session = self.server.session
            if data.get("sessionId") != session.id:
                self._json(HTTPStatus.CONFLICT, {"error": "会话已更新，请刷新后再操作", "session": session.snapshot()})
                return
            result = None
            if self.path == "/api/session":
                next_session = Session(*self.server.session_args, data.get("scenario"), data.get("window"))
                session.close()
                session = self.server.session = next_session
            else:
                action, params = data.get("action"), data.get("params", {})
                if not isinstance(action, str) or not isinstance(params, dict):
                    raise ValueError("操作名或参数无效")
                result = session.act(action, params)
            self._json(HTTPStatus.OK, {"result": result, "session": session.snapshot()})
        except ValueError as error:
            current = ({"run": self._pipeline_snapshot()} if self.path in PIPELINE_ROUTES else
                       {"session": self.server.session.snapshot()})
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error), **current})
        finally:
            self.server.lock.release()

    def _pipeline_snapshot(self):
        pipeline = self.server.pipeline
        return pipeline.snapshot() if pipeline else None

    def _pipeline_post(self, data):
        pipeline = self.server.pipeline
        if data.get("runId") != (pipeline.session.id if pipeline else None):
            self._json(HTTPStatus.CONFLICT, {"error": "运行已更新，请刷新流水线", "run": self._pipeline_snapshot()})
            return
        if self.path == "/api/pipeline":
            if pipeline and pipeline.status in {"PENDING", "RUNNING"}:
                raise ValueError("请先结束当前运行")
            title, steps = validate_plan(data.get("title"), data.get("steps"))
            self.server.pipeline = PipelineRun(self.server.session_args, title, steps)
        elif not pipeline:
            raise ValueError("请先创建运行")
        elif self.path == "/api/pipeline/stop":
            pipeline.stop()
        else:
            index = data.get("index")
            if type(index) is not int:
                raise ValueError("无效的步骤序号")
            pipeline.execute_next(index)
        self._json(HTTPStatus.OK, {"run": self._pipeline_snapshot()})


def main():
    parser = argparse.ArgumentParser(description="运行 PQRT 本地交互演示台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--pqrt", type=Path, default=ROOT / "build/Release/pqrt.exe")
    parser.add_argument("--artifacts", type=Path, default=ROOT / "artifacts/ui")
    parser.add_argument("--timeout", type=float, default=5, help="每条队列命令的超时秒数")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port 须在 0 至 65535 之间")
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout 须为有限正数")
    executable = args.pqrt.resolve()
    if not executable.is_file():
        parser.error(f"找不到 PQRT 可执行文件：{executable}。请先构建或指定 --pqrt")
    bind = ("127.0.0.1", args.port)
    try:
        server = DemoServer(bind, executable, args.artifacts.resolve(), args.timeout)
    except OSError as error:
        parser.error(f"无法监听本机端口：{error}")
    with server:
        print(f"PQRT UI: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with server.lock:
                server.session.close()
                if server.pipeline:
                    server.pipeline.stop()


if __name__ == "__main__":
    main()
