"""一次性 loopback 回调服务（RFC 8252）：接收授权服务器的 302 回调。

生命周期：单次授权一个实例——随机空闲端口、只处理一个 /callback 请求、
5 分钟超时自毁；state 在回调侧比对，不符即按失败处理并销毁服务。
"""
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

PAGE_OK = "<html><body style='font-family:sans-serif;text-align:center;padding-top:80px'><h2>✓ 授权完成</h2><p>请返回球小策工作台，窗口可关闭。</p></body></html>"
PAGE_FAIL = "<html><body style='font-family:sans-serif;text-align:center;padding-top:80px'><h2>✗ 授权失败</h2><p>{msg}</p><p>请返回工作台重试。</p></body></html>"


class LoopbackCallback:
    """一次性本机回调服务器。result 三态：None=未收到；dict(code,state)=成功；dict(error)=失败。"""

    def __init__(self, expected_state: str, timeout: float = 300.0):
        self.expected_state = expected_state
        self.timeout = timeout
        self.result: dict | None = None
        self._done = threading.Event()
        self._server: HTTPServer | None = None
        self.port: int | None = None

    # ------------------------------------------------------------------
    def start(self) -> int:
        """启动并返回实际监听端口。"""
        server = self._server = HTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = server.server_address[1]

        def _serve():
            server.timeout = 0.5
            while not self._done.is_set():
                server.handle_request()

        threading.Thread(target=_serve, daemon=True, name="qxc-auth-loopback").start()
        threading.Timer(self.timeout, self._finish).start()
        return self.port

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.port}/callback"

    def wait(self, timeout: float | None = None) -> dict | None:
        """阻塞等待回调结果（供换令牌协程经 to_thread 调用）。"""
        return self.result if self._done.wait(timeout or self.timeout) else None

    def stop(self) -> None:
        self._finish()

    # ------------------------------------------------------------------
    def _finish(self) -> None:
        if not self._done.is_set():
            self._done.set()
        if self._server:
            threading.Thread(target=self._server.server_close, daemon=True).start()
            self._server = None

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path != "/callback":
                    self._page(404, PAGE_FAIL.format(msg="未知路径"))
                    return
                qs = parse_qs(parsed.query)
                state = (qs.get("state") or [""])[0]
                if state != outer.expected_state:
                    outer.result = {"error": "state_mismatch"}
                    self._page(400, PAGE_FAIL.format(msg="state 校验失败"))
                    outer._finish()
                    return
                if qs.get("error"):
                    outer.result = {"error": (qs.get("error") or ["access_denied"])[0]}
                    self._page(200, PAGE_FAIL.format(msg="你取消了授权"))
                    outer._finish()
                    return
                code = (qs.get("code") or [""])[0]
                if not code:
                    outer.result = {"error": "missing_code"}
                    self._page(400, PAGE_FAIL.format(msg="回调缺少 code"))
                    outer._finish()
                    return
                outer.result = {"code": code, "state": state}
                self._page(200, PAGE_OK)
                outer._finish()

            def _page(self, status: int, html: str):
                body = html.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):  # 静默访问日志
                pass

        return Handler
