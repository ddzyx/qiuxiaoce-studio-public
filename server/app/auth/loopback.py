"""一次性 loopback 回调服务（RFC 8252）：接收授权服务器的 302 回调。

生命周期：单次授权一个实例——随机空闲端口、只处理一个 /callback 请求、
5 分钟超时自毁；state 在回调侧比对，不符即按失败处理并销毁服务。
"""
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)


def _workbench_url() -> str:
    """获取本机工作台入口 URL（供无法自动关窗时兜底跳转）。"""
    raw = (os.environ.get("QXC_PORT") or "8620").strip()
    try:
        port = int(raw)
        if not 1 <= port <= 65535:
            port = 8620
    except ValueError:
        port = 8620
    return f"http://127.0.0.1:{port}/"


_PAGE_OK_TEMPLATE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>授权完成</title></head><body style="font-family:sans-serif;text-align:center;padding-top:80px"><h2>✓ 授权完成</h2><p id="qxc-auth-tip">正在返回球小策工作台…</p><p id="qxc-auth-back" hidden><a href="__WORKBENCH_URL__">立即返回球小策工作台</a></p><script>(function(){var home="__WORKBENCH_URL__";try{if(window.opener&&!window.opener.closed){window.opener.focus();}}catch(e){}try{window.opener=null;window.close();}catch(e){}setTimeout(function(){var tip=document.getElementById("qxc-auth-tip");if(tip){tip.textContent="授权已完成，当前窗口未能自动关闭，请手动关闭；即将跳转回球小策工作台…";}var back=document.getElementById("qxc-auth-back");if(back){back.hidden=false;}setTimeout(function(){window.location.replace(home);},1500);},500);})();</script></body></html>"""
PAGE_OK = _PAGE_OK_TEMPLATE.replace("__WORKBENCH_URL__", _workbench_url())
# 说明：浏览器只允许脚本关闭由 window.open 打开的窗口；登录入口保留 opener 以支持自动关窗。
# 若浏览器仍阻止 window.close，500ms 后提示手动关闭并展示返回链接，1.5s 后自动跳转回工作台。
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
