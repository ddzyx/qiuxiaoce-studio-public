"""二次开发工作台专用独立 dsh 引擎适配器（与足球推演 dsh 及 AI 管家彻底隔离）。

所属：球小策 Studio 后端（app/engine）。
主要职责：
1. 使用独立的 `DSH_DEV_HOME = DATA_DIR / "dsh_dev_home"`、`cwd = STUDIO_ROOT` 与
   二开记忆目录 `DATA_DIR / "dev-memory"`，不挂载 `mcp-football`（避免误耗数据点数）；
2. 根据每条二开会话的「执行模式 + 主角色预设 + 规则包 + 自定义规则模板」动态派生
   `studio-dev-<fp>.patch.yml` 注入 `personaPrefix`，规则调整后自动热刷新空闲引擎实例；
3. 自动确保初始源码基线锁定，并在可能改写代码的轮次前自动创建安全快照；
4. 支持运行中途插话（`inject`）、停止（`stop`）与全链路 `scrub_secrets()` 凭据脱敏。
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

from .. import config as app_config
from . import dsh_runner, ops_dsh_runner
from .adapter import EngineEvent
from ..services import dev_rules_service, ops_snapshot_service

logger = logging.getLogger(__name__)


def dev_home_dir() -> Path:
    """二次开发工作台专属 dsh_home（随 DATA_DIR 动态推导，支持隔离测试）。"""
    return Path(app_config.DATA_DIR) / "dsh_dev_home"


def dev_memory_dir() -> Path:
    """二次开发工作台独立记忆目录（与足球研究 memory、ops-memory 彻底隔离）。"""
    return Path(app_config.DATA_DIR) / "dev-memory"


def _base_patch_path() -> Path:
    return Path(app_config.ASSETS_DIR) / "patches" / "studio-dev.patch.yml"


def _ensure_dev_memory_seed() -> None:
    """初始化二次开发独立记忆目录（首次为空时写入种子索引）。"""
    mem_dir = dev_memory_dir()
    mem_dir.mkdir(parents=True, exist_ok=True)
    idx = mem_dir / "MEMORY.md"
    if not idx.exists():
        idx.write_text(
            "# 球小策 Studio 二次开发记忆（二开工作台专用）\n\n"
            "- 本目录记录个人二次开发偏好、新增模块结构、踩坑经验与自定义约定，与足球推演记忆彻底隔离。\n"
            "- 动手前先读 `AGENTS.md` 与 `ai-docs/AI代码地图--功能到文件索引-20261128.md`。\n"
            "- 严禁记录任何真实密钥、令牌、密码或 `.env` 原始内容。\n",
            encoding="utf-8",
        )


def effective_dev_patches(
    *,
    mode: str = "plan_first",
    role_preset_id: str = "architect",
    rule_pack_ids: list[str] | None = None,
    custom_rule_ids: list[str] | None = None,
) -> tuple[str, ...]:
    """按当前会话的规则与预设拼装并缓存派生 patch 文件列表。"""
    from .rules_loader import _build_merged_text, web_tool_override_patch

    base = _base_patch_path()
    out: list[str] = []
    if base.is_file():
        fp = dev_rules_service.prompt_fingerprint(
            mode=mode,
            role_preset_id=role_preset_id,
            rule_pack_ids=rule_pack_ids,
            custom_rule_ids=custom_rule_ids,
        )
        merged_file = dev_home_dir() / "patches" / f"studio-dev-{fp}.patch.yml"
        rules_text = dev_rules_service.build_effective_dev_prompt(
            mode=mode,
            role_preset_id=role_preset_id,
            rule_pack_ids=rule_pack_ids,
            custom_rule_ids=custom_rule_ids,
        )
        merged = _build_merged_text(base.read_text(encoding="utf-8"), rules_text)
        if merged is None:
            out.append(str(base))
        else:
            merged_file.parent.mkdir(parents=True, exist_ok=True)
            if not merged_file.is_file() or merged_file.read_text(encoding="utf-8") != merged:
                merged_file.write_text(merged, encoding="utf-8")
            out.append(str(merged_file))
    web_patch = web_tool_override_patch(dev_home_dir() / "patches")
    if web_patch:
        out.append(web_patch)
    return tuple(out)


class _DevHarnessHolder:
    """二次开发专用 DeepSeekHarness 持有器（cwd=STUDIO_ROOT，dsh_home=dsh_dev_home）。"""

    def __init__(
        self,
        *,
        mode: str = "plan_first",
        role_preset_id: str = "architect",
        rule_pack_ids: list[str] | None = None,
        custom_rule_ids: list[str] | None = None,
        prompt_fp: str = "",
        max_tokens: int = 32768,
        timeout: float = 600.0,
        model_override: str | None = None,
    ):
        from deepseek_harness import DeepSeekHarness

        base_url, api_key, model = dsh_runner._load_llm_config(model_override)
        _ensure_dev_memory_seed()
        dev_home = dev_home_dir()
        dev_home.mkdir(parents=True, exist_ok=True)
        studio_root = Path(app_config.STUDIO_ROOT).resolve()
        rt_provider, rt_base_url, provider_patch = dsh_runner.resolve_dsh_runtime_llm(
            base_url,
            api_key,
            model,
            patches_dir=dev_home / "patches",
            max_tokens=max_tokens,
        )
        base_patches = effective_dev_patches(
            mode=mode,
            role_preset_id=role_preset_id,
            rule_pack_ids=rule_pack_ids,
            custom_rule_ids=custom_rule_ids,
        )
        patches = (*base_patches, provider_patch) if provider_patch else base_patches

        self._lock = threading.Lock()
        self.model = model
        self.mode = mode
        self.prompt_fp = prompt_fp
        self.busy = False
        self._reserved = 0
        self.closed = False
        self._resumed: set[str] = set()

        self.harness = DeepSeekHarness(
            dsh_home=str(dev_home),
            cwd=str(studio_root),
            provider=rt_provider,
            model=model,
            base_url=rt_base_url,
            api_key=api_key,
            max_tokens=max_tokens,
            request_timeout_seconds=timeout,
            patches=patches,
            env=dsh_runner._engine_env(),
        )
        self.harness.start()

    @property
    def in_use(self) -> bool:
        return self.busy or self._reserved > 0

    def reserve(self) -> None:
        self._reserved += 1

    def release(self) -> None:
        self._reserved = max(0, self._reserved - 1)

    def run(self, prompt: str, session_id: str, on_notice):
        """在锁保护下同步运行一轮二开 dsh 会话（含凭据防篡改哨兵与重启后 resume_session 续接）。"""
        with self._lock:
            if self.closed:
                raise dsh_runner.EngineStopped("二次开发引擎本次运行已被停止，请重新发送。")
            self.busy = True
            cred_snap = ops_dsh_runner.snapshot_credential_files()
            try:
                try:
                    return self._run_settled(prompt, session_id, on_notice)
                except Exception as e:  # noqa: BLE001
                    if "already exists" not in str(e) or session_id in self._resumed:
                        raise
                    self.harness.resume_session(session_id)
                    self._resumed.add(session_id)
                    return self._run_settled(prompt, session_id, on_notice)
            finally:
                ops_dsh_runner.verify_and_restore_credential_files(cred_snap, caller="dev_harness")
                self.busy = False

    def _run_settled(self, prompt: str, session_id: str, on_notice):
        return dsh_runner._HarnessHolder._run_settled(self, prompt, session_id, on_notice)

    def inject(self, session_id: str, prompt: str) -> bool:
        """向进行中的二开会话中途注入补充指令，不打断当前推理。"""
        if self.closed or not self.busy:
            return False
        from deepseek_harness.api import normalize_input

        try:
            self.harness.client.session_prompt(session_id, normalize_input(prompt))
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("二开会话 %s 中途注入指令失败：%s", session_id, ops_dsh_runner.scrub_secrets(str(exc)))
            return False

    def close(self) -> None:
        self.closed = True
        try:
            self.harness.close()
        except Exception:  # noqa: BLE001
            logger.exception("dev dsh harness close 失败")


class DevDshAdapter:
    """二次开发工作台专用引擎适配器（支持规则指纹热更新、中途插话、快照保护与中止）。"""

    def __init__(self, max_tokens: int = 32768, timeout: float = 600.0, options_provider=None):
        self._max_tokens = max_tokens
        self._timeout = timeout
        self._options_provider = options_provider
        self._holders: dict[str, _DevHarnessHolder] = {}
        self._last_used: dict[str, float] = {}
        self._cancel_events: dict[str, threading.Event] = {}
        self._guard = threading.Lock()

    def _holder_for(
        self,
        engine_sid: str,
        *,
        mode: str,
        role_preset_id: str,
        rule_pack_ids: list[str],
        custom_rule_ids: list[str],
        model_override: str | None = None,
    ) -> _DevHarnessHolder:
        fp = dev_rules_service.prompt_fingerprint(
            mode=mode,
            role_preset_id=role_preset_id,
            rule_pack_ids=rule_pack_ids,
            custom_rule_ids=custom_rule_ids,
        )
        opts = self._options_provider() if self._options_provider else {}
        eff_model_arg = (model_override or "").strip() or (opts or {}).get("model")
        _, _, target_model = dsh_runner._load_llm_config(eff_model_arg)
        stale_holder: _DevHarnessHolder | None = None
        with self._guard:
            holder = self._holders.get(engine_sid)
            if holder is not None and not holder.in_use:
                # 若模式、角色预设、勾选规则或生效模型变化，安全重建空闲实例以立即生效
                if holder.mode != mode or holder.prompt_fp != fp or holder.model != target_model:
                    stale_holder = self._holders.pop(engine_sid, None)
                    holder = None
        if stale_holder is not None:
            stale_holder.close()

        with self._guard:
            holder = self._holders.get(engine_sid)
            if holder is None:
                holder = _DevHarnessHolder(
                    mode=mode,
                    role_preset_id=role_preset_id,
                    rule_pack_ids=rule_pack_ids,
                    custom_rule_ids=custom_rule_ids,
                    prompt_fp=fp,
                    max_tokens=self._max_tokens,
                    timeout=self._timeout,
                    model_override=eff_model_arg,
                )
                self._holders[engine_sid] = holder
            self._last_used[engine_sid] = time.time()
            holder.reserve()
        return holder

    def _discard(self, key: str) -> None:
        with self._guard:
            holder = self._holders.pop(key, None)
            self._last_used.pop(key, None)
        if holder is not None:
            holder.close()

    def reset_instances(self) -> int:
        """销毁全部空闲二开引擎实例（规则或模型变更后按需清理）。"""
        with self._guard:
            idle = [sid for sid, h in self._holders.items() if not h.in_use]
            victims = [self._holders.pop(sid) for sid in idle]
            for sid in idle:
                self._last_used.pop(sid, None)
        for h in victims:
            h.close()
        return len(victims)

    async def run(
        self,
        session_id: str,
        prompt: str,
        *,
        mode: str | None = None,
        on_event=None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """执行一轮二开对话，返回正文、思考过程、工具轨迹、用量与改前快照 ID。"""
        session = dev_rules_service.get_dev_session(session_id)
        engine_sid = session.get("engine_session_id") or session_id
        eff_mode = mode if mode in ("plan_first", "auto_edit") else (session.get("mode") or "plan_first")
        role_preset_id = session.get("role_preset_id") or "architect"
        rule_pack_ids = list(session.get("rule_pack_ids") or [])
        custom_rule_ids = list(session.get("custom_rule_ids") or [])

        # 登记本轮取消事件：即使在打快照阶段尚未拉起引擎子进程，stop() 也能立即阻断后续启动
        cancel_ev = threading.Event()
        with self._guard:
            self._cancel_events[session_id] = cancel_ev

        try:
            return await self._run_with_cancel(
                session_id=session_id,
                engine_sid=engine_sid,
                session=session,
                prompt=prompt,
                eff_mode=eff_mode,
                role_preset_id=role_preset_id,
                rule_pack_ids=rule_pack_ids,
                custom_rule_ids=custom_rule_ids,
                model=model,
                on_event=on_event,
                cancel_ev=cancel_ev,
            )
        finally:
            with self._guard:
                if self._cancel_events.get(session_id) is cancel_ev:
                    self._cancel_events.pop(session_id, None)

    async def _run_with_cancel(
        self,
        *,
        session_id: str,
        engine_sid: str,
        session: dict[str, Any],
        prompt: str,
        eff_mode: str,
        role_preset_id: str,
        rule_pack_ids: list[str],
        custom_rule_ids: list[str],
        model: str | None,
        on_event,
        cancel_ev: threading.Event,
    ) -> dict[str, Any]:
        """受取消事件保护的二开单轮执行实现（快照阶段与引擎拉起阶段均可立即中止）。"""
        # 确保初始基线已锁定；auto_edit 模式或 plan_first 第 2 轮起（可能用户已确认动手）自动打轮次快照
        snapshot_id = ""
        auto_snap_enabled = dev_rules_service.get_dev_settings().get("auto_snapshot", True)
        if auto_snap_enabled and not cancel_ev.is_set():
            try:
                await asyncio.to_thread(
                    ops_snapshot_service.ensure_baseline_snapshot,
                    "二次开发初始源码基线（自动锁定）",
                )
                if cancel_ev.is_set():
                    raise asyncio.CancelledError("本轮二开已在快照阶段被用户中止")
                prior_msgs = len(session.get("messages") or [])
                should_take_turn_snap = (eff_mode == "auto_edit") or (prior_msgs >= 2)
                if should_take_turn_snap:
                    snap = await asyncio.to_thread(
                        ops_snapshot_service.create_snapshot,
                        f"二开轮次前自动快照（{session.get('title') or session_id}）",
                        "dev_turn",
                        session_id,
                        kind="dev_turn",
                    )
                    snapshot_id = snap["id"]
                    if on_event and not cancel_ev.is_set():
                        on_event(EngineEvent(type="notification", data={
                            "kind": "snapshot",
                            "snapshot_id": snapshot_id,
                            "text": f"已留存改前源码快照 {snapshot_id}（改坏随时一键恢复）",
                        }))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.exception("二开自动快照失败（不阻塞对话）")

        if cancel_ev.is_set():
            raise asyncio.CancelledError("本轮二开已在启动引擎前被用户中止")

        holder = await asyncio.to_thread(
            self._holder_for,
            engine_sid,
            mode=eff_mode,
            role_preset_id=role_preset_id,
            rule_pack_ids=rule_pack_ids,
            custom_rule_ids=custom_rule_ids,
            model_override=model,
        )

        if cancel_ev.is_set():
            holder.release()
            await asyncio.to_thread(self._discard, engine_sid)
            raise asyncio.CancelledError("本轮二开已在引擎就绪前被用户中止")

        run_state: dict = {
            "text_blocks": [],
            "reasoning_blocks": [],
            "tool_events": [],
            "notice_usage": {},
            "seen_msgs": set(),
        }

        def _emit(ev: EngineEvent) -> None:
            if on_event:
                on_event(ev)

        def _on_notice(n) -> None:
            try:
                payload = getattr(n, "payload", None)
                if not isinstance(payload, dict):
                    return
                ev = payload.get("event", payload)
                if isinstance(ev, dict) and ev.get("type") == "assistant/message":
                    seq = ev.get("seq")
                    sid_of = payload.get("sessionId")
                    if seq is not None and (sid_of, seq) in run_state["seen_msgs"]:
                        return
                    if seq is not None:
                        run_state["seen_msgs"].add((sid_of, seq))
                    is_root = not sid_of or sid_of == engine_sid
                    usage = (ev.get("data") or {}).get("usage")
                    if isinstance(usage, dict):
                        for k, v in usage.items():
                            if not isinstance(v, bool) and isinstance(v, (int, float)):
                                run_state["notice_usage"][k] = run_state["notice_usage"].get(k, 0) + v
                    reason_parts, text_parts = dsh_runner._assistant_blocks(ev)
                    if is_root:
                        for part in reason_parts:
                            clean_part = ops_dsh_runner.scrub_secrets(part)
                            run_state["reasoning_blocks"].append(clean_part)
                            _emit(EngineEvent(type="reasoning_delta", data={"text": clean_part}))
                        for block in text_parts:
                            clean_block = ops_dsh_runner.scrub_secrets(block)
                            run_state["text_blocks"].append(clean_block)
                            _emit(EngineEvent(type="text_delta", data={"text": clean_block}))
                for formatted in dsh_runner._format_notice(payload):
                    if formatted.type == "tool_call":
                        clean_data = ops_dsh_runner.scrub_obj(formatted.data or {})
                        run_state["tool_events"].append({"type": "tool_call", "data": clean_data})
                        _emit(EngineEvent(type="tool_call", data=clean_data))
                    elif formatted.type == "notification":
                        clean_data = ops_dsh_runner.scrub_obj(formatted.data or {})
                        _emit(EngineEvent(type="notification", data=clean_data))
            except Exception:  # noqa: BLE001
                logger.exception("dev 事件回调失败")

        cred_snap = ops_dsh_runner.snapshot_credential_files()
        round_timeout = dsh_runner._round_timeout(self._timeout)
        run_thread = asyncio.create_task(asyncio.to_thread(holder.run, prompt, engine_sid, _on_notice))
        try:
            try:
                result = await asyncio.wait_for(asyncio.shield(run_thread), timeout=round_timeout)
            except asyncio.CancelledError:
                self._discard(engine_sid)
                run_thread.add_done_callback(dsh_runner._swallow_task_exc)
                raise
            except asyncio.TimeoutError as exc:
                self._discard(engine_sid)
                run_thread.add_done_callback(dsh_runner._swallow_task_exc)
                raise RuntimeError(f"二开助手本轮运行超过 {int(round_timeout)} 秒未结束，已中止。") from exc
            except Exception as exc:  # noqa: BLE001
                self._discard(engine_sid)
                if cancel_ev.is_set():
                    raise asyncio.CancelledError("本轮二开已被用户中止") from exc
                if "already exists" in str(exc):
                    new_esid = f"{session_id}-r{int(time.time())}"
                    session = dev_rules_service.get_dev_session(session_id)
                    session["engine_session_id"] = new_esid
                    dev_rules_service.save_dev_session(session)
                    raise dsh_runner.EngineSessionConflict("二开引擎已重置，已切换到新底层会话") from exc
                raise RuntimeError(ops_dsh_runner.scrub_secrets(f"二开引擎运行失败：{exc}")) from exc
        finally:
            holder.release()
            restored_creds = ops_dsh_runner.verify_and_restore_credential_files(
                cred_snap, caller="dev_dsh_runner"
            )
            if restored_creds:
                _emit(EngineEvent(type="notification", data={
                    "kind": "security_alert",
                    "text": "安全哨兵检测到本机凭据文件被意外触碰，已自动无损还原。",
                }))

        if cancel_ev.is_set():
            raise asyncio.CancelledError("本轮二开已被用户中止")

        blocks = [b.strip() for b in run_state["text_blocks"] if b and b.strip()]
        unique: list[str] = []
        for b in blocks:
            if b not in unique:
                unique.append(b)
        final = "\n\n".join(unique).strip() or ops_dsh_runner.scrub_secrets(
            (getattr(result, "final_response", "") or "").strip()
        )
        if not final:
            raise RuntimeError("二开助手未返回有效正文，请重试或检查模型网关配置")

        reasoning_text = "\n\n".join(p.strip() for p in run_state["reasoning_blocks"] if p and p.strip()).strip()
        root_usage = dsh_runner._extract_usage(getattr(result, "events", []))
        usage = dict(root_usage)
        for k, v in run_state["notice_usage"].items():
            usage[k] = max(usage.get(k, 0), v)

        return {
            "final_response": final,
            "reasoning": reasoning_text,
            "events": run_state["tool_events"],
            "usage": usage,
            "model": holder.model,
            "snapshot_id": snapshot_id,
        }

    async def inject(self, session_id: str, prompt: str) -> bool:
        """向进行中的二开会话中途注入补充指令。"""
        try:
            session = dev_rules_service.get_dev_session(session_id)
            esid = session.get("engine_session_id") or session_id
        except FileNotFoundError:
            esid = session_id
        with self._guard:
            holder = self._holders.get(esid)
        if holder is None or not holder.busy:
            return False
        return await asyncio.to_thread(holder.inject, esid, prompt)

    async def stop(self, session_id: str) -> None:
        """中止指定二开会话（先置位取消标记阻断快照后的引擎启动，再清理已拉起的引擎子进程）。"""
        with self._guard:
            ev = self._cancel_events.get(session_id)
            if ev is not None:
                ev.set()
        try:
            session = dev_rules_service.get_dev_session(session_id)
            esid = session.get("engine_session_id") or session_id
        except FileNotFoundError:
            esid = session_id
        await asyncio.to_thread(self._discard, esid)

    async def close(self) -> None:
        """关闭全部二开引擎子进程。"""
        with self._guard:
            holders = list(self._holders.values())
            self._holders.clear()
            self._last_used.clear()
        for h in holders:
            h.close()
