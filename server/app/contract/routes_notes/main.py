"""main 模块端点的成功说明（键=端点函数名；文案三段式：给什么 / 何时会空或缺及原因 / 调用方下一步）。"""

NOTES = {
    "health": (
        "返回服务进程健康状态：data.ok 恒为 true 表示进程可用；data.checks.db（领域库可读写）与 "
        "data.checks.engine_config（模型网关与密钥已配置）分别给出依赖项状态。服务器模式只返回进程存活，不暴露依赖细节。"
        "依赖项 ok=false 不代表服务不可用：db 失败看 data.checks.db.error；engine_config 失败到「系统设置 → 模型网关」配置。"
        "更完整的分层自检调 GET /api/system/checks，凭据配置问题调 GET /api/system/credentials-check。"
    ),
}
