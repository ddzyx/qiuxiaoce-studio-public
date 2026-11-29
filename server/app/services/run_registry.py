"""运行注册表：进行中引擎运行的事件缓冲与多订阅分发（SSE 断线重连基石）。

模型：一次引擎运行 = 一个 RunHandle。事件带自增 seq 全量缓冲；
订阅者（SSE 连接）从任意 seq 起重放并续传实时事件，实现断线重连。
进程级内存态：服务重启后老会话只读回放（wb_messages 快照），属 P1 既定策略。
"""
import asyncio
import threading
import time
from dataclasses import dataclass, field


@dataclass
class RunHandle:
    """一次进行中运行的共享状态。

    Attributes:
        session_id: 会话 id。
        seq: 已发布事件的最大序号。
        events: 全量事件缓冲（断线重连重放用）。
        subscribers: 当前订阅的 SSE 队列。
        finished: 本轮是否已收尾（注册表据此允许同会话再次发消息）。
        stop_event: 取消信号。直连通路每收一个增量就检查它；stop 接口置位后
            本轮尽快以「部分正文 + done(stopped=true)」收尾。引擎通路不使用它
            （引擎的 stop 是杀子进程），留在这里是为了两条通路共用同一个句柄模型。
    """

    session_id: int
    seq: int = 0
    events: list[dict] = field(default_factory=list)
    subscribers: list[asyncio.Queue] = field(default_factory=list)
    finished: bool = False
    started_at: int = field(default_factory=lambda: int(time.time()))
    stop_event: threading.Event = field(default_factory=threading.Event)

    def publish(self, event: dict) -> dict:
        """追加事件（赋 seq 后广播给全部订阅者），返回带 seq 的事件。"""
        self.seq += 1
        framed = {"seq": self.seq, **event}
        self.events.append(framed)
        for q in list(self.subscribers):
            try:
                q.put_nowait(framed)
            except asyncio.QueueFull:  # 订阅者消费过慢，丢弃保整体（单机场景罕见）
                pass
        return framed

    def subscribe(self, last_seq: int) -> tuple[list[dict], asyncio.Queue]:
        """订阅：返回（需立即重放的事件列表, 实时事件队列）。"""
        replay = [e for e in self.events if e["seq"] > last_seq]
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self.subscribers.append(q)
        return replay, q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        """退订：SSE 连接断开时调用。"""
        if q in self.subscribers:
            self.subscribers.remove(q)


class RunRegistry:
    """session_id -> RunHandle 注册表（线程安全，服务进程级单例）。"""

    def __init__(self) -> None:
        self._runs: dict[int, RunHandle] = {}
        self._lock = threading.Lock()

    def try_begin(self, session_id: int) -> RunHandle | None:
        """登记一次新运行；同会话已有未结束运行则返回 None（会话互斥）。

        此前实现是直接替换旧句柄：同一会话可并发起两次引擎运行，两次运行都会
        落库助手消息、共享同一个 holder 串行排队，stop 还会互相误杀，语义混乱。
        改为一票制：调用方拿到 None 即回 409，请用户先停止或等待完成。
        """
        handle = RunHandle(session_id=session_id)
        with self._lock:
            existing = self._runs.get(session_id)
            if existing is not None and not existing.finished:
                return None
            self._runs[session_id] = handle
        return handle

    def get(self, session_id: int) -> RunHandle | None:
        """取会话当前运行（无则 None）。"""
        with self._lock:
            return self._runs.get(session_id)

    def is_running(self, session_id: int) -> bool:
        """查询会话当前是否有未结束的运行。"""
        with self._lock:
            handle = self._runs.get(session_id)
            return handle is not None and not handle.finished

    def end(self, session_id: int, handle: "RunHandle") -> None:
        """运行结束：仅当该会话当前登记的仍是本句柄时才摘除。

        同会话连发时 begin() 会替换旧句柄，旧运行的收尾若按 session_id 直接 pop，
        会把新运行的句柄误删（新运行断线重连将 409）——句柄比对杜绝此竞态。
        缓冲随进程生命周期保留（单机桌面场景量级可控）；
        结束后 get() 返回 None，重连走 wb_messages 历史快照。
        """
        with self._lock:
            if self._runs.get(session_id) is handle:
                self._runs.pop(session_id, None)


# 进程级单例（main.py 装配时也可挂 app.state，此处模块级最简）
registry = RunRegistry()
