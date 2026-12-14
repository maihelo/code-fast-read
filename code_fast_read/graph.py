"""仓库级符号索引：符号表 + 调用方检索 + 文件依赖图（阶段一为快速文本匹配版）。"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .parser import FileInfo, Symbol, parse_file
from .sources import iter_code_files, read_text


@dataclass
class CallSite:
    file: str
    line: int
    text: str
    is_definition: bool = False


@dataclass
class RepoIndex:
    root: Path
    files: list[FileInfo] = field(default_factory=list)
    by_path: dict[str, FileInfo] = field(default_factory=dict)
    symbols: dict[str, list[Symbol]] = field(default_factory=lambda: defaultdict(list))
    file_imports: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    importers: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))  # 模块名 -> 引用它的文件

    @classmethod
    def build(cls, root: Path, scope: Path | None = None) -> "RepoIndex":
        """scope=None 时索引整个仓库，否则只索引 scope 所在子树（但符号表仍覆盖全仓）。"""
        idx = cls(root=root)
        targets = iter_code_files(root)
        if scope is not None:
            scope_resolved = scope.resolve()
            targets = [p for p in targets if scope_resolved in p.resolve().parents or p == scope_resolved]
        for p in targets:
            info = parse_file(p, root)
            idx.files.append(info)
            idx.by_path[info.path] = info
            for sym in info.symbols:
                idx.symbols[sym.name].append(sym)
            for mod in info.imports:
                idx.file_imports[info.path].append(mod)
                idx.importers[mod].append(info.path)
        return idx

    # ---------- 查询 ----------

    def lookup_symbol(self, name: str) -> list[Symbol]:
        return self.symbols.get(name, [])

    def find_callers(self, name: str, max_sites: int = 40) -> list[CallSite]:
        """在仓库中检索 name(...) 的调用位置（排除定义行）。"""
        defs = {(s.file, s.start) for s in self.lookup_symbol(name)}
        pat = re.compile(r"\b" + re.escape(name) + r"\s*\(")
        sites: list[CallSite] = []
        for info in self.files:
            text = read_text(self.root / info.path)
            for i, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                if not pat.search(line) or stripped.startswith(("#", "//", "*", "/*")):
                    continue
                is_def = (info.path, i) in defs
                # 同文件中定义行本身跳过
                if is_def and any(s.file == info.path and s.start <= i <= s.end for s in self.lookup_symbol(name)):
                    if stripped.rstrip().endswith((")", ";")) and "(" in stripped and "=" not in stripped.split("(")[0]:
                        continue
                if not is_def and stripped.endswith(("{",)) and "=" not in stripped:
                    # 疑似函数定义（无返回类型的语言）
                    pass
                sites.append(CallSite(file=info.path, line=i, text=stripped[:160], is_definition=is_def))
                if len(sites) >= max_sites:
                    return sites
        return sites

    def find_importers_of_file(self, rel_path: str, max_items: int = 20) -> list[str]:
        """找出 import 了目标文件（按模块名近似匹配）的文件。"""
        stem = Path(rel_path).stem
        pkg = rel_path.replace("\\", "/").rsplit(".", 1)[0].replace("/", ".")
        hit: list[str] = []
        for mod, fs in self.importers.items():
            if stem in mod or pkg.endswith(mod) or mod.endswith(pkg):
                hit.extend(fs)
        out: list[str] = []
        for f in hit:
            if f != rel_path and f not in out:
                out.append(f)
            if len(out) >= max_items:
                break
        return out

    def dependency_summary(self, max_items: int = 30) -> str:
        lines = []
        count = 0
        for path, mods in sorted(self.file_imports.items()):
            if not mods:
                continue
            lines.append(f"- {path} -> {', '.join(mods[:8])}")
            count += 1
            if count >= max_items:
                lines.append(f"- ...（共 {len(self.file_imports)} 个文件存在 import 依赖，已截断）")
                break
        return "\n".join(lines) if lines else "（未检测到 import 依赖）"
