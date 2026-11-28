"""AI 可读接口契约回归：所有 JSON 端点与错误码都带合格说明，代码与文档一致。

检查项：
1. 每个 /api 路由都使用 QxcRoute（统一外壳）；
2. 每个端点在 contract/routes_notes 登记了 ai_note，且长度足以覆盖三段式（≥40 字）；
3. 每个错误码的 msg / ai_note / fix 非空，fix 不含空话（「稍后再试」「联系客服」「未知错误」）；
4. 路由文件不再出现 HTTPException；
5. 运行时抽检：成功、404、422、未知接口、来源拒绝五类响应外壳字段齐全且带 request_id；
6. ai-docs《参考--接口与错误码速查》与代码生成结果一致。
"""
import importlib
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
sys.path[:0] = [str(ROOT), str(SERVER), str(ROOT / "scripts")]
os.environ["QXC_DATA_DIR"] = tempfile.mkdtemp(prefix="qxc-ai-contract-")

passed = failed = 0
VAGUE = ("稍后再试", "联系客服", "未知错误")


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def main() -> int:
    from _iso import isolate

    isolate(Path(os.environ["QXC_DATA_DIR"]))
    import app.main as main_mod
    from fastapi.routing import APIRoute

    from app.contract import QxcRoute
    from app.contract.errors import ERRORS
    from app.contract.notes import note_for
    import gen_api_docs

    print("== 1/2. 路由类与成功说明 ==")
    missing_route, missing_note = [], []
    modules = [("main", main_mod._main_router)] + [
        (n, importlib.import_module(f"app.routers.{n}").router) for n in gen_api_docs.ROUTER_MODULES
    ]
    total = 0
    for name, router in modules:
        for r in router.routes:
            if not isinstance(r, APIRoute):
                continue
            total += 1
            if not isinstance(r, QxcRoute):
                missing_route.append(f"{name}:{r.path}")
                continue
            note = note_for(r.original_endpoint)
            if len(note) < 40:
                missing_note.append(f"{name}.{r.original_endpoint.__name__}")
    check(f"{total} 个端点全部使用 QxcRoute", not missing_route, str(missing_route))
    check("每个端点都有 ≥40 字的 ai_note", not missing_note, str(missing_note))

    print("== 3. 错误码文案 ==")
    bad = [k for k, s in ERRORS.items() if not (s.msg and s.ai_note and s.fix)]
    vague = [k for k, s in ERRORS.items() if any(v in s.fix for v in VAGUE)]
    check(f"{len(ERRORS)} 个错误码 msg/ai_note/fix 齐全", not bad, str(bad))
    check("fix 不含空话", not vague, str(vague))
    check("错误码命名为大写下划线", all(re.fullmatch(r"[A-Z][A-Z0-9_]+", k) for k in ERRORS))

    print("== 4. 路由层无 HTTPException ==")
    leftovers = [p.name for p in (SERVER / "app" / "routers").glob("*.py") if "HTTPException" in p.read_text(encoding="utf-8")]
    check("routers/ 无 HTTPException", not leftovers, str(leftovers))

    print("== 5. 运行时外壳抽检 ==")
    from fastapi.testclient import TestClient

    from app.db import init_db

    init_db()
    client = TestClient(main_mod.app, base_url="http://127.0.0.1:8620")
    keys_ok = {"code", "msg", "data", "ai_note", "request_id"}
    cases = [
        ("成功", client.get("/api/sessions"), 200, None),
        ("404 资源", client.get("/api/sessions/987654"), 404, "NOT_FOUND"),
        ("422 参数", client.get("/api/data/fixtures", params={"date": "bad"}), 422, "VALIDATION_FAILED"),
        ("未知接口", client.get("/api/definitely-not-exist"), 404, "API_NOT_FOUND"),
        ("来源拒绝", client.post("/api/sessions", json={"title": ""}, headers={"Origin": "http://evil.example"}), 403, "ORIGIN_FORBIDDEN"),
    ]
    for label, resp, status, err in cases:
        body = resp.json()
        ok = resp.status_code == status and keys_ok <= set(body) and body["code"] == status and body["request_id"]
        if err:
            ok = ok and body.get("error", {}).get("type") == err and body["error"].get("fix")
        check(f"{label} → {status} {err or ''}", bool(ok), resp.text[:200])

    print("== 6. 文档与代码一致 ==")
    check("接口与错误码速查已生成且一致",
          gen_api_docs.OUT.exists() and gen_api_docs.OUT.read_text(encoding="utf-8") == gen_api_docs.render())

    print(f"\nAI 接口契约：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
