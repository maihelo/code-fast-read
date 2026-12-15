# code-fast-read (cfr)

为**阅读代码**而生的 CLI 解读引擎：把任意工程解析成结构化上下文，配合 AI（Trae / 任意 LLM）生成新手友好的代码解读。

针对 AI 编码时代「代码越写越多，但越来越读不懂自己的工程」的痛点，提供**四粒度**统一指令：

| 粒度 | 指令 | 回答的问题 |
|---|---|---|
| 整个工程 | `cfr repo` | 整体框架是什么？模块间怎么调用？主流程怎么跑？ |
| 文件夹/模块 | `cfr module src/utils` | 这个模块在工程中干什么？各文件负责什么、怎么关联？ |
| 单个文件 | `cfr file src/main.py` | 文件作用？枚举所有函数并逐一解释？ |
| 某段代码 | `cfr code src/main.py -s 50 -e 80` | 这段代码做什么业务？**在哪里被调用？调用目的是什么？** |

输出遵循新手向模板（结论先行、术语带一句话解释、`文件:行号` 引用、不编造），核心引擎基于 tree-sitter，支持 Python / JS / TS / Java / Go / C / C++ 等主流语言。

## 安装

```bash
git clone https://github.com/maihelo/code-fast-read.git
cd code-fast-read
python -m pip install -e .
# 可选：Rust / C# / Ruby 等更多语言
python -m pip install -e ".[langs-all]"
```

发布到 PyPI 后可直接 `pip install code-fast-read`（见下方 Releases）。

## 快速开始

```bash
# 1. 链接要解读的工程（本地路径或远程仓库 URL 均可）
cfr link D:\path\to\your-project
cfr link https://github.com/user/repo.git    # 远程仓库自动 shallow clone

# 2. 四粒度解读（三种输出方式任选）
cfr repo                          # 已配置 LLM：直接生成解读并保存到 code-read-docs/
cfr file src/main.py --no-llm     # 未配置 LLM：输出「提示词包」，粘贴给任意 AI
cfr code src/app.py -s 50 -e 80   # 代码段解读 + 调用链检索
```

### 接入 Trae（消耗 Trae 会员额度）

```bash
cfr serve        # 在链接目录中启动，默认 http://127.0.0.1:8765/sse
```

在 Trae 的 MCP 设置中手动添加：

```json
{
  "mcpServers": {
    "code-fast-read": {
      "url": "http://127.0.0.1:8765/sse"
    }
  }
}
```

之后在 Trae 对话框直接说「帮我解读 xxx.py」「解释 xxx.py 第 50-80 行是谁调用的」即可，AI 会自动调用 `analyze_repo / analyze_module / analyze_file / explain_code` 四个工具获取精准上下文再回答。

### 独立 LLM 模式（可选）

```bash
cfr llm-config --base-url https://api.deepseek.com/v1 --api-key sk-xxx --model deepseek-chat
```

支持任意 OpenAI 兼容接口；也可通过环境变量 `CFR_LLM_BASE_URL / CFR_LLM_API_KEY / CFR_LLM_MODEL` 配置。

## 跨机器使用

### 新电脑快速搭建

```bash
# 1. 安装（接入 Trae 需带 mcp extra；更多语言解析可加 ,langs-all）
pip install "code-fast-read[mcp]"

# 2. 建一个工作目录并链接工程（cfr 从当前目录读取 .code-fast-read.json）
mkdir D:\cfr-work && cd D:\cfr-work
cfr link https://github.com/user/repo.git   # 远程 Git 仓库，自动 shallow clone
cfr link D:\path\to\project                 # 或本地路径（SVN 工程只能用这种）

# 3. 启动 MCP 服务，然后在 Trae 中连接
cfr serve
```

在 Trae 的 MCP 设置中添加 `{"mcpServers": {"code-fast-read": {"url": "http://127.0.0.1:8765/sse"}}}`，配置细节见上文「接入 Trae」。

### 一键升级（已安装的机器）

```bash
cfr upgrade        # 自动：pip 升级 → 停旧 serve → 后台常驻重启新版 → 端口健康检查
```

无需手动杀进程，也不需要保持终端开着（serve 以脱离会话的方式常驻，日志在 `~/.code-fast-read/serve.log`）。开发模式（`pip install -e .`）安装时会自动跳过 pip 升级、只重启服务。

### 链接方式选择

- **链接 Git 仓库（推荐）**：`cfr link <仓库URL>`，任何机器链接同一 URL 即可，代码无需在该机器上
- **随仓库走**：链接本地路径时，若目标位于链接目录之下会自动存为相对路径；把 `.code-fast-read.json` 提交到 Git，新机器 clone 后在仓库目录直接 `cfr serve`，无需再 link
- **SVN / 非 Git 工程**：仅支持本地路径方式，新机器上重新 `cfr link <本地路径>` 一次
- **多人共享同一解析服务**：一台机器 `cfr serve --host 0.0.0.0`，其他机器的 AI 编辑器连 `http://<IP>:8765/sse`

> 提示：stdio 模式（`"command": "cfr-mcp"`）从进程工作目录读取链接文件，Trae 拉起子进程的目录不可控，可能报「未链接工程」；推荐使用上面的 SSE 模式。

## 工作原理

```text
接入层（本地路径 / 远程仓库 clone）
  → 解析索引层（tree-sitter 符号提取 → 符号表 / 调用方检索 / import 依赖图）
  → 上下文组装层（四粒度 packer，带字符预算控制）
  → 输出层（CLI 直答 / 提示词包 / MCP server）
```

## Roadmap

- [ ] 增量索引缓存（大型仓库提速）
- [ ] 跨文件精确调用图（替代阶段一的文本匹配）
- [ ] Mermaid 架构图输出
- [ ] 公网部署模式（token 鉴权 + HTTPS）

## License

MIT
