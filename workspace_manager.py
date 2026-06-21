#!/usr/bin/env python3
"""
workspace_manager.py — 智能代码提取与工作区编排器
===================================================

从流水线产出的 Markdown 文本中精准提取所有代码块，按语言类型与
上下文注释自动推断文件名，落盘到隔离的 project_ 目录中。

职责:
  - 正则提取 ```language ... ``` 围栏代码块
  - 从代码块前的注释 / 文档标题中推断文件名
  - 生成 project_<timestamp>/ 隔离目录
  - 去重 & 安全写入（禁止路径穿越）
  - 产出 file_manifest.json 清单

用法:
  # 独立使用——从单个 Markdown 文件提取
  python workspace_manager.py --input report.md

  # 从整个流水线输出目录批量提取
  python workspace_manager.py --pipeline-dir outputs/pipeline_run_20260101_120000

  # 自定义输出根目录
  python workspace_manager.py --input report.md --workspace-root ./my_projects

  # 在 pipeline.py 中作为函数调用
  from workspace_manager import extract_and_materialize
  extract_and_materialize(text=ray_code, workspace_root=run_dir)

代码块文件名推断策略（按优先级）:
  1. 代码块前一行有 ``# filename: xxx.py`` 或 ``// file: xxx.js``
  2. 代码块前有 Markdown 标题 ``## module_name.py``
  3. 代码块前一行以 ``#`` 开头——取第一个注释词 + 语言扩展名
  4. 根据语言类型自动生成: ``module_001.py``, ``schema_001.json`` 等
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import textwrap
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

# 语言 → 文件扩展名映射
LANG_EXT_MAP: Dict[str, str] = {
    "python":       ".py",
    "py":           ".py",
    "javascript":   ".js",
    "js":           ".js",
    "typescript":   ".ts",
    "ts":           ".ts",
    "rust":         ".rs",
    "rs":           ".rs",
    "go":           ".go",
    "golang":       ".go",
    "java":         ".java",
    "kotlin":       ".kt",
    "kt":           ".kt",
    "c":            ".c",
    "cpp":          ".cpp",
    "c++":          ".cpp",
    "csharp":       ".cs",
    "c#":           ".cs",
    "cs":           ".cs",
    "ruby":         ".rb",
    "rb":           ".rb",
    "php":          ".php",
    "swift":        ".swift",
    "scala":        ".scala",
    "lua":          ".lua",
    "r":            ".r",
    "sql":          ".sql",
    "sh":           ".sh",
    "bash":         ".sh",
    "shell":        ".sh",
    "zsh":          ".sh",
    "powershell":   ".ps1",
    "ps1":          ".ps1",
    "html":         ".html",
    "css":          ".css",
    "scss":         ".scss",
    "sass":         ".sass",
    "less":         ".less",
    "json":         ".json",
    "yaml":         ".yaml",
    "yml":          ".yml",
    "toml":         ".toml",
    "ini":          ".ini",
    "cfg":          ".cfg",
    "xml":          ".xml",
    "markdown":     ".md",
    "md":           ".md",
    "dockerfile":   ".dockerfile",
    "docker":       ".dockerfile",
    "makefile":     ".mk",
    "cmake":        ".cmake",
    "nginx":        ".conf",
    "apache":       ".conf",
    "graphql":      ".graphql",
    "gql":          ".graphql",
    "proto":        ".proto",
    "protobuf":     ".proto",
    "terraform":    ".tf",
    "hcl":          ".tf",
    "tf":           ".tf",
    "env":          ".env",
    "dotenv":       ".env",
    "text":         ".txt",
    "txt":          ".txt",
    "plaintext":    ".txt",
    "diff":         ".diff",
    "patch":        ".patch",
    "ignore":       "",          # .gitignore / .dockerignore 等特殊处理
    "gitignore":    ".gitignore",
}


@dataclass
class CodeBlock:
    """从 Markdown 中提取的单个代码块"""
    language: str                      # 代码块标注的语言（小写）
    content: str                       # 代码内容（不含围栏标记）
    inferred_filename: str             # 推断的文件名
    filename_source: str               # 文件名来源: "explicit_tag"|"markdown_header"|"comment"|"auto_generated"
    line_start: int                    # 在原文中的起始行号
    context_before: str = ""           # 代码块前 3 行上下文（用于推断）


@dataclass
class ExtractionResult:
    """一次提取操作的完整结果"""
    source: str                             # 来源描述
    workspace_dir: Path                     # 工作区路径
    total_blocks_found: int
    total_files_written: int
    files: List[Path] = field(default_factory=list)
    manifest_path: Optional[Path] = None
    errors: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 文件名推断引擎
# ---------------------------------------------------------------------------

# 模式 1: 显式文件名标签
#   # filename: order_manager.py
#   // file: order_manager.py
#   -- name: order_manager.py
#   /* path: src/order_manager.py */
FILE_TAG_PATTERNS: List[re.Pattern] = [
    re.compile(r"^\s*#\s*filename\s*:\s*(?P<name>\S+)", re.IGNORECASE),
    re.compile(r"^\s*//\s*file\s*:\s*(?P<name>\S+)", re.IGNORECASE),
    re.compile(r"^\s*--\s*name\s*:\s*(?P<name>\S+)", re.IGNORECASE),
    re.compile(r"^\s*/\*\s*path\s*:\s*(?P<name>\S+)\s*\*/", re.IGNORECASE),
    re.compile(r"^\s*<!--\s*file\s*:\s*(?P<name>\S+)\s*-->", re.IGNORECASE),
    re.compile(r"^\s*\"\"\"\s*filename\s*:\s*(?P<name>\S+)\s*\"\"\"", re.IGNORECASE),
]

# 模式 2: Markdown 标题行中的文件名
#   ### order_manager.py
#   ## src/services/order_manager.py
MD_HEADER_FILE_PATTERN = re.compile(
    r"^#{1,4}\s+`?(?P<name>[\w\-_/]+\.(?:py|js|ts|rs|go|java|kt|cpp|c|h|cs|rb|php|swift|scala|lua|r|sql|sh|ps1|html|css|scss|less|json|yaml|yml|toml|ini|cfg|xml|md|tf|proto|graphql|env|diff|patch))`?\s*$",
    re.IGNORECASE,
)

# 模式 3: 行注释中的模块名
#   # OrderManager — core domain entity
#   // UserService handles authentication
COMMENT_MODULE_PATTERNS: List[re.Pattern] = [
    # Python: # ModuleName — description
    re.compile(r"^\s*#\s+(?P<name>[A-Z][a-z]+(?:_[A-Z][a-z]+)*)\b"),
    # Python: # class ModuleName
    re.compile(r"^\s*#\s*class\s+(?P<name>[A-Z][a-zA-Z0-9_]+)"),
    # JS/TS: // ModuleName.js — description
    re.compile(r"^\s*//\s+(?P<name>[A-Z][a-zA-Z0-9_]+\.[a-z]{2,4})\b"),
    # Generic: // file: name.ext
    re.compile(r"^\s*//\s*(?P<name>[a-zA-Z_][\w]*\.[a-z]{2,4})\b"),
]

# 模式 4: Python __init__.py / conftest.py / fixtures 等常见特殊文件名
SPECIAL_FILE_NAMES = {
    "python": ["__init__.py", "conftest.py", "fixtures.py", "settings.py", "config.py"],
    "javascript": ["index.js", "main.js"],
    "typescript": ["index.ts", "main.ts"],
}


def _normalise_language(lang: str) -> str:
    """将代码块语言标签标准化为小写 key"""
    if not lang:
        return "text"
    lang = lang.strip().lower()
    # 处理带额外信息的标签如 "python title=hello"
    lang = lang.split()[0]
    # 处理 "py3" / "python3" → "python"
    lang = re.sub(r"3$", "", lang)
    return lang


def _get_extension(lang: str) -> str:
    """根据语言获取文件扩展名"""
    lang = _normalise_language(lang)
    if lang in LANG_EXT_MAP:
        return LANG_EXT_MAP[lang]
    # 未知语言 → 尝试作为扩展名
    if lang.startswith("."):
        return lang
    return f".{lang}"


def _infer_filename(
    code: str,
    language: str,
    context_lines: List[str],
    block_index: int,
) -> Tuple[str, str]:
    """从上下文和代码内容中推断文件名。

    Returns:
        (filename, source_tag)
        source_tag ∈ {"explicit_tag", "markdown_header", "comment", "auto_generated"}
    """
    ext = _get_extension(language)
    norm_lang = _normalise_language(language)

    # ── 策略 1: 在上下文行中查找显式文件名标签 ──────────
    for line in context_lines:
        for pattern in FILE_TAG_PATTERNS:
            m = pattern.match(line.strip())
            if m:
                name = m.group("name").strip()
                # 防御路径穿越
                name = _sanitise_filename(name)
                return (name, "explicit_tag")

    # ── 策略 1b: 在代码前几行中查找显式标签 ─────────────
    for line in code.split("\n")[:5]:
        for pattern in FILE_TAG_PATTERNS:
            m = pattern.match(line.strip())
            if m:
                name = m.group("name").strip()
                name = _sanitise_filename(name)
                return (name, "explicit_tag")

    # ── 策略 2: Markdown 标题中的文件名 ──────────────────
    for line in context_lines:
        m = MD_HEADER_FILE_PATTERN.match(line.strip())
        if m:
            name = m.group("name").strip()
            name = _sanitise_filename(name)
            return (name, "markdown_header")

    # ── 策略 3: 代码注释中的模块名 ───────────────────────
    for line in code.split("\n")[:10]:
        stripped = line.strip()
        for pattern in COMMENT_MODULE_PATTERNS:
            m = pattern.match(stripped)
            if m:
                name = m.group("name").strip()
                # 确认为合理文件名格式
                if re.match(r"^[\w\-_/]+\.[a-z]{2,6}$", name, re.IGNORECASE):
                    name = _sanitise_filename(name)
                    return (name, "comment")
                # 类名 → snake_case 文件名
                if re.match(r"^[A-Z][a-zA-Z0-9_]+$", name):
                    snake = _pascal_to_snake(name)
                    return (f"{snake}{ext}", "comment")

    # ── 策略 4: Python class/def 推断 ────────────────────
    if norm_lang == "python":
        class_match = re.search(r"^class\s+(\w+)", code, re.MULTILINE)
        if class_match:
            snake = _pascal_to_snake(class_match.group(1))
            # 检查是否是 _test / test_ 文件
            if snake.endswith("_test") or snake.startswith("test_"):
                return (f"test_{snake.replace('test_', '').replace('_test', '')}.py", "comment")
            return (f"{snake}.py", "comment")

    # ── 策略 5: Python __init__.py 检测 ──────────────────
    if norm_lang == "python":
        stripped_code = code.strip()
        # __init__.py 通常很短，包含 import 和 __all__
        if stripped_code.startswith("from ") or stripped_code.startswith("import "):
            if len(stripped_code.split("\n")) < 20 and "__all__" in stripped_code[:500]:
                return ("__init__.py", "auto_generated")

    # ── 策略 6: 按语言自动生成 ───────────────────────────
    prefix_map = {
        "python": "module",
        "javascript": "script",
        "typescript": "module",
        "rust": "module",
        "go": "pkg",
        "java": "Class",
        "sql": "query",
        "json": "schema",
        "yaml": "config",
        "yml": "config",
        "sh": "script",
        "bash": "script",
        "html": "template",
        "css": "style",
        "dockerfile": "Dockerfile",
    }
    prefix = prefix_map.get(norm_lang, "file")
    return (f"{prefix}_{block_index + 1:03d}{ext}", "auto_generated")


def _pascal_to_snake(name: str) -> str:
    """PascalCase → snake_case"""
    result = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    result = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", result)
    return result.lower()


def _sanitise_filename(name: str) -> str:
    """防御路径穿越和非法字符"""
    # 分离路径部分
    name = name.replace("\\", "/")
    parts = name.split("/")
    sanitised_parts = []
    for part in parts:
        # 移除非法字符
        part = re.sub(r"[<>:\"|?*\x00-\x1f]", "_", part)
        # 移除首尾空格和点
        part = part.strip(". ")
        if part:
            sanitised_parts.append(part)
    return "/".join(sanitised_parts) if sanitised_parts else "unnamed"


# ---------------------------------------------------------------------------
# 代码块提取引擎
# ---------------------------------------------------------------------------

# 匹配 Markdown 围栏代码块
# 支持:
#   ```python
#   ```py
#   ```python title="hello.py"
#   ```{.python .numberLines}
#   ~~~rust
#   ~~~{.bash}
FENCE_PATTERN = re.compile(
    r"""^
    (?P<fence>`{3,}|~{3,})      # 围栏标记 ``` 或 ~~~
    \s*
    (?P<language>[^\s\]}]*?)     # 语言标签（可能包含 . 前缀和额外属性）
    (?:\s.*?)?                   # 额外属性（如 title="xxx" 或 {.numberLines}）
    [\t ]*$
    (?P<code>.*?)                # 代码体（非贪婪）
    (?P=fence)                   # 匹配同类型的闭合围栏
    """,
    re.DOTALL | re.MULTILINE | re.VERBOSE,
)


def extract_code_blocks(
    text: str,
    source_label: str = "unknown",
    min_code_lines: int = 1,
) -> List[CodeBlock]:
    """从 Markdown 文本中提取所有代码块。

    Args:
        text: 输入文本（通常是 LLM 的完整回复）
        source_label: 来源标签（用于日志和清单）
        min_code_lines: 最小代码行数阈值（过滤太短的块）

    Returns:
        CodeBlock 列表，按原文出现顺序排列
    """
    blocks: List[CodeBlock] = []
    lines = text.split("\n")

    for match in FENCE_PATTERN.finditer(text):
        language = match.group("language") or "text"
        # 清理语言标签中可能的 .前缀 和 额外花括号内容
        lang_clean = _normalise_language(language)
        code = match.group("code")

        # 跳过空块或太短的块
        code_lines = [l for l in code.split("\n") if l.strip()]
        if len(code_lines) < min_code_lines:
            continue

        # 计算行号位置
        pos_before_fence = text[: match.start()]
        line_start = pos_before_fence.count("\n") + 1

        # 提取上下文行（代码块前 3 行）
        context_start = max(0, line_start - 4)
        context_end = max(0, line_start - 1)
        context_lines = lines[context_start:context_end]

        # 推断文件名
        filename, source = _infer_filename(
            code, lang_clean, context_lines, len(blocks)
        )

        blocks.append(CodeBlock(
            language=lang_clean,
            content=code,
            inferred_filename=filename,
            filename_source=source,
            line_start=line_start,
            context_before="\n".join(context_lines[-3:]),
        ))

    return blocks


# ---------------------------------------------------------------------------
# 工作区创建与文件落盘
# ---------------------------------------------------------------------------

def create_workspace(
    workspace_root: Optional[Path] = None,
    project_name: Optional[str] = None,
) -> Path:
    """创建隔离的工作区目录。

    Args:
        workspace_root: 工作区根目录，默认为当前工作目录
        project_name: 项目名称，默认自动生成 project_<timestamp>

    Returns:
        创建的工作区绝对路径
    """
    if workspace_root is None:
        workspace_root = Path.cwd()
    workspace_root = workspace_root.resolve()
    workspace_root.mkdir(parents=True, exist_ok=True)

    if project_name is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        project_name = f"project_{timestamp}"

    ws_dir = workspace_root / project_name
    ws_dir.mkdir(parents=True, exist_ok=True)
    return ws_dir


def resolve_filename(
    desired_name: str,
    workspace_dir: Path,
    existing_names: set,
    counter: List[int],
) -> Tuple[Path, str]:
    """解析文件名，处理冲突和子目录。

    冲突策略:
      1. 同名文件 → 追加 _v2, _v3
      2. 路径穿越 → 扁平化为单层文件名
      3. 确保扩展名存在
    """
    # 处理路径分隔符 → 创建子目录
    clean_name = desired_name.replace("\\", "/")
    parts = clean_name.split("/")

    if len(parts) > 1:
        # 有子目录：在 workspace 下创建子目录
        subdir = workspace_dir
        for part in parts[:-1]:
            subdir = subdir / part
            subdir.mkdir(parents=True, exist_ok=True)
        target_dir = subdir
        filename = parts[-1]
    else:
        target_dir = workspace_dir
        filename = parts[0]

    # 确保有合理的扩展名
    if "." not in filename:
        filename = f"{filename}.txt"

    # 冲突解决
    base, ext = os.path.splitext(filename)
    candidate = filename
    suffix_counter = 2
    while (target_dir / candidate).as_posix() in existing_names:
        candidate = f"{base}_v{suffix_counter}{ext}"
        suffix_counter += 1

    full_path = target_dir / candidate
    existing_names.add(full_path.as_posix())
    return full_path, candidate


def write_blocks_to_disk(
    blocks: List[CodeBlock],
    workspace_dir: Path,
) -> Tuple[List[Path], Dict[str, Any]]:
    """将所有代码块写入工作区。

    Returns:
        (file_paths, manifest_dict)
    """
    files_written: List[Path] = []
    existing_names: set = set()
    counter = [0]  # mutable counter for _generate_unique_name

    manifest_entries: List[Dict[str, Any]] = []
    errors: List[str] = []

    for i, block in enumerate(blocks):
        try:
            target_path, resolved_name = resolve_filename(
                block.inferred_filename,
                workspace_dir,
                existing_names,
                counter,
            )

            # 确保父目录存在
            target_path.parent.mkdir(parents=True, exist_ok=True)

            # 写入文件
            target_path.write_text(block.content, encoding="utf-8")

            files_written.append(target_path)

            manifest_entries.append({
                "index": i,
                "original_filename": block.inferred_filename,
                "resolved_filename": resolved_name,
                "file_path": str(target_path.relative_to(workspace_dir)),
                "language": block.language,
                "filename_source": block.filename_source,
                "size_bytes": len(block.content.encode("utf-8")),
                "lines": len(block.content.split("\n")),
            })

        except Exception as e:
            errors.append(f"写入 {block.inferred_filename} 失败: {e}")

    # 生成 manifest
    manifest = {
        "workspace": str(workspace_dir),
        "created_at": datetime.now().isoformat(),
        "total_blocks": len(blocks),
        "total_files_written": len(files_written),
        "errors": errors,
        "files": manifest_entries,
    }

    return files_written, manifest


def write_manifest(workspace_dir: Path, manifest: Dict[str, Any]) -> Path:
    """写入 file_manifest.json"""
    manifest_path = workspace_dir / "file_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest_path


# ---------------------------------------------------------------------------
# 主入口：一站式提取 + 落盘
# ---------------------------------------------------------------------------

def extract_and_materialize(
    text: str,
    workspace_root: Optional[Path] = None,
    project_name: Optional[str] = None,
    source_label: str = "pipeline_output",
    min_code_lines: int = 1,
) -> ExtractionResult:
    """一站式函数：提取代码块 → 创建工作区 → 写入文件 → 生成清单。

    这是 pipeline.py 调用的主要入口。

    Args:
        text: 包含 Markdown 代码块的文本
        workspace_root: 工作区根目录
        project_name: 项目名称
        source_label: 来源标签
        min_code_lines: 最小代码行数阈值

    Returns:
        ExtractionResult 包含所有产出的路径和统计信息
    """
    # 提取
    blocks = extract_code_blocks(text, source_label, min_code_lines)

    # 创建工作区
    ws = create_workspace(workspace_root, project_name)

    # 写入
    file_paths, manifest = write_blocks_to_disk(blocks, ws)
    manifest_path = write_manifest(ws, manifest)

    return ExtractionResult(
        source=source_label,
        workspace_dir=ws,
        total_blocks_found=len(blocks),
        total_files_written=len(file_paths),
        files=file_paths,
        manifest_path=manifest_path,
        errors=manifest.get("errors", []),
    )


def extract_from_multiple_sources(
    sources: List[Tuple[str, str]],   # [(text, label), ...]
    workspace_root: Optional[Path] = None,
    project_name: Optional[str] = None,
) -> ExtractionResult:
    """从多个来源提取并写入同一个工作区。

    Args:
        sources: [(text_content, label), ...] 的列表
        workspace_root: 工作区根目录
        project_name: 项目名称

    Returns:
        合并的 ExtractionResult
    """
    ws = create_workspace(workspace_root, project_name)
    all_blocks: List[CodeBlock] = []
    all_errors: List[str] = []

    for text, label in sources:
        blocks = extract_code_blocks(text, label)
        all_blocks.extend(blocks)

    file_paths, manifest = write_blocks_to_disk(all_blocks, ws)
    manifest_path = write_manifest(ws, manifest)

    return ExtractionResult(
        source=" + ".join(lbl for _, lbl in sources),
        workspace_dir=ws,
        total_blocks_found=len(all_blocks),
        total_files_written=len(file_paths),
        files=file_paths,
        manifest_path=manifest_path,
        errors=all_errors + manifest.get("errors", []),
    )


# ---------------------------------------------------------------------------
# Rich 终端渲染（可选）
# ---------------------------------------------------------------------------

def render_extraction_summary(result: ExtractionResult) -> str:
    """生成提取结果的人类可读摘要（纯文本，无 Rich 依赖）"""
    lines = [
        "═" * 60,
        "📦 代码提取 & 工作区编排 · 完成",
        "═" * 60,
        f"  来源:          {result.source}",
        f"  工作区:        {result.workspace_dir}",
        f"  代码块总数:    {result.total_blocks_found}",
        f"  成功落盘:      {result.total_files_written}",
    ]
    if result.errors:
        lines.append(f"  错误:          {len(result.errors)}")
        for e in result.errors:
            lines.append(f"    ⚠ {e}")
    if result.manifest_path:
        lines.append(f"  清单文件:      {result.manifest_path}")
    lines.append("─" * 60)
    for f in result.files:
        rel = f.relative_to(result.workspace_dir)
        size = f.stat().st_size if f.exists() else 0
        lines.append(f"  ✓ {rel}  ({size:,} bytes)")
    lines.append("═" * 60)
    return "\n".join(lines)


def render_extraction_summary_rich(result: ExtractionResult, console: Any) -> None:
    """使用 Rich 渲染提取结果（如果可用）"""
    try:
        from rich.console import Console as RichConsole
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
        from rich.rule import Rule
        from rich import box

        console_obj = console if isinstance(console, RichConsole) else RichConsole()

        console_obj.print()
        console_obj.print(Rule("📦 代码提取 & 工作区编排", style="bold cyan", align="left"))
        console_obj.print()

        # 统计面板
        stats_table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
        stats_table.add_column(style="dim", width=18)
        stats_table.add_column()
        stats_table.add_row("来源", result.source)
        stats_table.add_row("工作区", str(result.workspace_dir))
        stats_table.add_row("代码块总数", str(result.total_blocks_found))
        stats_table.add_row("成功落盘", f"[green]{result.total_files_written} 个文件[/green]")
        if result.errors:
            stats_table.add_row("错误", f"[yellow]{len(result.errors)}[/yellow]")
        console_obj.print(stats_table)
        console_obj.print()

        # 文件列表
        file_table = Table(box=box.SIMPLE, show_header=True, header_style="bold")
        file_table.add_column("#", style="dim", width=4)
        file_table.add_column("文件路径")
        file_table.add_column("语言", width=10)
        file_table.add_column("来源", width=16)
        file_table.add_column("大小", justify="right", width=10)

        for i, f in enumerate(result.files, 1):
            rel = f.relative_to(result.workspace_dir)
            size = f.stat().st_size if f.exists() else 0
            size_str = f"{size:,} B" if size < 1024 else f"{size / 1024:.1f} KB"

            # 从 manifest 中获取语言信息
            lang = ""
            fname_src = ""
            if result.manifest_path and result.manifest_path.exists():
                try:
                    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
                    for entry in manifest.get("files", []):
                        if entry.get("resolved_filename") == rel.name or entry.get("file_path") == str(rel):
                            lang = entry.get("language", "")
                            fname_src = entry.get("filename_source", "")
                            break
                except Exception:
                    pass

            file_table.add_row(
                str(i),
                str(rel),
                lang,
                fname_src,
                size_str,
            )

        console_obj.print(file_table)
        console_obj.print()
        console_obj.print(f"  [dim]📋 完整清单: {result.manifest_path}[/dim]")
        console_obj.print()

    except ImportError:
        # Rich 不可用，回退到纯文本
        print(render_extraction_summary(result))


# ---------------------------------------------------------------------------
# 批量流水线集成
# ---------------------------------------------------------------------------

def extract_from_pipeline_dir(pipeline_run_dir: Path) -> ExtractionResult:
    """从流水线输出目录批量提取所有 Markdown 产物中的代码块。

    遍历 pipeline_run_xxx/ 下的 03_code.md 和 04_tests.md，
    将所有代码块提取到一个统一的 project_ 工作区。
    """
    sources: List[Tuple[str, str]] = []

    code_file = pipeline_run_dir / "03_code.md"
    test_file = pipeline_run_dir / "04_tests.md"

    if code_file.exists():
        sources.append((code_file.read_text(encoding="utf-8"), "Ray · 代码实现"))

    if test_file.exists():
        sources.append((test_file.read_text(encoding="utf-8"), "Vera · 测试审查"))

    # 也尝试其他包含代码的文件
    for extra in pipeline_run_dir.glob("*.md"):
        if extra.name not in ("03_code.md", "04_tests.md", "README.md", "00_proposal.md"):
            content = extra.read_text(encoding="utf-8")
            if FENCE_PATTERN.search(content):
                sources.append((content, extra.stem))

    if not sources:
        raise ValueError(f"在 {pipeline_run_dir} 中未找到包含代码块的 Markdown 文件")

    parent = pipeline_run_dir.parent
    project_dir_name = pipeline_run_dir.name.replace("pipeline_run_", "project_")

    return extract_from_multiple_sources(
        sources=sources,
        workspace_root=parent,
        project_name=project_dir_name,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="📦 智能代码提取与工作区编排器 — 从 Markdown 中提取代码块并落盘",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            示例:
              # 从单个文件提取
              python workspace_manager.py --input report.md

              # 从流水线输出目录提取
              python workspace_manager.py --pipeline-dir outputs/pipeline_run_20260101

              # 自定义工作区根目录
              python workspace_manager.py --input report.md --workspace-root ./projects

              # 静默模式（仅输出 JSON）
              python workspace_manager.py --input report.md --json
        """),
    )
    parser.add_argument(
        "--input", "-i", type=Path, default=None,
        help="输入 Markdown 文件路径",
    )
    parser.add_argument(
        "--pipeline-dir", "-p", type=Path, default=None,
        help="流水线输出目录（pipeline_run_xxx/）",
    )
    parser.add_argument(
        "--workspace-root", "-w", type=Path, default=None,
        help="工作区根目录（默认当前目录）",
    )
    parser.add_argument(
        "--project-name", "-n", type=str, default=None,
        help="项目名称（默认自动生成 project_<timestamp>）",
    )
    parser.add_argument(
        "--json", action="store_true", default=False,
        help="以 JSON 格式输出结果",
    )
    parser.add_argument(
        "--min-lines", type=int, default=1,
        help="最小代码行数阈值（默认 1）",
    )

    args = parser.parse_args()

    # ── 确定输入源 ────────────────────────────────────────
    if args.pipeline_dir:
        pd = args.pipeline_dir if args.pipeline_dir.is_absolute() else Path.cwd() / args.pipeline_dir
        if not pd.is_dir():
            print(f"错误: 流水线目录不存在 — {pd}", file=sys.stderr)
            sys.exit(1)
        try:
            result = extract_from_pipeline_dir(pd)
        except ValueError as e:
            print(f"错误: {e}", file=sys.stderr)
            sys.exit(1)
    elif args.input:
        f = args.input if args.input.is_absolute() else Path.cwd() / args.input
        if not f.exists():
            print(f"错误: 文件不存在 — {f}", file=sys.stderr)
            sys.exit(1)
        text = f.read_text(encoding="utf-8")
        result = extract_and_materialize(
            text=text,
            workspace_root=args.workspace_root,
            project_name=args.project_name,
            source_label=f.name,
            min_code_lines=args.min_lines,
        )
    else:
        # 从 stdin 读取
        text = sys.stdin.read()
        if not text.strip():
            print("错误: 请提供 --input, --pipeline-dir 或通过管道输入文本", file=sys.stderr)
            sys.exit(1)
        result = extract_and_materialize(
            text=text,
            workspace_root=args.workspace_root,
            project_name=args.project_name,
            source_label="stdin",
            min_code_lines=args.min_lines,
        )

    # ── 输出 ──────────────────────────────────────────────
    if args.json:
        print(json.dumps({
            "workspace": str(result.workspace_dir),
            "total_blocks_found": result.total_blocks_found,
            "total_files_written": result.total_files_written,
            "files": [str(f) for f in result.files],
            "errors": result.errors,
            "manifest": str(result.manifest_path) if result.manifest_path else None,
        }, indent=2, ensure_ascii=False))
    else:
        print(render_extraction_summary(result))

    if result.errors:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
