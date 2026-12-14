"""工程链接与全局配置。"""
import json
import os
from pathlib import Path

LINK_FILE = ".code-fast-read.json"


def is_remote_target(target: str) -> bool:
    return target.startswith(("http://", "https://", "git@", "ssh://"))


def default_config_dir() -> Path:
    return Path.home() / ".code-fast-read"


def load_link(cwd: Path | None = None) -> dict | None:
    """读取当前目录的工程链接信息。"""
    p = (cwd or Path.cwd()) / LINK_FILE
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_link(target: str, cwd: Path | None = None) -> Path:
    """把目标工程（本地路径或远程仓库 URL）链接到当前目录。

    本地路径若位于链接文件所在目录之下，将存为相对路径，保证提交到 Git 后跨机器可用。
    """
    p = (cwd or Path.cwd()) / LINK_FILE
    stored = target
    if not is_remote_target(target):
        abs_path = Path(target).expanduser().resolve()
        try:
            stored = str(abs_path.relative_to(p.parent))
        except ValueError:
            stored = str(abs_path)
    p.write_text(
        json.dumps({"target": stored, "version": 1}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return p


def load_llm_config() -> dict:
    """读取 LLM 配置：优先级 环境变量 > 全局配置文件。"""
    cfg_dir = default_config_dir()
    cfg_path = cfg_dir / "llm.json"
    cfg: dict = {}
    if cfg_path.exists():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}
    return {
        "base_url": os.environ.get("CFR_LLM_BASE_URL", cfg.get("base_url", "")),
        "api_key": os.environ.get("CFR_LLM_API_KEY", cfg.get("api_key", "")),
        "model": os.environ.get("CFR_LLM_MODEL", cfg.get("model", "")),
    }


def save_llm_config(base_url: str, api_key: str, model: str) -> Path:
    cfg_dir = default_config_dir()
    cfg_dir.mkdir(parents=True, exist_ok=True)
    p = cfg_dir / "llm.json"
    p.write_text(
        json.dumps(
            {"base_url": base_url, "api_key": api_key, "model": model},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return p
