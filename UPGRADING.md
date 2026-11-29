# 版本升级指南（UPGRADING）

本指南帮助开源用户安全、无损地将已部署的「球小策 Studio」升级到最新版本；升级前后请留意版本差异见 [更新日志（CHANGELOG.md）](CHANGELOG.md)。

---

## 一、升级前准备（建议 30 秒完成）

1. **导出一次离线备份**：打开工作台「系统设置 → 备份与同步」，点击**导出离线备份**（`.qxcbackup`）保存一份本机快照（包含会话、材料、配方、判断、账本与自建资产，不含任何密钥）。
2. **停止运行中的服务**：关闭之前打开的启动终端窗口（Windows 关闭黑框，Linux / macOS 按 `Ctrl+C` 或停止 `singleton.py` / `entry.py` 进程），确保端口 `8620`、`8601`、`8629` 已释放。

---

## 二、三种升级方式（按你的安装方式任选其一）

### 方式 1：Git 克隆安装（推荐，一行命令自动升级）

在项目根目录打开终端运行对应更新脚本：

- **Windows**：双击运行或命令行执行
  ```bat
  update.bat
  ```
- **Linux / macOS / WSL**：
  ```bash
  ./update.sh
  ```

脚本会自动完成以下检查与动作：
1. 检查工作树是否干净：若存在本地未提交改动会直接提示并停止，**不会强行覆盖你的修改**；
2. 执行 `git pull --ff-only` 拉取最新代码；
3. 按 `server/requirements.txt` 指纹按需更新 Python 虚拟环境依赖；
4. 若本机安装了 Node.js，自动进入 `web/` 执行 `npm run build` 更新前端静态产物。

### 方式 2：源码压缩包（ZIP）安装

1. 从 GitHub Releases（https://github.com/ddzyx/qiuxiaoce-studio-public/releases ）或 Gitee Releases（https://gitee.com/ddzyx/qiuxiaoce-studio-public/releases ）下载最新版本源码压缩包（`.zip`）；
2. 将压缩包内容**直接解压覆盖**原安装目录；
3. 若本次更新涉及依赖或前端变化：
   - 后端依赖更新：`server/.venv/bin/python -m pip install -r server/requirements.txt`（Windows 为 `server\.venv\Scripts\python.exe`）；
   - 前端构建：`cd web && npm install && npm run build`（公开仓发行包通常已带最新 `web/dist`，若直接运行源码且本机无 Node.js 可直接使用发行包产物）。

### 方式 3：交给你的桌面 AI 助手一键升级

如果你平时用 **WorkBuddy / Qoder / Trae / Codex / Cursor / Claude Code**，直接把下面这段话发给它：

```text
请帮我把当前目录的「球小策 Studio」安全升级到最新版本：
1. 先按 UPGRADING.md 确认 data/ 与 server/.env* 不会被覆盖；
2. 检查工作区是否干净并运行 ./update.sh（Windows 运行 update.bat）；
3. 启动服务后验证 http://127.0.0.1:8620/api/health 返回 200 且版本号已更新，并帮我查看 CHANGELOG.md 最新变更。
```

---

## 三、做过二次开发的用户：如何安全拉取与合并

1. **优先零冲突分层**：自建 Skill、Agent 角色、报告模板、本机知识库与导入数据都存放在 `data/user-assets/` 与 `data/plugins/`，升级主干代码 **100% 零冲突**；日常小功能建议优先做成插件或放在用户资产区。
2. **改过源码后的 4 步安全合并流程**（当 `./update.sh` / `update.bat` 提示存在本地改动或分叉而停止时使用，**严禁执行 `git reset --hard` 丢弃改动**）：
   1. **双保险留底**：先在工作台导出 `.qxcbackup` 离线备份；工作区改动先 `git commit` 或暂存后，切一条备份分支：
      ```bash
      git branch backup-before-upgrade-$(date +%Y%m%d)
      ```
   2. **拉取上游并安全合并**：
      ```bash
      git fetch origin
      git diff --stat HEAD..origin/main
      git merge --no-ff origin/main
      ```
      （如冲突复杂需要重来，可随时运行 `git merge --abort` 无损撤回合并。）
   3. **冲突裁决优先级**：
      - 凭据与安全底座（`qxc_credentials.py`、`config/env-contract.json`、`.githooks/`、`scripts/security_audit.py`）**以官方新版为准**；
      - 你自己的二次开发定制（页面、路由、业务逻辑）迁入新版接口与组件结构；
      - 切勿修改或覆盖 `data/`、`server/.env*`、`judgments/*.db`、`ledger/*.db`。
   4. **合并后闭环验证**：按需更新 `server/requirements.txt`，执行 `cd web && npm run build`，运行 `server/.venv/bin/python scripts/security_audit.py` 与契约测试后重启服务。

### 可直接复制给桌面 AI 的「带二开代码合并升级」指令

```text
请帮我把当前「球小策 Studio」安全升级并合并上游最新版本：
1. 先阅读 UPGRADING.md 与 engine-assets/support-kb/05-版本升级与二开代码合并.md；
2. 严禁运行 git reset --hard 等丢弃我本地改动的命令，严禁触碰 data/、server/.env* 与 *.db；
3. 如工作区干净可直接运行 ./update.sh（Windows 运行 update.bat）；若检测到我有二次开发改动，先为当前分支创建 backup-before-upgrade-* 保护分支，再执行 git fetch 并使用 git merge --no-ff 安全合并上游更新，遇到底座安全与我的业务定制冲突时先保留安全底座再将我的定制迁入新结构；
4. 合并后按需更新依赖、运行 cd web && npm run build、跑通 security_audit.py 与核心校验，重启服务并确认 /api/health 返回新版本号。
```

---

## 四、数据与凭据安全边界

无论是 `update.bat` / `./update.sh`、Git 合并还是源码压缩包覆盖升级，**以下目录与文件均被严格隔离、不会被升级脚本修改或覆盖**：
- 运行时数据根目录：`data/`（或自定义环境变量 `QXC_DATA_DIR` 指向的目录），含会话、材料、配方、插件与用户自建资产；
- 本机配置与凭据文件：`server/.env`、`server/.env.test`、`server/.env.build` 及 `<数据根>/config/credentials.env`；
- 本地 SQLite 数据库：`judgments/*.db`、`ledger/*.db`。

---

## 五、升级后重启与验证

1. **重新启动工作台**：
   - Windows 运行 `start.bat`；
   - Linux / macOS / WSL 运行 `./start.sh`。
2. **核对版本与自检**：
   - 打开「系统设置 → 系统自检」，在「关于与版本更新」卡片确认**当前版本**已变更为目标版本（也可在此随时点击「更新日志」查看变更明细）；
   - 点击顶部「运行环境自检 → 快速自检 / 深度探活」，确认领域库、凭据、模型网关与数据源均显示正常。

---

## 六、升级遇到问题怎么恢复

- **环境搞坏、服务完全起不来（终极保底）**：直接双击打开仓库根目录的纯静态离线急救页 **`rescue.html`**（不依赖 Python/Node/任何服务），选好场景、粘贴报错即可自动脱敏，一键复制求救指令发给 **WorkBuddy、豆包工作台（桌面版）、千问工作台、Codex** 等外部桌面 AI 协助修复。
- **主服务打不开但 Python 进程仍在**：打开随服务独立监听的零依赖应急救援台 http://127.0.0.1:8629 查看报错快照并可回滚，或打开工作台内「AI 管家 → 外部 AI 兜底」复制诊断上下文交给你的桌面 AI。
- **Git 目录存在本地改造导致 `update` 拒绝拉取**：先用 `git status` 检查改动，确认需保留后 `git stash` 暂存或单独提交，再重新运行更新脚本。
- **需要回退历史数据**：在「系统设置 → 备份与同步」导入升级前导出的 `.qxcbackup` 文件，预览差异后执行原子恢复。
