#!/usr/bin/env python3
"""
pipeline.py — 跨阶段调度引擎
==============================

连接 Phase I（AI 软件架构委员会 / daemon_roundtable.py）与
Phase II（工程执行团队 / dev_team.yaml），形成端到端的
"技术评估 → 任务拆分 → 代码实现 → 测试验证 → 交付验收" 全自动流水线。

依赖: openai, rich, python-dotenv, pyyaml
      pip install openai rich python-dotenv pyyaml --break-system-packages

环境变量 (.env) — Phase I（架构委员会）:
  AJIE_API_KEY    / AJIE_BASE_URL    / AJIE_MODEL
  DA_BAI_API_KEY  / DA_BAI_BASE_URL  / DA_BAI_MODEL
  CC_API_KEY      / CC_BASE_URL      / CC_MODEL

环境变量 (.env) — Phase II（工程执行团队）:
  WINSTON_API_KEY / WINSTON_BASE_URL / WINSTON_MODEL
  RAY_API_KEY     / RAY_BASE_URL     / RAY_MODEL
  VERA_API_KEY    / VERA_BASE_URL    / VERA_MODEL

用法:
  # 全新提案 → 全流程
  python pipeline.py "设计一个高性能异步任务调度系统..."

  # 从文件读取提案
  python pipeline.py --file proposal.md

  # 跳过 Phase I，直接进入 Phase II（需提供已有的架构蓝图）
  python pipeline.py --skip-phase1 --blueprint blueprint.md

  # 仅运行 Phase I
  python pipeline.py --phase1-only "方案..."

  # 自定义轮次
  python pipeline.py --max-rounds 3 "方案..."
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import textwrap
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 依赖检查
# ---------------------------------------------------------------------------
MISSING_DEPS: List[str] = []

try:
    from openai import OpenAI
except ImportError:
    MISSING_DEPS.append("openai")

try:
    from dotenv import load_dotenv
except ImportError:
    MISSING_DEPS.append("python-dotenv")

try:
    import yaml
except ImportError:
    MISSING_DEPS.append("pyyaml")

try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich.live import Live
    from rich.spinner import Spinner
    from rich.rule import Rule
    from rich import box
except ImportError:
    MISSING_DEPS.append("rich")

if MISSING_DEPS:
    print(f"[ERROR] 缺少依赖: {', '.join(MISSING_DEPS)}")
    print(f"请执行: pip install {' '.join(MISSING_DEPS)} --break-system-packages")
    sys.exit(1)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_COMMITTEE_YAML = SCRIPT_DIR / "idea_committee.yaml"
DEFAULT_DEVTEAM_YAML = SCRIPT_DIR / "dev_team.yaml"
DEFAULT_MAX_ROUNDS = 5

DECISION_PROCEED = "<DECISION: PROCEED>"
DECISION_ABORT = "<DECISION: ABORT>"
DECISION_PATTERN = re.compile(r"<DECISION:\s*(PROCEED|ABORT)\s*>")

# ── 执行团队角色配置 ──────────────────────────────────────
DEV_ROLE_CONFIGS = {
    "Winston": {
        "env_prefix": "WINSTON",
        "full_name": "Winston · 温斯顿 — Tech Lead",
        "emoji": "📐",
        "color": "#0D9488",
        "yaml_key": "tech_lead",
    },
    "Ray": {
        "env_prefix": "RAY",
        "full_name": "Ray · 瑞 — Senior Developer",
        "emoji": "💻",
        "color": "#2563EB",
        "yaml_key": "senior_coder",
    },
    "Vera": {
        "env_prefix": "VERA",
        "full_name": "Vera · 维拉 — QA Automation",
        "emoji": "🧪",
        "color": "#059669",
        "yaml_key": "qa_automation",
    },
}

# 流水线阶段
STAGES = [
    {"id": "phase1",        "label": "Phase I · 架构委员会辩论",      "icon": "🏛️"},
    {"id": "task_split",    "label": "Phase II · 任务拆分 (Winston)",  "icon": "📐"},
    {"id": "coding",        "label": "Phase II · 代码实现 (Ray)",      "icon": "💻"},
    {"id": "testing",       "label": "Phase II · 测试审查 (Vera)",     "icon": "🧪"},
    {"id": "delivery",      "label": "Phase II · 交付验收 (Winston)",  "icon": "📋"},
]


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class RoleConfig:
    """单个角色的 LLM 连接配置（与 daemon_roundtable.RoleConfig 兼容）"""
    name: str
    api_key: str
    base_url: str
    model: str
    client: Optional[OpenAI] = None

    def validate(self) -> List[str]:
        errors = []
        if not self.api_key:
            errors.append(f"{self.name}_API_KEY 未设置")
        if not self.base_url:
            errors.append(f"{self.name}_BASE_URL 未设置")
        if not self.model:
            errors.append(f"{self.name}_MODEL 未设置")
        return errors


@dataclass
class PipelineArtifact:
    """流水线中的一个中间产物"""
    stage: str
    role: str
    content: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class PipelineResult:
    """流水线完整执行结果"""
    decision: str                        # "PROCEED" | "ABORT"
    phase1_blueprint: str = ""           # 架构蓝图（Phase I 输出）
    artifacts: List[PipelineArtifact] = field(default_factory=list)
    output_dir: Optional[Path] = None
    success: bool = False


# ---------------------------------------------------------------------------
# 配置加载
# ---------------------------------------------------------------------------

def load_env_phase1() -> Tuple[RoleConfig, RoleConfig, RoleConfig]:
    """加载 Phase I（架构委员会）的 API 配置"""
    _load_dotenv()

    ajie = RoleConfig(
        name="Ajie",
        api_key=os.getenv("AJIE_API_KEY", ""),
        base_url=os.getenv("AJIE_BASE_URL", ""),
        model=os.getenv("AJIE_MODEL", ""),
    )
    da_bai = RoleConfig(
        name="Da Bai",
        api_key=os.getenv("DA_BAI_API_KEY", ""),
        base_url=os.getenv("DA_BAI_BASE_URL", ""),
        model=os.getenv("DA_BAI_MODEL", ""),
    )
    cc = RoleConfig(
        name="CC",
        api_key=os.getenv("CC_API_KEY", ""),
        base_url=os.getenv("CC_BASE_URL", ""),
        model=os.getenv("CC_MODEL", ""),
    )
    return ajie, da_bai, cc


def load_env_phase2() -> Dict[str, RoleConfig]:
    """加载 Phase II（工程执行团队）的 API 配置"""
    _load_dotenv()

    configs: Dict[str, RoleConfig] = {}
    for name, info in DEV_ROLE_CONFIGS.items():
        prefix = info["env_prefix"]
        configs[name] = RoleConfig(
            name=name,
            api_key=os.getenv(f"{prefix}_API_KEY", ""),
            base_url=os.getenv(f"{prefix}_BASE_URL", ""),
            model=os.getenv(f"{prefix}_MODEL", ""),
        )
    return configs


def _load_dotenv() -> None:
    """在脚本目录和工作目录中查找 .env"""
    for candidate in [SCRIPT_DIR / ".env", Path.cwd() / ".env"]:
        if candidate.exists():
            load_dotenv(dotenv_path=candidate, override=True)
            return
    load_dotenv(override=True)


def load_dev_team_yaml(yaml_path: Optional[Path] = None) -> Dict[str, Any]:
    """加载 dev_team.yaml"""
    if yaml_path is None:
        yaml_path = DEFAULT_DEVTEAM_YAML
    if not yaml_path.exists():
        alt = Path.cwd() / "dev_team.yaml"
        if alt.exists():
            yaml_path = alt
        else:
            raise FileNotFoundError(
                f"找不到 dev_team.yaml。请在 {SCRIPT_DIR} 或当前工作目录下放置该文件。"
            )
    with open(yaml_path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


# ---------------------------------------------------------------------------
# Phase I 适配层
# ---------------------------------------------------------------------------

def run_phase1_debate(
    proposal: str,
    max_rounds: int,
    yaml_path: Optional[Path],
    console: Console,
) -> Tuple[str, str]:
    """调用 daemon_roundtable 模块运行 Phase I 辩论。

    Returns:
        (decision: "PROCEED"|"ABORT", blueprint_text: str)
    """
    # 动态导入 daemon_roundtable 模块
    sys.path.insert(0, str(SCRIPT_DIR))
    try:
        import daemon_roundtable as dr
    except ImportError:
        raise ImportError(
            "无法导入 daemon_roundtable.py。请确保该文件与 pipeline.py 在同一目录下。"
        )

    # 加载 Phase I 配置
    ajie, da_bai, cc = load_env_phase1()
    all_errors = ajie.validate() + da_bai.validate() + cc.validate()
    if all_errors:
        raise ValueError("Phase I 环境变量缺失:\n" + "\n".join(f"  - {e}" for e in all_errors))

    # 加载 YAML
    yaml_p = yaml_path or DEFAULT_COMMITTEE_YAML
    committee = dr.load_committee_yaml(yaml_p)

    # 构建客户端
    dr.build_role_clients(ajie, da_bai, cc)

    # 运行辩论（临时输出目录）
    temp_output = SCRIPT_DIR / "outputs" / ".phase1_temp"
    result = dr.run_debate(
        proposal=proposal,
        ajie=ajie,
        da_bai=da_bai,
        cc=cc,
        committee=committee,
        max_rounds=max_rounds,
        console=console,
        output_dir=temp_output,
    )

    return result.decision, result.final_report


def extract_blueprint_from_report(full_report: str) -> str:
    """从完整报告中提取系统架构蓝图部分。

    如果报告包含明确的蓝图章节标题（如 "## 最终裁决" 或 "系统架构蓝图"），
    则从那里开始截取；否则返回完整报告。
    """
    # 尝试定位蓝图章节
    blueprint_markers = [
        r"##\s*最终裁决.*?\n",
        r"##\s*系统架构蓝图.*?\n",
        r"##\s*Final\s+Decision.*?\n",
        r"#\s*系统架构蓝图.*?\n",
    ]
    for marker in blueprint_markers:
        m = re.search(marker, full_report, re.IGNORECASE)
        if m:
            return full_report[m.start():].strip()

    # 没有章节标记，使用整个报告（去除决策标记行）
    cleaned = DECISION_PATTERN.sub("", full_report).strip()
    return cleaned


# ---------------------------------------------------------------------------
# Phase II 执行流水线
# ---------------------------------------------------------------------------

def run_phase2_pipeline(
    blueprint: str,
    dev_team: Dict[str, Any],
    configs: Dict[str, RoleConfig],
    console: Console,
    output_dir: Path,
) -> List[PipelineArtifact]:
    """执行 Phase II 流水线：Winston → Ray → Vera → Winston(验收)"""

    artifacts: List[PipelineArtifact] = []

    # ── 提取系统提示词 ──────────────────────────────────
    roles_yaml = dev_team["roles"]
    system_prompts = {
        "Winston": roles_yaml["tech_lead"]["system_prompt"].strip(),
        "Ray":     roles_yaml["senior_coder"]["system_prompt"].strip(),
        "Vera":    roles_yaml["qa_automation"]["system_prompt"].strip(),
    }

    # ── 为每个角色构建 Client ──────────────────────────
    for name, cfg in configs.items():
        cfg.client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url)

    # ════════════════════════════════════════════════════════
    # Step 1: Winston — 任务拆分
    # ════════════════════════════════════════════════════════

    stage_header("1/4", STAGES[1]["label"], STAGES[1]["icon"], "#0D9488", console)

    task_prompt = _build_phase2_prompt(
        role="Winston",
        stage="task_split",
        system_prompt=system_prompts["Winston"],
        blueprint=blueprint,
        previous_outputs=[],
    )
    tasks_content = _call_with_spinner(
        cfg=configs["Winston"],
        system_prompt=system_prompts["Winston"],
        user_prompt=task_prompt,
        role_label="📐 Winston · 任务拆分",
        role_color="#0D9488",
        console=console,
    )
    tasks_artifact = PipelineArtifact(stage="task_split", role="Winston", content=tasks_content)
    artifacts.append(tasks_artifact)

    _render_artifact_panel(tasks_artifact, console)
    console.print()

    # ════════════════════════════════════════════════════════
    # Step 2: Ray — 核心代码实现
    # ════════════════════════════════════════════════════════

    stage_header("2/4", STAGES[2]["label"], STAGES[2]["icon"], "#2563EB", console)

    code_prompt = _build_phase2_prompt(
        role="Ray",
        stage="coding",
        system_prompt=system_prompts["Ray"],
        blueprint=blueprint,
        previous_outputs=artifacts,
    )
    code_content = _call_with_spinner(
        cfg=configs["Ray"],
        system_prompt=system_prompts["Ray"],
        user_prompt=code_prompt,
        role_label="💻 Ray · 代码实现",
        role_color="#2563EB",
        console=console,
    )
    code_artifact = PipelineArtifact(stage="coding", role="Ray", content=code_content)
    artifacts.append(code_artifact)

    _render_artifact_panel(code_artifact, console)
    console.print()

    # ════════════════════════════════════════════════════════
    # Step 3: Vera — 测试审查
    # ════════════════════════════════════════════════════════

    stage_header("3/4", STAGES[3]["label"], STAGES[3]["icon"], "#059669", console)

    test_prompt = _build_phase2_prompt(
        role="Vera",
        stage="testing",
        system_prompt=system_prompts["Vera"],
        blueprint=blueprint,
        previous_outputs=artifacts,
    )
    test_content = _call_with_spinner(
        cfg=configs["Vera"],
        system_prompt=system_prompts["Vera"],
        user_prompt=test_prompt,
        role_label="🧪 Vera · 测试审查",
        role_color="#059669",
        console=console,
    )
    test_artifact = PipelineArtifact(stage="testing", role="Vera", content=test_content)
    artifacts.append(test_artifact)

    _render_artifact_panel(test_artifact, console)
    console.print()

    # ════════════════════════════════════════════════════════
    # Step 4: Winston — 交付验收
    # ════════════════════════════════════════════════════════

    stage_header("4/4", STAGES[4]["label"], STAGES[4]["icon"], "#0D9488", console)

    delivery_prompt = _build_phase2_prompt(
        role="Winston",
        stage="delivery",
        system_prompt=system_prompts["Winston"],
        blueprint=blueprint,
        previous_outputs=artifacts,
    )
    delivery_content = _call_with_spinner(
        cfg=configs["Winston"],
        system_prompt=system_prompts["Winston"],
        user_prompt=delivery_prompt,
        role_label="📋 Winston · 交付验收",
        role_color="#0D9488",
        console=console,
    )
    delivery_artifact = PipelineArtifact(stage="delivery", role="Winston", content=delivery_content)
    artifacts.append(delivery_artifact)

    _render_artifact_panel(delivery_artifact, console)
    console.print()

    return artifacts


def _build_phase2_prompt(
    role: str,
    stage: str,
    system_prompt: str,
    blueprint: str,
    previous_outputs: List[PipelineArtifact],
) -> str:
    """为 Phase II 的每个阶段构建完整的用户提示词

    核心逻辑：将蓝图 + 所有前置阶段的产出拼接为后续阶段的上下文。
    """

    parts: List[str] = []

    # ── 头部：全局上下文 ──────────────────────────────────
    parts.append("═" * 65)
    parts.append("【工程执行流水线 · 全局上下文】")
    parts.append("═" * 65)
    parts.append("")
    parts.append("你是工程执行团队的一员。你的上游（AI 软件架构委员会）已完成了技术评估，")
    parts.append("输出了《系统架构蓝图》。现在架构蓝图将作为你的工作输入。")
    parts.append("")
    parts.append("你必须严格履行你的角色职责，产出符合规范的工程交付物。")
    parts.append("所有代码输出必须以 Markdown 代码块包裹，并标注语言类型。")
    parts.append("")

    # ── 系统架构蓝图 ──────────────────────────────────────
    parts.append("─" * 65)
    parts.append("【系统架构蓝图 · Phase I 输出】")
    parts.append("─" * 65)
    parts.append(blueprint)
    parts.append("")

    # ── 前置阶段的产出 ────────────────────────────────────
    for artifact in previous_outputs:
        stage_label = {
            "task_split": "【前置产出 · Winston 任务拆分】",
            "coding":     "【前置产出 · Ray 代码实现】",
            "testing":    "【前置产出 · Vera 测试审查】",
        }.get(artifact.stage, f"【前置产出 · {artifact.stage}】")

        parts.append("─" * 65)
        parts.append(stage_label)
        parts.append("─" * 65)
        parts.append(artifact.content)
        parts.append("")

    # ── 当前阶段指令 ──────────────────────────────────────
    parts.append("═" * 65)
    stage_instructions = _get_stage_instruction(stage, role)
    parts.append(stage_instructions)
    parts.append("═" * 65)

    return "\n".join(parts)


def _get_stage_instruction(stage: str, role: str) -> str:
    """返回每个阶段的特定指令"""

    if stage == "task_split":
        return f"""【当前阶段：模块化任务拆分 — 轮到 {role} 发言】

请基于上述《系统架构蓝图》，执行阶段 A（架构解析与任务拆分）：

1. 架构理解确认：用你的语言复述核心架构
2. 模块任务列表：为每个模块输出包含 task_id / priority / interface / dependencies / estimated_loc / acceptance_criteria / risk_notes 的完整条目
3. 依赖拓扑与开发顺序：按 P0 → P1 → P2 排序
4. 接口契约汇总：关键跨模块接口的完整签名定义

请严格按照你的 system_prompt 中定义的输出格式输出。"""

    elif stage == "coding":
        return f"""【当前阶段：核心代码实现 — 轮到 {role} 发言】

请基于上述《系统架构蓝图》和 Winston 的《模块化任务列表》，
按照任务优先级（P0 → P1 → P2）逐模块输出生产级代码。

要求：
- 严格遵守 Winston 定义的接口契约（函数签名、类型注解、异常规范）
- 每个模块附带完整 docstring（Google style）
- 每个模块附带最小可运行示例
- 处理所有边界条件（空列表、零值、None、空字符串、越界）
- 所有代码用 Markdown 代码块包裹（```python ... ```）

请严格按照你的 system_prompt 中定义的输出格式输出。"""

    elif stage == "testing":
        return f"""【当前阶段：代码审查与测试 — 轮到 {role} 发言】

请基于上述《系统架构蓝图》、Winston 的《任务列表》和 Ray 的《核心代码》，
对每个模块进行系统性审查并编写单元测试。

要求：
- 对照 Winston 的接口契约逐项验证 Ray 的代码
- 为每个模块编写 pytest 测试用例（AAA 模式）
- 覆盖：正常路径、异常路径、边界条件、参数化测试
- 使用 @pytest.fixture 和 @pytest.mark.parametrize
- 按你的 system_prompt 中的 BUG 格式报告发现的缺陷
- 所有测试代码用 Markdown 代码块包裹（```python ... ```）

请严格按照你的 system_prompt 中定义的输出格式输出。"""

    elif stage == "delivery":
        return f"""【当前阶段：集成审查与交付验收 — 轮到 {role} 发言】

请基于上述所有产出（架构蓝图 + 任务列表 + 代码实现 + 测试用例），
执行阶段 B（集成审查与交付验收）。

要求：
1. 契约一致性检查——代码签名是否与任务定义一致？
2. 测试覆盖验证——每个验收标准是否都有测试覆盖？
3. 输出《交付验收报告》，给出明确判定：PASS / CONDITIONAL_PASS / FAIL
4. 如果 CONDITIONAL_PASS，列出每一条待修复项及严重程度
5. 如果 FAIL，明确哪些任务需要重新执行

请严格按照你的 system_prompt 中定义的输出格式输出。"""

    return ""


# ---------------------------------------------------------------------------
# API 调用（Phase II 用）
# ---------------------------------------------------------------------------

def _call_with_spinner(
    cfg: RoleConfig,
    system_prompt: str,
    user_prompt: str,
    role_label: str,
    role_color: str,
    console: Console,
    max_retries: int = 2,
) -> str:
    """调用 OpenAI API 并用 Rich spinner 显示等待状态"""
    assert cfg.client is not None

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    spinner = Spinner("dots", text=Text.assemble(
        (role_label, f"bold {role_color}"),
        ("  正在工作中...", "dim"),
    ))

    with Live(spinner, refresh_per_second=10, transient=True, console=console):
        for attempt in range(max_retries + 1):
            try:
                response = cfg.client.chat.completions.create(
                    model=cfg.model,
                    messages=messages,
                    temperature=0.3,        # Phase II 用较低温度保证一致性
                    max_tokens=8192,         # 代码输出需要更多 token
                    timeout=180,
                )
                content = response.choices[0].message.content
                if content is None:
                    raise ValueError("API 返回了空响应")
                return content.strip()

            except Exception as e:
                if attempt < max_retries:
                    time.sleep(2 ** attempt)
                else:
                    raise RuntimeError(
                        f"{cfg.name} API 调用在 {max_retries+1} 次尝试后仍然失败: {e}"
                    ) from e

    return ""  # unreachable


# ---------------------------------------------------------------------------
# Rich 终端渲染
# ---------------------------------------------------------------------------

def render_pipeline_banner(proposal: str, console: Console) -> None:
    """渲染流水线启动横幅"""
    banner = """
╔══════════════════════════════════════════════════════════════╗
║     🏗️  跨阶段调度引擎 · Full Pipeline Orchestrator       ║
║     Phase I (架构评估)  →  Phase II (工程交付)             ║
╚══════════════════════════════════════════════════════════════╝
"""
    console.print(banner, style="bold bright_cyan")

    # 流水线概览
    pipeline_table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    pipeline_table.add_column(width=3)
    pipeline_table.add_column(width=40)
    pipeline_table.add_column(width=25)
    pipeline_table.add_row("🏛️",  "Phase I · 架构委员会辩论",
                           "[#1A73E8]Ajie[/] [#D93025]Da Bai[/] [#7B1FA2]CC[/]")
    pipeline_table.add_row("  │", "", "")
    pipeline_table.add_row("📐",  "Phase II · 任务拆分",
                           "[#0D9488]Winston[/]")
    pipeline_table.add_row("  │", "", "")
    pipeline_table.add_row("💻",  "Phase II · 代码实现",
                           "[#2563EB]Ray[/]")
    pipeline_table.add_row("  │", "", "")
    pipeline_table.add_row("🧪",  "Phase II · 测试审查",
                           "[#059669]Vera[/]")
    pipeline_table.add_row("  │", "", "")
    pipeline_table.add_row("📋",  "Phase II · 交付验收",
                           "[#0D9488]Winston[/]")
    console.print(pipeline_table)
    console.print()

    truncated = proposal[:400] + ("..." if len(proposal) > 400 else "")
    console.print(Panel(
        Text(truncated, style="italic"),
        title="📨 原始提案",
        title_align="left",
        border_style="bright_black",
        padding=(1, 2),
    ))
    console.print()


def stage_header(step: str, label: str, icon: str, color: str, console: Console) -> None:
    """渲染流水线阶段标题"""
    console.print(Rule(
        Text.assemble((f"{icon}  ", ""), (f"[{step}] {label}", f"bold {color}")),
        style=color,
        align="left",
    ))
    console.print()


def _render_artifact_panel(artifact: PipelineArtifact, console: Console) -> None:
    """渲染阶段产物的摘要面板"""
    info = DEV_ROLE_CONFIGS.get(artifact.role, {})
    color = info.get("color", "#FFFFFF")
    emoji = info.get("emoji", "")
    full_name = info.get("full_name", artifact.role)

    # 截断显示
    display = artifact.content
    if len(display) > 2000:
        display = display[:2000] + "\n\n... [完整产出见导出目录]"

    panel = Panel(
        Text(display, style="white"),
        title=Text.assemble(
            (f"{emoji}  ", ""),
            (full_name, f"bold {color}"),
            ("  ·  产出", "dim"),
        ),
        title_align="left",
        border_style=color,
        box=box.ROUNDED,
        padding=(1, 2),
        width=min(console.width, 120),
    )
    console.print(panel)


def render_completion(result: PipelineResult, console: Console) -> None:
    """渲染流水线完成总结"""
    console.print()
    console.print(Rule("🏁 流水线执行完毕", style="bold green", align="center"))
    console.print()

    summary = Table(box=box.ROUNDED, show_header=True, header_style="bold white")
    summary.add_column("阶段")
    summary.add_column("角色")
    summary.add_column("产出大小")
    summary.add_column("状态")

    stage_labels = {
        "task_split": "任务拆分",
        "coding": "代码实现",
        "testing": "测试审查",
        "delivery": "交付验收",
    }
    for art in result.artifacts:
        size_kb = len(art.content) / 1024
        summary.add_row(
            stage_labels.get(art.stage, art.stage),
            art.role,
            f"{size_kb:.1f} KB",
            "✅ 完成",
        )

    console.print(summary)
    console.print()

    if result.output_dir and result.output_dir.exists():
        console.print(f"  [green]📁 全部产出已导出到: {result.output_dir}[/green]")
        console.print()

    if result.success:
        console.print(Panel(
            Text("流水线全部阶段执行成功。交付物已准备就绪，可以进入下一阶段。",
                 style="green", justify="center"),
            border_style="green",
            box=box.DOUBLE,
        ))
    else:
        console.print(Panel(
            Text(f"流水线在 Phase I 终止。架构委员会裁决: {DECISION_ABORT}",
                 style="yellow", justify="center"),
            border_style="yellow",
            box=box.DOUBLE,
        ))


# ---------------------------------------------------------------------------
# 报告导出
# ---------------------------------------------------------------------------

def export_pipeline_artifacts(
    proposal: str,
    blueprint: str,
    artifacts: List[PipelineArtifact],
    output_dir: Path,
) -> Path:
    """将流水线所有产出导出到结构化的工程目录"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = output_dir / f"pipeline_run_{timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    # ── 提案原文 ──────────────────────────────────────────
    (run_dir / "00_proposal.md").write_text(proposal, encoding="utf-8")

    # ── 架构蓝图 ──────────────────────────────────────────
    (run_dir / "01_architecture_blueprint.md").write_text(blueprint, encoding="utf-8")

    # ── 各阶段产出 ────────────────────────────────────────
    file_map = {
        "task_split": "02_tasks.md",
        "coding":     "03_code.md",
        "testing":    "04_tests.md",
        "delivery":   "05_delivery_report.md",
    }
    for art in artifacts:
        filename = file_map.get(art.stage, f"{art.stage}.md")
        header = f"# {art.role} — {art.stage}\n"
        header += f"# 生成时间: {art.timestamp}\n\n"
        (run_dir / filename).write_text(header + art.content, encoding="utf-8")

    # ── 索引文件 ──────────────────────────────────────────
    index_lines = [
        f"# Pipeline Run — {timestamp}",
        "",
        f"**原始提案:** [00_proposal.md](00_proposal.md)",
        f"**架构蓝图:** [01_architecture_blueprint.md](01_architecture_blueprint.md)",
        "",
        "## Phase II 产出",
        "",
    ]
    for art in artifacts:
        filename = file_map.get(art.stage, f"{art.stage}.md")
        index_lines.append(f"- [{art.role} · {art.stage}]({filename})")

    (run_dir / "README.md").write_text("\n".join(index_lines), encoding="utf-8")

    return run_dir


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def run_full_pipeline(
    proposal: str,
    max_rounds: int,
    yaml_committee: Optional[Path],
    yaml_devteam: Optional[Path],
    skip_phase1: bool,
    blueprint_file: Optional[Path],
    output_dir: Path,
    console: Console,
) -> PipelineResult:
    """运行完整的两阶段流水线"""

    result = PipelineResult()

    # ════════════════════════════════════════════════════════
    # Phase I — 架构委员会辩论
    # ════════════════════════════════════════════════════════

    if skip_phase1:
        # 跳过 Phase I，从文件读取已有蓝图
        if blueprint_file is None:
            raise ValueError("--skip-phase1 需要同时指定 --blueprint <文件路径>")

        bf = blueprint_file if blueprint_file.is_absolute() else Path.cwd() / blueprint_file
        if not bf.exists():
            raise FileNotFoundError(f"蓝图文件不存在: {bf}")

        blueprint = bf.read_text(encoding="utf-8").strip()
        decision = "PROCEED"  # 假定已通过的蓝图
        console.print()
        console.print(Panel(
            Text(f"已跳过 Phase I，从文件加载蓝图: {bf.name}", style="cyan"),
            border_style="cyan",
            box=box.ROUNDED,
        ))
        console.print(f"  蓝图大小: {len(blueprint):,} 字符\n")
    else:
        stage_header("1/2", STAGES[0]["label"], STAGES[0]["icon"], "#1A73E8", console)
        console.print("[dim]正在启动 AI 软件架构委员会辩论...[/dim]\n")

        try:
            decision, full_report = run_phase1_debate(
                proposal=proposal,
                max_rounds=max_rounds,
                yaml_path=yaml_committee,
                console=console,
            )
        except Exception as e:
            console.print(f"\n[red]Phase I 执行失败: {e}[/red]")
            raise

        if decision == "ABORT":
            console.print()
            console.print(Panel(
                Text(f"架构委员会裁决: {DECISION_ABORT}\n流水线终止。方案存在致命缺陷，建议放弃或重新设计。",
                     style="yellow", justify="center"),
                border_style="yellow",
                box=box.DOUBLE,
            ))
            result.decision = decision
            result.phase1_blueprint = full_report
            return result

        blueprint = extract_blueprint_from_report(full_report)
        result.phase1_blueprint = full_report

        console.print()
        console.print(Panel(
            Text(f"✅ 架构委员会裁决: {DECISION_PROCEED}\n进入 Phase II · 工程执行流水线",
                 style="green", justify="center"),
            border_style="green",
            box=box.DOUBLE,
        ))
        console.print()

    result.decision = decision

    # ════════════════════════════════════════════════════════
    # Phase II — 工程执行流水线
    # ════════════════════════════════════════════════════════

    # 加载 Phase II 配置
    dev_configs = load_env_phase2()
    all_errors: List[str] = []
    for name, cfg in dev_configs.items():
        all_errors.extend(cfg.validate())
    if all_errors:
        raise ValueError("Phase II 环境变量缺失:\n" + "\n".join(f"  - {e}" for e in all_errors))

    dev_team = load_dev_team_yaml(yaml_devteam)

    console.print(f"[dim]Phase II 模型 — Winston: {dev_configs['Winston'].model} | "
                  f"Ray: {dev_configs['Ray'].model} | Vera: {dev_configs['Vera'].model}[/dim]")
    console.print()

    try:
        artifacts = run_phase2_pipeline(
            blueprint=blueprint,
            dev_team=dev_team,
            configs=dev_configs,
            console=console,
            output_dir=output_dir,
        )
    except Exception as e:
        console.print(f"\n[red]Phase II 执行失败: {e}[/red]")
        import traceback
        traceback.print_exc()
        raise

    result.artifacts = artifacts

    # ════════════════════════════════════════════════════════
    # 导出所有产物
    # ════════════════════════════════════════════════════════

    run_dir = export_pipeline_artifacts(
        proposal=proposal,
        blueprint=blueprint,
        artifacts=artifacts,
        output_dir=output_dir,
    )
    result.output_dir = run_dir
    result.success = True

    # ════════════════════════════════════════════════════════
    # Step 5: 代码提取 & 工作区编排 (workspace_manager)
    # ════════════════════════════════════════════════════════
    try:
        from workspace_manager import extract_from_pipeline_dir, render_extraction_summary_rich

        # 从刚导出的流水线目录中提取所有代码块并落盘到独立 project_ 目录
        code_result = extract_from_pipeline_dir(run_dir)

        # 终端渲染提取结果
        render_extraction_summary_rich(code_result, console)

        # 将工作区路径附加到结果中
        result.output_dir = run_dir  # 保留原始报告目录
        # 将代码工作区路径存为额外属性
        object.__setattr__(result, 'code_workspace_dir', code_result.workspace_dir)

    except ImportError:
        console.print("  [yellow]⚠ workspace_manager.py 未找到，跳过代码提取步骤[/yellow]")
    except Exception as e:
        console.print(f"  [yellow]⚠ 代码提取步骤失败: {e}[/yellow]")

    render_completion(result, console)

    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="🏗️  跨阶段调度引擎 — Phase I (架构评估) → Phase II (工程交付)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            示例:
              # 完整流水线
              python pipeline.py "设计一个高性能异步任务调度系统..."

              # 从文件读取提案
              python pipeline.py --file proposal.md

              # 跳过 Phase I，直接用已有蓝图进入 Phase II
              python pipeline.py --skip-phase1 --blueprint blueprint.md

              # 仅运行 Phase I
              python pipeline.py --phase1-only --file proposal.md

              # 自定义输出目录
              python pipeline.py -o ./deliverables "方案..."

            环境变量 (.env):
              Phase I: AJIE_API_KEY, AJIE_BASE_URL, AJIE_MODEL,
                       DA_BAI_API_KEY, DA_BAI_BASE_URL, DA_BAI_MODEL,
                       CC_API_KEY, CC_BASE_URL, CC_MODEL
              Phase II: WINSTON_API_KEY, WINSTON_BASE_URL, WINSTON_MODEL,
                        RAY_API_KEY, RAY_BASE_URL, RAY_MODEL,
                        VERA_API_KEY, VERA_BASE_URL, VERA_MODEL
        """),
    )
    parser.add_argument(
        "proposal", nargs="?", default=None,
        help="待评估的技术方案文本",
    )
    parser.add_argument(
        "--file", "-f", type=Path, default=None,
        help="从文件读取技术方案",
    )
    parser.add_argument(
        "--max-rounds", "-r", type=int, default=None,
        help=f"Phase I 最大辩论轮次（默认: {DEFAULT_MAX_ROUNDS}）",
    )
    parser.add_argument(
        "--skip-phase1", action="store_true", default=False,
        help="跳过 Phase I 辩论，直接进入 Phase II 工程执行",
    )
    parser.add_argument(
        "--blueprint", "-b", type=Path, default=None,
        help="已有的架构蓝图文件（与 --skip-phase1 配合使用）",
    )
    parser.add_argument(
        "--phase1-only", action="store_true", default=False,
        help="仅运行 Phase I 架构评估，不进入 Phase II",
    )
    parser.add_argument(
        "--yaml-committee", type=Path, default=None,
        help=f"idea_committee.yaml 路径",
    )
    parser.add_argument(
        "--yaml-devteam", type=Path, default=None,
        help=f"dev_team.yaml 路径",
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=None,
        help="输出目录（默认: ./outputs）",
    )

    args = parser.parse_args()
    console = Console()

    # ── 加载提案 ──────────────────────────────────────────
    proposal: str
    if args.file:
        fp = args.file if args.file.is_absolute() else Path.cwd() / args.file
        if not fp.exists():
            console.print(f"[red]错误: 文件不存在 — {fp}[/red]")
            sys.exit(1)
        proposal = fp.read_text(encoding="utf-8").strip()
    elif args.proposal:
        proposal = args.proposal.strip()
    else:
        console.print("[cyan]请输入待评估的技术方案（Ctrl+D 结束）:[/cyan]")
        lines_list: List[str] = []
        try:
            while True:
                lines_list.append(input())
        except EOFError:
            pass
        proposal = "\n".join(lines_list).strip()

    if not proposal and not args.skip_phase1:
        console.print("[red]错误: 技术方案不能为空。使用 --skip-phase1 可跳过提案输入。[/red]")
        sys.exit(1)
    if args.skip_phase1 and not proposal:
        proposal = "（从已有蓝图文件加载，无原始提案）"

    max_rounds = args.max_rounds or DEFAULT_MAX_ROUNDS
    output_dir = args.output or (SCRIPT_DIR / "outputs")

    # ── Phase I only 模式 ─────────────────────────────────
    if args.phase1_only:
        console.print("[cyan]Phase I only 模式 — 仅运行架构委员会辩论[/cyan]\n")
        render_pipeline_banner(proposal, console)

        decision, full_report = run_phase1_debate(
            proposal=proposal,
            max_rounds=max_rounds,
            yaml_path=args.yaml_committee,
            console=console,
        )

        if decision == "PROCEED":
            report_path = output_dir / f"blueprint_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
            output_dir.mkdir(parents=True, exist_ok=True)
            report_path.write_text(full_report, encoding="utf-8")
            console.print(f"\n  [green]📄 架构蓝图已导出到: {report_path}[/green]")
            sys.exit(0)
        else:
            console.print(f"\n  [yellow]架构委员会裁决: {DECISION_ABORT}[/yellow]")
            sys.exit(1)

    # ── 完整流水线 ────────────────────────────────────────
    render_pipeline_banner(proposal, console)

    try:
        result = run_full_pipeline(
            proposal=proposal,
            max_rounds=max_rounds,
            yaml_committee=args.yaml_committee,
            yaml_devteam=args.yaml_devteam,
            skip_phase1=args.skip_phase1,
            blueprint_file=args.blueprint,
            output_dir=output_dir,
            console=console,
        )
    except KeyboardInterrupt:
        console.print("\n[yellow]流水线被用户中断。[/yellow]")
        sys.exit(130)
    except Exception as e:
        console.print(f"\n[red]流水线发生致命错误: {e}[/red]")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    if result.success:
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
