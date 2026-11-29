#!/usr/bin/env python3
"""球小策 Studio 发行版 zip 构建（发布产物：源码 + 已构建前端）。

用途：把「一个能双击/一行命令跑起来」的发行包打出来，供 GitHub Releases、Gitee Releases
与官网下载页分发。开源用户下载 zip 解压后运行 start.bat / start.sh 即可启动，
不需要额外桌面壳、不需要安装包、不需要证书。

职责：
1. 用 `git archive` 导出指定 ref（默认 HEAD）的**跟踪文件**，只导出源码，不导出工作树杂物；
2. 剔除不进发行包的目录：cloud/（云服务与静态官网，本机用户不需要）、
   .githooks/（开发仓提交钩子，二次开发者从源码仓获取）；
3. 以仓库根 VERSION 为准写入发行包的 VERSION（确认版本号与发布标签一致）；
4. 把本地已构建好的 web/dist 页面并入发行包（用户因此不需要 Node.js）；
5. 打包前后各跑一次 `scripts/security_audit.py --tree` 凭据审计，命中即失败，
   并在审计之后再显式断言一遍禁止路径（.env*、data/、local/、docs/、.dsh/、.zcode/ 等）；
6. 产出 dist-release/qiuxiaoce-studio-<VERSION>.zip 与同名 .sha256 校验文件。

设计取舍：
- zip 内**不带顶层包装目录**，解压后 start.bat / start.sh 就在根层，这样「解压覆盖到当前目录」
  的升级方式和「解压到一个文件夹」的首次安装都能直接用；VERSION 同理在根层。
- 不打包 data/、server/.env*：运行数据与凭据永远属于用户本机，既不进发行包也不被覆盖。

用法：
  python scripts/build_release_zip.py                    # 打当前 HEAD
  python scripts/build_release_zip.py --ref v0.2.0        # 打指定 tag / 分支 / 提交
  python scripts/build_release_zip.py --out-dir /tmp/rel   # 换输出目录
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# 不进发行包的顶层目录（.githooks/ 是开发仓提交钩子，最终用户不需要）
EXCLUDE_TOP_DIRS = ("cloud", ".githooks")
# 任何层级出现都视为禁止路径的目录名（工作树杂物、依赖、私有资料与运行数据）
FORBIDDEN_COMPONENT_DIRS = {
    ".git", "data", "docs", "local", ".dsh", ".zcode", ".agents",
    "node_modules", ".venv", ".venv-build", "__pycache__", "dist-release",
}
# 顶层禁止目录（导出阶段已剔除，这里再断言一遍）
FORBIDDEN_TOP_DIRS = {"cloud", ".githooks"}
# 导出后直接清理的构建/依赖杂物（不含 data/docs/local 等禁止路径）
PRUNE_COMPONENT_DIRS = {"node_modules", ".venv", ".venv-build", "__pycache__", "dist-release"}
# 顶层必须存在的文件（发行包的"自我说明"）
REQUIRED_TOP_FILES = ("VERSION", "start.sh", "start.bat", "update.sh", "update.bat", "README.md", "rescue.html")
# 发行包必须自带的启动/更新入口（ref 里缺失时从工作树补入，见 ensure_launcher_files）
LAUNCHER_FILES = ("VERSION", "start.sh", "start.bat", "update.sh", "update.bat")
# 需要保留可执行位的脚本
EXECUTABLE_SUFFIXES = (".sh",)


def say(message: str = "") -> None:
    """打印一行中文进度/结论。"""
    print(message, flush=True)


def fail(message: str) -> "NoReturn":  # type: ignore[valid-type]
    """打印中文错误并退出非零（发行包构建失败必须显式失败，不能静默产出）。"""
    print(f"错误：{message}", file=sys.stderr, flush=True)
    raise SystemExit(1)


def repo_root() -> Path:
    """返回仓库根目录（本脚本位于 <根>/scripts/ 下）。"""
    return Path(__file__).resolve().parents[1]


def read_version(target_root: Path) -> str:
    """读取指定目录根 VERSION 的单行版本号；缺失或格式异常直接失败。"""
    version_file = target_root / "VERSION"
    if not version_file.is_file():
        fail(f"缺少版本文件 {version_file}（发行包必须以导出 ref 内的 VERSION 为准）")
    lines = [line.strip() for line in version_file.read_text(encoding="utf-8").splitlines()]
    lines = [line for line in lines if line]
    if len(lines) != 1:
        fail("VERSION 必须只有一行版本号，当前内容行数不符合要求")
    version = lines[0]
    if not all(ch.isalnum() or ch in ".-+" for ch in version):
        fail(f"VERSION 内容不是合法版本号：{version}")
    return version


def git_rev_parse(root: Path, ref: str) -> str:
    """解析 git ref 对应的完整提交 SHA。"""
    res = run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], root)
    if res.returncode != 0:
        fail(f"无法解析 git ref {ref!r}：{(res.stderr or res.stdout).strip()}")
    return res.stdout.strip()


def assert_clean_for_release(root: Path, ref: str, *, allow_worktree: bool, dist_override: str) -> None:
    """校验待打包 ref 与当前工作树的一致性，防止产生源码与前端/版本号错配的混版 ZIP。"""
    ref_sha = git_rev_parse(root, ref)
    head_sha = git_rev_parse(root, "HEAD")

    # 1. 默认打 HEAD 且未开启 --allow-worktree 时，工作树若有未提交受跟踪改动必须阻断
    if not allow_worktree and ref_sha == head_sha:
        dirty = run(["git", "status", "--porcelain", "--untracked-files=no"], root)
        if dirty.returncode == 0 and dirty.stdout.strip():
            fail(
                "当前工作树存在未提交改动，git archive 只会导出旧提交内容。"
                "请先提交候选版本后再打包（仅本地调试可传 --allow-worktree）。"
            )

    # 2. 若显式复用工作树预构建的 --dist，在严格模式下必须确认 ref 与当前工作树 web/ 及 VERSION 完全一致
    if dist_override and not allow_worktree:
        if ref_sha != head_sha:
            fail(
                f"指定了外部 --dist ({dist_override})，但 --ref {ref} ({ref_sha[:8]}) 不是当前 HEAD ({head_sha[:8]})，"
                "无法保证前端产物与源码来自同一提交。请省略 --dist 让脚本在干净导出目录内现场构建前端。"
            )
        diff_web = run(["git", "diff", "--quiet", ref, "--", "web", "VERSION"], root)
        untracked_web = run(["git", "ls-files", "--others", "--exclude-standard", "--", "web/src", "web/public", "web/package.json"], root)
        if diff_web.returncode != 0 or (untracked_web.stdout or "").strip():
            fail(
                "工作树中的 web/ 或 VERSION 与目标 ref 不一致，禁止直接拷贝工作树 web/dist（会导致混版包）。"
                "请先提交改动，或省略 --dist 从同一提交干净构建。"
            )


def build_dist_in_export(export_dir: Path) -> int:
    """在同一份干净导出目录 export_dir/web 内执行 npm ci && npm run build，并清理临时 node_modules。"""
    web_dir = export_dir / "web"
    if not (web_dir / "package.json").is_file():
        fail(f"导出目录缺少前端工程：{web_dir / 'package.json'}")
    npm_cmd = shutil.which("npm")
    if not npm_cmd:
        fail("本机未找到 npm，无法从干净提交构建前端（如在离线环境已从同一提交预构建，可显式传 --dist web/dist）")
    say("从同一份干净导出目录构建前端（npm ci && npm run build）…")
    ci_res = run([npm_cmd, "ci"], web_dir)
    if ci_res.returncode != 0:
        detail = (ci_res.stderr or ci_res.stdout or "").strip()[-800:]
        fail(f"干净导出目录执行 npm ci 失败：{detail}")
    build_res = run([npm_cmd, "run", "build"], web_dir)
    if build_res.returncode != 0:
        detail = (build_res.stderr or build_res.stdout or "").strip()[-800:]
        fail(f"干净导出目录执行 npm run build 失败：{detail}")
    nm_dir = web_dir / "node_modules"
    if nm_dir.exists():
        shutil.rmtree(nm_dir)
    dist_dir = web_dir / "dist"
    if not (dist_dir / "index.html").is_file():
        fail(f"前端构建完成但缺少 {dist_dir / 'index.html'}")
    return sum(1 for path in dist_dir.rglob("*") if path.is_file())


def run(cmd: list, cwd: Path) -> subprocess.CompletedProcess:
    """执行外部命令并捕获输出（失败由调用方决定如何报错）。"""
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)


def export_ref(root: Path, ref: str, dest: Path) -> None:
    """用 git archive 导出指定 ref 的跟踪文件到 dest（不含未跟踪文件与忽略项）。"""
    archive = dest.parent / "qxc-archive.zip"
    result = run(["git", "archive", "--format=zip", f"--output={archive}", ref], root)
    if result.returncode != 0:
        fail(f"git archive 导出 {ref} 失败：{(result.stderr or result.stdout).strip()}")
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(dest)
    archive.unlink(missing_ok=True)


def prune(export_dir: Path) -> list:
    """剔除不进发行包的目录，返回被剔除的相对路径清单。"""
    removed = []
    for name in EXCLUDE_TOP_DIRS:
        target = export_dir / name
        if target.exists():
            shutil.rmtree(target) if target.is_dir() else target.unlink()
            removed.append(f"{name}/")
    # 只清理「构建与依赖杂物」；data/docs/local/.env 之类属于禁止路径，交给断言显式报错，
    # 不能在这里悄悄删掉——那样等于把违规内容洗成通过。
    for path in sorted(export_dir.rglob("*"), reverse=True):
        if path.is_dir() and path.name in PRUNE_COMPONENT_DIRS:
            shutil.rmtree(path, ignore_errors=True)
            removed.append(path.relative_to(export_dir).as_posix() + "/")
    return removed


def collect_files(export_dir: Path) -> list:
    """列出导出目录里的全部文件（相对路径，按 posix 风格）。"""
    return sorted(
        path.relative_to(export_dir).as_posix()
        for path in export_dir.rglob("*")
        if path.is_file()
    )


# 刻意入库的例外：插件模板的示例数据与预构建前端（用户无 Node 也能装模板）
ALLOWED_PREFIXES = ("plugin-templates/", "server/tests/fixtures/plugins/")
ALLOWED_DIR_NAMES = {"data", "dist"}


def _allowed(parts: list, part: str) -> bool:
    """模板/夹具内的 data/、dist/ 及前端数据工作区组件源码目录 web/src/components/data/ 不算禁止目录。"""
    rel = "/".join(parts)
    if part == "data" and rel.startswith("web/src/components/data/"):
        return True
    return part in ALLOWED_DIR_NAMES and rel.startswith(ALLOWED_PREFIXES)


def forbidden_hits(files: list) -> list:
    """检查文件清单里的禁止路径（凭据、运行数据、私有资料、依赖与构建杂物）。"""
    hits = []
    for rel in files:
        parts = rel.split("/")
        if parts[0] in FORBIDDEN_TOP_DIRS:
            hits.append(f"{rel}（不进发行包的顶层目录）")
            continue
        for part in parts[:-1]:
            if part in FORBIDDEN_COMPONENT_DIRS and not _allowed(parts, part):
                hits.append(f"{rel}（禁止目录 {part}/）")
                break
        name = parts[-1]
        if name.startswith(".env") and not name.endswith(".example"):
            hits.append(f"{rel}（凭据文件）")
        if name == "credentials.env":
            hits.append(f"{rel}（运行期凭据文件）")
    return hits


def assert_required(export_dir: Path, files: list) -> None:
    """断言发行包必须带上的关键文件都存在。"""
    present = set(files)
    missing = [name for name in REQUIRED_TOP_FILES if name not in present]
    if "web/dist/index.html" not in present:
        missing.append("web/dist/index.html")
    if missing:
        fail(
            "发行包缺少必需文件：" + "、".join(missing)
            + "（web/dist 需先构建：cd web && npm ci && npm run build）"
        )


def copy_version(root: Path, export_dir: Path, version: str) -> None:
    """以仓库根 VERSION 覆盖发行包里的 VERSION，保证版本号与发布标签一致。"""
    (export_dir / "VERSION").write_text(version + "\n", encoding="utf-8")


def ensure_launcher_files(root: Path, export_dir: Path, allow_worktree: bool = False) -> list:
    """确保启动/更新入口在发行包里。

    默认严格：ref 中缺失即失败，保证发行包内容完全来自已提交的 ref、可追溯。
    allow_worktree=True（仅本地测试）时从工作树补入并逐个打印。
    """
    filled = []
    for name in LAUNCHER_FILES:
        source = root / name
        target = export_dir / name
        if target.is_file():
            continue
        if name == "VERSION":
            continue  # VERSION 由 copy_version 统一写入
        if not allow_worktree:
            fail(f"ref 中缺少发布必需文件 {name}：先提交它再打包（本地测试可加 --allow-worktree）")
        if not source.is_file():
            fail(f"缺少发布必需文件 {name}（工作树与 ref 都不存在）")
        if name == "VERSION":
            continue  # VERSION 由 copy_version 统一写入
        shutil.copy2(source, target)
        filled.append(name)
        if name.endswith(".sh"):
            target.chmod(0o755)
    return filled


def copy_dist(root: Path, export_dir: Path, dist_dir: Path) -> int:
    """把本地已构建好的前端产物并进发行包，返回文件数。"""
    src = (root / dist_dir).resolve()
    if not (src / "index.html").is_file():
        fail(f"前端产物不存在：{src / 'index.html'}（先执行 cd web && npm ci && npm run build）")
    target = export_dir / "web" / "dist"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(src, target)
    return sum(1 for path in target.rglob("*") if path.is_file())


def run_audit(root: Path, tree: Path, stage: str) -> None:
    """调用凭据审计脚本检查目录；退出码非 0 即判定构建失败。"""
    auditor = root / "scripts" / "security_audit.py"
    if not auditor.is_file():
        fail(f"缺少凭据审计脚本 {auditor}，发行包不得跳过审计")
    result = run([sys.executable, str(auditor), "--tree", str(tree)], root)
    output = (result.stdout or "").strip()
    if output:
        say(f"[审计·{stage}] {output}")
    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        fail(
            f"凭据审计未通过（{stage}，退出码 {result.returncode}）"
            + (f"：{detail}" if detail else "")
            + "。禁止把命中内容打进发行包，请先清理再重新构建。"
        )


def write_zip(export_dir: Path, zip_path: Path) -> int:
    """把导出目录打成 zip（无顶层包装目录，保留 shell 脚本可执行位），返回文件数。"""
    files = collect_files(export_dir)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in files:
            source = export_dir / rel
            info = zipfile.ZipInfo(rel, date_time=time.localtime(source.stat().st_mtime)[:6])
            # 归一化权限：脚本一律 0755（解压即可 ./start.sh），其余 0644，
            # 避免因本机 umask 差异让用户拿到不可执行的启动脚本。
            mode = source.stat().st_mode & 0o777
            if rel.endswith(EXECUTABLE_SUFFIXES):
                mode = 0o755
            elif mode & 0o111:
                mode |= 0o111
            else:
                mode = 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, source.read_bytes())
    return len(files)


def sha256_of(path: Path) -> str:
    """计算文件 sha256（分块读取，避免大文件占内存）。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256(zip_path: Path, digest: str) -> Path:
    """写 sha256sum 兼容的校验文件（`<hash>  <文件名>`）。"""
    checksum = zip_path.with_suffix(".zip.sha256")
    checksum.write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    return checksum


def verify_zip(zip_path: Path) -> list:
    """解压发行包做发布前复核：先凭据审计，再显式断言禁止路径，返回文件清单。"""
    root = repo_root()
    with tempfile.TemporaryDirectory(prefix="qxc-release-check-") as name:
        stage = Path(name)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(stage)
        files = collect_files(stage)
        run_audit(root, stage, "打包后复核")
        # 审计之后再断言一遍禁止路径：审计查内容，这里查清单，两道闸互不替代
        hits = forbidden_hits(files)
        if hits:
            fail("发行包内含禁止路径：" + "；".join(hits[:10]))
        if "VERSION" not in files:
            fail("发行包缺少 VERSION")
        say(f"复核：解压后 {len(files)} 个文件，禁止路径 0 项。")
    return files


def main(argv: list = None) -> int:
    """入口：校验 → 导出 → 读取 ref 版本 → 同提交构建/并入前端 → 审计 → 打包 → 校验 → 解压复核。"""
    parser = argparse.ArgumentParser(description="构建球小策 Studio 发行版 zip（含防混版与凭据审计闸门）。")
    parser.add_argument("--ref", default="HEAD", help="要打包的 git ref（默认 HEAD）")
    parser.add_argument("--out-dir", default="dist-release", help="输出目录（默认 dist-release）")
    parser.add_argument(
        "--dist",
        default="",
        help="可选：复用已构建的前端产物目录（留空则自动在干净导出目录内从同一提交执行 npm ci && npm run build）",
    )
    parser.add_argument("--work-dir", default="", help="导出用的临时目录（默认系统临时目录）")
    parser.add_argument("--keep-workdir", action="store_true", help="保留导出目录便于排查")
    parser.add_argument("--allow-worktree", action="store_true",
                        help="允许跳过工作树干净度校验并在 ref 缺失启动入口时补入（仅本地测试；正式发布禁用）")
    parser.add_argument("--skip-audit", action="store_true", help="跳过凭据审计（仅本地调试，禁止用于发布）")
    args = parser.parse_args(argv)

    root = repo_root()
    assert_clean_for_release(root, args.ref, allow_worktree=args.allow_worktree, dist_override=args.dist)

    work_parent = Path(args.work_dir).expanduser() if args.work_dir else None
    temp_dir = Path(tempfile.mkdtemp(prefix="qxc-release-", dir=str(work_parent) if work_parent else None))
    export_dir = temp_dir / "tree"
    try:
        export_ref(root, args.ref, export_dir)
        files = collect_files(export_dir)
        say(f"git archive 导出完成：{len(files)} 个跟踪文件（ref={args.ref}）。")

        # 版本号严格以导出 ref 内的 VERSION 为唯一真源，绝不用工作树 VERSION 覆盖
        version = read_version(export_dir)
        say(f"构建发行包：版本 {version}（来自 {args.ref}:VERSION）")

        removed = prune(export_dir)
        if removed:
            say("按发布口径剔除：" + "、".join(sorted(removed)))
        else:
            say("按发布口径剔除：无（导出内容已符合要求）")

        filled = ensure_launcher_files(root, export_dir, args.allow_worktree)
        if filled:
            say("提示：ref 中没有这些发布关键文件，已从工作树补入：" + "、".join(filled))

        if args.dist:
            dist_count = copy_dist(root, export_dir, Path(args.dist))
            say(f"并入预构建前端页面：{dist_count} 个文件（来源 {args.dist}）。")
        else:
            dist_count = build_dist_in_export(export_dir)
            say(f"同提交干净构建前端完成：{dist_count} 个文件（web/dist）。")

        # 最终复核导出树 VERSION 未被意外篡改
        if read_version(export_dir) != version:
            fail("导出目录 VERSION 与预期版本不一致，已中止打包")

        files = collect_files(export_dir)
        hits = forbidden_hits(files)
        if hits:
            fail("导出目录含禁止路径：" + "；".join(hits[:10]))
        assert_required(export_dir, files)
        say("路径自检通过：无 .env*、data/、local/、docs/、.dsh/、.zcode/ 等禁止路径。")

        if args.skip_audit:
            say("警告：本次跳过凭据审计（--skip-audit），产物不得用于对外发布。")
        else:
            run_audit(root, export_dir, "打包前")

        zip_path = (root / args.out_dir).resolve() / f"qiuxiaoce-studio-{version}.zip"
        count = write_zip(export_dir, zip_path)
        digest = sha256_of(zip_path)
        checksum = write_sha256(zip_path, digest)
        size_mb = zip_path.stat().st_size / 1024 / 1024
        say("")
        say(f"发行包：{zip_path}（{count} 个文件，{size_mb:.1f} MB）")
        say(f"校验值：{digest}")
        say(f"校验文件：{checksum}")

        if args.skip_audit:
            say("提示：因跳过审计，未做打包后复核。")
        else:
            verify_zip(zip_path)
            say("发布前复核通过。")
        return 0
    finally:
        if args.keep_workdir:
            say(f"导出目录已保留（排查用）：{export_dir}")
        else:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
