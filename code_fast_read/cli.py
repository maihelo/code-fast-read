"""CLI 入口：四粒度解读指令。"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel

from . import packer, prompts
from .config import LINK_FILE, load_link, load_llm_config, save_link, save_llm_config
from .graph import RepoIndex
from .llm import LLMError, chat, llm_ready
from .prompts import SYSTEM
from .sources import is_remote, resolve_target

app = typer.Typer(
    name="cfr",
    help="code-fast-read：为阅读代码而生。整仓 / 模块 / 文件 / 代码段 四粒度解读。",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

DOCS_DIRNAME = "code-read-docs"


def _resolve_root(refresh: bool = False) -> Path:
    link = load_link()
    if not link:
        console.print("[red]当前目录未链接工程。请先执行: cfr link <本地路径或远程仓库URL>[/red]")
        raise typer.Exit(1)
    return resolve_target(link["target"], refresh=refresh)


def _rel_path(root: Path, raw: str) -> str:
    p = Path(raw.replace("\\", "/"))
    if p.is_absolute():
        try:
            return str(p.resolve().relative_to(root)).replace("\\", "/")
        except ValueError:
            console.print(f"[red]{raw} 不在链接的工程范围内[/red]")
            raise typer.Exit(1)
    return str(p).replace("\\", "/")


def _finish(granularity: str, context: str, no_llm: bool, out: str | None):
    """统一收尾：--no-llm 输出可粘贴的提示词包，否则调用 LLM 生成并落盘。"""
    user_prompt = prompts.build_prompt(granularity, context)

    if no_llm or not llm_ready():
        if not no_llm and not llm_ready():
            console.print("[yellow]LLM 未配置，改为输出「提示词包」模式（--no-llm）。[/yellow]")
        console.print(Panel.fit(
            "[bold]提示词包已生成[/bold]\n把下面整段内容粘贴到 Trae / 任意 AI 编辑器即可获得解读。",
            border_style="green",
        ))
        console.print(SYSTEM + "\n\n" + user_prompt)
        if out:
            Path(out).write_text(SYSTEM + "\n\n" + user_prompt, encoding="utf-8")
            console.print(f"\n[green]已保存到 {out}[/green]")
        return

    with console.status("正在生成解读 ..."):
        try:
            answer = chat(SYSTEM, user_prompt)
        except LLMError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(1)

    console.print(answer)
    docs = Path.cwd() / DOCS_DIRNAME
    docs.mkdir(exist_ok=True)
    ts = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(out) if out else docs / f"{granularity}-{ts}.md"
    dest.write_text(
        f"# code-fast-read 解读（{granularity}）\n\n{_dt.datetime.now():%Y-%m-%d %H:%M}\n\n{answer}",
        encoding="utf-8",
    )
    console.print(f"\n[green]解读已保存到 {dest}[/green]")


# ---------------- 工程链接管理 ----------------

@app.command()
def link(
    target: str = typer.Argument(..., help="本地工程路径 或 远程仓库 URL（https://github.com/user/repo.git）"),
):
    """把要解读的工程链接到当前目录（支持远程仓库，自动 clone）。"""
    p = save_link(target)
    root = _resolve_root()
    console.print(f"[green]已链接[/green] -> {target}")
    console.print(f"解析后的本地路径: {root}（链接信息存于 {p}）")


@app.command()
def unlink():
    """解除当前目录的工程链接。"""
    p = Path.cwd() / LINK_FILE
    if p.exists():
        p.unlink()
        console.print("[green]已解除链接[/green]")
    else:
        console.print("[yellow]当前目录没有链接[/yellow]")


@app.command()
def status():
    """查看当前链接与 LLM 配置状态。"""
    link = load_link()
    if link:
        root = _resolve_root()
        console.print(Panel.fit(
            f"目标: {link['target']}\n本地路径: {root}\n"
            f"远程仓库: {'是' if is_remote(link['target']) else '否'}",
            title="工程链接", border_style="blue",
        ))
    else:
        console.print("[yellow]未链接工程，先执行 cfr link <目标>[/yellow]")
    cfg = load_llm_config()
    console.print(f"LLM: model={cfg['model'] or '未配置'} base_url={cfg['base_url'] or '未配置'}")


@app.command()
def llm_config(
    base_url: str = typer.Option(..., help="OpenAI 兼容接口地址，如 https://api.deepseek.com/v1"),
    api_key: str = typer.Option(...),
    model: str = typer.Option(...),
):
    """配置独立运行的 LLM（可选；不配置则使用提示词包模式 / Trae MCP 模式）。"""
    p = save_llm_config(base_url, api_key, model)
    console.print(f"[green]LLM 配置已保存到 {p}[/green]")


# ---------------- 四粒度解读 ----------------

@app.command()
def repo(
    refresh: bool = typer.Option(False, "--refresh", help="远程仓库时先 git pull 更新"),
    no_llm: bool = typer.Option(False, "--no-llm", help="只输出提示词包，不调用 LLM"),
    out: str = typer.Option(None, "--out", "-o", help="输出文件路径"),
):
    """1) 整个工程：框架结构、模块调用关系、主流程逻辑。"""
    root = _resolve_root(refresh)
    with console.status("正在解析整个工程 ..."):
        idx = RepoIndex.build(root)
        context = packer.pack_repo(idx)
    _finish("repo", context, no_llm, out)


@app.command()
def module(
    path: str = typer.Argument(..., help="工程内的文件夹/模块相对路径，如 src/utils"),
    no_llm: bool = typer.Option(False, "--no-llm"),
    out: str = typer.Option(None, "--out", "-o"),
):
    """2) 文件夹/模块：该模块的作用、文件框架与文件间关联。"""
    root = _resolve_root()
    rel = _rel_path(root, path).rstrip("/")
    if not (root / rel).is_dir():
        console.print(f"[red]不是文件夹: {rel}[/red]")
        raise typer.Exit(1)
    with console.status(f"正在解析模块 {rel} ..."):
        idx = RepoIndex.build(root)
        context = packer.pack_module(idx, rel)
    _finish("module", context, no_llm, out)


@app.command()
def file(
    path: str = typer.Argument(..., help="工程内的文件相对路径，如 src/main.py"),
    no_llm: bool = typer.Option(False, "--no-llm"),
    out: str = typer.Option(None, "--out", "-o"),
):
    """3) 单个文件：文件作用 + 枚举所有函数并逐一解释。"""
    root = _resolve_root()
    rel = _rel_path(root, path)
    with console.status(f"正在解析文件 {rel} ..."):
        idx = RepoIndex.build(root)
        context = packer.pack_file(idx, rel)
    _finish("file", context, no_llm, out)


@app.command()
def code(
    path: str = typer.Argument(..., help="工程内的文件相对路径，如 src/main.py"),
    start: int = typer.Option(..., "--start", "-s", help="起始行号（从 1 开始）"),
    end: int = typer.Option(..., "--end", "-e", help="结束行号（含）"),
    max_depth: int = typer.Option(3, "--max-depth", "-d",
                                  help="递归展开调用链的层数（默认 3；0 关闭深度展开退回普通模式）"),
    no_llm: bool = typer.Option(False, "--no-llm"),
    out: str = typer.Option(None, "--out", "-o"),
):
    """4) 某段代码：作用、业务逻辑、在哪里被调用、调用目的。

    默认以片段内调用为锚点递归展开整条调用链（A→B→C→…直到系统/第三方 API），
    并沿实参回溯参数数据源链路。
    """
    root = _resolve_root()
    rel = _rel_path(root, path)
    if start < 1 or end < start:
        console.print("[red]行号范围无效[/red]")
        raise typer.Exit(1)
    with console.status("正在解析代码片段与调用链 ..."):
        idx = RepoIndex.build(root)
        if max_depth > 0:
            context = packer.pack_code_deep(idx, rel, start, end, max_depth=max_depth)
            granularity = "code_deep"
        else:
            context = packer.pack_code(idx, rel, start, end)
            granularity = "code"
    _finish(granularity, context, no_llm, out)


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="MCP server 监听地址"),
    port: int = typer.Option(8765, help="MCP server 端口（SSE 模式）"),
):
    """以 MCP server 方式启动，供 Trae 等 AI 编辑器接入（详见 mcp 配置）。"""
    from .mcp_server import run_server
    run_server(host=host, port=port)


if __name__ == "__main__":
    app()
