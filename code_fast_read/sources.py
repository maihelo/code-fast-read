"""工程源：本地目录或远程仓库（自动 clone）。"""
import shutil
import subprocess
from pathlib import Path

from rich.console import Console

console = Console()

WORKSPACE_DIR = Path.home() / ".code-fast-read" / "repos"

SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "venv", ".venv", "env",
    "__pycache__", ".idea", ".vscode", "dist", "build", "target",
    ".code-fast-read", ".next", ".nuxt", "coverage", ".gradle", "bin", "obj",
}

CODE_EXTS = {
    ".py", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".java", ".go", ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh",
    ".cs", ".rs", ".rb", ".php", ".kt", ".swift", ".scala", ".vue",
}

MAX_FILE_SIZE = 512 * 1024  # 超过 512KB 的源码文件跳过


def is_remote(target: str) -> bool:
    return target.startswith(("http://", "https://", "git@", "ssh://"))


def resolve_target(target: str, refresh: bool = False) -> Path:
    """把 link 的 target 解析为本地目录；远程仓库自动 clone 到统一工作区。"""
    if not is_remote(target):
        p = Path(target).expanduser().resolve()
        if not p.exists():
            raise FileNotFoundError(
                f"本地路径不存在: {p}\n"
                f"如果工程托管在远程仓库，请改用: cfr link https://github.com/用户名/仓库名.git"
            )
        return p

    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    name = target.rstrip("/").split("/")[-1].removesuffix(".git")
    dest = WORKSPACE_DIR / name
    if dest.exists():
        if refresh:
            console.print(f"[dim]更新远程仓库: {name}[/dim]")
            _run_git(["pull"], dest)
        else:
            console.print(f"[dim]使用已缓存的远程仓库: {dest}（--refresh 可更新）[/dim]")
        return dest

    console.print(f"[dim]克隆远程仓库到 {dest} ...[/dim]")
    _run_git(["clone", "--depth", "1", target, str(dest)], None)
    return dest


def _run_git(args: list[str], cwd: Path | None):
    r = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {r.stderr.strip()}")


def iter_code_files(root: Path, extra_dirs: list[str] | None = None) -> list[Path]:
    """遍历目标范围内的源码文件（自动跳过依赖/构建目录）。"""
    files: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in CODE_EXTS:
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts[:-1]):
            continue
        try:
            if p.stat().st_size > MAX_FILE_SIZE:
                continue
        except OSError:
            continue
        files.append(p)
    return files


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="gbk", errors="replace")
        except Exception:
            return ""
    except OSError:
        return ""


def cleanup_workspace(name: str):
    dest = WORKSPACE_DIR / name
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
