"""凭据分类落点、拒绝回显、上传拦截与符号链接真源回归；所有真值由测试运行时生成。

覆盖：
- A 类（本机配置）与 B 类（运行期用户凭据）分别落各自文件，权限 0600，无临时文件残留；
- 登录令牌、云端密钥、远控签名只进 B 类文件，不碰 A 类（A 类可能是维护者私有凭据仓的链接）；
- C/D/ENV 类与未登记键拒绝程序写入；值含换行拒绝；
- 机密键不载入进程环境，非机密 A 类键载入且不覆盖显式环境变量；
- 上传拦截覆盖 A/B 两个文件的值；
- A 类为符号链接时写入保留链接，断链明确报错；
- check() 不输出任何值，且能报出错放类别、ENV 类写进 .env 等问题。
"""
import json
import os
import secrets
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def main():
    with tempfile.TemporaryDirectory(prefix="qxc-credential-audit-") as folder:
        os.environ["QXC_DATA_DIR"] = folder
        import qxc_credentials as qc
        from app.auth.tokens import clear_tokens, load_tokens, save_tokens
        from app.services.credential_guard import assert_safe_payload

        a_file, b_file = qc.credential_file("A"), qc.credential_file("B")
        assert a_file == Path(folder) / "config" / ".env"
        assert b_file == Path(folder) / "config" / "credentials.env"

        # A 类：界面保存的引擎密钥
        key = secrets.token_urlsafe(36)
        qc.write_credentials({"QXC_LLM_API_KEY": key})
        assert qc.read_file(a_file)["QXC_LLM_API_KEY"] == key
        assert _mode(a_file) == 0o600
        assert not b_file.exists(), "A 类写入不应创建 B 类文件"

        # B 类：登录令牌只进 B 文件
        payload = {"access_token": secrets.token_urlsafe(36), "refresh_token": secrets.token_urlsafe(36)}
        save_tokens(payload)
        assert load_tokens() == payload
        assert "QXC_AUTH_TOKENS" not in qc.read_file(a_file), "登录令牌被写进了 A 类文件"
        assert "QXC_AUTH_TOKENS" in qc.read_file(b_file)
        assert _mode(b_file) == 0o600
        assert not (Path(folder) / "auth" / "tokens.json").exists()

        # 上传拦截：A、B 两个文件的值都要拦
        assert_safe_payload({"report": "普通研究材料"})
        for item in (key, payload["access_token"]):
            try:
                assert_safe_payload({"report": f"前文 {item} 后文"})
            except ValueError as exc:
                assert item not in str(exc)
            else:
                raise AssertionError("包含本机凭据的上传未被拦截")

        clear_tokens()
        assert load_tokens() is None
        assert "QXC_AUTH_TOKENS" not in qc.read_file(b_file), "清空令牌后键仍残留"
        assert qc.read_file(a_file)["QXC_LLM_API_KEY"] == key
        assert not list(a_file.parent.glob(".env.*"))

        # 写入拒绝：未登记键、C/D/ENV 类、换行注入
        # 值一律运行时生成（仓内审计禁止敏感键字面赋值）
        rejected = [("QXC_NOT_IN_CONTRACT", secrets.token_hex(4)), ("QXC_MYSQL_PASSWORD", secrets.token_hex(4)),
                    ("QXC_MOCK_PROD_SECRET", secrets.token_hex(4)), ("QXC_DATA_DIR", folder),
                    ("QXC_LLM_API_KEY", secrets.token_hex(4) + "\n" + secrets.token_hex(4))]
        for bad in (dict([pair]) for pair in rejected):
            try:
                qc.write_credentials(bad)
            except ValueError:
                pass
            else:
                raise AssertionError(f"应拒绝的写入被放行：{list(bad)}")

        # 插件前缀键属于 B 类
        assert qc.key_class("QXC_PLUGIN_DEMO_TOKEN") == "B"
        assert qc.key_class("QXC_PLUGIN_") is None

        # 载入进程环境：机密不载入；非机密载入且不覆盖显式值
        a_file.write_text(a_file.read_text(encoding="utf-8")
                          + "QXC_LLM_MODEL_MAIN='m-file'\nQXC_DEVICE_NAME='file-name'\n", encoding="utf-8")
        for name in ("QXC_LLM_API_KEY", "QXC_LLM_MODEL_MAIN"):
            os.environ.pop(name, None)
        os.environ["QXC_DEVICE_NAME"] = "explicit-name"
        loaded = qc.load_into_environ()
        assert "QXC_LLM_MODEL_MAIN" in loaded and os.environ["QXC_LLM_MODEL_MAIN"] == "m-file"
        assert "QXC_LLM_API_KEY" not in os.environ, "机密键被载入了进程环境"
        assert os.environ["QXC_DEVICE_NAME"] == "explicit-name", "显式环境变量被 .env 覆盖"
        assert qc.get_credential("QXC_LLM_API_KEY") == key, "机密应按需从文件读取"
        os.environ.pop("QXC_DEVICE_NAME")

        # 自检：不含值；能报出错放类别与 ENV 键写进 .env
        a_file.write_text(a_file.read_text(encoding="utf-8")
                          + "QXC_DATA_DIR='/x'\nQXC_CLOUD_API_KEY='misplaced-value-123'\n", encoding="utf-8")
        report = qc.check()
        text = json.dumps(report, ensure_ascii=False)
        assert key not in text and "misplaced-value-123" not in text, "自检输出了凭据值"
        problems = {(i.get("key"), i["problem"][:6]) for i in report["issues"]}
        assert any(k == "QXC_DATA_DIR" for k, _ in problems), "ENV 类键写进 .env 未报出"
        assert any(k == "QXC_CLOUD_API_KEY" for k, _ in problems), "B 类键错放 A 文件未报出"
        assert any(k == "QXC_DEVICE_NAME" for k, _ in problems), "环境变量冲突未报出"

        # 符号链接真源：读写目标文件、保留链接、断链明确报错
        link_root = Path(folder) / "symlink-case"
        target = link_root / "real.env"
        target.parent.mkdir(parents=True)
        target.write_text("QXC_LLM_BASE_URL='https://old.example/v1'\n", encoding="utf-8")
        os.chmod(target, 0o600)
        (link_root / "config").mkdir()
        (link_root / "config" / ".env").symlink_to(target)
        os.environ["QXC_DATA_DIR"] = str(link_root)
        qc.write_credentials({"QXC_LLM_BASE_URL": "https://new.example/v1"})
        assert (link_root / "config" / ".env").is_symlink(), "写入后符号链接被替换成普通文件"
        assert qc.get_credential("QXC_LLM_BASE_URL") == "https://new.example/v1"
        assert _mode(target) == 0o600
        save_tokens({"access_token": secrets.token_urlsafe(24)})
        assert "QXC_AUTH_TOKENS" not in target.read_text(encoding="utf-8"), "令牌写进了链接到私有真源的 A 类文件"
        broken_root = Path(folder) / "broken-link"
        (broken_root / "config").mkdir(parents=True)
        (broken_root / "config" / ".env").symlink_to(broken_root / "missing.env")
        os.environ["QXC_DATA_DIR"] = str(broken_root)
        try:
            qc.read_credentials()
        except qc.CredentialError:
            pass
        else:
            raise AssertionError("断链凭据未被拒绝")
        os.environ["QXC_DATA_DIR"] = folder
        print("凭据分类落点/0600/原子清理/上传防漏/写入拒绝/环境载入/自检脱敏/符号链接真源：全部通过")


if __name__ == "__main__":
    main()
