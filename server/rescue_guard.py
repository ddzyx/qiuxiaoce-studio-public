"""球小策 Studio 零依赖独立保活应急救援页与守护服务。

所属：球小策 Studio 运维保活层（独立进程/线程，严禁 import app.*）。
设计原则（保活底线）：
1. 只依赖 Python 标准库与仓库根 `qxc_credentials.py`——哪怕 `server/app/` 存在语法错误、
   `web/dist/` 构建损坏、领域库故障，本服务依然 100% 启动可用；
2. 主入口 `server/entry.py` 会在后台拉起本服务（默认 http://127.0.0.1:8629），且当主应用
   `8620` 启动崩溃时自动把 `8620` 切换为同一套应急救援控制台；
3. 核心救援能力：
   - 查看主服务 8620 状态、大模型连通就绪度与最近崩溃日志；
   - 一键回滚任意受控源码快照（直读 `DATA_DIR/ops-backups/`，不走 app 层）；
   - 一键恢复 `server/requirements.txt` 钉死稳定版 `dsh` 引擎；
   - 一键重新拉起主服务 `server/entry.py`；
   - **应急 AI 管家对话**：优先使用 `dsh`（指向项目根 + 携带崩溃日志与 `engine-assets/support-kb/INDEX.md`）；
     若 `dsh` 本身也已损坏，自动降级为纯标准库 `urllib` 直连用户有效 API Key 对话（支持
     `opencode.ai` 自动注入 `x-opencode-session: default` 头），确保只要 Key 有效就永不失联。
4. 安全门禁：仅监听回环、严格校验 Host/Origin 白名单、所有回显经过凭据脱敏。
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

STUDIO_ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = Path(__file__).resolve().parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

import qxc_credentials  # noqa: E402

qxc_credentials.load_into_environ()

_SECRET_PATTERNS = (
    re.compile(r"sk-(?!your-key-here)[A-Za-z0-9_-]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}"),
)

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1"}
SKIP_DIR_NAMES = {"__pycache__", ".pytest_cache", "node_modules", ".venv", ".git", ".vite"}
TRACKED_SUBDIRS = (
    "server/app",
    "web/src",
    "web/dist",
    "mcp-football",
    "judgments",
    "ledger",
    "config",
    "engine-assets/support-kb",
    "engine-assets/patches",
    "engine-assets/rules",
    "engine-assets/report-prompts",
    "engine-assets/skills",
    "scripts",
    "plugin-sdk",
    "ai-docs",
)
TRACKED_FILES = (
    "server/entry.py",
    "server/singleton.py",
    "server/rescue_guard.py",
    "server/requirements.txt",
    "server/requirements-core.txt",
    "qxc_credentials.py",
    "qxc_credit_log.py",
    "qxc_football_store.py",
    "AGENTS.md",
    "VERSION",
    "start.sh",
    "start.bat",
    "update.sh",
    "update.bat",
    "web/package.json",
)


def _data_dir() -> Path:
    raw = (os.environ.get("QXC_DATA_DIR") or "").strip()
    return Path(raw).expanduser() if raw else (STUDIO_ROOT / "data")


def _assets_dir() -> Path:
    raw = (os.environ.get("QXC_ASSETS_DIR") or "").strip()
    return Path(raw).expanduser() if raw else (STUDIO_ROOT / "engine-assets")


def _main_port() -> int:
    try:
        return int((os.environ.get("QXC_PORT") or "8620").strip() or "8620")
    except ValueError:
        return 8620


def _rescue_port() -> int:
    try:
        return int((os.environ.get("QXC_RESCUE_PORT") or "8629").strip() or "8629")
    except ValueError:
        return 8629


def scrub_text(text: str) -> str:
    """脱敏日志与AI输出，绝不透出密钥。"""
    out = str(text or "")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("***", out)
    try:
        for tagged, val in qxc_credentials.read_all_files().items():
            name = tagged.split(":", 1)[1]
            spec = qxc_credentials.spec(name)
            is_sec = spec.get("secret") if spec else any(k in name for k in ("KEY", "SECRET", "TOKEN", "PASSWORD"))
            if is_sec and val and len(val) >= 8 and val in out:
                out = out.replace(val, "***")
    except Exception:  # noqa: BLE001
        pass
    return out


def _read_llm_cfg() -> dict[str, Any]:
    """零 app 依赖读取有效大模型配置（data/config/llm.json 优先 + qxc_credentials）。"""
    cfg_file = _data_dir() / "config" / "llm.json"
    data: dict[str, Any] = {}
    try:
        if cfg_file.is_file():
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
    except Exception:  # noqa: BLE001
        pass

    base_url = (str(data.get("base_url") or "").strip() or (os.environ.get("QXC_LLM_BASE_URL") or "").strip()).rstrip("/")
    provider = (str(data.get("provider") or "").strip() or (os.environ.get("QXC_LLM_PROVIDER") or "deepseek-official").strip())
    model = (str(data.get("default_model") or data.get("model") or "").strip() or (os.environ.get("QXC_LLM_MODEL_MAIN") or "").strip())
    api_key = (qxc_credentials.get_credential("QXC_LLM_API_KEY") or qxc_credentials.get_credential("CPA_API_KEY") or "").strip()
    extra_headers = data.get("extra_headers") if isinstance(data.get("extra_headers"), dict) else {}

    host = ""
    try:
        host = (urllib.parse.urlsplit(base_url).hostname or "").lower()
    except ValueError:
        host = ""
    if (provider.lower() == "opencode" or host == "opencode.ai" or host.endswith(".opencode.ai")) and not any(
        k.lower() == "x-opencode-session" for k in extra_headers
    ):
        extra_headers = {**extra_headers, "x-opencode-session": "default"}

    return {
        "configured": bool(base_url and api_key and model),
        "base_url": base_url,
        "provider": provider,
        "model": model,
        "api_key": api_key,
        "base_host": host,
        "extra_headers": extra_headers,
    }


def _main_health() -> dict[str, Any]:
    port = _main_port()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        listening = s.connect_ex(("127.0.0.1", port)) == 0
    healthy = False
    if listening:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
                healthy = resp.status == 200 and b"qiuxiaoce-studio-server" in resp.read()
        except Exception:  # noqa: BLE001
            healthy = False
    return {"port": port, "listening": listening, "healthy": healthy}


def _recent_logs(max_lines: int = 80) -> str:
    candidates = [
        _data_dir() / "logs" / "rescue-crash.log",
        _data_dir() / "logs" / "server.log",
        STUDIO_ROOT / "logs" / "server.log",
    ]
    chunks: list[str] = []
    for p in candidates:
        if p.is_file():
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-max_lines:]
                if lines:
                    chunks.append(f"=== {p.name} ===\n" + "\n".join(lines))
            except OSError:
                pass
    return scrub_text("\n\n".join(chunks) or "暂无崩溃或异常日志。")


def _list_snapshots() -> list[dict[str, Any]]:
    root = _data_dir() / "ops-backups"
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for d in sorted(root.iterdir(), key=lambda p: p.name, reverse=True):
        mf = d / "manifest.json"
        if not d.is_dir() or not mf.is_file():
            continue
        try:
            obj = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if isinstance(obj, dict) and obj.get("id"):
            rows.append({
                "id": obj["id"],
                "created_at": int(obj.get("created_at") or 0),
                "reason": str(obj.get("reason") or ""),
                "file_count": int(obj.get("file_count") or 0),
            })
        if len(rows) >= 20:
            break
    return rows


def _is_secret_rel(rel: str) -> bool:
    low = rel.lower()
    name = low.rsplit("/", 1)[-1]
    return (name.startswith(".env") and name != ".env.example") or ("credentials" in low and low.endswith(".env"))


def _is_safe_snapshot_rel(rel: object) -> bool:
    """校验快照相对路径：非绝对、不含 .. / 反斜杠 / 冒号 / 空字节且非敏感文件。"""
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        return False
    if rel.startswith(("/", "\\")) or "\\" in rel or ":" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return not _is_secret_rel(rel)


def _has_symlink_in_chain(base: Path, rel_posix: str) -> bool:
    """从 base 到 base/rel_posix 逐级检查是否存在任何符号链接。"""
    if base.is_symlink():
        return True
    cur = base
    for part in rel_posix.split("/"):
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def _rollback_snapshot(snapshot_id: str) -> dict[str, Any]:
    sid = str(snapshot_id or "").strip()
    if not sid or "/" in sid or "\\" in sid or ".." in sid:
        raise ValueError("快照 ID 不合法")
    snap_dir = (_data_dir() / "ops-backups" / sid).resolve()
    mf = snap_dir / "manifest.json"
    if not mf.is_file():
        raise FileNotFoundError(f"快照不存在：{sid}")
    manifest = json.loads(mf.read_text(encoding="utf-8"))
    expected: dict[str, str] = manifest.get("hashes") or {}
    files_dir = snap_dir / "files"
    files_root = files_dir.resolve()
    studio_root = STUDIO_ROOT.resolve()

    restored = 0
    for rel in expected:
        if not _is_safe_snapshot_rel(rel):
            continue
        if _has_symlink_in_chain(files_dir, rel) or _has_symlink_in_chain(studio_root, rel):
            continue
        src = (files_dir / rel).resolve()
        dst = (studio_root / rel).resolve()
        if src == files_root or not src.is_relative_to(files_root):
            continue
        if dst == studio_root or not dst.is_relative_to(studio_root):
            continue
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            restored += 1

    deleted = 0
    raw_subdirs = manifest.get("tracked_subdirs") or TRACKED_SUBDIRS
    allowed_subdirs = set(TRACKED_SUBDIRS)
    cleanup_subdirs = tuple(s for s in raw_subdirs if isinstance(s, str) and s in allowed_subdirs) or TRACKED_SUBDIRS
    for sub in cleanup_subdirs:
        base = studio_root / sub
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIR_NAMES]
            for fn in files:
                if fn.endswith((".pyc", ".pyo", ".db", ".sqlite", ".sqlite3")):
                    continue
                fp = Path(root) / fn
                if fp.is_symlink() or not fp.is_file():
                    continue
                rel = fp.resolve().relative_to(studio_root).as_posix()
                if rel not in expected and not _is_secret_rel(rel):
                    try:
                        fp.unlink()
                        deleted += 1
                    except OSError:
                        pass

    return {"ok": True, "snapshot_id": sid, "restored_files": restored, "deleted_files": deleted}


def _venv_python() -> str:
    cand = SERVER_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return str(cand) if cand.is_file() else sys.executable


def _rollback_dsh_pinned() -> dict[str, Any]:
    if getattr(sys, "frozen", False):
        return {"ok": False, "message": "冻结打包环境不支持动态回退 pip 包，请使用快照回滚源码"}
    req = SERVER_DIR / "requirements.txt"
    pinned_ver = ""
    if req.is_file():
        for line in req.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*deepseek-harness-sdk\s*==\s*([^\s#;]+)", line)
            if m:
                pinned_ver = m.group(1)
                break
    if not pinned_ver:
        return {"ok": False, "message": "server/requirements.txt 未找到钉死版本"}
    proc = subprocess.run(
        [_venv_python(), "-m", "pip", "install", "--no-input",
         f"deepseek-harness-sdk=={pinned_ver}", f"deepseek-harness-runtime-bin=={pinned_ver}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
    )
    if proc.returncode != 0:
        return {"ok": False, "message": scrub_text(proc.stderr[-300:] or proc.stdout[-300:])}
    return {"ok": True, "version": pinned_ver, "message": f"已将 dsh 恢复至钉死稳定版 {pinned_ver}"}


def _restart_main_server() -> dict[str, Any]:
    """在独立进程重启主服务 entry.py。"""
    entry = SERVER_DIR / "entry.py"
    if not entry.is_file():
        return {"ok": False, "message": f"未找到启动入口：{entry}"}
    kwargs: dict[str, Any] = {
        "cwd": str(STUDIO_ROOT),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([_venv_python(), str(entry), "--no-rescue"], **kwargs)
    return {"ok": True, "pid": proc.pid, "message": f"已拉起主服务重启流程（PID {proc.pid}），请稍候刷新 8620 页面"}


def _rescue_ai_chat(prompt: str) -> dict[str, Any]:
    """应急 AI 对话：优先拉起独立 dsh 修复；dsh 损坏时降级纯 urllib 直连模型网关。"""
    user_q = str(prompt or "").strip()
    if not user_q:
        raise ValueError("请输入需要救援诊断的问题")
    cfg = _read_llm_cfg()
    if not cfg["configured"]:
        return {
            "ok": False,
            "engine": "none",
            "reply": "当前本机尚未配置有效的大模型 API Key 或默认模型，请先在 server/.env 填入 QXC_LLM_API_KEY 与网关地址，或复制崩溃日志交给外部编码 AI 处理。",
        }

    crash_logs = _recent_logs(60)
    kb_index_path = _assets_dir() / "support-kb" / "INDEX.md"
    kb_index = kb_index_path.read_text(encoding="utf-8")[:3000] if kb_index_path.is_file() else ""
    full_prompt = (
        "你是球小策 Studio 的「应急救援 AI 管家」，当前正在独立零依赖救援通道执行诊断或修复。\n"
        "请优先参考内置知识库与下方最近崩溃日志定位根因，严禁读取或打印任何 .env / 密钥原文。\n\n"
        f"【内置知识库索引】\n{kb_index}\n\n"
        f"【最近运行/崩溃日志】\n{crash_logs}\n\n"
        f"【用户诉求】\n{user_q}"
    )

    # 1. 优先尝试 dsh 真实工具链修复
    try:
        from deepseek_harness import DeepSeekHarness

        ops_home = _data_dir() / "dsh_ops_home"
        ops_home.mkdir(parents=True, exist_ok=True)
        patch = _assets_dir() / "patches" / "studio-ops.patch.yml"
        patches = (str(patch),) if patch.is_file() else ()
        env = {**qxc_credentials.injected_env("engine"), "DSH_TELEMETRY_DISABLED": "1"}
        sid = f"rescue-{int(time.time())}"
        h = DeepSeekHarness(
            dsh_home=str(ops_home),
            cwd=str(STUDIO_ROOT),
            provider=cfg["provider"],
            model=cfg["model"],
            base_url=cfg["base_url"],
            api_key=cfg["api_key"],
            max_tokens=16384,
            request_timeout_seconds=180.0,
            patches=patches,
            env=env,
        )
        try:
            h.start()
            res = h.run(full_prompt, session_id=sid)
            text = scrub_text(getattr(res, "final_response", "") or "")
            if text.strip():
                return {"ok": True, "engine": "dsh", "model": cfg["model"], "reply": text}
        finally:
            try:
                h.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as dsh_exc:  # noqa: BLE001
        dsh_err = scrub_text(f"{type(dsh_exc).__name__}: {dsh_exc}")
    else:
        dsh_err = ""

    # 2. dsh 自身不可用时：纯标准库 urllib 直连用户有效 API Key（保底不失联）
    body = json.dumps({
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": "你是球小策 Studio 应急救援专家。请根据给定日志和知识库给出精确修复命令或步骤，简体中文作答，严禁索要或输出密钥。"},
            {"role": "user", "content": full_prompt},
        ],
        "stream": False,
        "max_tokens": 4096,
    }).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
        **cfg["extra_headers"],
    }
    req = urllib.request.Request(f"{cfg['base_url']}/chat/completions", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - 本机用户显式配置的网关
            payload = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        choices = payload.get("choices") or []
        content = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
        if isinstance(content, list):
            content = "".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        reply = scrub_text(str(content or "").strip())
        if dsh_err:
            reply = f"（注：dsh 引擎暂不可用 [{dsh_err}]，已自动切换直连保活通道）\n\n{reply}"
        return {"ok": True, "engine": "direct_fallback", "model": cfg["model"], "reply": reply}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "engine": "failed",
            "reply": scrub_text(f"直连模型通道调用失败：{type(exc).__name__}: {exc}"),
        }


RESCUE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>球小策 Studio · 独立应急救援台</title>
<style>
  :root { --bg:#f4f7f5; --surface:#fff; --ink:#0f172a; --muted:#475569; --line:#d8e2dc; --green:#059669; --green-soft:#ecfdf5; --rose:#e11d48; --rose-soft:#fff1f2; --amber:#d97706; }
  *{box-sizing:border-box} body{margin:0;background:radial-gradient(circle at 12% 0%,#e6f7ef 0%,var(--bg) 52%);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.6}
  .wrap{max-width:1040px;margin:28px auto;padding:0 18px 40px}
  .head{display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;background:var(--surface);border:1px solid var(--line);border-radius:16px;padding:18px 22px;box-shadow:0 8px 26px rgba(15,23,42,.04)}
  .badge{display:inline-flex;align-items:center;gap:6px;background:var(--green-soft);color:var(--green);border:1px solid rgba(5,150,105,.24);border-radius:999px;padding:3px 12px;font-size:12px;font-weight:700}
  h1{margin:6px 0 2px;font-size:20px} .sub{margin:0;color:var(--muted);font-size:13px}
  .grid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:16px}
  @media(max-width:820px){.grid{grid-template-columns:1fr}}
  .card{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
  .card h2{margin:0 0 10px;font-size:15px}
  .status-list{display:grid;gap:8px;font-size:13px}
  .stat-row{display:flex;justify-content:space-between;padding:8px 10px;border-radius:10px;background:#f8faf9;border:1px solid #e6ede9}
  .pill{font-size:12px;font-weight:700;padding:1px 9px;border-radius:999px}
  .pill.ok{background:var(--green-soft);color:var(--green)} .pill.err{background:var(--rose-soft);color:var(--rose)}
  .btn-row{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}
  button,.link-btn{cursor:pointer;border:1px solid var(--line);background:#fff;color:var(--ink);border-radius:10px;padding:8px 13px;font-size:13px;font-weight:600;text-decoration:none}
  button.primary{background:var(--green);border-color:var(--green);color:#fff}
  button.warn{background:#fff7ed;border-color:#fed7aa;color:#c2410c}
  button:disabled{opacity:.55;cursor:not-allowed}
  pre{margin:10px 0 0;background:#0f172a;color:#e2e8f0;padding:12px;border-radius:10px;font-size:12px;max-height:220px;overflow:auto;white-space:pre-wrap;word-break:break-word}
  .snap-list{display:grid;gap:8px;max-height:220px;overflow:auto}
  .snap-item{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;border:1px solid var(--line);border-radius:10px;font-size:12.5px}
  .chat-box{margin-top:16px}
  textarea{width:100%;min-height:82px;border:1px solid var(--line);border-radius:10px;padding:10px 12px;font:inherit;font-size:13.5px;resize:vertical}
  .reply{margin-top:10px;padding:12px 14px;border-radius:10px;background:#f8faf9;border:1px solid var(--line);font-size:13.5px;white-space:pre-wrap;min-height:60px}
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div>
      <span class="badge">保活应急救援控制台 · 独立零依赖运行</span>
      <h1>球小策 Studio 应急救援台</h1>
      <p class="sub">即使主工作台代码改坏或前端无法打开，只要本机大模型密钥有效，本页始终可用。</p>
    </div>
    <div class="btn-row" style="margin:0">
      <a class="link-btn" id="openMainLink" href="http://127.0.0.1:8620" target="_blank" rel="noopener">打开主工作台</a>
      <button type="button" class="primary" onclick="restartMain()">重启主服务</button>
      <button type="button" onclick="refreshStatus()">刷新状态</button>
    </div>
  </div>

  <div class="grid">
    <section class="card">
      <h2>1. 生存状态与崩溃日志</h2>
      <div class="status-list" id="statusList">读取中…</div>
      <div class="btn-row">
        <button type="button" class="warn" onclick="rollbackLatest()">一键回滚最新快照</button>
        <button type="button" onclick="rollbackDsh()">恢复稳定版引擎</button>
      </div>
      <pre id="logsBox">加载日志中…</pre>
    </section>

    <section class="card">
      <h2>2. 源码快照列表（改前自动备份）</h2>
      <div class="snap-list" id="snapList">加载快照中…</div>
    </section>
  </div>

  <section class="card chat-box">
    <h2>3. 应急 AI 管家对话（直读项目与日志，自动降级直连保活）</h2>
    <textarea id="promptInput" placeholder="例如：帮我看下刚才启动崩溃的报错日志，定位是哪一行改坏了并给出修复建议…"></textarea>
    <div class="btn-row">
      <button type="button" class="primary" id="askBtn" onclick="sendChat()">发送给应急 AI 管家</button>
      <span id="chatHint" class="sub"></span>
    </div>
    <div class="reply" id="chatReply">点击上方按钮，AI 将结合最近崩溃日志与知识库为你定位和修复。</div>
  </section>
</div>
<script>
const prefix = window.location.pathname.startsWith('/rescue') ? '/rescue' : '/rescue';
async function req(path, opts) {
  const res = await fetch(prefix + path, opts);
  return await res.json();
}
function fmtTs(ts){ if(!ts) return '-'; return new Date(ts*1000).toLocaleString('zh-CN'); }
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
async function refreshStatus() {
  const data = await req('/api/status');
  const main = data.main || {};
  const llm = data.llm || {};
  const mainPort = Number(main.port) || 8620;
  document.getElementById('openMainLink').href = 'http://127.0.0.1:' + mainPort;

  const statusList = document.getElementById('statusList');
  statusList.replaceChildren();
  const rowMain = el('div', 'stat-row');
  rowMain.append(
    el('span', '', `主服务（端口 ${mainPort}）`),
    el('span', 'pill ' + (main.healthy ? 'ok' : 'err'), main.healthy ? '正常运行' : (main.listening ? '启动异常' : '未运行'))
  );
  const rowLlm = el('div', 'stat-row');
  rowLlm.append(
    el('span', '', '大模型保活通路'),
    el('span', 'pill ' + (llm.configured ? 'ok' : 'err'), llm.configured ? ('已就绪 · ' + String(llm.model || '')) : '未配置密钥')
  );
  const snaps = Array.isArray(data.snapshots) ? data.snapshots : [];
  const rowSnaps = el('div', 'stat-row');
  rowSnaps.append(
    el('span', '', '可用源码快照'),
    el('b', '', `${snaps.length} 份`)
  );
  statusList.append(rowMain, rowLlm, rowSnaps);

  document.getElementById('logsBox').textContent = data.logs || '暂无日志';
  const snapList = document.getElementById('snapList');
  snapList.replaceChildren();
  if (!snaps.length) {
    snapList.append(el('div', 'sub', '暂无历史快照'));
    return;
  }
  for (const s of snaps) {
    const sid = String(s && s.id ? s.id : '');
    const item = el('div', 'snap-item');
    const info = el('div');
    info.append(
      el('b', '', sid),
      el('div', 'sub', `${fmtTs(s && s.created_at)} · ${String(s && s.reason ? s.reason : '')}`)
    );
    const btn = el('button', '', '回滚到此');
    btn.type = 'button';
    btn.addEventListener('click', () => rollbackById(sid));
    item.append(info, btn);
    snapList.append(item);
  }
}
async function rollbackById(id) {
  if(!confirm('确定把受控源码恢复到快照 ' + id + ' 吗？')) return;
  const r = await req('/api/rollback', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({snapshot_id:id})});
  alert(r.ok ? `已恢复 ${r.restored_files} 个文件，建议点击「重启主服务」。` : (r.error || '回滚失败'));
  refreshStatus();
}
async function rollbackLatest() {
  const data = await req('/api/status');
  const first = (data.snapshots || [])[0];
  if(!first){ alert('当前没有可回滚的快照'); return; }
  await rollbackById(first.id);
}
async function rollbackDsh() {
  const r = await req('/api/dsh-rollback', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  alert(r.message || (r.ok ? '引擎已恢复稳定版' : '操作失败'));
}
async function restartMain() {
  const r = await req('/api/restart-main', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
  alert(r.message || '已触发重启');
  setTimeout(refreshStatus, 2500);
}
async function sendChat() {
  const txt = document.getElementById('promptInput').value.trim();
  if(!txt) return;
  const btn = document.getElementById('askBtn');
  btn.disabled = true;
  document.getElementById('chatHint').textContent = '应急 AI 正在排查…';
  try {
    const r = await req('/api/chat', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({prompt:txt})});
    document.getElementById('chatHint').textContent = r.engine ? `通道：${r.engine}` : '';
    document.getElementById('chatReply').textContent = r.reply || r.error || '无返回';
  } finally {
    btn.disabled = false;
  }
}
refreshStatus();
</script>
</body>
</html>
"""


def _host_allowed(host_header: str) -> bool:
    """严格解析 authority，拒绝缺失、含认证/路径/反斜杠或非法端口的歧义 Host 头。"""
    if not host_header or any(c.isspace() for c in host_header):
        return False
    try:
        parsed = urllib.parse.urlsplit(f"//{host_header}")
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or "\\" in host_header
            or host_header.endswith(":")
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)
        ):
            return False
        return parsed.hostname.lower() in ALLOWED_HOSTS
    except ValueError:
        return False


def _origin_allowed(origin: str, expected_port: int | None = None) -> bool:
    """严格校验写请求 Origin：必须存在、为 http 回环源且端口与当前救援台端口一致。"""
    if not origin or any(c.isspace() for c in origin):
        return False
    try:
        parsed = urllib.parse.urlsplit(origin)
        if parsed.scheme.lower() != "http":
            return False
        if (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
            return False
        port = parsed.port if parsed.port is not None else 80
    except ValueError:
        return False
    if expected_port is not None and int(port) != int(expected_port):
        return False
    return True


def _is_json_content_type(header_val: str) -> bool:
    """校验请求 Content-Type 主类型是否为 application/json。"""
    media_type = (header_val or "").split(";", 1)[0].strip().lower()
    return media_type == "application/json"


class RescueHandler(BaseHTTPRequestHandler):
    """应急救援控制台 HTTP 处理器（零第三方依赖）。"""

    server_version = "QxcRescueGuard/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, code: int, body: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _check_security(self, is_write: bool) -> bool:
        if not _host_allowed(self.headers.get("Host", "")):
            self._send_json(403, {"ok": False, "error": "拒绝非回环 Host 访问"})
            return False
        if is_write:
            expected_port = None
            try:
                expected_port = int(self.server.server_address[1])
            except Exception:  # noqa: BLE001
                expected_port = None
            if not _origin_allowed(self.headers.get("Origin", ""), expected_port=expected_port):
                self._send_json(403, {"ok": False, "error": "拒绝跨站、跨端口或缺少 Origin 的写请求"})
                return False
            if not _is_json_content_type(self.headers.get("Content-Type", "")):
                self._send_json(415, {"ok": False, "error": "写请求必须使用 Content-Type: application/json"})
                return False
        return True

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError as exc:
            raise ValueError("Content-Length 非法") from exc
        if length < 0 or length > 1024 * 1024:
            raise ValueError("请求体体积超出允许范围")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("请求体不是合法 JSON") from exc
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_security(is_write=False):
            return
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/", "/rescue", "/rescue/"):
            self._send_html(200, RESCUE_HTML)
            return
        if path in ("/rescue/api/status", "/api/rescue/status"):
            cfg = _read_llm_cfg()
            self._send_json(200, {
                "ok": True,
                "service": "qiuxiaoce-rescue-guard",
                "main": _main_health(),
                "llm": {
                    "configured": cfg["configured"],
                    "model": cfg["model"],
                    "provider": cfg["provider"],
                    "base_host": cfg["base_host"],
                },
                "snapshots": _list_snapshots(),
                "logs": _recent_logs(),
            })
            return
        # 若作为 8620 崩溃兜底模式运行，其余页面路由均直接给救援台
        self._send_html(200, RESCUE_HTML)

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_security(is_write=True):
            return
        path = urllib.parse.urlsplit(self.path).path
        try:
            body = self._read_json()
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
            return
        try:
            if path in ("/rescue/api/rollback", "/api/rescue/rollback"):
                res = _rollback_snapshot(str(body.get("snapshot_id") or ""))
                self._send_json(200, res)
                return
            if path in ("/rescue/api/dsh-rollback", "/api/rescue/dsh-rollback"):
                self._send_json(200, _rollback_dsh_pinned())
                return
            if path in ("/rescue/api/restart-main", "/api/rescue/restart-main"):
                self._send_json(200, _restart_main_server())
                return
            if path in ("/rescue/api/chat", "/api/rescue/chat"):
                self._send_json(200, _rescue_ai_chat(str(body.get("prompt") or "")))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "未知救援接口"})
        except Exception as exc:  # noqa: BLE001
            self._send_json(400, {"ok": False, "error": scrub_text(f"{type(exc).__name__}: {exc}")})


def create_server(host: str = "127.0.0.1", port: int | None = None) -> ThreadingHTTPServer:
    """创建可嵌入线程或测试使用的 ThreadingHTTPServer 实例。"""
    p = _rescue_port() if port is None else int(port)
    return ThreadingHTTPServer((host, p), RescueHandler)


def start_background(host: str = "127.0.0.1", port: int | None = None) -> threading.Thread | None:
    """后台线程拉起救援控制台（端口已被占用则跳过，绝不阻塞主进程）。"""
    p = _rescue_port() if port is None else int(port)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        if s.connect_ex((host, p)) == 0:
            return None
    try:
        srv = create_server(host=host, port=p)
    except OSError:
        return None
    t = threading.Thread(target=srv.serve_forever, name="qxc-rescue-guard", daemon=True)
    t.start()
    return t


def serve_fallback_blocking(host: str, port: int, crash_traceback: str) -> int:
    """主应用崩溃时写入崩溃日志并直接接管原端口运行救援页，防止用户失联。"""
    log_file = _data_dir() / "logs" / "rescue-crash.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    entry = f"[{stamp}] 主服务启动失败，已自动切入应急救援控制台：\n{scrub_text(crash_traceback)}\n"
    log_file.write_text(entry, encoding="utf-8")
    print(f"[rescue_guard] 主服务启动异常，已自动在 http://{host}:{port} 启动应急救援台！", file=sys.stderr, flush=True)
    srv = create_server(host=host, port=port)
    try:
        srv.serve_forever()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        srv.server_close()


def main() -> int:
    parser = argparse.ArgumentParser(description="球小策 Studio 独立应急救援控制台")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=_rescue_port())
    args = parser.parse_args()
    srv = create_server(host=args.host, port=args.port)
    print(f"球小策 Studio 应急救援台运行中：http://{args.host}:{args.port}")
    try:
        srv.serve_forever()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        srv.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
