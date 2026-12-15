"""基于 tree-sitter 的多语言符号解析（函数/类/方法提取 + import 依赖收集）。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

EXT_LANG = {
    ".py": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "tsx",
    ".java": "java",
    ".go": "go",
    ".c": "c", ".h": "c",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
    ".cs": "c_sharp", ".rs": "rust", ".rb": "ruby", ".php": "php",
    ".kt": "kotlin", ".swift": "swift", ".scala": "scala",
}

# 各语言的（节点类型 -> 符号种类）映射
NODE_KINDS = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "javascript": {
        "function_declaration": "function", "method_definition": "method",
        "class_declaration": "class",
    },
    "typescript": {
        "function_declaration": "function", "method_definition": "method",
        "class_declaration": "class", "interface_declaration": "interface",
    },
    "tsx": {
        "function_declaration": "function", "method_definition": "method",
        "class_declaration": "class", "interface_declaration": "interface",
    },
    "java": {
        "method_declaration": "method", "class_declaration": "class",
        "interface_declaration": "interface",
    },
    "go": {"function_declaration": "function", "method_declaration": "method"},
    "c": {"function_definition": "function"},
    "cpp": {
        "function_definition": "function", "class_specifier": "class",
        "struct_specifier": "class",
    },
    "c_sharp": {
        "method_declaration": "method", "class_declaration": "class",
        "interface_declaration": "interface",
    },
    "rust": {"function_item": "function", "struct_item": "class"},
    "ruby": {"method": "method", "class": "class"},
    "php": {
        "method_declaration": "method", "function_definition": "function",
        "class_declaration": "class",
    },
    "kotlin": {"function_declaration": "function", "class_declaration": "class"},
    "swift": {"function_declaration": "function", "class_declaration": "class"},
    "scala": {"function_definition": "function", "class_definition": "class"},
}

NAME_NODE_TYPES = {
    "identifier", "property_identifier", "name", "field_identifier",
    "type_identifier", "constant", "word", "method",
}

_IMPORT_PATTERNS = {
    "python": re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.,\s]+?))\s*(?:#.*)?$"),
    "javascript": re.compile(r"""^\s*(?:import\s.+?\sfrom\s+['"]([^'"]+)['"]|import\s*\(\s*['"]([^'"]+)['"]\s*\)|const\s.+?=\s*require\(\s*['"]([^'"]+)['"]\s*\))"""),
    "typescript": re.compile(r"""^\s*(?:import\s.+?\sfrom\s+['"]([^'"]+)['"]|import\s*\(\s*['"]([^'"]+)['"]\s*\))"""),
    "tsx": re.compile(r"""^\s*import\s.+?\sfrom\s+['"]([^'"]+)['"]"""),
    "java": re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;"),
    "go": re.compile(r'^\s*(?:(?:_\s+)?[\w.]+\s+)?"([\w/.\-]+)"'),
    "c": re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]'),
    "cpp": re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]'),
    "rust": re.compile(r"^\s*use\s+([\w:]+)"),
    "ruby": re.compile(r"^\s*(?:require(?:_relative)?\s+['\"]([^'\"]+)['\"]|require\s+([\w:]+))"),
    "php": re.compile(r"^\s*use\s+([\w\\]+)\s*;"),
    "kotlin": re.compile(r"^\s*import\s+([\w.]+)"),
    "swift": re.compile(r"^\s*import\s+(\w+)"),
    "scala": re.compile(r"^\s*import\s+([\w.]+)"),
    "c_sharp": re.compile(r"^\s*using\s+([\w.]+)\s*;"),
}


@dataclass
class Symbol:
    kind: str          # function / method / class / interface
    name: str
    start: int         # 1-based 起始行
    end: int           # 1-based 结束行
    signature: str = ""
    file: str = ""     # 相对仓库根的路径
    language: str = ""


@dataclass
class FileInfo:
    path: str
    language: str
    line_count: int = 0
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)


# 各语言官方 PyPI 包（编译好的语法，离线可用）：语言名 -> (模块名, 函数名)
LANG_PKGS = {
    "python": ("tree_sitter_python", "language"),
    "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "java": ("tree_sitter_java", "language"),
    "go": ("tree_sitter_go", "language"),
    "c": ("tree_sitter_c", "language"),
    "cpp": ("tree_sitter_cpp", "language"),
    "c_sharp": ("tree_sitter_c_sharp", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "ruby": ("tree_sitter_ruby", "language"),
    "php": ("tree_sitter_php", "language_php"),
    "kotlin": ("tree_sitter_kotlin", "language"),
    "swift": ("tree_sitter_swift", "language"),
    "scala": ("tree_sitter_scala", "language"),
}

_PARSER_CACHE: dict = {}


def _get_parser(lang: str):
    """优先使用官方语言 wheel（离线），失败时回退 tree_sitter_language_pack。"""
    if lang in _PARSER_CACHE:
        return _PARSER_CACHE[lang]
    parser = None
    try:
        from importlib import import_module

        from tree_sitter import Language, Parser

        spec = LANG_PKGS.get(lang)
        if spec:
            mod_name, fn_name = spec
            mod = import_module(mod_name)
            parser = Parser(Language(getattr(mod, fn_name)()))
    except Exception:
        parser = None
    if parser is None:
        try:
            from tree_sitter_language_pack import get_parser

            parser = get_parser(lang)
        except Exception:
            parser = None
    _PARSER_CACHE[lang] = parser
    return parser


def lang_of(path: Path) -> str | None:
    return EXT_LANG.get(path.suffix.lower())


# ---------- 调用表达式提取（供深度调用链展开使用） ----------

_CALL_NODE_TYPES = {"call", "call_expression", "method_invocation"}
# 推导式/lambda 子树里的普通标识符不属于 callee 标识路径
_NON_CALLEE_CONTAINERS = _CALL_NODE_TYPES | {
    "generator_expression", "list_comprehension", "set_comprehension",
    "dict_comprehension", "comprehension", "lambda",
}
_KEYWORD_CALLS = {
    "if", "for", "while", "switch", "return", "catch", "elif", "else", "do",
    "def", "class", "fn", "func", "function", "match", "with", "try", "print",
}


@dataclass
class CallExpr:
    """一次函数调用：被调名（最后一段标识符）、实参文本列表、所在行（1-based）。"""
    name: str        # 最后一段标识符，如 db.query(...) -> query
    full_name: str   # 调用书写原文首段，如 db.query
    args: list[str]  # 顶层逗号分割的实参文本（字符串感知）
    line: int        # 1-based 行号


def split_args(text: str) -> list[str]:
    """按顶层逗号分割参数文本：括号深度感知、跳过字符串字面量。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_str: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if ch == in_str:
                in_str = None
        elif ch in "\"'`":
            in_str = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _iter_calls_regex(text: str) -> list[CallExpr]:
    """解析器不可用时的逐行正则兜底（精度低，仅保证可用）。"""
    out: list[CallExpr] = []
    pat = re.compile(r"([A-Za-z_][\w.]*)\s*\(([^()]*)\)")
    for i, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith(("#", "//", "*", "/*")):
            continue
        for m in pat.finditer(line):
            nm = m.group(1).split(".")[-1]
            if nm in _KEYWORD_CALLS:
                continue
            out.append(CallExpr(name=nm, full_name=m.group(1),
                                args=split_args(m.group(2)), line=i))
    return out


def iter_calls(text: str, lang: str) -> list[CallExpr]:
    """提取一段代码文本中的全部函数调用（含嵌套调用）。

    通过 tree-sitter 遍历各语言的调用节点（call / call_expression /
    method_invocation），被调名取 callee 子树中最后一个标识符（正确处理
    a.b.c(...) 形式）；解析器不可用时回退到逐行正则近似。
    """
    parser = _get_parser(lang) if lang else None
    if parser is None or lang not in NODE_KINDS:
        return _iter_calls_regex(text)

    tree = parser.parse(text.encode("utf-8"))
    out: list[CallExpr] = []

    def callee_name(node) -> str:
        parts: list[str] = []

        def collect(n):
            if n.type in _NON_CALLEE_CONTAINERS:
                return  # 嵌套调用与推导式不属于 callee 标识路径
            if n.type in NAME_NODE_TYPES:
                parts.append(n.text.decode("utf-8", "replace"))
            for c in n.children:
                collect(c)

        for c in node.children:
            if "argument" in c.type:
                continue
            collect(c)
        return ".".join(parts) if parts else ""

    def walk(node):
        if node.type in _CALL_NODE_TYPES:
            nm = callee_name(node)
            args_node = next((c for c in node.children if "argument" in c.type), None)
            args: list[str] = []
            if args_node is not None:
                t = args_node.text.decode("utf-8", "replace")
                inner = t[1:-1] if t[:1] in "([{" and t[-1:] in ")]}" else t
                args = split_args(inner)
            if nm and nm not in _KEYWORD_CALLS:
                out.append(CallExpr(name=nm.split(".")[-1], full_name=nm,
                                    args=args, line=node.start_point[0] + 1))
        for c in node.children:
            walk(c)

    walk(tree.root_node)
    out.sort(key=lambda c: c.line)
    return out


def _node_name(node) -> str:
    for child in node.children:
        if child.type in NAME_NODE_TYPES:
            return child.text.decode("utf-8", "replace")
    # 委托到更深层找一次
    for child in node.children:
        name = _node_name(child)
        if name:
            return name
    return ""


def _signature_of(node_text: str, max_len: int = 120) -> str:
    first = node_text.splitlines()[0] if node_text else ""
    first = first.strip()
    if len(first) < max_len and first.endswith(("{", ":")):
        second = node_text.splitlines()
        if len(second) > 1 and not first.rstrip("{: "):
            first = second[0].strip()
    return first[:max_len]


def parse_file(path: Path, root: Path) -> FileInfo:
    lang = lang_of(path)
    rel = str(path.relative_to(root)).replace("\\", "/")
    info = FileInfo(path=rel, language=lang or "unknown")
    source = path.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines()
    info.line_count = len(lines)

    if lang in _IMPORT_PATTERNS:
        pat = _IMPORT_PATTERNS[lang]
        for line in lines:
            m = pat.match(line)
            if m:
                mod = next((g for g in m.groups() if g), None)
                if mod:
                    info.imports.append(mod.strip())

    parser = _get_parser(lang) if lang else None
    if parser is None or lang not in NODE_KINDS:
        return info

    tree = parser.parse(source.encode("utf-8"))
    kinds = NODE_KINDS[lang]

    def walk(node):
        kind = kinds.get(node.type)
        if kind:
            name = _node_name(node)
            if name:
                sig = _signature_of(node.text.decode("utf-8", "replace"))
                info.symbols.append(Symbol(
                    kind=kind, name=name,
                    start=node.start_point[0] + 1, end=node.end_point[0] + 1,
                    signature=sig, file=rel, language=lang,
                ))
        for child in node.children:
            walk(child)

    walk(tree.root_node)
    return info
