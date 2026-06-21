# AgentTeams — AI 软件架构全自动评估与交付流水线

## 项目概述

AgentTeams 是一个**供应商无关 (Vendor-Agnostic)** 的多角色 AI 协作系统，通过两阶段流水线将自然语言描述的技术方案，自动转化为经过多维度辩论验证的架构设计、生产级代码和完整的测试套件。

**核心理念：** 让多个具备不同思维特质的 AI 角色通过结构化辩论与流水线协作，模拟一个真实的软件架构委员会和工程执行团队的完整工作流程。

## 功能概览

| 阶段 | 模块 | 角色 | 产出 |
|------|------|------|------|
| Phase I | `daemon_roundtable.py` | Ajie · Da Bai · CC | 《系统架构蓝图》+ 技术风险矩阵 |
| Phase II | `pipeline.py` → `dev_team.yaml` | Winston · Ray · Vera | 模块任务列表 + 生产级代码 + 测试套件 |
| 交付 | `workspace_manager.py` | (自动) | `project_/` 目录 + `file_manifest.json` |

## 文件清单

```
AgentTeams/
├── .env.example                  # 环境变量模板（6 角色 + 供应商速查表）
├── .env                          # 实际环境变量（不提交到 Git）
│
├── idea_committee.yaml           # Phase I 角色定义（Ajie / Da Bai / CC 的 system_prompt）
├── dev_team.yaml                 # Phase II 角色定义（Winston / Ray / Vera 的 system_prompt）
│
├── daemon_roundtable.py          # Phase I 通信引擎 — 三角色技术辩论
├── pipeline.py                   # 跨阶段调度引擎 — 串联 Phase I → Phase II → 代码提取
├── workspace_manager.py          # 代码提取 & 工作区编排 — Markdown 代码块 → 可执行文件
│
└── outputs/                      # 产出目录（自动生成，不提交到 Git）
    ├── pipeline_run_*/           # 流水线报告（Markdown）
    └── project_*/                # 代码工作区（可执行文件 + 清单）
```

## 快速开始

### 1. 安装依赖

```bash
cd AgentTeams
pip install openai rich python-dotenv pyyaml --break-system-packages
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，将 your_api_key_here 替换为实际 API Key
```

每个角色的 API 配置完全独立，支持任意 OpenAI 兼容接口。`.env` 文件中已预置了 MiniMax、DeepSeek、Anthropic、OpenAI、Moonshot、智谱、阿里百炼、Ollama、LiteLLM、One API 等 10 种接入点的参考配置。

### 3. 运行完整流水线

```bash
# 一条命令完成全部流程
python pipeline.py "设计一个支持万级并发的异步任务调度引擎，要求支持优先级队列、任务重试、结果回调、分布式部署"
```

### 4. 查看产出

```bash
# 报告目录
ls outputs/pipeline_run_20260621_143022/

# 可执行代码目录
ls outputs/project_20260621_143022/
cat outputs/project_20260621_143022/file_manifest.json
```

## 使用指南

### 完整模式 — Phase I + Phase II

```bash
python pipeline.py "待评估的技术方案描述..."
python pipeline.py --file proposal.md
python pipeline.py --max-rounds 3 "方案..."          # 自定义辩论轮次
python pipeline.py -o ./my_deliverables "方案..."     # 自定义输出目录
```

### Phase I 单独运行 — 仅架构评估

```bash
python daemon_roundtable.py "方案描述..."
python daemon_roundtable.py --file proposal.md --max-rounds 3

# 或通过 pipeline 仅运行 Phase I
python pipeline.py --phase1-only "方案描述..."
```

### 跳过 Phase I — 从已有蓝图进入开发

```bash
python pipeline.py --skip-phase1 --blueprint existing_blueprint.md
```

### 代码提取 — 独立使用

```bash
# 从单个 Markdown 文件提取
python workspace_manager.py --input report.md

# 从流水线输出目录批量提取
python workspace_manager.py --pipeline-dir outputs/pipeline_run_20260621

# JSON 输出
python workspace_manager.py --input report.md --json

# 管道输入
cat report.md | python workspace_manager.py
```

## 角色体系

### Phase I — AI 软件架构委员会

| 角色 | 定位 | 颜色 | 核心职责 |
|------|------|------|----------|
| **Ajie** (阿杰) | 首席架构师 · 委员会主席 | `#1A73E8` 蓝 | 第一性原理架构拆解、技术栈合理性评估、模块化设计审查、共识推动、最终裁决 |
| **Da Bai** (大白) | 质量守门人 · SRE 专家 | `#D93025` 红 | 并发安全审查、数据一致性验证、极端负载测试、安全攻击面审计、魔鬼代言人 |
| **CC** (西西) | 技术创新者 · DX 专家 | `#7B1FA2` 紫 | 开源方案置换、AI 编程范式引入、架构范式升维、数据结构深度优化、API 体验设计 |

### Phase II — 工程执行团队

| 角色 | 定位 | 颜色 | 核心职责 |
|------|------|------|----------|
| **Winston** (温斯顿) | 技术主管 | `#0D9488` 青 | 架构→任务拆分、接口契约定义、依赖拓扑排序、交付验收 |
| **Ray** (瑞) | 资深开发 | `#2563EB` 蓝 | 按契约编码、SOLID 原则、完整类型注解与 docstring、边界条件全覆盖 |
| **Vera** (维拉) | 测试开发 | `#059669` 绿 | 契约一致性审查、pytest 测试编写、7 维度测试覆盖、缺陷报告 |

## 流水线工作流

```
┌─────────────────────────────────────────────────────────┐
│                    Phase I · 架构委员会                   │
│                                                         │
│  用户提案 ──→  Ajie (架构评估)                           │
│              │  ↕ 交叉辩论 (最多 5 轮)                    │
│              ├── Da Bai (风险审查)                        │
│              │  ↕                                        │
│              └── CC  (技术创新)                           │
│                    │                                    │
│                    ▼                                    │
│          <DECISION: PROCEED>                            │
│          《系统架构蓝图》                                  │
└──────────────────────┬──────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────┐
│                   Phase II · 工程执行                     │
│                                                         │
│  Winston (任务拆分) ──→ Ray (代码实现)                   │
│                              │                          │
│                              ▼                          │
│                         Vera (测试审查)                   │
│                              │                          │
│                              ▼                          │
│                    Winston (交付验收)                     │
│                         │                              │
│                         ▼                              │
│                 《交付验收报告》                           │
└──────────────────────┬──────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────┐
│                工作区编排 (workspace_manager)             │
│                                                         │
│  提取所有 Markdown 代码块 → 推断文件名 → 落盘            │
│  outputs/project_<timestamp>/                           │
│    ├── task_scheduler.py                                │
│    ├── priority_queue.py                                │
│    ├── test_task_scheduler.py                           │
│    ├── ...                                              │
│    └── file_manifest.json                               │
└─────────────────────────────────────────────────────────┘
```

## 配置参考

### 环境变量

所有角色通过 `.env` 文件独立配置，三个变量为一组：

```ini
<ROLE>_API_KEY       # API 密钥
<ROLE>_BASE_URL      # OpenAI 兼容接口地址
<ROLE>_MODEL         # 模型名称
```

**Phase I 角色：** `AJIE_*` / `DA_BAI_*` / `CC_*`
**Phase II 角色：** `WINSTON_*` / `RAY_*` / `VERA_*`

### 辩论配置 (idea_committee.yaml)

```yaml
discussion:
  max_rounds: 5                    # 最大辩论轮次
  max_turn_length: 2500            # 单次发言长度上限
  convergence_triggers:            # 收敛触发条件
    - "同一技术论点被重复提出超过 2 轮"
    - "讨论已过 3 轮但未出现新的实质性技术观点"
    - ...
```

### 流水线配置 (dev_team.yaml)

```yaml
pipeline:
  max_tasks: 20                    # 最大模块数
  module_loc_range:                # 单模块代码行范围
    min: 50
    max: 600
  coverage_threshold:              # 测试覆盖率阈值
    line: 85
    branch: 75
```

## 技术架构

### 供应商解耦

所有模块**绝不硬编码任何特定 LLM 厂商 SDK**。全部通过 `openai` 官方 Python 库调用 OpenAI 兼容接口，每个角色实例化独立的 `OpenAI(client)` 实例。

### 共享上下文

- **Phase I** — 第 1 轮各角色只看提案（独立评估），第 2 轮起将完整辩论记录序列化为单个 user 消息注入
- **Phase II** — 前置角色的完整产出拼接为后置角色的输入上下文，形成 Sequential 级联

### 决策检测

正则扫描 `<DECISION: PROCEED>` 或 `<DECISION: ABORT>` 标记。任何角色任何轮次均可触发提前决策。若达最大轮次仍未收敛，强制 Ajie 执行最终裁决。

### 文件名推断

5 层优先级策略：显式标签 (`# filename:`) → Markdown 标题 (`### module.py`) → 注释中的模块名 → Python class 名 → 按语言自动生成编号文件名。支持 65 种语言扩展名映射。

## 许可证

MIT License
