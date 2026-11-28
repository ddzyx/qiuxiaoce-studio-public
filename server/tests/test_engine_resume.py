"""引擎会话恢复续接回归（离线，桩替身，不调用真实 LLM）。

覆盖 `_HarnessHolder.run` 的恢复语义（dsh 0.2.1 起）：
1. 新实例遇到持久化同名会话（SDK 报 already exists）→ 先 resume_session 再在原 id 上续跑；
2. 同一实例内同一会话只恢复一次：恢复后仍报 already exists 时原样抛出，交给上层做摘要补偿；
3. 非 already exists 的错误不触发恢复，原样抛出；
4. 引擎所需密钥按契约 inject 注入子进程环境，遥测开关保留。
"""
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]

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


class FakeHarness:
    """SDK 替身：首次 run 报 already exists，resume 后正常返回。"""

    def __init__(self, fail_after_resume: bool = False, other_error: bool = False):
        self.calls: list[str] = []
        self.resumed = False
        self.fail_after_resume = fail_after_resume
        self.other_error = other_error

    def run(self, prompt, session_id, on_notification=None):
        self.calls.append("run")
        if self.other_error:
            raise RuntimeError("upstream 502")
        if not self.resumed or self.fail_after_resume:
            raise RuntimeError(f'session "{session_id}" already exists')
        return f"ok:{session_id}"

    def resume_session(self, session_id):
        self.calls.append("resume")
        self.resumed = True


def make_holder(harness: FakeHarness):
    """绕过真实构造（不起子进程），只装配 run 所需属性。"""
    from app.engine.dsh_runner import _HarnessHolder

    h = _HarnessHolder.__new__(_HarnessHolder)
    h._lock = threading.Lock()
    h.busy = False
    h.closed = False
    h._resumed = set()
    h.harness = harness
    # 只测恢复语义：把「等子 Agent 交付」的收尾循环换成直接调用替身的 run
    h._run_settled = lambda prompt, sid, on: harness.run(prompt, sid, on)
    return h


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="qxc-resume-") as folder:
        os.environ["QXC_DATA_DIR"] = folder
        print("== 1. 回收后恢复原会话 ==")
        fake = FakeHarness()
        h = make_holder(fake)
        result = h.run("继续", "wb-abc", None)
        check("恢复后在原 id 上返回结果", result == "ok:wb-abc", str(result))
        check("调用顺序 run → resume → run", fake.calls == ["run", "resume", "run"], str(fake.calls))
        check("busy 复位", h.busy is False)

        print("== 2. 恢复后仍冲突则交给上层补偿 ==")
        fake = FakeHarness(fail_after_resume=True)
        h = make_holder(fake)
        try:
            h.run("继续", "wb-def", None)
            check("恢复失败时抛出 already exists", False)
        except RuntimeError as e:
            check("恢复失败时抛出 already exists", "already exists" in str(e))
        try:
            h.run("再试", "wb-def", None)
        except RuntimeError:
            pass
        check("同一实例同一会话只恢复一次", fake.calls.count("resume") == 1, str(fake.calls))

        print("== 3. 其他错误不触发恢复 ==")
        fake = FakeHarness(other_error=True)
        h = make_holder(fake)
        try:
            h.run("继续", "wb-ghi", None)
            check("其他错误原样抛出", False)
        except RuntimeError as e:
            check("其他错误原样抛出", "502" in str(e))
        check("未调用 resume", "resume" not in fake.calls, str(fake.calls))

        print("== 4. 引擎子进程环境注入 ==")
        import secrets

        import qxc_credentials as qc
        from app.engine.dsh_runner import _engine_env

        value = secrets.token_urlsafe(24)
        qc.write_credentials({"CPA_API_KEY": value})
        env = _engine_env()
        check("契约 inject=engine 的密钥注入子进程", env.get("CPA_API_KEY") == value)
        check("未配置的注入键不出现", "DEEPSEEK_API_KEY" not in env)
        check("遥测开关保留", env.get("DSH_TELEMETRY_DISABLED") == "1")
        check("后端进程环境不含该密钥", os.environ.get("CPA_API_KEY") != value)

    print("== 5. 最终答复取最后一条带正文的消息 ==")
    from app.engine.dsh_runner import _last_text

    evs = [
        {"type": "assistant/message", "data": {"message": {"content": [{"type": "text", "text": "汇总结论"}]}}},
        {"type": "assistant/message", "data": {"message": {"content": [{"type": "tool-call", "name": "todo_write"}]}}},
    ]
    check("跳过只有工具调用的尾部步骤", _last_text(evs) == "汇总结论", _last_text(evs))
    check("全无正文返回空串", _last_text(evs[1:]) == "")

    print(f"\n引擎恢复续接：通过 {passed}，失败 {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
