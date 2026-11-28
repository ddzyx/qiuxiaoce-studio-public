"""凭据契约一致性回归：代码、契约文件、.env.example 与 ai-docs 说明四者一致。

检查项：
1. 契约结构合法：每个键有类别、ai_note；类别只能是 A/B/C/D/ENV；无重复键。
2. 代码中出现的每个环境变量字面量（QXC_*、CPA_API_KEY、DEEPSEEK_API_KEY）都已登记；
   patch 里 apiKeyEnv 引用的键都已登记且标了 inject=engine。
3. 契约里登记的 readers 文件真实存在且确实引用了该键（readers 为空的测试类键除外）。
4. 业务代码（server/app、mcp-football、scripts）不得直读机密键的进程环境
   （os.environ / os.getenv），只能经 qxc_credentials.get_credential。
5. 业务代码不得再自行 load_dotenv；唯一入口是 qxc_credentials.load_into_environ。
6. server/.env.example 与 ai-docs 凭据说明与契约生成结果一致。
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

passed = failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """记录一项断言结果。"""
    global passed, failed
    if ok:
        passed += 1
        print(f"  [通过] {name}")
    else:
        failed += 1
        print(f"  [失败] {name} {detail}")


def tracked(*patterns: str) -> list[Path]:
    """Git 跟踪文件中匹配给定路径规范的文件。

    跳过工作树里已删除但还没提交的路径（`git ls-files` 仍会列出它们）：
    那种文件没有代码可扫描，读它会 FileNotFoundError 而不是契约问题。
    """
    out = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z", "--", *patterns]).decode("utf-8")
    # cloud/ 是独立部署的云服务端，配置走它自己的 cloud/.env.example（服务器 E 类），不属于客户端契约
    return [ROOT / p for p in out.split("\0")
            if p and not p.startswith("cloud/") and (ROOT / p).is_file()]


def main() -> int:
    data = json.loads((ROOT / "config" / "env-contract.json").read_text(encoding="utf-8"))
    keys = {item["key"]: item for item in data["keys"]}

    print("== 1. 契约结构 ==")
    check("无重复键", len(keys) == len(data["keys"]))
    bad = [k for k, v in keys.items() if v.get("class") not in ("A", "B", "C", "D", "ENV") or not v.get("ai_note")]
    check("每个键有合法类别与 ai_note", not bad, str(bad))
    check("类别说明齐全", set(data["classes"]) == {"A", "B", "C", "D", "ENV"})

    print("== 2. 代码中的键都已登记 ==")
    literal = re.compile(r"[\"'](QXC_[A-Z0-9_]+|CPA_API_KEY|DEEPSEEK_API_KEY)[\"']")
    found: dict[str, set[str]] = {}
    sources = [p for p in tracked("*.py") if "server/tests/" not in p.as_posix()
               and p.name not in ("security_audit.py", "gen_env_docs.py")]
    for path in sources:
        for name in literal.findall(path.read_text(encoding="utf-8")):
            found.setdefault(name, set()).add(path.relative_to(ROOT).as_posix())
    unregistered = sorted(n for n in found if n not in keys and not n.startswith("QXC_PLUGIN_"))
    check("代码引用的环境变量全部登记", not unregistered, str(unregistered))
    for patch in tracked("engine-assets/patches/*.yml"):
        for name in re.findall(r"apiKeyEnv:\s*([A-Z0-9_]+)", patch.read_text(encoding="utf-8")):
            check(f"patch 引用 {name} 已登记且注入引擎", name in keys and "engine" in (keys[name].get("inject") or []))

    print("== 3. readers 真实存在 ==")
    for name, item in keys.items():
        for reader in item.get("readers", []):
            path = ROOT / reader
            ok = path.is_file() and name in path.read_text(encoding="utf-8")
            if not ok:
                check(f"{name} 的 reader {reader} 存在且引用该键", False)
    check("readers 校验完成", True)

    print("== 4. 机密不直读进程环境 ==")
    secrets_ = [k for k, v in keys.items() if v.get("secret")]
    direct = re.compile(r"(?:os\.environ(?:\.get)?|os\.getenv)\s*[\(\[]\s*[\"'](" + "|".join(secrets_) + r")[\"']")
    offenders = []
    for path in tracked("server/app/*.py", "server/app/**/*.py", "mcp-football/*.py", "scripts/*.py", "ledger/*.py", "judgments/*.py", "*.py"):
        if "server/tests/" in path.as_posix():
            continue
        for m in direct.finditer(path.read_text(encoding="utf-8")):
            offenders.append(f"{path.relative_to(ROOT).as_posix()}:{m.group(1)}")
    check("业务代码不直读机密环境变量", not offenders, str(sorted(set(offenders))))

    print("== 5. 唯一加载入口 ==")
    loaders = [p.relative_to(ROOT).as_posix() for p in tracked("*.py")
               if "load_dotenv" in p.read_text(encoding="utf-8") and "server/tests/" not in p.as_posix()]
    check("无自行 load_dotenv 的业务文件", not loaders, str(loaders))

    print("== 6. 生成物与契约一致 ==")
    import gen_env_docs

    check(".env.example 与契约一致",
          (ROOT / "server" / ".env.example").read_text(encoding="utf-8") == gen_env_docs.render_env_example(data))
    check("ai-docs 凭据说明与契约一致",
          gen_env_docs.AI_DOC.is_file() and gen_env_docs.AI_DOC.read_text(encoding="utf-8") == gen_env_docs.render_ai_doc(data))

    print(f"\n凭据契约：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
