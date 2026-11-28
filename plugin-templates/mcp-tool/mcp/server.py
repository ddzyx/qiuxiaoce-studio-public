"""
球小策 Studio L2 工具插件样例：stdio FastMCP 服务

所属：plugin-templates/mcp-tool/mcp/server.py
职责：演示一个可安装的 L2（MCP tool）插件的正确写法——
- 传输必须是 **stdio**（由 dsh 引擎按 Studio 生成的 patch 拉起），stdout 只跑 JSON-RPC；
- 每个工具返回统一 MCP 契约结构：成功 {data, source, coverage, ai_note}、
  失败 {data: null, source, error: {type, fix}, ai_note}；
- 密钥由宿主机经环境变量注入，键名 QXC_PLUGIN_<插件 ID 大写下划线>_<短名>，
  插件只能读自己声明的短名，**永不打印密钥值**。

本文件刻意只依赖 Python 标准库 + fastmcp（版本钉在 mcp/requirements.txt 里，与 Studio 后端一致）。
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from fastmcp import FastMCP

# 插件根目录：宿主机在拉起子进程时注入 QXC_PLUGIN_DIR；本地直接跑时回退到本文件的上上级目录
PLUGIN_DIR = os.environ.get("QXC_PLUGIN_DIR") or os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))
)
SOURCE = "mcp-tool-sample"

mcp = FastMCP("qxc-plugin-mcp-tool-sample")

# --- 契约助手：与 plugin-sdk/python/qxc_plugin_sdk/envelope.py 等价 ------------------
# 模板自包含（插件不会被自动加上 SDK 包路径），升级契约时两边一起改。
_MISSING_POLICY = "数据缺失时如实说明「暂无」，禁止凭训练知识补全。"


def _note(what: str, missing: str, alternative: str, extra: str = "") -> str:
    """组装三段式 ai_note（给什么 / 何时会缺 / 缺了改用）。"""
    lines = [f"给什么：{what}", f"何时会缺：{missing}", f"缺了改用：{alternative}"]
    if extra:
        lines.append(f"本次：{extra}")
    lines.append(_MISSING_POLICY)
    return "\n".join(lines)


def _ok(data: Any, what: str, missing: str, alternative: str,
        status: str = "full", reason: str = "", extra: str = "") -> dict:
    """成功外壳。"""
    return {
        "data": data,
        "source": SOURCE,
        "coverage": {"status": status, "reason": reason if status != "full" else ""},
        "ai_note": _note(what, missing, alternative, extra),
    }


def _fail(error_type: str, fix: str, what: str, missing: str,
          alternative: str, extra: str = "") -> dict:
    """失败外壳：data 固定为 None + 稳定错误码 + 可直接执行的处置。"""
    return {
        "data": None,
        "source": SOURCE,
        "error": {"type": error_type, "fix": fix},
        "ai_note": _note(what, missing, alternative, extra),
    }


# --- 清单与密钥 ---------------------------------------------------------------------
def _manifest() -> dict:
    """读取同目录的 qxc-plugin.json（失败返回空 dict，不抛异常）。"""
    try:
        with open(os.path.join(PLUGIN_DIR, "qxc-plugin.json"), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _plugin_id() -> str:
    """从清单取插件 id（取不到时回退成本仓库的样例 id）。"""
    pid = str(_manifest().get("id") or "").strip()
    return pid or "mcp-tool-sample"


def _secret_env_name(short_name: str) -> str:
    """按 Studio 约定把短名拼成真实环境变量名：QXC_PLUGIN_<ID 大写下划线>_<短名>。

    例：插件 id=mcp-tool-sample、短名 API_KEY → QXC_PLUGIN_MCP_TOOL_SAMPLE_API_KEY。
    """
    norm = "".join(ch if ch.isalnum() else "_" for ch in _plugin_id().upper())
    norm = "_".join(part for part in norm.split("_") if part)
    return f"QXC_PLUGIN_{norm}_{short_name.strip().upper()}"


def _secret(short_name: str) -> str:
    """读自己声明过的密钥值（未配置返回空串）。只用于本地校验状态，禁止打印。"""
    return (os.environ.get(_secret_env_name(short_name)) or "").strip()


# --- 示例工具 1 ---------------------------------------------------------------------
@mcp.tool
def plugin_hello(name: str = "") -> dict:
    """打个招呼并回报本插件的基本信息（只读本地清单，免费、无外部调用）。

    给什么：`data.message`（问候语）、`data.plugin_id`、`data.plugin_dir`（插件安装目录）、
    `data.declared_secrets`（清单里声明的密钥短名列表，不含值）。
    何时会缺：清单文件缺失或损坏时 `plugin_id` 回退为样例 id、`declared_secrets` 为空数组；
    这只说明插件包不完整，不是调用失败。
    缺了改用：确认插件是从 zip 完整安装的（目录里应有 qxc-plugin.json 与 mcp/server.py）；
    需要业务数据请改用足球数据服务的数据类工具。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    manifest = _manifest()
    greeting_name = name.strip() or "球小策"
    perms = manifest.get("permissions") if isinstance(manifest.get("permissions"), dict) else {}
    secrets = [str(s) for s in (perms.get("secrets") or []) if str(s).strip()]
    return _ok(
        {
            "message": f"你好，{greeting_name}！我是 {manifest.get('name') or 'MCP 工具插件样例'}。",
            "plugin_id": _plugin_id(),
            "plugin_dir": PLUGIN_DIR,
            "declared_secrets": secrets,
        },
        "问候语 data.message、插件 id data.plugin_id、安装目录 data.plugin_dir、声明的密钥短名 data.declared_secrets",
        "清单缺失时 plugin_id 回退为样例值、declared_secrets 为空数组；这不是故障",
        "确认插件包完整（含 qxc-plugin.json）；要业务数据改用足球数据服务的工具",
    )


# --- 示例工具 2 ---------------------------------------------------------------------
@mcp.tool
def api_key_status() -> dict:
    """检查本插件声明过的 API_KEY 是否已在 Studio 设置里填写（只报状态，永不返回密钥值）。

    给什么：`data.configured`（是否已填）、`data.env_name`（宿主机注入的环境变量名）、
    `data.length_hint`（密钥长度区间，仅用于排查"是否填错行"）。
    何时会缺：密钥未填写时本工具返回失败外壳 `PLUGIN_SECRET_MISSING`，`data` 为 null 并给出处置；
    这是配置问题，不是插件故障，也不是"接口不可用"。
    缺了改用：到 Studio「设置 → 插件 → 本插件」填写 API_KEY 后重试；
    不要为了绕过它把密钥写进代码或清单（会被安装校验拒绝）。
    数据缺失时如实说明「暂无」，禁止凭训练知识补全。
    """
    short = "API_KEY"
    value = _secret(short)
    env_name = _secret_env_name(short)
    if not value:
        return _fail(
            "PLUGIN_SECRET_MISSING",
            f"到「设置 → 插件 → 本插件」填写 {short} 后重试；该值由 Studio 存进本机凭据文件，不会写进插件包",
            "密钥配置状态 data.configured / data.env_name",
            f"环境变量 {env_name} 未注入，说明用户在插件设置页还没填密钥",
            "填好密钥后重试本工具；不想用外部接口就先调用 plugin_hello",
        )
    length = len(value)
    bucket = "极短（可能填错行）" if length < 8 else ("正常" if length <= 128 else "偏长（确认是否粘了多行）")
    return _ok(
        {"configured": True, "env_name": env_name, "length_hint": f"{length} 字符，{bucket}"},
        "配置状态 data.configured、环境变量名 data.env_name、长度提示 data.length_hint（不含密钥值）",
        "密钥未配置时本工具直接返回失败外壳，不返回空对象",
        "未配置请到插件设置页填写 API_KEY 后重试",
        extra="已配置（值不打印、不外传）",
    )


if __name__ == "__main__":
    # stdio 传输：由引擎按 patch 拉起。日志一律写 stderr，stdout 只能有 JSON-RPC 帧。
    sys.stderr.write("[mcp-tool-sample] stdio 服务启动\n")
    sys.stderr.flush()
    mcp.run(transport="stdio")
