"""通过真实 HTTP 接口驱动现有裕刻服务（黑盒）。

与 ``marginwake.verification.endpoint`` 同样的方式：临时目录 SQLite +
随机端口 + 真实 ``marginwake.http.listen`` / ``Service``，但核对实验室
自带最小 JSON 客户端，不调用任何核算函数。
"""

import json
import logging
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from marginwake.http import listen
from marginwake.service import Service

PREFIX = "/api/margin/v1/workspaces"

# 安静一点：服务线程的访问日志不进核对报告
logging.getLogger("marginwake.http").setLevel(logging.ERROR)


class ApiError(RuntimeError):
    def __init__(self, status: int, payload: dict):
        self.status = status
        self.payload = payload
        super().__init__(f"HTTP {status}: {payload}")


class LiveInterface:
    def __init__(self, base: str):
        self.base = base

    def _call(self, path: str, body=None, expected=200):
        url = self.base + PREFIX + path
        raw = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = Request(url, raw, {"Content-Type": "application/json"})
        try:
            reply = urlopen(request, timeout=10)
        except HTTPError as exc:
            reply = exc
        with reply:
            data = reply.read()
            status = reply.status
            parsed = json.loads(data) if data else None
        if status != expected:
            raise ApiError(status, parsed or {})
        return parsed

    def register(self, contract: dict):
        return self._call("", contract, expected=201)

    def append(self, wid: str, samples: list[dict]):
        return self._call(f"/{wid}/samples", {"samples": samples}, expected=200)

    def assessment(self, wid: str, end: int, revision: int | None = None):
        query = f"?end={end}"
        if revision is not None:
            query += f"&revision={revision}"
        return self._call(f"/{wid}/assessment{query}")

    def trace(self, wid: str, source: str, end: int, revision: int | None = None):
        query = f"?end={end}"
        if revision is not None:
            query += f"&revision={revision}"
        return self._call(f"/{wid}/trace/{source}{query}")

    def contrast(self, wid: str, end: int, origin: int, target: int):
        return self._call(
            f"/{wid}/contrast?end={end}&origin={origin}&target={target}")

    def seal(self, wid: str, change_ref: str, end: int, revision: int):
        return self._call(f"/{wid}/evidence",
                          {"change_ref": change_ref, "end": end,
                           "revision": revision}, expected=201)


@contextmanager
def live_server():
    with TemporaryDirectory(prefix="verify-lab-") as folder:
        db_path = Path(folder) / "lab.sqlite"
        service = Service(db_path)
        server = listen(service, 0)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02},
                        daemon=True)
        thread.start()
        try:
            yield LiveInterface(f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            thread.join(timeout=10)
            server.server_close()
