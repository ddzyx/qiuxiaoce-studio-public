"""对外上传内容检查（云同步、商店提交、材料外发）：只报类别，不携带凭据或匹配片段。

两道检查：
1. 高置信密钥特征（sk-、GitHub 令牌、AWS key、私钥头、JWT）；
2. 本机凭据精确值：A/B/C/D 四类凭据文件里所有机密键的值（含 JSON 令牌内的子值）。
"""
import json
import re

_PATTERNS = (
    re.compile(r"sk-(?!your-key-here)[A-Za-z0-9_-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}"),
)
_SENSITIVE_PARTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD")


def _secret_values() -> list[str]:
    """本机全部机密值：契约标记 secret 的键，或键名含敏感词的未登记键。"""
    from qxc_credentials import read_all_files, spec

    values: list[str] = []
    for tagged, value in read_all_files().items():
        name = tagged.split(":", 1)[1]
        item = spec(name)
        secret = item.get("secret") if item else any(part in name for part in _SENSITIVE_PARTS)
        if not secret or not value:
            continue
        values.append(value)
        if value.startswith("{"):
            try:
                record = json.loads(value)
                values.extend(v for k, v in record.items() if "token" in k and isinstance(v, str))
            except (ValueError, AttributeError):
                pass
    return values


def assert_safe_payload(payload: dict) -> None:
    """拒绝含本机凭据或高置信密钥特征的上传，不做自动脱敏后继续上传。

    Raises:
        ValueError: 命中任一检查；文本不含匹配内容。
    """
    text = json.dumps(payload, ensure_ascii=False)
    if any(pattern.search(text) for pattern in _PATTERNS):
        raise ValueError("同步内容存在疑似凭据，上传已阻止；请在本机移除敏感内容")
    for raw in _secret_values():
        if len(raw) >= 8 and (raw in text or json.dumps(raw)[1:-1] in text):
            raise ValueError("同步内容包含本机凭据，上传已阻止；请在本机移除敏感内容")
