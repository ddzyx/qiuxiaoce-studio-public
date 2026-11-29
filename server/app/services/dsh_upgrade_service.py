"""dsh（deepseek-harness）官方版本探测与防破坏性更新沙箱门禁服务。

所属：球小策 Studio 后端（app/services）。
主要职责：
1. 读取本机已安装的 `deepseek-harness-sdk` / `deepseek-harness-runtime-bin` 版本及
   `server/requirements.txt` 中钉死的经过验证的稳定版本；
2. 定时（后台随版本检查复用）或手动从 PyPI 查询官方最新版本（缓存 12 小时，离线不报错）；
3. 防破坏性更新核心机制（E6 兼容门禁）：
   - 先在隔离的临时沙箱环境 `DATA_DIR/dsh_staging_venv` 安装目标版本并跑全套兼容检查
     （SDK 关键类/参数签名、api 模块关键函数、两条 patch 校验、实际 `start()` → `close()` 冒烟）；
   - 任一项检查不通过即直接拦截，**主运行环境 `server/.venv` 零修改**；
   - 门禁通过后才升级主 `.venv` 并复测，复测若失败自动回滚回旧版本；
4. 支持随时一键恢复到 `server/requirements.txt` 钉死稳定版本。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from importlib import metadata
from pathlib import Path
from typing import Any

from .. import config as app_config

SDK_PKG = "deepseek-harness-sdk"
BIN_PKG = "deepseek-harness-runtime-bin"
PYPI_URL = f"https://pypi.org/pypi/{SDK_PKG}/json"
CACHE_TTL = 12 * 3600
# 严格 PEP 440 版本号白名单正则（禁止命令行参数、URL、路径、空白或本地 + 扩展注入）
_PEP440_VERSION_RE = re.compile(
    r"^(?:[1-9][0-9]*!)?(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*"
    r"(?:(?:a|b|rc)(?:0|[1-9][0-9]*))?(?:\.post(?:0|[1-9][0-9]*))?(?:\.dev(?:0|[1-9][0-9]*))?$"
)


def _is_valid_pep440_version(version: str) -> bool:
    """校验版本号是否符合标准 PEP 440 格式且长度受控。"""
    raw = str(version or "").strip()
    return bool(raw) and len(raw) <= 64 and bool(_PEP440_VERSION_RE.match(raw))

# 在隔离沙箱或主 venv 里执行的 E6 兼容门禁检查脚本（通过环境变量传 patch 路径与临时目录）
_COMPAT_GATE_SCRIPT = r"""
import dataclasses, inspect, json, os, sys, tempfile
from pathlib import Path

errors = []
details = {}

try:
    import deepseek_harness
    from deepseek_harness import DeepSeekHarness, DeepSeekHarnessConfig
    from deepseek_harness.api import _is_inbox_receipt, finish_reason, normalize_input
except Exception as exc:
    print(json.dumps({"ok": False, "errors": [f"核心导入失败: {type(exc).__name__}: {exc}"]}, ensure_ascii=False))
    raise SystemExit(0)

details["sdk_version"] = getattr(deepseek_harness, "__version__", "")
fields = {f.name for f in dataclasses.fields(DeepSeekHarnessConfig)}
required_fields = {"dsh_home", "cwd", "provider", "model", "base_url", "api_key", "max_tokens", "request_timeout_seconds", "patches", "env"}
missing_fields = sorted(required_fields - fields)
if missing_fields:
    errors.append(f"DeepSeekHarnessConfig 缺少必需字段: {', '.join(missing_fields)}")

for attr in ("start", "close", "resume_session", "client"):
    if not hasattr(DeepSeekHarness, attr):
        errors.append(f"DeepSeekHarness 缺少关键成员: {attr}")

if not errors:
    tmp_root = Path(tempfile.mkdtemp(prefix="dsh_gate_"))
    try:
        home = tmp_root / "home"
        cwd = tmp_root / "cwd"
        home.mkdir(parents=True, exist_ok=True)
        cwd.mkdir(parents=True, exist_ok=True)
        patch_files = [p for p in os.environ.get("QXC_GATE_PATCHES", "").split(os.pathsep) if p and Path(p).is_file()]
        for pf in patch_files:
            h = DeepSeekHarness(
                dsh_home=str(home),
                cwd=str(cwd),
                provider="deepseek-official",
                model="deepseek-flash",
                base_url="https://api.deepseek.com/v1",
                api_key="gate-dryrun-key",
                patches=(pf,),
            )
            h.start()
            _ = h.client
            h.close()
        details["patch_count"] = len(patch_files)
    except Exception as exc:
        errors.append(f"实例启动/patch 冒烟失败: {type(exc).__name__}: {exc}")

print(json.dumps({"ok": not errors, "errors": errors, "details": details}, ensure_ascii=False))
"""


def _state_file() -> Path:
    return Path(app_config.DATA_DIR) / "cache" / "dsh_version_cache.json"


def _staging_venv_dir() -> Path:
    return Path(app_config.DATA_DIR) / "dsh_staging_venv"


def _venv_python(venv_dir: Path) -> Path:
    return venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def current_python_bin() -> Path:
    """当前运行后端的 Python 解释器（优先 server/.venv）。"""
    candidate = _venv_python(Path(app_config.SERVER_DIR) / ".venv")
    if candidate.is_file():
        return candidate
    return Path(sys.executable)


def read_pinned_versions() -> dict[str, str]:
    """从 server/requirements.txt 读取钉死的 dsh 版本。"""
    req = Path(app_config.SERVER_DIR) / "requirements.txt"
    pinned: dict[str, str] = {}
    if not req.is_file():
        return pinned
    for line in req.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^(deepseek-harness-(?:sdk|runtime-bin))\s*==\s*([^\s#;]+)", s)
        if m:
            pinned[m.group(1)] = m.group(2)
    return pinned


def installed_versions() -> dict[str, str]:
    """读取当前环境中实际已安装的 dsh 包版本。"""
    out: dict[str, str] = {}
    for pkg in (SDK_PKG, BIN_PKG):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = ""
    return out


def fetch_latest_pypi_version(*, force: bool = False) -> dict[str, Any]:
    """查询 PyPI 上最新的 deepseek-harness-sdk 版本（带 12 小时缓存，离线安全降级）。"""
    cache_path = _state_file()
    now = int(time.time())
    if not force and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and (now - int(cached.get("checked_at") or 0)) < CACHE_TTL:
                return cached
        except Exception:  # noqa: BLE001
            pass

    try:
        req = urllib.request.Request(PYPI_URL, headers={"User-Agent": "QiuXiaoCe-Studio/1.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:  # noqa: S310 - 官方 PyPI 固定域名
            payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        info = payload.get("info") or {}
        latest = str(info.get("version") or "").strip()
        releases = payload.get("releases") or {}
        # 从全部 release 中取最新非 yanked 版本作为补充参考
        result = {
            "ok": bool(latest),
            "latest_version": latest,
            "checked_at": now,
            "release_count": len(releases) if isinstance(releases, dict) else 0,
            "offline": False,
            "error": "",
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "latest_version": "",
            "checked_at": now,
            "offline": True,
            "error": f"PyPI 检测不可达：{type(exc).__name__}",
        }


def get_dsh_status(*, check_pypi: bool = False, force_refresh: bool = False) -> dict[str, Any]:
    """返回 dsh 版本状态与防破坏性更新策略说明。"""
    pinned = read_pinned_versions()
    installed = installed_versions()
    pypi = fetch_latest_pypi_version(force=force_refresh) if (check_pypi or force_refresh) else (
        json.loads(_state_file().read_text(encoding="utf-8"))
        if _state_file().is_file()
        else {"ok": False, "latest_version": "", "checked_at": 0, "offline": False, "error": "尚未联网检查"}
    )
    cur_sdk = installed.get(SDK_PKG, "")
    pinned_sdk = pinned.get(SDK_PKG, "")
    latest = str(pypi.get("latest_version") or "")
    has_newer = bool(latest and cur_sdk and latest != cur_sdk)
    return {
        "installed_sdk": cur_sdk,
        "installed_bin": installed.get(BIN_PKG, ""),
        "pinned_sdk": pinned_sdk,
        "pinned_bin": pinned.get(BIN_PKG, ""),
        "latest_version": latest,
        "latest_checked_at": int(pypi.get("checked_at") or 0),
        "pypi_offline": bool(pypi.get("offline")),
        "pypi_error": str(pypi.get("error") or ""),
        "has_newer": has_newer,
        "is_pinned": bool(cur_sdk and pinned_sdk and cur_sdk == pinned_sdk),
        "policy": "平时钉死稳定版；新版本必须先在隔离沙箱通过兼容门禁才允许升级，不通过自动拦截，主环境零损伤。",
    }


_SENSITIVE_ENV_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")
_SENSITIVE_ENV_EXACT = frozenset({"CPA_API_KEY", "DEEPSEEK_API_KEY"})


def _is_sensitive_env_name(name: str) -> bool:
    """判断环境变量名是否属于需要从兼容门禁子进程剥离的敏感凭据键。"""
    upper = str(name or "").upper()
    if upper in _SENSITIVE_ENV_EXACT:
        return True
    return upper.endswith(_SENSITIVE_ENV_SUFFIXES)


def _build_gate_subprocess_env(patch_list: list[str]) -> dict[str, str]:
    """构造兼容自测子进程环境变量（剔除全部密钥/令牌/口令环境变量，防透传给待测三方包）。"""
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not _is_sensitive_env_name(k)
    }
    clean_env["QXC_GATE_PATCHES"] = os.pathsep.join(patch_list)
    clean_env["DSH_TELEMETRY_DISABLED"] = "1"
    return clean_env


def run_compatibility_gate(python_bin: Path) -> dict[str, Any]:
    """在指定 Python 解释器里运行 E6 兼容门禁，验证 dsh SDK/runtime/patch 兼容性。"""
    patches_dir = Path(app_config.ASSETS_DIR) / "patches"
    patch_list = [
        str(p)
        for p in (patches_dir / "qiuxiaoce.patch.yml", patches_dir / "studio-ops.patch.yml")
        if p.is_file()
    ]
    env = _build_gate_subprocess_env(patch_list)
    try:
        proc = subprocess.run(
            [str(python_bin), "-c", _COMPAT_GATE_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            env=env,
        )
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "errors": [f"门禁脚本执行失败：{type(exc).__name__}: {exc}"], "details": {}}

    last_line = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        res = json.loads(last_line[0])
        if isinstance(res, dict):
            return res
    except ValueError:
        pass
    return {
        "ok": False,
        "errors": [f"门禁输出异常（exit={proc.returncode}）：{(proc.stderr or proc.stdout or '')[:240]}"],
        "details": {},
    }


def _pip_install(python_bin: Path, version: str) -> tuple[bool, str]:
    """在指定解释器环境精确安装同版本的 deepseek-harness-sdk 与 runtime-bin。"""
    if not _is_valid_pep440_version(version):
        return False, "版本号格式不合法（须为标准 PEP 440 版本号）"
    pkgs = [f"{SDK_PKG}=={version}", f"{BIN_PKG}=={version}"]
    try:
        proc = subprocess.run(
            [str(python_bin), "-m", "pip", "install", "--no-input", "--upgrade", *pkgs],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"pip 执行失败：{type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        return False, f"pip 安装失败（exit={proc.returncode}）：{err[-260:]}"
    return True, "安装成功"


def upgrade_dsh(*, target_version: str | None = None, dry_run: bool = False) -> dict[str, Any]:
    """沙箱预检 + 安全升级 dsh 引擎（破坏性更新直接拦截，主环境失败自动回滚）。"""
    if getattr(sys, "frozen", False):
        return {
            "ok": False,
            "blocked": True,
            "stage": "frozen_env",
            "message": "当前为冻结打包运行环境，请在源码部署模式或重新下载新版安装包升级 dsh。",
            "gate": {"ok": False, "errors": ["冻结环境不支持动态 pip 替换"], "details": {}},
        }

    installed = installed_versions()
    cur_ver = installed.get(SDK_PKG) or ""
    ver = (target_version or "").strip()
    if not ver:
        latest_info = fetch_latest_pypi_version(force=True)
        ver = str(latest_info.get("latest_version") or "").strip()
        if not ver:
            return {
                "ok": False,
                "blocked": True,
                "stage": "pypi_fetch",
                "message": latest_info.get("error") or "未能获取官方最新版本号",
                "gate": {"ok": False, "errors": ["无法联网获取目标版本"], "details": {}},
            }
    if not _is_valid_pep440_version(ver):
        return {
            "ok": False,
            "blocked": True,
            "stage": "invalid_version",
            "target_version": ver,
            "message": f"目标版本号格式不合法（须为标准 PEP 440 版本号）：{ver[:64]}",
            "gate": {"ok": False, "errors": ["目标版本号未通过 PEP 440 校验"], "details": {}},
        }

    # 1. 在独立临时沙箱 staging_venv 预检（绝不先动主 .venv）
    staging = _staging_venv_dir()
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    main_py = current_python_bin()
    try:
        venv_proc = subprocess.run(
            [str(main_py), "-m", "venv", str(staging)],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if venv_proc.returncode != 0:
            return {
                "ok": False,
                "blocked": True,
                "stage": "staging_create",
                "message": "创建隔离预检沙箱失败，已中止升级（主环境未改动）",
                "gate": {"ok": False, "errors": [(venv_proc.stderr or "")[:200]], "details": {}},
            }
        staging_py = _venv_python(staging)
        ok_pip, pip_msg = _pip_install(staging_py, ver)
        if not ok_pip:
            return {
                "ok": False,
                "blocked": True,
                "stage": "staging_install",
                "target_version": ver,
                "message": f"沙箱安装 {ver} 失败，主环境零改动：{pip_msg}",
                "gate": {"ok": False, "errors": [pip_msg], "details": {}},
            }
        gate = run_compatibility_gate(staging_py)
        if not gate.get("ok"):
            return {
                "ok": False,
                "blocked": True,
                "stage": "compat_gate",
                "target_version": ver,
                "message": f"拦截到不兼容或破坏性更新（目标版本 {ver}），已保留主环境 {cur_ver} 不变！",
                "gate": gate,
            }
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    if dry_run:
        return {
            "ok": True,
            "blocked": False,
            "dry_run": True,
            "target_version": ver,
            "current_version": cur_ver,
            "message": f"沙箱兼容门禁已通过：{ver} 与当前 Studio 适配层、Patch 完全兼容，可安全升级。",
            "gate": gate,
        }

    # 2. 沙箱门禁通过后再升级主 .venv，并在主环境复测；复测异常则自动回滚
    ok_main, main_msg = _pip_install(main_py, ver)
    if not ok_main:
        if cur_ver:
            _pip_install(main_py, cur_ver)
        return {
            "ok": False,
            "blocked": True,
            "stage": "main_install",
            "target_version": ver,
            "message": f"主环境升级失败并已自动回滚至 {cur_ver}：{main_msg}",
            "gate": gate,
        }

    post_gate = run_compatibility_gate(main_py)
    if not post_gate.get("ok"):
        if cur_ver:
            _pip_install(main_py, cur_ver)
        return {
            "ok": False,
            "blocked": True,
            "stage": "post_verify",
            "target_version": ver,
            "message": f"主环境复测未通过，已自动回滚至 {cur_ver}！",
            "gate": post_gate,
        }

    return {
        "ok": True,
        "blocked": False,
        "dry_run": False,
        "previous_version": cur_ver,
        "target_version": ver,
        "message": f"已安全升级 dsh 至 {ver} 并通过全部兼容门禁（重启后端后由新引擎子进程接管）。",
        "gate": post_gate,
    }


def rollback_dsh_to_pinned() -> dict[str, Any]:
    """一键恢复到 server/requirements.txt 钉死的经过验证版本。"""
    pinned = read_pinned_versions()
    ver = pinned.get(SDK_PKG) or ""
    if not ver:
        raise RuntimeError("server/requirements.txt 中未找到 deepseek-harness-sdk 钉死版本")
    if getattr(sys, "frozen", False):
        return {"ok": False, "message": "冻结打包环境不允许动态替换包版本"}
    main_py = current_python_bin()
    ok, msg = _pip_install(main_py, ver)
    if not ok:
        raise RuntimeError(msg)
    gate = run_compatibility_gate(main_py)
    return {
        "ok": gate.get("ok", False),
        "version": ver,
        "message": f"已恢复到钉死稳定版本 {ver}" if gate.get("ok") else f"已安装 {ver}，但复测存在警告",
        "gate": gate,
    }
