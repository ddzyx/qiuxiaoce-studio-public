"""云同步定时自动上传调度（可选，默认关闭）。

设计对齐settle_scheduler：本地后台任务，按工作台设置 sync_auto_interval_minutes
周期上传快照；间隔 0 = 关闭。三重前置（开关/间隔/登录态）任一不满足即空转等待，
不会静默联网；数据无变化时按指纹跳过，避免空转重复上传。

隐私：只有「系统设置 → 备份与同步」打开 sync_enabled 且用户把自动上传间隔设为非 0 才会触发。
"""
from __future__ import annotations

import asyncio
import time

from . import settings_service, sync_service

# 首次运行延迟：给启动初始化让位，也让短命进程（测试/一次性命令）不触发上传
FIRST_DELAY_SECONDS = 120
# 空转复查间隔：设置改动能在 ≤30s 内生效，不必等满一个周期
IDLE_POLL_SECONDS = 30

KEY_LAST_AUTO_AT = "sync_auto_last_at"
KEY_LAST_AUTO_SKIP = "sync_auto_last_skip"

_task: asyncio.Task | None = None
_next_run_at: int | None = None


def interval_minutes() -> int:
    """生效的自动上传间隔（分钟，0 = 关闭）。"""
    return sync_service.auto_interval_minutes()


def status() -> dict:
    """调度状态（开关/间隔/运行中/下次运行时间/上次结果）。"""
    settings = settings_service.get_workbench_settings()
    last_auto = (settings.get(KEY_LAST_AUTO_AT) or "").strip()
    return {
        "enabled": interval_minutes() > 0,
        "interval_minutes": interval_minutes(),
        "running": bool(_task and not _task.done()),
        "next_run_at": _next_run_at,
        "last_auto_at": int(last_auto) if last_auto.isdigit() else None,
        "last_skip": settings.get(KEY_LAST_AUTO_SKIP) or None,
        "eligible": sync_service.sync_enabled() and sync_service.linked(),
    }


async def run_once(force: bool = False) -> dict:
    """执行一次自动上传；不满足条件或数据无变化时跳过并记录原因。

    Args:
        force: 忽略指纹比对（手动触发时用）。

    Returns:
        {"ok": bool, "skipped": str | None, "revision": int | None, "error": str | None}
    """
    if not sync_service.sync_enabled():
        return _skip("云同步开关未打开")
    if not sync_service.linked():
        return _skip("未登录球小策账号")
    try:
        signature = sync_service.local_signature()
        if not force and settings_service.get_workbench_settings().get(sync_service.KEY_AUTO_SIGNATURE) == signature:
            return _skip("本地数据无变化")
        result = await sync_service.push()
    except sync_service.SyncError as e:
        # push 内部已记录 last_error / last_error_at，这里只回报给调度状态
        _record_auto(skip=None)
        return {"ok": False, "skipped": None, "revision": None, "error": str(e)}
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        # 预期外异常（如快照构建缺陷）：同样记入 last_error 供面板与提醒可见，
        # 不能让单次异常逃出调度循环
        _record_error(str(e))
        _record_auto(skip=None)
        return {"ok": False, "skipped": None, "revision": None, "error": f"{type(e).__name__}: {e}"}
    _record_auto(skip=None)
    return {"ok": True, "skipped": None, "revision": result.get("revision"), "error": None}


def _record_error(message: str) -> None:
    """预期外异常也进 last_error 链（脱敏：只记类型与消息，不含堆栈中的路径值）。"""
    settings_service.set_internal_settings({
        sync_service.KEY_LAST_ERROR: str(message)[:500],
        sync_service.KEY_LAST_ERROR_AT: int(time.time()),
    })


def _skip(reason: str) -> dict:
    """记录跳过原因（不视为失败，不进未读提醒）。"""
    _record_auto(skip=reason)
    return {"ok": True, "skipped": reason, "revision": None, "error": None}


def _record_auto(skip: str | None) -> None:
    """写调度自身状态（上次实际尝试时间 / 上次跳过原因）。"""
    settings_service.set_internal_settings({
        KEY_LAST_AUTO_AT: int(time.time()),
        KEY_LAST_AUTO_SKIP: skip or "",
    })


async def _loop() -> None:
    """调度主循环：分片睡眠，设置变更可即时生效。单次失败记录后继续，不终止调度。"""
    global _next_run_at
    await asyncio.sleep(FIRST_DELAY_SECONDS)
    while True:
        interval = interval_minutes()
        if interval <= 0:
            _next_run_at = None
            await asyncio.sleep(IDLE_POLL_SECONDS)
            continue
        await run_once()
        _next_run_at = int(time.time()) + interval * 60
        while True:
            await asyncio.sleep(min(IDLE_POLL_SECONDS, max(1, _next_run_at - time.time())))
            if interval_minutes() != interval or time.time() >= _next_run_at:
                break


def start() -> None:
    """随应用启动调度任务（重复调用安全）。"""
    global _task
    if _task and not _task.done():
        return
    _task = asyncio.create_task(_loop(), name="qxc-sync-scheduler")


async def stop() -> None:
    """应用关闭时取消调度任务。"""
    global _task, _next_run_at
    if not _task:
        return
    _task.cancel()
    try:
        await _task
    except asyncio.CancelledError:
        pass
    _task = None
    _next_run_at = None
