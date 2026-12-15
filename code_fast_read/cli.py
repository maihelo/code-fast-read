"""CLI 入口：四粒度解读指令。"""
from __future__ import annotations

import datetime as _dt
import os
import socket
import subprocess
import sys
import time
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


def _installed_version() -> str:
    import importlib.metadata as _md
    try:
        return _md.version("code-fast-read")
    except Exception:
        return "未知"


def _is_editable_install() -> bool:
    """判断是否为开发模式安装：legacy egg-info 或 PEP 660 editable。"""
    try:
        import importlib.metadata as _md
        d = _md.distribution("code-fast-read")
        if str(getattr(d, "_path", "") or "").endswith(".egg-info"):
            return True
        du = d.read_text("direct_url.json")
        return bool(du) and "editable" in du
    except Exception:
        return False


def _kill_port(port: int) -> int:
    """杀掉占用 port 端口的进程，返回被杀数量；找不到工具时报错由调用方处理。"""
    if sys.platform == "win32":
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
        pids = set()
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(f":{port}") and "LISTENING" in line.upper():
                pids.add(parts[-1])
        for pid in pids:
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
        return len(pids)
    r = subprocess.run(["lsof", "-t", f"-i:{port}"], capture_output=True, text=True)
    pids = [p for p in r.stdout.split() if p.isdigit()]
    for pid in pids:
        os.kill(int(pid), 9)
    return len(pids)


def _port_open(port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


@app.command()
def upgrade(
    host: str = typer.Option("127.0.0.1", help="重启 serve 时的监听地址"),
    port: int = typer.Option(8765, help="重启 serve 时的端口"),
    no_restart: bool = typer.Option(False, "--no-restart", help="只升级包，不重启 serve"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认直接执行"),
):
    """一键升级 code-fast-read 并后台重启 MCP 服务（跨机器免手动操作）。

    等价于依次执行：pip 升级包 → 停掉旧 serve 进程 → 以新代码后台常驻
    重启 serve → 端口健康检查。旧进程替换与终端关闭均不影响新服务。
    """
    if not yes and not typer.confirm(f"将升级 code-fast-read（当前 {_installed_version()}）并重启 serve:{port}，继续？"):
        raise typer.Exit(0)

    # 1. pip 升级（开发模式安装时跳过，避免覆盖本地代码）
    is_editable = _is_editable_install()
    old_ver = _installed_version()
    if is_editable:
        mark = f"（{old_ver}，开发模式）"
        console.print(f"[yellow][1/4] 检测到开发模式安装（pip install -e .），跳过 pip 升级[/yellow]"
                      f"（升级代码请 git pull 后重新 pip install -e .）")
        subprocess.run([sys.executable, "-m", "pip", "install", "mcp"], capture_output=True, text=True)
    else:
        with console.status(f"[1/4] pip 正在升级 code-fast-read（当前 {old_ver}）..."):
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade",
                                "code-fast-read[mcp]"], capture_output=True, text=True)
        if r.returncode != 0:
            console.print(f"[red]pip 升级失败：[/red]{(r.stderr or r.stdout)[-500:]}")
            raise typer.Exit(1)
        r2 = subprocess.run([sys.executable, "-c",
                             "import importlib.metadata as m; print(m.version('code-fast-read'))"],
                            capture_output=True, text=True)
        new_ver = r2.stdout.strip() or "未知"
        mark = "（已是最新）" if new_ver == old_ver else f"（{old_ver} → {new_ver}）"
        console.print(f"[green][1/4] pip 升级完成[/green] {mark}")

    if no_restart:
        console.print("[yellow]--no-restart：跳过 serve 重启。若 serve 正在运行，请手动重启以加载新代码。[/yellow]")
        return

    # 2. 停旧进程
    with console.status(f"[2/4] 停止旧 serve 进程（端口 {port}）..."):
        if _port_open(port):
            try:
                killed = _kill_port(port)
                time.sleep(1.0)
                if _port_open(port):
                    console.print(f"[red]端口 {port} 仍被占用，请手动关闭（Linux: fuser -k {port}/tcp）[/red]")
                    raise typer.Exit(1)
                console.print(f"[green][2/4] 旧 serve 已停止[/green]（杀掉 {killed} 个进程）")
            except FileNotFoundError:
                console.print(f"[red]缺少 lsof/netstat 工具，请手动执行: fuser -k {port}/tcp 后重试[/red]")
                raise typer.Exit(1)
        else:
            console.print("[green][2/4] 未发现运行中的旧 serve[/green]")

    # 3. 后台常驻重启（子进程加载磁盘上的新代码）
    log_path = Path.home() / ".code-fast-read" / "serve.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "code_fast_read.cli", "serve", "--host", host, "--port", str(port)]
    kwargs = dict(cwd=os.getcwd(), stdout=open(log_path, "ab"), stderr=subprocess.STDOUT)
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)
    console.print(f"[green][3/4] 新 serve 已后台启动[/green]（日志: {log_path}）")

    # 4. 健康检查
    with console.status("[4/4] 健康检查 ..."):
        for _ in range(30):
            if _port_open(port):
                break
            time.sleep(0.5)
        else:
            console.print(f"[red]端口 {port} 未就绪，请查看日志: {log_path}[/red]")
            raise typer.Exit(1)
    console.print(f"[green][4/4] 服务就绪[/green] http://{host}:{port}/sse")
    console.print(Panel.fit(
        f"升级完成 {mark}\nTrae 端通常无需操作（SSE 会自动重连）；\n若工具列表未更新，请重启 Trae 或重连 MCP 开关。",
        title="cfr upgrade", border_style="green"))


if __name__ == "__main__":
    app()
