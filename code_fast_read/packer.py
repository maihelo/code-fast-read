"""四粒度上下文组装器：把代码结构信息打包成 LLM 可读的 Markdown 上下文。"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from .graph import RepoIndex
from .parser import CallExpr, iter_calls, split_args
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


# ---------- 5. 某段代码（深度展开：递归调用链 + 参数数据源锚定） ----------

_MAX_EXPAND_FUNCS = 40     # 展开函数总数上限，防止调用图爆炸
_BODY_LINE_BUDGET = {1: 60, 2: 40}  # 各层函数体行数上限，更深层取 25

# 降噪：内置函数与通用对象方法零信息量，合并为单行不展开
_PY_BUILTINS = frozenset(dir(__import__("builtins")))
_COMMON_METHODS = frozenset({
    "append", "extend", "insert", "pop", "remove", "clear", "add", "update",
    "get", "set", "keys", "values", "items", "join", "split", "splitlines",
    "strip", "lstrip", "rstrip", "replace", "startswith", "endswith", "find",
    "index", "count", "lower", "upper", "format", "encode", "decode", "copy",
    "sort", "reverse", "push", "trim", "slice", "concat", "substring",
})


def _params_of_signature(sig: str, lang: str) -> list[str]:
    """从签名行近似提取形参名列表（去类型注解/默认值，多语言近似）。"""
    if not sig:
        return []
    i1 = sig.find("(")
    if i1 < 0:
        return []
    depth, i2 = 0, -1
    for i in range(i1, len(sig)):
        if sig[i] == "(":
            depth += 1
        elif sig[i] == ")":
            depth -= 1
            if depth == 0:
                i2 = i
                break
    if i2 < 0:
        return []
    out = []
    for p in split_args(sig[i1 + 1:i2]):
        p = p.lstrip("*&").split("=")[0]
        if ":" in p:
            p = p.split(":")[0]
        p = p.strip()
        if " " in p:  # c/java/rust 等 "type name" 取末段；go "name type" 取首段
            p = p.split()[0] if lang == "go" else p.split()[-1]
        if p in ("self", "cls") or not re.fullmatch(r"[A-Za-z_]\w*", p):
            continue
        out.append(p)
    return out


def _trace_var(idx: RepoIndex, caller_file: str, scope_start: int,
               var: str, before_line: int) -> tuple[int, str] | None:
    """在调用者文件 scope_start 行之后、before_line 之前逆序查 var 的最近赋值。"""
    lines = read_text(idx.root / caller_file).splitlines()
    pat = re.compile(
        r"^\s*(?:const\s+|let\s+|var\s+|final\s+|auto\s+)?"
        + re.escape(var) + r"\s*(?::[^=]*)?\s*(?::=|=)(?!=)\s*(.+?)\s*;?$")
    for i in range(min(before_line, len(lines)) - 1, max(scope_start, 1) - 2, -1):
        m = pat.match(lines[i])
        if m:
            return i + 1, m.group(1)
    return None


def _deep_expand(idx: RepoIndex, rel_path: str, start: int, end: int, max_depth: int) -> str:
    """从片段内的调用出发，深度优先递归展开被调函数直到工程外 API。

    每层输出：参数数据链（实参变量回溯到赋值行）、函数体源码（带行号、按层
    限行截断）、内部调用去向；同名多次定义只展开首处并提示，已展开符号去重。
    """
    root = idx.root
    info = idx.by_path.get(rel_path)
    lang = info.language if info else ""
    lines = read_text(root / rel_path).splitlines()
    snippet_text = "\n".join(lines[max(start, 1) - 1:min(end, len(lines))])

    scope_sym = None  # 片段所在函数，用于数据源搜索范围
    if info:
        for s in info.symbols:
            if s.kind in ("function", "method") and s.start <= start <= s.end:
                scope_sym = s
                break

    out = ["", "## 深度调用展开（片段 → 递归至系统/第三方 API 为止）"]
    if max_depth <= 0:
        out.append("（max_depth 为 0，深度展开已关闭）")
        return "\n".join(out)

    visited: set[tuple[str, int]] = set()
    counter = [0]

    def import_hint(caller_file: str, name: str) -> str:
        fi = idx.by_path.get(caller_file)
        if not fi:
            return ""
        for mod in fi.imports:
            if name in mod or name == mod.split(".")[-1]:
                return f"推断来自 import {mod}"
        return ""

    def expand_one(call: CallExpr, caller_file: str, caller_sym, depth: int,
                   is_data: bool = False) -> tuple[str, str | None]:
        """展开一次调用；返回 (文本块, 噪音类别)——噪音类别非空表示可合并省略。"""
        tag = "【数据链】" if is_data else ""
        name = call.name
        call_at = f"{caller_file}:{call.line}"
        method_note = "（方法调用，按名近似匹配）" if "." in call.full_name else ""
        defs = idx.lookup_symbol(name)  # 工程内定义优先于噪音归类
        if not defs:
            if name in _PY_BUILTINS:
                return f"`{call.full_name}(...)`@{call.line}", "内置"
            if name in _COMMON_METHODS:
                return f"`{call.full_name}(...)`@{call.line}", "通用方法"
            hint = import_hint(caller_file, name)
            return (f"- {tag}`{call.full_name}(...)` @ {call_at} → **外部/系统 API**"
                    f"（工程内无定义{('；' + hint) if hint else ''}）{method_note}", None)
        sym = defs[0]
        more = f"（另有 {len(defs) - 1} 处同名定义未展开）" if len(defs) > 1 else ""
        key = (sym.file, sym.start)
        if key in visited:
            return (f"- {tag}`{call.full_name}(...)` @ {call_at} → 已展开，见 `{sym.file}:{sym.start}` {method_note}", None)
        if counter[0] >= _MAX_EXPAND_FUNCS:
            return (f"- {tag}`{call.full_name}(...)` @ {call_at} → 达到展开上限（{_MAX_EXPAND_FUNCS} 个），未继续", None)
        visited.add(key)
        counter[0] += 1
        d_id = f"D{depth}-{counter[0]}"

        block = [f"\n### [{d_id}] `{name}` — {sym.file}:L{sym.start}-L{sym.end}"
                 f" — 被 {call_at} 调用 {more}{method_note}"]

        # 参数绑定：实参回溯数据源（数据链右侧若是调用，一并纳入展开）
        params = _params_of_signature(sym.signature, sym.language)
        binds, extra = [], []
        caller_lang = (idx.by_path.get(caller_file).language
                       if idx.by_path.get(caller_file) else lang)
        for j, arg in enumerate(call.args[:len(params)] or []):
            p = params[j]
            if re.fullmatch(r"[A-Za-z_]\w*", arg or ""):
                hit = _trace_var(idx, caller_file,
                                 caller_sym.start if caller_sym else 1, arg, call.line)
                if hit:
                    ln, rhs = hit
                    binds.append(f"`{p}` ← `{arg}`（{caller_file}:L{ln} `{arg} = {rhs[:80]}`）")
                    rc = iter_calls(rhs, caller_lang)
                    if rc:
                        abs_rc = CallExpr(rc[0].name, rc[0].full_name, rc[0].args, ln)
                        extra.append((abs_rc, True))
                else:
                    binds.append(f"`{p}` ← `{arg}`（调用处上方未检索到赋值：可能来自外层参数/全局）")
            elif arg:
                binds.append(f"`{p}` ← 表达式 `{arg[:60]}`")
        if binds:
            block.append("参数数据链: " + "；".join(binds))

        # 函数体源码（按层限行）
        body_lines = read_text(root / sym.file).splitlines()[sym.start - 1:sym.end]
        body_budget = _BODY_LINE_BUDGET.get(depth, 25)
        if len(body_lines) > body_budget:
            body_lines = body_lines[:body_budget]
            block.append(f"源码（超出 {body_budget} 行已截断）:\n```{sym.language}\n"
                         + "\n".join(f"{sym.start + i:5d} | {l}" for i, l in enumerate(body_lines))
                         + "\n```")
        else:
            block.append("源码:\n```" + sym.language + "\n"
                         + "\n".join(f"{sym.start + i:5d} | {l}" for i, l in enumerate(body_lines))
                         + "\n```")

        # 内部调用：函数体内调用 + 数据链右侧调用
        body_text = "\n".join(body_lines)
        inner = [CallExpr(c.name, c.full_name, c.args, sym.start + c.line - 1)
                 for c in iter_calls(body_text, sym.language)]
        seen_calls: set[tuple[str, int]] = set()
        merged: list[tuple[CallExpr, bool]] = [(c, False) for c in inner] + extra
        block.append("内部调用:")
        any_call = False
        noise: list[str] = []
        noise_summary: dict[str, int] = {}
        for c, is_data in merged:
            ck = (c.name, c.line)
            if ck in seen_calls:
                continue
            seen_calls.add(ck)
            any_call = True
            if depth + 1 <= max_depth:
                txt, nk = expand_one(c, sym.file, sym, depth + 1, is_data)
                if nk:
                    noise.append(txt)
                    noise_summary[nk] = noise_summary.get(nk, 0) + 1
                else:
                    block.append(txt)
            else:
                tag = "【数据链】" if is_data else ""
                block.append(f"- {tag}`{c.full_name}(...)` @ {sym.file}:{c.line} → 达到最大深度 {max_depth}，未继续展开")
        if noise:
            brief = "、".join(noise[:8]) + ("..." if len(noise) > 8 else "")
            kinds = "/".join(f"{k}×{v}" for k, v in noise_summary.items())
            block.append(f"- 内置函数/通用对象方法 {kinds}（不展开）: {brief}")
        if not any_call:
            block[-1] = "内部调用: （未检测到函数调用）"
        return "\n".join(block), None

    sn_calls = [CallExpr(c.name, c.full_name, c.args, start + c.line - 1)
                for c in iter_calls(snippet_text, lang)]
    if not sn_calls:
        out.append("片段内未检测到函数调用。")
        return "\n".join(out)

    out.append(f"片段内共检测到 {len(sn_calls)} 处调用，逐个递归展开：\n")
    noise: list[str] = []
    noise_summary: dict[str, int] = {}
    for c in sn_calls:
        txt, nk = expand_one(c, rel_path, scope_sym, 1)
        if nk:
            noise.append(txt)
            noise_summary[nk] = noise_summary.get(nk, 0) + 1
        else:
            out.append(txt)
    if noise:
        brief = "、".join(noise[:10]) + ("..." if len(noise) > 10 else "")
        kinds = "/".join(f"{k}×{v}" for k, v in noise_summary.items())
        out.append(f"- 内置函数/通用对象方法 {kinds}（不展开）: {brief}")
    return "\n".join(out)


def pack_code_deep(idx: RepoIndex, rel_path: str, start: int, end: int,
                   max_depth: int = 3) -> str:
    """深度版代码段解读上下文：在 pack_code 基础上递归展开调用链。

    以片段内调用为锚点逐层展开被调函数（带函数体与参数数据链），直到
    系统/第三方 API（工程内无定义）或达到 max_depth；总输出仍受预算约束。
    """
    base = pack_code(idx, rel_path, start, end)
    deep = _deep_expand(idx, rel_path, start, end, max_depth)
    return clamp(base + "\n" + deep)
