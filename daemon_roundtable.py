#!/usr/bin/env python3
"""
daemon_roundtable.py — AI 软件架构委员会常驻通信引擎
=====================================================

三个具备独立思维特质的 AI 角色（Ajie · Da Bai · CC）围绕技术方案进行
结构化辩论，最终输出《系统架构蓝图》《核心技术风险矩阵》《技术创新路线图》。

依赖: openai, rich, python-dotenv, pyyaml
      pip install openai rich python-dotenv pyyaml --break-system-packages

环境变量 (.env):
  AJIE_API_KEY / AJIE_BASE_URL / AJIE_MODEL
  DA_BAI_API_KEY / DA_BAI_BASE_URL / DA_BAI_MODEL
  CC_API_KEY    / CC_BASE_URL    / CC_MODEL

用法:
  python daemon_roundtable.py "你的技术方案描述..."
  python daemon_roundtable.py --file proposal.md
  python daemon_roundtable.py --max-rounds 3 "方案..."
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
DEFAULT_YAML_PATH = SCRIPT_DIR / "idea_committee.yaml"
DEFAULT_MAX_ROUNDS = 5
DECISION_PROCEED = "<DECISION: PROCEED>"
DECISION_ABORT = "<DECISION: ABORT>"
DECISION_PATTERN = re.compile(r"<DECISION:\s*(PROCEED|ABORT)\s*>")

# 角色颜色（十六进制 → Rich Style）
ROLE_COLORS: Dict[str, str] = {
    "Ajie":   "#1A73E8",  # 沉稳蓝
    "Da Bai": "#D93025",  # 警示红
    "CC":     "#7B1FA2",  # 创造力紫
}

ROLE_EMOJI: Dict[str, str] = {
    "Ajie":   "⚙️",   # ⚙️
    "Da Bai": "\U0001f50d",     # 🔍
    "CC":     "✨",         # ✨
}

ROLE_FULL_NAMES: Dict[str, str] = {
    "Ajie":   "Ajie · 阿杰 — 首席架构师",
    "Da Bai": "Da Bai · 大白 — 质量与安全专家",
    "CC":     "CC · 西西 — 技术创新者",
}

# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class RoleConfig:
    """单个角色的 LLM 连接配置"""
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
class Speech:
    """一次发言记录"""
    role: str           # "Ajie" | "Da Bai" | "CC"
    round_num: int
    content: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


@dataclass
class DebateResult:
    """辩论结论"""
    decision: str                        # "PROCEED" | "ABORT"
    rating: Optional[str] = None         # S/A/B/C/D
    transcript: List[Speech] = field(default_factory=list)
    final_report: str = ""


# ---------------------------------------------------------------------------
# 配置加载
# ---------------------------------------------------------------------------

def load_env_config() -> Tuple[RoleConfig, RoleConfig, RoleConfig]:
    """从 .env 文件加载三个角色的 API 配置"""
    # 在脚本目录和工作目录中查找 .env
    for candidate in [SCRIPT_DIR / ".env", Path.cwd() / ".env"]:
        if candidate.exists():
            load_dotenv(dotenv_path=candidate, override=True)
            break
    else:
        load_dotenv(override=True)  # 尝试默认路径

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


def load_committee_yaml(yaml_path: Optional[Path] = None) -> Dict[str, Any]:
    """加载 idea_committee.yaml 并提取系统提示词"""
    if yaml_path is None:
        yaml_path = DEFAULT_YAML_PATH
    if not yaml_path.exists():
        alt = Path.cwd() / "idea_committee.yaml"
        if alt.exists():
            yaml_path = alt
        else:
            raise FileNotFoundError(
                f"找不到 idea_committee.yaml。请在 {SCRIPT_DIR} 或当前工作目录下放置该文件。"
            )
    with open(yaml_path, "r", encoding="utf-8") as f:
        committee = yaml.safe_load(f)
    return committee


def build_role_clients(ajie: RoleConfig, da_bai: RoleConfig, cc: RoleConfig):
    """为每个角色实例化独立的 OpenAI Client"""
    for cfg in (ajie, da_bai, cc):
        cfg.client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url)


# ---------------------------------------------------------------------------
# 提示词构建
# ---------------------------------------------------------------------------

def extract_system_prompt(committee: Dict[str, Any], role_key: str) -> str:
    """从 YAML 中提取指定角色的 system_prompt"""
    role_data = committee["roles"][role_key]
    prompt = role_data.get("system_prompt", "")
    if not prompt:
        raise ValueError(f"角色 {role_key} 在 YAML 中缺少 system_prompt 字段")
    return prompt.strip()


ROUND_1_INSTRUCTION = """═══════════════════════════════════════════════════════════════
【第 1 轮 · 独立技术评估】
═══════════════════════════════════════════════════════════════

以下是提交给委员会的技术方案。请从你的专业视角进行独立评估。

在发言时：
- 不要回应其他角色（他们还没有发言）
- 深入分析方案的技术本质
- 严格遵循你的思维模型和发言格式
- 发言末尾可以抛出 1-3 个你希望其他角色回应的问题

═══════════════════════════════════════════════════════════════
【待评估技术方案】
═══════════════════════════════════════════════════════════════
{proposal}
═══════════════════════════════════════════════════════════════

现在请你以 {role_title} 的身份，发表你的首轮独立技术评估。"""

CROSS_DEBATE_INSTRUCTION = """═══════════════════════════════════════════════════════════════
【第 {round_num} 轮 · 交叉辩论 — 轮到 {role_title} 发言】
═══════════════════════════════════════════════════════════════

以上是到目前为止的完整讨论记录。请仔细阅读所有角色的发言。

现在轮到你发言。你必须：
1. 回应其他角色在上一轮中对你提出的质疑或问题
2. 针对他人的新观点进行补充、反驳或深化
3. 严格遵循你的思维模型和发言格式

注意：
- 如果你同意某个观点，明确说出来并说明为什么
- 如果你改变了立场，坦诚说明原因
- 如果讨论陷入僵局，提出具体的打破僵局的建议

{special_instruction}
═══════════════════════════════════════════════════════════════"""

FINAL_DECISION_INSTRUCTION = """═══════════════════════════════════════════════════════════════
【终轮 · 强制裁决】
═══════════════════════════════════════════════════════════════

讨论已达到最大轮次。作为委员会主席，你现在必须做出最终裁决。

请输出《系统架构蓝图》，并明确包含以下内容：

1. **工程可行性评级**（S/A/B/C/D）及理由
2. **核心技术风险矩阵**（P0-P3 等级 × 具体风险 × 缓解措施）
3. **技术创新路线图**（采纳哪些优化建议，优先级排序）
4. **最终决策标记**：在报告末尾明确写出 <DECISION: PROCEED>（方案可行，建议推进）
   或 <DECISION: ABORT>（方案存在致命缺陷，建议放弃或彻底重新设计）

你的决策将决定这个方案的命运——请基于全部讨论内容，做出最诚实的工程判断。
═══════════════════════════════════════════════════════════════"""


def _serialise_transcript(transcript: List[Speech]) -> str:
    """将完整辩论记录序列化为可读的文本块，嵌入用户消息中"""
    if not transcript:
        return "（尚无历史发言）"

    lines = ["═══════════════════════════════════════════════════════════════",
             "【辩论记录 · 完整上下文】",
             "═══════════════════════════════════════════════════════════════",
             ""]
    speeches_by_round: Dict[int, List[Speech]] = {}
    for speech in transcript:
        speeches_by_round.setdefault(speech.round_num, []).append(speech)

    for rnd in sorted(speeches_by_round.keys()):
        lines.append(f"─── 第 {rnd} 轮 ───")
        for speech in speeches_by_round[rnd]:
            title = ROLE_FULL_NAMES.get(speech.role, speech.role)
            lines.append(f"\n[{speech.role}] {title}：")
            lines.append(speech.content)
            lines.append("")
    return "\n".join(lines)


def build_messages_for_role(
    role_name: str,
    role_key: str,
    system_prompt: str,
    proposal: str,
    transcript: List[Speech],
    round_num: int,
    max_rounds: int,
    is_final: bool = False,
) -> List[Dict[str, str]]:
    """为指定角色构建完整的 OpenAI messages 列表"""

    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
    ]

    # 第 1 轮：提交方案（无历史）
    if round_num == 1 and len(transcript) == 0:
        instruction = ROUND_1_INSTRUCTION.format(
            proposal=proposal,
            role_title=ROLE_FULL_NAMES.get(role_name, role_name),
        )
        messages.append({"role": "user", "content": instruction})
        return messages

    # 第 2 轮及以上 / 终轮强制裁决：
    # 将初始提案 + 完整历史 + 本轮指令打包为一个 user 消息，
    # 避免将跨角色发言标注为 "assistant" 导致语义混淆。
    parts: List[str] = []

    # 1) 初始提案
    parts.append(ROUND_1_INSTRUCTION.format(
        proposal=proposal,
        role_title="委员会全体",
    ))

    # 2) 完整辩论记录
    parts.append(_serialise_transcript(transcript))

    # 3) 本轮指令
    if is_final:
        parts.append(FINAL_DECISION_INSTRUCTION)
    else:
        special = ""
        if role_name == "Ajie":
            special = (
                "作为委员会主席，你在本轮中还需要：\n"
                "- 如果 CC 的发散提议超过 3 个，要求其收敛到最可行的 2 个\n"
                "- 如果 Da Bai 在低优先级风险上纠结，提醒其聚焦 P0/P1 问题\n"
                "- 在讨论出现实质性进展时，推动各方形成阶段共识"
            )
        elif role_name == "Da Bai":
            special = (
                "你在本轮中的特殊任务：\n"
                "- 找出至少 1 个其他角色都忽略的技术盲区\n"
                "- 针对 CC 的技术提案进行安全性/并发安全性审查\n"
                "- 如果 Ajie 的架构评估中存在未验证的假设，直接指出"
            )
        elif role_name == "CC":
            special = (
                "你在本轮中的特殊任务：\n"
                "- 针对 Da Bai 发现的瓶颈，提出至少 1 个技术绕行方案\n"
                "- 如果讨论过于保守，引入一个非常规的技术视角\n"
                "- 为你的提案提供更具体的 benchmark 数据或 POC 路径"
            )
        parts.append(
            CROSS_DEBATE_INSTRUCTION.format(
                round_num=round_num,
                role_title=ROLE_FULL_NAMES.get(role_name, role_name),
                special_instruction=special,
            )
        )

    combined = "\n\n".join(parts)
    messages.append({"role": "user", "content": combined})
    return messages


# ---------------------------------------------------------------------------
# API 调用
# ---------------------------------------------------------------------------

def call_role_api(
    cfg: RoleConfig,
    messages: List[Dict[str, str]],
    role_name: str,
    console: Console,
    max_retries: int = 2,
) -> str:
    """调用 OpenAI 兼容 API，带自动重试"""
    assert cfg.client is not None, f"Client for {role_name} not initialized"

    for attempt in range(max_retries + 1):
        try:
            response = cfg.client.chat.completions.create(
                model=cfg.model,
                messages=messages,
                temperature=0.7,
                max_tokens=4096,
                timeout=120,
            )
            content = response.choices[0].message.content
            if content is None:
                raise ValueError("API 返回了空响应")
            return content.strip()

        except Exception as e:
            if attempt < max_retries:
                console.print(
                    f"  [yellow]⚠ {role_name} API 调用失败 (尝试 {attempt+1}/{max_retries+1}): {e}[/yellow]"
                )
                time.sleep(2 ** attempt)
            else:
                raise RuntimeError(
                    f"{role_name} API 调用在 {max_retries+1} 次尝试后仍然失败: {e}"
                ) from e

    return ""  # unreachable


# ---------------------------------------------------------------------------
# 决策检测
# ---------------------------------------------------------------------------

def detect_decision(text: str) -> Optional[str]:
    """扫描文本中的决策标记"""
    match = DECISION_PATTERN.search(text)
    if match:
        return match.group(1)  # "PROCEED" or "ABORT"
    return None


# ---------------------------------------------------------------------------
# Rich 终端渲染
# ---------------------------------------------------------------------------

def render_speech_panel(speech: Speech, console: Console) -> None:
    """用 Rich Panel 渲染一次发言"""
    color = ROLE_COLORS.get(speech.role, "#FFFFFF")
    emoji = ROLE_EMOJI.get(speech.role, "")
    full_name = ROLE_FULL_NAMES.get(speech.role, speech.role)

    title_text = Text.assemble(
        (f"{emoji}  ", ""),
        (full_name, f"bold {color}"),
        (f"  ·  第 {speech.round_num} 轮", "dim"),
    )

    # 截断过长的内容用于面板显示（完整内容保留在 transcript 中）
    display_content = speech.content
    if len(display_content) > 3000:
        display_content = display_content[:3000] + "\n\n... [内容截断，完整内容见导出报告]"

    panel = Panel(
        Text(display_content, style="white"),
        title=title_text,
        title_align="left",
        border_style=color,
        box=box.ROUNDED,
        padding=(1, 2),
        width=min(console.width, 120),
    )
    console.print(panel)
    console.print()  # 空行分隔


def render_round_header(round_num: int, console: Console) -> None:
    """渲染轮次标题"""
    if round_num == 1:
        label = "▎首轮 · 独立技术评估"
    else:
        label = f"▎第 {round_num} 轮 · 交叉辩论"
    console.print(Rule(label, style="bold bright_black", align="left"))
    console.print()


def render_final_report(report: str, decision: str, console: Console) -> None:
    """渲染最终报告"""
    decision_color = "green" if decision == "PROCEED" else "red"
    decision_label = "✅ 方案通过 · 建议推进" if decision == "PROCEED" else "🛑 方案驳回 · 建议放弃或重新设计"

    console.print(Rule("▎最终裁决", style="bold yellow", align="left"))
    console.print()

    header = Panel(
        Text(decision_label, style=f"bold {decision_color}", justify="center"),
        border_style=decision_color,
        box=box.DOUBLE,
        padding=(1, 2),
    )
    console.print(header)
    console.print()

    # 报告内容
    report_panel = Panel(
        Text(report, style="white"),
        title="📋 系统架构蓝图 & 技术评估报告",
        title_align="left",
        border_style="cyan",
        box=box.ROUNDED,
        padding=(1, 2),
        width=min(console.width, 120),
    )
    console.print(report_panel)


def render_committee_header(proposal: str, max_rounds: int, console: Console) -> None:
    """渲染委员会启动横幅"""
    banner = f"""
╔══════════════════════════════════════════════════════════════╗
║       AI 软件架构委员会 · 技术评估常驻讨论组               ║
║       Software Architecture & Technical Evaluation          ║
╚══════════════════════════════════════════════════════════════╝
"""
    console.print(banner, style="bold cyan")

    # 角色列表
    roles_table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    roles_table.add_column(style="dim", width=3)
    roles_table.add_column(width=30)
    roles_table.add_column(width=20)
    roles_table.add_row(
        ROLE_EMOJI["Ajie"], ROLE_FULL_NAMES["Ajie"], "[#1A73E8]架构评估 · 共识推动[/]"
    )
    roles_table.add_row(
        ROLE_EMOJI["Da Bai"], ROLE_FULL_NAMES["Da Bai"], "[#D93025]风险审查 · 并发安全[/]"
    )
    roles_table.add_row(
        ROLE_EMOJI["CC"], ROLE_FULL_NAMES["CC"], "[#7B1FA2]技术创新 · 破局提案[/]"
    )
    console.print(roles_table)
    console.print()

    # 提案摘要
    truncated = proposal[:500] + ("..." if len(proposal) > 500 else "")
    console.print(Panel(
        Text(truncated, style="italic"),
        title="📨 待评估技术方案",
        title_align="left",
        border_style="bright_black",
        padding=(1, 2),
    ))
    console.print(f"  最大辩论轮次: {max_rounds}  |  发言顺序: Ajie → Da Bai → CC\n")
    console.print(Rule(style="dim"))


# ---------------------------------------------------------------------------
# 主辩论循环
# ---------------------------------------------------------------------------

def run_debate(
    proposal: str,
    ajie: RoleConfig,
    da_bai: RoleConfig,
    cc: RoleConfig,
    committee: Dict[str, Any],
    max_rounds: int,
    console: Console,
    output_dir: Path,
) -> DebateResult:
    """运行完整的委员会辩论流程"""

    # 提取系统提示词
    system_prompts = {
        "Ajie": extract_system_prompt(committee, "ajie"),
        "Da Bai": extract_system_prompt(committee, "da_bai"),
        "CC": extract_system_prompt(committee, "cc"),
    }

    role_configs = {"Ajie": ajie, "Da Bai": da_bai, "CC": cc}
    speak_order = ["Ajie", "Da Bai", "CC"]
    transcript: List[Speech] = []
    decision: Optional[str] = None
    final_report = ""

    # 渲染启动横幅
    render_committee_header(proposal, max_rounds, console)

    # ── 逐轮辩论 ──────────────────────────────────────────
    for round_num in range(1, max_rounds + 1):
        is_final_round = (round_num == max_rounds)
        render_round_header(round_num, console)

        round_has_decision = False

        for role_name in speak_order:
            cfg = role_configs[role_name]
            role_key = role_name.lower().replace(" ", "_")

            # 如果前面某轮已经做出决策，跳过后续发言
            if decision is not None:
                break

            # 构建消息
            if is_final_round and role_name == "Ajie":
                # 最后一轮的 Ajie：强制输出决策
                messages = build_messages_for_role(
                    role_name=role_name,
                    role_key=role_key,
                    system_prompt=system_prompts[role_name],
                    proposal=proposal,
                    transcript=transcript,
                    round_num=round_num,
                    max_rounds=max_rounds,
                    is_final=True,
                )
            else:
                messages = build_messages_for_role(
                    role_name=role_name,
                    role_key=role_key,
                    system_prompt=system_prompts[role_name],
                    proposal=proposal,
                    transcript=transcript,
                    round_num=round_num,
                    max_rounds=max_rounds,
                    is_final=False,
                )

            # 终端显示等待状态
            color = ROLE_COLORS[role_name]
            emoji = ROLE_EMOJI[role_name]
            spinner = Spinner("dots", text=Text.assemble(
                (f"{emoji} {role_name} 正在分析...", f"bold {color}"),
            ))
            with Live(spinner, refresh_per_second=10, transient=True, console=console):
                try:
                    content = call_role_api(cfg, messages, role_name, console)
                except RuntimeError as e:
                    console.print(f"  [red]✗ {role_name} 调用失败: {e}[/red]")
                    # 如果非 Ajie 且非第一轮失败，跳过；如果是 Ajie 或第一轮则致命
                    if role_name == "Ajie" or round_num == 1:
                        raise
                    continue

            # 记录发言
            speech = Speech(role=role_name, round_num=round_num, content=content)
            transcript.append(speech)

            # 渲染发言
            render_speech_panel(speech, console)

            # 检查决策标记（任何角色在任何轮次都可能触发）
            detected = detect_decision(content)
            if detected:
                decision = detected
                final_report = content
                round_has_decision = True
                console.print(
                    f"  [{ROLE_COLORS[role_name]}]▶ {role_name} 触发了决策标记: "
                    f"[bold]{DECISION_PROCEED if detected == 'PROCEED' else DECISION_ABORT}[/bold]"
                )
                break

            # 短暂的视觉停顿
            time.sleep(0.5)

        # 如果本轮产生了决策，结束辩论
        if round_has_decision:
            break

        # 如果 Ajie 在非最后一轮就已经在前面的发言中做了决策
        if decision is not None:
            break

        console.print()

    # ── 如果到最大轮次仍无决策，强制 Ajie 裁决 ───────────
    if decision is None:
        console.print(Rule("▎强制裁决", style="bold yellow", align="left"))
        console.print(
            f"  [yellow]⚠ 已达到最大轮次 {max_rounds} 但未自动达成共识。[/yellow]"
        )
        console.print("  [yellow]  正在请求 Ajie 做出最终强制裁决...[/yellow]\n")

        cfg = role_configs["Ajie"]
        messages = build_messages_for_role(
            role_name="Ajie",
            role_key="ajie",
            system_prompt=system_prompts["Ajie"],
            proposal=proposal,
            transcript=transcript,
            round_num=max_rounds + 1,
            max_rounds=max_rounds,
            is_final=True,
        )

        spinner = Spinner("dots", text=Text.assemble(
            (f"{ROLE_EMOJI['Ajie']} Ajie 正在做出最终裁决...", f"bold {ROLE_COLORS['Ajie']}"),
        ))
        with Live(spinner, refresh_per_second=10, transient=True, console=console):
            try:
                final_report = call_role_api(cfg, messages, "Ajie", console)
            except RuntimeError as e:
                console.print(f"  [red]✗ 最终裁决失败: {e}[/red]")
                raise

        speech = Speech(role="Ajie", round_num=max_rounds + 1, content=final_report)
        transcript.append(speech)

        detected = detect_decision(final_report)
        if detected:
            decision = detected
        else:
            # Ajie 没有遵守格式——假定为 ABORT 保守处理
            decision = "ABORT"
            final_report += f"\n\n[系统备注] Ajie 未显式输出决策标记，委员会默认裁决为 {DECISION_ABORT}"

        render_final_report(final_report, decision, console)

    else:
        # 正常触发了决策
        render_final_report(final_report, decision, console)

    # ── 导出报告 ──────────────────────────────────────────
    export_path = export_report(proposal, transcript, final_report, decision, output_dir, console)

    result = DebateResult(
        decision=decision,
        transcript=transcript,
        final_report=final_report,
    )
    return result


# ---------------------------------------------------------------------------
# 报告导出
# ---------------------------------------------------------------------------

def export_report(
    proposal: str,
    transcript: List[Speech],
    final_report: str,
    decision: str,
    output_dir: Path,
    console: Console,
) -> Path:
    """导出完整的技术评估报告到 Markdown 文件"""
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"committee_report_{timestamp}.md"
    filepath = output_dir / filename

    decision_label = "✅ PROCEED — 方案通过，建议推进" if decision == "PROCEED" else "🛑 ABORT — 方案驳回，建议放弃或重新设计"

    # 构建报告内容
    lines = [
        f"# 技术评估报告 — AI 软件架构委员会",
        f"",
        f"**生成时间:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"**最终裁决:** {decision_label}",
        f"**辩论轮次:** {max(s.round_num for s in transcript) if transcript else 0}",
        f"**总发言数:** {len(transcript)}",
        f"",
        f"---",
        f"",
        f"## 待评估技术方案",
        f"",
        f"{proposal}",
        f"",
        f"---",
        f"",
        f"## 完整辩论记录",
        f"",
    ]

    # 按轮次组织发言
    speeches_by_round: Dict[int, List[Speech]] = {}
    for speech in transcript:
        speeches_by_round.setdefault(speech.round_num, []).append(speech)

    for rnd in sorted(speeches_by_round.keys()):
        lines.append(f"### 第 {rnd} 轮")
        lines.append("")
        for speech in speeches_by_round[rnd]:
            lines.append(f"#### {ROLE_EMOJI.get(speech.role, '')} {ROLE_FULL_NAMES.get(speech.role, speech.role)}")
            lines.append("")
            lines.append(speech.content)
            lines.append("")
        lines.append("---")
        lines.append("")

    # 最终决策
    lines.append("## 最终裁决 & 系统架构蓝图")
    lines.append("")
    lines.append(final_report)
    lines.append("")

    report_text = "\n".join(lines)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(report_text)

    console.print()
    console.print(f"  [green]📄 完整报告已导出到: {filepath}[/green]")
    console.print()

    return filepath


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="AI 软件架构委员会 · 常驻通信引擎",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""\
            示例:
              python daemon_roundtable.py "将单体应用拆分为微服务..."
              python daemon_roundtable.py --file proposal.md
              python daemon_roundtable.py --max-rounds 3 --file proposal.md
              python daemon_roundtable.py --output ./reports "方案..."

            环境变量 (.env):
              AJIE_API_KEY, AJIE_BASE_URL, AJIE_MODEL
              DA_BAI_API_KEY, DA_BAI_BASE_URL, DA_BAI_MODEL
              CC_API_KEY, CC_BASE_URL, CC_MODEL
        """),
    )
    parser.add_argument(
        "proposal", nargs="?", default=None,
        help="待评估的技术方案文本（直接输入）"
    )
    parser.add_argument(
        "--file", "-f", type=Path, default=None,
        help="从文件读取待评估的技术方案"
    )
    parser.add_argument(
        "--max-rounds", "-r", type=int, default=None,
        help=f"最大辩论轮次（默认: {DEFAULT_MAX_ROUNDS}，从 YAML 读取）"
    )
    parser.add_argument(
        "--yaml", "-y", type=Path, default=None,
        help=f"idea_committee.yaml 路径（默认: {DEFAULT_YAML_PATH}）"
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=None,
        help="报告输出目录（默认: ./outputs）"
    )

    args = parser.parse_args()

    # ── 控制台 ────────────────────────────────────────────
    console = Console()

    # ── 加载方案文本 ──────────────────────────────────────
    proposal: str
    if args.file:
        filepath = args.file if args.file.is_absolute() else Path.cwd() / args.file
        if not filepath.exists():
            console.print(f"[red]错误: 文件不存在 — {filepath}[/red]")
            sys.exit(1)
        proposal = filepath.read_text(encoding="utf-8").strip()
    elif args.proposal:
        proposal = args.proposal.strip()
    else:
        # 交互式输入
        console.print("[cyan]请输入待评估的技术方案（输入完成后按 Ctrl+D / Ctrl+Z 结束）:[/cyan]")
        lines_list: List[str] = []
        try:
            while True:
                line = input()
                lines_list.append(line)
        except EOFError:
            pass
        proposal = "\n".join(lines_list).strip()

    if not proposal:
        console.print("[red]错误: 技术方案不能为空。[/red]")
        sys.exit(1)

    # ── 加载配置 ──────────────────────────────────────────
    console.print("[dim]正在加载配置...[/dim]")

    # .env
    ajie, da_bai, cc = load_env_config()
    errors = ajie.validate() + da_bai.validate() + cc.validate()
    if errors:
        console.print("[red]环境配置错误:[/red]")
        for e in errors:
            console.print(f"  [red]  - {e}[/red]")
        console.print("\n[yellow]请确保 .env 文件中包含以下变量:[/yellow]")
        console.print("  AJIE_API_KEY, AJIE_BASE_URL, AJIE_MODEL")
        console.print("  DA_BAI_API_KEY, DA_BAI_BASE_URL, DA_BAI_MODEL")
        console.print("  CC_API_KEY, CC_BASE_URL, CC_MODEL")
        sys.exit(1)

    # YAML
    try:
        committee = load_committee_yaml(args.yaml)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        sys.exit(1)

    # 最大轮次
    max_rounds = args.max_rounds
    if max_rounds is None:
        max_rounds = committee.get("discussion", {}).get("max_rounds", DEFAULT_MAX_ROUNDS)

    # 输出目录
    output_dir = args.output or (SCRIPT_DIR / "outputs")

    # 构建客户端
    build_role_clients(ajie, da_bai, cc)

    console.print(f"[dim]  Ajie 模型: {ajie.model} | Da Bai 模型: {da_bai.model} | CC 模型: {cc.model}[/dim]")
    console.print(f"[dim]  最大轮次: {max_rounds} | 输出目录: {output_dir}[/dim]")
    console.print()

    # ── 运行辩论 ──────────────────────────────────────────
    try:
        result = run_debate(
            proposal=proposal,
            ajie=ajie,
            da_bai=da_bai,
            cc=cc,
            committee=committee,
            max_rounds=max_rounds,
            console=console,
            output_dir=output_dir,
        )
    except KeyboardInterrupt:
        console.print("\n[yellow]辩论被用户中断。[/yellow]")
        sys.exit(130)
    except Exception as e:
        console.print(f"\n[red]辩论引擎发生致命错误: {e}[/red]")
        import traceback
        traceback.print_exc()
        sys.exit(1)

    # ── 退出码 ────────────────────────────────────────────
    if result.decision == "PROCEED":
        sys.exit(0)
    else:
        sys.exit(1)


if __name__ == "__main__":
    main()
