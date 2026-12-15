"""MCP server：把 cfr 的解析能力暴露给 Trae 等 AI 编辑器。

Trae 配置示例（MCP / SSE）：
  {
    "mcpServers": {
      "code-fast-read": {
        "url": "http://127.0.0.1:8765/sse"
      }
    }
  }

stdio 模式（部分客户端需要）：
  { "command": "cfr-mcp" }  或  { "command": "python", "args": ["-m", "code_fast_read.mcp_server"] }
"""
from __future__ import annotations


def _build_server():
    try:
        from mcp.server.fastmcp import FastMCP  # mcp 1.x
    except ImportError:
        try:
            from mcp.server.mcpserver import MCPServer as FastMCP  # mcp 2.x
        except ImportError:
            raise RuntimeError("缺少 mcp 依赖，请先执行: pip install 'code-fast-read[mcp]' 或 pip install mcp")

    from . import packer, prompts
    from .config import load_link
    from .graph import RepoIndex
    from .sources import resolve_target

    mcp = FastMCP("code-fast-read", instructions="代码四粒度解读引擎：整仓/模块/文件/代码段。")

    def _root() -> str:
        link = load_link()
        if not link:
            raise RuntimeError("未链接工程，请先在 CLI 执行 cfr link <目标>")
        return str(resolve_target(link["target"]))

    def _out(granularity: str, context: str) -> str:
        header = "以下是为解读准备的代码上下文。请按提示词要求，用简洁易懂又专业的方式输出 Markdown 解读。\n\n"
        return header + prompts.build_prompt(granularity, context)

    @mcp.tool()
    def analyze_repo() -> str:
        """解读整个工程：框架结构、模块调用关系、主流程逻辑。"""
        from pathlib import Path

        root = Path(_root())
        idx = RepoIndex.build(root)
        return _out("repo", packer.pack_repo(idx))

    @mcp.tool()
    def analyze_module(dir_path: str) -> str:
        """解读工程内一个文件夹/模块：作用、文件框架、文件间关联。dir_path 为相对路径。"""
        from pathlib import Path

        root = Path(_root())
        rel = dir_path.replace("\\", "/").strip("/")
        idx = RepoIndex.build(root)
        return _out("module", packer.pack_module(idx, rel))

    @mcp.tool()
    def analyze_file(file_path: str) -> str:
        """解读工程内一个文件：文件作用、枚举所有函数并逐一解释。file_path 为相对路径。"""
        from pathlib import Path

        root = Path(_root())
        rel = file_path.replace("\\", "/")
        idx = RepoIndex.build(root)
        return _out("file", packer.pack_file(idx, rel))

    @mcp.tool()
    def explain_code(file_path: str, start_line: int, end_line: int,
                     max_depth: int = 3) -> str:
        """深度解读某段代码：作用、业务逻辑、在哪里被调用、调用目的。

        默认（max_depth=3）以代码段内调用为锚点递归展开整条调用链：
        每个被调用的工程内函数都带出函数体与参数数据源链路，一直追到
        系统/第三方 API 为止；不需要深挖时可传 max_depth=0 使用轻量模式。
        """
        from pathlib import Path

        root = Path(_root())
        rel = file_path.replace("\\", "/")
        idx = RepoIndex.build(root)
        if max_depth > 0:
            context = packer.pack_code_deep(idx, rel, start_line, end_line, max_depth=max_depth)
            return _out("code_deep", context)
        return _out("code", packer.pack_code(idx, rel, start_line, end_line))

    return mcp


def run_server(host: str = "127.0.0.1", port: int = 8765):
    mcp = _build_server()
    import inspect

    sig = inspect.signature(mcp.run_sse_async)
    if "port" in sig.parameters:
        # mcp 2.x：host/port 作为 run 的 kwargs 直传
        mcp.run(transport="sse", host=host, port=port)
    else:
        # mcp 1.x：通过 settings 设置
        mcp.settings.host = host
        mcp.settings.port = port
        mcp.run(transport="sse")


def main():
    mcp = _build_server()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
