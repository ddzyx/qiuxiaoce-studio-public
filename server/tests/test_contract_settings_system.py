"""契约改造回归（settings / system / materials / docs）：统一外壳 + 注册表错误码。

纯本地测试：数据目录、凭据文件、资产全部落临时目录（QXC_DATA_DIR），
不联网、不触发真实 MCP 服务（账本路径用桩替代），不改真实数据。

运行方式：
    cd server && .venv/bin/python tests/test_contract_settings_system.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1]
STUDIO_ROOT = SERVER_DIR.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(STUDIO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一条断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


TMP = Path(tempfile.mkdtemp(prefix="qxc-contract-ssm-"))
from _iso import isolate, isolate_assets  # noqa: E402

isolate(TMP)
isolate_assets(TMP)

# 数据源与模型密钥必须由本测试控制（运行时环境变量优先，会掩盖被测分支）
os.environ.pop("QXC_DATASOURCE", None)
os.environ.pop("QXC_LLM_API_KEY", None)
os.environ.pop("CPA_API_KEY", None)

from app.db import init_db  # noqa: E402

init_db()

from fastapi.testclient import TestClient  # noqa: E402

import app.main as app_main  # noqa: E402
from app.routers.settings import _unwrap_ledger  # noqa: E402

client = TestClient(app_main.app, base_url="http://127.0.0.1:8620")


def _cjk(text: str) -> bool:
    """是否含中文（用来拦「英文原始报错直接透给用户」）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


def _ok_body(resp, status: int = 200) -> tuple[bool, dict]:
    """校验成功外壳：状态码/字段齐全/data 非必填/ai_note 三段式长度且中文。"""
    body = resp.json()
    good = (
        resp.status_code == status
        and body.get("code") == status
        and {"msg", "data", "ai_note", "request_id"} <= set(body)
        and bool(body.get("request_id"))
        and len(body.get("ai_note") or "") >= 40
        and _cjk(body.get("msg") or "")
        and _cjk(body.get("ai_note") or "")
        and "error" not in body
    )
    return good, body


def _err_body(resp, status: int, err_type: str) -> tuple[bool, dict]:
    """校验失败外壳：状态码/error.type/fix/data 为 null/msg 与 ai_note 中文。"""
    body = resp.json()
    err = body.get("error") or {}
    good = (
        resp.status_code == status
        and body.get("code") == status
        and body.get("data") is None
        and err.get("type") == err_type
        and bool(err.get("fix"))
        and _cjk(err.get("fix") or "")
        and _cjk(body.get("msg") or "")
        and _cjk(body.get("ai_note") or "")
        and isinstance(err.get("context"), dict)
        and isinstance(err.get("retryable"), bool)
    )
    return good, body


def test_system() -> None:
    """system 路由：checks / credentials-check / notices / mark_seen。"""
    print("== system ==")
    r = client.get("/api/system/checks")
    good, body = _ok_body(r)
    keys = [i["key"] for i in (body.get("data") or {}).get("items", [])]
    check("checks 200 + 外壳 + ai_note", good, r.text[:200])
    check("checks 含六项本地检查（新增数据源状态）",
          keys == ["db", "credentials", "engine_config", "settle", "sync", "datasources"], str(keys))
    check("checks ai_note 讲清 level 与 action 跳转",
          "level" in body["ai_note"] and "action" in body["ai_note"], body["ai_note"][:80])

    r = client.get("/api/system/checks", params={"depth": "deep"})
    good, body = _ok_body(r)
    check("checks deep 200 + 含数据服务探活",
          good and "mcp" in [i["key"] for i in body["data"]["items"]], r.text[:200])

    r = client.get("/api/system/checks", params={"depth": "wrong"})
    good, _ = _err_body(r, 422, "VALIDATION_FAILED")
    check("checks 非法 depth → 422 VALIDATION_FAILED", good, r.text[:200])

    r = client.get("/api/system/credentials-check")
    good, body = _ok_body(r)
    check("credentials-check 200 + 外壳", good, r.text[:200])
    report = body.get("data") or {}
    check("credentials-check 只报键名/类别/来源与问题，不含凭据值",
          {"files", "keys", "issues"} <= set(report)
          and all("configured" in k and "sources" in k for k in report.get("keys", [])),
          json.dumps(report, ensure_ascii=False)[:200])

    r = client.get("/api/system/notices")
    good, body = _ok_body(r)
    check("notices 200 + unread 与 items 一致",
          good and body["data"]["unread"] == len(body["data"]["items"]), r.text[:200])

    for kind in ("settle", "sync"):
        r = client.post(f"/api/system/notices/{kind}/seen")
        good, body = _ok_body(r)
        check(f"标记 {kind} 已读 200", good and not any(i["kind"] == kind for i in body["data"]["items"]),
              r.text[:200])

    r = client.post("/api/system/notices/nonexistent/seen")
    good, _ = _err_body(r, 404, "SYSTEM_NOTICE_KIND_UNKNOWN")
    check("未知提醒类型 → 404 SYSTEM_NOTICE_KIND_UNKNOWN", good, r.text[:200])


def test_materials() -> None:
    """materials 路由：列表/粘贴/上传/详情/预览/确认/删除的成功与失败路径。"""
    print("== materials ==")
    r = client.get("/api/materials")
    good, body = _ok_body(r)
    check("列表 200 + 外壳", good and body["data"] == [], r.text[:200])

    r = client.post("/api/materials/paste", json={"name": "探针材料", "text": "阿森纳近期状态：胜 3 平 1 负 1"})
    good, body = _ok_body(r, 201)
    mid = (body.get("data") or {}).get("id")
    check("粘贴 201 + data.id", good and isinstance(mid, int), r.text[:200])

    r = client.get(f"/api/materials/{mid}")
    good, body = _ok_body(r)
    check("详情 200 + status=draft", good and body["data"]["status"] == "draft", r.text[:200])

    r = client.get("/api/materials/999999")
    good, _ = _err_body(r, 404, "NOT_FOUND")
    check("不存在 → 404 NOT_FOUND", good, r.text[:200])

    r = client.get(f"/api/materials/{mid}/preview")
    good, body = _ok_body(r)
    check("预览 200 + 本地候选未验证",
          good and body["data"]["line_count"] >= 1 and body["data"]["entities_verified"] is False, r.text[:120])

    r = client.post(f"/api/materials/{mid}/verify-entities")
    good, body = _ok_body(r)
    check("实体验证 200（数据服务不可达时如实返回空候选）",
          good and body["data"]["entities_verified"] is True, r.text[:200])

    # 失败路径：类型 / 编码 / 大小
    r = client.post("/api/materials/upload", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")})
    good, body = _err_body(r, 415, "MATERIALS_TYPE_UNSUPPORTED")
    check("上传 PDF → 415 MATERIALS_TYPE_UNSUPPORTED", good and ".pdf" in json.dumps(body), r.text[:200])

    r = client.post("/api/materials/upload", files={"file": ("b.txt", "球队：阿森纳".encode("gbk"), "text/plain")})
    good, _ = _err_body(r, 415, "MATERIALS_ENCODING_INVALID")
    check("上传 GBK 文本 → 415 MATERIALS_ENCODING_INVALID", good, r.text[:200])

    r = client.post("/api/materials/upload", files={"file": ("c.txt", b"x" * (10 * 1024 * 1024 + 1), "text/plain")})
    good, body = _err_body(r, 413, "MATERIALS_TOO_LARGE")
    check("上传超 10MB → 413 MATERIALS_TOO_LARGE 且 msg 带限制值",
          good and "10" in body["msg"], r.text[:200])

    # 确认：用途为空 / 成功 / 重复确认
    r = client.post(f"/api/materials/{mid}/confirm", json={"purpose": "   ", "entities": []})
    good, _ = _err_body(r, 400, "MATERIALS_PURPOSE_EMPTY")
    check("确认用途为空 → 400 MATERIALS_PURPOSE_EMPTY", good, r.text[:200])

    r = client.post(f"/api/materials/{mid}/confirm",
                    json={"purpose": "本场两队近期状态分析", "entities": [{"name": "阿森纳"}]})
    good, body = _ok_body(r)
    check("确认 200 + status=confirmed 且注入工作区",
          good and body["data"]["status"] == "confirmed" and body["data"]["workspace_path"], r.text[:200])
    check("确认后写入材料说明文件",
          (TMP / "workspace" / "materials" / "MATERIALS_INDEX.md").is_file())

    r = client.post(f"/api/materials/{mid}/confirm", json={"purpose": "再确认一次"})
    good, _ = _err_body(r, 409, "MATERIALS_ALREADY_CONFIRMED")
    check("重复确认 → 409 MATERIALS_ALREADY_CONFIRMED", good, r.text[:200])

    r = client.delete(f"/api/materials/{mid}")
    good, body = _ok_body(r)
    check("删除 200 + data.deleted（不再是 204 空体）",
          good and body["data"] == {"id": mid, "deleted": True}, r.text[:200])
    r = client.delete(f"/api/materials/{mid}")
    good, _ = _err_body(r, 404, "NOT_FOUND")
    check("重复删除 → 404 NOT_FOUND", good, r.text[:200])


def test_settings_privacy_datasource() -> None:
    """settings 路由：隐私四开关与数据源切换。"""
    print("== settings · 隐私 / 数据源 ==")
    r = client.get("/api/settings/privacy")
    good, body = _ok_body(r)
    check("隐私 200 + 四开关默认全关",
          good and body["data"]["telemetry_enabled"] is False, r.text[:200])

    r = client.put("/api/settings/privacy", json={})
    good, _ = _err_body(r, 400, "SETTINGS_NO_UPDATE")
    check("空更新 → 400 SETTINGS_NO_UPDATE", good, r.text[:200])

    r = client.put("/api/settings/privacy", json={"unknown_key": True})
    good, _ = _err_body(r, 400, "SETTINGS_PRIVACY_KEY_UNKNOWN")
    check("未知隐私键 → 400 SETTINGS_PRIVACY_KEY_UNKNOWN（不静默丢弃）", good, r.text[:200])

    r = client.put("/api/settings/privacy", json={"telemetry_enabled": True})
    good, body = _ok_body(r)
    check("改遥测 200 + msg 说明改动项",
          good and body["data"]["telemetry_enabled"] is True and "telemetry_enabled" in body["msg"], r.text[:200])
    check("遥测变化时 ai_note 说明引擎实例已重建",
          "引擎实例" in body["ai_note"], body["ai_note"][:80])

    r = client.get("/api/settings/datasource")
    good, body = _ok_body(r)
    data = body["data"] or {}
    check("数据源 200 + 默认启用内置演示源（主源 builtin-demo，策略 primary_only，默认上限 20）",
          good and data.get("primary") == "builtin-demo" and data.get("strategy") == "primary_only"
          and data.get("qxc_cloud_ready") is False
          and data.get("metered_call_limit") == 20
          and data.get("metered_call_limit_effective") == 20, r.text[:260])
    check("数据源按插件口径列出每个源的状态（available/ready/reason/metered）",
          good and "builtin-demo" in (data.get("options") or {})
          and {"available", "ready", "reason", "metered"} <= set((data.get("options") or {}).get("builtin-demo") or {}),
          str((data.get("options") or {}).get("builtin-demo"))[:240])

    r = client.put("/api/settings/datasource",
                   json={"sources": [{"id": "not-a-source", "enabled": True}]})
    good, _ = _err_body(r, 400, "SETTINGS_DATASOURCE_UNKNOWN")
    check("未知数据源 id → 400 SETTINGS_DATASOURCE_UNKNOWN", good, r.text[:200])

    r = client.put("/api/settings/datasource",
                   json={"sources": [{"id": "builtin-demo", "enabled": False}]})
    good, _ = _err_body(r, 400, "SETTINGS_DATASOURCE_EMPTY")
    check("一个源都不启用 → 400 SETTINGS_DATASOURCE_EMPTY", good, r.text[:200])

    r = client.put("/api/settings/datasource",
                   json={"sources": [{"id": "builtin-qxc-cloud", "enabled": True}]})
    good, body = _err_body(r, 409, "SETTINGS_DATASOURCE_CLOUD_NOT_READY")
    check("无密钥启用云端 → 409 且说明登录领取密钥、不回退演示",
          good and "登录" in body["ai_note"] and "演示" in body["ai_note"], r.text[:240])

    r = client.put("/api/settings/datasource",
                   json={"sources": [{"id": "official-local-import", "enabled": True},
                                     {"id": "builtin-demo", "enabled": True}],
                         "strategy": "fallback"})
    good, body = _ok_body(r)
    check("启用本地导入为主源 + fallback 策略 → 200 且顺序保留",
          good and (body["data"] or {}).get("primary") == "official-local-import"
          and (body["data"] or {}).get("strategy") == "fallback", r.text[:240])

    r = client.put("/api/settings/datasource",
                   json={"sources": [{"id": "builtin-demo", "enabled": True}], "strategy": "primary_only"})
    good, body = _ok_body(r)
    check("切回内置演示源 200", good and (body["data"] or {}).get("primary") == "builtin-demo",
          r.text[:200])

    r = client.put("/api/settings/datasource", json={"metered_call_limit": 0})
    good, _ = _err_body(r, 400, "SETTINGS_DATASOURCE_METERED_LIMIT_INVALID")
    check("单轮调用上限 0 → 400 SETTINGS_DATASOURCE_METERED_LIMIT_INVALID", good, r.text[:200])

    r = client.put("/api/settings/datasource", json={"metered_call_limit": True})
    good, _ = _err_body(r, 400, "SETTINGS_DATASOURCE_METERED_LIMIT_INVALID")
    check("单轮调用上限布尔值 → 400 SETTINGS_DATASOURCE_METERED_LIMIT_INVALID", good, r.text[:200])

    r = client.put("/api/settings/datasource", json={"metered_call_limit": 35})
    good, body = _ok_body(r)
    check("修改单轮调用上限为 35 → 200 且持久化生效",
          good and (body["data"] or {}).get("metered_call_limit") == 35
          and (body["data"] or {}).get("metered_call_limit_effective") == 35,
          r.text[:240])
    import sys as _sys
    _mcp_dir = str(Path(__file__).resolve().parents[2] / "mcp-football")
    if _mcp_dir not in _sys.path:
        _sys.path.insert(0, _mcp_dir)
    import datasource_router as _dsr
    _old_env = os.environ.pop("QXC_METERED_CALL_LIMIT", None)
    try:
        check("datasource_router 即时读取工作台修改的上限 35", _dsr.metered_call_limit() == 35, str(_dsr.metered_call_limit()))
    finally:
        if _old_env is not None:
            os.environ["QXC_METERED_CALL_LIMIT"] = _old_env
    r = client.put("/api/settings/datasource", json={"metered_call_limit": 20})
    good, _ = _ok_body(r)
    check("恢复单轮调用上限为默认 20", good, r.text[:200])


def test_settings_workbench_and_wallpaper() -> None:
    """settings 路由：工作台设置与壁纸（含 FileResponse 放行）。"""
    print("== settings · 工作台 / 壁纸 ==")
    r = client.get("/api/settings/workbench")
    good, _ = _ok_body(r)
    check("工作台设置 200", good, r.text[:200])

    r = client.put("/api/settings/workbench", json={"settings": {}})
    good, _ = _err_body(r, 400, "SETTINGS_NO_UPDATE")
    check("空设置 → 400 SETTINGS_NO_UPDATE", good, r.text[:200])

    r = client.put("/api/settings/workbench", json={"settings": {"wallpaper_path": "/etc/passwd"}})
    good, _ = _err_body(r, 400, "SETTINGS_WORKBENCH_KEY_UNKNOWN")
    check("内部键 wallpaper_path → 400 SETTINGS_WORKBENCH_KEY_UNKNOWN", good, r.text[:200])

    r = client.put("/api/settings/workbench", json={"settings": {"settle_interval_minutes": 9999}})
    good, body = _err_body(r, 400, "SETTINGS_WORKBENCH_SETTLE_INVALID")
    check("结算间隔越界 → 400 且 msg 带 0-1440 限制",
          good and "1440" in body["msg"], r.text[:200])

    r = client.put("/api/settings/workbench", json={"settings": {"default_model": "../evil"}})
    good, _ = _err_body(r, 400, "SETTINGS_WORKBENCH_MODEL_INVALID")
    check("非法模型标识 → 400 SETTINGS_WORKBENCH_MODEL_INVALID", good, r.text[:200])

    r = client.put("/api/settings/workbench",
                   json={"settings": {"default_model": "org/model-1", "settle_interval_minutes": 0}})
    good, body = _ok_body(r)
    check("合法设置 200 + 回写生效",
          good and body["data"]["default_model"] == "org/model-1"
          and body["data"]["settle_interval_minutes"] == "0", r.text[:200])

    r = client.get("/api/settings/wallpaper")
    good, body = _err_body(r, 404, "NOT_FOUND")
    check("无壁纸 → 404 NOT_FOUND（resource=壁纸）", good and "壁纸" in body["msg"], r.text[:200])

    r = client.post("/api/settings/wallpaper", files={"file": ("w.txt", b"not an image", "text/plain")})
    good, body = _err_body(r, 415, "SETTINGS_WALLPAPER_TYPE_UNSUPPORTED")
    check("壁纸类型不支持 → 415 且 fix 列出允许格式",
          good and "jpg" in body["error"]["fix"], r.text[:200])

    r = client.post("/api/settings/wallpaper",
                    files={"file": ("w.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32, "image/png")})
    good, body = _ok_body(r)
    check("上传壁纸 200 + data 含路径", good and bool(body["data"].get("wallpaper_path")), r.text[:200])

    r = client.get("/api/settings/wallpaper")
    check("取壁纸原样放行（图片字节流，不套外壳）",
          r.status_code == 200 and r.headers.get("content-type", "").startswith("image/")
          and r.content.startswith(b"\x89PNG"), f"{r.status_code} {r.headers.get('content-type')}")

    r = client.delete("/api/settings/wallpaper")
    good, body = _ok_body(r)
    check("清除壁纸 200 + data 不再含 wallpaper_path",
          good and "wallpaper_path" not in body["data"], r.text[:200])
    r = client.get("/api/settings/wallpaper")
    check("清除后 404", r.status_code == 404, str(r.status_code))


def test_settings_llm() -> None:
    """settings 路由：LLM 配置读取/保存/连通性自检（含密钥缺失分支，必须在保存密钥前跑）。"""
    print("== settings · 模型接入 ==")
    r = client.get("/api/settings/llm")
    good, body = _ok_body(r)
    check("读配置 200 + 密钥脱敏", good and body["data"]["has_key"] is False, r.text[:200])

    r = client.post("/api/settings/llm/test", json={})
    good, _ = _err_body(r, 409, "LLM_NOT_CONFIGURED")
    check("未配密钥自检 → 409 LLM_NOT_CONFIGURED", good, r.text[:200])

    r = client.post("/api/settings/llm/test", json={"base_url": "ftp://x", "api_key": "k" * 12})
    good, _ = _err_body(r, 400, "SETTINGS_LLM_BASE_URL_INVALID")
    check("自检地址非法 → 400 SETTINGS_LLM_BASE_URL_INVALID", good, r.text[:200])

    r = client.put("/api/settings/llm", json={"base_url": "ftp://x"})
    good, _ = _err_body(r, 400, "SETTINGS_LLM_BASE_URL_INVALID")
    check("保存地址非法 → 400 SETTINGS_LLM_BASE_URL_INVALID", good, r.text[:200])

    r = client.put("/api/settings/llm", json={"api_key": "short"})
    good, _ = _err_body(r, 400, "SETTINGS_LLM_KEY_INVALID")
    check("保存密钥格式非法 → 400 SETTINGS_LLM_KEY_INVALID", good, r.text[:200])

    r = client.put("/api/settings/llm", json={})
    good, _ = _err_body(r, 400, "SETTINGS_NO_UPDATE")
    check("保存空更新 → 400 SETTINGS_NO_UPDATE", good, r.text[:200])

    r = client.put("/api/settings/llm", json={"base_url": "http://127.0.0.1:1/v1", "api_key": "sk-test-" + "0" * 12})
    good, body = _ok_body(r)
    check("保存合法配置 200 + has_key 为真", good and body["data"]["has_key"] is True, r.text[:200])
    check("密钥不落 JSON", "api_key" not in json.loads((TMP / "config" / "llm.json").read_text(encoding="utf-8")))
    check("密钥写入隔离凭据文件（A 类）", (TMP / "config" / ".env").is_file())

    r = client.post("/api/settings/llm/test", json={})
    good, _ = _err_body(r, 502, "SETTINGS_LLM_UNREACHABLE")
    check("网关不可达 → 502 SETTINGS_LLM_UNREACHABLE（可重试）", good, r.text[:200])
    check("不可达错误可重试标记为 true", r.json()["error"]["retryable"] is True, r.text[:200])


def test_settings_ledger() -> None:
    """settings 路由：账本兼容解包（新结构/错误结构/旧结构）与 MCP 不可达路径。"""
    print("== settings · 用量账本 ==")
    data, note, source = (_unwrap_ledger({"data": [{"model": "m"}], "source": "ledger",
                                          "coverage": {"days": 7}, "ai_note": "已返回 1 个模型"})
                          .values())
    check("新结构 {data,source,coverage,ai_note} 取 data", data == [{"model": "m"}], str(data))
    check("新结构的 ai_note 透传并附覆盖范围", "已返回" in note and "覆盖范围" in note, str(note))
    check("新结构的 source 单独取出", source == "ledger", str(source))

    try:
        _unwrap_ledger({"data": None, "error": "账本库不存在", "ai_note": "查询失败"})
        check("{data:null,error,ai_note} 转成错误码", False, "未抛错")
    except Exception as e:  # noqa: BLE001
        check("{data:null,error,ai_note} 转成错误码",
              getattr(e, "err_type", "") == "SETTINGS_LEDGER_QUERY_FAILED", repr(e))

    check("旧结构（纯 list）原样返回", _unwrap_ledger([{"model": "m"}])["data"] == [{"model": "m"}])
    try:
        _unwrap_ledger([{"error": "账本库不存在，请先在宿主环境运行 ledger/sync.py"}])
        check("旧结构单条 error 转成查询失败", False, "未抛错")
    except Exception as e:  # noqa: BLE001
        check("旧结构单条 error 转成查询失败",
              getattr(e, "err_type", "") == "SETTINGS_LEDGER_QUERY_FAILED", repr(e))

    # 数据服务桩：把成功路径（旧结构 list / 新结构带 ai_note）与两类失败都覆盖到
    import app.services.mcp_client as mcp_client

    original_call = mcp_client.call_tool

    async def fake_list(name, arguments=None):
        return [{"model": "m1", "calls": 3}]

    async def fake_new_shape(name, arguments=None):
        return {"data": [{"session_id": "s1"}], "source": "ledger",
                "coverage": {"days": 7}, "ai_note": "数据服务已返回按会话汇总"}

    async def fake_error_shape(name, arguments=None):
        return {"data": None, "error": "账本库不可读", "ai_note": "查询失败"}

    async def fake_query_error(name, arguments=None):
        raise RuntimeError("数据查询失败：no such table: usage_ledger")

    async def fake_unreachable(name, arguments=None):
        raise RuntimeError("数据服务暂不可用：ConnectError")

    try:
        mcp_client.call_tool = fake_list
        r = client.get("/api/settings/ledger/summary")
        good, body = _ok_body(r)
        check("账本成功路径 200 + 旧结构 list 原样返回",
              good and body["data"] == [{"model": "m1", "calls": 3}], r.text[:200])

        mcp_client.call_tool = fake_new_shape
        r = client.get("/api/settings/ledger/by-session")
        good, body = _ok_body(r)
        check("账本新结构 200 + 取 data 并把服务 ai_note 透传外壳",
              good and body["data"] == [{"session_id": "s1"}] and "数据服务已返回" in body["ai_note"],
              r.text[:200])

        mcp_client.call_tool = fake_error_shape
        r = client.get("/api/settings/ledger/records")
        good, _ = _err_body(r, 502, "SETTINGS_LEDGER_QUERY_FAILED")
        check("账本 {data:null,error} → 502 查询失败", good, r.text[:200])

        mcp_client.call_tool = fake_query_error
        r = client.get("/api/settings/ledger/records")
        good, _ = _err_body(r, 502, "SETTINGS_LEDGER_QUERY_FAILED")
        check("工具报查询错 → 502（不是 503）", good, r.text[:200])

        mcp_client.call_tool = fake_unreachable
        r = client.get("/api/settings/ledger/records")
        good, _ = _err_body(r, 503, "SETTINGS_LEDGER_UNAVAILABLE")
        check("连接失败 → 503（可重试）", good and r.json()["error"]["retryable"] is True, r.text[:200])
    finally:
        mcp_client.call_tool = original_call

    r = client.get("/api/settings/ledger/summary")
    if r.status_code == 200:
        good, _ = _ok_body(r)
        check("账本汇总 200（本地 MCP 在线）", good, r.text[:200])
    else:
        good, _ = _err_body(r, 503, "SETTINGS_LEDGER_UNAVAILABLE")
        check("MCP 不可达 → 503 SETTINGS_LEDGER_UNAVAILABLE", good, r.text[:200])

    r = client.get("/api/settings/ledger/records", params={"days": 0})
    good, _ = _err_body(r, 422, "VALIDATION_FAILED")
    check("账本参数越界 → 422 VALIDATION_FAILED", good, r.text[:200])


def test_system_docs_and_metrics() -> None:
    """system 新增接口：离线文档抽屉 / 顶栏核心指标 / 轻量调度中心契约回归。"""
    print("== system · docs / metrics / scheduler ==")
    r = client.get("/api/system/docs")
    good, body = _ok_body(r)
    check("离线文档目录 200 + items/tree/total",
          good and isinstance(body["data"].get("items"), list)
          and isinstance(body["data"].get("tree"), list)
          and body["data"].get("total", 0) > 0, r.text[:200])

    r = client.get("/api/system/docs/readme")
    good, body = _ok_body(r)
    check("单篇文档 readme 200 + content_md 与 headings",
          good and body["data"].get("slug") == "readme"
          and bool(body["data"].get("content_md"))
          and isinstance(body["data"].get("headings"), list), r.text[:200])

    r = client.get("/api/system/docs/no-such-doc")
    good, _ = _err_body(r, 404, "SYSTEM_DOC_NOT_FOUND")
    check("不存在的文档 slug → 404 SYSTEM_DOC_NOT_FOUND", good, r.text[:200])

    r = client.get("/api/system/docs/..%2F..%2Fserver%2F.env")
    check("路径穿越 slug 被拒（404）", r.status_code == 404, str(r.status_code))

    r = client.get("/api/system/metrics")
    good, body = _ok_body(r)
    check("顶栏指标 200 + 关键字段齐全",
          good and {"settled_count", "hits_count", "pending_count", "provider_label", "scheduler_running"}
          <= set(body["data"]), r.text[:200])

    r = client.get("/api/system/scheduler")
    good, body = _ok_body(r)
    check("调度中心 200 + jobs/logs",
          good and isinstance(body["data"].get("jobs"), list)
          and isinstance(body["data"].get("logs"), list), r.text[:200])

    r = client.put("/api/system/scheduler/unknown_job", json={"enabled": True})
    good, _ = _err_body(r, 404, "SCHEDULER_JOB_NOT_FOUND")
    check("未知调度任务 → 404 SCHEDULER_JOB_NOT_FOUND", good, r.text[:200])

    r = client.put("/api/system/scheduler/auto_settle", json={"interval_minutes": 999999})
    good, _ = _err_body(r, 422, "SCHEDULER_INTERVAL_INVALID")
    check("非法调度间隔 → 422 SCHEDULER_INTERVAL_INVALID", good, r.text[:200])


def test_envelope_consistency() -> None:
    """外壳一致性：request_id 头、错误 data 为 null、未知路由走注册表码。"""
    print("== 外壳一致性 ==")
    r = client.get("/api/settings/privacy")
    check("响应头带 X-Request-Id 且与 body.request_id 一致",
          bool(r.headers.get("X-Request-Id")) and r.headers["X-Request-Id"] == r.json()["request_id"],
          str(r.headers.get("X-Request-Id")))
    r = client.get("/api/nope-not-exist")
    good, _ = _err_body(r, 404, "API_NOT_FOUND")
    check("未知接口 → 404 API_NOT_FOUND", good, r.text[:200])


def main() -> None:
    """执行全部用例。"""
    test_system()
    test_materials()
    test_settings_privacy_datasource()
    test_settings_workbench_and_wallpaper()
    test_settings_llm()
    test_settings_ledger()
    test_system_docs_and_metrics()
    test_envelope_consistency()
    print(f"\n结果：通过 {passed} / 失败 {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
