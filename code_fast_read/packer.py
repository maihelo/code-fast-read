"""四粒度上下文组装器：把代码结构信息打包成 LLM 可读的 Markdown 上下文。"""
from __future__ import annotations

import fnmatch
from pathlib import Path

from .graph import RepoIndex
from .sources import read_text

DEFAULT_BUDGET = 24000  # 字符预算


def clamp(text: str, budget: int = DEFAULT_BUDGET) -> str:
    if len(text) <= budget:
        return text
    head = text[: int(budget * 0.85)]
    return head + "\n\n[... 内容超出预算，已截断。可缩小解读范围获得更完整的分析 ...]"


def _dir_tree(root: Path, rel_dir: str = "", max_depth: int = 3) -> str:
    base = root / rel_dir if rel_dir else root
    lines: list[str] = []
    dirs = sorted([d for d in base.rglob("*") if d.is_dir()])
    skipped = {"__pycache__", "node_modules", ".git", "venv", ".venv", "dist", "build", "target", ".idea", ".vscode"}

    def walk(d: Path, prefix: str, depth: int):
        if depth > max_depth:
            return
        children = sorted([c for c in d.iterdir() if c.name not in skipped],
                          key=lambda c: (c.is_file(), c.name))
        for c in children:
            if c.is_dir():
                lines.append(f"{prefix}{c.name}/")
                walk(c, prefix + "  ", depth + 1)
            else:
                lines.append(f"{prefix}{c.name}")

    lines.append(f"{rel_dir or '.'}/")
    walk(base, "  ", 1)
    return "\n".join(lines[:120])


# ---------- 1. 整个工程 ----------

def pack_repo(idx: RepoIndex) -> str:
    root = idx.root
    tree = _dir_tree(root)
    per_dir: dict[str, int] = {}
    for info in idx.files:
        top = info.path.split("/")[0]
        per_dir[top] = per_dir.get(top, 0) + 1

    readme = ""
    for pat in ("README.md", "readme.md", "README*"):
        hits = list(root.glob(pat))
        if hits:
            readme = clamp(read_text(hits[0]), 3000)
            break

    lang_stat: dict[str, int] = {}
    for info in idx.files:
        lang_stat[info.language] = lang_stat.get(info.language, 0) + 1

    key_symbols = []
    for name, syms in sorted(idx.symbols.items(), key=lambda kv: -len(kv[1])):
        if len(syms) >= 2 and len(key_symbols) < 15:
            key_symbols.append(f"- {name}（定义于 {len(syms)} 处，如 {syms[0].file}:{syms[0].start}）")

    parts = [
        "## 目录结构",
        f"```text\n{tree}\n```",
        "\n## 顶层目录的源码文件数",
        *[f"- {d}: {n} 个文件" for d, n in sorted(per_dir.items(), key=lambda kv: -kv[1])],
        "\n## 语言构成",
        *[f"- {lang}: {n} 个文件" for lang, n in sorted(lang_stat.items(), key=lambda kv: -kv[1])],
        "\n## 文件间 import 依赖（节选）",
        idx.dependency_summary(),
    ]
    if key_symbols:
        parts += ["\n## 被多处引用的符号（可能是核心逻辑）", *key_symbols]
    if readme:
        parts += ["\n## README（节选）", readme]
    return clamp("\n".join(parts))


# ---------- 2. 文件夹 / 模块 ----------

def pack_module(idx: RepoIndex, rel_dir: str) -> str:
    scope_files = [i for i in idx.files if i.path.startswith(rel_dir)]
    if not scope_files:
        return f"（目录 {rel_dir} 下未发现源码文件）"

    tree = _dir_tree(idx.root, rel_dir)
    parts = [f"## {rel_dir}/ 的目录结构", f"```text\n{tree}\n```", "\n## 各文件职责线索"]

    for info in sorted(scope_files, key=lambda i: i.path):
        head = f"\n### {info.path}（{info.language}，{info.line_count} 行）"
        parts.append(head)
        if info.imports:
            parts.append(f"- 依赖: {', '.join(info.imports[:10])}")
        if info.symbols:
            for s in info.symbols[:20]:
                tag = {"function": "函数", "method": "方法", "class": "类", "interface": "接口"}.get(s.kind, s.kind)
                parts.append(f"- {tag} `{s.name}` L{s.start}-{s.end}: `{s.signature}`")
        else:
            first = read_text(idx.root / info.path)
            brief = first.splitlines()[:5]
            parts.append("- 无符号定义，文件开头: " + " / ".join(x.strip() for x in brief)[:200])

    outside = [i.path for i in idx.files if not i.path.startswith(rel_dir)]
    parts.append("\n## 模块外的其余源码文件（用于判断该模块在整个工程中的位置）")
    parts.append(", ".join(sorted(outside)[:60]) or "（无）")
    return clamp("\n".join(parts))


# ---------- 3. 单个文件 ----------

def pack_file(idx: RepoIndex, rel_path: str) -> str:
    info = idx.by_path.get(rel_path)
    if info is None:
        return f"（未找到文件 {rel_path} 或不是受支持的源码类型）"

    source = read_text(idx.root / rel_path)
    importers = idx.find_importers_of_file(rel_path)

    parts = [
        f"## 文件基本信息（{info.language}，{info.line_count} 行）",
        f"- 路径: {info.path}",
        f"- 依赖的外部模块: {', '.join(info.imports[:15]) or '（无）'}",
        f"- 被以下文件 import/引用（近似匹配）: {', '.join(importers[:10]) or '（未检测到）'}",
        "\n## 该文件定义的全部符号（类/函数/方法）",
    ]
    if info.symbols:
        for s in info.symbols:
            tag = {"function": "函数", "method": "方法", "class": "类", "interface": "接口"}.get(s.kind, s.kind)
            parts.append(f"- {tag} `{s.name}` L{s.start}-{s.end}: `{s.signature}`")
    else:
        parts.append("- （未解析出符号，可能是脚本或配置类代码）")

    parts += ["\n## 文件完整源码（带行号）", "```"]
    for i, line in enumerate(source.splitlines(), 1):
        parts.append(f"{i:5d} | {line}")
    parts.append("```")
    return clamp("\n".join(parts))


# ---------- 4. 某段代码 ----------

def pack_code(idx: RepoIndex, rel_path: str, start: int, end: int) -> str:
    info = idx.by_path.get(rel_path)
    source = read_text(idx.root / rel_path)
    lines = source.splitlines()
    end = min(end, len(lines)) if lines else end

    snippet_lines = [f"{i:5d} | {lines[i - 1]}" for i in range(max(start, 1), min(end, len(lines)) + 1)]
    snippet_text = "\n".join(lines[max(start, 1) - 1: min(end, len(lines))])

    # 片段所属/涉及的符号
    involved = []
    if info:
        for s in info.symbols:
            if s.start <= start <= s.end or s.start <= end <= s.end:
                involved.append(s)
            elif any(fnmatch.fnmatch(line, f"*{s.name}*") for line in lines[max(start, 1) - 1: min(end, len(lines))]):
                involved.append(s)

    caller_blocks = []
    seen_names = set()
    for s in involved:
        if s.name in seen_names:
            continue
        seen_names.add(s.name)
        sites = idx.find_callers(s.name)
        if sites:
            caller_blocks.append(f"\n### 符号 `{s.name}` 在仓库中的调用位置")
            for c in sites[:15]:
                mark = "（定义处）" if c.is_definition else ""
                caller_blocks.append(f"- `{c.file}:{c.line}`{mark}: `{c.text}`")
        else:
            caller_blocks.append(f"\n### 符号 `{s.name}`：未在仓库其他位置检索到调用（可能未被调用或为外部入口）")

    importers = idx.find_importers_of_file(rel_path)

    parts = [
        f"## 目标文件 {rel_path}（{info.language if info else '未知'}）",
        f"- 被引用方（近似）: {', '.join(importers[:10]) or '（未检测到）'}",
        f"\n## 所选代码片段（L{start}-L{end}，带行号）",
        "```",
        *snippet_lines,
        "```",
        "\n## 片段所在/涉及的符号",
    ]
    if involved:
        for s in involved:
            tag = {"function": "函数", "method": "方法", "class": "类", "interface": "接口"}.get(s.kind, s.kind)
            parts.append(f"- {tag} `{s.name}` L{s.start}-{s.end}: `{s.signature}`")
    else:
        parts.append("- （片段不在任何已解析符号内部）")

    parts += ["\n## 调用链检索结果", *caller_blocks]
    parts += [
        "\n## 所在文件的全部符号一览",
        *[f"- {s.kind} `{s.name}` L{s.start}-{s.end}: `{s.signature}`" for s in (info.symbols[:30] if info else [])],
    ]
    return clamp("\n".join(parts))
